from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
from time import time

import pytest

from app.services import brave_image_search as brave, mobile_api, mobile_brain, mobile_tuwen, mobile_tuwen_editorial
from app.services import news, news_material_search as search, news_social_search, thais_event


def test_multilingual_mixed_search_uses_both_endpoints_and_deduplicates(monkeypatch):
    monkeypatch.setattr(brave, "_key", lambda: "fixture key")
    monkeypatch.setattr(search, "_translations", lambda *_: {
        "th": "กรุงเทพ น้ำท่วม", "zh": "曼谷洪水", "en": "Bangkok flooding",
    })
    calls = []

    def request(key, query, count, *, kind):
        calls.append((kind, query))
        if kind == "image":
            return [{"title": "Photo", "url": "https://www.thaipbs.or.th/article",
                     "properties": {"url": "https://www.thaipbs.or.th/banner.jpg"}}]
        return [
            {"title": "News video", "url": "https://youtu.be/abcdefghijk", "video": {"publisher": "Thai PBS"}},
            {"title": "Duplicate", "url": "https://www.youtube.com/watch?v=abcdefghijk&si=abc"},
            {"title": "Subscription", "url": "https://youtu.be/09876543210", "video": {"requires_subscription": True}},
            {"title": "Unsupported", "url": "https://media.example/video"},
        ]

    monkeypatch.setattr(brave, "_request", request)
    search._results.cache_clear()
    try:
        result = search.search("曼谷洪水")
        assert [item["kind"] for item in result["items"]] == ["image", "video"]
        assert result["languages"] == ["th", "zh", "en"]
        assert result["items"][1]["url"] == "https://www.youtube.com/watch?v=abcdefghijk"
        assert result["items"][1]["source"] == "Thai PBS"
        assert len(calls) == 6
        assert search.search("曼谷洪水") == result
        assert len(calls) == 6
    finally:
        search._results.cache_clear()


def test_failed_video_endpoint_still_returns_images(monkeypatch):
    monkeypatch.setattr(brave, "_key", lambda: "fixture key")

    def results(kind, *args):
        if kind == "video":
            raise brave.SearchError(429, "limit")
        return [{"url": "https://example.org/article", "properties": {"url": "https://example.org/photo.jpg"}}]

    monkeypatch.setattr(search, "_results", results)
    result = search.search("ข่าวกรุงเทพ", expand=False)
    assert len(result["items"]) == 1
    assert result["unavailable"] == ["video"]


def test_photo_download_requires_own_search_and_reuses_downloaded_copy(monkeypatch, tmp_path):
    pictures = [{"id": "fixture-image", "kind": "image", "image_url": "https://example.org/scene.jpg"}]
    path = tmp_path / "image-01.jpg"
    path.write_bytes(b"fixture")
    calls = []
    monkeypatch.setattr(search, "_pictures", search.OrderedDict())
    monkeypatch.setattr(search, "_picture_files", search.OrderedDict())
    monkeypatch.setattr(search, "search", lambda *_, **_kw: {"items": [dict(item) for item in pictures]})
    monkeypatch.setattr(news, "download_images", lambda *_a, **_kw: calls.append(1) or [str(path)])
    monkeypatch.setattr(mobile_tuwen, "_record_root", lambda: tmp_path)
    items = search.for_editor("headline", "owner")["items"]
    assert "image_url" not in items[0]
    with pytest.raises(LookupError):
        search.save_picture("other", "fixture-image")
    selected = search.save_picture("owner", "fixture-image")
    asset_key = selected["path"].rsplit("/", 1)[-1]
    assert search.save_picture("owner", "fixture-image") == selected
    assert calls == [1]
    # Reopening a draft only needs its saved file reference, even after a restart.
    search._pictures.clear()
    search._picture_files.clear()
    monkeypatch.setattr(mobile_tuwen, "_files", {})
    path.unlink()
    assert mobile_tuwen.picture_path(asset_key, "owner").read_bytes() == b"fixture"
    with pytest.raises(mobile_tuwen.api.ApiError):
        mobile_tuwen.picture_path(asset_key, "other")


