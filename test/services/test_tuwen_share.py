import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from PIL import Image

from app.services import mobile_tuwen as tuwen, mobile_tuwen_editorial as editorial, news


def test_tuwen_feed_reports_the_editors_of_each_article(tmp_path, monkeypatch):
    from app.models.const import TASK_STATE_COMPLETE, TASK_STATE_FAILED, TASK_STATE_PROCESSING
    from app.services import news_site_sections

    url = "https://thais.com/news-100/"
    other_url = "https://thais.com/news-200/"
    for tail, state in [("01", TASK_STATE_COMPLETE), ("02", TASK_STATE_PROCESSING), ("03", TASK_STATE_FAILED)]:
        folder = tmp_path / tail
        folder.mkdir()
        (folder / "news-owner").write_text("MK-66123" + tail)
        (folder / "news-job-request.json").write_text(json.dumps({"news_source_url": url}))
        (folder / "news-job-status.json").write_text(json.dumps({"state": state}))
        if state == TASK_STATE_COMPLETE:
            (folder / "final-1.mp4").write_bytes(b"rendered video")
    data = {"sections": [{"id": "huaren", "items": [
        {"url": url, "title": "曼谷新闻"}, {"url": other_url, "title": "其他新闻"},
    ]}]}
    monkeypatch.setattr(tuwen, "SITE_HOST", "thais.com")
    monkeypatch.setattr(news_site_sections, "read_archives", lambda *args: {})
    monkeypatch.setattr(tuwen.api, "_feeds", lambda refresh: data)
    monkeypatch.setattr(tuwen.api, "_tasks_root", lambda: tmp_path)
    monkeypatch.setattr(tuwen, "_cover_urls", lambda ids: {})
    names = {"MK-6612301": "安妮", "MK-6612302": "Jon"}

    edited, other = tuwen._feed(False, names=names.get)["sections"][0]["items"]

    assert edited["edited_by_tails"] == ["安妮"]
    assert edited["editing_by_tails"] == ["Jon"]
    assert other["edited_by_tails"] == []
    assert other["editing_by_tails"] == []
    assert tuwen._feed(False)["sections"][0]["items"][0]["edited_by_tails"] == ["01"]


def test_industry_investment_uses_the_thai_publisher_archive(monkeypatch, tmp_path):
    from app.services import news_site_sections as sections
    from app.services.news_feed_cache import FeedCache

    category = sections.INDUSTRY_INVESTMENT
    archive_url = "https://thais.com/economic/industry-investment/"
    post_url = "https://thais.com/news-389781/"

    def fetch(url, **kwargs):
        assert url == archive_url
        assert kwargs["news_source"]
        return f"""<article class="news-row">
          <h2><a href="{post_url}">泰国公布实际投资数据</a></h2>
          <time datetime="2026-12-01T12:25:47+00:00"></time>
        </article>""".encode(), url

    monkeypatch.setattr(news, "_fetch", fetch)
    monkeypatch.setattr(sections, "_caches", {("thais.com", category): FeedCache()})
    source_feed = {"fetched_at": "2026-12-02T00:00:00+00:00", "sections": []}
    data = sections.merge_archives(source_feed, "thais.com")
    assert data["sections"][0]["name"] == "产业与投资"
    assert sections.merge_archives(source_feed, "yuenan.com")["sections"] == []
    assert sections.merge_archives(source_feed, "damanews.com")["sections"] == []

    monkeypatch.setattr(sections, "read_archives", lambda *args: {})
    monkeypatch.setattr(tuwen, "SITE_HOST", "thais.com")
    monkeypatch.setattr(tuwen.api, "_feeds", lambda refresh: data)
    monkeypatch.setattr(tuwen.api, "_tasks_root", lambda: tmp_path)
    monkeypatch.setattr(tuwen, "_cover_urls", lambda ids: {389781: "https://img.thais.com/boi.jpg"})
    tab = next(row for row in tuwen._feed(False)["sections"] if row["id"] == category)
    assert tab["error"] == ""
    assert tab["items"][0]["url"] == post_url
    assert tab["items"][0]["topic"] == "产业与投资"
    assert tab["items"][0]["image"].startswith("/article/images/")


