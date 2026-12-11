"""Semantic regression cases for contradictory hours and unsettled debate dates."""

import pytest

from app.services.news_facts import FACTUAL_REQUIREMENT, factual_wording_issues


MANUAL_CASE = {
    "title": "泰国中央调查局通报一名中国籍男子因逾期居留被捕",
    "published_date": "2026-11-15",
    "text": ("刘某于2025年11月11日入境泰国。2026年11月12日上午11时45分，"
             "警方因逾期居留在曼谷将他抓获。11月15日，泰国中央调查局通报案件。"),
}


@pytest.mark.parametrize("source", [
    MANUAL_CASE["text"],
    ("เจ้าหน้าที่ตรวจสอบพบว่าได้เดินทางออกจากประเทศจีนและเข้ามาพำนักในราชอาณาจักรไทยเมื่อวันที่ "
     "11 พฤศจิกายน 2568 โดยได้รับอนุญาตให้อยู่ถึงวันที่ 9 มกราคม 2569 "
     "กระทั่งวันที่ 12 พฤศจิกายน 2569 เวลาประมาณ 11.45 น. เจ้าหน้าที่เข้าตรวจสอบและควบคุมตัว"),
])
def test_case_dates_require_cross_year_entry_and_reject_using_publication_as_arrest(source):
    article = {**MANUAL_CASE, "text": source}
    issues = factual_wording_issues("他11月11日入泰国，15被抓。", article)
    assert len(issues) == 2
    assert any("跨年必须写明2025年" in issue and "11月11日" in issue for issue in issues)
    assert any("抓捕" in issue and "11月12日" in issue for issue in issues)
    assert not factual_wording_issues(
        "他于2025年11月11日入境泰国。泰国警方11月12日在曼谷将他抓获。"
        "泰国中央调查局11月15日通报此案。", article)


def test_case_date_check_respects_notice_and_ambiguous_arrest_sources():
    assert not factual_wording_issues("11月15日，泰国中央调查局通报刘某被捕。", MANUAL_CASE)
    assert not factual_wording_issues("刘某在3号公寓被捕。", MANUAL_CASE)
    conflicting = {**MANUAL_CASE, "text": MANUAL_CASE["text"] + "另一家媒体称他11月13日被捕。"}
    assert not factual_wording_issues("11月13日被捕。", conflicting)


DEBATE_ARTICLE = {
    "title": "泰政府称不信任辩论增至4天，反对党仍坚持5天",
    "text": (
        "埃卡波表示，政府已将不信任辩论时间从3天增至4天，为反对党增加约48小时。"
        "埃卡波称，政府已安排从10月26日下午至10月30日进行辩论并在30日午夜后表决。"
        "不信任动议尚未列入众议院议程，下一步须由三方党鞭商定辩论日期。"
    ),
}


@pytest.mark.parametrize("script", [
    "政府已把辩论从3天增至4天，为反对党增加约48小时。",
    "政府把辩论从三天改成四天，为反对党增加四十八小时。",
    "政府把辩论从３天增至４天，为反对党增加約４８小時。",
    "政府把辯論從三天增至四天，為反對黨增加約四十八小時。",
    "辩论由3天延长到4天。这将为反对党增加48小时。",
])
def test_rejects_conflicting_hours_even_when_the_source_contains_them(script):
    issues = factual_wording_issues(script, DEBATE_ARTICLE)
    assert any("小时" in issue and "删除" in issue for issue in issues)


@pytest.mark.parametrize("script", [
    "政府称辩论方案由3天增至4天。",
    "反对党仍要求5天，政府方案是4天。",
    "警方对另一名嫌疑人延长拘留48小时。",
    "政府增设24小时服务热线。",
    "政府增加24小时服务热线的人员。",
    "辩论由3天改为4天，并非增加48小时。",
])
def test_omitting_conversion_and_unrelated_hours_are_not_rejected(script):
    assert not factual_wording_issues(script, DEBATE_ARTICLE)


def test_two_extra_calendar_days_can_be_reported_as_forty_eight_hours():
    article = {"title": "展览延期", "text": "展览从3天延长至5天，增加48小时。"}
    assert not factual_wording_issues("展览从三天延长到五天，增加四十八小时。", article)


