from unittest.mock import patch

import pytest

from app.services import news


@pytest.mark.parametrize(("source", "expected"), [
    ("首批84.07101亿铢，预算105.088764亿铢。", "首批约84亿铢，预算约105亿铢。"),
    ("金额84.50000亿铢", "金额约85亿铢"),
    ("约84.07101亿铢，不超过105.088764亿铢", "约84亿铢，不超过105亿铢"),
    ("金额2.00000亿铢", "金额2亿铢"),
    ("金额0.00067101亿铢", "金额约0.00067亿铢"),
    ("上涨0.07101%，占百分之84.07101", "上涨约0.07%，占约百分之84.07"),
    ("金额2.5亿铢，增长2.5%，语速1.1倍", "金额2.5亿铢，增长2.5%，语速1.1倍"),
    ("2026.10.23，版本84.07101，编号84.07101，1,481,401户", "2026.10.23，版本84.07101，编号84.07101，1,481,401户"),
    ("警戒评估1.500级，地震震级1.50001级。", "警戒评估1.500级，地震震级1.50001级。"),
    ("指数为84.07101，评级：1.50000，阈值0.00067101。", "指数为84.07101，评级：1.50000，阈值0.00067101。"),
    ("消费者指数上涨84.07101%，金额84.07101亿铢。", "消费者指数上涨约84.07%，金额约84亿铢。"),
])
def test_news_rounding_is_half_up_and_preserves_precision_where_needed(source, expected):
    assert news.format_news_numbers(source) == expected
    assert news.format_news_numbers(expected) == expected


@pytest.mark.parametrize(("source", "expected"), [
    ("2人获得2亿铢，分2次拨付，不超过2天。", "两人获得两亿铢，分两次拨付，不超过两天。"),
    ("二人用二天办理，金额二亿铢。", "两人用两天办理，金额两亿铢。"),
    ("2月2日、第2批、2号、百分之2、2.5亿、12人、22人", "2月2日、第2批、2号、百分之2、2.5亿、12人、22人"),
    ("第 2个人，二年级，十二人，二十二人，二点五亿", "第 2个人，二年级，十二人，二十二人，二点五亿"),
    ("23日起转账，24小时内，2026年10月22日。", "23日起转账，24小时内，2026年10月22日。"),
    ("佛历2569年11月12日被捕，25人涉案，金额2569万铢。", "2026年11月12日被捕，25人涉案，金额2569万铢。"),
    ("佛历2568年至2569年，研究了2500年前的历史。", "2025年至2026年，研究了2500年前的历史。"),
])
def test_narration_reads_two_by_quantity_context(source, expected):
    assert news.normalize_news_narration(source) == expected


def test_generated_narration_is_normalized_before_tts_and_subtitles():
    article = {"title": "洪灾补偿", "text": "首批84.07101亿铢，将在2天内拨付。"}
    with patch.object(news.llm, "generate_script", return_value=article["text"]):
        result = news.draft_script(article, 45, "2026-10-22")
    assert result == "首批约84亿铢，将在两天内拨付。泰国中文社10月22日报道。"


def test_quick_narration_rewrites_missing_entry_year_and_wrong_arrest_date():
    article = {"title": "刘某被捕", "published_date": "2026-11-15",
               "text": "刘某2025年11月11日入境泰国，11月12日被捕，泰国中央调查局11月15日通报。"}
    wrong = "刘某11月11日进入泰国，11月15日被捕。"
    corrected = "刘某2025年11月11日入境泰国，11月12日在曼谷被捕。"
    with patch.object(news.llm, "generate_script", side_effect=[wrong, corrected]) as model:
        result = news._draft_script_core(article, 45, "2026-11-15")
    assert corrected in result
    revision = model.call_args.kwargs["video_script_prompt"]
    assert "跨年必须写明2025年" in revision and "抓捕日期与来源不符，应为11月12日" in revision


