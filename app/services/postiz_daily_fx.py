"""Thailand-only, once-per-day Facebook FX publishing; timers run in Bangkok time."""
import argparse
from contextlib import closing
import hashlib
from datetime import datetime, timedelta
import json
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx
from starlette.concurrency import run_in_threadpool
from starlette.responses import FileResponse, JSONResponse

from app.services import daily_fx_image as image, mobile_postiz as postiz
from app.utils import utils

ZONE = ZoneInfo("Asia/Bangkok")


def now():
    return datetime.now(ZONE)


def root():
    path = Path(utils.storage_dir("postiz/daily-fx", create=True))
    return path


def db():
    connection = postiz._db()
    connection.execute("CREATE TABLE IF NOT EXISTS fx_quotes (day TEXT PRIMARY KEY, data TEXT NOT NULL)")
    connection.execute("""CREATE TABLE IF NOT EXISTS fx_days (
        day TEXT PRIMARY KEY, quote TEXT NOT NULL, prepared_at TEXT NOT NULL,
        media TEXT, channel TEXT, record_id TEXT, error TEXT)""")
    return connection


def enabled():
    if postiz.os.environ.get("KPOS_WORKSPACE") != "th":
        return False
    with closing(db()) as conn:
        row = conn.execute("SELECT value FROM settings WHERE key='daily_fx_enabled'").fetchone()
    return row is not None and row["value"] == "1"


def set_enabled(value):
    with closing(db()) as conn, conn:
        conn.execute("INSERT INTO settings(key,value) VALUES('daily_fx_enabled',?) "
                     "ON CONFLICT(key) DO UPDATE SET value=excluded.value", ("1" if value else "0",))


def active():
    secret, ids = postiz._config()
    return bool(enabled() and postiz.configured() and ids.get("facebook") and (secret or postiz.facebook_direct.enabled()))


