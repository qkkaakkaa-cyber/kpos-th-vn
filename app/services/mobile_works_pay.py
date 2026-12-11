"""作品积分：按系统评分定每条多少积分，按新闻的新旧加分，累计到个人名下。

试行期（先跑一个月）只记积分、不算钱、不开放提现；之后再定积分怎么折算。
系统不会自己把一条作品判成 0：它认为可能是旧闻的，先不计分，交给人工审核，人定成立不成立。
提现的代码留着但默认关闭（WITHDRAW_OPEN）；打开后员工点「提现」也只是提交申请，系统不转钱。
账本单独存一个文件，不随作品 3～7 天的保留期清掉。完整工号不出接口。
"""
from contextlib import contextmanager
import fcntl
import os
from hashlib import sha256
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from app.services import mobile_works as works

LEDGER = "works-pay.json"
# 每条的积分。视频按评分分档；图文 5 积分一条，图文还没接进「作品」，这里先不算。
PRICES = {"deep": 18, "good": 15, "fair": 10, "plain": 5}
TIERS = {"deep": "优质 · 满 2 分钟", "good": "优质", "fair": "中等", "plain": "一般",
         "review": "待人工审核", "not_adopted": "不采纳", "old": "旧闻（人工确认）", "withdrawn": "作者撤回"}
UNIT = "积分"
WITHDRAW_OPEN = False       # 试行期不提现
DEEP_SECONDS = 120          # 18 积分那一档：总分达到优，且时长满 2 分钟
DAILY_LIMIT = 20            # 每人每天最多交 20 个作品
MORNING_END = 12            # 12 点前算早上
AFTERNOON_END = 18          # 18 点后算晚上，不加钱
MORNING_BONUS = 2           # 早上做当天的新闻，每条加 2 积分
FAST_BONUS = 0              # 12:00–18:00 不再加时效积分
FAST_HOURS = 2
OLD_HOURS = 48              # 最近一次报道距上传超过这么久、当天也没有新报道：可能是旧闻，转人工审核
FRESH = {"morning": "早上做当天新闻", "fast": "下午 2 小时内", "normal": "正常", "old": "旧闻",
         "unknown": "新闻大脑没对上"}


class PayError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


# ---------- 单价 ----------

def tier(row):
    """一条作品算哪一档；还没评出等级的返回 None（先不入账）。"""
    if row.get("not_adopted"):
        return "not_adopted"
    grade = row.get("grade") or {}
    score, level = grade.get("score"), grade.get("level")
    if grade.get("edited") or not isinstance(score, int) or isinstance(score, bool):
        return dict(zip(works.GRADES, ("good", "fair", "plain"))).get(level)
    key = "good" if score >= 80 else "fair" if score >= 60 else "plain"
    if key == "good" and float(row.get("seconds") or 0) >= DEEP_SECONDS:
        key = "deep"
    return key


# ---------- 新闻是哪天的：把人名、地点、关键词交给新闻大脑核对 ----------

def _stamp(value):
    try:
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def brain_reports(db, plan):
    """用审核时模型给的检索词在新闻大脑里找同一事件，返回这件事各家报道的时间和媒体。找不到返回 None。"""
    from app.services import mobile_works_cover as cover
    from app.services import news_brain

    terms = [*plan["terms"], *plan["thai"]]
    hits = {}
    for term in terms:
        try:
            rows = news_brain.events(db, q=term, limit=25)
        except Exception:
            continue
        for row in rows:
            hits.setdefault(row["id"], (row, set()))[1].add(term)
    for event_id, (row, _) in sorted(hits.items(), key=lambda item: -len(item[1][1])):
        matched = cover._headline_terms((row.get("title"), row.get("topic"), row.get("topic_native")), terms)
        if not cover._specific_headline(matched):          # 至少两个具体的词对上事件名，才认是同一件事
            continue
        reports = []
        offset = 0
        while True:
            sources = news_brain.sources(db, event_id, limit=60, offset=offset)
            for source in sources[:60]:
                at = _stamp(source.get("published_at"))
                if at and source.get("state") not in cover._BLOCKED_STATES:
                    reports.append((at, str(source.get("outlet") or "")))
            if len(sources) <= 60:
                break
            offset += 60
        if reports:
            return {"event_id": event_id, "event_title": str(row.get("title") or ""), "reports": reports}
    return None


