"""Persistent daily allowance for Thai one-click photo/text generation."""
from contextlib import closing
from datetime import datetime, timedelta
import json
from uuid import uuid4

from app.services import mobile_api as api, mobile_works
from app.services.news_country import NEWS_TIMEZONE, SITE_HOST

DAILY_LIMIT = 3


def _db():
    from app.services import mobile_tuwen

    db = mobile_tuwen._record_db()
    db.execute("CREATE TABLE IF NOT EXISTS copy_generation_quota ("
               "owner TEXT, token TEXT, day TEXT, signature TEXT, state TEXT, "
               "PRIMARY KEY(owner,token))")
    return db


def _day(now):
    return datetime.fromtimestamp(now, NEWS_TIMEZONE).date().isoformat()


def _include_completed(db, owner, day, now):
    """Today's already saved results count too when the rule is first enabled."""
    from app.services import mobile_tuwen

    rows = db.execute("SELECT id,signature,response,expiry FROM jobs "
                      "WHERE owner=? AND expiry>? AND signature LIKE ?",
                      (owner, now, '["copy",%')).fetchall()
    for record, signature, response, expiry in rows:
        try:
            result = json.loads(response)
            began = expiry - mobile_tuwen.RECORD_TTL - result.get("elapsed", 0)
            if result.get("state") != "done" or _day(began) != day:
                continue
        except (ValueError, TypeError, AttributeError, OverflowError):
            continue
        db.execute("INSERT OR IGNORE INTO copy_generation_quota VALUES (?,?,?,?,?)",
                   (owner, "record:" + record, day, signature, "done"))


def reserve(user, record, signature, now):
    if SITE_HOST != "thais.com" or mobile_works.can_share(user, api._tasks_root()):
        return None
    owner = user["employee_id"]
    token = "record:" + record if record else "legacy:" + str(uuid4())
    day = _day(now)
    with closing(_db()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        earliest = (datetime.fromisoformat(day).date() - timedelta(days=7)).isoformat()
        db.execute("DELETE FROM copy_generation_quota WHERE day<?", (earliest,))
        known = db.execute("SELECT signature FROM copy_generation_quota WHERE owner=? AND token=?",
                           (owner, token)).fetchone()
        if known:
            if known[0] != signature:
                raise api.ApiError("这条图文记录的请求不一致。", 409)
            return owner, token
        _include_completed(db, owner, day, now)
        used = db.execute("SELECT COUNT(*) FROM copy_generation_quota WHERE owner=? AND day=?",
                          (owner, day)).fetchone()[0]
        if used >= DAILY_LIMIT:
            # Existing Apps interpret429 as a transient busy queue and poll forever.
            #403 is a daily access limit and displays the actual explanation.
            raise api.ApiError("今日一键生成图文已达3篇，请明天再试。有分享权限的用户不限次数。", 403)
        db.execute("INSERT INTO copy_generation_quota VALUES (?,?,?,?,?)",
                   (owner, token, day, signature, "pending"))
    return owner, token


def finish(ticket, *, success):
    if ticket is None:
        return
    with closing(_db()) as db, db:
        if success:
            db.execute("UPDATE copy_generation_quota SET state='done' WHERE owner=? AND token=?", ticket)
        else:
            db.execute("DELETE FROM copy_generation_quota WHERE owner=? AND token=? AND state='pending'", ticket)
