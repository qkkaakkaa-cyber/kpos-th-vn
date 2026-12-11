import sys

from PIL import Image
import pytest

from app.services import material_upload, mobile_postiz, mobile_works, mobile_wordpress_push, news_auth, thais_travel


@pytest.fixture
def episode():
    source = [{"url": f"https://{site}.example/a", "title": site, "excerpt": "景点的来历和今天的渡船路线都有资料。"}
              for site in ("archive", "tourism")]
    assets = [{"kind": "video", "file": f"clip-{i}.mp4"} for i in range(3)]
    parts = ["hook"] + ["history"] * 6 + ["visit"] * 2
    return {
        "key": "bangkok-first", "subject": "曼谷的地点", "type": "景点", "sources": source, "assets": assets,
        "plan": {
            "title": "为什么来这里", "hook": "为什么来这里", "cover": 0, "closing": 2,
            "beats": [{"part": part, "asset": i % 3, "text": "这里是泰国的一座建筑，今天回顾它的历史与过往。",
                       "refs": [{"source": 0, "quote": "景点的来历和今天的渡船路线"}]}
                      for i, part in enumerate(parts)],
        },
    }


def test_travel_requires_evidence_and_historical_picture_context(episode):
    assert thais_travel._plan(episode)["title"] == "为什么来这里"
    first = episode["plan"]["beats"][0]
    first["refs"][0]["quote"] = "原文没有这一条完全不同的说法"
    with pytest.raises(ValueError, match="引用片段"):
        thais_travel._plan(episode)
    first["refs"][0]["quote"] = "景点的来历和今天的渡船路线"
    first["asset"] = len(episode["assets"])
    episode["assets"].append({"kind": "archive", "file": "old.jpg"})
    with pytest.raises(ValueError, match="历史图片"):
        thais_travel._plan(episode)


def test_delivery_is_internal_unique_and_thailand_only(monkeypatch, tmp_path, episode):
    tasks = tmp_path / "tasks"
    movie = tmp_path / "episode.mp4"
    movie.write_bytes(b"sample")
    cover = tmp_path / "cover.jpg"
    Image.new("RGB", (72, 128)).save(cover)
    monkeypatch.setattr(material_upload, "mobile_video_metadata",
                        lambda _: {"width": 720, "height": 1280, "duration": 65})
    monkeypatch.setattr(mobile_postiz, "confirmed_shares", lambda _: [])
    monkeypatch.setattr(mobile_wordpress_push, "notify_work_ready",
                        lambda _: pytest.fail("travel sent to auto-publish before review"))
    monkeypatch.setenv("KPOS_WORKSPACE", "vn")
    with pytest.raises(ValueError, match="泰国"):
        thais_travel.handoff(episode, movie, cover, tasks_root=tasks)
    assert not tasks.exists()

    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    monkeypatch.setenv("MPT_HOME", str(tmp_path / "test-kpos"))
    store = news_auth.StaffStore()
    store.configure_admin("mika", "test-password")
    account = thais_travel.provision_account("mika", store=store)
    result = thais_travel.handoff(episode, movie, cover, tasks_root=tasks)
    folder = tasks / result["id"]
    row = mobile_works.item(folder, {"employee_id": "review"}, now=folder.stat().st_mtime, zone=None)
    assert row["tag"] == "一期一泰国"
    assert (folder / "news-owner").read_text() == account["employee_id"]
    assert mobile_works.is_automatic_work(folder)
    assert row["review"]["state"] == "look" and not row["publication_registered"]
    assert row["pushed"] and row["shares"] == []
    assert (folder / "cover.jpg").read_bytes() == cover.read_bytes()
    assert not (folder / "wordpress-facebook-pending").exists()
    retry = thais_travel.handoff(episode, movie, cover, tasks_root=tasks)
    assert retry == {"id": result["id"], "state": "already_in_works"}
    assert list(tasks.iterdir()) == [folder]

    mobile_works._update(folder, lambda record: record.update(withdrawn={"at": 1}))
    assert thais_travel.handoff(episode, movie, cover, tasks_root=tasks)["state"] == "withdrawn"


def test_travel_automation_account_is_admin_only_and_reused(monkeypatch, tmp_path):
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    store = news_auth.StaffStore(tmp_path / "staff.sqlite3")
    store.configure_admin("mika", "test-password")
    with pytest.raises(PermissionError):
        thais_travel.provision_account("employee", store=store)
    account = thais_travel.provision_account("mika", store=store)
    assert account["name"] == "一期一泰国自动流"
    assert news_auth.is_automation_code(account["employee_id"])
    assert thais_travel.provision_account("mika", store=store) == account
    assert len(store.list_staff("mika")) == 1
    store.delete_staff("mika", account["employee_id"])
    with pytest.raises(ValueError, match="当前不可用"):
        thais_travel.provision_account("mika", store=store)


def test_default_cli_delivers_and_preview_only_stays_local(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(thais_travel, "_load", lambda *_, **__: {"plan": {"ready": True}})
    monkeypatch.setattr(thais_travel, "render", lambda *args, **kwargs: None)
    delivered = []
    def handoff(*args):
        delivered.append(args)
        return {"state": "in_works"}
    monkeypatch.setattr(thais_travel, "handoff", handoff)
    args = ["thais_travel", str(tmp_path / "episode.json"), "--output", str(tmp_path)]
    monkeypatch.setattr(sys, "argv", args)
    thais_travel.main()
    assert len(delivered) == 1 and "in_works" in capsys.readouterr().out

    monkeypatch.setattr(sys, "argv", [*args, "--preview-only"])
    thais_travel.main()
    assert len(delivered) == 1 and "preview" in capsys.readouterr().out