def lookup(plan, read=None):
    from app.services import mobile_works_cover as cover

    plan = cover.search_plan(plan)
    if len(plan["terms"]) + len(plan["thai"]) < 2:
        return None
    if read is None:
        from app.services import news_brain

        if not getattr(news_brain, "browsing_workspace", news_brain.configured)():
            return None
        read = news_brain.read
    try:
        return read(brain_reports, plan)[0]
    except Exception:                       # 大脑不可用时不加钱也不扣钱，不能挡住入账
        return None


def freshness(uploaded, found, zone):
    """早上做当天新闻 +2；12:00 起不加时效积分；可能是旧闻的交给人工审核。"""
    if not found or not found.get("reports"):
        return {"kind": "unknown", "bonus": 0, "news_at": None, "outlet": "", "event": ""}
    local = uploaded.astimezone(zone)
    reports = sorted(found["reports"])
    today = [item for item in reports if item[0].astimezone(zone).date() == local.date()]
    before = [item for item in reports if item[0] <= uploaded]
    reference = today[0] if today else (before[-1] if before else reports[0])
    out = {"kind": "normal", "bonus": 0, "news_at": reference[0].astimezone(zone).isoformat(),
           "outlet": reference[1], "event": str(found.get("event_title") or "")[:80]}
    if not today and before and uploaded - before[-1][0] > timedelta(hours=OLD_HOURS):
        out["kind"] = "old"
    elif today and local.hour < MORNING_END:
        out.update(kind="morning", bonus=MORNING_BONUS)
    return out


def amount(key, fresh):
    if key in (None, "not_adopted") or fresh.get("kind") == "old":
        return 0
    return PRICES[key] + int(fresh.get("bonus") or 0)


# ---------- 账本 ----------

def _change(tasks_root, change):
    path = Path(tasks_root) / LEDGER
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        ledger = works._read(path)
        ledger.setdefault("staff", {})
        result = change(ledger)
        works._write(path, ledger)
        return result


def _person(ledger, employee):
    return ledger["staff"].setdefault(employee, {"works": {}, "withdrawals": []})


def _zone(zone):
    if zone is not None:
        return zone
    from app.services.news_country import NEWS_TIMEZONE

    return NEWS_TIMEZONE


def _period_start(zone=None):
    if os.environ.get("KPOS_WORKSPACE") != "th":
        return None
    value = _stamp(os.environ.get("KPOS_POINTS_START_AT", ""))
    return value.astimezone(_zone(zone)) if value else None


def _period_person(person, zone=None):
    start = _period_start(zone)
    if not start:
        return person
    first_day = start.date().isoformat()
    return {**person, "works": {key: entry for key, entry in person["works"].items()
                                if str(entry.get("day", "")) >= first_day}}


def _snapshot(row, zone):
    return {"day": datetime.fromisoformat(row["uploaded_at"]).astimezone(zone).date().isoformat(), "uploaded_at": row["uploaded_at"],
            "score": row["grade"].get("score"), "rejected": bool(row["not_adopted"]),
            "published": bool(row["shares"]), "review": row["review"]["state"]}


def _audit(entry, before, now):
    fields = ("amount", "tier", "base", "score", "fresh")
    if before and all(before.get(key) == entry.get(key) for key in fields):
        return
    entry.setdefault("events", []).append({"at": now, "delta": entry["amount"] - int((before or {}).get("amount") or 0),
        "amount": entry["amount"], "base": entry["base"],
        "bonus": int(entry["fresh"].get("bonus") or 0) if entry["amount"] else 0,
        "reason": TIERS[entry["tier"]] + " · " + FRESH.get(entry["fresh"]["kind"], ""),
        "score": entry.get("score")})


