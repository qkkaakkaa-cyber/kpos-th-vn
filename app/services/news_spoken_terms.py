"""Persisted Thai newsroom choices for speech and on-screen terminology."""
import os
import re

VERSION = 'th-apec-chinese-20261119'
_APEC = r'(?<![A-Za-z0-9_])A\s*\.?\s*P\s*\.?\s*E\s*\.?\s*C\.?(?![A-Za-z0-9_])'
_CHINESE = r'亚太(?:经济合作组织|经合组织)'
_PAIR = re.compile(rf'(?:{_CHINESE})\s*[（(]\s*(?:{_APEC})\s*[)）]|(?:{_APEC})\s*[（(]\s*(?:{_CHINESE})\s*[)）]', re.I)
_TERM = re.compile(rf'{_CHINESE}|{_APEC}', re.I)


def applies(text):
    return (os.environ.get('KPOS_WORKSPACE') == 'th'
            and bool(re.search(r'[\u3400-\u9fff]', text) or re.fullmatch(rf'\s*(?:{_APEC})[。！？!?,，\s]*', text, re.I)))


def _render(text, term):
    if not text or not applies(text):
        return text
    return _TERM.sub(term, _PAIR.sub(term, text))


def speech(text):
    """Never leave APEC to a Chinese voice's guessed letter/acronym reading."""
    return _render(text, '亚太经合组织')


def subtitles(text):
    return _render(text, 'APEC')
