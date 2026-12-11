from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import random
import shutil
import subprocess
import time
from uuid import uuid4

import pytest
from PIL import Image, ImageDraw
from starlette.applications import Starlette
from starlette.testclient import TestClient

from app.services import mobile_api as api, mobile_works as works, mobile_work_similarity as similarity
from app.services import mobile_works_pay as pay, news_deep, news_staff_names


def fingerprints(labels):
    rows = []
    for index, label in enumerate(labels):
        value = random.Random(label).getrandbits(64)
        rows.append({"centre": format(value, "x"), "whole": format(value, "x"),
                     "colour": (b"\x80"*108).hex(), "time": index, "image": f"{index:02}.jpg"})
    return {"frames": rows, "directory": "/test-only", "seconds": 36}


@pytest.fixture
def board(tmp_path, monkeypatch):
    def storage(name="", create=False):
        path = tmp_path / name
        if create:
            path.mkdir(parents=True, exist_ok=True)
        return str(path)
    monkeypatch.setattr(similarity.utils, "storage_dir", storage)
    monkeypatch.setattr(api, "_store", lambda: None)
    monkeypatch.setattr(news_staff_names, "resolver", lambda _: lambda employee: "原作者")
    monkeypatch.setattr(similarity, "content_profile", lambda p: p)
    monkeypatch.setattr(similarity, "_media_kind", lambda p: "video")
    tasks = tmp_path / "tasks"; tasks.mkdir()
    incoming = tmp_path / "incoming.mp4"; incoming.write_bytes(b"incoming")
    user = {"employee_id": "MK-6612345", "role": "admin"}
    def add(title="已有成片"):
        folder = tasks / str(uuid4()); folder.mkdir()
        (folder / "final-1.mp4").write_bytes(b"previous")
        (folder / "news-owner").write_text("MK-6677777")
        (folder / "news-job-request.json").write_text(json.dumps({"news_finished_work": True}))
        (folder / works.WORK).write_text(json.dumps({"uploaded_at": time.time(), "title": title,
                                                      "review": {"state": "pass"}}))
        return folder
    return tasks, incoming, user, add


def test_visual_measure_is_bidirectional_ordered_and_strictly_over_eighty():
    full = fingerprints(range(10))
    partial = fingerprints([*range(8), 101, 102])
    assert similarity.visual_similarity(full, partial) == 80
    assert similarity.visual_similarity(partial, full) == 80
    assert similarity.visual_similarity(full, full) == 100
    assert similarity.visual_similarity(full, fingerprints(reversed(range(10)))) == 10
    assert similarity.visual_similarity(full, fingerprints(range(100, 110))) < 80
    assert similarity.visual_similarity(full, fingerprints([0, 1])) == 0


def test_photo_coverage_ignores_order_and_hold_time_and_keeps_strict_boundary():
    old = fingerprints(range(10))
    assert similarity.picture_similarity(fingerprints([*range(8), 100, 101]), old) == 80
    assert similarity.picture_similarity(fingerprints(reversed(range(10))), old) == 100
    assert similarity.picture_similarity(fingerprints([2]*10), old) == 100
    assert similarity.picture_similarity(fingerprints([100, 101]), old) == 0
    assert similarity.picture_similarity(fingerprints([]), old) == 0


@pytest.mark.parametrize("incoming_kind,old_kind,expected", [
    ("photos", "photos", True), ("photos", "video", True),
    ("video", "photos", False), ("video", "video", True),
])
def test_photo_video_upload_order_is_directional_and_photos_need_no_matching_subtitles(monkeypatch, incoming_kind, old_kind, expected):
    incoming, old = fingerprints(range(10)), fingerprints(range(10))
    incoming["kind"], old["kind"] = incoming_kind, old_kind
    identity = str(uuid4())
    row = {"id": identity, "profile": old, "picture_percentage": 100, "sequence_percentage": 100}
    monkeypatch.setattr(similarity, "_media_kind", lambda p: p["kind"])
    editorial_calls = []
    def editorial(_, rows):
        editorial_calls.append(rows);return False, {r["id"] for r in rows}
    monkeypatch.setattr(similarity, "_edited_duplicates", editorial)
    _, ids = similarity._classify(incoming, [row])
    assert (identity in ids) == expected
    assert bool(editorial_calls) == (incoming_kind == old_kind == "video")


