"""Deadline shared by Thailand's automated draft and work review queues."""

import hashlib
import json
import math
import time

WINDOW_SECONDS = 3 * 60 * 60
EXPIRED_NOTICE = "待审核超过3小时，已自动取消。"


def expired(started_at, *, now=None):
    try:
        started_at = float(started_at)
    except (TypeError, ValueError, OverflowError):
        return False
    return (math.isfinite(started_at) and started_at > 0
            and started_at + WINDOW_SECONDS <= (time.time() if now is None else now))


def review_digest(review):
    return hashlib.sha256(json.dumps(review, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
