"""Preserve covers from uploaded media without mistaking footage for a cover."""

import base64
from datetime import datetime, timezone
import subprocess
from uuid import uuid4

from PIL import Image, ImageDraw

from app.services import mobile_finished_works, mobile_works, news, news_existing_cover, news_layouts, news_uploaded_media
from app.utils import utils


def test_cover_matches_the_newsroom_but_a_branded_video_frame_does_not(tmp_path, monkeypatch):
    monkeypatch.setattr(utils, "storage_dir", lambda *args, **kwargs: str(tmp_path))
    title = "芭堤雅警方调查诈骗窝点"
    scene = tmp_path / "scene.jpg"
    Image.new("RGB", (1080, 720), "#62686E").save(scene)
    cover = news.make_news_cover(title, str(scene))
    assert news_existing_cover.from_image(cover) is not None
    frame = news.prepare_cards({"title": title}, [str(scene)], "2026-11-17")[0]["url"]
    with Image.open(frame) as original:
        pictured = original.convert("RGB")
    ImageDraw.Draw(pictured).rectangle((260, 1330, 820, 1385), fill="white")
    assert not news_existing_cover.matches(pictured)
    assert news_existing_cover.has_newsroom_footer(pictured)
    with Image.open(cover) as image:
        assert not news_existing_cover.has_newsroom_footer(image)
    assert not news_existing_cover.matches(Image.new("RGB", (1080, 1920), "#251241"))


def test_works_upload_keeps_existing_newsroom_logo_even_with_a_cover_at_the_start(tmp_path, monkeypatch):
    monkeypatch.setattr(utils, "storage_dir", lambda *args, **kwargs: str(tmp_path))
    title = "芭堤雅警方发布调查进展"
    scene = tmp_path / "scene.jpg"
    Image.new("RGB", (640, 360), "#565A60").save(scene)
    cover = news.make_news_cover(title, str(scene))
    frame = news.prepare_cards({"title": title}, [str(scene)], "2026-11-17")[0]["url"]
    movie = tmp_path / "finished.mp4"
    subprocess.run([
        "ffmpeg", "-nostdin", "-v", "error", "-loop", "1", "-framerate", "10", "-t", "0.2", "-i", cover,
        "-loop", "1", "-framerate", "10", "-t", "5", "-i", frame,
        "-filter_complex", "[0:v]scale=360:640,setsar=1[a];[1:v]scale=360:640,setsar=1[b];[a][b]concat=n=2:v=1:a=0",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(movie),
    ], check=True)
    folder = tmp_path / str(uuid4())
    mobile_finished_works.save(folder, source=movie, owner="MK-6543210", filename="finished.mp4",
                               title=title, now=datetime.now(timezone.utc),
                               upload_sha256=mobile_finished_works.upload_digest(movie))
    mobile_works.register(folder)
    placed = []
    monkeypatch.setattr("app.services.news_country.SITE_HOST", "thais.com")
    monkeypatch.setattr(news_layouts, "brand_path", lambda: tmp_path / "fullscreen-brand.png")
    monkeypatch.setattr(news_layouts, "apply_missing_brand", lambda *args, **kwargs: placed.append(args))
    result = mobile_works.process(
        folder, speech=lambda *_: "这是测试口播。",
        judge=lambda *_: {"title": title, "checks": {name: {"state": "pass"} for name, _ in mobile_works.RULES}},
        settings={},
    )
    assert result["review"]["state"] == "pass"
    assert not placed
    assert (folder / "final-1.mp4").read_bytes() == movie.read_bytes()
    assert not result.get("portrait_brand_checked")


def test_newsroom_footer_is_recognized_in_employee_export_at_a_different_height():
    picture = Image.new("RGB", (360, 640), "#192637")
    assert not news_existing_cover.has_newsroom_footer(picture)
    with Image.open(f"{utils.public_dir()}/thais-news-logo.png") as logo:
        picture.paste(logo.resize((175, 44), Image.Resampling.BILINEAR), (90, 477))
    assert news_existing_cover.has_newsroom_footer(picture)