def prepare(moment=None, *, upload=True):
    moment = moment or now()
    if postiz.os.environ.get("KPOS_WORKSPACE") != "th":
        raise ValueError("每日汇率只对泰国工作区开放。")
    if upload and not active():
        return {"state": "disabled"}
    day = moment.date()
    quote = image.fetch_quotes(day)
    encoded = json.dumps(quote, ensure_ascii=False, sort_keys=True)
    secret, ids = postiz._config()
    channel = ids.get("facebook")
    with closing(db()) as conn:
        existing = conn.execute("SELECT * FROM fx_days WHERE day=?", (day.isoformat(),)).fetchone()
        previous = conn.execute("SELECT data FROM fx_quotes WHERE day<? ORDER BY day DESC LIMIT 1",
                                (quote["date"],)).fetchone()
    if upload and existing and existing["quote"] == encoded and existing["media"] and existing["channel"] == channel:
        return {"state": "prepared", "day": day.isoformat(), "quoteDate": quote["date"]}
    if not upload and existing and existing["media"]:
        return {"state": "prepared", "day": day.isoformat(), "quoteDate": json.loads(existing["quote"])["date"]}
    path = image.render(quote, json.loads(previous["data"]) if previous else None, day, root()/(day.isoformat()+".png"))
    media = None
    if upload:
        if not active():
            return {"state": "disabled"}
        if postiz.facebook_direct.enabled():
            media = json.dumps({"provider": "meta", "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
        else:
            with postiz._client(secret) as client:
                choices = postiz._channels(client, ids)
                if not any(row["id"] == channel for row in choices):
                    raise ValueError("Facebook 账号尚未授权或已停用。")
                media = json.dumps(postiz._upload(client, path, "image/png"))
    with closing(db()) as conn, conn:
        conn.execute("INSERT INTO fx_quotes(day,data) VALUES(?,?) ON CONFLICT(day) DO UPDATE SET data=excluded.data",
                     (quote["date"], encoded))
        conn.execute("""INSERT INTO fx_days(day,quote,prepared_at,media,channel) VALUES(?,?,?,?,?)
            ON CONFLICT(day) DO UPDATE SET quote=excluded.quote,prepared_at=excluded.prepared_at,
            media=excluded.media,channel=excluded.channel,error=NULL""",
                     (day.isoformat(), encoded, moment.isoformat(), media, channel))
    return {"state": "prepared" if upload else "preview", "day": day.isoformat(), "quoteDate": quote["date"]}


def publish(moment=None):
    moment = moment or now()
    if not active():
        return {"state": "disabled"}
    # No catch-up post at a different time, and no accidental publication from a preview command.
    if not (moment.hour == 8 and moment.minute < 5):
        raise ValueError("每日汇率只允许在泰国时间08:00至08:05提交。")
    day = moment.date().isoformat()
    secret, ids = postiz._config()
    channel = ids["facebook"]
    with closing(db()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        record = conn.execute("SELECT * FROM fx_days WHERE day=?", (day,)).fetchone()
        if not record or not record["media"] or record["channel"] != channel:
            raise ValueError("今天的汇率图片尚未准备完成，不发布旧图片。")
        old = conn.execute("SELECT * FROM publications WHERE content_id=? AND channel=?",
                           ("daily-fx:"+day, channel)).fetchone()
        if old and old["state"] not in ("failed", "skipped"):
            return postiz._public(old)
        preparation_error = conn.execute("SELECT value FROM settings WHERE key='daily_fx_error'").fetchone()
        if preparation_error and preparation_error["value"]:
            raise ValueError("最新汇率准备检查未通过，今日暂不发布。")
        record_id = old["id"] if old else uuid4().hex
        conn.execute("""INSERT INTO publications(id,content_id,channel,state,created_at) VALUES(?,?,?,?,?)
            ON CONFLICT(content_id,channel) DO UPDATE SET state='sending',error=NULL,remote_id='',permalink=NULL,created_at=excluded.created_at""",
                     (record_id, "daily-fx:"+day, channel, "sending", moment.isoformat()))
        conn.execute("UPDATE fx_days SET record_id=? WHERE day=?", (record_id, day))
    if not active():
        postiz._store(record_id, "skipped", error="管理员已关闭发布，今日汇率未提交。")
        return {"state": "disabled"}
    quote = json.loads(record["quote"])
    media = json.loads(record["media"])
    local_cover = root()/(day+".png")
    if postiz.facebook_direct.enabled():
        expected = media.get("sha256")
        if not local_cover.is_file() or (expected and hashlib.sha256(local_cover.read_bytes()).hexdigest() != expected):
            postiz._store(record_id, "failed", error="已准备的汇率图片缺失或已变化。")
            return {"state": "failed", "id": record_id}
        postiz.facebook_direct.send(record_id, image.caption(moment.date(), quote), None, [], "",
                                    can_publish=active, require_pictures=True, prepared_pictures=(local_cover,))
        with closing(db()) as conn:
            final = conn.execute("SELECT * FROM publications WHERE id=?", (record_id,)).fetchone()
        return postiz._public(final)
    if media.get("provider") == "meta":
        with postiz._client(secret) as client:
            media = postiz._upload(client, local_cover, "image/png")
    payload = {"type": "now", "date": moment.isoformat(), "shortLink": False, "tags": [], "posts": [{
        "integration": {"id": channel}, "settings": {"__type": "facebook"},
        "value": [{"content": image.caption(moment.date(), quote), "image": [media]}]}]}
    try:
        with postiz._client(secret) as client:
            reply = postiz._call(client, "POST", "/posts", json=payload)
        remote_id = next(row["postId"] for row in reply if row["integration"] == channel)
        postiz._store(record_id, "submitted", remote_id=remote_id)
        return {"state": "submitted", "id": record_id}
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        uncertain = code >= 500 or 300 <= code < 400
        postiz._store(record_id, "unconfirmed" if uncertain else "failed",
                      error="汇率发布结果待核对，请勿重复发布。" if uncertain else f"平台拒绝请求（HTTP {code}）。")
        raise ValueError("今日汇率未确认发布成功，请在后台查看。") from None
    except (httpx.RequestError, ValueError, TypeError, KeyError, StopIteration):
        postiz._store(record_id, "unconfirmed", error="汇率发布结果待核对，请勿重复发布。")
        raise ValueError("今日汇率发布结果待核对。") from None


def refresh_status():
    if postiz.os.environ.get("KPOS_WORKSPACE") != "th":
        return
    with closing(db()) as conn:
        row = conn.execute("""SELECT p.* FROM publications p JOIN fx_days f ON f.record_id=p.id
            WHERE f.day=? AND p.state='submitted'""", (now().date().isoformat(),)).fetchone()
    if not row:
        return
    if postiz.facebook_direct.uses_graph(row["remote_id"]):
        postiz.facebook_direct.refresh(row)
        return
    secret, _ = postiz._config()
    created = datetime.fromisoformat(row["created_at"])
    with postiz._client(secret) as client:
        posts = postiz._call(client, "GET", "/posts", params={
            "startDate": (created-timedelta(days=1)).isoformat(),
            "endDate": (created+timedelta(days=1)).isoformat()})["posts"]
    item = next((post for post in posts if post["id"] == row["remote_id"]), None)
    if item and item["state"] == "PUBLISHED" and str(item.get("releaseURL", "")).startswith("https://"):
        postiz._store(row["id"], "published", remote_id=row["remote_id"], permalink=item["releaseURL"])
    elif item and item["state"] == "ERROR":
        postiz._store(row["id"], "unconfirmed", remote_id=row["remote_id"], error="平台报告发布异常，请先核对主页。")


def status():
    with closing(db()) as conn:
        row = conn.execute("""SELECT f.*,p.state,p.permalink,p.error AS publication_error
            FROM fx_days f LEFT JOIN publications p ON f.record_id=p.id ORDER BY f.day DESC LIMIT 1""").fetchone()
        error = conn.execute("SELECT value FROM settings WHERE key='daily_fx_error'").fetchone()
    return {"enabled": enabled(), "active": active(), "time": "08:00", "timezone": "Asia/Bangkok",
            "sourceUrl": image.ARTICLE, "previewReady": bool(row and (root()/(row["day"]+".png")).is_file()),
            "day": row["day"] if row else None, "quoteDate": json.loads(row["quote"])["date"] if row else None,
            "state": (row["state"] or ("prepared" if row["media"] else "preview")) if row else "not_prepared",
            "permalink": row["permalink"] if row else None,
            "error": (row["publication_error"] if row else None) or (error["value"] if error else "")}


async def admin_settings(request):
    from app.services import kpos_admin as admin

    @admin._endpoint
    async def handle(request):
        await run_in_threadpool(admin._session, request)
        if postiz.os.environ.get("KPOS_WORKSPACE") != "th":
            raise admin.AdminError(404, "每日汇率目前仅对泰国开放。")
        if request.method == "POST":
            if request.headers.get("origin") != "https://kpos.com":
                raise admin.AdminError(403, "请从 KPOS 正式后台操作。")
            body = await admin._body(request)
            value = body.get("enabled")
            if type(value) is not bool:
                raise admin.AdminError(400, "请选择开启或关闭每日汇率。")
            secret, ids = postiz._config()
            if value and not (secret and ids.get("facebook")):
                raise admin.AdminError(409, "请先连接 Facebook 账号。")
            await run_in_threadpool(set_enabled, value)
        if request.path_params.get("preview"):
            with closing(db()) as conn:
                row = conn.execute("SELECT day FROM fx_days ORDER BY day DESC LIMIT 1").fetchone()
            path = root()/(row["day"]+".png") if row else None
            if not path or not path.is_file():
                raise admin.AdminError(404, "汇率图片尚未准备。")
            return FileResponse(path, media_type="image/png")
        return JSONResponse(await run_in_threadpool(status))

    return await handle(request)


def main():
    import fcntl

    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["preview", "prepare", "publish", "status"])
    args = parser.parse_args()
    if postiz.os.environ.get("KPOS_WORKSPACE") != "th":
        raise SystemExit("Thailand workspace required")
    with (root()/"daily.lock").open("a") as lock:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        try:
            result = (prepare(upload=args.mode == "prepare") if args.mode in ("prepare", "preview")
                      else publish() if args.mode == "publish" else refresh_status())
            if args.mode in ("prepare", "publish") and result and result.get("state") in ("prepared", "submitted"):
                with closing(db()) as conn, conn:
                    conn.execute("DELETE FROM settings WHERE key='daily_fx_error'")
            print(json.dumps(result or {"state": "checked"}, ensure_ascii=False))
        except Exception as exc:
            # Never put upstream response bodies, credentials or request headers in the UI or journal.
            message = str(exc) if isinstance(exc, ValueError) else "汇率任务执行失败，请检查数据源或平台连接。"
            with closing(db()) as conn, conn:
                conn.execute("INSERT INTO settings(key,value) VALUES('daily_fx_error',?) "
                             "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (message,))
            raise SystemExit(message) from None


if __name__ == "__main__":
    main()