def record(folder, *, plan=None, now=None, zone=None, read=None):
    """给一条作品入账或更新金额。``plan`` 是审核时模型给的 cover_search；不给就沿用上次核对的新旧。"""
    folder = Path(folder)
    owner = works._owner(folder)
    if not owner or works.is_automation_owner(owner) or not works.is_work(folder):
        return None
    zone = _zone(zone)
    now = float(now if now is not None else time.time())
    start = _period_start(zone)
    if start and works._uploaded_at(folder, works._read(folder / works.WORK)) < start.timestamp():
        return None
    if plan is None:
        previous = _entry(folder, owner)
        if not previous:
            plan = works._read(folder / works.WORK).get("points_cover_search")
    match = lookup(plan, read) if plan is not None else None

    def change(ledger):
        if works._read(folder / works.WORK).get("withdrawn"):
            return None
        row = works.item(folder, {"employee_id": owner}, now=now, zone=zone)
        person = _person(ledger, owner)
        person.setdefault("submissions", {})[row["id"]] = _snapshot(row, zone)
        duration = works._read(folder / works.WORK).get("seconds", row["seconds"])
        key = tier({**row, "seconds": duration})
        if key is None:
            return None
        uploaded = datetime.fromisoformat(row["uploaded_at"])
        entries = person["works"]
        entry = entries.get(row["id"]) or {"at": now}
        before = dict(entry) if row["id"] in entries else None
        fresh = entry.get("fresh")
        if match and not entry.get("fresh_by"):
            fresh = freshness(uploaded, match, zone)
        fresh = fresh or {"kind": "unknown", "bonus": 0, "news_at": None, "outlet": "", "event": ""}
        if fresh.get("kind") == "fast" or (fresh.get("kind") == "morning" and uploaded.astimezone(zone).hour >= MORNING_END):
            fresh = {**fresh, "kind": "normal", "bonus": 0}
        shown = key
        if fresh["kind"] == "old" and key != "not_adopted":
            shown = "old" if entry.get("fresh_by") else "review"      # 系统只提出疑问，人确认了才算旧闻
        entry.update(amount=amount(key, fresh), tier=shown,
                     withdrawn=False,
                     base=0 if key == "not_adopted" else PRICES[key], fresh=fresh, score=row["grade"].get("score"),
                     level=row["grade"]["level"], title=row["title"][:100], seconds=row["seconds"],
                     made=row.get("made") or "", day=uploaded.astimezone(zone).strftime("%Y-%m-%d"),
                     uploaded_at=uploaded.isoformat(), updated=now)
        _audit(entry, before, now)
        entries[row["id"]] = entry
        return dict(entry)
    return _change(folder.parent, change)


def _entry(folder, owner):
    ledger = works._read(folder.parent / LEDGER)
    person = (ledger.get("staff") or {}).get(owner) or {}
    return (person.get("works") or {}).get(folder.name)


def _work_points(entry):
    fresh = entry["fresh"]
    key = entry["tier"]
    return {"title": entry["title"], "day": entry["day"], "amount": entry["amount"], "base": entry["base"],
            "tier": key, "tier_label": TIERS[key], "score": entry.get("score"),
            "seconds": entry.get("seconds"), "made": entry.get("made"),
            "fresh": fresh["kind"], "fresh_label": FRESH.get(fresh["kind"], ""),
            "bonus": int(fresh.get("bonus") or 0) if entry["amount"] else 0,
            "news_at": fresh.get("news_at"), "outlet": fresh.get("outlet") or "",
            "booked_at": entry.get("at"), "updated_at": entry.get("updated", entry.get("at")),
            "events": entry.get("events", [])}


def details(folder):
    start = _period_start()
    if start and works._uploaded_at(folder, works._read(folder / works.WORK)) < start.timestamp():
        return None
    entry = _entry(folder, works._owner(folder))
    if not entry:
        entry = record(folder)
    return _work_points(entry) if entry else None


