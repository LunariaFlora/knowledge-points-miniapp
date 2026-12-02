from __future__ import annotations

import json
import os
import secrets
import sys
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["ENABLE_DEV_ENDPOINTS"] = "1"
os.environ.setdefault("LOCAL_ADMIN_PASSWORD", f"test-admin-{secrets.token_urlsafe(24)}")
os.environ.setdefault("LOCAL_VERIFIER_PASSWORD", f"test-verifier-{secrets.token_urlsafe(24)}")
ADMIN_PASSWORD = os.environ["LOCAL_ADMIN_PASSWORD"]

from app.server import LOGIN_GUARD, AppHandler, LoginGuard, ThreadingHTTPServer, initialize_database  # noqa: E402


class LoginGuardUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        self.guard = LoginGuard(pair_limit=3, ip_limit=5, window_seconds=60, lock_seconds=120)

    def test_pair_locks_after_limit_and_unlocks_after_lock_time(self) -> None:
        for second in range(2):
            self.assertFalse(self.guard.record_failure("admin", "1.1.1.1", now=second))
        self.assertTrue(self.guard.record_failure("admin", "1.1.1.1", now=2))
        self.assertEqual(self.guard.retry_after("admin", "1.1.1.1", now=3), 119)
        self.assertEqual(self.guard.retry_after("admin", "1.1.1.1", now=122), 0)

    def test_old_failures_leave_the_window(self) -> None:
        self.guard.record_failure("admin", "1.1.1.1", now=0)
        self.guard.record_failure("admin", "1.1.1.1", now=1)
        self.assertFalse(self.guard.record_failure("admin", "1.1.1.1", now=100))
        self.assertEqual(self.guard.retry_after("admin", "1.1.1.1", now=100), 0)

    def test_other_ip_is_not_locked_out_of_the_same_account(self) -> None:
        for second in range(3):
            self.guard.record_failure("admin", "1.1.1.1", now=second)
        self.assertGreater(self.guard.retry_after("admin", "1.1.1.1", now=3), 0)
        self.assertEqual(self.guard.retry_after("admin", "2.2.2.2", now=3), 0)

    def test_one_ip_spraying_many_accounts_is_locked(self) -> None:
        for index in range(5):
            self.guard.record_failure(f"user{index}", "1.1.1.1", now=index)
        self.assertGreater(self.guard.retry_after("someone-else", "1.1.1.1", now=5), 0)

    def test_success_clears_the_pair_counter(self) -> None:
        self.guard.record_failure("admin", "1.1.1.1", now=0)
        self.guard.record_failure("admin", "1.1.1.1", now=1)
        self.guard.record_success("admin", "1.1.1.1")
        self.assertFalse(self.guard.record_failure("admin", "1.1.1.1", now=2))

    def test_account_names_are_case_insensitive(self) -> None:
        for second, name in enumerate(["Admin", "ADMIN", "admin"]):
            self.guard.record_failure(name, "1.1.1.1", now=second)
        self.assertGreater(self.guard.retry_after("aDmIn", "1.1.1.1", now=3), 0)


class LoginGuardHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        initialize_database(reset=True)
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), AppHandler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)
        LOGIN_GUARD.reset()

    def setUp(self) -> None:
        LOGIN_GUARD.reset()

    def login(self, password: str, forwarded_for: str | None = None) -> tuple[int, dict]:
        headers = {"Content-Type": "application/json"}
        if forwarded_for:
            headers["X-Forwarded-For"] = forwarded_for
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/admin/login",
            data=json.dumps({"username": "admin", "password": password}).encode(),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def test_correct_password_is_refused_while_locked(self) -> None:
        for _ in range(5):
            self.assertEqual(self.login("wrong-password", "203.0.113.7")[0], 401)
        status, body = self.login(ADMIN_PASSWORD, "203.0.113.7")
        self.assertEqual(status, 429)
        self.assertEqual(body["code"], "LOGIN_LOCKED")

    def test_lock_does_not_spread_to_another_client(self) -> None:
        for _ in range(5):
            self.login("wrong-password", "203.0.113.7")
        status, body = self.login(ADMIN_PASSWORD, "198.51.100.9")
        self.assertEqual(status, 200)
        self.assertIn("token", body)

    def test_client_cannot_dodge_the_lock_by_prepending_fake_addresses(self) -> None:
        for index in range(5):
            self.login("wrong-password", f"10.0.0.{index}, 203.0.113.7")
        self.assertEqual(self.login(ADMIN_PASSWORD, "10.9.9.9, 203.0.113.7")[0], 429)

    def test_successful_login_still_works_after_a_few_mistakes(self) -> None:
        for _ in range(3):
            self.login("wrong-password", "203.0.113.7")
        self.assertEqual(self.login(ADMIN_PASSWORD, "203.0.113.7")[0], 200)


if __name__ == "__main__":
    unittest.main()
