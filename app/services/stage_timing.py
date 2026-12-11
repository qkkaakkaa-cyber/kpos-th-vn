"""Per-stage wall-clock timings for a generation task.

Written next to the task's files as ``timings.json`` and logged once per stage,
so slow stages can be found from real jobs. Timing never changes the result of
a stage and never raises.
"""

from contextlib import contextmanager
import functools
import json
import os
import threading
import time
from datetime import datetime, timezone

from loguru import logger

from app.utils import utils

_lock = threading.Lock()
_runs: dict[str, dict] = {}
FILE = "timings.json"


def _path(task_id: str) -> str:
    return os.path.join(utils.task_dir(str(task_id)), FILE)


def begin(task_id, queued_seconds: float = 0.0) -> bool:
    """Start timing a task. Returns False when it was already started by an outer
    caller; the time since then is recorded as ``prepare`` (fetching the report,
    writing the script, collecting footage) and the outer caller finishes it."""
    key = str(task_id)
    with _lock:
        run = _runs.get(key)
        if run is None:
            queued = max(0.0, float(queued_seconds or 0))
            _runs[key] = {
                "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "t0": time.monotonic() - queued,
                "stages": [{"stage": "queue", "seconds": round(queued, 2), "ok": True}] if queued else [],
            }
            return True
        staged = sum(item["seconds"] for item in run["stages"])
        elapsed = time.monotonic() - run["t0"] - staged
    record(task_id, "prepare", max(0.0, elapsed))
    return False


def record(task_id, stage: str, seconds: float, ok: bool = True) -> None:
    try:
        with _lock:
            run = _runs.get(str(task_id))
            if run is None:
                return
            run["stages"].append({"stage": stage, "seconds": round(seconds, 2), "ok": ok})
        logger.info(f"stage timing: task={task_id} stage={stage} seconds={seconds:.2f} ok={ok}")
        _write(task_id, done=False)
    except Exception as exc:  # timing must never break a job
        logger.debug(f"stage timing skipped: {exc}")


def finish(task_id) -> dict | None:
    try:
        result = _write(task_id, done=True)
        with _lock:
            _runs.pop(str(task_id), None)
        return result
    except Exception as exc:
        logger.debug(f"stage timing skipped: {exc}")
        return None


def _write(task_id, done: bool) -> dict | None:
    with _lock:
        run = _runs.get(str(task_id))
        if run is None:
            return None
        total = time.monotonic() - run["t0"]
        staged = sum(item["seconds"] for item in run["stages"])
        data = {
            "task_id": str(task_id),
            "started_at": run["started_at"],
            "done": done,
            "total_seconds": round(total, 2),
            # 没被任何阶段计入的时间：阶段之间的校验、下载、等待。
            "other_seconds": round(max(0.0, total - staged), 2),
            "stages": list(run["stages"]),
        }
    path = _path(task_id)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=1)
    os.replace(tmp, path)
    return data


@contextmanager
def measure(task_id, stage: str):
    """Record the time of a step when it belongs to a timed task."""
    started = time.monotonic()
    ok = False
    try:
        yield
        ok = True
    finally:
        if task_id:
            record(task_id, stage, time.monotonic() - started, ok)


def timed(stage: str):
    """Time a stage function whose first argument is the task id."""

    def wrap(func):
        @functools.wraps(func)
        def inner(task_id, *args, **kwargs):
            with measure(task_id, stage):
                return func(task_id, *args, **kwargs)

        return inner

    return wrap


def summarize(paths) -> dict:
    """Median and p95 per stage over many timings.json files."""
    stages: dict[str, list[float]] = {}
    totals: list[float] = []
    for path in paths:
        try:
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            continue
        if not data.get("done"):
            continue
        totals.append(float(data.get("total_seconds") or 0))
        merged: dict[str, float] = {"other": float(data.get("other_seconds") or 0)}
        for item in data.get("stages", []):
            merged[item["stage"]] = merged.get(item["stage"], 0.0) + float(item["seconds"])
        for name, value in merged.items():
            stages.setdefault(name, []).append(value)

    def spread(values):
        ordered = sorted(values)
        if not ordered:
            return {"n": 0}
        pick = lambda q: ordered[min(len(ordered) - 1, int(round(q * (len(ordered) - 1))))]
        return {"n": len(ordered), "p50": round(pick(0.5), 1), "p95": round(pick(0.95), 1),
                "max": round(ordered[-1], 1)}

    total_mid = spread(totals).get("p50") or 0
    report = {"jobs": len(totals), "total": spread(totals), "stages": {}}
    for name, values in sorted(stages.items(), key=lambda kv: -sum(kv[1])):
        row = spread(values)
        row["share_of_total"] = round(sum(values) / sum(totals), 3) if sum(totals) else 0
        report["stages"][name] = row
    return report


if __name__ == "__main__":
    import glob
    import sys

    root = sys.argv[1] if len(sys.argv) > 1 else utils.task_dir()
    found = glob.glob(os.path.join(root, "*", FILE))
    print(json.dumps(summarize(found), ensure_ascii=False, indent=1))