def set_fresh(tasks_root, admin, work_id, kind):
    """人工审核：系统认为可能是旧闻的由管理员定——成立就选 normal / morning / fast 计分，确实是旧闻选 old。"""
    if kind == "fast":
        raise PayError("12:00–18:00 不加时效积分，请选择「按基础积分」。")
    if kind not in ("morning", "normal", "old"):
        raise PayError("不认识的类型。")

    def change(ledger):
        for person in ledger["staff"].values():
            entry = person["works"].get(work_id)
            if entry:
                submitted = (person.get("submissions") or {}).get(work_id) or {}
                uploaded = _stamp(entry.get("uploaded_at") or submitted.get("uploaded_at"))
                if kind == "morning" and (not uploaded or uploaded.astimezone(_zone(None)).hour >= MORNING_END):
                    raise PayError("这条作品不是 12:00 前提交，不能加早上奖励。")
                before = dict(entry)
                bonus = MORNING_BONUS if kind == "morning" else 0
                entry["fresh"] = {**(entry.get("fresh") or {}), "kind": kind, "bonus": bonus}
                entry["fresh_by"] = admin["employee_id"]
                key = None if entry["tier"] == "not_adopted" else (
                    entry["tier"] if entry["tier"] not in ("old", "review")
                    else {v: k for k, v in PRICES.items()}.get(entry.get("base")))
                entry["amount"] = amount(key, entry["fresh"]) if key else 0
                if key:
                    entry["tier"] = "old" if kind == "old" else key
                entry["updated"] = time.time()
                _audit(entry, before, entry["updated"])
                return dict(entry)
        raise PayError("这条作品还没有入账。", 404)
    return _change(tasks_root, change)


def _submission_path(tasks_root, employee):
    key = sha256(employee.encode()).hexdigest()
    return Path(tasks_root) / ".works-submissions" / (key + ".json")


def _daily_submissions(tasks_root, employee, path, now, zone):
    midnight = datetime.fromtimestamp(now, zone).replace(hour=0, minute=0, second=0, microsecond=0)
    day = midnight.date().isoformat()
    start, end = midnight.timestamp(), (midnight + timedelta(days=1)).timestamp()
    saved = works._read(path)
    ids = set(saved.get("works", [])) if saved.get("day") == day else set()
    for folder in works._recent_folders(tasks_root, now):
        try:
            if (works._owner(folder) == employee
                    and start <= works._uploaded_at(folder, works._read(folder / works.WORK)) < end):
                ids.add(folder.name)
        except OSError:
            continue
    return day, ids


def today_count(tasks_root, employee, *, now=None, zone=None):
    now = float(now if now is not None else time.time())
    return len(_daily_submissions(tasks_root, employee, _submission_path(tasks_root, employee), now, _zone(zone))[1])


@contextmanager
def submission(folder, employee, *, now=None, zone=None):
    """Keep one daily quota for uploads and pushes, including works later removed."""
    folder = Path(folder)
    path = _submission_path(folder.parent, employee)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        now = float(now if now is not None else time.time())
        if works.is_work(folder):
            yield now
            return
        day, ids = _daily_submissions(folder.parent, employee, path, now, _zone(zone))
        saved = {"day": day, "works": sorted(ids)}
        if len(ids) >= DAILY_LIMIT:
            if works._read(path) != saved:
                works._write(path, saved)
            raise PayError(f"今天已经交满 {DAILY_LIMIT} 个作品，明天再交。", 429)
        try:
            yield now
        finally:
            if works.is_work(folder):
                ids.add(folder.name)
                works._write(path, {"day": day, "works": sorted(ids)})


def check_daily_limit(tasks_root, employee, *, now=None, zone=None):
    if today_count(tasks_root, employee, now=now, zone=zone) >= DAILY_LIMIT:
        raise PayError(f"今天已经交满 {DAILY_LIMIT} 个作品，明天再交。", 429)


def _money(person):
    earned = sum(int(entry.get("amount") or 0) for entry in person["works"].values())
    paid = sum(int(w["amount"]) for w in person["withdrawals"] if w["state"] == "paid")
    requested = sum(int(w["amount"]) for w in person["withdrawals"] if w["state"] == "requested")
    return earned, paid, requested


def _public_withdrawal(item):
    return {"id": item["id"], "amount": item["amount"], "state": item["state"],
            "at": item["at"], "settled_at": item.get("settled_at")}