@pytest.mark.parametrize(("script", "has_issue"), [
    ("他持有精英卡，可以居留到2026年11月4日。", True),
    ("他原本获准停留到2027年11月。", False),
    ("他原本获准停留到2027年11月5日。", True),
    ("12月8日被捕。泰方已撤销他的停留许可。", False),
])
def test_narration_checks_residence_expiry_against_source(script, has_issue):
    article = {"title": "泰方撤销居留许可", "text": "他持有精英卡，允许居留至2570年11月4日。"}
    issues = news.news_facts.factual_wording_issues(script, article)
    assert bool(issues) == has_issue
    if has_issue:
        assert "2027年11月4日" in issues[0]


def test_spoken_date_rules_use_local_day_instead_of_original_publication(monkeypatch):
    from datetime import datetime

    from app.services import news_script_styles

    class LocalClock(datetime):
        @classmethod
        def now(cls, tz):
            assert tz.key == "Asia/Bangkok"
            return cls(2026, 11, 15, 0, 5, tzinfo=tz)

    monkeypatch.setattr(news_script_styles, "datetime", LocalClock)
    original = {"title": "警方通报", "text": "警方2026年11月5日开展调查。"}
    with patch.object(news.llm, "generate_script", return_value="警方十天前开展调查。") as generate:
        result = news.draft_script(original, 45, "2026-11-05")
    prompt = generate.call_args_list[0].kwargs["video_script_prompt"]
    assert "当地时间2026-11-15" in prompt and "超过30天" in prompt
    assert "警方十天前开展调查。" in result and result.endswith("11月5日报道。")


def test_case_summary_rewrites_stock_legal_note_but_keeps_attribution():
    article = {"title": "曼谷警方查获电诈窝点", "text": "警方逮捕14名嫌疑人。警方强调，被捕不等于有罪。"}
    with patch.object(news.llm, "generate_script", side_effect=[
        "曼谷警方逮捕14名嫌疑人。警方强调，被捕不等于有罪。",
        "曼谷三处电诈窝点被查，14名嫌疑人被捕。举报人称曾被强迫参与诈骗。",
    ]) as generate:
        result = news.draft_script(article, 45, "2026-10-22")
    assert generate.call_count == 2
    assert "嫌疑人" in result and "举报人称" in result
    assert "被捕不等于有罪" not in result
    prompt = generate.call_args_list[0].kwargs["video_script_prompt"]
    assert "约45秒" in prompt and "159至178字" in prompt and "钩子" in prompt
    assert article["text"] in generate.call_args.kwargs["video_subject"]
    for call in generate.call_args_list:
        assert news.narration_editorial_requirements(198) in call.kwargs["video_script_prompt"]


def test_narration_prompt_prioritizes_source_supported_facts_and_keeps_short_sources_short():
    article = {
        "title": "越南警方通报案件进展",
        "text": "越南警方称，两名中国公民已获救。警方于25日逮捕三名越南籍嫌疑人。",
    }
    with patch.object(news.llm, "generate_script", return_value=article["text"]) as generate:
        result = news.draft_script(article, 45, "2026-10-25")
    generate.assert_called_once()
    assert result == article["text"] + "泰国中文社10月25日报道。"
    assert len(result) < 159
    prompt = generate.call_args.kwargs["video_script_prompt"]
    rules = news.narration_editorial_requirements(198)
    assert rules in prompt
    assert "159至178" in rules
    for required in ("核心事实", "中国公民", "华人", "中资", "签证", "出行", "在越安全", "人数", "国籍",
                     "议员", "官员", "专家", "署名", "最新", "不凑字数"):
        assert required in rules
    assert "三至四" in rules or "3至4" in rules
    assert "原文" in rules and "引申" in rules


def test_repeated_stock_note_is_rejected_after_one_rewrite():
    with patch.object(news.llm, "generate_script", return_value="警方表示，被调查并不代表有罪。") as generate:
        with pytest.raises(news.NewsImportError, match="通用说明"):
            news.draft_script({"title": "电诈窝点被查", "text": "警方正在调查。"}, 45, "2026-10-22")
    assert generate.call_count == 2


