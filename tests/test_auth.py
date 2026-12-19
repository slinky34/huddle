import os
import tempfile
import unittest

os.environ.setdefault("HUDDLE_DATA", tempfile.mkdtemp())

from huddle import auth  # noqa: E402


class AuthTests(unittest.TestCase):
    def setUp(self):
        auth._fails.clear()

    def test_password_round_trip(self):
        h = auth.hash_password("correct horse")
        self.assertTrue(auth.check_password("correct horse", h))
        self.assertFalse(auth.check_password("wrong", h))
        self.assertFalse(auth.check_password("anything", None))

    def test_safe_next(self):
        self.assertEqual(auth.safe_next("/league/3"), "/league/3")
        for bad in ("//evil.example", "/\\evil.example", "https://evil.example", "evil"):
            self.assertEqual(auth.safe_next(bad), "/")

    def test_throttle_by_username_and_ip(self):
        for _ in range(auth.MAX_FAILS):
            self.assertFalse(auth.login_blocked("Bob", "1.2.3.4"))
            auth.record_failure("bob", "1.2.3.4")
        self.assertTrue(auth.login_blocked("BOB", "5.6.7.8"))   # same user, other address
        self.assertTrue(auth.login_blocked("alice", "1.2.3.4"))  # same address, other user
        self.assertFalse(auth.login_blocked("alice", "5.6.7.8"))
        auth.clear_failures("bob")
        self.assertFalse(auth.login_blocked("bob", "5.6.7.8"))


if __name__ == "__main__":
    unittest.main()
