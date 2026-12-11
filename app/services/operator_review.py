"""审核账户（操作员）的业务规则。

操作员只能看大家上传的作品；可以审核（通过、退回）、分享、发布；不能上传，不能改片。

这里只有规则，不依赖任何 Web 框架，也不直接读写数据库：
- 作品用 dict 传进来，函数改完后返回，由调用方（例如 mobile_api.py）负责存。
- 真正往平台发内容的事交给 Publisher，由发布层实现（Postiz、官方接口等）。
- 出错一律抛 OperatorError，code 和 App 里的文字表 "err.<code>" 一一对应。

所有权限和状态校验都在这里做，App 上的限制只是提示。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional, Protocol

ROLE_OPERATOR = "operator"

PENDING, APPROVED, PUBLISHED, REJECTED = "pending", "approved", "published", "rejected"

# 片型 -> (最短秒数, 最长秒数, 自查项条数)，取自《视频片型规则》第六节
WORK_TYPES: dict[str, tuple[int, int, int]] = {
    "flash": (30, 60, 5),
    "explain": (0, 60, 6),
    "deep": (100, 180, 8),
}

# 平台通道。mode: auto = 经发布层自动发；manual = 操作员人工发完回来登记。
# X 的 140 秒未核实，上线前确认。
PLATFORMS: dict[str, dict[str, Any]] = {
    "facebook": {"mode": "auto"},
    "youtube": {"mode": "auto"},
    "tiktok": {"mode": "auto"},
    "x": {"mode": "auto", "max_seconds": 140},
    "kpos": {"mode": "auto"},
    "douyin": {"mode": "manual"},
    "kuaishou": {"mode": "manual"},
    "xhs": {"mode": "manual"},
    "channels": {"mode": "manual"},
}

REJECT_REASON_COUNT = 6
LANGUAGES = ("zh", "th", "my")

# 同一个人既是编辑又是审核账户时，能不能审核自己上传的作品。默认不能。
ALLOW_SELF_REVIEW = False


class OperatorError(Exception):
    def __init__(self, code: str, **params: Any) -> None:
        super().__init__(code)
        self.code = code
        self.params = {k: str(v) for k, v in params.items()}

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "params": self.params}


class Publisher(Protocol):
    """发布层。实现方负责真正把成片发到平台，并在之后回写结果。"""

    def submit(self, work: dict, platform: str, caption: str, schedule_at: Optional[datetime]) -> None: ...

    def cancel(self, work: dict, publish: dict) -> None: ...


def require_operator(user: dict) -> None:
    if ROLE_OPERATOR not in (user.get("roles") or []):
        raise OperatorError("forbidden")


def set_language(user: dict, language: str) -> dict:
    """个人中心的界面语言，存在用户资料里。所有角色都能用。"""
    if language not in LANGUAGES:
        raise OperatorError("generic")
    user["language"] = language
    return user


def visible_works(user: dict, works: list[dict]) -> list[dict]:
    """操作员能看到的作品：大家上传的全部作品。"""
    require_operator(user)
    return list(works)


def approve(user: dict, work: dict, checks: list[bool]) -> dict:
    require_operator(user)
    if work["status"] != PENDING:
        raise OperatorError("onlyPendingApprove")
    if not ALLOW_SELF_REVIEW and work.get("uploader_id") is not None and work.get("uploader_id") == user.get("id"):
        raise OperatorError("selfReview")
    expected = WORK_TYPES[work["type"]][2]
    if len(checks) != expected or not all(checks):
        raise OperatorError("checksIncomplete")
    work["status"] = APPROVED
    work["reviewed_by"] = user.get("id")
    return work


def reject(user: dict, work: dict, reasons: list[int], note: str) -> dict:
    require_operator(user)
    if work["status"] != PENDING:
        raise OperatorError("onlyPendingReject")
    note = (note or "").strip()
    reasons = sorted(set(reasons))
    if any(r < 0 or r >= REJECT_REASON_COUNT for r in reasons):
        raise OperatorError("generic")
    if not reasons and not note:
        raise OperatorError("needReason")
    work["status"] = REJECTED
    work["reject_reasons"] = reasons
    work["reject_note"] = note
    work["reviewed_by"] = user.get("id")
    return work


def publish(
    user: dict,
    work: dict,
    platforms: list[str],
    caption: str,
    schedule_at: Optional[datetime],
    *,
    now: datetime,
    publisher: Publisher,
    new_id,
) -> dict:
    """提交发布。全部校验通过后才改数据、才调发布层，不会出现发了一半的情况。"""
    require_operator(user)
    if work["status"] not in (APPROVED, PUBLISHED):
        raise OperatorError("notApproved")
    platforms = list(dict.fromkeys(platforms))
    if not platforms:
        raise OperatorError("needPlatform")
    for pid in platforms:
        cfg = PLATFORMS.get(pid)
        if cfg is None:
            raise OperatorError("generic")
        limit = cfg.get("max_seconds")
        if limit is not None and work["seconds"] > limit:
            raise OperatorError("platTooLong", p=pid, n=limit)
    if schedule_at is not None and schedule_at <= now:
        raise OperatorError("scheduleInPast")

    work["caption"] = caption
    records = [r for r in work.get("publishes", []) if r["platform"] not in platforms]
    for pid in platforms:
        manual = PLATFORMS[pid]["mode"] == "manual"
        if manual:
            state, at = "manual", None
        else:
            state, at = ("scheduled", schedule_at) if schedule_at else ("queued", None)
            publisher.submit(work, pid, caption, schedule_at)
        records.append({"id": new_id(), "platform": pid, "state": state, "at": at, "link": "", "by": user.get("id")})
    work["publishes"] = records
    work["status"] = PUBLISHED
    return work


def _find(work: dict, publish_id: str) -> dict:
    for record in work.get("publishes", []):
        if record["id"] == publish_id:
            return record
    raise OperatorError("generic")


def cancel_publish(user: dict, work: dict, publish_id: str, *, publisher: Publisher) -> dict:
    """只能取消还没发出去的定时发布。"""
    require_operator(user)
    record = _find(work, publish_id)
    if record["state"] != "scheduled":
        raise OperatorError("generic")
    publisher.cancel(work, record)
    work["publishes"] = [r for r in work["publishes"] if r["id"] != publish_id]
    if not work["publishes"]:
        work["status"] = APPROVED
    return work


def retry_publish(user: dict, work: dict, publish_id: str, *, publisher: Publisher) -> dict:
    """只能重发失败的自动发布。"""
    require_operator(user)
    record = _find(work, publish_id)
    if record["state"] != "failed":
        raise OperatorError("generic")
    publisher.submit(work, record["platform"], work.get("caption", ""), None)
    record["state"], record["at"] = "queued", None
    return work


def mark_manual_done(user: dict, work: dict, publish_id: str, link: str, *, now: datetime) -> dict:
    """人工通道：操作员在平台发完后回来登记，必须贴帖子链接。"""
    require_operator(user)
    record = _find(work, publish_id)
    if record["state"] != "manual":
        raise OperatorError("generic")
    link = (link or "").strip()
    if not link.lower().startswith(("http://", "https://")):
        raise OperatorError("badLink")
    record["state"], record["at"], record["link"] = "done", now, link
    return work


def record_result(work: dict, publish_id: str, *, ok: bool, now: datetime, link: str = "") -> dict:
    """发布层回报结果时调用（不是操作员调用）。"""
    record = _find(work, publish_id)
    record["state"] = "done" if ok else "failed"
    record["at"] = now
    if link:
        record["link"] = link
    return work