def test_multiple_duration_changes_are_matched_to_the_same_activity():
    article = {
        "title": "本周安排",
        "text": "辩论从3天改为4天。展览由3天延长至5天。培训从2天延长至3天。",
    }
    assert not factual_wording_issues("展览由3天延长至5天，增加48小时。", article)
    assert factual_wording_issues("辩论从3天改为4天，增加48小时。", article)


@pytest.mark.parametrize("script", [
    "政府已安排10月26日下午至30日辩论，30日午夜后表决。",
    "辩论日期须由三方党鞭商定。政府已安排10月26日至30日辩论。",
    "政府已确定10月26日至30日进行辩论。正式日程仍待协商。",
    "不信任辩论定于10月26日举行。",
    "辩论将在10月26日举行。",
    "辯論已經確定將於10月26日至30日舉行。",
    "不信任辩论的正式日程已经敲定。",
    "辩论日期定在10月26日。",
    "政府提出的辩论方案已正式确定在10月26日举行。",
    "各方已经确定政府提出的10月26日辩论方案。",
    "埃卡波称，辩论日期已经确定。正式日程仍待协商。",
])
def test_pending_schedule_cannot_become_a_settled_schedule(script):
    issues = factual_wording_issues(script, DEBATE_ARTICLE)
    assert any("仍待协商" in issue for issue in issues)


@pytest.mark.parametrize("script", [
    "政府提出10月26日至30日辩论的方案，正式日期仍待三方党鞭协商。",
    "埃卡波称，政府已安排10月26日至30日辩论。正式日期仍待三方党鞭协商。",
    "政府提出10月26日至30日辩论方案。",
    "不信任动议尚未列入议程，辩论日期仍待三方党鞭商定。",
    "反对党本周坚持5天，若在11月则可接受4天。",
    "辩论日期仍待协商。反对党已确定出席辩论的代表名单。",
    "辩论日期仍待协商。政府已确定10月26日举行内阁会议。",
    "辩论日期仍待协商。内阁巡回会议定于11月2日至3日举行。",
])
def test_proposals_attribution_pending_state_and_unrelated_dates_are_preserved(script):
    assert not factual_wording_issues(script, DEBATE_ARTICLE)


def test_later_explicit_confirmation_can_supersede_earlier_pending_background():
    article = {
        "title": "辩论日期确认",
        "text": (
            "此前不信任辩论日期仍待三方协商。"
            "随后三方党鞭已正式确定辩论将于10月26日举行。"
        ),
    }
    assert not factual_wording_issues("不信任辩论将于10月26日举行。", article)


def test_confirmed_different_event_does_not_resolve_pending_debate():
    article = {
        "title": "议会工作安排",
        "text": "辩论日期仍待协商。政府已正式确定内阁会议将在10月26日举行。",
    }
    assert factual_wording_issues("辩论将于10月26日举行。", article)


def test_source_with_a_confirmed_schedule_does_not_trigger_pending_guard():
    article = {"title": "辩论日程", "text": "三方已正式商定辩论于10月26日至30日举行。"}
    assert not factual_wording_issues("不信任辩论已确定10月26日至30日进行。", article)


def test_pending_representative_list_does_not_make_a_confirmed_schedule_pending():
    article = {
        "title": "辩论准备",
        "text": "不信任辩论定于10月26日举行，反对党代表名单尚未确定。",
    }
    assert not factual_wording_issues("不信任辩论将在10月26日举行。", article)


def test_unconfirmed_date_also_keeps_its_pending_status():
    article = {"title": "辩论日程", "text": "辩论日期未获确认，仍需协商。"}
    assert factual_wording_issues("不信任辩论将在10月26日举行。", article)


TARIFF_NOTICE = {
    "title": "USTR提议对泰国商品征收不超过18%的301关税，启动公众征询",
    "text": (
        "美国贸易代表办公室11月25日提出回应措施。公众书面意见及申请出席听证、"
        "提交证词摘要的期限为2027年1月5日；公开听证定于2027年1月25日在华盛顿开始。"
        "该通知尚未确定最终征收日期，方案仍处于征询阶段。"
    ),
}


