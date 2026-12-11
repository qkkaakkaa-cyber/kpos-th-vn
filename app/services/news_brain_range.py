"""Event counts for a time window in the Thai newsroom snapshot.

Two kinds of window share one clock reading per request:
* hours=3|24|72 – rolling windows ending now, counting Thai-language reports only.
  This is what the hot-topic cloud uses.
* days=1|3|7 – Bangkok calendar days including today, all languages (Build 70).

An event's number is the count of distinct report links first collected inside
the window; a link collected earlier and re-collected now is not counted again.
The snapshot is rebuilt on a schedule, so every answer also says how much of the
window the snapshot really covers.
"""

from __future__ import annotations

import bisect
from collections import namedtuple
from datetime import datetime, time, timedelta, timezone
import math
import os
import re

from app.services import news_brain as brain


BANGKOK = timezone(timedelta(hours=7))  # Thailand has no daylight saving time.
RANGES = (1, 3, 7)
HOURS = (3, 24, 72)
COUNT_BASIS = "distinct_links_first_seen_in_range"
THAI_BASIS = "distinct_thai_links_first_seen_in_window"

Span = namedtuple("Span", "days start end now hours", defaults=(None,))


def _iso(moment):
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


def _moment(value):
    text = brain.timestamp(value) if value else None
    return datetime.fromisoformat(text) if text else None


def span(days="", as_of="", now=None, hours=""):
    """Resolve one request to a single clock reading.

    Give `hours` (3, 24 or 72) for a rolling window, or `days` (1, 3 or 7) for calendar days.
    `as_of` lets a client page through one window without it moving between pages.
    It must be a recent timestamp, never the future.
    """
    def number(value):
        try:
            return int(str(value).strip())
        except ValueError:
            return 0

    rolling = str(hours).strip() != ""
    hours, days = (number(hours), None) if rolling else (None, number(days))
    if rolling and hours not in HOURS:
        raise ValueError("时间窗口只能是 3、24 或 72 小时。")
    if not rolling and days not in RANGES:
        raise ValueError("日期范围只能是 1、3 或 7 天。")
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    if as_of:
        asked = _moment(as_of)
        if asked is None or not now - timedelta(hours=24) <= asked <= now + timedelta(minutes=5):
            raise ValueError("时间基准无效，请刷新后重试。")
        now = min(asked, now)
    if rolling:
        return Span(None, _iso(now - timedelta(hours=hours)), _iso(now), now, hours)
    today = now.astimezone(BANGKOK).date()
    start = datetime.combine(today, time.min, BANGKOK) - timedelta(days=days - 1)
    return Span(days, _iso(start), _iso(now), now)


def heat_levels(counts):
    """Five display levels for a set of counts; returns {count: level}.

    Log scale. One runaway event (more than three times the runner-up) is measured
    against the runner-up so it cannot flatten the rest. Level 5 is the leader only.
    """
    ordered = sorted((int(n) for n in counts if n and n > 0), reverse=True)
    if not ordered:
        return {}
    lead = ordered[0]
    reference = ordered[1] if len(ordered) > 1 and lead > 3 * ordered[1] else lead
    scale = math.log2(1 + max(16, reference))
    levels = {}
    for n in set(ordered):
        share = min(1.0, math.log2(1 + n) / scale)
        if n == lead and n >= 8 and share >= 0.85:
            levels[n] = 5
        else:
            levels[n] = 4 if share >= 0.85 else 3 if share >= 0.6 else 2 if share >= 0.4 else 1
    return levels


_THAI = re.compile(r"[\u0e01-\u0e5b]")
HOT_HOURS = 3
QUIET_BELOW = 5          # fewer hot events than this: the client says the last hours were quiet

Link = namedtuple("Link", "seen event thai outlet facebook")
_index = {}              # snapshot file -> (file signature, links sorted by time, their times, merged event ids)


def _thai_report(lang, title):
    """A report counts as Thai by its language tag, or by a headline written in Thai script."""
    return str(lang or "").strip().lower().startswith("th") or bool(_THAI.search(str(title or "")))


def _outlet(media, url):
    """Who published a link: the engine's media key, else the host. Facebook pages differ by their first path part."""
    media = str(media or "").strip().lower()
    if media:
        return media
    key = brain.url_key(url)
    host, _, path = key.partition("/")
    return host + "/" + path.split("/")[0].split("?")[0] if brain.is_facebook(url) else host


