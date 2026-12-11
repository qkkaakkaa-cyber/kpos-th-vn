"""Where a Chinese news title or subtitle may break onto a new line.

Breaks fall between Chinese words (jieba) or at spaces between Chinese text,
never inside an English name or phrase ("James Jirayu", "Final Round"), a
short 《book/show title》, or a number with its unit, and never put closing
punctuation at the start of a line.
"""

from functools import lru_cache
import re
import unicodedata

try:
    import jieba
except ImportError:  # pragma: no cover - jieba ships with the app
    jieba = None

_CJK = re.compile(r"[㐀-鿿豈-﫿]")
_THAI = re.compile(r"[\u0e01-\u0e5b]")
_LATIN_PHRASE = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9.'’&+\-]*(?:[  ]+[A-Za-z0-9][A-Za-z0-9.'’&+\-]*)*"
)
_SHORT_QUOTED = re.compile(r"《[^《》\n]{1,16}》|「[^「」\n]{1,16}」|“[^“”\n]{1,16}”")
_HERITAGE_RESULT = re.compile(r"申遗(?:成功|获批|通过|失败|受阻)")
_NUMBER_UNIT = re.compile(
    r"[0-9]+(?:[.,][0-9]+)*(?:%|％|万亿|千万|百万|十万|亿|万|千|百)?"
    r"(?:泰铢|美元|人民币|港元|元|铢|人|户|家|例|岁|倍|个|名|年|月|日起?|号)?"
)
_NO_LINE_START = "，。！？；：、）》】」』”’%％,.;:!?)]}"
_NO_LINE_END = "（《【「『“‘([{"
_LATIN_CHAR = re.compile(r"[A-Za-z0-9.'’&+\-]")


def has_cjk(text):
    return bool(_CJK.search(text or ""))


def has_thai(text):
    return bool(_THAI.search(text or ""))


# News words the default dictionary splits badly: "截图案" became 截/图案, so a
# headline broke as "…截 / 图案嫌疑人…" (reads as "pattern suspect").
_EXTRA_WORDS = ("截图", "截屏", "转账截图", "聊天截图")
_extra_words_loaded = False


def _words(text):
    global _extra_words_loaded
    if jieba is None:
        return list(text)
    if not _extra_words_loaded:
        for word in _EXTRA_WORDS:
            jieba.suggest_freq(word, tune=True)
        _extra_words_loaded = True
    return jieba.cut(text)


@lru_cache(maxsize=1024)
def break_tokens(text):
    """Split text into pieces that may each start a new line; joined they equal text."""
    if not text:
        return ()
    boundaries, position = set(), 0
    for word in _words(text):
        position += len(word)
        boundaries.add(position)
    for pattern in (_LATIN_PHRASE, _SHORT_QUOTED, _NUMBER_UNIT, _HERITAGE_RESULT):
        for match in pattern.finditer(text):
            boundaries.difference_update(range(match.start() + 1, match.end()))
    keep = []
    for index in sorted(boundaries):
        if index >= len(text):
            continue
        if text[index] in _NO_LINE_START or text[index - 1] in _NO_LINE_END:
            continue
        if has_thai(text[index]) and (unicodedata.category(text[index]).startswith("M")
                                     or text[index - 1] in "เแโใไ"):
            continue
        # "案" marks the case of the noun before it (截图案、诈骗案); a line
        # starting with it detaches it and can form a different word.
        if text[index] == "案":
            continue
        # A space belongs to the token before it, so a line never starts with one.
        if text[index].isspace():
            continue
        keep.append(index)
    tokens, start = [], 0
    for end in keep + [len(text)]:
        if end > start:
            tokens.append(text[start:end])
            start = end
    return tuple(tokens)


def split_clauses(title):
    """Split a headline at sentence punctuation or spaces between Chinese parts.

    A space inside an English phrase ("Final Round") or inside 《》 is not a
    clause break.
    """
    parts, current, depth = [], "", 0
    for index, char in enumerate(title):
        if char in "《「“":
            depth += 1
        elif char in "》」”":
            depth = max(0, depth - 1)
        if depth == 0 and char in "，；":
            parts.append(current)
            current = ""
            continue
        if depth == 0 and char.isspace():
            before = title[:index].rstrip()[-1:]
            after = title[index + 1:].lstrip()[:1]
            if not (before and after and _LATIN_CHAR.match(before) and _LATIN_CHAR.match(after)):
                parts.append(current)
                current = ""
                continue
        current += char
        if depth == 0 and char in "。！？" and title[index + 1:index + 2] not in _NO_LINE_START:
            parts.append(current)
            current = ""
    parts.append(current)
    return [part.strip() for part in parts if part.strip()]
