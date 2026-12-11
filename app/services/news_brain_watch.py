"""Standing searches over what the News Brain has collected: Chinese nationals in crime cases, and China-related news.

They read the snapshot only (news-site reports and the Facebook posts that were actually collected).
Nothing is fetched from outside and Facebook itself is not searched. Matching is by words, with three guards:
* Latin words match whole words only ("drug" does not match "drugstore");
* a crime case needs a word for a Chinese person close to a crime word, not just "China" somewhere in the text;
* a report counts only if it was published (or, with no publish time, collected) inside the time window.
An editor still has to read what comes up.
"""

from __future__ import annotations

from datetime import datetime, timedelta
import os
from pathlib import Path
import re
import sqlite3
import unicodedata
from contextlib import closing

from app.services import news_brain as brain
from app.services.news_country import IS_VIETNAM


NEAR = 60            # a person word and a crime word must be this close (characters) to make a case

# A Chinese person or group of people. Deliberately not "China", "Chinese investment" and the like.
PERSON = ("คนจีน", "ชาวจีน", "หนุ่มจีน", "สาวจีน", "ชายจีน", "หญิงจีน", "สัญชาติจีน", "นักท่องเที่ยวจีน", "นักธุรกิจจีน",
          "นักศึกษาจีน", "แรงงานจีน", "จีนเทา", "แก๊งจีน", "เหยื่อชาวจีน",
          "中国籍", "中国人", "中国公民", "中国游客", "中国男子", "中国女子", "中国夫妇", "中国学生", "中国商人", "中国劳工",
          "华人男子", "华人女子", "中国籍男子", "中国籍女子",
          "chinese national", "chinese nationals", "chinese man", "chinese woman", "chinese men", "chinese women",
          "chinese tourist", "chinese tourists", "chinese citizen", "chinese citizens", "chinese suspect", "chinese suspects",
          "chinese gang", "chinese couple", "chinese student", "chinese businessman")
CRIME = ("จับกุม", "ฉ้อโกง", "หลอกลวง", "คอลเซ็นเตอร์", "ลักพาตัว", "เรียกค่าไถ่", "ฆาตกรรม", "ถูกฆ่า", "ฆ่าหั่นศพ", "ยาเสพติด",
         "ฟอกเงิน", "พนันออนไลน์", "ค้ามนุษย์", "ทำร้ายร่างกาย", "หมายจับ", "ปล้น", "ลักทรัพย์", "บัญชีม้า", "ผู้ต้องหา",
         "อุ้มเรียกค่าไถ่", "ลักลอบเข้าเมือง", "อยู่เกินกำหนด", "ธุรกิจสีเทา", "ซิมบ็อกซ์", "ข่มขืน", "อนาจาร", "ยิง", "แทง",
         "逮捕", "抓获", "落网", "被捕", "拘留", "诈骗", "电诈", "绑架", "勒索", "谋杀", "杀害", "遇害", "毒品", "贩毒", "洗钱",
         "赌博", "网赌", "人口贩运", "通缉", "抢劫", "盗窃", "非法滞留", "非法入境", "非法务工", "嫌疑人", "性侵", "枪击", "刺伤",
         "arrest", "arrested", "arrests", "scam", "scams", "scammer", "scammers", "fraud", "kidnap", "kidnapped", "kidnapping",
         "ransom", "murder", "murdered", "killed", "drug", "drugs", "narcotics", "laundering", "gambling", "trafficking",
         "robbery", "robbed", "theft", "overstay", "overstayed", "suspect", "suspects", "raid", "raided", "stabbed")
# Wider China-related subjects for the hot list only: the country, money, travel and the two governments.
BROAD = ("จีน", "ทุนจีน", "สถานทูตจีน", "ตลาดจีน", "สินค้าจีน", "รถไฟไทย-จีน", "รถไฟความเร็วสูงไทย-จีน", "ไทย-จีน", "ไทยจีน",
         "ความสัมพันธ์ไทย-จีน", "ฟรีวีซ่าจีน", "วีซ่าจีน",
         "中国", "中方", "中资", "华人", "华侨", "中泰", "泰中", "中泰铁路", "中泰高铁", "中老泰", "中国大使馆", "中国驻泰", "人民币",
         "china", "chinese", "sino-thai", "thai-chinese", "china-thailand", "thailand-china", "beijing", "yuan")
# Phrases that contain a crime word but are not about crime; blanked before matching.
HARMLESS = ("ฆ่าเชื้อ", "ยาฆ่าแมลง", "ยิงสัญญาณ", "ยิงประตู", "ยิงจรวด", "消毒", "药店", "药品")