def _links(db):
    """Every distinct report link of every event with the time it was first collected, oldest first.

    This is the expensive part of a window query (one pass over all sources), and a snapshot file never
    changes once written, so the answer is kept per file and rebuilt only when the file is replaced.
    A link without a usable key counts as its own link.
    """
    path = next((row[2] for row in db.execute("PRAGMA database_list") if row[1] == "main"), "")
    signature = None
    if path:
        try:
            stat = os.stat(path)
            signature = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
        except OSError:
            signature = None
        kept = _index.get(path)
        if kept and signature and kept[0] == signature:
            return kept[1:]
    links = sorted(
        Link(first, event, _thai_report(lang, title), _outlet(media, url), brain.is_facebook(url))
        for event, first, lang, title, media, url in db.execute(
            "SELECT event_id, MIN(first_seen), lang, title, media_key, url FROM sources "
            "WHERE event_id IS NOT NULL AND first_seen IS NOT NULL "
            "GROUP BY event_id, CASE WHEN url_key='' THEN 'id:' || id ELSE url_key END"))
    merged = {row[0] for row in db.execute("SELECT id FROM events WHERE merged_into IS NOT NULL")}
    answer = (links, [link.seen for link in links], merged)
    if signature:
        _index.clear()                                   # one snapshot at a time
        _index[path] = (signature, *answer)
    return answer


def _window(db, start, end):
    links, times, merged = _links(db)
    return links[bisect.bisect_left(times, start):bisect.bisect_right(times, end)], merged


def _rows(db, ids):
    """Event rows for a page of ids, keyed by id."""
    found = {}
    for at in range(0, len(ids), 400):
        batch = ids[at:at + 400]
        for row in db.execute(f"SELECT {brain._EVENT_FIELDS} FROM events e WHERE e.merged_into IS NULL "
                              f"AND e.id IN ({','.join('?' for _ in batch)})", batch):
            found[row["id"]] = row
    return found


def _category_event_ids(db, category):
    if not category:
        return None
    return {row[0] for row in db.execute("SELECT id FROM events WHERE category=?", (category,))}


def hot_events(db, *, start, end, limit=30, offset=0, category=""):
    """The short window: which events are being picked up right now.

    A few links in three hours cannot be ranked by volume alone, so the level comes from
    how many different outlets ran the event and whether it is new or speeding up:
      5  the single top event, 4+ outlets, and new or rising
      4  3+ outlets            3  2 outlets, or 3+ links
      2  2 links               1  1 link
    An event with one link is listed only when the event itself is new in the window.
    "rising" compares the window with the 24 hours before it: at least twice that pace.
    Only Thai-language reports count; links are distinct and dated by first collection.
    """
    earlier = _iso(datetime.fromisoformat(start) - timedelta(hours=24))
    window, merged = _window(db, earlier, end)
    allowed = _category_event_ids(db, category)
    seen = {}
    for link in window:
        if not link.thai or link.event in merged or (allowed is not None and link.event not in allowed):
            continue
        entry = seen.setdefault(link.event, {"n": 0, "before": 0, "outlets": set(), "facebook": 0, "hi": ""})
        if link.seen >= start:
            entry["n"] += 1
            entry["outlets"].add(link.outlet)
            entry["facebook"] += int(link.facebook)
            entry["hi"] = max(entry["hi"], link.seen)
        else:
            entry["before"] += 1
    active = [event for event, entry in seen.items() if entry["n"]]
    first_seen = {}
    for at in range(0, len(active), 400):
        batch = active[at:at + 400]
        first_seen.update(db.execute(f"SELECT id, first_seen FROM events WHERE id IN ({','.join('?' for _ in batch)})", batch))
    ranked = []
    for event in active:
        entry = seen[event]
        outlets, count = len(entry["outlets"]), entry["n"]
        new = bool(first_seen.get(event)) and first_seen[event] >= start
        # Pace: n links in 3 hours against `before` links in the 24 hours ahead of the window.
        rising = not new and count >= 2 and count * 4 >= entry["before"]
        if count < 2 and outlets < 2 and not new:
            continue
        level = 4 if outlets >= 3 else 3 if outlets == 2 or count >= 3 else 2 if count == 2 else 1
        ranked.append((level, outlets, count, entry["hi"], event, "new" if new else "rising" if rising else None))
    ranked.sort(key=lambda item: (item[0], item[1], item[2], item[3], item[4]), reverse=True)
    if ranked and ranked[0][1] >= 4 and ranked[0][5]:
        ranked[0] = (5, *ranked[0][1:])
    page = ranked[offset:offset + limit + 1]
    rows = _rows(db, [item[4] for item in page])
    result = []
    for level, outlets, count, latest, event, trend in page:
        item = brain._event(rows[event])
        item.update(total_count=item["source_count"], source_count=count, last_seen=latest, heat=level,
                    outlet_count=outlets, facebook_count=seen[event]["facebook"], trend=trend)
        result.append(item)
    return _Hot(result, len(ranked))


class _Hot(list):
    """Rows plus how many events qualified in the whole window (for the quiet-hours note)."""

    def __init__(self, rows, total):
        super().__init__(rows)
        self.total = total


