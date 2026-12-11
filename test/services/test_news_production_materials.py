import time

import pytest

from app.models.schema import VideoParams
from app.services import news, news_country, news_deep, news_material_search, news_quick_footage, news_visuals, task


ARTICLE = {
    "url": "https://thais.com/news-123/",
    "title": "曼谷市政府公布同一事件通报",
    "text": "新闻原文。",
    "published_date": "2026-12-01",
    "image_urls": ["https://media.example.org/original.jpg"],
}
VIDEO = {"kind": "video", "url": "https://www.youtube.com/watch?v=ABCDEFGHIJK",
         "title": "现场通报", "source": "Thai PBS"}
PHOTO = {"kind": "image", "image_url": "https://media.example.org/scene.jpg"}


def test_production_uses_native_keywords_and_one_shared_search(monkeypatch, tmp_path):
    monkeypatch.setattr(news_material_search, "production_configured", lambda: True)
    monkeypatch.setattr(news_material_search.utils, "task_dir", lambda _: str(tmp_path))
    (tmp_path / "news-owner").write_text("6600001")
    monkeypatch.setattr(news_material_search, "article_queries",
                        lambda *_: pytest.fail("Published Thai keywords should be reused"))
    requests = []

    def search(title, **kwargs):
        requests.append((title, kwargs))
        return {"items": [VIDEO, PHOTO]}

    monkeypatch.setattr(news_material_search, "search", search)
    leads = news_material_search.production_leads(
        ARTICLE, lambda _: None, hints=["กรุงเทพ แถลงข่าว", "曼谷"], task_id="job",
    )
    assert leads == [VIDEO, PHOTO]
    assert requests == [(ARTICLE["title"], {
        "kinds": ("video", "image"), "owner": "6600001", "article": ["กรุงเทพ แถลงข่าว"],
        "include_youtube": False, "official_youtube": True,
    })]

    def limited(*_, **__):
        raise news_material_search.DailySearchLimit

    messages = []
    monkeypatch.setattr(news_material_search, "search", limited)
    assert news_material_search.production_leads(
        ARTICLE, messages.append, hints=["กรุงเทพ แถลงข่าว"], task_id="job",
    ) == []
    assert "20次" in messages[-1]


@pytest.mark.parametrize("workspace", ["damanews.com", "yuenan.com"])
def test_production_brave_is_thai_only(monkeypatch, workspace):
    monkeypatch.setattr(news_country, "SITE_HOST", workspace)
    monkeypatch.setattr(news_material_search.brave, "_key", lambda: pytest.fail("Brave must not be accessed"))
    assert news_material_search.production_leads(ARTICLE, lambda _: None) == []


@pytest.mark.parametrize("video_available", [True, False])
def test_quick_discovers_materials_before_narration_and_renders_mixed(
    monkeypatch, tmp_path, video_available,
):
    monkeypatch.setattr(news, "SITE_HOST", "thais.com")
    monkeypatch.setattr(news, "extract_article", lambda *_args, **_kwargs: ARTICLE)
    order = []
    media = tmp_path / "approved-scene.mp4"
    media.touch()

    def leads(article, _progress, **_):
        assert article == ARTICLE
        order.append("search")
        return [VIDEO, PHOTO]

    def verify(_task, article, _leads, _progress):
        assert article["text"] == ARTICLE["text"]
        order.append("verify video")
        return [str(media)] if video_available else []

    def download(article):
        return ["scene.jpg"] if article["image_urls"] == [PHOTO["image_url"]] else ["original.jpg"]

    def draft(article, *_args, **_kwargs):
        assert article["text"] == ARTICLE["text"]
        assert VIDEO["url"] not in str(article)
        order.append("write")
        return "已核对的口播。"

    def review(_article, images, *_args, **_kwargs):
        assert images == ["original.jpg", "scene.jpg"]
        return images

    monkeypatch.setattr(news_material_search, "production_leads", leads)
    monkeypatch.setattr(news_quick_footage, "for_production", verify)
    monkeypatch.setattr(news, "download_images", download)
    monkeypatch.setattr(news, "distinct_article_images", lambda images: images)
    monkeypatch.setattr(news, "draft_script", draft)
    monkeypatch.setattr(news.news_images, "select_news_images", review)
    monkeypatch.setattr(news, "_display_news_title", lambda *_: ARTICLE["title"])
    monkeypatch.setattr(news, "_prepare_cover_and_title", lambda title, _script, images, **_: (images, title))
    monkeypatch.setattr(news, "prepare_cards", lambda _article, images, _date: [
        {"provider": "local", "url": image, "duration": 0} for image in images
    ])
    monkeypatch.setattr(news, "cover_or_none", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(task.sm.state, "update_task", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(task.sm.state, "patch_task", lambda *_args, **_kwargs: None)
    params = VideoParams(video_subject=ARTICLE["title"], news_source_url=ARTICLE["url"],
                         video_source="local", news_visual_effects=True)
    prepared = news.prepare_video_params(params, task_id="job")
    assert order == ["search", "verify video", "write"]

    def render(_task, images, _duration, *, footage_files, **_):
        assert [image.url for image in images] == ["original.jpg", "scene.jpg"]
        assert footage_files == ([str(media)] if video_available else [])
        return "timeline.mp4"

    monkeypatch.setattr(news_visuals, "render_news_visuals", render)
    assert task.get_video_materials("job", prepared, [], 30) == ["timeline.mp4"]


@pytest.mark.parametrize("kind", ["deep", "brief"])
def test_deep_and_brief_find_materials_before_writing(monkeypatch, kind):
    steps = dict(news_deep._STEP_FUNCTIONS)
    seen = []
    record = {"url": ARTICLE["url"], "done": [], "created": time.time()}
    monkeypatch.setattr(news_deep, "_load_cache", lambda *_: record)
    monkeypatch.setattr(news_deep, "_save_cache", lambda *_: None)
    monkeypatch.setattr(news_deep, "_log_step", lambda *_: None)
    monkeypatch.setattr(news_deep, "script_rules_version", lambda _: "test")

    def search(article, _report, *, hints, task_id):
        assert article == ARTICLE and task_id == "job"
        assert hints == ["กรุงเทพ แถลงข่าว"]
        seen.append("Brave")
        return [VIDEO, PHOTO]

    def write(data, _report):
        assert data["kind"] == kind and data["production_leads"] == [VIDEO, PHOTO]
        assert data["article"] == ARTICLE
        assert data["target_duration"] == (120 if kind == "deep" else 45)
        seen.append("script")
        raise news_deep.DeepResearchError("stop after ordering check")

    for key in ("queries", "search", "filter", "translate", "related"):
        steps[key] = lambda *_: ({}, "")
    steps["write"] = write
    steps["read"] = lambda *_: ({"article": ARTICLE, "social_queries": ["กรุงเทพ แถลงข่าว"]}, "")
    monkeypatch.setattr(news_deep, "_STEP_FUNCTIONS", steps)
    monkeypatch.setattr(news_material_search, "production_leads", search)
    params = VideoParams(video_subject=ARTICLE["title"], news_source_url=ARTICLE["url"],
                         news_deep=True, news_deep_kind=kind, news_duration_seconds=45)
    with pytest.raises(news_deep.DeepResearchError, match="stop after ordering check"):
        news_deep.prepare_deep_params(params, task_id="job")
    assert seen == ["Brave", "script"]