def test_legal_principle_can_remain_when_it_is_the_news_topic():
    article = {"title": "法律解读：无罪推定意味着什么", "text": "被捕不等于有罪。"}
    with patch.object(news.llm, "generate_script", return_value=article["text"]) as generate:
        assert "被捕不等于有罪" in news.draft_script(article, 45, "2026-10-22")
    generate.assert_called_once()


def test_source_headline_with_opaque_scale_uses_the_validated_factual_opening():
    article = {**_BORDER_ARTICLE, "title": "泰柬边境形势评估升至第1.5级"}
    script = "泰方表示，军方正持续监视泰柬边境动向。双方互信措施仍待落实。泰国中文社10月23日报道。"
    assert news._display_news_title(article, script) == "泰方表示，军方正持续监视泰柬边境动向"
    assert article["title"] == "泰柬边境形势评估升至第1.5级"


def test_normal_source_title_is_preserved_and_money_is_still_rounded():
    article = {"title": "首批84.07101亿铢洪灾补偿获批", "text": "内阁已批准。"}
    assert news._display_news_title(article, "内阁已批准首批洪灾补偿。") == "首批约84亿铢洪灾补偿获批"


def test_unsafe_headline_fallback_cannot_reintroduce_a_grade_error():
    article = {**_BORDER_ARTICLE, "title": "泰柬关系为1.5级"}
    with pytest.raises(news.NewsImportError, match="标题"):
        news._display_news_title(article, "泰柬关系已升至1.5级。")


_BORDER_ARTICLE = {
    "title": "泰方发布泰柬边境形势评估",
    "text": "泰方联合信息中心表示，边境局势警戒评估为1.5级，介于绿色观察和黄色警戒之间，军方正密切监视边境动向。",
}


@pytest.mark.parametrize("bad_draft", [
    "泰柬关系为1.5级。泰方军方正监视边境。",
    "泰方称，两国关系目前评估为一级。",
    "泰方称，边境局势警戒评估为1.5级，需密切监视边境动向。",
    "泰方称，边境风险评估为一点五级。",
    "该评级目前为1.5级。军方正监视边境。",
])
def test_opaque_security_grade_is_rewritten_as_source_supported_actions(bad_draft):
    clear_draft = "泰方表示，泰柬边境局势仍需密切关注，军方正持续监视边境动向。"
    with patch.object(news.llm, "generate_script", side_effect=[bad_draft, clear_draft]) as generate:
        result = news.draft_script(_BORDER_ARTICLE, 45, "2026-10-23")
    assert result == clear_draft + "泰国中文社10月23日报道。"
    assert generate.call_count == 2
    assert generate.call_args.kwargs["video_subject"].startswith(generate.call_args_list[0].kwargs["video_subject"])
    assert bad_draft in generate.call_args.kwargs["video_subject"]
    assert _BORDER_ARTICLE["text"] in generate.call_args.kwargs["video_subject"]
    assert "上一稿存在评估术语问题" in generate.call_args.kwargs["video_script_prompt"]


@pytest.mark.parametrize("repeated_draft", [
    "泰柬关系为1.5级。",
    "军方表示，边境警戒评估为1.500级。",
])
def test_repeated_assessment_error_stops_generation(repeated_draft):
    with patch.object(news.llm, "generate_script", return_value=repeated_draft) as generate:
        with pytest.raises(news.NewsImportError, match="已停止生成"):
            news.draft_script(_BORDER_ARTICLE, 45, "2026-10-23")
    assert generate.call_count == 2


def test_unexplained_source_grade_does_not_supply_an_invented_interpretation():
    article = {"title": "边境通报", "text": "军方称，当前评估为1.5级，继续监视边境。"}
    with patch.object(news.llm, "generate_script", side_effect=[
        "军方称，边境评估为1.5级。", "军方表示，将继续监视边境。",
    ]) as generate:
        result = news.draft_script(article, 45, "2026-10-23")
    assert "绿色" not in result and "黄色" not in result and "升级" not in result
    prompt = generate.call_args.kwargs["video_script_prompt"]
    assert "原文未解释等级含义时，不猜测颜色、风险高低、升级或降级" in prompt


