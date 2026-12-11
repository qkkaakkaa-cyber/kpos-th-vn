import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from app.services import kpos_workspaces, mobile_api
from app.services.news_auth import StaffStore


@pytest.mark.parametrize(("country", "code", "features"), [
    ("th", "6612345", {"quick", "deep", "tuwen", "upload"}),
    ("vn", "8412345", {"quick", "deep", "tuwen", "upload"}),
    ("my", "6012345", {"quick", "deep", "tuwen", "upload"}),
])
def test_mobile_profile_follows_authenticated_workspace(tmp_path, monkeypatch, country, code, features):
    monkeypatch.setenv("KPOS_SESSION_KEY_FILE", str(tmp_path / "exchange.key"))
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    entry = StaffStore(tmp_path / "entry" / "staff.sqlite3")
    entry.configure_admin("mika", "test-password")
    monkeypatch.setenv("KPOS_WORKSPACE", country)
    worker = entry if country == "th" else StaffStore(tmp_path / country / "staff.sqlite3")
    worker.configure_admin("mika", "test-password")
    worker.create_staff("mika", employee_id=code)
    monkeypatch.setattr(kpos_workspaces.news_auth, "StaffStore", lambda: worker)
    monkeypatch.setattr(mobile_api, "_store", lambda: entry)
    client = TestClient(Starlette(routes=mobile_api.routes), base_url="https://kpos.com")

    def exchange(destination, value, ip, seconds):
        assert destination == country
        return kpos_workspaces._make_session(dict(action="employee", code=value, ip=ip, seconds=seconds))

    monkeypatch.setattr(kpos_workspaces, "employee_session", exchange)
    result = client.post("/api/mobile/v1/login", json={"employee_id": code})
    assert result.status_code == 200, result.text
    login = result.json()
    assert login["user"]["workspace"] == country
    assert set(login["user"]["features"]) == features
    auth = {"Authorization": "Bearer " + login["token"]}
    if country != "th":
        assert login["token"].startswith(f"KP{country.upper()}_")
        assert client.get("/api/mobile/v1/me", headers=auth).status_code == 401
        monkeypatch.setattr(mobile_api, "_store", lambda: worker)
    assert client.get("/api/mobile/v1/me", headers=auth).json()["user"] == login["user"]


    setting = "/api/mobile/v1/creative-style"
    assert client.get(setting).status_code == 401
    assert client.get(setting, headers=auth).json() == {"style": "standard"}
    assert client.put(setting, headers=auth, json={"style": "timeline"}).json() == {"style": "timeline"}
    assert client.put(setting, headers=auth, json={"style": "unknown"}).status_code == 400
    other = worker.create_staff("mika", employee_id=code[:-1] + "6")
    other_token = worker.create_session(other["employee_id"], "192.0.2.1", 600)
    other_auth = {"Authorization": "Bearer " + other_token}
    assert client.get(setting, headers=other_auth).json() == {"style": "standard"}
    reopened = StaffStore(worker.database)
    monkeypatch.setattr(mobile_api, "_store", lambda: reopened)
    assert client.get(setting, headers=auth).json() == {"style": "timeline"}


def test_malaysia_rejects_duplicate_article_images_before_queuing(tmp_path, monkeypatch):
    monkeypatch.setenv("KPOS_WORKSPACE", "my")
    store = StaffStore(tmp_path / "staff.sqlite3")
    store.configure_admin("mika", "test-password")
    staff = store.create_staff("mika", employee_id="6012345")
    token = store.create_session(staff["employee_id"], "192.0.2.1", 600)
    monkeypatch.setattr(mobile_api, "_store", lambda: store)
    monkeypatch.setattr(mobile_api, "IS_MALAYSIA", True)
    monkeypatch.setattr(mobile_api, "MIN_ARTICLE_IMAGES", 2)
    monkeypatch.setattr(mobile_api, "BRAND", "大马中文社")
    monkeypatch.setattr(mobile_api, "_article_cache", {})
    monkeypatch.setattr(mobile_api, "_article_images", {})
    monkeypatch.setattr(mobile_api.news, "news_source_mode", lambda url: "thais")
    monkeypatch.setattr(mobile_api.news, "validate_news_source_url", lambda url, **_: url)
    monkeypatch.setattr(mobile_api.news, "extract_article", lambda url, **_: {
        "url": url, "title": "示例报道", "text": "这是测试用的新闻正文。",
        "image_urls": ["https://damanews.com/photo.jpg"] * 2,
    })
    client = TestClient(Starlette(routes=mobile_api.routes), base_url="https://kpos.com")
    auth = {"Authorization": f"Bearer {token}"}
    url = "https://damanews.com/news/sample"
    preview = client.get("/api/mobile/v1/article", params={"url": url}, headers=auth).json()
    assert preview["source"] == "大马中文社"
    assert preview["minimum_article_images"] == 2
    assert len(preview["images"]) == 1
    for deep in (False, True):
        response = client.post("/api/mobile/v1/jobs", json={"url": url, "deep": deep}, headers=auth)
        assert response.status_code == 400, response.text
        assert "至少需要 2 张不同的可用图片" in response.json()["error"]


def test_thai_default_is_doubao_chinese_and_vietnamese_clones_are_workspace_scoped(monkeypatch):
    from app.services import doubao_tts

    monkeypatch.setenv("DOUBAO_TTS_API_KEY", "test-key")
    monkeypatch.setenv("DOUBAO_CHINESE_CLONE_SPEAKER_ID", "S_ChineseTest")
    monkeypatch.setenv("DOUBAO_VIETNAMESE_SPEAKER_ID", "S_VietnamTest")
    monkeypatch.setenv("DOUBAO_VIETNAMESE_ALT_SPEAKER_ID", "S_VietnamAltTest")
    monkeypatch.setenv("KPOS_WORKSPACE", "th")
    voices, _, default = mobile_api._voices()
    doubao = {row["code"]: row["id"] for row in voices if row["provider"] == "doubao"}
    assert default == doubao["CN1"]
    assert {"VN1", "VN2"}.isdisjoint(doubao)
    monkeypatch.setenv("KPOS_WORKSPACE", "vn")
    assert {"VN1", "VN2"} <= {row["code"] for row in doubao_tts.news_voices()}
