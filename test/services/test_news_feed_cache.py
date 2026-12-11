from threading import Event

from app.services.news_feed_cache import FeedCache


def test_slow_refresh_does_not_block_readers_or_replace_last_news_on_failure():
    cache = FeedCache(ttl=0, refresh_wait=0.02)
    original = {"latest": [{"url": "old"}]}
    assert cache.get(lambda: original) == original

    started, release = Event(), Event()

    def slow_source():
        started.set()
        assert release.wait(3)
        return {"latest": [], "latest_error": "upstream offline"}

    try:
        assert cache.get(slow_source) == original
        assert started.wait(1)
        pending = cache._pending
        assert cache.get(lambda: None, refresh=True) == original
        assert not pending.done()
    finally:
        release.set()
    assert pending.result(timeout=1) == original
