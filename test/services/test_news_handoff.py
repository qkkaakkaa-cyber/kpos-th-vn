"""Persistent delivery into the existing publishing flow, without publishing."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from uuid import uuid4

import pytest

from app.services import news_handoff as handoff


SOURCE_URL = "https://thais.com/news-123456/"
SCRIPT = "警方通报，两名泰国籍嫌疑人已被逮捕。泰国中文社10月26日报道。"
TARGET_THREAD = "01a16fdc-7149-7ec0-ad45-b0890ba6a8ec"


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


@pytest.fixture
def flow(tmp_path, monkeypatch):
    root = tmp_path / "publisher"
    config_path = root / "剪辑流程配置.json"
    state_path = root / "新闻自动发布状态.json"
    inbox = root / "成片交接"
    tasks = tmp_path / "tasks"
    config = {
        "automatic_finished_video_handoff": {
            "enabled": True,
            "target_thread_id": TARGET_THREAD,
            "target_thread_title": "规划多平台视频自动上传",
        },
        "automatic_publish_after_review": {"enabled": True},
        "do_not_repost_local_test_automatically": True,
    }
    write_json(config_path, config)
    write_json(state_path, {"finished_video_handoff_queue": {}})
    monkeypatch.setattr(handoff, "_flow_paths", lambda: (config_path, state_path, inbox))
    monkeypatch.setattr(handoff, "_task_folder", lambda task_id: tasks / task_id)

    def completed(*, content=b"completed-video-fixture", source_url=SOURCE_URL):
        identity = str(uuid4())
        folder = tasks / identity
        folder.mkdir(parents=True)
        output = folder / "final-1.mp4"
        output.write_bytes(content)
        write_json(folder / "news-job-status.json", {
            "task_id": identity, "state": 1, "progress": 100,
            "video_subject": "警方通报最新进展", "videos": [str(output)],
        })
        write_json(folder / "script.json", {
            "script": SCRIPT,
            "params": {
                "news_source_url": source_url,
                "video_subject": "警方通报最新进展",
                "news_duration_seconds": 45,
                "news_published_date": "2026-10-26",
                "news_bgm_volume": 0.025,
                "api_key": "fixture-credential-must-not-be-delivered",
            },
        })
        return identity, folder, output

    return {
        "root": root, "config": config, "config_path": config_path,
        "state_path": state_path, "inbox": inbox, "completed": completed,
    }


def manifests(flow):
    return list(flow["inbox"].glob("*.json"))


def test_completed_video_is_atomically_queued_for_review_and_has_a_local_receipt(flow):
    identity, folder, output = flow["completed"]()
    digest = sha256(output.read_bytes()).hexdigest()
    receiver_state = flow["state_path"].read_bytes()

    result = handoff.submit_handoff(identity, title="本次发布标题 #泰国中文社")

    assert result["status"] == "queued_for_review"
    assert result["duplicate"] is False
    assert result["output_path"] == str(output)
    assert result["sha256"] == digest
    assert result["title"] == "本次发布标题 #泰国中文社"
    assert [p.name for p in manifests(flow)] == [digest + ".json"]
    payload = json.loads(manifests(flow)[0].read_text())
    assert payload["task_id"] == identity
    assert payload["sha256"] == digest
    assert payload["output_path"] == str(output)
    assert payload["script"] == SCRIPT
    assert "fixture-credential-must-not-be-delivered" not in manifests(flow)[0].read_text()
    receipt = json.loads((folder / "publication-handoff.json").read_text())
    assert receipt["sha256"] == digest
    assert not list(flow["inbox"].glob("*.tmp"))
    assert flow["state_path"].read_bytes() == receiver_state
    assert handoff.get_handoff_status(identity)["status"] == "queued_for_review"


def test_repeated_click_is_idempotent_and_does_not_add_a_second_manifest(flow):
    identity, _, _ = flow["completed"]()
    handoff.submit_handoff(identity)
    before = manifests(flow)[0].read_bytes()

    result = handoff.submit_handoff(identity)

    assert result["duplicate"] is True
    assert len(manifests(flow)) == 1
    assert manifests(flow)[0].read_bytes() == before


def test_identical_video_from_a_second_task_uses_the_existing_delivery(flow):
    first, _, _ = flow["completed"]()
    second, second_folder, _ = flow["completed"]()
    handoff.submit_handoff(first)

    result = handoff.submit_handoff(second)

    assert result["duplicate"] is True
    assert len(manifests(flow)) == 1
    assert (second_folder / "publication-handoff.json").is_file()


def test_concurrent_clicks_create_one_publishing_request(flow):
    identity, _, _ = flow["completed"]()
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: handoff.submit_handoff(identity), range(4)))
    assert len(manifests(flow)) == 1
    assert sum(result["duplicate"] is False for result in results) == 1
    assert all(result["status"] == "queued_for_review" for result in results)


@pytest.mark.parametrize("state", [-1, 0, 4])
def test_incomplete_or_failed_task_cannot_be_delivered(flow, state):
    identity, folder, _ = flow["completed"]()
    write_json(folder / "news-job-status.json", {"state": state})
    with pytest.raises(handoff.HandoffError):
        handoff.submit_handoff(identity)
    assert not manifests(flow)


@pytest.mark.parametrize("missing", ["final-1.mp4", "script.json", "news-job-status.json"])
def test_missing_required_artifact_prevents_delivery(flow, missing):
    identity, folder, _ = flow["completed"]()
    (folder / missing).unlink()
    with pytest.raises(handoff.HandoffError):
        handoff.submit_handoff(identity)
    assert not manifests(flow)


def test_empty_narration_cannot_be_delivered(flow):
    identity, folder, _ = flow["completed"]()
    write_json(folder / "script.json", {"script": "", "params": {"news_source_url": SOURCE_URL}})
    with pytest.raises(handoff.HandoffError):
        handoff.submit_handoff(identity)
    assert not manifests(flow)


def test_configured_local_test_is_not_a_formal_publishing_request(flow):
    identity, _, _ = flow["completed"]()
    flow["config"]["local_test_task_id"] = identity
    write_json(flow["config_path"], flow["config"])
    with pytest.raises(handoff.HandoffError):
        handoff.submit_handoff(identity)
    assert not manifests(flow)


@pytest.mark.parametrize("section", ["task", "params"])
@pytest.mark.parametrize("flag", ["is_preview", "test_only", "superseded"])
def test_marked_preview_test_or_superseded_version_is_not_delivered(flow, section, flag):
    identity, folder, _ = flow["completed"]()
    path = folder / ("news-job-status.json" if section == "task" else "script.json")
    record = json.loads(path.read_text())
    fields = record if section == "task" else record["params"]
    fields[flag] = True
    write_json(path, record)
    with pytest.raises(handoff.HandoffError):
        handoff.submit_handoff(identity)
    assert not manifests(flow)


def test_disabled_destination_does_not_report_success(flow):
    identity, _, _ = flow["completed"]()
    flow["config"]["automatic_finished_video_handoff"]["enabled"] = False
    write_json(flow["config_path"], flow["config"])
    with pytest.raises(handoff.HandoffError):
        handoff.submit_handoff(identity)
    assert not manifests(flow)


def test_symlinked_video_is_rejected(flow, tmp_path):
    identity, _, output = flow["completed"]()
    outside = tmp_path / "another-video.mp4"
    outside.write_bytes(output.read_bytes())
    output.unlink()
    output.symlink_to(outside)
    with pytest.raises(handoff.HandoffError):
        handoff.submit_handoff(identity)
    assert not manifests(flow)


def test_symlinked_task_directory_is_rejected(flow):
    identity, folder, _ = flow["completed"]()
    moved = folder.with_name("outside-task")
    folder.rename(moved)
    folder.symlink_to(moved, target_is_directory=True)
    with pytest.raises(handoff.HandoffError):
        handoff.submit_handoff(identity)
    assert not manifests(flow)


@pytest.mark.parametrize("identity", ["../escape", "not-a-task", "", "a/b"])
def test_invalid_task_identity_is_rejected_before_delivery(flow, identity):
    with pytest.raises(handoff.HandoffError):
        handoff.submit_handoff(identity)
    assert not manifests(flow)


@pytest.mark.parametrize("container", ["formats", "forms"])
def test_already_submitted_source_in_either_workflow_shape_is_not_reposted(flow, container):
    identity, _, _ = flow["completed"](content=b"new-render-of-an-already-submitted-source")
    workflow = {
        "source_url": SOURCE_URL,
        container: {"video": {
            "task_id": str(uuid4()), "sha256": "previous-render-hash",
            "status": "all_five_platforms_submitted",
            "platforms": {
                name: {"status": "submitted_under_review", "do_not_resubmit": True}
                for name in ("facebook", "douyin", "tiktok", "xiaohongshu", "kuaishou")
            },
        }},
    }
    write_json(flow["root"] / "图文同步/news-123456-workflow.json", workflow)

    result = handoff.submit_handoff(identity)

    assert result["duplicate"] is True
    assert result["status"] != "queued_for_review"
    assert not manifests(flow)


def test_existing_global_queue_submission_is_not_reposted(flow):
    identity, _, output = flow["completed"]()
    write_json(flow["state_path"], {"finished_video_handoff_queue": {
        "earlier-task": {
            "source_url": SOURCE_URL,
            "sha256": sha256(output.read_bytes()).hexdigest(),
            "status": "all_five_platforms_submitted_channels_manual_pending",
        },
    }})

    result = handoff.submit_handoff(identity)

    assert result["duplicate"] is True
    assert result["status"] != "queued_for_review"
    assert not manifests(flow)


@pytest.mark.parametrize("container", ["formats", "forms"])
def test_known_failed_review_cannot_be_overridden_by_a_push(flow, container):
    identity, _, output = flow["completed"]()
    write_json(flow["root"] / "图文同步/news-123456-workflow.json", {
        "source_url": SOURCE_URL,
        container: {"video": {
            "task_id": identity, "sha256": sha256(output.read_bytes()).hexdigest(),
            "review": {"approved_for_publication": False,
                       "result": "needs_factual_correction_before_publication"},
        }},
    })

    result = handoff.submit_handoff(identity)
    assert result["status"] == "held"
    assert result["duplicate"] is True
    assert not manifests(flow)
    assert handoff.get_handoff_status(identity)["status"] == "held"


def test_status_uses_receiver_receipts_instead_of_claiming_queue_means_published(flow):
    identity, _, output = flow["completed"]()
    handoff.submit_handoff(identity)
    write_json(flow["state_path"], {"finished_video_handoff_queue": {
        identity: {
            "source_url": SOURCE_URL, "sha256": sha256(output.read_bytes()).hexdigest(),
            "status": "submitted_under_review",
            "platforms": {"facebook": {"status": "submitted_under_review", "do_not_resubmit": True}},
        },
    }})

    result = handoff.get_handoff_status(identity)

    assert result["status"] == "submitted_under_review"
    assert len(manifests(flow)) == 1


def test_untouched_completed_task_has_no_delivery_receipt(flow):
    identity, _, _ = flow["completed"]()
    assert handoff.get_handoff_status(identity) is None


@pytest.mark.parametrize("receiver_status", ["published", "held"])
def test_terminal_receiver_ack_overrides_the_old_local_queued_receipt(flow, receiver_status):
    identity, _, output = flow["completed"]()
    handoff.submit_handoff(identity)
    write_json(flow["state_path"], {"finished_video_handoff_queue": {
        identity: {"sha256": sha256(output.read_bytes()).hexdigest(),
                   "status": receiver_status, "message": "接收端实际处理结果"},
    }})
    result = handoff.get_handoff_status(identity)
    assert result["status"] == receiver_status
    assert result["message"] == "接收端实际处理结果"


def test_failed_delivery_retry_preserves_existing_platform_receipts(flow):
    identity, _, _ = flow["completed"]()
    handoff.submit_handoff(identity)
    path = manifests(flow)[0]
    request = json.loads(path.read_text())
    platforms = {"facebook": {"status": "published", "do_not_resubmit": True,
                              "post_id": "already-published-work"}}
    request.update(status="failed", platforms=platforms, error="temporary upload timeout")
    write_json(path, request)

    result = handoff.submit_handoff(identity)

    assert result["status"] == "retry_requested"
    assert result["platforms"] == platforms
    assert json.loads(path.read_text())["platforms"] == platforms
    assert len(manifests(flow)) == 1