def test_exactly_eighty_photo_coverage_does_not_warn_despite_identical_template(monkeypatch):
    monkeypatch.setattr(similarity, "_media_kind", lambda _: "photos")
    _, ids = similarity._classify(fingerprints(range(10)), [{"id": "one", "profile": {},
        "picture_percentage": 80, "sequence_percentage": 100}])
    assert not ids


@pytest.mark.parametrize("incoming_kind,prior_kind,same_author,overlap,expected", [
    ("photos", "photos", False, 9, "blocked"),
    ("photos", "photos", False, 8, "allowed"),
    ("photos", "photos", True, 9, "confirm"),
    ("photos", "video", False, 9, "confirm"),
    ("video", "photos", False, 9, "allowed"),
])
@pytest.mark.parametrize("photo_policy_only", [False, True])
def test_photo_policy_blocks_only_other_authors_above_threshold(
        board, monkeypatch, incoming_kind, prior_kind, same_author, overlap, expected, photo_policy_only):
    tasks, source, user, add = board
    prior = add()
    if same_author:
        (prior / "news-owner").write_text(user["employee_id"])
    new = {**fingerprints(range(10)), "kind": incoming_kind}
    old = {**fingerprints([*range(overlap), *range(20, 30-overlap)]), "kind": prior_kind}
    monkeypatch.setattr(similarity, "profile", lambda path: new if path == source else old)
    monkeypatch.setattr(similarity, "_media_kind", lambda profile: profile["kind"])
    report = similarity.check(source, tasks, user["employee_id"], "a"*32, "digest", user=user,
                              photo_policy_only=photo_policy_only)
    if expected == "blocked":
        assert report["confirmation_token"] is None
        with pytest.raises(similarity.PhotoWorkAlreadyExists, match="该案件已有图文版口播"):
            similarity.verify(report, "a"*64)
    elif expected == "confirm" and not photo_policy_only:
        with pytest.raises(similarity.ConfirmationRequired):
            similarity.verify(report, None)
    else:
        assert not similarity.verify(report, None)["matches"]


def test_other_authors_photo_match_takes_precedence_over_earlier_confirmation_matches(board, monkeypatch):
    tasks, source, user, add = board
    new = {**fingerprints(range(12)), "kind": "photos"}
    matching_video = {**new, "kind": "video"}
    matching_photo = {**fingerprints([*range(11), 20]), "kind": "photos"}
    own = add()
    (own / "news-owner").write_text(user["employee_id"])
    video, photo = add(), add()
    profiles = {source: new, own / "final-1.mp4": new, video / "final-1.mp4": matching_video,
                photo / "final-1.mp4": matching_photo}
    monkeypatch.setattr(similarity, "profile", profiles.__getitem__)
    monkeypatch.setattr(similarity, "_media_kind", lambda profile: profile["kind"])
    report = similarity.check(source, tasks, user["employee_id"], "b"*32, "digest", user=user)
    assert report["photo_blocked"] is True
    assert [match["id"] for match in report["matches"]] == [photo.name]


@pytest.mark.parametrize("incoming_automatic", [False, True])
def test_automatic_and_staff_works_do_not_block_each_other(board, monkeypatch, incoming_automatic):
    from app.services import news_author_review

    tasks, source, user, add = board
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    existing = add()
    if incoming_automatic:
        news_author_review.write(source.parent, {"automatic": True, "takeover": {"owner": user["employee_id"]}})
    else:
        news_author_review.write(existing, {"automatic": True, "takeover": {"owner": "MK-6677777"}})
    match = {**fingerprints(range(10)), "kind": "photos"}
    monkeypatch.setattr(similarity, "profile", lambda _: match)
    monkeypatch.setattr(similarity, "_media_kind", lambda profile: profile["kind"])
    report = similarity.check(source, tasks, user["employee_id"], "cross", "digest", user=user,
                              photo_policy_only=incoming_automatic)
    assert not similarity.verify(report, None)["matches"]

    same_group = add()
    if incoming_automatic:
        (same_group / "news-owner").write_text("MK-2221700")
    report = similarity.check(source, tasks, user["employee_id"], "cross", "digest", user=user,
                              photo_policy_only=incoming_automatic)
    assert report["photo_blocked"]
    assert [item["id"] for item in report["matches"]] == [same_group.name]


