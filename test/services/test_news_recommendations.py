from collections import Counter
from copy import deepcopy
from datetime import datetime
import json
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

from app.config import config
from app.services.news_recommendations import recommend_articles


NOW = datetime(2026, 10, 25, 17, tzinfo=ZoneInfo("Asia/Bangkok"))


def row(identifier, title, date="2026-10-25T15:00:00", **extra):
    return {"url": f"https://thais.com/news-{identifier}/", "title": title,
            "date": date, "media": "", **extra}


def recommend(rows, **kwargs):
    return recommend_articles({"latest": rows}, now=NOW, preferences={}, **kwargs)


def test_practical_headlines_outweigh_generic_politics_and_keep_original_text():
    rows = [row(1, "总理会见反对党代表"), row(2, "赴泰签证新规"),
            row(3, "机场调整旅客行李安检"), row(4, "泰国生活成本与电费调整")]
    result = recommend(rows)
    assert result[0]["title"] == "赴泰签证新规"
    assert result[-1]["title"] == "总理会见反对党代表"
    assert {item["title"] for item in result} == {item["title"] for item in rows}
    assert all(item["reason"] and item["topic"] for item in result)
    assert all("score" not in item for item in result)


def test_deduplicates_canonical_urls_without_changing_publisher_lists():
    latest = row(1, "赴泰签证新规：保留原标题！")
    hot = {**latest, "url": "https://www.thais.com/news-1/?utm_source=hot#rank", "title": "热榜旧标题"}
    feeds = {"latest": [latest], "hot": {"day": [hot], "week": [hot]}, "huaren": [hot]}
    before = deepcopy(feeds)
    result = recommend_articles(feeds, now=NOW, preferences={})
    assert len(result) == 1
    assert result[0]["title"] == latest["title"]
    assert result[0]["url"] == latest["url"]
    assert feeds == before
    assert result[0] is not latest


def test_old_weekly_hot_item_does_not_cover_new_practical_article():
    feeds = {
        "latest": [row(1, "机场托运行李新规")],
        "hot": {"week": [row(2, "赴泰签证旧消息", "2026-10-19T15:00:00", media="999999家媒体"),
                         row(3, "华人生活过期稿", "2026-10-17T15:00:00")]},
    }
    result = recommend_articles(feeds, now=NOW, preferences={})
    assert result[0]["url"].endswith("news-1/")
    assert not any(item["url"].endswith("news-3/") for item in result)


def test_topic_diversity_caps_each_category_and_total_without_padding():
    rows = []
    for topic, title in enumerate(["赴泰签证新规", "机场行李新规", "居民电费调整", "古寺民间传说"]):
        rows.extend(row(100 + topic * 10 + i, f"{title}{i}") for i in range(10))
    result = recommend(rows, limit=100)
    assert len(result) == 12
    assert max(Counter(item["topic"] for item in result).values()) == 3
    assert len({item["topic"] for item in result}) == 4
    assert recommend([row(1, "某人今天心情不错")]) == []
    assert recommend(rows, limit=0) == []


@pytest.mark.parametrize("date", [
    "2026-10-25T15:00:00", "2026-10-25T08:00:00Z", "2026-10-25T15:00:00+07:00",
    "2026年10月25日15:00", "二〇二六年十月二十五日十五时零分", "２０２６年１０月２５日１５:００",
])
def test_bangkok_naive_iso_and_chinese_publication_dates_are_understood(date):
    result = recommend([row(1, "机场托运新规", date)])
    assert len(result) == 1
    assert result[0]["date"] == date


@pytest.mark.parametrize("date", [None, "invalid", "2026-02-30T12:00:00", "2026-10-25T18:00:00", "2026-10-18T16:59:59"])
def test_bad_future_and_expired_dates_are_not_recommended(date):
    assert recommend([row(1, "机场新规", date)]) == []


@pytest.mark.parametrize("url", [
    "https://thais.com.evil.test/news-1/", "https://evil.test/news-1/", "http://thais.com/news-1/",
    "https://user:pass@thais.com/news-1/", "https://thais.com:8501/news-1/", "https://thais.com/news-1/evil",
    "https://thais.com/news-0/", "https://thais.com/news-1%2f/",
])
def test_recommendation_links_are_strict_published_article_urls(url):
    assert recommend([row(1, "机场新规", url=url)]) == []


