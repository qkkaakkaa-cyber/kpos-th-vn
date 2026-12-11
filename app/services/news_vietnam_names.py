"""Preserve the anonymity used in Vietnamese newsroom sources."""

import re


MASKED_NAME_RULE = (
    "原文只写姓名缩写或部分隐去的姓名时，按原文确认的身份或角色称呼，"
    "例如“两名嫌疑人”“负责运营网站的嫌疑人”；不要把 L.V.S. 或 N.T.G. 扩写成完整中文姓名，"
    "不要按缩写猜姓或猜名字。原文已公开完整姓名的，照原文处理。"
    "括号内的注释不会播读，应将新闻事实和读者需要听到的称呼写在括号外。"
)

_INITIALS = r"[A-Z](?:[.．][ \t]*[A-Z]){2,3}[.．]?"
_DOTTED_ID = re.compile(rf"(?<![A-Za-z0-9._/@-]){_INITIALS}(?![A-Za-z0-9._/@-])")
_ALIASED_ID = re.compile(rf"(?P<han>[㐀-鿿]{{1,4}})[（(]\s*(?P<initials>{_INITIALS})\s*[）)]")
# Common family-name renderings help separate a name from preceding Chinese
# prose, which has no spaces between words.
_FAMILY_NAMES = frozenset("阮陳陈黎李范範黃黄胡何潘裴武吳吴鄧邓杜楊杨丁高鄭郑鄒邹梁劉刘蘇苏張张謝谢周陶袁枚梅馮冯翁朱曾宋駱骆")
_ID = r"[A-Z](?:·[A-Z]){2,3}"
_ID_OR_NOTE = rf"(?:{_ID}|（{_ID}）)"
_TWO_PEOPLE = re.compile(
    rf"(?P<role>[两兩二2](?:名|位)(?:嫌疑人|被告人?|涉案人员|網站運營者|网站运营者))"
    rf"\s*{_ID_OR_NOTE}\s*(?:和|与|與|及|、)\s*{_ID_OR_NOTE}(?![·A-Za-z0-9])\s*"
)


def normalize_masked_names(text: str) -> str:
    """Keep an anonymized identifier intact and remove unsupported aliases."""
    aliases = {}

    def replace_alias(match):
        preceding = match["han"]
        letters = re.findall(r"[A-Z]", match["initials"])
        identifier = "·".join(letters)
        length = len(letters)
        if len(preceding) >= length and preceding[-length] in _FAMILY_NAMES:
            aliases[preceding[-length:]] = identifier
            preceding = preceding[:-length]
        return preceding + "（" + identifier + "）"

    text = _ALIASED_ID.sub(replace_alias, text)
    if aliases:
        pattern = "|".join(re.escape(alias) for alias in sorted(aliases, key=len, reverse=True))
        text = re.sub(pattern, lambda match: aliases[match.group()], text)
    text = _DOTTED_ID.sub(lambda match: "·".join(re.findall(r"[A-Z]", match.group())), text)
    return _TWO_PEOPLE.sub(r"\g<role>", text)
