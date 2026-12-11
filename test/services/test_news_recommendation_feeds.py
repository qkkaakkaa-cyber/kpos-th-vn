from datetime import datetime
import json
from unittest.mock import patch
from zoneinfo import ZoneInfo

from app.services import news_feed, news_recommendations


def _fixture_fetch(url, **kwargs):
    if url == news_feed.HOT_URL:
        return b'<main data-hot-page><section id="hot-day"></section><section id="hot-week"></section></main>', url
    if url == news_feed.HUAREN_URL:
        return b'[]', url
    published = datetime.now(ZoneInfo("Asia/Bangkok")).isoformat()
    posts = [
        {"link": "https://thais.com/news-2/", "date": published, "title": {"rendered": "泰国政府召开内阁会议"}},
        {"link": "https://thais.com/news-1/", "date": published, "title": {"rendered": "中国游客赴泰签证手续提醒"}},
    ]
    return json.dumps(posts, ensure_ascii=False).encode(), url


def test_recommendations_reuse_existing_fetches_and_preserve_original_order():
    with patch.object(news_feed.news, "_fetch", side_effect=_fixture_fetch) as fetch:
        feeds = news_feed.load_feeds()
    assert fetch.call_count == 3
    assert {call.args[0] for call in fetch.call_args_list} == {
        news_feed.HOT_URL, news_feed.LATEST_URL, news_feed.HUAREN_URL,
    }
    assert [row["url"] for row in feeds["latest"]] == [
        "https://thais.com/news-2/", "https://thais.com/news-1/",
    ]
    assert feeds["recommended"][0]["url"] == "https://thais.com/news-1/"
    assert feeds["recommended"][0]["reason"]
    assert "reason" not in feeds["latest"][1]


def test_recommendation_failure_does_not_remove_original_news_lists():
    with (
        patch.object(news_feed.news, "_fetch", side_effect=_fixture_fetch),
        patch.object(news_recommendations, "recommend_articles", side_effect=ValueError("bad preference")),
    ):
        feeds = news_feed.load_feeds()
    assert len(feeds["latest"]) == 2
    assert feeds["huaren"] == [] and feeds["hot"]["day"] == []
    assert feeds["recommended"] == []
    assert feeds["recommended_error"]