def test_cover_in_first_video_frames_is_reused(tmp_path, monkeypatch):
    monkeypatch.setattr(utils, "storage_dir", lambda *args, **kwargs: str(tmp_path))
    cover = news.make_news_cover("泰国警方查处芭堤雅诈骗窝点", None)
    movie = tmp_path / "with-opening.mp4"
    subprocess.run([
        "ffmpeg", "-nostdin", "-v", "error", "-y", "-loop", "1", "-framerate", "10", "-t", "0.2",
        "-i", cover, "-f", "lavfi", "-i", "color=blue:s=270x480:r=10:d=1",
        "-filter_complex", "[0:v]scale=270:480,setsar=1[a];[a][1:v]concat=n=2:v=1:a=0",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(movie),
    ], check=True)
    folder = tmp_path / str(uuid4())
    mobile_finished_works.save(folder, source=movie, owner="MK-6543210", filename="with-opening.mp4",
                               title="测试稿", now=datetime.now(timezone.utc),
                               upload_sha256=mobile_finished_works.upload_digest(movie))
    assert mobile_works._request(folder)["news_existing_cover"] is True
    assert news_existing_cover.from_image(folder / "cover.jpg") is not None


def test_attached_cover_is_kept_during_work_review_and_manual_edit(tmp_path, monkeypatch):
    image = tmp_path / "attached.jpg"
    Image.new("RGB", (300, 160), "#2AA54E").save(image)
    movie = tmp_path / "sample.mp4"
    subprocess.run([
        "ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", "color=blue:s=240x160:r=10:d=1",
        "-i", str(image), "-map", "0:v:0", "-map", "1:v:0", "-c:v:0", "libx264", "-c:v:1", "copy",
        "-disposition:v:1", "attached_pic", str(movie),
    ], check=True)
    folder = tmp_path / str(uuid4())
    owner = {"employee_id": "MK-6543210", "role": "editor"}
    mobile_finished_works.save(folder, source=movie, owner=owner["employee_id"], filename="sample.mp4",
                               title="测试稿", now=datetime.now(timezone.utc),
                               upload_sha256=mobile_finished_works.upload_digest(movie))
    assert mobile_works._request(folder)["news_existing_cover"] is True
    original = (folder / "cover.jpg").read_bytes()
    with Image.open(folder / "cover.jpg") as cover:
        assert cover.getpixel((20, 20))[1] >= 155

    def forbidden(*args, **kwargs):
        raise AssertionError("existing covers should skip cover generation")

    monkeypatch.setattr(mobile_works.mobile_works_cover, "choose", forbidden)
    mobile_works.register(folder)
    result = mobile_works.process(
        folder, probe=lambda *_: {"width": 240, "height": 160, "duration": 42},
        frames=lambda *_: (["frame"], [0.0]), speech=lambda *_: "",
        judge=lambda *_: {"title": "自动标题", "checks": {name: {"state": "pass"} for name, _ in mobile_works.RULES}},
        cover=forbidden, settings={},
    )
    assert result["review"]["state"] == "pass"
    mobile_works.edit(folder, owner, title="手工标题")
    assert (folder / "cover.jpg").read_bytes() == original
    assert mobile_works.share_cover_choices(folder, result) == [base64.b64encode(original).decode()]

    monkeypatch.setattr(utils, "storage_dir", lambda *args, **kwargs: str(tmp_path))
    monkeypatch.setattr(news, "_prepare_cover_and_title", forbidden)
    cards, preserved = news_uploaded_media.prepare_cards(
        [str(movie)], "手工剪辑标题", "测试口播。", None, "2026-11-17",
    )
    assert cards[0]["source_info"]["existing_news_cover"] is True
    with Image.open(preserved) as cover:
        assert cover.getpixel((20, 20))[1] >= 155
