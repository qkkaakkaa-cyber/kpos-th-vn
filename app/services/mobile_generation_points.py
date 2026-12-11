"""Thailand-only generation deductions in the same locked, persistent points ledger."""
import os
import time
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from app.models import const
from app.services import mobile_works, mobile_works_pay as pay


def cost(params):
    if any(getattr(params, name, False) for name in ("news_subtitle_only", "news_finished_work")):
        return 0
    automatic_source = any((getattr(material, "source_info", None) or {}).get("oneclick")
                           for material in getattr(params, "video_materials", []) or [])
    if getattr(params, "news_manual_upload", False) and not automatic_source:
        return 0
    return 2 if getattr(params, "news_deep", False) and getattr(params, "news_deep_kind", "deep") != "brief" else 1


def _event(entry, delta, reason, now):
    return {"id": uuid4().hex, "task_id": entry["task_id"], "title": entry["title"],
            "kind": entry["kind"], "delta": delta, "reason": reason, "at": now}


def charge(folder, owner, params, *, now=None):
    if os.environ.get("KPOS_WORKSPACE") != "th" or not owner or mobile_works.is_automation_owner(owner) or not cost(params):
        return None
    folder = Path(folder)
    now = float(now if now is not None else time.time())

    def change(ledger):
        records = pay._person(ledger, str(owner)).setdefault("generation", {})
        if folder.name in records:
            return dict(records[folder.name])
        value = cost(params)
        entry = {"task_id": folder.name, "title": str(getattr(params, "video_subject", "") or "剪辑任务")[:100],
                 "kind": "deep" if value == 2 else "automatic", "cost": value,
                 "at": now, "state": "charged"}
        entry["events"] = [_event(entry, -value, "深度解析扣分" if value == 2 else "自动剪辑扣分", now)]
        records[folder.name] = entry
        return dict(entry)
    return pay._change(folder.parent, change)


def settle(folder, snapshot, *, now=None):
    if os.environ.get("KPOS_WORKSPACE") != "th" or snapshot.get("state") != const.TASK_STATE_FAILED:
        return
    folder = Path(folder)
    try:
        owner = (folder / "news-owner").read_text().strip()
    except OSError:
        return
    if not owner:
        return
    now = float(now if now is not None else time.time())

    def change(ledger):
        entry = (pay._person(ledger, owner).get("generation") or {}).get(folder.name)
        if not entry or entry["state"] == "refunded":
            return
        entry.update(state="refunded", refunded_at=now)
        entry["events"].append(_event(entry, entry["cost"],
                                       "取消生成退回" if snapshot.get("cancelled") else "生成失败退回", now))
    pay._change(folder.parent, change)


def entries(person, start=None):
    return [entry for entry in (person.get("generation") or {}).values()
            if not start or entry.get("at", 0) >= start.timestamp()]


def spent(person, start=None):
    return sum(entry["cost"] for entry in entries(person, start) if entry["state"] == "charged")


def events(person, start=None):
    return sorted((event for entry in entries(person, start) for event in entry.get("events", [])),
                  key=lambda event: (event["at"], event["id"]), reverse=True)


def day_delta(person, day, zone, start=None):
    return sum(event["delta"] for event in events(person, start)
               if datetime.fromtimestamp(event["at"], zone).date().isoformat() == day)


def reconcile(tasks_root, owner):
    if os.environ.get("KPOS_WORKSPACE") != "th":
        return
    from app.services import mobile_works as works
    root = Path(tasks_root)
    person = (works._read(root / pay.LEDGER).get("staff") or {}).get(owner) or {}
    for entry in entries(person, pay._period_start()):
        if entry["state"] == "charged":
            folder = root / entry["task_id"]
            snapshot = works._read(folder / "news-job-status.json")
            settle(folder, snapshot)
