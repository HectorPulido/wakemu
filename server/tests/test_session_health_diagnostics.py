"""Session failure classification uses the same ownership observation as renewal."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import unittest
from wakfu_server.store import Store


class SessionHealthTests(unittest.TestCase):
    def health(
        self, current, expires_delta, renewed=False, renew=True, include_national=False
    ):
        now = datetime(2026, 10, 8, tzinfo=timezone.utc)
        row = dict(
            generation=current,
            expires_at=None
            if current is None
            else now + timedelta(seconds=expires_delta),
            checked_at=None if current is None else now,
            db_now=now,
            renewed_until=now + timedelta(seconds=300) if renewed else None,
            character_id=13,
            revision=2,
            nation_id=30,
        )

        class Database:
            def execute(inner, sql, params):
                if renew:
                    self.assertIn("FOR UPDATE", sql)
                    self.assertIn("o.expires_at>o.checked_at", sql)
                    self.assertIn("o.generation=%s", sql)
                else:
                    self.assertNotIn("FOR UPDATE", sql)
                    self.assertNotIn("UPDATE sessions", sql)
                    self.assertEqual(params, (1,))
                    self.assertEqual(
                        "character_national_authority" in sql, include_national
                    )
                return inner

            def fetchone(inner):
                return row

        @contextmanager
        def connection():
            yield Database()

        store = Store.__new__(Store)
        store.connection = connection
        store.now = lambda ttl=0: now + timedelta(seconds=ttl)
        return store.session_health(
            1, "expected-generation", renew=renew, include_national=include_national
        )

    def test_missing(self):
        self.assertEqual(self.health(None, 0)["reason"], "missing")

    def test_replaced_not_expired(self):
        result = self.health("replacement", -1)
        self.assertEqual(result["reason"], "replaced")
        self.assertNotIn("replacement", str(result))
        self.assertNotIn("expected-generation", str(result))

    def test_expired_never_renewed(self):
        self.assertEqual(self.health("expected-generation", 0)["reason"], "expired")

    def test_renewal_failure(self):
        self.assertEqual(
            self.health("expected-generation", 20)["reason"], "renewal_failed"
        )

    def test_valid_renewal(self):
        self.assertTrue(self.health("expected-generation", 20, renewed=True)["valid"])

    def test_valid_observation_without_renewal(self):
        self.assertTrue(self.health("expected-generation", 20, renew=False)["valid"])

    def test_national_observation_is_returned_only_for_valid_lease(self):
        self.assertEqual(
            self.health("expected-generation", 20, renew=False, include_national=True)[
                "national_observation"
            ],
            (13, 2, 30),
        )
        self.assertNotIn(
            "national_observation",
            self.health("replacement", 20, renew=False, include_national=True),
        )
