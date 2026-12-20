"""Dungeon encounter lock retries stop before any durable creation can replay."""

from contextlib import contextmanager
from unittest import TestCase
from unittest.mock import Mock, patch

from psycopg.errors import LockNotAvailable

from wakfu_server import dungeon_entry_paths as entry


class DungeonFightPreflightTests(TestCase):
    def setUp(self):
        self.open = False
        self.attempts = 0
        self.rollbacks = 0
        self.inserts = []
        self.sessions = []
        self.on_created = Mock()
        self.store = Mock(connection=self.connection)
        self.enterContext(patch.object(entry.time, "sleep", self.pause))
        self.delays = []
        self.enterContext(
            patch(
                "wakfu_server.fight_store._health_baseline",
                return_value=(10, 10, 0, False),
            )
        )
        self.enter_participant = self.enterContext(
            patch("wakfu_server.combat_consumable_lifecycle.enter_participant")
        )

    @contextmanager
    def connection(self):
        self.assertFalse(self.open)
        self.open = True
        self.attempts += 1
        try:
            yield self
        except BaseException:
            self.rollbacks += 1
            raise
        finally:
            self.open = False

    def pause(self, delay):
        self.assertFalse(self.open)
        self.assertEqual(self.rollbacks, self.attempts)
        self.assertEqual(self.inserts, [])
        self.delays.append(delay)

    def execute(self, statement, values=()):
        result = Mock()
        if "FROM sessions" in statement:
            self.assertTrue(statement.endswith(" FOR UPDATE NOWAIT"))
            self.assertEqual(values[:2], (7, "lease"))
            row = self.sessions.pop(0)
            if isinstance(row, Exception):
                raise row
            result.fetchone.return_value = row
        elif statement.startswith("INSERT"):
            self.inserts.append(statement.split()[2].split("(")[0])
            result.fetchone.return_value = {"id": 42}
        elif "FROM characters" in statement:
            result.fetchone.return_value = {"id": 18}
        return result

    def create(self):
        return entry.create_fight_identity(
            self.store,
            7,
            "lease",
            18,
            team=1,
            on_created=self.on_created,
            before_owner_lock=lambda db: entry.prelock_combat_owner_nowait(
                db, 7, "lease", 18, self.attempts
            ),
        )

    def test_busy_session_releases_transaction_and_creates_exactly_once(self):
        self.sessions = [LockNotAvailable(), LockNotAvailable(), {"character_id": 18}]
        self.assertEqual(self.create(), 42)
        self.assertEqual(self.delays, [0.020, 0.050])
        self.assertEqual(self.attempts, 3)
        self.assertEqual(self.inserts, ["combat_fights", "combat_fight_participants"])
        self.store.lock_character.assert_called_once_with(self, 7, "lease", 18)
        self.enter_participant.assert_called_once()
        self.on_created.assert_called_once_with(self, 42)

    def test_sustained_contention_is_bounded_and_keeps_original_reason(self):
        self.sessions = [LockNotAvailable() for _ in range(3)]
        with self.assertRaisesRegex(
            entry.DungeonOwnerBusy, "Dungeon participant is busy"
        ) as caught:
            self.create()
        self.assertIsInstance(caught.exception.__cause__, LockNotAvailable)
        self.assertEqual(self.attempts, 3)
        self.assertEqual(self.rollbacks, 3)
        self.assertEqual(self.delays, [0.020, 0.050])
        self.assertEqual(self.inserts, [])

    def test_session_changed_after_contention_stops_immediately(self):
        self.sessions = [LockNotAvailable(), {"character_id": 99}]
        with self.assertRaisesRegex(ValueError, "session is stale"):
            self.create()
        self.assertEqual(self.attempts, 2)
        self.assertEqual(self.delays, [0.020])
        self.assertEqual(self.inserts, [])

    def test_busy_callback_after_writes_never_replays(self):
        self.sessions = [{"character_id": 18}]
        self.on_created.side_effect = entry.DungeonOwnerBusy("later operation")
        with self.assertRaisesRegex(entry.DungeonOwnerBusy, "later operation"):
            self.create()
        self.assertEqual(self.attempts, 1)
        self.assertEqual(self.delays, [])
        self.assertEqual(self.inserts, ["combat_fights", "combat_fight_participants"])
        self.enter_participant.assert_called_once()
        self.on_created.assert_called_once_with(self, 42)