@pytest.mark.parametrize("incoming_kind,same_author,blocked", [
    ("photos", False, True), ("video", False, False), ("photos", True, False),
])
def test_internal_push_uses_photo_policy_before_admission(board, monkeypatch, incoming_kind, same_author, blocked):
    tasks, _, user, add = board
    existing = add("已有图文口播")
    if same_author:
        (existing / "news-owner").write_text(user["employee_id"])
    folder = tasks / str(uuid4())
    folder.mkdir()
    movie = folder / "final-1.mp4"
    movie.write_bytes(b"new internal edit")
    (folder / "news-owner").write_text(user["employee_id"])
    (folder / "news-job-request.json").write_text(json.dumps({"video_subject": "内部剪辑"}))
    fingerprints_for_case = fingerprints(range(10))
    monkeypatch.setattr(similarity, "profile", lambda path: {
        **fingerprints_for_case, "kind": incoming_kind if path == movie else "photos"})
    monkeypatch.setattr(similarity, "_media_kind", lambda profile: profile["kind"])
    monkeypatch.setattr(similarity, "enabled", lambda: True)
    monkeypatch.setattr(api.news_jobs, "get_status", lambda _: None)
    reviewed, paid = [], []
    monkeypatch.setattr(works, "enqueue", lambda path: reviewed.append(path))
    monkeypatch.setattr(works, "_pay", lambda path: paid.append(path))

    async def editor(_):
        return user

    monkeypatch.setattr(api, "_user", editor)
    route = f"{api.PREFIX}/jobs/{folder.name}/push"
    before = pay.today_count(tasks, user["employee_id"])
    with TestClient(Starlette(routes=works.routes(api))) as client:
        response = client.post(route, json={})
        if blocked:
            assert response.status_code == 409
            assert response.json() == {"error": "该案件已有图文版口播", "code": "work_photo_already_exists"}
            assert not (folder / works.WORK).exists()
            assert not reviewed and not paid
            assert pay.today_count(tasks, user["employee_id"]) == before
            return
        assert response.status_code == 201, response.text
        assert response.json()["in_works"] is True
        assert works.pushed(folder) and reviewed == [folder] and paid == [folder]
        assert pay.today_count(tasks, user["employee_id"]) == before + 1
        monkeypatch.setattr(similarity, "check", lambda *_a, **_kw: pytest.fail("A committed push must be idempotent"))
        assert client.post(route, json={}).status_code == 201
        assert pay.today_count(tasks, user["employee_id"]) == before + 1


@pytest.mark.parametrize("kind,confidence,motion,news,accepted", [
    ("photos", 72, False, True, True), ("video", 95, True, True, True),
    ("video", 72, True, True, False), ("photos", 99, True, True, False),
    ("photos", True, False, True, False), ("unknown", 99, False, True, False),
    ("photos", 95, False, False, False),
])
def test_media_kind_uses_temporal_pairs_and_never_caches_uncertain_or_contradictory_type(tmp_path, monkeypatch, kind, confidence, motion, news, accepted):
    source = tmp_path/"source.mp4"; source.write_bytes(b"private-video")
    frames = []
    for index in range(4):
        image = tmp_path/f"{index}.jpg"; Image.new("RGB", (80, 50), (index*60, 100, 130)).save(image)
        frames.append({"image": image.name, "time": index})
    profile = {"directory": str(tmp_path), "source": str(source), "source_version": similarity._version(source),
               "seconds": 5, "frames": frames}
    monkeypatch.setattr(similarity, "content_profile", lambda p: p)
    def capture(command, **kwargs):
        Image.new("RGB", (80, 50), "blue").save(command[-1])
        return subprocess.CompletedProcess(command, 0)
    monkeypatch.setattr(subprocess, "run", capture)
    calls = []
    def vision(prompt, images, **kwargs):
        calls.append(images)
        assert len(images)==6 and all("前帧" in label or "后帧" in label for label, _ in images)
        return {"kind": kind, "confidence": confidence, "has_subject_motion": motion, "has_news_pictures": news}
    monkeypatch.setattr(news_deep, "_vision_json", vision)
    if accepted:
        assert similarity._media_kind(profile)==kind
        assert similarity._media_kind(profile)==kind and len(calls)==1
    else:
        with pytest.raises(similarity.SimilarityUnavailable): similarity._media_kind(profile)
        assert not (tmp_path/"kind.json").exists()


