from PIL import Image

from app.services import news


def test_case_suffix_stays_with_its_noun_in_headlines():
    canvas = Image.new("RGB", (1080, 1920), "black")
    lines = news._draw_news_title(canvas, "泰国总理“茶水费”假转账截图案嫌疑人被移送法院申请羁押")
    assert "".join(lines) == "泰国总理“茶水费”假转账截图案嫌疑人被移送法院申请羁押"
    assert not any(line.startswith(("图案", "案")) for line in lines)
    assert any(line.endswith("截图案") for line in lines)