@pytest.mark.parametrize("script", [
    "泰方表示，边境局势仍需密切关注，军方正监视边境动向。",
    "气象部门通报，边境附近发生1.5级地震。",
    "气象局发布台风预警，中心附近风力达12级。",
    "泰柬关系紧张，军方表示边境仍需警戒。",
    "泰方表示，边境启动二级警戒。",
])
def test_clear_reporting_and_common_scientific_measurements_are_not_blocked(script):
    article = {"title": "最新通报", "text": script}
    with patch.object(news.llm, "generate_script", return_value=script) as generate:
        result = news.draft_script(article, 45, "2026-10-23")
    assert result == script + "泰国中文社10月23日报道。"
    generate.assert_called_once()


@pytest.mark.parametrize(("failure", "expected"), [
    ("Request timed out.", "模型接口请求超时"),
    ("Error: 401 Unauthorized", "401 Unauthorized"),
    ("模型返回空响应", "模型返回空响应"),
])
def test_narration_error_reports_the_actual_failure(failure, expected):
    article = {"title": "简讯", "text": "警方通报最新进展。"}
    with patch.object(news.llm, "generate_script", side_effect=ValueError(failure)) as generate:
        with pytest.raises(news.NewsImportError, match=expected) as caught:
            news.draft_script(article, 45, "2026-10-25")
    assert "右上角" not in str(caught.value)
    if "timed out" not in failure:
        assert "超时" not in str(caught.value)
    assert generate.call_args.kwargs["raise_on_failure"] is True
    generate.assert_called_once()


def test_over_target_narration_is_shortened_once_with_signoff_included():
    article = {"title": "警方通报", "text": "警方确认案件仍在调查。" * 20}
    with patch.object(news.llm, "generate_script", side_effect=[
        article["text"], "警方确认案件仍在调查。",
    ]) as generate:
        result = news.draft_script(article, 45, "2026-10-25")
    assert generate.call_count == 2
    assert "严格压缩到178字以内" in generate.call_args.kwargs["video_script_prompt"]
    assert result == "警方确认案件仍在调查。泰国中文社10月25日报道。"


def test_repeated_over_budget_narration_stops_before_tts():
    article = {"title": "警方通报", "text": "警方确认案件仍在调查。" * 20}
    with patch.object(news.llm, "generate_script", return_value=article["text"]) as generate:
        with pytest.raises(news.NewsImportError, match="字数上限198字"):
            news.draft_script(article, 45, "2026-10-25")
    assert generate.call_count == 3


def test_compression_preserves_facts_when_slightly_above_target_but_under_budget():
    script = "警方确认案件仍在调查。" * 16
    article = {"title": "警方通报", "text": script}
    with patch.object(news.llm, "generate_script", return_value=script) as generate:
        result = news.draft_script(article, 45, "2026-10-25")
    assert 178 < len(result) <= 198
    assert generate.call_count == 2


_MARKET_ARTICLE = {
    "title": "Aum美食市集将在曼谷开幕",
    "text": (
        "主办方宣布，AumAum美食市集于10月29日在曼谷拉抛尚泰商场一层开幕，持续至11月4日。"
        "活动有超过100家餐饮摊位，设优惠时段。主办方称，每天都有明星和互动活动。"
        "商家包括TheInternationalRestaurantName和AnotherVeryLongRestaurantName等。"
    ),
}
_LONG_MARKET_DRAFT = (
    "AumAum美食市集将在曼谷开幕，超过100家餐饮摊位参与。"
    + "商家包括TheInternationalRestaurantName和AnotherVeryLongRestaurantName。" * 4
    + "主办方称，每天都有明星和互动活动。市集10月29日开幕，持续至11月4日。"
)
_SHORT_MARKET_DRAFT = (
    "AumAum美食市集将在曼谷拉抛尚泰商场一层举行，超过100家餐饮摊位参与。"
    "活动设优惠时段，主办方称，每天都有明星和互动活动。"
    "市集10月29日开幕，持续至11月4日。"
)


