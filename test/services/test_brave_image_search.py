from pathlib import Path
from unittest.mock import MagicMock

from PIL import Image
from starlette.applications import Starlette
from starlette.testclient import TestClient

from app.services import brave_image_search as brave, kpos_admin, mobile_tuwen, news


def test_admin_verifies_key_and_only_reports_configuration_status(monkeypatch, tmp_path):
    key_file = tmp_path / "image-search.key"
    monkeypatch.setattr(brave, "KEY_FILE", key_file)
    monkeypatch.delenv("BRAVE_SEARCH_API_KEY", raising=False)

    def authenticate(request):
        role = request.headers.get("x-test-role")
        if role != "admin":
            raise kpos_admin.AdminError(403 if role else 401, "access denied")

    monkeypatch.setattr(kpos_admin, "_session", authenticate)
    upstream = MagicMock(status_code=200)
    upstream.__enter__.return_value = upstream
    upstream.json.return_value = {"results": []}
    get = MagicMock(return_value=upstream)
    monkeypatch.setattr(brave.requests, "get", get)
    client = TestClient(Starlette(routes=kpos_admin.routes))
    path = "/admin-api/news-brain/brave-images"
    assert client.get(path).status_code == 401
    assert client.get(path, headers={"x-test-role": "editor"}).status_code == 403
    headers = {"x-test-role": "admin"}
    assert client.get(path, headers=headers).json() == {"configured": False}

    original_key = "brave-image-test-key"
    assert client.post(path, headers=headers, json={"apiKey": original_key}).status_code == 403
    headers["Origin"] = "https://kpos.com"
    assert client.post(path, headers=headers, json={"apiKey": original_key}).json() == {"configured": True}
    args, kwargs = get.call_args
    assert args == (brave.ENDPOINT,)
    assert kwargs["allow_redirects"] is False
    assert kwargs["headers"]["X-Subscription-Token"] == original_key
    assert kwargs["params"]["search_lang"] == "th"
    assert kwargs["params"]["country"] == "ALL"
    assert key_file.stat().st_mode & 0o777 == 0o600
    upstream.status_code = 401
    replacement = "brave_rejected_1234567890"
    response = client.post(path, headers=headers, json={"apiKey": replacement})
    assert response.status_code == 422
    assert original_key not in response.text and replacement not in response.text
    assert key_file.read_text().strip() == original_key
    assert client.get(path, headers=headers).json() == {"configured": True}


def test_images_use_original_urls_and_fail_softly(monkeypatch):
    monkeypatch.setattr(brave, "_key", lambda: "credential")
    photo = {"url": "https://www.news.example/story", "properties": {"url": "https://cdn.example/photo.jpg"}}
    fake_request = MagicMock(return_value=[photo, photo, {"properties": None},
                                          {"properties": {"url": "file:///image.jpg"}}])
    monkeypatch.setattr(brave, "_request", fake_request)
    assert brave.candidates("中文标题", ["ตลาด กรุงเทพ"]) == [
        ("https://cdn.example/photo.jpg", "Brave · news.example"),
    ]
    fake_request.assert_called_once_with("credential", "ตลาด กรุงเทพ", brave.RESULT_LIMIT)
    fake_request.side_effect = brave.SearchError(429, "limited")
    assert brave.candidates("中文标题") == []


def test_one_click_keeps_brave_images_in_existing_review_and_falls_back(monkeypatch, tmp_path):
    url = "https://thais.com/news-123/"
    first = ("https://example.org/scene.jpg", "Brave · example.org")
    next_source = ("https://example.com/second.jpg", "后备来源")
    calls = []
    monkeypatch.setattr(mobile_tuwen, "SITE_HOST", "thais.com")
    monkeypatch.setattr(mobile_tuwen, "_load", lambda _: {"title": "街道恢复通车"})
    monkeypatch.setattr(mobile_tuwen, "_event_material", lambda _: {})
    monkeypatch.setattr(mobile_tuwen, "_search_facebook_pictures", lambda *_: ([], ["กรุงเทพ"]))
    monkeypatch.setattr(mobile_tuwen, "_related_picture_sources", lambda *_: ([], ["กรุงเทพ"], set()))
    monkeypatch.setattr(news, "topic_photo_urls", lambda *_, **__: [])
    monkeypatch.setattr(mobile_tuwen, "_search_more_picture_sources", lambda *_: [next_source])
    monkeypatch.setattr(brave, "candidates", lambda *_, **__: [first])
    monkeypatch.setattr(mobile_tuwen, "_preferred_distinct_pictures", lambda paths, _: paths)
    monkeypatch.setattr(mobile_tuwen, "_register_file", lambda path, *_: Path(path).parent.name)

    def download(article, **_):
        calls.append(article["image_urls"])
        parent = tmp_path / str(len(calls))
        parent.mkdir()
        path = parent / "image-01.jpg"
        Image.new("RGB", (400, 400), "white").save(path)
        return [str(path)]

    def review(title, paths):
        assert title == "街道恢复通车"
        assert len(paths) == 1
        path, = paths
        if Path(path).parent.name == "1":
            return {}, {path: "无关图"}, 0
        return {path: (0, 2)}, {}, 0

    monkeypatch.setattr(news, "download_images", download)
    monkeypatch.setattr(mobile_tuwen, "_screen", review)
    results = mobile_tuwen._find_images(url, lambda _: None, "editor")
    assert calls == [[first[0]], [next_source[0]]]
    assert results["images"][0]["source"] == next_source[1]
    assert results["alternatives"][0]["source"] == first[1]
    assert results["alternatives"][0]["review_note"] == "无关图"
