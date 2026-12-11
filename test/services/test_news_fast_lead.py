import pytest

from app.services import news, news_native_script, news_script_styles


LEAD = "24日，一名中国女子在曼谷一家酒店被警方救下。当天早上她和男友发生争吵。"
SOURCE = "2026年11月24日，一名中国女子在曼谷一家酒店被警方救下。"
EXPECTED = "一名中国女子在曼谷一家酒店被警方救下。11月24日早上，她和男友发生争吵。"


@pytest.mark.parametrize("native", [False, True])
def test_fast_standard_reports_result_before_date(monkeypatch, native):
    monkeypatch.setattr(news, "SITE_HOST", "thais.com")
    monkeypatch.setattr(news_native_script, "is_thai_source", lambda _: native)
    monkeypatch.setattr(news_native_script, "prepare", lambda *a, **k: (LEAD, "新闻标题"))
    monkeypatch.setattr(news, "_draft_script_core", lambda *a, **k: LEAD)
    article = {"title": "新闻标题", "text": SOURCE, "_kpos_script_style": "standard"}
    saved = []

    script = news.draft_script(article, 45, "2026-11-25", final_model_review=False, save_draft=saved.append)

    assert script == EXPECTED
    if not native:
        assert saved == [EXPECTED]


def test_other_fast_style_keeps_its_own_lead(monkeypatch):
    monkeypatch.setattr(news, "SITE_HOST", "thais.com")
    monkeypatch.setattr(news_native_script, "is_thai_source", lambda _: False)
    monkeypatch.setattr(news, "_draft_script_core", lambda *a, **k: LEAD)
    article = {"title": "新闻标题", "text": SOURCE, "_kpos_script_style": "timeline"}
    assert news.draft_script(article, 45, "2026-11-25", final_model_review=False) == LEAD


@pytest.mark.parametrize("source", ["警方救下一名女子。", "10月24日接到报警。11月24日警方通报。",
                                    "2025年11月24日接到报警。2026年11月24日警方通报。"])
def test_does_not_guess_an_unclear_month(source):
    assert news_script_styles.result_first_lead(LEAD, source, max_chars=200) == LEAD


def test_does_not_increase_length_above_budget():
    script = "2026年12月1日，调整后的票价开始执行。部分线路维持原价。"
    revised = news_script_styles.result_first_lead(script, "", max_chars=200)
    assert revised == "调整后的票价开始执行。时间是2026年12月1日。部分线路维持原价。"
    assert news_script_styles.result_first_lead(script, "", max_chars=len(script)) == script