def summary(tasks_root, employee, *, now=None, zone=None, sync=True, read=None, offset=0, limit=100, generation_offset=0):
    from app.services import mobile_generation_points as generation
    from app.services import mobile_work_drafts
    zone = _zone(zone)
    now = float(now if now is not None else time.time())
    if sync:                                 # 补上还没入账的、改过等级或被标不采纳的
        for folder in works._recent_folders(tasks_root, now):
            try:
                if works._owner(folder) == employee:
                    record(folder, now=now, zone=zone, read=read)
            except OSError:
                continue
    generation.reconcile(tasks_root, employee)
    mobile_work_drafts.reconcile_points(tasks_root, employee)
    ledger = works._read(Path(tasks_root) / LEDGER)
    person = (ledger.get("staff") or {}).get(employee) or {"works": {}, "withdrawals": []}
    person = _period_person(person, zone)
    first_day = _period_start(zone).date().isoformat() if _period_start(zone) else ""
    submissions = {key: row for key, row in person.get("submissions", {}).items() if row.get("day", "") >= first_day}
    # Include legacy ledger rows even after their video has expired.
    submitted_rows = {key: {"score": e.get("score"), "rejected": e["tier"] == "not_adopted",
                           "published": False, "review": ""} for key, e in person["works"].items()}
    submitted_rows.update(submissions)
    withdrawn = {key for key, entry in person["works"].items() if entry.get("withdrawn")}
    stats_rows = [row for key, row in submitted_rows.items() if key not in withdrawn and not row.get("withdrawn")]
    scores = [e["score"] for e in stats_rows if isinstance(e.get("score"), int)]
    rejected = sum(bool(e.get("rejected")) for e in stats_rows)
    earned, paid, requested = _money(person)
    spent = generation.spent(person, _period_start(zone))
    generation_events = generation.events(person, _period_start(zone))
    today = datetime.fromtimestamp(now, zone).strftime("%Y-%m-%d")
    month = today[:7]
    rows = sorted(({"id": work_id, **entry} for work_id, entry in person["works"].items()),
                  key=lambda entry: entry.get("at") or 0, reverse=True)
    in_month = [entry for entry in rows if not entry.get("withdrawn") and str(entry.get("day", "")).startswith(month)]
    submitted = today_count(tasks_root, employee, now=now, zone=zone)
    return {
        "unit": UNIT, "withdraw_open": WITHDRAW_OPEN,
        "period_start": _period_start(zone).isoformat() if _period_start(zone) else None,
        "stats": {"submitted": len(stats_rows), "published": sum(bool(e.get("published")) for e in stats_rows),
                  "score_total": sum(scores), "score_avg": round(sum(scores) / len(scores), 1) if scores else None,
                  "scored": len(scores), "rejected": rejected,
                  "rejection_rate": round(rejected * 100 / len(stats_rows), 1) if stats_rows else None,
                  "pending": sum(e.get("review") == "checking" and not e.get("rejected") for e in stats_rows),
                  "blocked": sum(e.get("review") == "block" and not e.get("rejected") for e in stats_rows)},
        "review": [{"id": e["id"], **_work_points(e)} for e in rows if e["tier"] == "review"],
        "available": max(0, earned - paid - requested - spent), "balance": earned - paid - requested - spent,
        "spent_total": spent,
        "generation_events": generation_events[generation_offset:generation_offset + limit],
        "generation_events_total": len(generation_events),
        "next_generation_offset": generation_offset + limit if generation_offset + limit < len(generation_events) else None,
        "earned_total": earned, "paid_total": paid, "requested": requested,
        "today": {"count": submitted,
                  "amount": sum(entry["amount"] for entry in rows if entry.get("day") == today)
                            + generation.day_delta(person, today, zone, _period_start(zone)),
                  "left": max(0, DAILY_LIMIT - submitted)},
        "month": {"key": month, "count": len(in_month), "amount": sum(entry["amount"] for entry in in_month),
                  "tiers": [{"tier": key, "label": label, "count": sum(1 for e in in_month if e["tier"] == key),
                             "amount": sum(e["amount"] for e in in_month if e["tier"] == key)}
                            for key, label in TIERS.items()],
                  "bonus": sum(int(e["fresh"].get("bonus") or 0) for e in in_month if e["amount"])},
        "works": [{"id": e["id"], **_work_points(e)} for e in rows[offset:offset + limit]],
        "works_total": len(rows), "next_offset": offset + limit if offset + limit < len(rows) else None,
        "withdrawals": [_public_withdrawal(item) for item in reversed(person["withdrawals"][-30:])],
        "rules": rules(),
    }


