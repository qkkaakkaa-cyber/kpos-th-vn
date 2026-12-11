from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import unittest

from app.services.news_auth import SessionReplacedError, StaffStore


class SingleDeviceLoginTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = StaffStore(Path(self.directory.name) / "private" / "staff.sqlite3")
        self.store.configure_admin("mika", "test-admin-password")
        self.employee = self.store.create_staff("mika", "测试编辑")["employee_id"]

    def issue_login(self, employee=None):
        return self.store.create_session(employee or self.employee, "192.0.2.12", 600)

    def test_enabling_preserves_latest_and_other_accounts(self):
        first, latest = self.issue_login(), self.issue_login()
        other = self.store.create_staff("mika", "另一个编辑")["employee_id"]
        other_tokens = self.issue_login(other), self.issue_login(other)

        self.store.set_single_device_login("mika", self.employee, True)

        self.assertIsNone(self.store.resume_session(first))
        with self.assertRaises(SessionReplacedError):
            self.store.resume_session(first, report_replacement=True)
        self.assertTrue(self.store.resume_session(latest)["single_device_login"])
        self.assertTrue(all(self.store.resume_session(token) for token in other_tokens))

    def test_concurrent_sign_ins_leave_a_single_session(self):
        self.store.set_single_device_login("mika", self.employee, True)
        with ThreadPoolExecutor(max_workers=6) as pool:
            tokens = list(pool.map(lambda _: self.issue_login(), range(12)))
        live = [token for token in tokens if self.store.resume_session(token)]
        self.assertEqual(len(live), 1)
        for token in tokens:
            if token != live[0]:
                with self.assertRaises(SessionReplacedError):
                    self.store.resume_session(token, report_replacement=True)

        self.store.end_session(live[0])
        self.assertIsNone(self.store.resume_session(live[0], report_replacement=True))
        self.assertTrue(all(self.store.resume_session(token) is None for token in tokens))

    def test_turning_policy_off_does_not_restore_replaced_sessions(self):
        self.store.set_single_device_login("mika", self.employee, True)
        first, second = self.issue_login(), self.issue_login()
        self.store.set_single_device_login("mika", self.employee, False)
        third = self.issue_login()
        self.assertIsNone(self.store.resume_session(first))
        self.assertTrue(self.store.resume_session(second))
        self.assertTrue(self.store.resume_session(third))
