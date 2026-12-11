from collections import Counter
from copy import deepcopy
from concurrent.futures import Future
from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from streamlit.testing.v1 import AppTest

from app.services.news_deep_topics import recommend_deep_topics
from app.ui import news as news_ui


NOW = datetime(2026, 11, 8, 10, tzinfo=ZoneInfo("Asia/Bangkok"))


def row(identifier, title, **extra):
    return {"url": f"https://thais.com/news-{identifier}/", "title": title,
            "date": "2026-11-08T08:00:00+07:00", "media": "", **extra}


@pytest.mark.parametrize("title,topic", [
    ("泰国内阁批准电费补贴新政策，下月实施", "政策解读"),
    ("泰国央行维持利率，分析通胀和经济增长", "经济观察"),
    ("泰国人口老龄化加剧，养老服务面临哪些挑战", "社会议题"),
    ("泰国上议员称逾400家公立医院资金告急，三个月内或无力购药", "社会议题"),
    ("泰国财政部称本地含量新标准约2030年实施，目标比例40%", "政策解读"),
    ("曼谷法院审理跨境诈骗案件，警方通报调查进展", "案件追踪"),
])
def test_public_issues_have_research_directions_without_rewriting_news(title, topic):
    original = row(1, title)
    result = recommend_deep_topics({"latest": [original]}, now=NOW, preferences={})
    assert len(result) == 1
    assert result[0]["topic"] == topic and result[0]["reason"]
    assert result[0]["title"] == title and result[0]["url"] == original["url"]
    assert "topic" not in original


def test_actual_day_hot_list_can_supply_other_topics_but_week_list_does_not_invent_heat():
    title = "泰柬边境发生新变化，各方继续磋商"
    latest = row(1, title)
    feeds = {"latest": [latest], "hot": {"day": [dict(latest, title="热榜旧标题")],
                                        "week": [row(2, "某明星今天抵达曼谷")]}}
    result = recommend_deep_topics(feeds, now=NOW, preferences={})
    assert len(result) == 1 and result[0]["topic"] == "热点追踪"
    assert result[0]["title"] == title


def test_duplicate_urls_and_identical_headlines_keep_one_selection_and_do_not_mutate_lists():
    first = row(1, "泰国内阁通过新税制改革，影响企业和居民")
    duplicate = dict(first, url="https://www.thais.com/news-1/?utm_source=hot#x")
    feeds = {"latest": [first, row(2, first["title"])], "hot": {"day": [duplicate]}}
    before = deepcopy(feeds)
    result = recommend_deep_topics(feeds, now=NOW, preferences={})
    assert len(result) == 1 and result[0]["url"] == first["url"]
    assert feeds == before


def test_new_figures_or_developments_are_not_merged_as_identical_headlines():
    result = recommend_deep_topics({"latest": [row(1, "泰国最低工资调整至400泰铢，企业成本增加"),
                                              row(2, "泰国最低工资调整至450泰铢，企业成本增加")]},
                                   now=NOW, preferences={})
    assert len(result) == 2


def test_richer_duplicate_exclusions_apply_even_to_very_hot_cases():
    base = row(1, "警方通报跨境诈骗案件进展")
    feeds = {"latest": [base], "hot": {"day": [dict(base, excerpt="现场出现血腥图片")]}}
    assert recommend_deep_topics(feeds, now=NOW, preferences={}) == []


@pytest.mark.parametrize("extra", [
    {"date": "2026-10-30T08:00:00+07:00"}, {"date": "2026-11-08T11:00:00+07:00"},
    {"date": "bad"}, {"url": "https://thais.com.evil.test/news-1/"},
])
def test_invalid_old_future_or_external_articles_never_enter_suggestions(extra):
    assert recommend_deep_topics({"latest": [row(1, "泰国央行调整利率", **extra)]},
                                 now=NOW, preferences={}) == []


@pytest.mark.parametrize("title", ["总理会见企业代表并合影", "每日行情：今日油价", "演员晒出旅游照片"])
def test_routine_posts_are_not_padded_into_deep_suggestions(title):
    assert recommend_deep_topics({"latest": [row(1, title)]}, now=NOW, preferences={}) == []


def test_caps_and_diversity_keep_a_bounded_editorial_list():
    rows = []
    for group, title in enumerate(["泰国内阁通过新政策", "泰国央行调整利率", "养老服务面临挑战", "法院审理诈骗案件"]):
        rows.extend(row(group * 10 + i + 1, f"{title}，第{i}阶段的变化") for i in range(8))
    result = recommend_deep_topics({"latest": rows}, now=NOW, preferences={}, limit=100)
    assert len(result) == 12
    assert max(Counter(item["topic"] for item in result).values()) == 3


def test_deep_selection_enters_existing_workflow_and_only_submits_on_generate():
    lead = dict(row(1, "泰国内阁批准电费补贴新政策"), topic="政策解读", reason="核对生效时间和适用对象")
    request = Future()
    request.set_result({"hot": {"day": [], "week": []}, "latest": [], "huaren": [],
                        "recommended": [], "deep_topics": [lead]})
    app = AppTest.from_string("from app.ui.news import render_news_workspace\nrender_news_workspace()")
    with (patch.object(news_ui, "_load_feeds", return_value=request),
          patch.object(news_ui, "render_voice_controls", return_value=("elevenlabs:fixture", True)),
          patch.object(news_ui, "render_voice_gallery"),
          patch.object(news_ui, "render_music_gallery"),
          patch.object(news_ui, "render_voice_speed"),
          patch.object(news_ui, "render_voice_volume"),
          patch.object(news_ui, "render_music_volume", return_value=10),
          patch.object(news_ui, "render_target_duration", return_value=60),
          patch.object(news_ui, "_start_generation") as submit,
          patch.object(news_ui.config, "try_save_config")):
        app.run()
        assert not app.exception
        assert "深度分析" in [tab.label for tab in app.tabs]
        app.button(key="news_clip_deep_0").click().run()
        assert not app.exception
        assert app.session_state["news_deep_mode"] is True
        assert app.text_input(key="news_article_url").value == lead["url"]
        submit.assert_not_called()
        app.button(key="news_generate_video").click().run()
        assert not app.exception
    assert submit.call_args.kwargs["deep"] is True
    assert submit.call_args.args[0] == lead["url"]


def test_busy_deep_card_cannot_start_or_replace_a_running_task():
    app = AppTest.from_string("""from app.ui.news import _render_feed_rows
_render_feed_rows([{'url':'https://thais.com/news-1/','title':'政策调整','date':'2026-11-08'}],
                  'deep',60,'elevenlabs:fixture',10,True,deep=True)
""")
    app.run()
    assert not app.exception
    assert app.button(key="news_clip_deep_0").disabled