def rules():
    sections = [
        {"title": "评分和基础积分", "items": [
            "作品评分采用 0–100 分，积分按评分和时长分档。",
            f"评分 80 分及以上且时长满 2 分钟：{PRICES['deep']} 积分。",
            f"评分 80 分及以上且时长不足 2 分钟：{PRICES['good']} 积分。",
            f"评分 60–79 分：{PRICES['fair']} 积分。评分低于 60 分：{PRICES['plain']} 积分。",
            f"旧作品无评分或管理员手动改过等级时，优、中、一般分别记 {PRICES['good']}、{PRICES['fair']}、{PRICES['plain']} 积分。",
        ]},
        {"title": "新闻时效加分", "items": [
            f"{MORNING_END}:00 前提交当天新闻，加 {MORNING_BONUS} 积分。",
            f"{MORNING_END}:00–{AFTERNOON_END}:00 不加时效积分，作品基础积分照常计算。",
            f"{AFTERNOON_END}:00 起不加时效积分。时间采用新闻工作区当地时间。",
            "审核时用人名、地点和事件关键词在新闻大脑核对报道日期和来源。资料不足或未匹配到时，按基础积分计算。",
        ]},
        {"title": "剪辑积分", "items": [
            "自动剪辑每次扣 1 积分，深度解析每次扣 2 积分，手工剪辑和上传作品免费。",
            "生成失败或取消时退回本次扣分，同一个任务不会重复扣分。扣分和退回均记入积分流水。",
            "当前积分为作品所得积分减去剪辑消耗；积分不足可记为负数，剪辑仍可继续使用。",
        ]},
        {"title": "人工审核", "items": [
            f"当天没有新报道，且最近一次匹配报道距提交超过 {OLD_HOURS} 小时，标记「待人工审核」，暂不入账。",
            "管理员判定成立后入账，人工确认旧闻后记 0 积分。",
            "人工标记「未采纳」的作品不计分，恢复采纳后重新计分。",
        ]},
        {"title": "提交上限和试行期", "items": [
            f"每人每天最多提交 {DAILY_LIMIT} 个作品，个人上传和内部推送合计。",
            "作品评出等级后入账，已获得的积分会累计到个人名下。试行一个月。",
        ]},
    ]
    start = _period_start()
    if start:
        sections.insert(0, {"title": "本期统计时间", "items": [
            f"从{start.strftime('%Y-%m-%d %H:%M')}起计算，采用泰国时间。历史账本保留，开始前的作品不计入本期。",
            "同一个作品按审核结果计一次积分，分享到多个平台不会重复加分。"]})
    return {"prices": [{"tier": key, "label": TIERS[key], "price": PRICES[key]} for key in ("deep", "good", "fair", "plain")],
            "unit": UNIT, "withdraw_open": WITHDRAW_OPEN,
            "notes": [item for section in sections for item in section["items"]],
            "sections": sections}


def withdraw(tasks_root, employee, value, *, now=None):
    if not WITHDRAW_OPEN:
        raise PayError("试行期只记积分，暂不开放提现。", 409)
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise PayError("提现数额要是大于 0 的整数。")

    def change(ledger):
        person = _person(ledger, employee)
        if any(item["state"] == "requested" for item in person["withdrawals"]):
            raise PayError("上一笔提现还在处理，等管理员打款后再申请。", 409)
        earned, paid, requested = _money(person)
        from app.services import mobile_generation_points
        if value > earned - paid - requested - mobile_generation_points.spent(person, _period_start()):
            raise PayError("可提现的数额不够。", 409)
        item = {"id": uuid4().hex[:16], "amount": value, "state": "requested",
                "at": float(now if now is not None else time.time())}
        person["withdrawals"].append(item)
        return _public_withdrawal(item)
    return _change(tasks_root, change)


def settle(tasks_root, admin, withdrawal_id, action, *, now=None):
    """管理员处理提现：paid = 已在系统外打款；reject = 退回，钱回到余额。"""
    if not WITHDRAW_OPEN:
        raise PayError("试行期只记积分，暂不开放提现。", 409)
    if action not in ("paid", "reject"):
        raise PayError("不认识的操作。")

    def change(ledger):
        for person in ledger["staff"].values():
            for item in person["withdrawals"]:
                if item["id"] == withdrawal_id:
                    if item["state"] != "requested":
                        raise PayError("这笔提现已经处理过了。", 409)
                    item.update(state="paid" if action == "paid" else "rejected", by=admin["employee_id"],
                                settled_at=float(now if now is not None else time.time()))
                    return _public_withdrawal(item)
        raise PayError("找不到这笔提现。", 404)
    return _change(tasks_root, change)


