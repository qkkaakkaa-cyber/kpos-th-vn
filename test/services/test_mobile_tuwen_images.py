from io import BytesIO
from pathlib import Path

from PIL import Image
import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from app.services import mobile_api, mobile_tuwen as tuwen, news, news_brain, news_deep


def test_uploaded_picture_supplements_one_original_in_generation(monkeypatch, tmp_path):
    async def user(request):
        owner = request.headers.get("X-Test-Owner")
        if not owner:
            raise mobile_api.ApiError("请先登录。", 401)
        return {"employee_id": owner}

    monkeypatch.setattr(mobile_api, "_user", user)
    monkeypatch.setattr(mobile_api.utils, "root_dir", lambda: str(tmp_path))
    records = tmp_path / "records"
    records.mkdir()
    monkeypatch.setattr(tuwen, "_record_root", lambda: records)
    original = "/article/images/" + "a" * 24
    monkeypatch.setattr(mobile_api, "_article_preview", lambda _: {"images": [original]})
    queued = []
    monkeypatch.setattr(mobile_api, "_submit", lambda params, user: queued.append(params) or {"id": "queued"})
    owner, colleague = {"X-Test-Owner": "editor"}, {"X-Test-Owner": "colleague"}
    data = BytesIO()
    Image.new("RGB", (48, 32), "red").save(data, "PNG")
    picture = {"file": ("photo.png", data.getvalue(), "image/png")}
    prefix = mobile_api.PREFIX

    with TestClient(Starlette(routes=[*mobile_api.routes, *tuwen.routes])) as client:
        route = prefix + "/tuwen/pictures"
        assert client.post(route, files=picture).status_code == 401
        corrupt = {"file": ("photo.png", b"broken", "image/png")}
        assert client.post(route, headers=owner, files=corrupt).status_code == 400
        uploaded = client.post(route, headers=owner, files=picture)
        assert uploaded.status_code == 201, uploaded.text
        path = uploaded.json()["path"]
        preview = client.get(prefix + path, headers=owner)
        assert preview.status_code == 200
        with Image.open(BytesIO(preview.content)) as image:
            assert (image.format, image.size) == ("JPEG", (48, 32))
        assert client.get(prefix + path, headers=colleague).status_code == 404

        payload = {"url": "https://thais.com/news-330350/", "original_pictures": [original]}
        assert client.post(prefix + "/jobs", json=payload, headers=owner).status_code == 400
        payload["reference_pictures"] = [path]
        assert client.post(prefix + "/jobs", json=payload, headers=colleague).status_code == 404
        created = client.post(prefix + "/jobs", json=payload, headers=owner)
        assert created.status_code == 201, created.text

    params, = queued
    assert params.news_original_picture_keys == ["a" * 24]
    assert params.news_reference_pictures == [str(records / (path.rsplit("/", 1)[-1] + ".jpg"))]


def test_partial_vision_response_keeps_reviewed_images(monkeypatch):
    monkeypatch.setattr(news_deep, "_vision_json", lambda *args, **kwargs: {
        "items": [{"index": 0, "ok": True, "watermark": 0, "sharpness": 2},
                  {"index": 2, "ok": False, "reason": "文字截图"}],
    })
    assert tuwen._screen("标题", ["photo", "pending", "notice"]) == ({"photo": (0, 2)}, {"notice": "文字截图"}, 1)


def test_search_continues_after_original_notice_is_rejected(monkeypatch, tmp_path):
    url = "https://thais.com/news-330350/"
    original = "https://thais.com/notice.jpg"
    photo = "https://www.thaipbs.or.th/scene.jpg"
    monkeypatch.setattr(tuwen, "_load", lambda _: {"title": "移民局回应", "image_urls": [original]})
    monkeypatch.setattr(tuwen, "_event_material", lambda _: {
        "keywords": ["ข่าว"], "gallery": [{"url": original, "caption": "", "alt": ""}],
    })
    monkeypatch.setattr(tuwen, "_search_facebook_pictures", lambda *args: ([], ["ข่าว"]))
    monkeypatch.setattr(news, "topic_photo_urls", lambda *args, **kwargs: [])
    monkeypatch.setattr(tuwen, "_search_more_picture_sources", lambda *args: [(original, "转载"), (photo, "Thai PBS")])
    calls = []

    def download(article, **kwargs):
        calls.append(article["image_urls"])
        folder = tmp_path / str(len(calls))
        folder.mkdir()
        p = folder / "image-01.jpg"
        Image.new("RGB", (240, 240), "white").save(p)
        return [str(p)]

    monkeypatch.setattr(news, "download_images", download)
    monkeypatch.setattr(tuwen, "_screen", lambda title, paths: (
        ({}, {paths[0]: "文字截图"}, 0) if Path(paths[0]).parent.name == "1" else ({paths[0]: (0, 2)}, {}, 0)
    ))
    monkeypatch.setattr(tuwen, "_register_file", lambda *args: "picture")
    result = tuwen._find_images(url, lambda _: None, "editor")
    assert calls == [[original], [photo]]
    assert result["images"][0]["source"] == "Thai PBS"
    assert result["downloaded"] == 2
    assert result["removed"]["unsuitable"] == 1