def test_editor_daily_limit_is_shared_across_search_types_and_resets_at_bangkok_midnight(monkeypatch, tmp_path):
    monkeypatch.setattr(search.utils, "storage_dir", lambda *_, **_kw: tmp_path)
    monkeypatch.setattr(brave, "_key", lambda: "fixture key")
    moment = datetime(2026, 11, 29, 23, 59, tzinfo=search.BANGKOK)

    class Clock:
        @staticmethod
        def now(zone):
            return moment.astimezone(zone)

    monkeypatch.setattr(search, "datetime", Clock)
    monkeypatch.setattr(search, "_query_set", lambda *_: ["กรุงเทพมหานคร"])
    calls = []
    monkeypatch.setattr(search, "_editor_youtube_results", lambda *_: calls.append("youtube") or [])
    monkeypatch.setattr(search, "_results", lambda kind, *_: calls.append(kind) or [])

    for index in range(20):
        result = search.for_editor("Bangkok", "same-account")
        assert result["daily_limit"] == 20
        assert result["remaining_today"] == 19 - index
    with pytest.raises(search.DailySearchLimit, match="零点"):
        search.for_editor("Bangkok", "same-account")
    assert calls.count("image") == calls.count("youtube") == 20
    assert "video" not in calls
    assert search.for_editor("Bangkok", "different-account")["remaining_today"] == 19
    moment = datetime(2026, 11, 30, 0, 0, tzinfo=search.BANGKOK)
    assert search.for_editor("Bangkok", "same-account")["remaining_today"] == 19


def test_parallel_searches_cannot_exceed_one_account_limit(monkeypatch, tmp_path):
    monkeypatch.setattr(search.utils, "storage_dir", lambda *_, **_kw: tmp_path)

    def reserve(_):
        try:
            return search._reserve_search("shared-account")
        except search.DailySearchLimit:
            return None

    with ThreadPoolExecutor(max_workers=8) as pool:
        remaining = list(pool.map(reserve, range(28)))
    assert sorted(value for value in remaining if value is not None) == list(range(20))
    assert remaining.count(None) == 8


def test_article_suggestions_complete_one_published_term_without_spending_search_quota(monkeypatch):
    published = "สตม. บุกเชียงใหม่ แก๊งคอลเซ็นเตอร์"
    variants = ["เชียงใหม่ แก๊งคอลเซ็นเตอร์", "ตรวจคนเข้าเมือง เชียงใหม่ คอลเซ็นเตอร์"]
    title = "泰国移民局在清迈打击呼叫中心团伙"
    material = {"keywords": [published]}
    calls = []

    def ask(prompt, **kwargs):
        calls.append(prompt)
        return {"thai_keywords": [published, variants[0], "中文词组", variants[1]]}

    monkeypatch.setattr(mobile_tuwen, "SITE_HOST", "thais.com")
    monkeypatch.setattr(mobile_tuwen_editorial, "_ask", ask)
    monkeypatch.setattr(news_social_search, "_cache", {})
    monkeypatch.setattr(search, "_reserve_search", lambda *_: pytest.fail("Keyword suggestions are not searches"))
    assert [row["keyword"] for row in mobile_tuwen._article_searches(material, title)] == [published]
    for _ in range(2):
        suggestions = mobile_tuwen._article_searches(material, title, complete=True)
        assert [row["keyword"] for row in suggestions] == [published, *variants]
    assert len(calls) == 1 and published in calls[0]


def test_article_suggestions_preserve_published_term_on_generation_failure(monkeypatch):
    published = "สตม. บุกเชียงใหม่ แก๊งคอลเซ็นเตอร์"
    monkeypatch.setattr(news_social_search, "_cache", {})

    def unavailable(*args, **kwargs):
        raise TimeoutError

    monkeypatch.setattr(mobile_tuwen_editorial, "_ask", unavailable)
    assert news_social_search.keywords("清迈电诈团伙", [published], complete=True) == [published]


