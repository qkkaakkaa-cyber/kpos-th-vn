import json
from unittest.mock import patch
from concurrent.futures import Future
from threading import Event

from streamlit.testing.v1 import AppTest

from app.services import news, news_feed
from app.ui import news as news_ui


def test_hot_ranking_preserves_order_deduplicates_and_rejects_external_links():
    content = '''<main data-hot-page data-ranking-snapshot="123">
    <section id="hot-day"><ol>
    <li class="tn-hot-item"><h3><a href="https://thais.com/news-9/">热榜第一</a></h3><span class="tn-hot-media">12家媒体</span><time datetime="2026-10-22T12:24:50+00:00"></time></li>
    <li class="tn-hot-item"><h3><a href="https://thais.com/news-9/">重复</a></h3></li>
    <li class="tn-hot-item"><h3><a href="https://thais.com.evil.test/news-8/">外站</a></h3></li>
    <li class="tn-hot-item"><h3><a href="https://thais.com/news-3/">热榜第二</a></h3></li>
    </ol></section><aside id="hot-week"><li class="tn-hot-item"><h3><a href="https://thais.com/news-2/">周榜</a></h3></li></aside></main>'''
    result = news_feed.parse_hot_page(content)
    assert [row["url"] for row in result["day"]] == [
        "https://thais.com/news-9/", "https://thais.com/news-3/"
    ]
    assert result["day"][0]["media"] == "12家媒体"
    assert result["week"][0]["title"] == "周榜"
    assert result["updated_at"] == "123"
    assert news_ui._feed_date(result["day"][0]["date"]) == "10-22 19:24"


def test_huaren_uses_published_category_and_strips_title_markup():
    assert "categories=379" in news_feed.HUAREN_URL
    assert "status=publish" in news_feed.HUAREN_URL
    posts = [
        {"link": "https://thais.com/news-9/", "date": "2026-10-22T20:00:00", "title": {"rendered": "<b>华人</b> &amp; 泰国"}},
        {"link": "http://127.0.0.1/", "date": "2026-10-22", "title": {"rendered": "不允许"}},
    ]
    assert news_feed.parse_huaren_posts(json.dumps(posts)) == [{
        "url": "https://thais.com/news-9/", "title": "华人 & 泰国",
        "date": "2026-10-22T20:00:00", "media": "",
    }]


def test_one_feed_failure_keeps_other_list_available():
    posts = b'[]'
    def fetch(url, **kwargs):
        if url == news_feed.HOT_URL:
            raise news.NewsImportError("热榜不可用")
        return posts, url
    with patch.object(news, "_fetch", side_effect=fetch):
        feeds = news_feed.load_feeds()
    assert feeds["hot_error"] == "热榜不可用"
    assert feeds["huaren"] == []
    assert feeds["latest"] == []


def test_latest_and_hot_ranking_keep_twenty_items_in_publisher_order():
    posts = [{"link": f"https://thais.com/news-{i}/", "date": "2026-10-23T10:00:00", "title": {"rendered": f"新闻{i}"}} for i in range(25, 0, -1)]
    latest = news_feed.parse_latest_posts(json.dumps(posts))
    assert len(latest) == 20
    assert latest[0]["title"] == "新闻25" and latest[-1]["title"] == "新闻6"
    items = ''.join(f'<li class="tn-hot-item"><h3><a href="{p["link"]}">{p["title"]["rendered"]}</a></h3></li>' for p in posts)
    result = news_feed.parse_hot_page(f'<main data-hot-page><section id="hot-day">{items}</section><section id="hot-week">{items}</section></main>')
    assert len(result["day"]) == len(result["week"]) == 20
    assert result["day"][0]["url"] == latest[0]["url"]


def test_news_list_network_request_runs_outside_page_render():
    release = Event()
    news_ui._load_feeds.clear()
    try:
        with patch.object(news_feed, "load_feeds", side_effect=lambda: (release.wait(3), {"latest": []})[1]):
            request = news_ui._load_feeds()
            assert not request.done()
            release.set()
            assert request.result(timeout=2) == {"latest": []}
    finally:
        release.set()
        news_ui._load_feeds.clear()


def test_pending_news_lists_leave_link_workflow_usable():
    request = Future()
    source = "from app.ui.news import _render_news_feeds\nimport streamlit as st\n_render_news_feeds(45,'新闻男声 · 云扬',15,False)\nst.success('界面已就绪')"
    with patch.object(news_ui, "_load_feeds", return_value=request):
        app = AppTest.from_string(source).run()
        assert not app.exception
        assert app.success[0].value == "界面已就绪"
        assert "正在加载新闻列表" in app.caption[0].value
        request.set_result({"hot": {"day": [], "week": []}, "latest": [], "huaren": []})
        app.run()
        assert not app.exception
        assert [tab.label for tab in app.tabs] == ["推荐关注", "深度分析", "热门新闻", "最新新闻", "华人板块"]


