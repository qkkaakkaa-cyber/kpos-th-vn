"""Read-only audit of the Thai newsroom's automatic publication queue."""

import argparse
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import shlex
import sqlite3
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo


BANGKOK = ZoneInfo("Asia/Bangkok")
FAILURE_META = re.compile(r's:\d+:"(code|stage)";s:\d+:"([a-zA-Z0-9_.-]+)";')
NAME_GATES = {
    "thai_name_evidence", "name_check_format", "name_original_unsupported",
    "chinese_name_guessed", "name_source_changed", "name_original_missing", "name_check_missing",
}
CHINA = re.compile(r"中国籍|中国人|中国公民|中国留学生|华人|ชาวจีน|คนจีน|สัญชาติจีน|นักศึกษาจีน|chinese (?:citizen|national|student)", re.I)
URGENT = re.compile(r"逮捕|被捕|诈骗|绑架|勒索|获救|营救|伤亡|地震|疏散|搁浅|停航|จับกุม|ยักยอก|ฉ้อโกง|"
                    r"เรียกค่าไถ่|อพยพ|แผ่นดินไหว|น้ำท่วม|เสียชีวิต|arrest|ransom|evacuat|earthquake", re.I)
THAILAND = re.compile(r"泰国|赴泰|曼谷|芭堤雅|芭提雅|清迈|湄索|ประเทศไทย|กรุงเทพ|พัทยา|เชียงใหม่|แม่สอด|"
                      r"thailand|bangkok|pattaya|chiang mai", re.I)
EMERGENCY = re.compile(r"地震|疏散|停航|洪灾|อพยพ|แผ่นดินไหว|น้ำท่วมฉับพลัน|evacuat|earthquake", re.I)
POLICY = re.compile(r"签证|入境|新规|预警|禁令|ว[ีิ]ซ่า|ประกาศเตือน|ข้อกำหนด|travel advisory|visa", re.I)
NON_ACTIONABLE = {"coverage", "duplicate", "pretranslation-duplicate", "realtime-old",
                  "realtime-expired-version-skipped", "published"}
SOURCE_META = """
    SELECT ID, post_title, meta_key, meta_value
    FROM wp_posts
    JOIN wp_postmeta ON post_id=ID
    WHERE post_type='tn_source_report' AND ID IN (
        SELECT post_id FROM wp_postmeta
        WHERE meta_key='_tne_queue_completed_at' AND meta_value>=? AND meta_value<?
    ) AND meta_key IN ('_tne_queue_completed_at','_tne_queue_outcome','_tne_no_retry_record',
                      '_tne_queue_last_error','_tne_queue_needs_attention','_tne_chinese_post','_tne_url')
"""


def _utc_day(day):
    start = datetime.combine(day, time.min, BANGKOK)
    return tuple(value.astimezone(timezone.utc).isoformat(timespec="seconds")
                 for value in (start, start + timedelta(days=1)))


def _stamp(value):
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed
    except (AttributeError, ValueError):
        return None


def _resolved(alias, event_id):
    seen = set()
    while event_id in alias:
        if event_id in seen:
            return None
        seen.add(event_id)
        event_id = alias[event_id]
    return event_id


def _queue_reports(db, day):
    reports = {}
    for row in db.execute(SOURCE_META, _utc_day(day)):
        report = reports.setdefault(row["ID"], {"id": row["ID"], "title": row["post_title"]})
        report[row["meta_key"].removeprefix("_tne_")] = row["meta_value"]
    return reports


def _events_for(db, source_ids):
    memberships = defaultdict(set)
    source_ids = list(source_ids)
    for offset in range(0, len(source_ids), 400):
        ids = source_ids[offset:offset + 400]
        for source, event in db.execute(
            "SELECT r.object_id,t.term_id FROM wp_term_relationships r "
            "JOIN wp_term_taxonomy t USING(term_taxonomy_id) "
            f"WHERE t.taxonomy='special' AND r.object_id IN ({','.join('?' for _ in ids)})", ids,
        ):
            memberships[source].add(event)
    return memberships


def _publications(db, grouped, alias):
    statuses = "p.post_status IN ('publish','draft','pending','future') AND p.post_type='post'"
    by_event = defaultdict(list)
    by_id = {}
    events = {group["event_id"] for group in grouped if group["event_id"]}
    linked = {report["linked_post_id"] for group in grouped for report in group["reports"]} - {None}
    for row in db.execute(
        "SELECT p.ID,p.post_status,p.post_date_gmt,m.meta_value FROM wp_postmeta m "
        f"JOIN wp_posts p ON p.ID=m.post_id WHERE m.meta_key='_tne_event_id' AND {statuses}"
    ):
        by_id[row["ID"]] = row
        raw_event = str(row["meta_value"])
        event = _resolved(alias, int(raw_event)) if raw_event.isdigit() else None
        if event in events:
            by_event[event].append(row)
    missing = sorted(linked - by_id.keys())
    for offset in range(0, len(missing), 400):
        ids = missing[offset:offset + 400]
        for row in db.execute(
            "SELECT p.ID,p.post_status,p.post_date_gmt FROM wp_posts p "
            f"WHERE {statuses} AND p.ID IN ({','.join('?' for _ in ids)})", ids,
        ):
            by_id[row["ID"]] = row
    return by_event, by_id


