from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, features
import pytest

from app.services import news, text_breaks, video
from app.utils import utils


@pytest.mark.parametrize("title,lines", [
    ("泰GL剧《Final Round》开机 木兰与椰蜜首度搭档", ["泰GL剧《Final Round》开机", "木兰与椰蜜首度搭档"]),
    ("泰国洪灾补偿首批84亿铢拨付 储蓄银行23日起转账", ["泰国洪灾补偿首批84亿铢拨付", "储蓄银行23日起转账"]),
])
def test_headline_clauses_do_not_split_english_names_or_titles(title, lines):
    canvas = Image.new("RGB", (1080, 1920), "black")
    assert news._draw_news_title(canvas, title) == lines


@pytest.mark.parametrize("title,phrase", [
    ("泰星James Jirayu称9个月儿子体重在正常范围", "James Jirayu"),
    ("泰国歌手Jaa邀James Su合作Live Session版《Your Light》", "James Su"),
])
def test_headline_lines_keep_english_names_together(title, phrase):
    canvas = Image.new("RGB", (1080, 1920), "black")
    lines = news._draw_news_title(canvas, title)
    assert any(phrase in line for line in lines)


def test_split_clauses_and_tokens():
    assert text_breaks.split_clauses("泰星James Jirayu称 儿子体重正常") == ["泰星James Jirayu称", "儿子体重正常"]
    tokens = text_breaks.break_tokens("泰GL剧《Final Round》已正式开机")
    assert "".join(tokens) == "泰GL剧《Final Round》已正式开机"
    assert any("《Final Round》" in token for token in tokens)


def test_portrait_cover_keeps_heritage_result_and_next_clause_on_separate_lines():
    title = "见证泰服申遗成功！思蕊梵公主谈当时的心情"
    clauses = ["见证泰服申遗成功！", "思蕊梵公主谈当时的心情"]
    assert text_breaks.split_clauses(title) == clauses
    assert any("申遗成功" in token for token in text_breaks.break_tokens(title))
    assert text_breaks.split_clauses("公主称“申遗成功！” 泰方发布公告") == [
        "公主称“申遗成功！”", "泰方发布公告",
    ]
    canvas = Image.new("RGB", (1080, 1920), "black")
    font = str(Path(utils.font_dir()) / news.NEWS_TITLE_FONT)
    assert news._draw_cover_headline(canvas, title, font, None) == clauses


@pytest.mark.skipif(not features.check_feature("raqm"), reason="Thai font shaping requires RAQM")
def test_cover_draws_distinct_thai_glyphs_and_preserves_mixed_title():
    path = str(Path(utils.font_dir()) / news.NEWS_TITLE_FONT)
    font = news._headline_font(path, 72, True)
    images = []
    for char in "กข":
        image = Image.new("RGB", (120, 100), "black")
        news._paint_headline(ImageDraw.Draw(image), (10, 85), char, font, "white", 0, "black")
        images.append(image)
    assert all(image.getbbox() for image in images) and images[0].tobytes() != images[1].tobytes()
    canvas = Image.new("RGB", (1080, 1920), "black")
    title = "公主谈感受 วันนี้เราดีใจมาก"
    assert news._draw_cover_headline(canvas, title, path, None) == title.split()
    assert canvas.getbbox()


@pytest.mark.parametrize("text,phrase", [
    ("泰GL剧《Final Round》已正式开机拍摄首场戏", "《Final Round》"),
    ("泰国演员James Jirayu确认9个月大儿子体重处于正常范围", "James Jirayu"),
])
def test_chinese_subtitles_keep_english_names_on_one_line(text, phrase):
    font = str(Path(utils.font_dir()) / "SourceHanSansSC-Heavy.otf")
    wrapped, _ = video.wrap_text(text, 772, font=font, fontsize=40)
    assert "\n" in wrapped
    assert any(phrase in line for line in wrapped.split("\n"))
    measure = ImageFont.truetype(font, 40)
    assert all(measure.getbbox(line)[2] - measure.getbbox(line)[0] <= 772 for line in wrapped.split("\n"))