def test_list_button_selects_article_and_leaves_production_settings_editable():
    source = '''import streamlit as st
from app.ui.news import _render_feed_rows
st.session_state['news_voice_speed'] = 1.1
_render_feed_rows([{'url':'https://thais.com/news-9/', 'title':'选中的新闻', 'date':'2026-10-22T20:00:00'}], 'fixture', 45, 'minimax:Chinese_worker_male', 15, False)
'''
    with (
        patch.object(news_ui, "_render_result"),
        patch.object(news_ui, "selected_music_file", return_value="news.mp3"),
        patch.object(news_ui, "voice_rate", return_value=1.1),
        patch.object(news_ui.webui_task, "submit_generation") as submit,
    ):
        app = AppTest.from_string(source).run()
        app.button[0].click().run()
    assert not app.exception
    submit.assert_not_called()
    assert app.session_state["news_selected_feed_url"] == "https://thais.com/news-9/"
    assert app.session_state["news_scroll_to_article"]
    assert app.session_state["news_options_expanded"]


def _recommended_article():
    return {
        "url": "https://thais.com/news-9/", "title": "泰国机场发布入境旅客行李提醒",
        "date": "2026-10-25T12:00:00", "media": "",
        "topic": "民航与行李安检", "reason": "关系赴泰航班与行李准备",
    }


def _feed_request(feeds):
    request = Future()
    request.set_result(feeds)
    return request


def test_recommendation_tab_explains_selection_and_keeps_existing_article_handoff():
    row = _recommended_article()
    request = _feed_request({
        "hot": {"day": [], "week": []}, "latest": [], "huaren": [],
        "recommended": [row],
    })
    source = '''import streamlit as st
from app.ui.news import _render_news_feeds
st.session_state['news_voice_rate'] = 1.2
_render_news_feeds(45, 'minimax:Chinese_worker_male', 5, False)
'''
    with (
        patch.object(news_ui, "_load_feeds", return_value=request),
        patch.object(news_ui.webui_task, "submit_generation") as submit,
    ):
        app = AppTest.from_string(source).run()
        assert not app.exception
        assert [tab.label for tab in app.tabs] == ["推荐关注", "深度分析", "热门新闻", "最新新闻", "华人板块"]
        assert any(row["topic"] in caption.value and row["reason"] in caption.value
                   for caption in app.caption)
        app.button(key="news_clip_recommended_0").click().run()
    assert not app.exception
    submit.assert_not_called()
    assert app.session_state["news_selected_feed_url"] == row["url"]
    assert app.session_state["news_voice_rate"] == 1.2
    assert app.session_state["news_options_expanded"]
    assert app.session_state["news_scroll_to_article"]


def test_recommended_article_selection_is_locked_while_generating():
    request = _feed_request({
        "hot": {"day": [], "week": []}, "latest": [], "huaren": [],
        "recommended": [_recommended_article()],
    })
    with patch.object(news_ui, "_load_feeds", return_value=request):
        app = AppTest.from_string(
            "from app.ui.news import _render_news_feeds\n"
            "_render_news_feeds(45, 'minimax:Chinese_worker_male', 5, True)"
        ).run()
    assert not app.exception
    assert app.button(key="news_clip_recommended_0").disabled
    assert app.button(key="news_refresh_feeds").disabled


def test_recommendations_fall_back_to_available_lists_when_feed_keys_are_missing():
    feeds = {"latest": [_recommended_article()], "hot_error": "热榜暂时不可用"}
    request = _feed_request(feeds)
    with (
        patch.object(news_ui, "_load_feeds", return_value=request),
        patch("app.services.news_recommendations.recommend_articles",
              return_value=[_recommended_article()]) as recommend,
    ):
        app = AppTest.from_string(
            "from app.ui.news import _render_news_feeds\n"
            "_render_news_feeds(45, 'minimax:Chinese_worker_male', 5, False)"
        ).run()
    assert not app.exception
    recommend.assert_called_once_with(feeds)
    assert app.button(key="news_clip_recommended_0").label == "选择文章"
    assert any("热榜暂时不可用" in warning.value for warning in app.warning)


def test_empty_recommendations_leave_other_news_and_link_workflow_usable():
    request = _feed_request({
        "recommended": [], "latest": [_recommended_article()],
        "hot": {"day": [], "week": []}, "huaren": [],
    })
    with patch.object(news_ui, "_load_feeds", return_value=request):
        app = AppTest.from_string(
            "from app.ui.news import _render_news_feeds\nimport streamlit as st\n"
            "_render_news_feeds(45, 'minimax:Chinese_worker_male', 5, False)\n"
            "st.success('可以继续粘贴文章链接')"
        ).run()
    assert not app.exception
    assert any("暂时没有合适的推荐" in caption.value for caption in app.caption)
    assert app.button(key="news_clip_latest_0").label == "选择文章"
    assert app.success[0].value == "可以继续粘贴文章链接"