@pytest.mark.parametrize("source_kind,trim,allowed", [
    ("motion", None, True), ("unknown", None, False), ("photos", None, False), ("motion", 10, False),
])
def test_internal_push_corroborates_motion_in_single_untrimmed_source(board, monkeypatch, source_kind, trim, allowed):
    tasks, _, user, add = board
    existing = add("已有图文口播")
    original = Path(similarity.utils.storage_dir("local_videos", create=True)) / "original.mp4"
    original.write_bytes(b"original video")
    folder = tasks / str(uuid4())
    folder.mkdir()
    movie = folder / "final-1.mp4"
    movie.write_bytes(b"subtitle video")
    (folder / "news-job-request.json").write_text(json.dumps({
        "news_manual_upload": True, "news_subtitle_only": True, "news_source_trim_start": trim,
        "video_materials": [{"provider": "local", "url": str(original)}],
    }))
    labels = {movie: "motion", original: source_kind, existing / "final-1.mp4": "photos"}
    monkeypatch.setattr(similarity, "profile", lambda path: {**fingerprints(range(10)), "kind": labels[path]})

    def media_kind(profile):
        if profile["kind"] == "photos":
            return "photos"
        raise similarity._UnconfirmedMediaKind(observed_motion=profile["kind"] == "motion")

    monkeypatch.setattr(similarity, "_media_kind", media_kind)
    if allowed:
        report = similarity.check(movie, tasks, user["employee_id"], "one", "digest", user=user, photo_policy_only=True)
        assert report["matches"] == [] and not report["photo_blocked"]
    else:
        with pytest.raises(similarity.SimilarityUnavailable):
            similarity.check(movie, tasks, user["employee_id"], "one", "digest", user=user, photo_policy_only=True)


def test_picture_content_excludes_shared_newsroom_template_and_cache_uses_no_ffmpeg(tmp_path, monkeypatch):
    from app.services.mobile_work_similarity import content_profile
    def prepared(name, colour):
        directory = tmp_path/name;directory.mkdir()
        image = Image.new("RGB", (360, 640), (38, 13, 90))
        draw=ImageDraw.Draw(image);draw.rectangle((0, 187, 360, 454), fill=colour)
        draw.ellipse((70,220,250,400),fill="white");draw.rectangle((0,460,360,640),fill=(12,12,24))
        image.save(directory/"0.jpg")
        return {"directory":str(directory),"frames":[{"image":"0.jpg","time":1}]}
    first=prepared("a",(180,30,10));second=prepared("b",(10,80,210))
    a,b=content_profile(first),content_profile(second)
    assert similarity.picture_similarity(a,b)==0
    assert similarity.picture_similarity(a,a)==100
    monkeypatch.setattr(Image,"open",lambda *_a,**_kw:pytest.fail("cached content must not reopen images"))
    assert content_profile(first)["frames"]==a["frames"]


def test_eighty_percent_never_calls_model_or_requests_confirmation(board, monkeypatch):
    tasks, source, user, add = board; add()
    monkeypatch.setattr(similarity, "profile", lambda path: fingerprints(range(10)) if path == source
                        else fingerprints([*range(8), 101, 102]))
    report = similarity.check(source, tasks, user["employee_id"], "a"*32, "digest", user=user,
                              classify=lambda *_: pytest.fail("80 is not greater than 80"))
    assert report["matches"] == [] and report["confirmation_token"] is None


def test_feature_requires_thailand_and_explicit_enable(board, monkeypatch):
    from app.services import news_country
    monkeypatch.setattr(news_country, "SITE_HOST", "thais.com")
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    assert not similarity.enabled()
    similarity._write(similarity.root()/"settings.json", {"enabled": True})
    assert similarity.enabled()
    monkeypatch.setenv("KPOS_WORKSPACE", "vn")
    assert not similarity.enabled()
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setattr(news_country, "SITE_HOST", "yuenan.com")
    assert not similarity.enabled()


