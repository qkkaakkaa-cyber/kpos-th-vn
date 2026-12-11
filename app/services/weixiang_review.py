"""Human review of sensitive works before handoff to the Thai publishing assistant."""

import hashlib
import hmac
import json
import re
import time
import unicodedata


_CHINESE_GOVERNMENT = re.compile(
    r"(?:中国|中國|中华人民共和国|中華人民共和國)(?:的)?"
    r"(?:政府|官方|外交部|国防部|國防部|国务院|國務院|公安部|海关|海關|"
    r"大使馆|大使館|领事馆|領事館|使馆|使館|外交官|军方|軍方|官员|官員|"
    r"国家主席|國家主席|总理|總理|副总理|副總理|部长|部長|省长|省長|市长|市長|主席|大使)"
    r"|(?:中国|中國)(?:驻|駐)[\u4e00-\u9fff]{0,12}(?:大使|使馆|使館|领事|領事)"
    r"|中方(?:政府|官员|官員|外交部|大使|发言人|發言人)|中领馆|中領館|中使馆|中使館"
    r"|中共中央|中共总书记|中共總書記|中国共产党|中國共產黨|习近平|習近平"
    r"|\b(?:Chinese|China(?:['’]s)?|PRC)\s+(?:central\s+)?"
    r"(?:government|authorities|officials?|president|premier|ambassador|embassy|consulate|"
    r"ministry|foreign minister|foreign ministry|defen[cs]e ministry|diplomats?)\b"
    r"|\b(?:People's Republic of China|Xi Jinping)\b"
    r"|(?:รัฐบาล|ประธานาธิบดี|นายกรัฐมนตรี|เจ้าหน้าที่รัฐบาล|สถานทูต|กระทรวงการต่างประเทศ)"
    r"(?:ของ|สาธารณรัฐประชาชน)?\s*จีน|สี\s*จิ้นผิง",
    re.IGNORECASE,
)
_GRAPHIC = re.compile(r"血腥画面|血腥畫面|血肉模糊|肢体残骸|肢體殘骸|画面.{0,12}(?:大量血迹|大量血跡|遗体特写|遺體特寫)")
CONFIRMATION_SECONDS = 15 * 60


def publication_text_labels(text):
    normalized = unicodedata.normalize("NFKC", text)
    labels = []
    if _GRAPHIC.search(normalized):
        labels.append("血腥或暴力画面")
    if _CHINESE_GOVERNMENT.search(normalized):
        labels.append("涉及中国政府或中国官员")
    return labels


def confirmation_cookie(work_id):
    return "kpos_work_review_" + work_id.replace("-", "")


def _confirmation_signature(work_id, value, session):
    return hmac.new(session.encode(), f"weixiang:{work_id}:{value}".encode(), hashlib.sha256).hexdigest()


def confirmation_value(work_id, revision, session):
    value = f"{int(time.time()) + CONFIRMATION_SECONDS}.{revision}"
    return value + "." + _confirmation_signature(work_id, value, session)


def confirmed_revision(work_id, cookie, session):
    if not session:
        return ""
    match = re.fullmatch(r"(\d{1,12})\.([0-9a-f]{64})\.([0-9a-f]{64})", cookie or "")
    if not match:
        return ""
    expires, revision, signature = match.groups()
    if int(expires) < time.time():
        return ""
    expected = _confirmation_signature(work_id, f"{expires}.{revision}", session)
    return revision if hmac.compare_digest(signature, expected) else ""


def _text(folder, record, request, works):
    script = works._read(folder / "script.json")
    prepared = script.get("params") or {}
    yield from (record.get("title"), request.get("video_subject"), request.get("news_manual_text"),
                request.get("video_script"), script.get("script"),
                prepared.get("video_script") if isinstance(prepared, dict) else None)
    for row in request.get("news_subtitle_cues") or ():
        if isinstance(row, dict):
            yield row.get("text")
    try:
        with (folder / "subtitle.srt").open(encoding="utf-8", errors="replace") as subtitles:
            yield subtitles.read(128_000)
    except FileNotFoundError:
        pass


def _stamp(path):
    try:
        stat = path.stat()
        return [path.name, stat.st_size, stat.st_mtime_ns]
    except FileNotFoundError:
        return None


def assessment(folder, record, works):
    """Return reasons and the exact revision an editor must review."""
    request = works._request(folder)
    values = [unicodedata.normalize("NFKC", text) for text in _text(folder, record, request, works)
              if isinstance(text, str)]
    text = "\n".join(values)
    review = record.get("review") or {}
    violence = (review.get("items") or {}).get("violence") or {}
    government = review.get("weixiang_government") or {}
    checks = []
    if _GRAPHIC.search(text) or violence.get("state") in ("look", "block"):
        checks.append(("graphic", "血腥或暴力画面", violence.get("note") or "请人工核对成片画面。"))
    elif violence.get("state") != "pass":
        checks.append(("visual_unchecked", "画面检查未完成", "请人工检查是否有血腥或暴力画面。"))
    if _CHINESE_GOVERNMENT.search(text) or government.get("state") in ("look", "block"):
        checks.append(("chinese_government", "涉及中国政府或中国官员",
                       government.get("note") or "请核对身份、职务及相关内容。"))
    if not checks:
        return [], ""
    cover = works._existing_cover(folder, record)
    data = [text, checks, _stamp(folder / "final-1.mp4"), _stamp(cover) if cover else None]
    revision = hashlib.sha256(json.dumps(data, ensure_ascii=False).encode()).hexdigest()
    return checks, revision


def pending(folder, record, works):
    checks, revision = assessment(folder, record, works)
    if revision and (record.get("weixiang_review_approval") or {}).get("revision") != revision:
        return checks, revision
    return [], ""


def notice(checks):
    return "狗子助手待人工审核。 " + "；".join(f"{label}：{note}" for _, label, note in checks)
