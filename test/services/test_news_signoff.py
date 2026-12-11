from app.services.voice import _fluent_news_signoff


def test_news_signoff_date_is_one_phrase_without_changing_display_text():
    display = "河内五条地铁线建设合同签订。泰国中文社10月16日报道。"
    assert _fluent_news_signoff(display).endswith("泰国中文社十月十六日报道。")
    assert display.endswith("泰国中文社10月16日报道。")


def test_internal_signoff_spaces_and_commas_do_not_force_a_break():
    assert _fluent_news_signoff("泰国中文社，10月 23日，报道。") == "泰国中文社十月二十三日报道。"
    assert _fluent_news_signoff("泰国中文社2月2日报道。") == "泰国中文社二月二日报道。"
    assert _fluent_news_signoff("泰国中文社12月31日报道。") == "泰国中文社十二月三十一日报道。"
    assert _fluent_news_signoff("项目10月16日开工。") == "项目10月16日开工。"