def test_cached_frame_copies_do_not_outlive_active_work_or_pending_upload(board):
    tasks, source, user, add = board
    folder = add()
    now = time.time()
    profiles = similarity.root()/"profiles"
    expired = profiles/"expired"; expired.mkdir(parents=True)
    similarity._write(expired/"profile.json", {"source": str(folder/"final-1.mp4"), "created_at": now})
    stale = profiles/"stale"; stale.mkdir()
    similarity._write(stale/"profile.json", {"source": str(source), "created_at": now-4*86400})
    fresh = profiles/"fresh"; fresh.mkdir()
    similarity._write(fresh/"profile.json", {"source": str(source), "created_at": now})
    stamp = folder.stat().st_mtime_ns
    similarity.cleanup(tasks, [], now)
    assert not expired.exists() and not stale.exists() and fresh.exists()
    assert folder.stat().st_mtime_ns == stamp


def test_existing_retention_job_can_clean_cache_without_an_upload(board, monkeypatch):
    tasks, source, user, add = board
    seen = []
    monkeypatch.setattr(similarity, "cleanup", lambda root, rows, now: seen.append((root, rows)))
    similarity.maintenance(tasks)
    assert not seen
    similarity.root()
    similarity.maintenance(tasks)
    assert seen == [(tasks, [])]


@pytest.mark.parametrize("scene_only,matched", [(True, False), (False, False), (False, True)])
def test_shared_scene_and_new_editing_are_exempt_but_finished_duplicate_needs_consent(board, monkeypatch, scene_only, matched):
    tasks, source, user, add = board; existing = add()
    monkeypatch.setattr(similarity, "profile", lambda _: fingerprints(range(12)))
    def classify(_, rows):
        return scene_only, {row["id"] for row in rows} if matched else set()
    report = similarity.check(source, tasks, user["employee_id"], "b"*32, "digest", user=user, classify=classify)
    if matched:
        assert report["matches"][0]["id"] == existing.name
        assert report["matches"][0]["title"] == "已有成片"
        assert report["matches"][0]["uploader"] == "原作者"
        assert report["matches"][0]["similarity_percent"] == 100
        assert str(source) not in json.dumps(report) and "MK-6677777" not in json.dumps(report)
        with pytest.raises(similarity.ConfirmationRequired): similarity.verify(report, None)
        assert similarity.verify(report, report["confirmation_token"])["confirmed"] is True
    else:
        assert report["matches"] == []
        assert similarity.verify(report, None)["confirmed"] is False


def test_confirmation_is_bound_to_owner_upload_digest_and_current_board(board, monkeypatch):
    tasks, source, user, add = board; add()
    monkeypatch.setattr(similarity, "profile", lambda _: fingerprints(range(12)))
    def classify(_, rows): return False, {row["id"] for row in rows}
    def check(owner=user["employee_id"], upload="c"*32, digest="digest"):
        return similarity.check(source, tasks, owner, upload, digest, user=user, classify=classify)
    first = check(); token = first["confirmation_token"]
    assert check()["confirmation_token"] == token
    for changed in (check(owner="other"), check(upload="d"*32), check(digest="different")):
        with pytest.raises(similarity.ConfirmationRequired): similarity.verify(changed, token)
    add("刚刚提交的相似作品")
    changed = check()
    with pytest.raises(similarity.ConfirmationRequired): similarity.verify(changed, token)


@pytest.mark.parametrize("check", [
    {"same_finished_work": True, "shared_scene_only": True, "confidence": 99},
    {"same_finished_work": True, "shared_scene_only": False, "confidence": True},
    {"same_finished_work": True, "shared_scene_only": False, "confidence": 89},
    {"same_finished_work": "true", "shared_scene_only": False, "confidence": 99},
])
def test_vision_cannot_turn_shared_footage_or_malformed_flags_into_duplicate(monkeypatch, check):
    profile = fingerprints(range(4)); identity = str(uuid4())
    monkeypatch.setattr(news_deep, "_vision_json", lambda *_a, **_kw: {"checks": [{"id": identity, **check}]})
    assert similarity._edited_duplicates(profile, [{"id": identity, "profile": profile}]) == (False, set())


