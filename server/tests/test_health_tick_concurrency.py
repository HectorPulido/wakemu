"""Regeneration SQL serializes company members without blocking unrelated ones."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
import threading
import unittest
from unittest.mock import patch

from wakfu_server import health_store


class HealthTickConcurrencyTests(unittest.TestCase):
    def test_one_account_waiting_for_postgres_does_not_block_another(self):
        entered = threading.Event()
        release = threading.Event()
        visits = []

        class Store:
            def connection(self):
                return nullcontext(object())

        store = Store()

        def observe(_store, _db, account_id, *_args):
            visits.append(account_id)
            if len(visits) == 1:
                entered.set()
                self.assertTrue(release.wait(3))
            return True

        def tick(account):
            return health_store.tick_company(
                store,
                account,
                "lease",
                account,
                50,
                now_ms=100,
            )

        with patch.object(health_store, "_healthy_company", side_effect=observe):
            with ThreadPoolExecutor(max_workers=3) as pool:
                first = pool.submit(tick, 1)
                same = None
                try:
                    self.assertTrue(entered.wait(1))
                    same = pool.submit(tick, 1)
                    self.assertEqual(pool.submit(tick, 2).result(1), ())
                    self.assertFalse(same.done())
                    self.assertEqual(visits, [1, 2])
                finally:
                    release.set()
                self.assertEqual(first.result(1), ())
                self.assertEqual(same.result(1), ())
                self.assertEqual(visits, [1, 2, 1])