if IS_VIETNAM:
    PERSON += ("người trung quốc", "quốc tịch trung quốc", "công dân trung quốc", "du khách trung quốc",
               "lao động trung quốc", "nghi phạm người trung quốc")
    CRIME += ("bắt giữ", "bị bắt", "tạm giam", "khởi tố", "truy nã", "lừa đảo", "bắt cóc", "tống tiền",
              "giết người", "ma túy", "rửa tiền", "tổ chức đánh bạc", "buôn người", "nhập cảnh trái phép")
    BROAD += ("trung quốc", "bắc kinh", "việt trung", "việt nam - trung quốc", "trung - việt",
              "中越", "越中", "中国驻越", "sino-vietnamese")

TOPICS = {
    "china_crime": {"title": "涉华案件", "note": "报道里提到中国人，并在附近出现案件用词。"},
    "china": {"title": "涉华热点", "note": "报道提到中国人、中国或中泰之间的事务。"},
}
if IS_VIETNAM:
    TOPICS["china"]["note"] = "报道提到中国人、中国或中越之间的事务。"
PUBLIC_TOPICS = [{"key": key, "title": value["title"]} for key, value in TOPICS.items()]


def _pattern(words):
    parts = []
    for word in sorted({brain.search_text(word) for word in words}, key=len, reverse=True):
        escaped = re.escape(word)
        # Latin words: whole words only. Thai and Chinese have no spaces, so they match as written.
        latin = all(ch.isascii() or "LATIN" in unicodedata.name(ch, "") for ch in word)
        parts.append(rf"(?<![^\W_]){escaped}(?![^\W_])" if latin and IS_VIETNAM else
                     rf"(?<![a-z0-9]){escaped}(?![a-z0-9])" if re.fullmatch(r"[a-z0-9 \-]+", word) else escaped)
    return re.compile("|".join(parts))


_PERSON, _CRIME, _BROAD = _pattern(PERSON), _pattern(CRIME), _pattern((*PERSON, *BROAD))
_HARMLESS = re.compile("|".join(re.escape(brain.search_text(word)) for word in HARMLESS))


def match(topic, text):
    """Words that make `text` belong to the topic, or [] when it does not."""
    text = _HARMLESS.sub(lambda found: " " * len(found.group()), brain.search_text(text))
    if topic == "china":
        found = [hit.group() for hit in _BROAD.finditer(text)]
        return list(dict.fromkeys(found))[:6]
    people = [(hit.start(), hit.end(), hit.group()) for hit in _PERSON.finditer(text)]
    if not people:
        return []
    for crime in _CRIME.finditer(text):
        for start, end, person in people:
            if crime.start() >= end and crime.start() - end <= NEAR or start >= crime.end() and start - crime.end() <= NEAR \
                    or (crime.start() < end and start < crime.end()):
                return [person, crime.group()]
    return []


def _when(published, seen, end):
    """The time a report counts for: when it was published, else when it was collected."""
    limit = (datetime.fromisoformat(end) + timedelta(minutes=5)).isoformat(timespec="seconds")
    published = brain.timestamp(published) if published else None
    return published if published and published <= limit else brain.timestamp(seen) if seen else None


def _outlet(media, url):
    media = str(media or "").strip().lower()
    if media:
        return media
    host, _, path = brain.url_key(url).partition("/")
    return host + "/" + path.split("/")[0].split("?")[0] if brain.is_facebook(url) else host


_scan = {}      # snapshot file -> (file signature, reports, {topic: {report id: words}})


def _reports(db, topic):
    """All usable reports of the snapshot and, per report, the words that put it in the topic.

    Word matching does not depend on the time window, and a snapshot file never changes once written,
    so both are worked out once per file and reused until the file is replaced.
    """
    path = next((row[2] for row in db.execute("PRAGMA database_list") if row[1] == "main"), "")
    signature = None
    if path:
        try:
            stat = os.stat(path)
            signature = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
        except OSError:
            signature = None
    kept = _scan.get(path) if signature else None
    if not kept or kept[0] != signature:
        rows = [dict(row) for row in db.execute(
            f"SELECT {brain._SOURCE_FIELDS}, event_id, media_key, search_text FROM sources "
            "WHERE state<>'filtered' AND first_seen IS NOT NULL")]
        for row in rows:
            row["_facebook"] = brain.is_facebook(row["url"])
            row["_outlet"] = _outlet(row["media_key"], row["url"])
        kept = (signature, rows, {})
        if signature:
            _scan.clear()
            _scan[path] = kept
    if topic not in kept[2]:
        kept[2][topic] = {row["id"]: words for row in kept[1] if (words := match(topic, row["search_text"] or row["title"]))}
    return kept[1], kept[2][topic]