def test_article_search_uses_published_thai_terms_for_both_media_and_filters_other_events(monkeypatch):
    url = "https://thais.com/news-382721/"
    terms = ["ตำรวจท่องเที่ยวเชียงใหม่ จับชายจีน อายุ 25 ปี", "เชียงใหม่ ชายจีน ไม่มีหนังสือเดินทาง",
             "จับชายจีน ไม่มีพาสปอร์ต เชียงใหม่"]
    monkeypatch.setattr(brave, "_key", lambda: "fixture key")
    monkeypatch.setattr(thais_event, "load", lambda value: {"keywords": terms} if value == url else {})
    monkeypatch.setattr(news_social_search, "_cache", {})
    monkeypatch.setattr(search, "_translations", lambda *_: pytest.fail("Article already has published Thai terms"))
    monkeypatch.setattr(mobile_tuwen_editorial, "_ask", lambda *_a, **_kw: pytest.fail("Three published terms already exist"))
    charges = []
    monkeypatch.setattr(search, "_reserve_search", lambda owner: charges.append(owner) or 19)
    calls = []

    def results(kind, query, *_):
        calls.append((kind, query))
        assert kind == "image"
        return [{"title": "ตำรวจท่องเที่ยวเชียงใหม่ จับชายจีน", "url": "https://www.thaipbs.or.th/article",
                 "properties": {"url": "https://www.thaipbs.or.th/image.jpg"}}]

    def youtube(query, _bucket):
        calls.append(("youtube", query))
        return [
            {"title": "YouTube is not currently available on this device.", "url": "https://youtu.be/12345678901"},
            {"title": "ครอบครัวชาวเชียงใหม่ ตามหาคนหาย 2 ราย", "url": "https://youtu.be/abcdefghijk"},
            {"title": "ตำรวจท่องเที่ยวเชียงใหม่ จับชายจีน อายุ 25 ปี", "url": "https://youtu.be/ABCDEFGHIJK"},
        ]

    def review(title, packet):
        import json
        candidates = json.loads(packet)
        assert len(candidates) == 3
        assert all("not currently available" not in item["title"] for item in candidates)
        return {item["id"] for item in candidates if "จับชายจีน" in item["title"]}

    monkeypatch.setattr(search, "_results", results)
    monkeypatch.setattr(search, "_editor_youtube_results", youtube)
    monkeypatch.setattr(search, "_review_article", review)
    result = search.for_editor("清迈旅游警察逮捕一名25岁中国籍男子", "editor", article_url=url)
    assert set(calls) == {(kind, query) for kind in ("image", "youtube") for query in terms}
    assert result["queries"] == terms and result["languages"] == ["th"] * len(terms)
    assert result["items"][1]["url"] == "https://www.youtube.com/watch?v=ABCDEFGHIJK"
    assert charges == ["editor"] and result["remaining_today"] == 19


def test_editor_article_shows_three_confirmed_youtube_videos(monkeypatch):
    import json

    query = "ทักษิณ ชินวัตร คำพิพากษาศาลอุทธรณ์ มาตรา 112"
    monkeypatch.setattr(search, "article_queries", lambda *_, **_kw: [query])
    monkeypatch.setattr(thais_event, "load", lambda *_: {})
    monkeypatch.setattr(brave, "_key", lambda: "fixture key")
    charges = []
    monkeypatch.setattr(search, "_reserve_search", lambda owner: charges.append(owner) or 19)

    def video(code, title, description=""):
        return {"url": f"https://www.youtube.com/watch?v={code}", "title": title, "description": description}

    latest = [video(str(i) * 11, f"ศาลอุทธรณ์ {i}", "2 ธันวาคม") for i in range(1, 6)]
    old = video("01234567890", "ศาลอาญา 22 ส.ค. 68")
    monkeypatch.setattr(search, "_results", lambda *_: [])

    def youtube(term, _bucket):
        assert term == query
        return [*latest, old, latest[0]]

    def review(_title, rows):
        items = json.loads(rows)
        assert len(items) == 6  # duplicate URL appears only once in the review
        return {row["id"] for row in items if row["snippet"] == "2 ธันวาคม"}

    monkeypatch.setattr(search, "_editor_youtube_results", youtube)
    monkeypatch.setattr(search, "_review_article", review)
    result = search.for_editor("上诉法院维持他信无罪判决", "editor", article_url="https://thais.com/news-391884/")
    assert [item["url"] for item in result["items"]] == [row["url"] for row in latest[:3]]
    assert charges == ["editor"]