def test_thai_copy_uses_gregorian_years_in_new_and_saved_drafts(monkeypatch):
    monkeypatch.setattr(tuwen, "SITE_HOST", "thais.com")
    monkeypatch.setattr(editorial, "_ask", lambda *a, **kw: {
        "title": "2492年首演",
        "paragraphs": ["活动于2492年11月15日首次举办。2569年再次举办，现场有2492人。"],
        "tags": ["2492年首演"],
    })
    result = tuwen._write_copy(editorial, "标题", "原材料", "", lambda _: None, "platform")
    assert result["title"] == "1949年首演"
    assert result["body"] == "活动于1949年11月15日首次举办。2026年再次举办，现场有2492人。"
    assert result["tags"] == ["1949年首演"]
    saved = tuwen._calendar_copy({"format": "platform", "title": "2492年首演",
                                 "body": "持续约2492年。", "tags": []})
    assert (saved["title"], saved["body"]) == ("1949年首演", "持续约2492年。")
    assert news.normalize_news_narration("佛历2492年11月15日首演，2026年重演。") == "1949年11月15日首演，2026年重演。"


def test_article_search_prioritizes_distinct_editorial_keywords():
    terms = tuwen._article_searches(
        {"keywords": ["ตำรวจไทย", "ตำรวจไทย", "กรุงเทพ", "นักท่องเที่ยว", "unused"]}, "曼谷游客"
    )
    assert [row["keyword"] for row in terms] == ["ตำรวจไทย", "กรุงเทพ", "นักท่องเที่ยว"]
    for row in terms:
        for platform, host in [("tiktok", "www.tiktok.com"), ("facebook_posts", "www.facebook.com")]:
            url = urlsplit(row[platform])
            assert url.scheme == "https" and url.hostname == host
            assert parse_qs(url.query)["q"] == [row["keyword"]]


def test_article_search_can_extract_three_terms_without_editorial_keywords(monkeypatch):
    monkeypatch.setattr(editorial, "_ask", lambda *a, **kw: {"thai_keywords": ["นักศึกษาจีน สูญหาย", "กรุงเทพ สนามบิน", "ตำรวจ ตามหานักศึกษา"]})
    terms = tuwen._article_searches({}, "曼谷警方调查机场中国留学生失联事件")
    assert len({row["keyword"] for row in terms}) == 3
    assert all(tuwen._THAI_SCRIPT.search(row["keyword"]) for row in terms)


@pytest.mark.parametrize("thai_remains", [False, True])
def test_platform_copy_retries_thai_spelling_without_guessing_chinese_name(monkeypatch, thai_remains):
    prompts = []
    text = "这名中国籍男子已被移交移民局处理。"
    def ask(prompt, **_):
        prompts.append(prompt)
        return {"title": "曼谷警方拘捕一名中国籍男子",
                "paragraphs": ["ตำรวจจับนายหลิว"] if len(prompts) == 1 or thai_remains else [text],
                "tags": ["泰国新闻", "นักท่องเที่ยว"]}

    monkeypatch.setattr(tuwen, "SITE_HOST", "thais.com")
    monkeypatch.setattr(editorial, "_ask", ask)
    args = (editorial, "新闻标题", "原材料：นายหลิว；中文姓氏未确认。", "", lambda _: None, "platform")
    if thai_remains:
        with pytest.raises(tuwen.api.ApiError, match="未处理的泰文"):
            tuwen._write_copy(*args)
    else:
        result = tuwen._write_copy(*args)
        assert result["body"] == text and result["tags"] == ["泰国新闻"]
    assert len(prompts) == 2 and all("禁止猜写姓氏或全名" in prompt for prompt in prompts)


def test_generated_share_cover_has_separate_owner_and_reuses_cached_result(tmp_path, monkeypatch):
    monkeypatch.setattr(tuwen, "_record_root", lambda: tmp_path)
    def render(title, photo, tag):
        assert title == "曼谷新闻" and photo is None and tag == "图文"
        file = tmp_path / "render.jpg"
        Image.new("RGB", (8, 8), "white").save(file)
        return str(file)

    monkeypatch.setattr(news, "make_news_cover", render)
    result = tuwen._share_cover("editor-a", "曼谷新闻", "")
    assert tuwen._share_cover("editor-a", "曼谷新闻", "") == result
    key = result["path"].rsplit("/", 1)[-1]
    assert Path(tuwen.picture_path(key, "editor-a")).is_file()
    with pytest.raises(tuwen.api.ApiError):
        tuwen._share_cover("editor-b", "曼谷新闻", result["path"])