@pytest.mark.parametrize("title", [
    "机场查获毒品", "游客携带电子烟入境", "警方查获烟袋烟斗", "华人贩卖大麻",
    "普吉发现游客尸体", "警方发布血腥现场", "游客遺體找到", "機場查獲電子煙",
    "机场查获冰毒", "机场查获海洛因", "Airport seizes drug paraphernalia", "Tourist caught with a vape",
])
def test_global_exclusions_override_practical_subjects_and_hot_rank(title):
    feeds = {"latest": [row(1, title)], "hot": {"day": [row(1, title, media="99家媒体")]}}
    assert recommend_articles(feeds, now=NOW, preferences={}) == []


def test_richer_duplicate_excerpt_can_remove_an_earlier_clean_headline():
    base = row(1, "机场安检情况通报")
    feeds = {"latest": [base], "huaren": [{**base, "excerpt": {"rendered": "查获<em>电子</em>烟"}}]}
    assert recommend_articles(feeds, now=NOW, preferences={}) == []


@pytest.mark.parametrize("title", [
    "边境查获走私香烟抓获12人", "泰国医院扩大普通医疗药物服务",
    "医生介绍麻醉药物氯胺酮的临床应用", "泰国古寺民间传说", "游客鸣笛遭殴打",
])
def test_regular_cigarettes_medicine_folklore_and_platform_specific_violence_are_not_global_bans(title):
    result = recommend([row(1, title)])
    assert len(result) == 1


@pytest.mark.parametrize("title,expected", [
    ("缅甸大其力至少20家矿企获准开采，铅锰矿石经泰北口岸入境", None),
    ("Davika航班延误5小时后赶抵巴黎时装周闭幕秀", "文化趣闻"),
    ("泰国文化部长拒绝柬方归还卡纳寺文物要求，将发正式函说明", "重要公共新闻"),
    ("泰国旅游部长回应出境税与机票税方案", "消费与生活政策"),
])
def test_real_headlines_are_classified_by_context_instead_of_one_broad_keyword(title, expected):
    result = recommend([row(1, title)])
    if expected is None:
        assert result == []
    else:
        assert result[0]["topic"] == expected
        assert result[0]["title"] == title


def test_personal_entry_rules_stay_practical_even_when_goods_are_mentioned():
    result = recommend([row(1, "中国游客入境携带农产品的行李安检提醒")])
    assert result[0]["topic"] == "签证与出入境"


def test_airline_service_warning_stays_practical_even_if_celebrity_is_mentioned():
    result = recommend([row(1, "Davika转发机场提醒：全体旅客注意行李安检新规")])
    assert result[0]["topic"] == "民航与行李安检"


def test_live_configuration_path_can_be_loaded_from_persisted_toml_without_restart(tmp_path):
    rules = tmp_path / "editorial.json"
    rules.write_text(json.dumps({"daily_editorial_selection": {"priority_topics": ["华人生活"]},
                                 "user_content_and_word_exclusions": {"global_exclusions": ["榴莲"]}}))
    settings = tmp_path / "config.toml"
    settings.write_text('[app]\nnews_editorial_config_path = '+json.dumps(str(rules))+'\n')
    with patch.object(config, "app", {}), patch.object(config, "config_file", str(settings)):
        result = recommend_articles({"latest": [row(1, "榴莲美食节"), row(2, "华人医院服务")]}, now=NOW)
    assert [item["title"] for item in result] == ["华人医院服务"]


@pytest.mark.parametrize("contents", ["{invalid", "[]", '{"user_content_and_word_exclusions":null}', ""])
def test_bad_editorial_config_falls_back_to_default_global_exclusions(tmp_path, contents):
    rules = tmp_path / "rules.json"
    rules.write_text(contents)
    with patch.object(config, "app", {"news_editorial_config_path": str(rules)}):
        result = recommend_articles({"latest": [row(1, "机场查获电子烟"), row(2, "机场托运新规")]}, now=NOW)
    assert [item["title"] for item in result] == ["机场托运新规"]


def test_platform_specific_exclusions_are_not_treated_as_global():
    preferences = {"user_content_and_word_exclusions": {"global_exclusions": [],
        "douyin_tiktok_only_exclusions": ["殴打", "囚禁"]}}
    result = recommend_articles({"latest": [row(1, "游客遭殴打") ]}, now=NOW, preferences=preferences)
    assert len(result) == 1


def test_errors_empty_lists_and_invalid_inputs_are_safe():
    assert recommend_articles(None, now=NOW) == []
    assert recommend_articles({"latest_error": "读取失败", "hot": None}, now=NOW, preferences={}) == []
    assert recommend_articles({"latest": [row(1, "机场新规")]}, now="wrong", preferences={}) == []