def test_editor_keeps_photo_search_when_official_youtube_is_unavailable(monkeypatch):
    monkeypatch.setattr(search, "article_queries", lambda *_, **_kw: ["ข่าวกรุงเทพ"])
    monkeypatch.setattr(brave, "_key", lambda: "fixture key")
    monkeypatch.setattr(search, "_reserve_search", lambda *_: 19)
    def images(kind, *_):
        assert kind == "image"
        return [{"title": "新闻现场", "url": "https://thais.com/news-1/",
                 "properties": {"url": "https://thais.com/images/test.jpg"}}]

    monkeypatch.setattr(search, "_results", images)

    def unavailable(*_):
        raise TimeoutError

    monkeypatch.setattr(search, "_editor_youtube_results", unavailable)
    monkeypatch.setattr(search, "_review_article", lambda *_: {1})
    result = search.for_editor("新闻", "editor", article_url="https://thais.com/news-1/")
    assert [item["kind"] for item in result["items"]] == ["image"]
    assert result["unavailable"] == ["video"]


def test_article_search_with_no_thai_terms_does_not_charge_or_search(monkeypatch):
    monkeypatch.setattr(brave, "_key", lambda: "fixture key")
    monkeypatch.setattr(search, "article_queries", lambda *_, **_kw: [])
    monkeypatch.setattr(search, "_reserve_search", lambda *_: pytest.fail("No search was made"))
    assert search.for_editor("清迈新闻", "editor", article_url="") == {
        "configured": True, "items": [], "queries": [],
    }


def test_article_search_shows_published_reference_photo_when_index_has_no_matches(monkeypatch):
    url = "https://thais.com/news-397024/"
    reference_url = "https://www.dailynews.co.th/news/6411354/"
    image_url = "https://www.dailynews.co.th/wp-content/uploads/2026/12/photo.jpg"
    terms = ["เสียง ปีปิง ครูมวยจีน", "ตม. เพิกถอนวีซ่า เสียง ปีปิง", "ค่ายมวย บางบ่อ สมุทรปราการ ครูมวยจีน"]
    monkeypatch.setattr(thais_event, "load", lambda *_: {"post_id": "397024", "keywords": terms,
        "sources": [{"url": reference_url, "publisher": "Daily News"}]})
    monkeypatch.setattr(search, "search", lambda *_, **_kw: {"items": [], "queries": terms, "remaining_today": 18})
    monkeypatch.setattr(news, "_fetch", lambda source, **_kw: (b"source report", source))
    monkeypatch.setattr(news, "parse_article_html", lambda *_, **_kw: {
        "title": "ถอนวีซ่าครูมวยชาวจีน", "image_urls": [image_url, image_url],
    })
    monkeypatch.setattr(search, "_pictures", search.OrderedDict())
    search._reference_photos.cache_clear()
    try:
        for owner in ("editor-one", "editor-two"):
            result = search.for_editor("泰国撤销中国拳师签证", owner, article_url=url)
            assert result["queries"] == terms and result["remaining_today"] == 18
            assert len(result["items"]) == 1
            photo = result["items"][0]
            assert photo["url"] == reference_url and photo["thumbnail"] == image_url
            assert photo["source"] == "Daily News" and "image_url" not in photo
            assert search._pictures[(owner, photo["id"])][1] == image_url
    finally:
        search._reference_photos.cache_clear()