@pytest.mark.parametrize("evidence,duplicate", [
    (None, False), ([], False), (["BYD", "BYD"], False),
    (["警方今天公布调查情况", "警方今天公布调查情况"], False),
    (["警方今天公布调查情况", "相关人员已经接受问询"], True),
])
def test_shared_cameras_need_two_distinct_editorial_texts_to_warn(monkeypatch, evidence, duplicate):
    profile = fingerprints(range(4)); identity = str(uuid4())
    monkeypatch.setattr(news_deep, "_vision_json", lambda *_a, **_kw: {"checks": [{"id": identity,
        "same_finished_work": True, "shared_scene_only": False, "confidence": 99,
        "matching_editorial_texts": evidence}]})
    scene, ids = similarity._edited_duplicates(profile, [{"id": identity, "profile": profile}])
    assert not scene and (identity in ids) == duplicate


def test_missing_or_unrelated_vision_response_is_not_cached_as_a_pass(board, monkeypatch):
    tasks, source, user, add = board; add()
    monkeypatch.setattr(similarity, "profile", lambda _: fingerprints(range(4)))
    monkeypatch.setattr(news_deep, "_vision_json", lambda *_a, **_kw: {"checks": [{"id": "not-given"}]})
    with pytest.raises(similarity.SimilarityUnavailable):
        similarity.check(source, tasks, user["employee_id"], "e"*32, "digest", user=user)
    assert not list((similarity.root()/"checks").glob("*.json"))


def test_expired_and_withdrawn_works_do_not_trigger_or_extend_retention(board, monkeypatch):
    tasks, source, user, add = board
    expired = add(); withdrawn = add()
    record = works._read(expired / works.WORK); record["uploaded_at"] = time.time()-4*86400
    works._write(expired / works.WORK, record)
    record = works._read(withdrawn / works.WORK); record["withdrawn"] = {"at": "now"}
    works._write(withdrawn / works.WORK, record)
    before = expired.stat().st_mtime_ns
    monkeypatch.setattr(similarity, "profile", lambda _: fingerprints(range(12)))
    report = similarity.check(source, tasks, user["employee_id"], "f"*32, "digest", user=user,
                              classify=lambda *_: pytest.fail("No active candidates"))
    assert report["matches"] == [] and expired.stat().st_mtime_ns == before


def test_expired_pushed_work_is_excluded_even_if_its_folder_was_recently_changed(board):
    tasks, source, user, add = board
    folder = add()
    (folder/"news-job-request.json").write_text("{}")
    record = works._read(folder/works.WORK)
    record.update(pushed=True, uploaded_at=time.time()-8*86400)
    works._write(folder/works.WORK, record)
    assert works.is_work(folder)
    assert similarity.candidates(tasks, time.time()) == []


