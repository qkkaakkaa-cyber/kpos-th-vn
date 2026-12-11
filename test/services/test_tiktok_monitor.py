"""No paid/network calls. Verify real creator embed shape and durable queue edges."""
from contextlib import ExitStack
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from app.services import tiktok_monitor as m


HANDLE = "armymilitaryforce"


def video(seconds=0, n=1):
    stamp = int(time.time()) + seconds
    vid = str((stamp << 32) + n)
    return {"id": vid, "handle": HANDLE, "published": stamp,
            "url": m.profile_url(HANDLE) + "/video/" + vid,
            "description": "泰国新闻", "play_url": "https://v31.tiktokcdn.com/video/example"}


def embed(videos, **user):
    data = {"source": {"data": {"/embed/@" + HANDLE: {"isReady": True,
        "userInfo": {"code": 200, "uniqueId": HANDLE, "privateAccount": False, **user},
        "videoList": [{"id": v["id"], "desc": v["description"], "authorUniqueId": v["handle"],
                       "playAddr": v["play_url"]} for v in videos]}}}}
    return '<script id="__FRONTITY_CONNECT_STATE__" type="application/json">' + json.dumps(data) + '</script>'


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = m.Store(self.temp.name)
        self.store.register(m.profile_url(HANDLE) + '?_r=1&_t=tracking')
        self.saved = []

    def tearDown(self):
        self.temp.cleanup()

    def save(self, v, folder):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'media.mp4').write_bytes(b'valid fixture' * 100)
        self.saved.append(v['id'])
        return {'bytes': (folder / 'media.mp4').stat().st_size, 'duration': 29.5, 'has_audio': True}

    def poll(self, rows, now=None, save=None):
        with self.store.db() as db:
            db.execute('UPDATE sources SET next_poll=0')
        return self.store.poll(fetch=lambda h: rows, save=save or self.save, now=now)

    def test_profile_normalization(self):
        self.assertEqual(m.account('https://www.tiktok.com/@ArmyMilitaryForce?_r=1'), HANDLE)
        for url in ['http://www.tiktok.com/@x', 'https://tiktok.com.evil/@x',
                    'https://user@www.tiktok.com/@x', 'https://www.tiktok.com:443/@x',
                    'https://www.tiktok.com/@x/video/123', 'https://127.0.0.1/@x']:
            with self.assertRaises(ValueError): m.account(url)

    def test_parse_author_and_pinned_order(self):
        old, new = video(-86400 * 30), video()
        other = {**video(-1), 'handle': 'other'}
        rows = m.parse_profile(embed([old, other, new]), HANDLE)
        self.assertEqual([r['id'] for r in rows], [new['id'], old['id']])

    def test_reject_challenge_wrong_author_private(self):
        for html in ['<html>captcha</html>', embed([video()], uniqueId='wrong'), embed([video()], privateAccount=True)]:
            with self.assertRaises(m.MonitorError): m.parse_profile(html, HANDLE)

    def test_cdn_redirect_allowlist(self):
        self.assertTrue(m._allowed('https://v31.tiktokcdn.com/a', True))
        self.assertTrue(m._allowed('https://vx-bdp.tiktokv.com/video/tos/example', True))
        for url in ['http://v31.tiktokcdn.com/a', 'https://tiktokcdn.com.evil/a',
                    'https://vx-bdp.tiktokv.com/other', 'https://other.tiktokv.com/video/tos/example',
                    'https://v31.tiktokcdn.com:443/a', 'https://127.0.0.1/a',
                    'https://v31.tiktokcdn.com@127.0.0.1/a']:
            self.assertFalse(m._allowed(url, True))

    def test_screened_account_starts_after_registration_and_ignores_photo_posts(self):
        handle = m.SCREENED_SOURCE
        self.store.register(m.profile_url(handle))
        with self.store.db() as db:
            db.execute("UPDATE sources SET enabled=0 WHERE handle=?", (HANDLE,))
            db.execute("UPDATE sources SET started=? WHERE handle=?", (int(time.time()), handle))
        def post(delay, index, **fields):
            proto = video(delay, index)
            return {**proto, "handle": handle, "url": m.profile_url(handle) + "/video/" + proto["id"], **fields}
        old = post(-10, 1)
        new = post(0, 2, width=1024, height=576)
        photo = post(0, 3, width=0, height=0, play_url="")
        self.poll([new, photo, old])
        self.assertEqual(self.saved, [new["id"]])
        self.assertEqual([item["id"] for item in self.store.status()["items"]], [new["id"]])

    def test_first_latest_only_persist_and_no_redownload(self):
        old, latest = video(-300000), video()
        self.poll([latest, old])
        restarted = m.Store(self.temp.name)
        with restarted.db() as db: db.execute('UPDATE sources SET next_poll=0')
        restarted.poll(fetch=lambda h: [old, latest], save=self.save)
        self.assertEqual(self.saved, [latest['id']])
        self.assertEqual(restarted.status()['items'][0]['state'], 'ready')

    def test_thairath_only_downloads_new_portrait_or_unmeasured_posts(self):
        handle = m.ONSITE_SOURCE
        store = m.Store(Path(self.temp.name) / 'thairath')
        store.register(m.profile_url(handle))
        rows = []
        for n, offset, shape in ((1, -60, (9, 16)), (2, 2, (16, 9)),
                                 (3, 3, (9, 16)), (4, 4, (None, None))):
            entry = video(offset, n)
            entry.update(handle=handle, url=f"{m.profile_url(handle)}/video/{entry['id']}",
                         width=shape[0], height=shape[1])
            rows.append(entry)
        store.poll(fetch=lambda _: rows, save=self.save)
        self.assertCountEqual(self.saved, [row['id'] for row in rows[2:]])

    def test_next_video_auto_downloads_but_newly_visible_old_pin_does_not(self):
        first, second, oldpin = video(-5), video(1), video(-86400 * 30)
        self.poll([first])
        self.poll([second, oldpin, first])
        self.assertEqual(self.saved, [first['id'], second['id']])

    def test_failed_listing_does_not_erase_baseline(self):
        first = video();self.poll([first])
        with self.store.db() as db: db.execute('UPDATE sources SET next_poll=0')
        def failed(h): raise m.MonitorError('challenge')
        self.store.poll(fetch=failed, save=self.save)
        state = self.store.status()
        self.assertTrue(state['sources'][0]['error'])
        self.assertEqual(state['items'][0]['id'], first['id'])

    def test_retry_is_bounded_and_error_redacted(self):
        v = video();count = []
        def fail(v, f): count.append(1);raise RuntimeError('private-provider-url-and-secret')
        now = time.time()
        for i in range(5): self.poll([v], now=now + i * 4000, save=fail)
        self.assertEqual(len(count), 3)
        self.assertNotIn('private-provider', json.dumps(self.store.status()))

    def test_no_overlap_alert(self):
        self.poll([video(-10)])
        self.poll([video(1)])
        self.assertTrue(self.store.status()['sources'][0]['warning'])

    def test_worker_lock_prevents_second_run(self):
        with (self.store.root / 'worker.lock').open('a') as lock:
            m.fcntl.flock(lock, m.fcntl.LOCK_EX | m.fcntl.LOCK_NB)
            self.assertTrue(self.store.poll(fetch=lambda h: self.fail('must not fetch'))['busy'])

    def test_expiry_removes_file_not_identity(self):
        v = video();self.poll([v]);self.store.cleanup(time.time() + m.KEEP + 1)
        self.assertFalse(self.store.file(v['id']).exists())
        self.poll([v]);self.assertEqual(self.saved, [v['id']])
        self.assertEqual(self.store.status()['items'][0]['state'], 'expired')

    def test_quota_holds_instead_of_unbounded_download(self):
        with patch.object(m, 'QUOTA', 10): self.poll([video()])
        self.assertFalse(self.saved)
        self.assertTrue(self.store.status()['sources'][0]['warning'])

    def test_new_video_burst_downloads_at_most_three_per_run(self):
        first = video(-5);self.poll([first])
        batch = [video(n, n + 1) for n in range(1, 8)]
        self.poll(sorted(batch, key=lambda x: int(x['id']), reverse=True) + [first])
        self.assertEqual(len(self.saved), 4)
        self.assertEqual(sum(r['state'] == 'queued' for r in self.store.status()['items']), 4)

    def test_restart_receipt_reused_without_network(self):
        v = video();self.poll([v])
        with self.store.db() as db: db.execute("UPDATE items SET state='running'")
        self.poll([v], save=lambda *a: self.fail('must reuse receipt'))
        self.assertEqual(self.saved, [v['id']])
        self.assertEqual(self.store.status()['items'][0]['state'], 'ready')

    def test_pause_stops_fetching(self):
        with self.store.db() as db: db.execute('UPDATE sources SET enabled=0')
        self.store.poll(fetch=lambda h: self.fail('paused source fetched'))

    def test_military_refreshes_after_thirty_minutes_only(self):
        self.store.register(m.profile_url('other'))
        now = time.time()
        self.store.poll(fetch=lambda _: [], now=now)
        with self.store.db() as db:
            due = {r['handle']: r['next_poll'] for r in db.execute('SELECT * FROM sources')}
        self.assertEqual(due, {HANDLE: now + 1800, 'other': now + 300})
        visited = []
        self.store.poll(fetch=lambda h: visited.append(h) or [], now=now + 1799)
        self.assertEqual(visited, ['other'])
        self.store.poll(fetch=lambda h: visited.append(h) or [], now=now + 1800)
        self.assertEqual(visited, ['other', HANDLE])

    def test_ready_download_reused_by_kpos(self):
        v = video();self.poll([v])
        output = self.store.root / 'output';output.mkdir()
        with patch.object(m.paths, 'runtime_root', return_value=self.store.root.parent), \
             patch.object(m, 'Store', return_value=self.store):
            info = m.reuse(v['url'], output)
        self.assertTrue(info['cached']);self.assertEqual(info['duration'], 29.5)
        self.assertEqual(Path(info['file']).read_bytes(), self.store.file(v['id']).read_bytes())


if __name__ == '__main__': unittest.main()
