import json

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from app.services import mobile_api, news_deep, news_script_styles


@pytest.mark.parametrize(("original", "expected"), [
    ("阿努廷参观“2026绚丽昭披耶”", "阿努廷参观“2026年绚丽昭披耶”"),
    ("活动于2026 11月30日开始。", "活动于2026年 11月30日开始。"),
    ("2026年绚丽昭披耶吸引2026名游客。", "2026年绚丽昭披耶吸引2026名游客。"),
    ("航班TG2026，金额2026万泰铢。", "航班TG2026，金额2026万泰铢。"),
])
def test_chinese_year_suffix_preserves_identifiers_and_quantities(original, expected):
    assert news_script_styles.gregorian_years(original) == expected
    assert news_script_styles.gregorian_years(expected) == expected


@pytest.mark.parametrize(("script", "expected"), [
    ("资金流转超过4亿泰铢，实际损失还在核实。", "资金流转超过4亿泰铢。"),
    ("警方查获36部手机。受害人数和实际损失仍待核实。警方正追查四笔转账。",
     "警方查获36部手机。警方正追查四笔转账。"),
    ("实际损失还在核实。警方发还了100万泰铢。", "警方发还了100万泰铢。"),
    ("警方正在核查4笔跨境转账，其中一笔为100万泰铢。",
     "警方正在核查4笔跨境转账，其中一笔为100万泰铢。"),
])
def test_generated_copy_drops_unknown_loss_figures_but_keeps_concrete_facts(script, expected):
    assert news_script_styles.drop_empty_loss_status(script) == expected


@pytest.fixture
def jobs_api(monkeypatch):
    submitted = []

    async def user(_request):
        return {"employee_id": "MK-6612345"}

    monkeypatch.setattr(mobile_api, "_user", user)
    monkeypatch.setattr(mobile_api, "_settings", lambda *args, **kwargs: {"voice_name": "edge:test"})
    monkeypatch.setattr(mobile_api, "_uploaded_materials", lambda *args: [])
    monkeypatch.setattr(mobile_api.news, "news_source_mode", lambda url: "thais")
    monkeypatch.setattr(mobile_api.news, "validate_news_source_url", lambda url, **kwargs: url)
    monkeypatch.setattr(mobile_api, "_submit", lambda params, _user: submitted.append(params) or {"id": "test"})
    return TestClient(Starlette(routes=mobile_api.routes)), submitted


def test_style_reaches_task_and_keeps_deep_cache_separate(jobs_api):
    client, submitted = jobs_api
    styles = [choice["id"] for choice in news_script_styles.choices()]
    for style in styles:
        response = client.post("/api/mobile/v1/jobs", json={
            "url": "https://thais.com/news-1/", "deep": True, "script_style": style,
        })
        assert response.status_code == 201, response.text
        assert submitted[-1].news_script_style == style
    assert submitted[0].news_deep_context == ""
    assert len({task.news_deep_context for task in submitted}) == len(styles)
    invalid = client.post("/api/mobile/v1/jobs", json={"url": "https://thais.com/news-1/", "script_style": "arbitrary instructions"})
    assert invalid.status_code == 400
    assert len(submitted) == len(styles)


@pytest.mark.parametrize(("mode", "duration"), [
    *[({}, seconds) for seconds in (30, 45, 60, 90)],
    *[({"deep": True}, seconds) for seconds in (120, 150, 180)],
    *[({"brief": True}, seconds) for seconds in (30, 45, 60)],
])
def test_duration_and_delivery_follow_selected_format(jobs_api, mode, duration):
    client, submitted = jobs_api
    body = {"url": "https://thais.com/news-1/", "target_duration": duration,
            "voice_delivery": "energetic", **mode}
    assert client.post("/api/mobile/v1/jobs", json=body).status_code == 201
    assert submitted[-1].news_duration_seconds == duration
    assert submitted[-1].news_voice_delivery == "energetic"
    assert client.post("/api/mobile/v1/jobs", json={**body, "target_duration": 42}).status_code == 400
    assert len(submitted) == 1


@pytest.mark.parametrize("duration", [30, 45, 60, 90])
def test_upload_rewrites_only_when_requested(jobs_api, duration):
    client, submitted = jobs_api
    for mode, expected in (("rewrite", "qa"), ("verbatim", "standard")):
        response = client.post("/api/mobile/v1/jobs/upload", json={
            "mode": mode, "text": "新闻资料用于验证文案风格。" * 5,
            "script_style": "qa", "target_duration": duration,
        })
        assert response.status_code == 201, response.text
        assert submitted[-1].news_script_style == expected
        assert submitted[-1].news_manual_rewrite is (mode == "rewrite")
        assert submitted[-1].news_duration_seconds == duration


def test_deep_model_gets_style_without_removing_fact_rules(monkeypatch):
    prompts = []

    def llm(**kwargs):
        prompts.append(kwargs["prompt"])
        return json.dumps({"title": "测试新闻", "segments": [{"text": "原文报道一项已知进展。", "sources": ["S0"],
                          "visual": {"type": "photo"}}], "signoff": "大马中文社11月11日报道"}, ensure_ascii=False)

    monkeypatch.setattr(news_deep.llm, "_generate_response", llm)
    article = {"title": "测试新闻", "text": "原文报道一项已知进展。"}
    # 这份一句话的稿子不够“深度解析”：写稿提示照常带风格和事实规则，补一轮后如实报资料不够。
    with pytest.raises(news_deep.DeepResearchError, match="资料不够做深度解析"):
        news_deep.write_deep_script(article, [], style="timeline")
    assert len(prompts) == 2
    assert news_script_styles.instruction("timeline") in prompts[0]
    assert "不得编造" in prompts[0] and "【原文 S0】" in prompts[0]
    assert "当地时间" in prompts[0] and "过去30天内" in prompts[1]


def test_deep_checks_gregorian_year_against_buddhist_source():
    record = {"article": {"text": "12 พฤศจิกายน พ.ศ. ๒๕๖๙"}, "sources": []}
    plan = {"title": "2569年通报", "segments": [{"text": "警方在佛历2569年展开调查。"}]}
    news_deep._measure(plan)
    assert plan["title"] == "2026年通报"
    assert plan["narration"] == "警方在2026年展开调查。"
    assert news_deep._unsupported_numbers(plan, news_deep._corpus(record)) == []


def test_deep_verification_blocks_arrest_using_notice_date(monkeypatch):
    record = {
        "article": {"text": "刘某11月12日被捕，泰国中央调查局11月15日通报。", "published_date": "2026-11-15"},
        "plan": {"segments": [{"text": "刘某11月15日被捕。", "visual": {"type": "photo"}}]},
    }
    monkeypatch.setattr(news_deep, "_verify_with_model", lambda *args: [])
    with pytest.raises(news_deep.DeepResearchError, match="抓捕日期与来源不符，应为11月12日"):
        news_deep._step_verify(record, lambda _: None)
