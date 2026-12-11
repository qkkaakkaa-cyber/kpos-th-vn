"""Manage the Thai newsroom's Claude trial from the KPOS administrator console."""

from datetime import datetime, timedelta, timezone
from fcntl import flock, LOCK_EX
import json
import logging
import os
from pathlib import Path
import re
import tempfile
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener


MODEL = "claude-haiku-5-5"
TRIAL_DURATION = timedelta(days=30)
TRIAL_DIR = Path("/etc/thais-claude-triage")
logger = logging.getLogger(__name__)


class TrialError(Exception):
    def __init__(self, status, message):
        self.status = status
        super().__init__(message)


class RejectRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _configuration():
    try:
        raw = (TRIAL_DIR / "trial.json").read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    return json.loads(raw)


def status():
    try:
        config = _configuration()
        start = config.get("start")
        starts_at = datetime.fromtimestamp(start, timezone.utc) if type(start) is int else None
        ends_at = starts_at + TRIAL_DURATION if starts_at else None
    except (OSError, ValueError, AttributeError, OverflowError):
        raise TrialError(503, "泰国分拣配置暂时无法读取。") from None
    now = datetime.now(timezone.utc)
    continue_after_trial = config.get("continue_after_trial") is True
    return {
        "model": MODEL,
        "configured": bool(config.get("key")),
        "active": bool(config.get("key") and starts_at and starts_at <= now
                       and (continue_after_trial or now < ends_at)),
        "startsAt": starts_at.isoformat() if starts_at else None,
        "endsAt": ends_at.isoformat() if ends_at else None,
    }


def _verify(key):
    request = Request(
        "https://api.anthropic.com/v1/messages",
        data=json.dumps({
            "model": MODEL, "max_tokens": 16,
            "messages": [{"role": "user", "content": "Reply with OK."}],
        }).encode(),
        headers={"Content-Type": "application/json", "anthropic-version": "2023-06-01", "x-api-key": key},
    )
    try:
        with build_opener(RejectRedirect()).open(request, timeout=15) as response:
            if json.loads(response.read(65536)).get("type") != "message":
                raise TrialError(502, "Claude 未返回有效响应，请稍后重试。")
    except HTTPError as exc:
        if exc.code in {401, 403}:
            raise TrialError(422, "Claude API Key 无效或没有模型权限。") from None
        if exc.code == 400:
            raise TrialError(422, "Claude 拒绝了请求，请检查 API 账号余额和模型权限。") from None
        raise TrialError(502, "Claude 接口暂时不可用，请稍后重试。") from None
    except (URLError, TimeoutError, ValueError, AttributeError):
        raise TrialError(502, "暂时无法验证 Claude API Key，请稍后重试。") from None


def save(value):
    key = value.strip() if isinstance(value, str) else ""
    if not re.fullmatch(r"sk-ant-[A-Za-z0-9_-]{16,256}", key):
        raise TrialError(400, "请输入有效的 Anthropic API Key。")
    _verify(key)
    try:
        with (TRIAL_DIR / ".lock").open("a") as lock:
            flock(lock, LOCK_EX)
            now = int(datetime.now(timezone.utc).timestamp())
            config = _configuration()
            start = config.get("start")
            continue_after_trial = config.get("continue_after_trial") is True
            if (type(start) is not int or start > now
                    or (not continue_after_trial and now >= start + TRIAL_DURATION.total_seconds())):
                start = now
            fd, temporary = tempfile.mkstemp(prefix=".trial-", dir=TRIAL_DIR)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as output:
                    json.dump({"key": key, "start": start,
                               "continue_after_trial": continue_after_trial}, output)
                    output.flush()
                    os.fsync(output.fileno())
                    os.fchmod(output.fileno(), 0o640)
                os.replace(temporary, TRIAL_DIR / "trial.json")
            finally:
                Path(temporary).unlink(missing_ok=True)
    except (OSError, ValueError, AttributeError):
        logger.warning("Could not write Thai Claude trial configuration")
        raise TrialError(503, "泰国分拣配置暂时无法保存。") from None
    return status()
