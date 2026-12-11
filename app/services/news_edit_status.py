"""Show recent newsroom edits by the final two digits of the editor's code."""

from datetime import datetime, timezone
from functools import lru_cache
import json
from pathlib import Path
import re
import subprocess
import threading
import time

from app.models.const import TASK_STATE_COMPLETE

_lock = threading.Lock()
_recent = {}
_window = 7 * 86400


def _read(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


class _Index(dict):
    """按链接查「谁剪过」。本身是 {链接: [(完成时间, 尾号)]}（老接口照用），
    另带 editing（正在剪）和 people（详情页用的名单）。"""

    def __init__(self):
        super().__init__()
        self.editing = {}
        self.people = {}


_EDITING_WINDOW = 2 * 3600      # 生成最长也就几十分钟；卡了两小时还没出片的不再算「正在剪」


def _kind(params):
    if params.get("news_deep_kind") == "brief":
        return "1分钟看懂"
    if params.get("news_deep"):
        return "深度解析"
    return "手工模式" if params.get("news_manual_upload") else "快讯"


def _mask(employee):
    match = re.fullmatch(r"(?i)(MK-)?(\d{2})\d+(\d{2})", employee)
    return f"{(match[1] or '').upper()}{match[2]}***{match[3]}" if match else ""


def _index(tasks_root, now, names=None):
    """``names``：工号→名字。有名字就用名字当标记，没有才用工号后两位。"""
    from app.models.const import TASK_STATE_PROCESSING
    from app.services.news_brain import url_key

    by_link = _Index()
    if not tasks_root.is_dir():
        return by_link
    for folder in tasks_root.iterdir():
        try:
            if not folder.is_dir() or folder.is_symlink() or folder.stat().st_mtime < now - _window:
                continue
            status = _read(folder / "news-job-status.json")
            request = _read(folder / "news-job-request.json")
            params = request.get("params", request)
            if not isinstance(params, dict):
                continue
            link = url_key(status.get("news_source_url") or params.get("news_source_url"))
            if not link:
                continue
            employee = (folder / "news-owner").read_text(encoding="utf-8").strip()
            match = re.search(r"([0-9]{2})$", employee)
            if not match:
                continue
            name = names(employee) if names else ""
            label = name or match[1]
            movie = folder / "final-1.mp4"
            if status.get("state") == TASK_STATE_COMPLETE and movie.is_file() and not movie.is_symlink():
                at = movie.stat().st_mtime
                if at < now - _window:
                    continue
                by_link.setdefault(link, []).append((at, label))
                state = "done"
            elif (status.get("state") == TASK_STATE_PROCESSING
                  and not (status.get("cancelled") or status.get("cancel_requested"))):
                at = (folder / "news-job-request.json").stat().st_mtime
                if at < now - _EDITING_WINDOW:
                    continue
                by_link.editing.setdefault(link, []).append((at, label))
                state = "editing"
            else:
                continue                                 # 失败、取消的不算
            by_link.people.setdefault(link, []).append(
                {"at": at, "who": name or _mask(employee), "tail": match[1], "state": state, "kind": _kind(params),
                 "movie": movie if state == "done" else None})
        except (OSError, ValueError):
            continue
    return by_link


def recent(tasks_root, names=None):
    root = Path(tasks_root)
    key = (root, names is not None)
    now = time.time()
    with _lock:
        at, index = _recent.get(key, (0, _Index()))
        if now - at > 15:
            index = _index(root, now, names)
            _recent[key] = (now, index)
        return index


def _tails(edits):
    return list(dict.fromkeys(tail for _, tail in sorted(edits, reverse=True)))[:3]


def link_tails(index, url):
    from app.services.news_brain import url_key

    return _tails(index.get(url_key(url), []))


def editing_tails(index, url):
    """正在剪这条的人（尾号）；已经剪完的人不重复出现在这里。"""
    from app.services.news_brain import url_key

    key = url_key(url)
    done = {tail for _, tail in index.get(key, ())}
    return [tail for tail in _tails(getattr(index, "editing", {}).get(key, [])) if tail not in done]


@lru_cache(maxsize=512)
def _video_seconds(movie, modified_at):
    try:
        result = subprocess.run(["ffprobe", "-v", "error", "-protocol_whitelist", "file",
                                 "-format_whitelist", "mov", "-show_entries", "format=duration",
                                 "-of", "csv=p=0", str(movie)], capture_output=True, timeout=1, check=True)
        return max(1, round(float(result.stdout)))
    except (OSError, subprocess.SubprocessError, ValueError, OverflowError):
        return None


def people(index, keys):
    """详情页的「谁剪过这条」：新的在前，最多 6 个。"""
    found = [entry for key in keys for entry in getattr(index, "people", {}).get(key, [])]
    found.sort(key=lambda entry: entry["at"], reverse=True)
    finished = {entry["who"] for entry in found if entry["state"] == "done"}
    visible = [entry for entry in found if entry["state"] == "done" or entry["who"] not in finished]
    result = []
    for entry in visible[:6]:
        movie, at = entry["movie"], entry["at"]
        row = {key: value for key, value in entry.items() if key != "movie"}
        row["at"] = datetime.fromtimestamp(at, timezone.utc).isoformat()
        if movie is not None:
            row["seconds"] = _video_seconds(movie, at)
        result.append(row)
    return result


def attach_events(db, result, index):
    editing = getattr(index, "editing", {})
    if not index and not editing:
        return
    if isinstance(result, dict) and isinstance(result.get("events"), list):
        rows = result["events"]
    elif isinstance(result, list):
        rows = result
    else:
        rows = [result]
    events = {row["id"]: row for row in rows
              if isinstance(row, dict) and "id" in row and "source_count" in row}
    if not events:
        return
    placeholders = ",".join("?" for _ in events)
    edits, busy, keys = {}, {}, {}
    for table in ("sources", "outputs"):
        for event_id, key in db.execute(
            f"SELECT event_id,url_key FROM {table} WHERE event_id IN ({placeholders})", tuple(events)
        ):
            if key in index:
                edits.setdefault(event_id, []).extend(index[key])
            if key in editing:
                busy.setdefault(event_id, []).extend(editing[key])
            if key in index or key in editing:
                keys.setdefault(event_id, set()).add(key)
    for event_id, entries in edits.items():
        events[event_id]["edited_by_tails"] = _tails(entries)
    for event_id, entries in busy.items():
        done = {tail for _, tail in edits.get(event_id, ())}
        events[event_id]["editing_by_tails"] = [tail for tail in _tails(entries) if tail not in done]
    if rows == [result] and isinstance(result, dict) and result.get("id") in keys:
        result["edited_by"] = people(index, sorted(keys[result["id"]]))      # 只有点进一条话题时才带名单