def overview(tasks_root, names=None):
    """管理员看：每个人的积分、等人工审核的作品、待处理的提现。只给名字（没名字给打码工号）。"""
    ledger = works._read(Path(tasks_root) / LEDGER)
    people, review = [], []
    for employee, person in (ledger.get("staff") or {}).items():
        person = _period_person(person)
        earned, paid, requested = _money(person)
        who = (names(employee) if names else "") or works.mask(employee)
        review += [{"id": work_id, "name": who, "title": e["title"], "day": e["day"], "base": e["base"],
                    "news_at": e["fresh"].get("news_at"), "outlet": e["fresh"].get("outlet") or "",
                    "event": e["fresh"].get("event") or ""}
                   for work_id, e in person["works"].items() if e["tier"] == "review"]
        from app.services import mobile_generation_points
        spent = mobile_generation_points.spent(person, _period_start())
        people.append({"name": who,
                       "balance": earned - paid - requested - spent, "earned_total": earned, "paid_total": paid,
                       "spent_total": spent,
                       "pending": [_public_withdrawal(w) for w in person["withdrawals"] if w["state"] == "requested"]})
    people.sort(key=lambda item: (-len(item["pending"]), -item["balance"]))
    review.sort(key=lambda item: item["day"], reverse=True)
    return {"staff": people, "review": review, "pending_total": sum(w["amount"] for p in people for w in p["pending"]),
            "rules": rules()}


def routes(api, names):
    """要排在 ``/works/{work_id}`` 前面注册。"""
    from starlette.concurrency import run_in_threadpool
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    def guarded(action):
        try:
            return action()
        except PayError as exc:
            raise api.ApiError(str(exc), exc.status)

    def admin_only(user):
        if user.get("role") != "admin":
            raise api.ApiError("只有管理员可以操作。", 403)

    @api._endpoint
    async def my_pay(request):
        user = await api._user(request)
        try:
            offset = max(0, int(request.query_params.get("offset", "0")))
            generation_offset = max(0, int(request.query_params.get("generation_offset", "0")))
        except ValueError:
            raise api.ApiError("积分流水分页参数不正确。", 400)
        return JSONResponse(await run_in_threadpool(lambda: summary(api._tasks_root(), user["employee_id"],
                                                                    offset=offset, generation_offset=generation_offset)))

    @api._endpoint
    async def points_rules(request):
        await api._user(request)
        return JSONResponse(rules())

    @api._endpoint
    async def request_withdrawal(request):
        user = await api._user(request)
        body = await api._json(request)
        return JSONResponse(await run_in_threadpool(lambda: guarded(
            lambda: withdraw(api._tasks_root(), user["employee_id"], body.get("amount")))), status_code=201)

    @api._endpoint
    async def pay_overview(request):
        user = await api._user(request)
        admin_only(user)
        return JSONResponse(await run_in_threadpool(lambda: overview(api._tasks_root(), names())))

    @api._endpoint
    async def settle_withdrawal(request):
        user = await api._user(request)
        admin_only(user)
        body = await api._json(request)
        return JSONResponse(await run_in_threadpool(lambda: guarded(lambda: settle(
            api._tasks_root(), user, request.path_params["withdrawal_id"], body.get("action")))))

    @api._endpoint
    async def correct_fresh(request):
        user = await api._user(request)
        admin_only(user)
        body = await api._json(request)
        return JSONResponse(await run_in_threadpool(lambda: guarded(lambda: _work_points(set_fresh(
            api._tasks_root(), user, request.path_params["work_id"], body.get("kind"))))))

    prefix = api.PREFIX
    return [
        Route(f"{prefix}/works/pay", my_pay, methods=["GET"]),
        Route(f"{prefix}/works/pay/rules", points_rules, methods=["GET"]),
        Route(f"{prefix}/works/pay/withdrawals", request_withdrawal, methods=["POST"]),
        Route(f"{prefix}/works/pay/admin", pay_overview, methods=["GET"]),
        Route(f"{prefix}/works/pay/withdrawals/{{withdrawal_id}}", settle_withdrawal, methods=["PUT"]),
        Route(f"{prefix}/works/pay/works/{{work_id}}/fresh", correct_fresh, methods=["PUT"]),
    ]
