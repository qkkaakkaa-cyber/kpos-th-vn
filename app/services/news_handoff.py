"""Durable delivery of finished videos to the existing local publishing flow."""

from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import toml

from app.config import config
from app.models import const
from app.utils import utils


class HandoffError(ValueError):
    pass


def _read_json(path):
    try:
        raw = Path(path).read_bytes()
    except FileNotFoundError:
        return {}
    if len(raw) > 4 * 1024 * 1024:
        raise HandoffError("交接记录过大，暂未推送。")
    try:
        value = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        raise HandoffError("交接记录暂时无法读取，请稍后重试。") from exc
    if not isinstance(value, dict):
        raise HandoffError("交接记录格式有误，暂未推送。")
    return value


def _flow_paths():
    # 独立的本地连接文件不受剪辑参数保存影响，已打开的页面也能读取。
    connector = _read_json(Path(config.config_file).parent / "storage" / "local-publisher.json")
    if connector:
        if connector.get("receiver") != "wechat-video-publisher":
            raise HandoffError("本地发布接收器配置有误。")
        value = connector.get("config_path")
    else:
        value = config.app.get("news_editorial_config_path")
        if not value:
            saved = toml.loads(Path(config.config_file).read_text(encoding="utf-8"))
            value = saved.get("app", {}).get("news_editorial_config_path")
    if not value or not Path(value).is_file():
        raise HandoffError("尚未连接本地自动发布流，请检查后台配置。")
    editorial = Path(value).resolve()
    return editorial, editorial.parent / "新闻自动发布状态.json", editorial.parent / "成片交接队列"


def _task_folder(task_id):
    return Path(utils.task_dir(str(UUID(task_id))))


def _metadata(task_id):
    task_id = str(UUID(task_id))
    folder = _task_folder(task_id)
    if folder.is_symlink():
        raise HandoffError("任务目录路径有误，暂未推送。")
    status = _read_json(folder / "news-job-status.json") or _read_json(folder / "recovery-status.json")
    saved = _read_json(folder / "script.json")
    params = saved.get("params") or _read_json(folder / "news-job-request.json")
    if not isinstance(params, dict):
        raise HandoffError("任务参数有误，暂未推送。")
    return {
        "task_id": task_id, "folder": folder, "task": status, "params": params,
        "script": str(saved.get("script") or status.get("script") or params.get("video_script") or "").strip(),
        "source_url": str(params.get("news_source_url") or status.get("news_source_url") or ""),
        "title": str(params.get("video_subject") or status.get("video_subject") or ""),
    }


def _workflow(meta, state_path):
    parts = urlsplit(meta["source_url"])
    match = re.fullmatch(r"/news-(\d+)/?", parts.path)
    if parts.hostname in {"thais.com", "www.thais.com"} and match:
        return _read_json(state_path.parent / "图文同步" / f"news-{match[1]}-workflow.json")
    return {}


def _external_status(meta, state_path):
    state = _read_json(state_path)
    queue = state.get("finished_video_handoff_queue") or {}
    existing = queue.get(meta["task_id"]) if isinstance(queue, dict) else None
    if isinstance(queue, dict) and not existing:
        for row in queue.values():
            if not isinstance(row, dict):
                continue
            same_hash = meta.get("sha256") and row.get("sha256") == meta["sha256"]
            same_source = meta["source_url"] and str(row.get("source_url", "")).rstrip("/") == meta["source_url"].rstrip("/")
            if same_hash or same_source:
                existing = row
                break
    workflow = _workflow(meta, state_path)
    for key in ("forms", "formats"):
        video = (workflow.get(key) or {}).get("video") or {}
        if not isinstance(video, dict):
            continue
        platforms = video.get("platforms") or {}
        same_task = video.get("task_id") == meta["task_id"]
        # A source already submitted on any platform stays in the receiving
        # flow, which resumes only the remaining platforms without reposting.
        submitted = any(isinstance(row, dict) and (
            row.get("do_not_resubmit") or re.search(r"published|submitted|under_review", str(row.get("status", "")))
        ) for row in platforms.values()) if isinstance(platforms, dict) else False
        review = video.get("review") or {}
        if same_task and isinstance(review, dict) and review.get("approved_for_publication") is False:
            return {"task_id": meta["task_id"], "status": "held", "duplicate": True,
                    "message": str(review.get("issue") or "该成片验收未通过，请先修正。"), "review_evidence": review}
        if submitted:
            return {"task_id": meta["task_id"], "status": "submitted", "duplicate": True,
                    "message": "此新闻视频已有平台提交记录；发布流会接续剩余待办，不重复推送。", "platforms": platforms}
        if same_task and str(video.get("status", "")).lower() in {"superseded", "rejected", "blocked", "held"}:
            return {**video, "status": "held", "duplicate": True,
                    "message": video.get("message") or "该版本已被替代或暂停发布，请核对最终成片。"}
    if isinstance(existing, dict) and existing.get("status") not in {"failed", "error"}:
        return {**existing, "task_id": meta["task_id"], "duplicate": True,
                "message": existing.get("message") or "该成片已交给自动发布流，请等待或查看原交接结果。"}
    return None


