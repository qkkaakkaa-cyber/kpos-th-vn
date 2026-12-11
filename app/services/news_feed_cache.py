"""Serve a newsroom's last feed while a single background refresh is running."""

from concurrent.futures import Future, TimeoutError
import threading
import time

from loguru import logger


class FeedCache:
    def __init__(self, *, ttl=300, refresh_interval=15, refresh_wait=2):
        self._ttl = ttl
        self._interval = refresh_interval
        self._wait = refresh_wait
        self._lock = threading.Lock()
        self._snapshot = None
        self._updated = float("-inf")
        self._attempted = float("-inf")
        self._pending = None

    def _load(self, loader, pending):
        try:
            data = loader()
            with self._lock:
                # A temporary upstream outage should not erase a working list.
                has_latest = "latest" in data and not data.get("latest_error")
                has_other = any(data.get(key) for key in ("hot", "huaren", "recommended"))
                if self._snapshot is None or has_latest or has_other:
                    self._snapshot = data
                self._updated = time.monotonic()
                data = self._snapshot
            pending.set_result(data)
        except Exception as exc:
            logger.warning("News feed refresh failed ({})", type(exc).__name__)
            pending.set_exception(exc)
        finally:
            with self._lock:
                self._pending = None

    def get(self, loader, *, refresh=False):
        with self._lock:
            now = time.monotonic()
            snapshot = self._snapshot
            if self._pending is None and (
                snapshot is None or now - self._updated >= self._ttl
                or (refresh and now - self._attempted >= self._interval)
            ):
                pending = self._pending = Future()
                self._attempted = now
                threading.Thread(target=self._load, args=(loader, pending),
                                 daemon=True, name="news-feed-refresh").start()
            pending = self._pending
        if snapshot is None:
            return pending.result()
        if refresh and pending is not None:
            try:
                return pending.result(timeout=self._wait)
            except TimeoutError:
                pass
            except Exception:
                # The background loader logged the failure; use the last list.
                pass
        return snapshot
