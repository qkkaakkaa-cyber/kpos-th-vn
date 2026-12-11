from contextlib import closing
from types import SimpleNamespace

import pytest
from PIL import Image

from app.services import facebook_direct as direct, meta_graph, mobile_facebook, mobile_postiz as ledger


@pytest.fixture
def sent(monkeypatch, tmp_path):
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setenv("KPOS_TH_FACEBOOK_TRANSPORT", "meta")
    monkeypatch.setenv("KPOS_VN_POSTIZ_FACEBOOK_CHANNEL", "stable-channel")
    monkeypatch.setenv("KPOS_META_APP_ID", "12")
    monkeypatch.setattr(ledger.utils, "storage_dir", lambda *a, **kw: str(tmp_path))
    monkeypatch.setattr(meta_graph, "publish_config", lambda: {"page_id": "23"})
    monkeypatch.setattr(meta_graph, "_token", lambda _: "fixture")
    monkeypatch.setattr(direct, "_verified", {})
    monkeypatch.setattr(ledger, "_client", lambda *_: pytest.fail("direct publish contacted Postiz"))
    with closing(ledger._db()) as db, db:
        for key, state, remote in (("one", "sending", ""), ("old", "submitted", "legacy-postiz-id")):
            db.execute("""INSERT INTO publications(id,content_id,channel,state,created_at,remote_id,platform)
                VALUES(?,?, 'stable-channel', ?, ?, ?, 'facebook')""", (key,key,state,ledger._now().isoformat(),remote))
    def row(key="one"):
        with closing(ledger._db()) as db:
            return db.execute("SELECT * FROM publications WHERE id=?", (key,)).fetchone()
    return row


@pytest.mark.parametrize("workspace", ["th", "vn"])
def test_direct_photo_persists_receipt_and_stays_idempotent(sent, monkeypatch, tmp_path, workspace):
    monkeypatch.setenv("KPOS_WORKSPACE", workspace)
    monkeypatch.setenv(f"KPOS_{workspace.upper()}_FACEBOOK_TRANSPORT", "meta")
    calls = []
    def transport(method, url, **params):
        path = url.split("/v27.0/")[-1]
        calls.append((method, path))
        if path == "app":
            return 200, {"id": "12"}
        if path == "me":
            return 200, {"id": "23"}
        if path == "23/photos":
            assert params["data"]["published"] == "false"
            return 200, {"id": "77"}
        if path == "23/feed":
            assert params["data"]["message"] == "消息"
            assert "link" not in params["data"]
            return 200, {"id": "23_42"}
        assert path == "23_42"
        return 200, {"id": "23_42", "is_published": True, "permalink_url": "https://www.facebook.com/23/posts/42"}
    monkeypatch.setattr(meta_graph, "publisher", lambda: meta_graph.Graph("fixture", transport))
    cover = tmp_path / "photo.png"
    Image.new("RGB", (4,4)).save(cover)
    channel = direct.channel("stable-channel")
    ledger._send("one", "", channel, "消息", None, [], "", None,
                 require_pictures=True, prepared_pictures=(cover,))
    assert ledger._public(sent())["provider"] == "meta"
    assert sent()["remote_id"] == "graph:post:23_42" and sent()["state"] == "published"
    assert sent()["permalink"].endswith("/42")
    direct.send("one", "消息", None, [], "", require_pictures=True, prepared_pictures=(cover,))
    assert calls.count(("POST", "23/feed")) == 1
    assert sent("old")["remote_id"] == "legacy-postiz-id" and ledger._public(sent("old"))["provider"] == "postiz"


def test_graph_reel_waits_for_visible_receipt(sent, monkeypatch, tmp_path):
    monkeypatch.setattr(mobile_facebook, "_as_reel", lambda _: True)
    graph = SimpleNamespace(get=lambda *a, **kw: {"id": "12"}, page_identity=lambda _: ("23", ""),
                            reel=lambda *a: "42", reel_state=lambda _: ("processing", ""))
    monkeypatch.setattr(meta_graph, "publisher", lambda: graph)
    ledger._send("one", "", direct.channel("stable-channel"), "视频", tmp_path/"reel.mp4", [], "", None)
    assert sent()["state"] == "submitted" and sent()["remote_id"] == "graph:reel:42"
    graph.reel_state = lambda _: ("published", "")
    graph.permalink = lambda _: "/reel/42/"
    ledger._refresh([sent()])
    assert sent()["state"] == "published" and sent()["permalink"] == "https://www.facebook.com/reel/42/"


def test_graph_does_not_switch_to_postiz_on_unconfirmed_final(sent, monkeypatch):
    def transport(method, url, **params):
        if url.endswith("/app"):
            return 200, {"id": "12"}
        if url.endswith("/me"):
            return 200, {"id": "23"}
        raise TimeoutError()
    monkeypatch.setattr(meta_graph, "publisher", lambda: meta_graph.Graph("fixture", transport))
    ledger._send("one", "", direct.channel("stable-channel"), "消息", None, [], "", None)
    assert sent()["state"] == "unconfirmed"
    assert ledger._public(sent())["retry_confirmation_required"] is True


def test_facebook_transport_is_opt_in_per_workspace(sent, monkeypatch):
    assert ledger._channels(None, {"facebook":"stable-channel"}) == [direct.channel("stable-channel")]
    monkeypatch.setenv("KPOS_WORKSPACE", "vn")
    monkeypatch.delenv("KPOS_VN_FACEBOOK_TRANSPORT", raising=False)
    assert not direct.enabled()
    monkeypatch.setenv("KPOS_VN_FACEBOOK_TRANSPORT", "meta")
    assert ledger._channels(None, {"facebook": "stable-channel"}) == [
        {"id": "stable-channel", "platform": "facebook", "name": "越南中文社", "draft_only": False}
    ]


def test_direct_facebook_rejects_a_token_for_another_page(sent, monkeypatch):
    monkeypatch.setenv("KPOS_WORKSPACE", "vn")
    monkeypatch.setenv("KPOS_VN_FACEBOOK_TRANSPORT", "meta")
    monkeypatch.setattr(meta_graph, "publisher", lambda: SimpleNamespace(
        get=lambda *a, **kw: {"id": "12"}, page_identity=lambda _: ("99", "另一个主页"),
        post_with_photos=lambda *a: pytest.fail("posted with a token from the wrong page")))
    ledger._send("one", "", direct.channel("stable-channel"), "消息", None, [], "", None)
    assert sent()["state"] == "auth_required"


def test_reel_disclosure_follows_verified_original_file(monkeypatch, tmp_path):
    import hashlib
    import json

    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    video = tmp_path / "final-1.mp4"
    clip = b"verified original audio and footage"
    video.write_bytes(clip)
    sent = []

    def transport(method, url, **params):
        if url.startswith(meta_graph.UPLOAD):
            return 200, {"success": True}
        fields = params["data"]
        if fields["upload_phase"] == "start":
            return 200, {"video_id": "42"}
        sent.append(fields["is_ai_generated"])
        return 200, {"success": True}

    graph = meta_graph.Graph("fixture", transport)
    graph.reel("23", video, "影片")
    (tmp_path / "work.json").write_text(json.dumps({
        "verified_original_reel_sha256": hashlib.sha256(clip).hexdigest(),
    }))
    graph.reel("23", video, "影片")
    video.write_bytes(b"later edited with unverified audio")
    graph.reel("23", video, "影片")
    assert sent == ["true", "false", "true"]