def _atomic_json(path, value):
    temp = path.with_name("." + path.name + "." + uuid4().hex + ".tmp")
    try:
        with open(temp, "x", encoding="utf-8") as handle:
            os.chmod(temp, 0o600)
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


@contextmanager
def _inbox_lock(inbox):
    inbox.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(inbox / ".handoff.lock", "a") as handle:
        os.chmod(inbox / ".handoff.lock", 0o600)
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def get_handoff_status(task_id):
    try:
        meta = _metadata(task_id)
        _, state_path, inbox = _flow_paths()
        receipt = _read_json(meta["folder"] / "publication-handoff.json")
        meta["sha256"] = receipt.get("sha256", "")
        external = _external_status(meta, state_path)
        if external:
            return external
        digest = receipt.get("sha256", "")
        if re.fullmatch(r"[0-9a-f]{64}", digest):
            return _read_json(inbox / f"{digest}.json") or None
        return None
    except (OSError, ValueError) as exc:
        if isinstance(exc, HandoffError):
            raise
        raise HandoffError("交接状态暂时无法读取，请稍后重试。") from exc


def submit_handoff(task_id, title=None):
    try:
        meta = _metadata(task_id)
        editorial_path, state_path, inbox = _flow_paths()
        editorial = _read_json(editorial_path)
        policy = editorial.get("automatic_finished_video_handoff") or {}
        local_receiver = policy.get("receiver") == "local_publisher"
        if (policy.get("enabled") is not True or
                (not local_receiver and not policy.get("target_thread_id")) or
                (local_receiver and policy.get("target_receiver_id") != "wechat-video-publisher")):
            raise HandoffError("自动发布流尚未启用，暂未推送。")
        publication_title = str(title or meta["title"]).strip()
        if local_receiver and len(publication_title) > 300:
            raise HandoffError("发布文案最多300个字符，请缩短后再推送。")
        if local_receiver and not publication_title.endswith("#" + str(policy.get("caption_hashtag") or "泰国中文社")):
            raise HandoffError("发布文案结尾请保留 #泰国中文社，再点击推送。")
        if meta["task"].get("state") != const.TASK_STATE_COMPLETE:
            raise HandoffError("视频尚未完整生成，不能推送。")
        if (editorial.get("local_test_task_id") == meta["task_id"]
                or any(meta[section].get(key) for section in ("task", "params")
                       for key in ("is_preview", "test_only", "superseded"))):
            raise HandoffError("测试片、预览片或已被替代的版本不能推送。")
        output = meta["folder"] / "final-1.mp4"
        if output.is_symlink() or output.resolve().parent != meta["folder"].resolve() or not output.is_file() or not output.stat().st_size:
            raise HandoffError("正式成片文件不存在或路径有误，暂未推送。")
        if not meta["script"]:
            raise HandoffError("缺少口播稿，暂未推送。")
        digest = sha256()
        with output.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        digest = digest.hexdigest()
        meta["sha256"] = digest
        with _inbox_lock(inbox):
            external = _external_status(meta, state_path)
            if external:
                return external
            path = inbox / f"{digest}.json"
            request = _read_json(path)
            duplicate = bool(request)
            if not request:
                request = {
                    "schema_version": 1, "handoff_id": digest, "task_id": meta["task_id"],
                    "status": "queued_for_review", "message": "已加入自动发布流，等待作品验收及上传。",
                    "requested_at_utc": datetime.now(timezone.utc).isoformat(),
                    "request_origin": "local_webui_user_button", "manual_handoff": True,
                    "receiver": policy.get("receiver", "codex_thread"),
                    "target_receiver_id": policy.get("target_receiver_id"),
                    "target_thread_id": policy.get("target_thread_id"),
                    "output_path": str(output.resolve()), "output_size": output.stat().st_size,
                    "sha256": digest, "title": publication_title[:300],
                    "source_url": meta["source_url"],
                    "source_and_version": {"source_url": meta["source_url"], "version": digest,
                                           "review_id": meta["params"].get("news_review_id")},
                    "script": meta["script"],
                    "review_evidence": {"status": "required", "approved_for_publication": False,
                                        "task_directory": str(meta["folder"].resolve())},
                    "platforms": {}, "do_not_rerender": True,
                }
                _atomic_json(path, request)
            elif request.get("status") in {"failed", "error"}:
                request.update(status="retry_requested", message="已请求发布流接续失败待办；已提交的平台不会重发。",
                               retry_requested_at_utc=datetime.now(timezone.utc).isoformat())
                _atomic_json(path, request)
            _atomic_json(meta["folder"] / "publication-handoff.json",
                         {"sha256": digest, "task_id": meta["task_id"], "handoff_id": digest})
            return {**request, "duplicate": duplicate}
    except (OSError, ValueError) as exc:
        if isinstance(exc, HandoffError):
            raise
        raise HandoffError("推送未完成，请稍后重试；已有交接不会重复创建。") from exc