@pytest.mark.parametrize(("first_count", "explicit", "expects_facebook"), [
    (1, "", True),
    (10, "", False),
    (10, "", True),
    (4, "https://www.facebook.com/CIBTHAILAND/posts/123", True),
])
def test_find_images_reviews_collected_news_first(monkeypatch, tmp_path, first_count, explicit, expects_facebook):
    url = "https://thais.com/news-330350/"
    collected = [(f"https://media.example/photo-{i}.jpg", "Thai PBS") for i in range(first_count)]
    facebook = ("https://cdn.example/facebook.jpg", "Facebook")
    order = []
    monkeypatch.setattr(tuwen, "_load", lambda _: {"url": url, "title": "标题"})
    monkeypatch.setattr(tuwen, "_event_material", lambda _: {})
    monkeypatch.setattr(news, "topic_photo_urls", lambda *_, **kwargs: collected)
    collapse_collected = expects_facebook and first_count == 10

    def facebook_search(*args):
        assert args[-1] == explicit
        order.append("facebook search")
        return [collected[0], facebook], []

    def download(article, **kwargs):
        order.append(article["image_urls"])
        folder = tmp_path / str(len(order))
        folder.mkdir()
        paths = []
        for index, _ in enumerate(article["image_urls"], 1):
            path = folder / f"image-{index}.jpg"
            Image.new("RGB", (240, 240), "white").save(path)
            paths.append(str(path))
        return paths

    monkeypatch.setattr(tuwen, "_search_facebook_pictures", facebook_search)
    monkeypatch.setattr(news, "download_images", download)
    monkeypatch.setattr(news_deep, "_remove_duplicates", lambda paths: (paths, []))
    monkeypatch.setattr(news_deep, "_ai_duplicate_groups", lambda paths: (
        [list(range(len(paths)))] if collapse_collected and len(paths) == first_count else []
    ))
    monkeypatch.setattr(tuwen, "_screen", lambda title, paths: ({path: (0, 2) for path in paths}, {}, 0))
    monkeypatch.setattr(tuwen, "_register_file", lambda *args: "picture")

    result = tuwen._find_images(url, lambda _: None, "editor", facebook_post=explicit)
    expected = [[image for image, _ in collected]]
    if expects_facebook:
        expected.extend(["facebook search", [facebook[0]]])
    assert order == expected
    assert result["media"] == (["Thai PBS", "Facebook"] if expects_facebook else ["Thai PBS"])
    assert len(result["images"]) == (1 if collapse_collected else first_count) + int(expects_facebook)


def test_topic_photo_uses_collected_image_when_source_page_is_unavailable(monkeypatch):
    photo = "https://media.example/photo.jpg"
    monkeypatch.setattr(news_brain, "exact_article_sources", lambda _, **kwargs: [
        {"url": "https://media.example/article", "image_url": photo, "outlet": "Thai PBS"},
    ])

    def unavailable(*args, **kwargs):
        raise news.NewsImportError("source unavailable")

    monkeypatch.setattr(news, "extract_article", unavailable)
    assert news.topic_photo_urls({"url": "https://thais.com/news-330350/"}) == [(photo, "Thai PBS")]


def test_duplicate_photos_keep_clear_unwatermarked_version(monkeypatch):
    paths = ["logo_higher_resolution", "clean_low_detail", "different", "clean_sharp"]
    quality = {
        "logo_higher_resolution": (1, -2, -2400000),
        "clean_low_detail": (0, -1, -1200000),
        "different": (0, -2, -1200000),
        "clean_sharp": (0, -2, -960000),
    }
    monkeypatch.setattr(news_deep, "_remove_duplicates", lambda ranked: (ranked, []))

    def duplicate_groups(ranked):
        return [[ranked.index(path) for path in group] for group in (
            ("logo_higher_resolution", "clean_low_detail"),
            ("clean_low_detail", "clean_sharp"),
        )]

    monkeypatch.setattr(news_deep, "_ai_duplicate_groups", duplicate_groups)
    assert tuwen._preferred_distinct_pictures(paths, quality) == ["different", "clean_sharp"]


def test_all_downloaded_candidates_are_available_for_manual_review(monkeypatch, tmp_path):
    url = "https://thais.com/news-330350/"
    collected = [(f"https://media.example/p-{index}.jpg", "Thai PBS") for index in range(13)]
    paths = []
    for index in range(1, 14):
        path = tmp_path / f"image-{index}.jpg"
        Image.new("RGB", (358, 89) if index == 13 else (240, 240), "white").save(path)
        paths.append(str(path))

    monkeypatch.setattr(tuwen, "_load", lambda _: {"url": url, "title": "标题"})
    monkeypatch.setattr(tuwen, "_event_material", lambda _: {})
    monkeypatch.setattr(news, "topic_photo_urls", lambda *_, **kwargs: collected)
    monkeypatch.setattr(news, "download_images", lambda *_, **kwargs: paths)
    def screen(_, reviewable):
        assert reviewable == paths[:12]
        return {path: (0, 2) for path in paths[:6]}, {path: "水印过重" for path in paths[6:11]}, 1
    monkeypatch.setattr(tuwen, "_screen", screen)
    monkeypatch.setattr(tuwen, "_preferred_distinct_pictures", lambda approved, _: approved[:4])
    monkeypatch.setattr(tuwen, "_register_file", lambda path, *_: Path(path).stem)
    monkeypatch.setattr(tuwen, "_search_facebook_pictures", lambda *_: pytest.fail("four recommendations are enough"))

    result = tuwen._find_images(url, lambda _: None, "editor")
    assert len(result["images"]) == 4
    assert len(result["alternatives"]) == 9
    assert {item["review_note"] for item in result["alternatives"]} == {
        "同图的其他版本", "水印过重", "待人工确认", "尺寸过小",
    }
    assert len({item["path"] for item in result["images"] + result["alternatives"]}) == 13