def test_english_shop_list_gets_one_bounded_compression_without_cutting_the_story():
    revised = _LONG_MARKET_DRAFT.replace("AnotherVeryLongRestaurantName", "LongRestaurantName")
    with patch.object(news.llm, "generate_script", side_effect=[
        _LONG_MARKET_DRAFT, revised, _SHORT_MARKET_DRAFT,
    ]) as generate:
        result = news.draft_script(_MARKET_ARTICLE, 45, "2026-10-26")
    assert generate.call_count == 3
    assert result == _SHORT_MARKET_DRAFT + "泰国中文社10月26日报道。"
    assert len(result) <= 198
    assert "主办方称" in result
    assert result.endswith("市集10月29日开幕，持续至11月4日。泰国中文社10月26日报道。")
    initial_prompt = generate.call_args_list[0].kwargs["video_script_prompt"]
    assert "英文字母" in initial_prompt and "名单" in initial_prompt
    compression = generate.call_args_list[2].kwargs
    counted = len(news.ensure_footer(news.normalize_news_narration(revised), "2026-10-26"))
    body_budget = 178 - len(news.report_footer("2026-10-26"))
    assert str(counted) in compression["video_script_prompt"]
    assert str(body_budget) in compression["video_script_prompt"]
    assert "英文字母" in compression["video_script_prompt"]
    assert _MARKET_ARTICLE["text"] in compression["video_subject"]


def test_usable_original_is_kept_when_rewrite_becomes_longer():
    original = "警方确认案件仍在调查。" * 16
    article = {"title": "警方通报", "text": original}
    assert 178 < len(news.ensure_footer(original, "2026-10-26")) <= 198
    with patch.object(news.llm, "generate_script", side_effect=[
        original, original * 2,
    ]) as generate:
        result = news.draft_script(article, 45, "2026-10-26")
    assert result == news.ensure_footer(original, "2026-10-26")
    assert generate.call_count == 2


def test_usable_original_is_kept_when_optional_rewrite_times_out():
    original = "警方确认案件仍在调查。" * 16
    article = {"title": "警方通报", "text": original}
    with patch.object(news.llm, "generate_script", side_effect=[
        original, ValueError("Request timed out."),
    ]) as generate:
        result = news.draft_script(article, 45, "2026-10-26")
    assert result == news.ensure_footer(original, "2026-10-26")
    assert generate.call_count == 2


def test_a_factual_error_in_the_shorter_rewrite_cannot_replace_a_usable_original():
    original = "泰方表示，军方正持续监视泰柬边境动向。" * 9
    assert 178 < len(news.ensure_footer(original, "2026-10-26")) <= 198
    with patch.object(news.llm, "generate_script", side_effect=[
        original, "泰柬关系已升至1.5级。",
    ]) as generate:
        result = news.draft_script(_BORDER_ARTICLE, 45, "2026-10-26")
    assert result == news.ensure_footer(original, "2026-10-26")
    assert generate.call_count == 2


def test_third_compression_is_still_subject_to_factual_checks():
    article = {
        "title": "不信任辩论方案仍待协商",
        "text": (
            "政府提出将不信任辩论时间从3天增至4天。"
            "不信任动议尚未列入众议院议程，下一步须由三方党鞭商定辩论日期。"
        ),
    }
    long_draft = "政府提出将不信任辩论时间从3天增至4天，具体日期仍待三方党鞭协商。" * 8
    with patch.object(news.llm, "generate_script", side_effect=[
        long_draft, long_draft, "政府将不信任辩论从3天增至4天，为反对党增加约48小时。",
    ]) as generate:
        with pytest.raises(news.NewsImportError, match="事实校验未通过"):
            news.draft_script(article, 45, "2026-10-26")
    assert generate.call_count == 3