def test_article_search_recovers_original_picture_from_cited_article_metadata(monkeypatch):
    url = "https://thais.com/news-404595/"
    source = "https://www.fm91bkk.com/newsarticle/83220"
    photo = "https://www.fm91bkk.com/upload/ratchada.webp"
    headline = "บุกตรวจบริษัทไลฟ์สดย่านรัชดา"
    monkeypatch.setattr(thais_event, "load", lambda *_: {"post_id": "404595",
        "sources": [{"url": source, "publisher": "FM91", "title": headline}]})
    html = f'<meta property="og:type" content="article"><meta property="og:url" content="{source}">' \
        f'<meta property="og:image" content="{photo}"><div class="load-des">No standard body</div>'
    monkeypatch.setattr(news, "_fetch", lambda *_, **_kw: (html.encode(), source))
    search._reference_photos.cache_clear()
    try:
        item, = search._reference_photos(url, 0)
        assert (item["thumbnail"], item["url"], item["title"], item["source"]) == (photo, source, headline, "FM91")
    finally:
        search._reference_photos.cache_clear()


def test_article_keywords_and_rotated_search_use_cited_event_context(monkeypatch):
    title = "曼谷拉差达直播公司7名外籍员工无证工作"
    url = "https://thais.com/news-404595/"
    broad = ["กรมการจัดหางาน รัชดา ไลฟ์สด", "ใบอนุญาตทำงาน รัชดา", "วีเจไลฟ์สด สุทธิสาร"]
    precise = ["บุกตรวจบริษัทไลฟ์สดย่านรัชดา", "บริษัทไลฟ์สด รัชดา จีน เมียนมา", "รัชดา คนจีน 6 ราย ลอบทำงาน"]
    material = {"post_id": "404595", "keywords": broad, "sources": [{"title": precise[0]}]}
    monkeypatch.setattr(thais_event, "load", lambda *_: material)
    monkeypatch.setattr(mobile_tuwen, "SITE_HOST", "thais.com")
    monkeypatch.setattr(mobile_api, "_article_preview", lambda _: {"title": title})

    def ask(prompt, **_kw):
        assert precise[0] in prompt
        return {"thai_keywords": precise}

    monkeypatch.setattr(mobile_tuwen_editorial, "_ask", ask)
    monkeypatch.setattr(news_social_search, "_cache", {})
    assert [r["keyword"] for r in mobile_tuwen._article_searches(material, title, complete=True)] == precise
    assert search.article_queries(title, url) == precise

    searches = []
    monkeypatch.setattr(brave, "_key", lambda: "fixture key")
    monkeypatch.setattr(search, "_reserve_search", lambda owner: 19)
    monkeypatch.setattr(search, "_results", lambda kind, word, *_: searches.append((kind, word)) or [])
    monkeypatch.setattr(search, "_editor_youtube_results", lambda word, *_: searches.append(("youtube", word)) or [
        {"title": word, "url": "https://youtu.be/abcdefghijk"},
    ])
    monkeypatch.setattr(search, "_reference_photos", lambda *_: pytest.fail("Explicit searches use the chosen phrase"))

    def review(context, _candidates):
        assert context == title
        return {1}

    monkeypatch.setattr(search, "_review_article", review)
    for word in (precise[1], precise[2], precise[0]):
        result = search.for_editor(word, "editor", article_url=url, selected_query=word)
        assert result["queries"] == [word]
        assert [item["title"] for item in result["items"]] == [word]
        assert sorted(searches) == [("image", word), ("youtube", word)]
        searches.clear()


def test_article_video_review_failure_does_not_return_unverified_links(monkeypatch):
    monkeypatch.setattr(brave, "_key", lambda: "fixture key")
    monkeypatch.setattr(search, "_results", lambda *_: [
        {"title": "เชียงใหม่ จับชายจีน", "url": "https://youtu.be/abcdefghijk"},
    ])

    def unavailable(*_):
        raise TimeoutError

    monkeypatch.setattr(search, "_review_article", unavailable)
    result = search.search("清迈新闻", kinds=("video",), article=["เชียงใหม่ จับชายจีน"])
    assert result["items"] == [] and result["unavailable"] == ["video"]


