"""Optional Thai deep narration writer. Research stays on its existing provider."""

import os
from pathlib import Path
from time import monotonic
from typing import Any

import requests
from loguru import logger

MODEL = "claude-sonnet-5-5"
KEY_FILE = Path("/etc/kpos-video/claude-deep-writer.key")


def enabled():
    return os.environ.get("KPOS_WORKSPACE", "").strip().lower() == "th" and KEY_FILE.is_file()


def _valid(plan):
    return (
        isinstance(plan, dict)
        and isinstance(plan.get("segments"), list)
        and bool(plan["segments"])
        and all(isinstance(s, dict) and isinstance(s.get("text"), str) and s["text"].strip()
                for s in plan["segments"])
    )


def request_text(prompt, *, effort="medium", timeout=100):
    """Return Claude's completed output, or None if no usable response arrived."""
    if not enabled():
        return None
    start = monotonic()
    try:
        key = KEY_FILE.read_text(encoding="utf-8").strip()
        if not key:
            raise ValueError("missing credential")
        response = requests.post(
            "https://api.anthropic.com/v1/messages",
            headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
            json={
                "model": MODEL,
                "max_tokens": 8192,
                "thinking": {"type": "adaptive", "display": "omitted"},
                "output_config": {"effort": effort if effort in {"low", "medium", "high"} else "medium"},
                "messages": [{"role": "user", "content": prompt}],
            },
            timeout=(min(8, timeout), min(100, timeout)),
            allow_redirects=False,
        )
        if response.status_code != 200:
            logger.warning("deep_claude_writer model={} http={} elapsed_ms={} fallback=true",
                           MODEL, response.status_code, round((monotonic() - start) * 1000))
            return None
        data = response.json()
        usage = data.get("usage") or {}
        reason = data.get("stop_reason")
        draft = None
        if reason == "end_turn":
            draft = "".join(b["text"] for b in data.get("content", []) if b.get("type") == "text").strip() or None
        logger.info(
            "claude_news_writer model={} stop_reason={} input_tokens={} output_tokens={} elapsed_ms={}",
            MODEL, reason, usage.get("input_tokens"), usage.get("output_tokens"),
            round((monotonic() - start) * 1000),
        )
        return draft
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        logger.warning("deep_claude_writer model={} error={} elapsed_ms={} fallback=true",
                       MODEL, type(exc).__name__, round((monotonic() - start) * 1000))
        return None


def claude_plan(prompt, parse) -> Any:
    response = request_text(prompt)
    if not response:
        return None
    try:
        plan = parse(response)
    except (ValueError, TypeError):
        return None
    return plan if _valid(plan) else None
