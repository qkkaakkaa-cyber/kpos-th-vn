"""Country defaults for the KPOS news templates."""

import os
from zoneinfo import ZoneInfo

from app.services import news_military


_WORKSPACE = os.environ.get("KPOS_WORKSPACE", "").strip().lower()
IS_MALAYSIA = _WORKSPACE == "my"
IS_VIETNAM = _WORKSPACE == "vn"
VIETNAM_MEDIA = ("vnexpress.net", "tuoitre.vn", "vietnamnet.vn", "thanhnien.vn", "vietnamplus.vn", "baochinhphu.vn")
_COUNTRY_DEFAULTS = {
    "my": ("大马中文社", "damanews.com", "dama-news-background.png", "Asia/Kuala_Lumpur"),
    "vn": ("越南中文社", "yuenan.com", "yuenan-news-background.png", "Asia/Ho_Chi_Minh"),
    "th": ("泰国中文社", "thais.com", "thais-news-background.png", "Asia/Bangkok"),
}
BRAND, SITE_HOST, BACKGROUND, _TIMEZONE = _COUNTRY_DEFAULTS.get(_WORKSPACE, _COUNTRY_DEFAULTS["th"])
if news_military.in_render():
    BACKGROUND = news_military.NEWSROOM_BACKGROUND
NEWS_TIMEZONE = ZoneInfo(_TIMEZONE)
STYLE_GUIDE = "news_style_guide_my.md" if IS_MALAYSIA else "news_style_guide.md"
MIN_ARTICLE_IMAGES = 2 if IS_MALAYSIA else 1

MALAYSIA_NAMES = (
    "马来西亚人物使用资料已确认的姓名或通用中文译名，全文统一。"
    "保留姓名必要部分，不套用泰国人名省姓规则，不自行拆分或补全姓名。"
    "原文只给罗马字拼写、没有可核实中文姓名时，保留原拼写，不猜汉字。"
    "区分国籍、族群和宗教，不把马来西亚华人写成中国公民。"
)

MALAYSIA_TRANSLATION = (
    "将马来文或英文中的马来西亚州、联邦直辖区、城市、政府机构和职务译成当地常用的中文名称。"
    "原文保留的专名照录，不把头衔当作姓名，不把逮捕、延扣、提控和定罪混写。"
)

MALAYSIA_STYLE = (
    "品牌名称为大马中文社。报道用简体中文和大马华文读者熟悉的用语。"
    "日期采用公历，事件时间与刊登日期分开。相对日期必须依据原文，不能把旧闻写成当天发生。"
    "金额准确保留币种和数量级：RM 或 MYR 用令吉，sen 用仙，100仙等于1令吉。"
    "不自行做汇率换算。按原文准确区分联邦、州和地方政府，以及马来半岛、沙巴和砂拉越。"
    "保留原文给出的州、城市或县及必要地点，地域范围不能扩大。"
    "中文使用全角标点和中文引号。小数点、网址、代码、专名内的符号照原样。"
    "标题末尾不加标点，口播不使用斜杠或长串括号，单位写成可以直接读出的说法。"
)