@pytest.mark.parametrize("article_url", [None, "https://thais.com/news-1/"])
def test_editor_ignores_all_third_party_video_search_results(monkeypatch, article_url):
    import json

    query = "ข่าวเชียงใหม่"
    indexed = [
        {"title": "TikTok original", "url": "https://www.tiktok.com/@thai/video/7709540648172408084"},
        {"title": "TikTok short link", "url": "https://vt.tiktok.com/ABCDEFG/"},
        {"title": "YouTube index result", "url": "https://youtu.be/abcdefghijk"},
        {"title": "Facebook index result", "url": "https://www.facebook.com/watch/?v=12345"},
    ]
    monkeypatch.setattr(brave, "_key", lambda: "fixture key")
    monkeypatch.setattr(search, "_reserve_search", lambda *_: 19)
    monkeypatch.setattr(search, "_query_set", lambda *_: [query])
    monkeypatch.setattr(search, "article_queries", lambda *_, **_kw: [query])
    monkeypatch.setattr(search, "_editor_youtube_results", lambda *_: [
        {"title": "Direct YouTube result", "url": "https://youtu.be/ABCDEFGHIJK"},
    ])
    calls = []

    def results(kind, term, *_):
        calls.append((kind, term))
        return indexed if kind == "video" else []

    def review(_, packet):
        candidates = json.loads(packet)
        assert all("TikTok" not in row["title"] for row in candidates)
        return {row["id"] for row in candidates}

    monkeypatch.setattr(search, "_results", results)
    monkeypatch.setattr(search, "_review_article", review)
    result = search.for_editor(query, "editor", article_url=article_url)
    assert [item["url"] for item in result["items"]] == ["https://www.youtube.com/watch?v=ABCDEFGHIJK"]
    assert calls == [("image", query)]
    assert result["unavailable"] == []


def test_legacy_article_sheet_uses_platform_search_and_general_search_remains_available(monkeypatch):
    from starlette.applications import Starlette
    from starlette.testclient import TestClient

    title, url = "清迈旅游警察逮捕一名25岁中国籍男子", "https://thais.com/news-382721/"

    async def editor(_):
        return {"employee_id": "fixture"}

    monkeypatch.setattr(mobile_api, "_user", editor)
    monkeypatch.setattr(mobile_brain.brain, "configured", lambda: True, raising=False)
    monkeypatch.setattr(mobile_brain.brain, "browsing_workspace", lambda: "th", raising=False)
    monkeypatch.setattr(mobile_brain.brain, "editor_configured", lambda: True, raising=False)
    monkeypatch.setattr(mobile_api, "_article_cache", {url: (time(), {"title": title, "url": url})})
    monkeypatch.setattr(search, "for_editor", lambda text, owner, *, article_url=None, **kw: {"url": article_url, **kw})
    client = TestClient(Starlette(routes=mobile_brain.routes))
    route = f"{mobile_api.PREFIX}/brain/materials"
    assert client.post(route, json={"text": title}).status_code == 410
    assert client.post(route, json={"text": title, "article_keywords": False}).json()["url"] is None
    assert client.post(route, json={"text": title, "article_keywords": True, "article_url": url}).status_code == 410
    assert client.post(route, json={"text": "เชียงใหม่ จับชายจีน", "article_keywords": False,
                                    "article_url": url}).status_code == 410


def test_edited_keyword_still_uses_youtube_when_the_index_is_unavailable(monkeypatch):
    phrase = "เชียงแสน ชาวจีน 860 วัน"
    charges = []
    monkeypatch.setattr(brave, "_key", lambda: "")
    monkeypatch.setattr(search, "_query_set", lambda *_: [phrase])
    monkeypatch.setattr(search, "_reserve_search", lambda owner: charges.append(owner) or 19)

    def youtube(query, _bucket):
        assert query == phrase
        return [{"title": "News report", "url": "https://youtu.be/ABCDEFGHIJK"}]

    monkeypatch.setattr(search, "_editor_youtube_results", youtube)
    result = search.for_editor(phrase, "editor")
    assert [item["url"] for item in result["items"]] == ["https://www.youtube.com/watch?v=ABCDEFGHIJK"]
    assert result["unavailable"] == ["image"]
    assert charges == ["editor"]


