"""Fresh character reads with transaction-local SQL deadlines."""
from contextlib import nullcontext
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wakfu_server.wakia_bridge.wakfu_ai.native.native_database import (
    _DeadlineConnection,
)
from wakfu_server.wakia_bridge.wakfu_ai.native.native_deadline import bounded
from wakfu_server.wakia_bridge.wakfu_ai.native.native_store import load_authorities


class AuthorityReadTests(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.raw = Mock()
        self.db = _DeadlineConnection(self.raw)

    def timeouts(self):
        return [
            int(call.args[1][0])
            for call in self.raw.execute.call_args_list
            if call.args[0].startswith("SELECT set_config")
        ]

    def test_fast_reads_share_timeout_and_longer_bursts_tighten_it(self):
        with bounded(10, clock=lambda: self.now):
            for index in range(32):
                self.now = index / 1000
                self.db.execute("SELECT %s", (index,))
            self.assertEqual(len(self.timeouts()), 1)
            self.assertEqual(self.raw.execute.call_count, 33)
            self.assertLessEqual(self.timeouts()[0], 9969)
            self.now = 1.0
            self.db.execute("SELECT 1")
            self.assertEqual(len(self.timeouts()), 2)
            self.assertLessEqual(self.timeouts()[-1], 9000)
            self.now = 9.9995
            self.db.execute("SELECT 2")
            # PostgreSQL interprets 0 as "disable the timeout".
            self.assertEqual(self.timeouts()[-1], 1)
            self.now = 10.0
            with self.assertRaises(TimeoutError):
                self.db.execute("SELECT 3")
            self.raw.execute.assert_called_with("SELECT 2")

    def test_slow_timeout_setup_cannot_admit_an_expired_read(self):
        def delay(*args):
            self.now += 2

        self.raw.execute.side_effect = delay
        with bounded(1, clock=lambda: self.now), self.assertRaises(TimeoutError):
            self.db.execute("SELECT 1")
        self.assertEqual(len(self.timeouts()), 1)
        self.assertEqual(self.raw.execute.call_count, 1)

    def test_new_action_reloads_character_deck_and_transaction_timeout(self):
        self.raw.transaction.side_effect = nullcontext
        store = Mock()
        store.database.pool.connection.side_effect = lambda **kw: nullcontext(self.raw)
        actor = SimpleNamespace(owner_id=9, controlled=True, effective_level=40)
        runtime = SimpleNamespace(fight=SimpleNamespace(actors={7: actor}))
        source = dict(
            id=7,
            account_id=9,
            effective_level=40,
            active_build_index=0,
            builds={0: dict(deck="01")},
            consumable_states=[1],
        )

        def character(account_id, identity, db):
            db.execute("SELECT %s, %s", (account_id, identity))
            return source

        store.character.side_effect = character
        # Keep the fixture independent of the bootstrapped game catalogs.
        catalogs = {
            "wakfu_server.builds": SimpleNamespace(catalog_indices=lambda row: [0]),
            "wakfu_server.spells": SimpleNamespace(default_deck=None),
        }
        with patch.dict(sys.modules, catalogs), bounded(10, clock=lambda: self.now):
            first = load_authorities(runtime, store, {}, viewer_id=7)
            source["builds"][0]["deck"] = "02"
            source["consumable_states"].clear()
            second = load_authorities(runtime, store, {}, viewer_id=7)
            source["account_id"] = 10
            with self.assertRaisesRegex(ValueError, "ownership mismatch"):
                load_authorities(runtime, store, {}, viewer_id=7)
        self.assertEqual(first["characters"][7]["consumable_states"], [1])
        self.assertEqual(second["characters"][7]["consumable_states"], [])
        self.assertEqual(first["decks"][7], b"\x01")
        self.assertEqual(second["decks"][7], b"\x02")
        self.assertEqual(len(self.timeouts()), 3)
        self.assertEqual(store.database.pool.connection.call_count, 3)
        self.assertEqual(
            self.raw.execute.call_args_list[0].args,
            ("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY",),
        )
