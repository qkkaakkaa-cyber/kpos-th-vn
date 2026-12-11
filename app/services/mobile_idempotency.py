"""同一次提交只建一个生成任务。

App 在网络断开、切到后台、被系统挂起之后，常常不知道上一次「提交生成」到底有没有成功。
它每次提交都带一个自己生成的 idempotency_key（UUID）；同一个编辑带同一个 key 再来，
这里直接把第一次建的任务还给它，不再建第二个。记录保存 7 天。
"""

import fcntl
from hashlib import sha256
import json
from pathlib import Path
import time
from uuid import UUID

from app.utils import utils

KEEP = 7 * 86400


def normalize(key):
    """没带 key 返回 None（老版本 App）；带了就必须是 UUID。"""
    if key is None or key == "":
        return None
    try:
        return str(UUID(str(key)))
    except ValueError:
        raise ValueError("提交编号无效，请重新提交。")


def _folder():
    return Path(utils.storage_dir("mobile_idempotency", create=True))


def _path(owner, key):
    return _folder() / (sha256(f"{owner}|{key}".encode()).hexdigest() + ".json")


def find(owner, key):
    """这个编辑用这个 key 建过的任务编号；没有就是 None。"""
    if key is None:
        return None
    try:
        saved = json.loads(_path(owner, key).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return saved.get("task_id") if isinstance(saved, dict) else None


def _prune(now):
    for path in _folder().glob("*.json"):
        try:
            if now - path.stat().st_mtime > KEEP:
                path.unlink()
        except OSError:
            continue


def once(owner, key, create, reuse):
    """create() 建任务并返回带 "id" 的结果；同一个 key 第二次来时改调 reuse(task_id)。

    用一把文件锁（提交很快，全体共用一把就够），几个进程同时收到同一个 key 也只建一次。
    """
    if key is None:
        return create()
    target = _path(owner, key)
    with open(_folder() / "submit.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            known = find(owner, key)
            if known:
                return reuse(known)
            result = create()
            target.write_text(json.dumps({"task_id": result["id"], "at": int(time.time())}), encoding="utf-8")
            target.chmod(0o600)
            _prune(time.time())
            return result
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