def test_open_tariff_effective_date_does_not_make_the_official_hearing_date_pending():
    script = ("书面意见2027年1月5日截止，听证1月25日在华盛顿举行。"
              "最终何时开征，通知尚未确定。")
    assert not factual_wording_issues(script, TARIFF_NOTICE)


@pytest.mark.parametrize("claim", [
    "关税将于2027年1月25日正式实施。",
    "美国将于2027年1月25日加征关税。",
    "最终征收日期已确定为2027年1月25日。",
])
def test_hearing_date_cannot_be_reused_as_a_settled_tariff_start(claim):
    assert any("开征日期" in issue for issue in factual_wording_issues(claim, TARIFF_NOTICE))


def test_pending_hearing_is_checked_separately_from_a_confirmed_effective_date():
    article = {"title": "关税实施安排", "text":
               "关税已确定于2027年2月1日实施。另一场公开听证的时间尚未确定。"}
    assert not factual_wording_issues("关税将于2027年2月1日实施。", article)
    assert factual_wording_issues("公开听证将于2027年2月1日举行。", article)


@pytest.mark.parametrize("claim", ["各方已经确定", "各方已采纳方案", "各方已同意"])
def test_conditional_willingness_is_not_already_adopted(claim):
    article = {
        "title": "辩论天数讨论",
        "text": "反对党愿将辩论从3天增至4天，最终方案仍待协商。",
    }
    assert factual_wording_issues(claim + "将辩论从3天增至4天。", article)
    assert not factual_wording_issues("反对党愿将辩论从3天增至4天，方案仍待协商。", article)


def test_prompt_requires_preserving_proposals_conditions_and_no_invented_conversion():
    for phrase in ("不自行换算", "原文的天数与小时说法矛盾", "仍待协商", "归因", "意愿"):
        assert phrase in FACTUAL_REQUIREMENT


UPDATED_DEBATE_ARTICLE = {
    "title": "泰国反对党将不信任辩论时限降至4天",
    "text": (
        "沙提表示，反对党准备将辩论时间从5天60小时降至4天约48至50小时，"
        "但坚持辩论全部18名部长。反对党联盟将于本周三13时左右开会讨论。"
        "10月22日三方党鞭会议未达成结论。"
        "议长已安排按常规议程开会、未列入不信任辩论议程。"
        "之后等待政府通知新日期，再召开三方党鞭会议确定时间。"
    ),
}


@pytest.mark.parametrize("script", [
    "不信任辩论已确定10月27日至29日举行。",
    "政府已安排10月26日至29日辩论。",
    "三方已正式商定辩论日程。",
    "各方已同意将辩论由5天减至4天。",
    "各方已采纳将辩论从5天减为4天的方案。",
])
def test_updated_source_still_does_not_establish_common_dates_or_adopted_days(script):
    assert factual_wording_issues(script, UPDATED_DEBATE_ARTICLE)


@pytest.mark.parametrize("script", [
    "反对党准备将辩论从5天减至4天，日期仍待三方协商。",
    "沙提称反对党打算将辩论从5天降至4天，仍须协调日期。",
    "议长已安排按常规议程开会，但未列入不信任辩论议程。",
    "反对党联盟将于本周三13时左右开会讨论。辩论日期仍待协商。",
    "等待政府通知新日期，再召开三方党鞭会议确定时间。",
])
def test_updated_source_regular_meetings_and_proposals_do_not_become_debate_dates(script):
    assert not factual_wording_issues(script, UPDATED_DEBATE_ARTICLE)


@pytest.mark.parametrize("pending", [
    "三方党鞭会议未达成结论。",
    "不信任辩论未列入议程。",
    "等待政府通知新日期，再召开三方党鞭会议确定时间。",
])
def test_updated_pending_phrases_alone_are_sufficient_to_keep_dates_unconfirmed(pending):
    article = {"title": "不信任辩论日程", "text": pending}
    assert factual_wording_issues("不信任辩论已确定10月27日举行。", article)
