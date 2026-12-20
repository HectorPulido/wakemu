"""Vacant scopes only settle overdue work, never run player gameplay."""

from contextlib import nullcontext
from datetime import datetime, timezone
import unittest
from unittest.mock import Mock, patch

from psycopg.pq import TransactionStatus
from wakfu_server.objectives import (
    environmental_evaluation,
    environmental_presence,
    environmental_resource_population as resources,
)
from wakfu_server.objectives.environmental_expiry import DeferredExpiry


class DeferredExpiryTests(unittest.TestCase):
    def setUp(self):
        self.poller = DeferredExpiry()
        self.event = dict(instance_id=41, map_id=527, world_instance_id=3)
        self.world = Mock()
        self.world.scope_presence.return_value = None
        self.world.scope_barrier.return_value = nullcontext()
        self.world.registered_scope_snapshot.return_value = []
        self.enterContext(patch.object(environmental_presence, "_world", self.world))
        self.db = Mock()
        self.db.info.transaction_status = TransactionStatus.INTRANS
        self.store = Mock()
        self.store.now.return_value = datetime.fromtimestamp(10, timezone.utc)
        self.store.connection.return_value = nullcontext(self.db)
        self.candidate = self.event
        self.busy = False
        self.fight = False
        self.due = True
        self.resource = None
        self.db.execute.side_effect = self.query

    def query(self, sql, args=()):
        self.assertEqual(sql.count("%s"), len(args))
        result = Mock()
        result.fetchall.return_value = []
        if "UNION ALL" in sql:
            result.fetchone.return_value = self.candidate
        elif " AS acquired" in sql:
            result.fetchone.return_value = dict(acquired=not self.busy)
        elif " AS held" in sql:
            result.fetchone.return_value = dict(held=True)
        elif "g.status='fighting'" in sql:
            result.fetchone.return_value = {} if self.fight else None
        elif sql.startswith("UPDATE environmental_event_instances"):
            self.assertIn("deadline_ms<=%s AND instance_id=%s", sql)
            self.assertEqual(args, (527, 3, 10000, 41))
            if self.due:
                result.fetchall.return_value = [
                    dict(self.event, revision=4, profile_key="ranked", version=1)
                ]
        elif sql.startswith("SELECT * FROM environmental_runtime_profiles"):
            result.fetchone.return_value = dict(sealed=True, mode="competitive")
        elif sql.startswith("SELECT * FROM environmental_participants"):
            result.fetchall.return_value = [dict(character_id=2, account_id=5)]
        elif sql.startswith("SELECT o.* FROM environmental_owned_groups"):
            # A fight can still be found under the physical group lock.
            result.fetchall.return_value = [dict(group_id=13, instance_id=41)]
        elif sql.startswith("SELECT * FROM combat_groups"):
            result.fetchone.return_value = dict(status="fighting")
        elif sql.startswith("SELECT c.*") and self.resource is not None:
            result.fetchall.return_value = [
                dict(instance_id=41, entity_kind="resource", entity_id=7)
            ]
        elif sql.startswith("SELECT retired_at_ms"):
            result.fetchone.return_value = dict(retired_at_ms=None)
        elif sql.startswith("SELECT * FROM environmental_owned_resources"):
            result.fetchone.return_value = dict(
                self.event,
                retired_at_ms=None,
                x=4,
                y=2,
                z=0,
                reference=101,
                native_step=2,
                creation_time=110,
            )
        elif sql.startswith("SELECT state FROM environmental_event_instances"):
            result.fetchone.return_value = dict(state="expired")
        elif sql.startswith("SELECT * FROM planted_resources"):
            result.fetchone.return_value = self.resource
        return result

    def statements(self, prefix):
        return [
            call.args[1]
            for call in self.db.execute.call_args_list
            if call.args[0].startswith(prefix)
        ]

    def test_settles_once_under_scope_lock_with_capped_retirement_and_no_claim(self):
        with patch.object(
            environmental_evaluation,
            "competition_finish",
            return_value=dict(self.event, state="completed", revision=4),
        ) as finish:
            self.poller.poll(self.store, self.world)
            finish.assert_called_once()
            self.assertEqual(finish.call_args.args[-1], 10000)
            self.assertEqual(
                self.statements("INSERT INTO environmental_cleanup_outbox"),
                [(10000, 41)],
            )
            self.assertEqual(
                self.statements("INSERT INTO environmental_publication_outbox"),
                [("environmental:41:2:expired:4", 41, 2, 5, "expired", 4, 10000)],
            )
            self.assertEqual(
                self.statements("WITH pending AS"), [(527, 3, 41, 128, 10000)]
            )
            self.assertEqual(self.statements("SELECT c.*"), [(527, 3, 41, 16)])
            self.assertEqual(self.statements("SELECT o.*"), [(527, 3, 41, 16)])
            self.assertFalse(self.statements("DELETE FROM combat_groups"))
            self.assertFalse(
                self.statements("UPDATE environmental_reward_entitlements")
            )
            self.assertFalse(self.statements("INSERT INTO environmental_participants"))
            self.due = False
            self.candidate = None
            self.poller.poll(self.store, self.world)
            self.assertEqual(self.poller.after, 0)
            self.candidate = self.event
            self.poller.next_scan = 0
            self.poller.poll(self.store, self.world)
            finish.assert_called_once()
            self.assertEqual(len(self.statements("WITH pending AS")), 2)

    def test_occupied_loading_busy_and_fighting_scopes_defer_without_writes(self):
        self.world.scope_presence.return_value = 1
        self.poller.poll(self.store, self.world)
        self.world.scope_barrier.assert_not_called()
        self.world.scope_presence.return_value = None
        self.world.registered_scope_snapshot.return_value = [dict(id=1)]
        self.poller.poll(self.store, self.world)
        self.world.registered_scope_snapshot.return_value = []
        self.busy = True
        self.poller.poll(self.store, self.world)
        self.busy = False
        self.fight = True
        self.poller.poll(self.store, self.world)
        self.assertFalse(
            self.statements(("UPDATE", "INSERT", "DELETE", "WITH pending"))
        )
        self.assertEqual(self.poller.after, 41)

    def test_idle_cooldown_and_normal_vacant_guards(self):
        self.candidate = None
        self.poller.poll(self.store, self.world)
        self.poller.poll(self.store, self.world)
        self.db.execute.assert_called_once()
        self.assertIsNone(environmental_presence.capture(527, 3))
        self.assertEqual(
            resources.cleanup(self.db, map_id=527, instance_id=3, now_ms=10000), ()
        )
        with self.assertRaises(ValueError):
            resources.cleanup(
                self.db, map_id=527, instance_id=4, now_ms=10000, vacancy=self.event
            )
        with self.assertRaises(ValueError):
            resources.retire(
                self.db, 7, now_ms=10000, reason="interaction", vacancy=self.event
            )
        self.assertFalse(self.statements("DELETE"))

    def test_cleanup_retry_checks_exact_resource_incarnation_before_removal(self):
        self.due = False
        self.resource = dict(
            map_id=527,
            instance_id=3,
            x=4,
            y=2,
            z=0,
            resource_reference=101,
            stage=2,
            creation_time=111,
        )
        with self.assertRaisesRegex(ValueError, "identity changed"):
            self.poller.poll(self.store, self.world)
        self.assertFalse(self.statements("DELETE"))
        self.resource["creation_time"] = 110
        self.poller = DeferredExpiry()
        self.poller.poll(self.store, self.world)
        self.assertEqual(self.statements("DELETE FROM planted_resources"), [(7,)])
        self.assertEqual(
            self.statements("INSERT INTO environmental_resource_publications"),
            [(7, 10000)],
        )