def important_news(db, *, now, limit=20):
    """Spot important collected items stuck before publication, including ungrouped leads."""
    since = now.astimezone(timezone.utc) - timedelta(hours=24)
    cutoff = since.strftime("%Y-%m-%d %H:%M:%S")
    reports = {}
    for row in db.execute("""
        SELECT ID, post_title, post_date_gmt, meta_key, meta_value
        FROM wp_posts JOIN wp_postmeta ON post_id=ID
        WHERE post_type='tn_source_report' AND post_date_gmt>=? AND meta_key IN
            ('_tne_queue_outcome','_tne_queue_last_error','_tne_queue_arrived_at','_tne_queue_completed_at',
             '_tne_queue_priority','_tne_queue_priority_override','_tne_chinese_post','_tne_state',
             '_tne_title_zh','_tne_url','_tne_publisher','_tne_media','_tne_filter_reason')
    """, (cutoff,)):
        report = reports.setdefault(row["ID"], {"id": row["ID"], "title": row["post_title"],
                                                 "arrived": row["post_date_gmt"]})
        report[row["meta_key"].removeprefix("_tne_")] = row["meta_value"]
    memberships = _events_for(db, reports)
    alias = {}
    event_meta = defaultdict(dict)
    for event, key, value in db.execute("SELECT term_id,meta_key,meta_value FROM wp_termmeta "
                                        "WHERE meta_key IN ('_tne_duplicate_event_of','_tne_importance','_tne_breaking')"):
        if key == "_tne_duplicate_event_of" and str(value).isdigit() and int(value) > 0:
            alias[event] = int(value)
        else:
            event_meta[event][key] = value
    groups = {}
    for report in reports.values():
        events = {_resolved(alias, event) for event in memberships[report["id"]]} - {None}
        event = next(iter(events)) if len(events) == 1 else None
        group = groups.setdefault((event, None if event else report["id"]), {"event_id": event, "reports": []})
        report["linked_post_id"] = int(report["chinese_post"]) if str(report.get("chinese_post", "")).isdigit() else None
        group["reports"].append(report)
    by_event, by_id = _publications(db, groups.values(), alias)

    rows = []
    for group in groups.values():
        event = group["event_id"]
        all_reports = group["reports"]
        unresolved = []
        for report in all_reports:
            outcome = report.get("queue_outcome")
            arrived = _stamp(report.get("queue_arrived_at")) or _stamp(report["arrived"])
            if not arrived or (outcome in NON_ACTIONABLE and report.get("queue_completed_at")):
                continue
            if outcome != "failed-skipped" and now - arrived < timedelta(minutes=15):
                continue
            linked_post = by_id.get(report["linked_post_id"])
            if linked_post and linked_post["post_status"] == "publish" and report.get("queue_completed_at"):
                continue
            if any(post["post_status"] == "publish" and (published := _stamp(post["post_date_gmt"])) and published >= arrived
                   for post in by_event.get(event, ())):
                continue
            unresolved.append((report, arrived))
        if not unresolved:
            continue
        # Avoid treating multiple links from the same outlet as multiple publishers.
        outlets = {str(r.get("media") or r.get("publisher") or "").strip().lower()
                   for r in all_reports if r.get("state") != "filtered"} - {""}
        signals = set()
        for report, _ in unresolved:
            headline = (report.get("title_zh") or "") + " " + report["title"]
            priority = report.get("queue_priority") or report.get("queue_priority_override") or ""
            is_priority = str(priority).isdigit() and int(priority) >= 1000
            if (is_priority or CHINA.search(headline)) and (URGENT.search(headline) or (THAILAND.search(headline) and POLICY.search(headline))):
                signals.add("涉华优先线索")
            try:
                host = (urlsplit(report.get("url") or "").hostname or "").lower()
            except ValueError:
                host = ""
            if host.endswith(".go.th") and (URGENT.search(headline) or POLICY.search(headline)):
                signals.add("官方重要通报")
            if EMERGENCY.search(headline) and (THAILAND.search(headline) or host.endswith(".go.th")):
                signals.add("当地公共安全预警")
            if URGENT.search(headline):
                signals.add("治安或公共安全")
        meta = event_meta[event]
        importance = str(meta.get("_tne_importance") or "")
        if meta.get("_tne_breaking") not in (None, "", "0") or (importance.isdigit() and int(importance) >= 65):
            signals.add("本站标记重点")
        if len(outlets) >= 3:
            signals.add("至少三家媒体跟进")
        strong = signals - {"治安或公共安全"}
        if not strong:
            continue
        verdict = db.execute("SELECT name FROM wp_terms WHERE term_id=?", (event,)).fetchone() if event else None
        items = []
        for report, arrived in unresolved:
            items.append({
                "id": report["id"], "url": report.get("url"), "state": report.get("state"),
                "outcome": report.get("queue_outcome") if report.get("queue_completed_at") else None,
                "reason": report.get("queue_last_error") or report.get("filter_reason"),
                "wait_minutes": int((now - arrived).total_seconds() // 60),
                "seen_bangkok": arrived.astimezone(BANGKOK).isoformat(timespec="minutes"),
            })
        rows.append({
            "event_id": event, "title": verdict[0] if verdict else unresolved[0][0].get("title_zh") or unresolved[0][0]["title"],
            "signals": sorted(signals), "outlets": len(outlets),
            "review_url": f"https://kpos.com/#/brain/{event}" if event else next((item["url"] for item in items if item["url"]), None),
            "reports": items,
        })
    rows.sort(key=lambda row: (
        "当地公共安全预警" not in row["signals"], "涉华优先线索" not in row["signals"], "官方重要通报" not in row["signals"],
        not any(report["outcome"] == "failed-skipped" for report in row["reports"]),
        -row["outlets"], -max(report["wait_minutes"] for report in row["reports"]),
    ))
    return {"as_of_bangkok": now.astimezone(BANGKOK).isoformat(timespec="seconds"),
            "window_hours": 24, "collected_sources": len(reports),
            "needs_review": len(rows), "not_grouped": sum(row["event_id"] is None for row in rows),
            "items": rows[:limit]}


def audit(db, day, *, limit=20, event_id=None):
    reports = _queue_reports(db, day)
    failed = {key: report for key, report in reports.items() if report.get("queue_outcome") == "failed-skipped"}
    memberships = _events_for(db, failed)
    alias = {row[0]: int(row[1]) for row in db.execute(
        "SELECT term_id,meta_value FROM wp_termmeta WHERE meta_key='_tne_duplicate_event_of'"
    ) if str(row[1]).isdigit() and int(row[1]) > 0}
    groups = {}
    codes = Counter()
    for report in failed.values():
        events = {_resolved(alias, value) for value in memberships[report["id"]]} - {None}
        event = next(iter(events)) if len(events) == 1 else None
        failure = dict(FAILURE_META.findall(report.get("no_retry_record") or ""))
        code = failure.get("code", "unknown")
        codes[code] += 1
        group = groups.setdefault((event, None if event else report["id"]), {
            "event_id": event, "title": report["title"], "reports": [],
        })
        group["reports"].append({
            "id": report["id"], "title": report["title"], "url": report.get("url"),
            "stopped_at": report.get("queue_completed_at"), "stage": failure.get("stage"),
            "code": code, "reason": report.get("queue_last_error"),
            "needs_attention": report.get("queue_needs_attention") == "1",
            "linked_post_id": int(report["chinese_post"]) if str(report.get("chinese_post", "")).isdigit() else None,
        })

    by_event, by_id = _publications(db, groups.values(), alias) if groups else ({}, {})
    results = []
    for group in groups.values():
        event = group["event_id"]
        group["reports"].sort(key=lambda report: (report["stopped_at"] or "", report["id"]))
        earliest = _stamp(group["reports"][0]["stopped_at"])
        group["review_url"] = f"https://kpos.com/#/brain/{event}" if event else None
        if event:
            title = db.execute("SELECT name FROM wp_terms WHERE term_id=?", (event,)).fetchone()
            if title:
                group["title"] = title[0]
        kept = {row[0] for row in db.execute(
            "SELECT meta_key FROM wp_termmeta WHERE term_id=? AND meta_value<>'' "
            "AND meta_key IN ('_tne_thai_editorial_draft','_tne_analysis')", (event,)
        )}
        group["thai_draft_saved"] = "_tne_thai_editorial_draft" in kept
        group["analysis_saved"] = "_tne_analysis" in kept
        linked = {report["linked_post_id"] for report in group["reports"]} - {None}
        posts = {post["ID"]: post for post in by_event.get(event, ())}
        posts.update({post_id: by_id[post_id] for post_id in linked if post_id in by_id})
        posts = posts.values()
        published = [post for post in posts if post["post_status"] == "publish"]
        fresh = [post for post in published if post["ID"] in linked or
                 (earliest and _stamp(post["post_date_gmt"]) and _stamp(post["post_date_gmt"]) >= earliest)]
        group["published_post_ids"] = sorted(post["ID"] for post in fresh)
        group["older_post_ids"] = sorted({post["ID"] for post in published} - set(group["published_post_ids"]))
        group["pending_post_ids"] = sorted(post["ID"] for post in posts if post["post_status"] != "publish")
        group["status"] = ("published" if fresh else "older_publication" if published
                           else "draft" if group["pending_post_ids"] else "unpublished")
        results.append(group)

    results.sort(key=lambda row: (row["status"] == "published", not any(r["code"] in NAME_GATES for r in row["reports"]),
                                  -(len(row["reports"])), row["reports"][0]["stopped_at"] or ""))
    return {
        "bangkok_day": day.isoformat(), "finished_sources": len(reports), "skipped_sources": len(failed),
        "outcomes": dict(Counter(report.get("queue_outcome") or "unknown" for report in reports.values())),
        "skip_codes": dict(codes.most_common()), "name_gate_sources": sum(codes[code] for code in NAME_GATES),
        "event_status_counts": dict(Counter(group["status"] for group in results)),
        "groups": [group for group in results if event_id is None or group["event_id"] == event_id][:limit],
    }


def update_alert_state(path, result):
    """Keep local delivery state. A resolved item can alert again if it reappears."""
    try:
        previous = json.loads(path.read_text())
        if not isinstance(previous, dict):
            previous = {}
    except (FileNotFoundError, ValueError):
        previous = {}
    current = {}
    changed = []
    for item in result["items"]:
        key = f"event-{item['event_id']}" if item["event_id"] else f"source-{item['reports'][0]['id']}"
        transitions = sorted({(r.get("outcome") or r.get("state") or "", r.get("reason") or "")
                              for r in item["reports"]})
        digest = sha256(json.dumps([item["signals"], transitions], ensure_ascii=False).encode()).hexdigest()
        current[key] = digest
        if previous.get(key) != digest:
            changed.append(item)
    if result["needs_review"] > len(result["items"]):
        # Results outside the display limit were never checked for resolution.
        current = {**previous, **current}
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
        staged = Path(stream.name)
        try:
            json.dump(current, stream)
            stream.flush()
            staged.replace(path)
        finally:
            staged.unlink(missing_ok=True)
    return {**result, "alerts": changed}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, type=Path, help="WordPress SQLite snapshot or live database")
    parser.add_argument("--day", type=date.fromisoformat, default=datetime.now(BANGKOK).date())
    parser.add_argument("--event", type=int, help="Filter the detailed groups to this event ID")
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--watch", action="store_true", help="List important collected news that still needs review")
    parser.add_argument("--alert-state", type=Path, help="Remember alerts locally and list new or changed items")
    parser.add_argument("--site-session", type=Path, help="Use an existing local SSH session file and run these same read-only queries remotely")
    args = parser.parse_args()
    if args.limit < 1:
        parser.error("--limit must be positive")
    if args.alert_state and not args.watch:
        parser.error("--alert-state requires --watch")
    if args.site_session:
        import paramiko

        settings = json.loads(args.site_session.read_text())
        arguments = ["python3", "-", "--database", str(args.database), "--day", args.day.isoformat(),
                     "--limit", str(args.limit)]
        if args.event is not None:
            arguments.extend(["--event", str(args.event)])
        if args.watch:
            arguments.append("--watch")
        with paramiko.SSHClient() as ssh:
            ssh.load_system_host_keys()
            ssh.connect(settings["host"], username=settings["user"], password=settings["password"],
                        allow_agent=False, look_for_keys=False, timeout=8)
            stdin, stdout, stderr = ssh.exec_command(shlex.join(arguments), timeout=30)
            stdin.write(Path(__file__).read_text())
            stdin.channel.shutdown_write()
            output = stdout.read().decode()
            if stdout.channel.recv_exit_status():
                raise SystemExit("正式服只读巡查失败：" + stderr.read().decode()[-500:])
            if args.alert_state:
                print(json.dumps(update_alert_state(args.alert_state, json.loads(output)), ensure_ascii=False, indent=2))
            else:
                print(output, end="")
        return
    with sqlite3.connect(args.database.resolve().as_uri() + "?mode=ro", uri=True, timeout=5) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        result = (important_news(db, now=datetime.now(BANGKOK), limit=args.limit) if args.watch else
                  audit(db, args.day, limit=args.limit, event_id=args.event))
        if args.alert_state:
            result = update_alert_state(args.alert_state, result)
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