@pytest.mark.parametrize("status", [200, 403])
def test_editor_search_uses_official_youtube_api_when_configured(monkeypatch, tmp_path, status):
    phrase = "กรมการจัดหางาน รัชดา ไลฟ์สด"
    api_key = "fixture-api-key"
    key_file = tmp_path / "search.key"
    key_file.write_text(api_key, encoding="ascii")
    monkeypatch.setattr(search, "YOUTUBE_KEY_FILE", key_file)
    monkeypatch.setattr(brave, "_key", lambda: "")
    monkeypatch.setattr(search, "_reserve_search", lambda _: 19)
    monkeypatch.setattr(search, "_translations", lambda *_: {})
    calls = []

    def request(url, *, params, headers, timeout, allow_redirects):
        assert url == "https://youtube.googleapis.com/youtube/v3/search"
        assert headers["X-Goog-Api-Key"] == api_key
        assert params["q"] == phrase
        assert params["relevanceLanguage"] == "th"
        assert params["regionCode"] == "TH"
        assert params["type"] == "video"
        assert allow_redirects is False
        calls.append(params["q"])
        response = search.requests.Response()
        response.status_code = status
        response._content = json.dumps({"items": [{
            "id": {"videoId": "ABCDEFGHIJK"},
            "snippet": {"title": "News &amp; interviews", "channelTitle": "Thai news channel",
                        "thumbnails": {"medium": {"url": "https://i.ytimg.com/vi/ABCDEFGHIJK/mqdefault.jpg"}}},
        }]}).encode()
        response._content_consumed = True
        return response

    monkeypatch.setattr(search.requests, "get", request)
    search._editor_youtube_results.cache_clear()
    try:
        result = search.for_editor(phrase, "editor")
        assert calls == [phrase]
        if status == 403:
            assert result["items"] == []
            assert result["unavailable"] == ["image", "video"]
        else:
            assert result["unavailable"] == ["image"]
            item, = result["items"]
            assert item["url"] == "https://www.youtube.com/watch?v=ABCDEFGHIJK"
            assert item["source"] == "Thai news channel"
            assert item["title"] == "News & interviews"
            assert item["thumbnail"] == "https://i.ytimg.com/vi/ABCDEFGHIJK/mqdefault.jpg"
    finally:
        search._editor_youtube_results.cache_clear()


def test_article_checks_youtube_candidates_from_later_keywords(monkeypatch):
    terms = ["ข่าวเชียงแสน", "เชียงแสน ชาวจีน 860 วัน", "บ้านสบคำ เชียงแสน"]
    monkeypatch.setattr(brave, "_key", lambda: "fixture key")
    monkeypatch.setattr(search, "article_queries", lambda *_, **_kw: terms)
    monkeypatch.setattr(search, "_reserve_search", lambda *_: 19)
    monkeypatch.setattr(search, "_results", lambda *_: [])
    calls = []

    def youtube(query, _bucket):
        calls.append(query)
        if query == terms[0]:
            return [{"title": "Unrelated", "url": f"https://youtu.be/{str(index) * 11}"} for index in range(8)]
        if query == terms[1]:
            return [{"title": "Same event", "url": "https://youtu.be/ABCDEFGHIJK"}]
        raise TimeoutError

    def review(_, payload):
        return {row["id"] for row in json.loads(payload) if row["title"] == "Same event"}

    monkeypatch.setattr(search, "_editor_youtube_results", youtube)
    monkeypatch.setattr(search, "_review_article", review)
    result = search.for_editor("清盛新闻", "editor", article_url="https://thais.com/news-1/")
    assert set(calls) == set(terms)
    assert [item["title"] for item in result["items"]] == ["Same event"]
    assert result["unavailable"] == []