def events(db, *, start, end, limit=30, offset=0, thai=False, hours=None, category="", thai_rolling=True):
    """Events with links first collected in [start, end], most links first.

    source_count is the window count; total_count is the snapshot-wide number the
    older clients show. Events with nothing new in the window are left out.
    Thai rolling windows count Thai-language reports and rank the three-hour
    window by momentum. Other workspaces count and rank all reports by volume.
    """
    if thai_rolling and hours == HOT_HOURS:
        return hot_events(db, start=start, end=end, limit=limit, offset=offset, category=category)
    thai = thai or bool(hours and thai_rolling)
    window, merged = _window(db, start, end)
    allowed = _category_event_ids(db, category)
    counts, latest = {}, {}
    for link in window:
        if (thai and not link.thai) or link.event in merged or (allowed is not None and link.event not in allowed):
            continue
        counts[link.event] = counts.get(link.event, 0) + 1
        if link.seen > latest.get(link.event, ""):
            latest[link.event] = link.seen
    levels = heat_levels(counts.values())
    order = sorted(counts, key=lambda event: (counts[event], latest[event], event), reverse=True)[offset:offset + limit + 1]
    rows = _rows(db, order)
    result = []
    for event in order:
        item = brain._event(rows[event])
        item["total_count"] = item["source_count"]
        item["source_count"] = counts[event]
        item["last_seen"] = latest[event]
        item["heat"] = levels.get(counts[event], 1)
        result.append(item)
    return result


def _clock_text(moment, now):
    local, today = moment.astimezone(BANGKOK), now.astimezone(BANGKOK).date()
    if local.date() == today:
        return "今天 " + local.strftime("%H:%M")
    if local.date() == today - timedelta(days=1):
        return "昨天 " + local.strftime("%H:%M")
    return f"{local.month}月{local.day}日 " + local.strftime("%H:%M")


def _stale_minutes():
    try:
        return max(10, int(os.environ.get("KPOS_BRAIN_STALE_MINUTES", "120")))
    except ValueError:
        return 120


def describe(metadata, asked, items=None, *, vietnam=False):
    """Snapshot metadata plus the range and how much of it the snapshot holds.

    Additive: older clients ignore the range_* keys. range_coverage is
    "complete", "partial", "none" or "unknown"; range_notice is ready to show.
    """
    if asked.hours:
        name = f"近 {asked.hours} 小时" if asked.hours < 24 else f"近 {asked.hours // 24} 天"
        stale = timedelta(minutes=max(20, min(_stale_minutes(), asked.hours * 10)))
    else:
        name = "今天" if asked.days == 1 else f"{asked.days} 天"
        stale = timedelta(minutes=_stale_minutes())
    start = datetime.fromisoformat(asked.start)
    opened = _moment(metadata.get("window_start"))
    built = _moment(metadata.get("built_at"))
    planned = _moment(metadata.get("planned_window_end") or metadata.get("window_end"))
    until = min((value for value in (built, planned) if value is not None), default=None)
    gaps, notes = [], []
    if opened is None or until is None:
        coverage, gaps = "unknown", ["unknown"]
        notes.append("事件库没有标明数据范围，数字可能不完整。")
    elif until <= start:
        coverage, gaps = "none", ["no_data"]
        notes.append(f"事件库只更新到 {_clock_text(until, asked.now)}，还没有{name}的数据。")
    else:
        if opened > start:
            gaps.append("before_window")
            notes.append(f"事件库只有 {_clock_text(opened, asked.now)} 之后的数据，{name}的数字不完整。")
        if asked.now - until > stale:
            gaps.append("stale")
            notes.append(f"事件库只更新到 {_clock_text(until, asked.now)}，之后的新报道还没算进来。")
        coverage = "partial" if gaps else "complete"
    result = {**metadata, "range_start": asked.start, "range_as_of": _iso(asked.now),
              "range_coverage": coverage, "range_gaps": gaps}
    if asked.hours:
        result.update(window_hours=asked.hours, count_basis=COUNT_BASIS if vietnam else THAI_BASIS,
                      heat_basis="outlets_and_momentum" if asked.hours == HOT_HOURS and not vietnam else "volume")
        if asked.hours == HOT_HOURS and isinstance(items, _Hot):
            result["window_quiet"] = items.total < QUIET_BELOW
    else:
        result.update(range_days=asked.days, range_timezone="Asia/Ho_Chi_Minh" if vietnam else "Asia/Bangkok",
                      count_basis=COUNT_BASIS)
    if opened is not None and until is not None and until > start:
        result["range_covered_from"] = _iso(max(opened, start))
        result["range_covered_until"] = _iso(min(until, asked.now))
    if notes:
        result["range_notice"] = "".join(notes)
    return result
