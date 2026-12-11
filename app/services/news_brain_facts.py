"""Editorial facts are stored separately from the WordPress projection."""

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
from uuid import uuid4

from app.services import news_brain as brain


KINDS = {"time", "place", "count", "money", "statement", "update", "background"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS facts (
    id TEXT PRIMARY KEY, event_id INTEGER NOT NULL, kind TEXT NOT NULL, text TEXT NOT NULL,
    source_ids TEXT NOT NULL, interview_note TEXT NOT NULL, as_of TEXT,
    state TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS facts_event ON facts(event_id, updated_at DESC);
CREATE TABLE IF NOT EXISTS fact_audit (
    id INTEGER PRIMARY KEY, fact_id TEXT NOT NULL, actor TEXT NOT NULL,
    action TEXT NOT NULL, previous TEXT, next TEXT NOT NULL, at TEXT NOT NULL
);
"""


def configured():
    return brain.editor_configured() and bool(os.environ.get(_fact_path_key()))


def _fact_path_key():
    return "KPOS_VN_BRAIN_FACTS" if os.environ.get("KPOS_WORKSPACE") == "vn" else "KPOS_BRAIN_FACTS"


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def _store():
    path = Path(os.environ[_fact_path_key()]).resolve()
    snapshot_key = "KPOS_VN_BRAIN_SNAPSHOT" if os.environ.get("KPOS_WORKSPACE") == "vn" else "KPOS_BRAIN_SNAPSHOT"
    if path == Path(os.environ[snapshot_key]).resolve():
        raise ValueError("事实库配置与事件快照冲突。")
    if not path.exists():
        os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
    db = sqlite3.connect(path, timeout=5)
    db.row_factory = sqlite3.Row
    try:
        db.executescript(SCHEMA)
        with db:
            yield db
    finally:
        db.close()


def _one(db, key):
    row = db.execute("SELECT * FROM facts WHERE id=?", (key,)).fetchone()
    if row is None:
        return None
    data = dict(row)
    data["source_ids"] = json.loads(data["source_ids"])
    return data


def _sources(db, event_id, ids):
    if not ids:
        return []
    return [dict(row) for row in db.execute(
        f"SELECT id,title,title_zh,outlet,url FROM sources WHERE event_id=? "
        f"AND id IN ({','.join('?' for _ in ids)}) ORDER BY id", (event_id, *ids))]


def _event_sources(event_id, ids):
    def query(db):
        event = brain.event(db, event_id)
        if not event or event["merged_into"]:
            raise ValueError("事件不存在或已合并，请重新打开事件。")
        return _sources(db, event_id, ids)
    return brain.read(query)[0]


def _audit(db, actor, action, previous, next_fact, at):
    dump = lambda value: json.dumps(value, ensure_ascii=False)
    db.execute("INSERT INTO fact_audit(fact_id,actor,action,previous,next,at) VALUES(?,?,?,?,?,?)",
               (next_fact["id"], actor, action, dump(previous) if previous else None, dump(next_fact), at))


def add(event_id, payload, actor):
    text, kind = payload.get("text"), payload.get("kind")
    if not isinstance(text, str) or not 8 <= len(text.strip()) <= 600:
        raise ValueError("一条事实须为 8 至 600 字。")
    if not isinstance(kind, str) or kind not in KINDS:
        raise ValueError("请选择事实类型。")
    ids = payload.get("source_ids", [])
    if not isinstance(ids, list) or len(ids) > 8 or any(type(x) is not int or x <= 0 for x in ids):
        raise ValueError("请选择本事件的来源。")
    ids = sorted(set(ids))
    note = payload.get("interview_note", "")
    if not isinstance(note, str) or len(note) > 600 or (bool(ids) == bool(note.strip())):
        raise ValueError("请选择本事件的来源，或填写本社采访的核对说明。")
    value = payload.get("as_of")
    as_of = brain.timestamp(value) if isinstance(value, str) and "T" in value else None
    if (value and not as_of) or (kind in {"count", "money"} and not as_of):
        raise ValueError("人数和金额必须填写说法对应的时间点。")
    if len(_event_sources(event_id, ids)) != len(ids):
        raise ValueError("部分来源不属于本事件，请刷新后再选。")
    now, key = _now(), uuid4().hex
    with _store() as db:
        db.execute("INSERT INTO facts VALUES(?,?,?,?,?,?,?,?,?,?)",
                   (key, event_id, kind, text.strip(), json.dumps(ids), note.strip(), as_of, "pending", now, now))
        item = _one(db, key)
        _audit(db, actor, "add", None, item, now)
    return item


def review(key, state, actor):
    if state not in ("confirmed", "removed", "pending"):
        raise ValueError("请选择确认、撤回确认或移除。")
    with _store() as db:
        db.execute("BEGIN IMMEDIATE")
        item = _one(db, key)
        if not item:
            return None
        if state == "confirmed" and len(_event_sources(item["event_id"], item["source_ids"])) != len(item["source_ids"]):
            raise ValueError("来源已不属于当前事件，不能确认。")
        now = _now()
        db.execute("UPDATE facts SET state=?,updated_at=? WHERE id=?", (state, now, key))
        updated = _one(db, key)
        _audit(db, actor, "review", item, updated, now)
        return updated


def list_facts(event_id):
    with _store() as db:
        rows = [dict(row) for row in db.execute(
            "SELECT * FROM facts WHERE event_id=? AND state<>'removed' ORDER BY updated_at DESC,id LIMIT 150", (event_id,))]
    for row in rows:
        row["source_ids"] = json.loads(row["source_ids"])
    ids = sorted({item for row in rows for item in row["source_ids"]})
    found = {source["id"]: source for source in _event_sources(event_id, ids)}
    for row in rows:
        row["sources"] = [found[i] for i in row["source_ids"] if i in found]
        row["sources_current"] = len(row["sources"]) == len(row["source_ids"])
        row["is_interview"] = bool(row.pop("interview_note"))
    return rows


def selected(event_id, ids):
    if not isinstance(ids, list) or not 1 <= len(ids) <= 30 or any(not isinstance(x, str) for x in ids):
        raise ValueError("请选择 1 至 30 条已确认的事实。")
    ids = list(dict.fromkeys(ids))
    current = {row["id"]: row for row in list_facts(event_id)}
    if any(x not in current or current[x]["state"] != "confirmed" or not current[x]["sources_current"] for x in ids):
        raise ValueError("有事实未经确认、来源已变更，或不属于当前事件。请刷新后再选。")
    return [current[x] for x in ids]
