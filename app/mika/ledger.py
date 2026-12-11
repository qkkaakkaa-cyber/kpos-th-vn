"""每天条数和点数的记账。

规则（数字都在 RULES / COSTS / PRODUCTS 里，改这里就行）：
- 免费：每天 1 条，30 秒以内，带角标。
- 包月：每天 10 条，长短都行，不带角标。
- 点数：短片（60 秒内）1 点，长片 2 点，一句话生成底图 2 点；当天条数用完后才扣点数。
- 每天 0 点（按 utc_offset_hours，默认北京时间）重新算，没用的不攒。
- 生成失败调 refund，条数或点数原样退回。
"""

import sqlite3
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone

RULES = {
    "free": {"label": "免费", "daily": 1, "max_seconds": 30, "watermark": True},
    "monthly": {"label": "包月", "daily": 10, "max_seconds": 0, "watermark": False},
}
SHORT_SECONDS = 60
COSTS = {"clip_short": 1, "clip_long": 2, "base_image": 2}
# 内购商品编号是占位，等 App Store Connect 里建好再对。
PRODUCTS = {"mika.monthly": ("monthly", 31), "mika.points.10": ("points", 10),
            "mika.points.50": ("points", 50), "mika.points.120": ("points", 120)}

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts(account TEXT PRIMARY KEY, plan_until TEXT, points INTEGER NOT NULL DEFAULT 0,
  blocked_until TEXT, blocked_reason TEXT, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS days(account TEXT NOT NULL, day TEXT NOT NULL, used INTEGER NOT NULL DEFAULT 0,
  extra INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(account, day));
CREATE TABLE IF NOT EXISTS charges(ref TEXT PRIMARY KEY, account TEXT NOT NULL, day TEXT NOT NULL, kind TEXT NOT NULL,
  source TEXT NOT NULL, points INTEGER NOT NULL, watermark INTEGER NOT NULL, state TEXT NOT NULL, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS entries(id INTEGER PRIMARY KEY AUTOINCREMENT, account TEXT NOT NULL, at TEXT NOT NULL,
  kind TEXT NOT NULL, amount INTEGER NOT NULL, ref TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS purchases(transaction_id TEXT PRIMARY KEY, account TEXT NOT NULL, product TEXT NOT NULL, at TEXT NOT NULL);
"""
FOREVER = "9999-12-31T00:00:00+00:00"


class Refused(Exception):
    """不能生成。code 给 App 判断走哪条路，message 直接给客户看。"""

    def __init__(self, code, message):
        super().__init__(message)
        self.code, self.message = code, message


@dataclass
class Charge:
    ref: str
    kind: str
    source: str  # daily | points
    points: int
    watermark: bool

    def as_dict(self):
        return asdict(self)


class Ledger:
    def __init__(self, path, utc_offset_hours=8):
        self.path, self.zone = str(path), timezone(timedelta(hours=utc_offset_hours))
        db = sqlite3.connect(self.path, timeout=30)
        try:
            db.executescript(SCHEMA)
        finally:
            db.close()

    @contextmanager
    def _tx(self):
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
        finally:
            db.close()

    @staticmethod
    def _now(now):
        now = now or datetime.now(timezone.utc)
        if now.tzinfo is None:
            raise ValueError("now 要带时区")
        return now

    def _day(self, now):
        return now.astimezone(self.zone).date().isoformat()

    def _account(self, db, account, now):
        if not account or not isinstance(account, str):
            raise ValueError("缺少账号")
        db.execute("INSERT OR IGNORE INTO accounts(account, created) VALUES(?, ?)", (account, now.isoformat()))
        return db.execute("SELECT * FROM accounts WHERE account=?", (account,)).fetchone()

    @staticmethod
    def _after(stamp, now):
        return bool(stamp) and datetime.fromisoformat(stamp) > now

    def _plan(self, row, now):
        return "monthly" if self._after(row["plan_until"], now) else "free"

    def _today(self, db, account, day):
        db.execute("INSERT OR IGNORE INTO days(account, day) VALUES(?, ?)", (account, day))
        return db.execute("SELECT used, extra FROM days WHERE account=? AND day=?", (account, day)).fetchone()

    @staticmethod
    def _log(db, account, now, kind, amount, ref=None, note=None):
        db.execute("INSERT INTO entries(account, at, kind, amount, ref, note) VALUES(?,?,?,?,?,?)",
                   (account, now.isoformat(), kind, amount, ref, note))

    def status(self, account, now=None):
        now = self._now(now)
        with self._tx() as db:
            row = self._account(db, account, now)
            plan = self._plan(row, now)
            rule, today = RULES[plan], self._today(db, account, self._day(now))
            limit = rule["daily"] + today["extra"]
            blocked = self._after(row["blocked_until"], now)
            return {"plan": plan, "plan_label": rule["label"], "plan_until": row["plan_until"] if plan == "monthly" else None,
                    "daily_limit": limit, "used_today": today["used"], "left_today": max(0, limit - today["used"]),
                    "points": row["points"], "max_seconds": rule["max_seconds"], "watermark": rule["watermark"],
                    "blocked": blocked, "blocked_reason": row["blocked_reason"] if blocked else None,
                    "costs": dict(COSTS), "short_seconds": SHORT_SECONDS}

    def reserve(self, account, ref, kind, seconds=0, now=None):
        """开始生成前占一条。同一个 ref 重复调不会多扣。"""
        now = self._now(now)
        if kind not in ("clip", "base_image"):
            raise ValueError("kind 只能是 clip 或 base_image")
        if not ref:
            raise ValueError("缺少 ref")
        with self._tx() as db:
            row = self._account(db, account, now)
            old = db.execute("SELECT * FROM charges WHERE ref=?", (ref,)).fetchone()
            if old and old["account"] != account:
                raise ValueError("ref 已被别的账号用过")
            if old and old["state"] == "held":
                return Charge(ref, old["kind"], old["source"], old["points"], bool(old["watermark"]))
            if self._after(row["blocked_until"], now):
                raise Refused("blocked", "账号已停用：" + (row["blocked_reason"] or "请联系客服"))
            plan = self._plan(row, now)
            rule, day = RULES[plan], self._day(now)
            today = self._today(db, account, day)
            left = rule["daily"] + today["extra"] - today["used"]
            if kind == "clip":
                fits = not rule["max_seconds"] or seconds <= rule["max_seconds"]
                cost = COSTS["clip_short"] if seconds <= SHORT_SECONDS else COSTS["clip_long"]
            else:
                fits, cost = False, COSTS["base_image"]
            if kind == "clip" and left > 0 and fits:
                source, points, mark = "daily", 0, rule["watermark"]
                db.execute("UPDATE days SET used=used+1 WHERE account=? AND day=?", (account, day))
            elif row["points"] >= cost:
                source, points, mark = "points", cost, False
                db.execute("UPDATE accounts SET points=points-? WHERE account=?", (cost, account))
                self._log(db, account, now, "spend", -cost, ref, kind)
            elif kind == "base_image":
                raise Refused("need_points", f"生成底图要 {cost} 点，现在有 {row['points']} 点。")
            elif left > 0:
                raise Refused("too_long", f"免费的这一条只能做 {rule['max_seconds']} 秒以内。可以缩短文案、买点数，或者开通包月。")
            else:
                raise Refused("used_up", f"今天的 {rule['daily'] + today['extra']} 条用完了。明天 0 点恢复，也可以买点数"
                              + ("。" if plan == "monthly" else "或开通包月。"))
            db.execute("INSERT OR REPLACE INTO charges(ref, account, day, kind, source, points, watermark, state, at) VALUES(?,?,?,?,?,?,?,?,?)",
                       (ref, account, day, kind, source, points, int(mark), "held", now.isoformat()))
            return Charge(ref, kind, source, points, mark)

    def refund(self, ref, now=None):
        """生成失败时退回。重复调没事；返回这次有没有真的退。"""
        now = self._now(now)
        with self._tx() as db:
            old = db.execute("SELECT * FROM charges WHERE ref=?", (ref,)).fetchone()
            if not old or old["state"] != "held":
                return False
            if old["source"] == "daily":
                db.execute("UPDATE days SET used=MAX(0, used-1) WHERE account=? AND day=?", (old["account"], old["day"]))
            else:
                db.execute("UPDATE accounts SET points=points+? WHERE account=?", (old["points"], old["account"]))
                self._log(db, old["account"], now, "refund", old["points"], ref, old["kind"])
            db.execute("UPDATE charges SET state='refunded' WHERE ref=?", (ref,))
            return True

    def _extend(self, db, row, days, now):
        start = datetime.fromisoformat(row["plan_until"]) if self._after(row["plan_until"], now) else now
        until = (start + timedelta(days=days)).isoformat()
        db.execute("UPDATE accounts SET plan_until=? WHERE account=?", (until, row["account"]))
        return until

    def purchase(self, account, product, transaction_id, until=None, now=None):
        """苹果确认过的一笔内购。同一个 transaction_id 只入账一次；返回这次有没有入账。
        包月请传苹果给的到期时间 until（带时区的 datetime）。"""
        now = self._now(now)
        if product not in PRODUCTS:
            raise ValueError("没有这个商品")
        what, amount = PRODUCTS[product]
        with self._tx() as db:
            row = self._account(db, account, now)
            if db.execute("SELECT 1 FROM purchases WHERE transaction_id=?", (transaction_id,)).fetchone():
                return False
            db.execute("INSERT INTO purchases(transaction_id, account, product, at) VALUES(?,?,?,?)",
                       (transaction_id, account, product, now.isoformat()))
            if what == "points":
                db.execute("UPDATE accounts SET points=points+? WHERE account=?", (amount, account))
                self._log(db, account, now, "purchase", amount, transaction_id, product)
            else:
                if until is not None:
                    current = row["plan_until"]
                    stamp = self._now(until).isoformat()
                    if not current or datetime.fromisoformat(current) < until:
                        db.execute("UPDATE accounts SET plan_until=? WHERE account=?", (stamp, account))
                else:
                    self._extend(db, row, amount, now)
                self._log(db, account, now, "subscribe", 0, transaction_id, product)
            return True

    # ---- 后台用 ----
    def gift_points(self, account, amount, note, now=None):
        now = self._now(now)
        if not isinstance(amount, int) or amount == 0:
            raise ValueError("点数要是非零整数")
        with self._tx() as db:
            row = self._account(db, account, now)
            if row["points"] + amount < 0:
                raise ValueError("扣完会变成负数")
            db.execute("UPDATE accounts SET points=points+? WHERE account=?", (amount, account))
            self._log(db, account, now, "gift", amount, None, note)

    def gift_today(self, account, count, note, now=None):
        now = self._now(now)
        if not isinstance(count, int) or count <= 0:
            raise ValueError("条数要是正整数")
        with self._tx() as db:
            self._account(db, account, now)
            day = self._day(now)
            self._today(db, account, day)
            db.execute("UPDATE days SET extra=extra+? WHERE account=? AND day=?", (count, account, day))
            self._log(db, account, now, "gift_today", count, None, note)

    def gift_days(self, account, days, note, now=None):
        now = self._now(now)
        if not isinstance(days, int) or days <= 0:
            raise ValueError("天数要是正整数")
        with self._tx() as db:
            until = self._extend(db, self._account(db, account, now), days, now)
            self._log(db, account, now, "gift_days", days, None, note)
            return until

    def block(self, account, reason, days=None, now=None):
        now = self._now(now)
        if not reason or not reason.strip():
            raise ValueError("封号要写原因")
        until = (now + timedelta(days=days)).isoformat() if days else FOREVER
        with self._tx() as db:
            self._account(db, account, now)
            db.execute("UPDATE accounts SET blocked_until=?, blocked_reason=? WHERE account=?", (until, reason.strip(), account))
            self._log(db, account, now, "block", days or 0, None, reason.strip())

    def unblock(self, account, note="", now=None):
        now = self._now(now)
        with self._tx() as db:
            self._account(db, account, now)
            db.execute("UPDATE accounts SET blocked_until=NULL, blocked_reason=NULL WHERE account=?", (account,))
            self._log(db, account, now, "unblock", 0, None, note)

    def history(self, account, limit=50):
        with self._tx() as db:
            rows = db.execute("SELECT at, kind, amount, ref, note FROM entries WHERE account=? ORDER BY id DESC LIMIT ?", (account, limit))
            return [dict(row) for row in rows]