def search(db, topic, *, start, end, unpublished=False, limit=30, offset=0):
    """Events and unassigned reports of a topic inside [start, end], newest match first.

    A report belongs to the window by its publish time; a report without one, by its collection time.
    A report published before the window is left out even if it was collected just now.
    An event is listed when at least one report in the window matches the topic.
    """
    by_event, loose = {}, []
    scope = {"news_reports": 0, "news_outlets": set(), "facebook_posts": 0, "facebook_pages": set()}
    reports, matched = _reports(db, topic)
    for row in reports:
        if row["first_seen"] > end or (row["first_seen"] < start and not (row["published_at"] and row["published_at"] >= start)):
            continue
        when = _when(row["published_at"], row["first_seen"], end)
        if when is None or not start <= when <= end:
            continue
        facebook = row["_facebook"]
        scope["facebook_posts" if facebook else "news_reports"] += 1
        scope["facebook_pages" if facebook else "news_outlets"].add(row["_outlet"])
        words = matched.get(row["id"])
        if not words:
            continue
        if row["event_id"] is None:
            item = brain._source({key: value for key, value in row.items()
                                  if key not in ("event_id", "media_key", "search_text") and not key.startswith("_")})
            item.update(watch_time=when, watch_words=words, facebook=facebook)
            loose.append(item)
        else:
            entry = by_event.setdefault(row["event_id"], {"count": 0, "latest": "", "words": []})
            entry["count"] += 1
            entry["latest"] = max(entry["latest"], when)
            entry["words"] = list(dict.fromkeys([*entry["words"], *words]))[:6]
    events = []
    ids = list(by_event)
    for at in range(0, len(ids), 400):
        batch = ids[at:at + 400]
        for row in db.execute(f"SELECT {brain._EVENT_FIELDS} FROM events e "
                              f"WHERE e.merged_into IS NULL AND e.id IN ({','.join('?' for _ in batch)})", batch):
            entry = by_event[row["id"]]
            item = brain._event(row)
            if unpublished and item["is_published"]:
                continue
            item.update(watch_matches=entry["count"], watch_time=entry["latest"], watch_words=entry["words"])
            events.append(item)
    events.sort(key=lambda item: (item["watch_time"], item["id"]), reverse=True)
    loose.sort(key=lambda item: (item["watch_time"], item["id"]), reverse=True)
    total = len(events)
    coverage = {"news_reports": scope["news_reports"], "news_outlets": len(scope["news_outlets"]),
                "facebook_posts": scope["facebook_posts"], "facebook_pages": len(scope["facebook_pages"])}
    return {"events": events[offset:offset + limit], "unassigned_sources": loose[:limit], "total_events": total,
            "total_unassigned": len(loose), "next_offset": offset + limit if total > offset + limit else None,
            "coverage": coverage}


def facebook_listing():
    """How many listed Facebook pages there are and what the official API said about each, or None if unknown."""
    path = os.environ.get("KPOS_FACEBOOK_STATE", "").strip()
    if not path or not Path(path).is_file():
        return None
    try:
        with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=3)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='graph_pages'").fetchone():
                return None
            rows = dict(db.execute("SELECT status, COUNT(*) FROM graph_pages WHERE position IS NOT NULL GROUP BY status"))
    except sqlite3.Error:
        return None
    return {"listed": sum(rows.values()), "official_readable": rows.get("ok", 0),
            "awaiting_permission": rows.get("no_permission", 0) + rows.get("no_page_id", 0)} if rows else None


def coverage_note(coverage, window, listing=None):
    """One honest line about what was searched: only what was collected in the window."""
    parts = [f"{coverage['news_outlets']} 家媒体官网的 {coverage['news_reports']} 条报道",
             f"{coverage['facebook_pages']} 个 Facebook 主页的 {coverage['facebook_posts']} 条帖子"
             if coverage["facebook_posts"] else "没有收录到 Facebook 帖子"]
    note = f"搜索范围是{window}内实际收录的内容：" + "，".join(parts) + "。"
    if listing:
        note += f"监控清单共 {listing['listed']} 个主页，其中 {listing['awaiting_permission']} 个官方接口尚未获得读取权限。"
    return note + "没有收录的主页搜不到；不搜索 Facebook 全站。"