def test_concurrent_differently_encoded_uploads_are_compared_after_first_admission(board, monkeypatch):
    tasks, source, user, add = board
    monkeypatch.setattr(similarity, "profile", lambda _: fingerprints(range(12)))
    def classify(_, rows): return False, {row["id"] for row in rows}
    def admit(index):
        with similarity.admission():
            report = similarity.check(source, tasks, user["employee_id"], str(index)*32, f"digest-{index}",
                                      user=user, classify=classify)
            if report["matches"]: return "confirmation"
            add(); return "admitted"
    with ThreadPoolExecutor(max_workers=2) as pool: outcomes = list(pool.map(admit, [1, 2]))
    assert sorted(outcomes) == ["admitted", "confirmation"]


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg required")
def test_real_video_resize_recompression_and_cached_sampling(board, monkeypatch):
    tasks, source, user, add = board
    image = Image.new("RGB", (200, 320), "white"); draw = ImageDraw.Draw(image)
    for index in range(25):
        rng = random.Random(index)
        x, y = rng.randrange(150), rng.randrange(270)
        draw.rectangle((x, y, x+40, y+40), fill=tuple(rng.randrange(256) for _ in range(3)))
    picture = source.with_suffix(".png"); image.save(picture)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-loop", "1", "-i", str(picture), "-t", "2",
                    "-r", "10", "-pix_fmt", "yuv420p", str(source)], check=True)
    smaller = source.with_name("smaller.mp4")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(source), "-vf", "scale=160:256", "-crf", "32", str(smaller)], check=True)
    monkeypatch.setattr(similarity.utils, "get_ffmpeg_binary", lambda: "ffmpeg")
    first, second = similarity.profile(source), similarity.profile(smaller)
    assert len(first["frames"]) == similarity.SAMPLES
    assert similarity.visual_similarity(first, second) > 80
    monkeypatch.setattr(subprocess, "run", lambda *_a, **_kw: pytest.fail("Cached profile must not run FFmpeg"))
    assert similarity.profile(source)["frames"] == first["frames"]


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="FFmpeg required")
@pytest.mark.parametrize("photo_blocked,client_supports_confirmation", [(False, True), (True, True), (True, False)])
def test_upload_needs_confirmation_before_daily_count_registration_or_review(
        tmp_path, monkeypatch, photo_blocked, client_supports_confirmation):
    def storage(name="", create=False):
        path = tmp_path / name
        if create: path.mkdir(parents=True, exist_ok=True)
        return str(path)
    async def user(_): return {"employee_id": "editor", "role": "admin"}
    monkeypatch.setattr(api.utils, "storage_dir", storage)
    monkeypatch.setattr(api, "_user", user)
    monkeypatch.setattr(works, "enqueue", lambda folder: reviewed.append(folder.name))
    monkeypatch.setattr(similarity, "enabled", lambda: True)
    identity = str(uuid4()); token = "a"*64
    report = {"threshold": 80, "confirmation_token": token, "photo_blocked": photo_blocked,
              "matches": [{"id": identity, "title": "已有成片",
              "uploader": "原作者", "similarity_percent": 91.7, "uploaded_at": "2026-11-20T00:00:00+07:00", "cover_path": f"/works/{identity}/cover"}]}
    monkeypatch.setattr(similarity, "check", lambda *_a, **_kw: report)
    admitted, reviewed = [], []
    @contextmanager
    def submission(folder, owner):
        admitted.append((folder.name, owner)); yield time.time()
    monkeypatch.setattr(pay, "submission", submission)
    source = tmp_path / "clip.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=blue:s=80x60:r=10:d=2",
                    "-c:v", "libx264", str(source)], check=True)
    with TestClient(Starlette(routes=api.routes)) as client:
        staged = client.post(api.PREFIX+"/uploads", files={"file": ("clip.mp4", source.read_bytes(), "video/mp4")}).json()
        body = {"upload_id": staged["upload_id"]}
        if client_supports_confirmation:
            body["supports_similarity_confirmation"] = True
        response = client.post(api.PREFIX+"/jobs/import", json=body)
        assert response.status_code == 409, response.text
        if photo_blocked:
            expected = {"code": "work_photo_already_exists", "error": "该案件已有图文版口播"}
            assert response.json() == expected
            blocked_again = client.post(api.PREFIX+"/jobs/import", json={**body, "similarity_confirmation_token": token})
            assert blocked_again.status_code == 409 and blocked_again.json() == expected
            assert not admitted and not reviewed and not list(api._tasks_root().glob("*/work.json"))
            return
        assert response.json()["code"] == "work_similarity_confirmation_required"
        assert "已有成片" in response.json()["error"] and "91.7" in response.json()["error"]
        assert not admitted and not reviewed and not list(api._tasks_root().glob("*/work.json"))
        assert client.post(api.PREFIX+"/jobs/import", json={**body, "similarity_confirmation_token": "wrong"}).status_code == 409
        accepted = client.post(api.PREFIX+"/jobs/import", json={**body, "similarity_confirmation_token": token})
        assert accepted.status_code == 201, accepted.text
        again = client.post(api.PREFIX+"/jobs/import", json={**body, "similarity_confirmation_token": token})
        assert again.status_code == 201 and again.json()["id"] == accepted.json()["id"]
        assert len(admitted) == 1
        folder = api._tasks_root() / accepted.json()["id"]
        assert works._read(folder / works.WORK)["similarity"]["confirmed"] is True
        assert token not in (folder / works.WORK).read_text()
