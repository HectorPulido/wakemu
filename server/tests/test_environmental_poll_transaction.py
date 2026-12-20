"""Session leases fence the background commit, not the expensive poll."""

from contextlib import contextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from psycopg.errors import LockNotAvailable
from psycopg.pq import TransactionStatus
from wakfu_server.objectives import (
    environmental_cleanup as cleanup,
    environmental_presence as presence,
    environmental_resource_population as resources,
    environmental_service as service,
    environmental_storage as storage,
)


class EnvironmentalPollTransactionTests(unittest.TestCase):
    def setUp(self):
        self.steps = []
        self.owner = dict(level=15, company=False, fighting=False)
        self.session = dict(character_id=7)
        self.world = Mock()
        self.world.scope_presence.return_value = 1
        self.world.owned_location.return_value = dict(
            account_id=3, map_id=527, instance_id=0
        )
        self.enterContext(patch.object(presence, "_world", self.world))
        self.db = Mock()
        self.db.info.transaction_status = TransactionStatus.INTRANS
        self.db.execute.side_effect = self.query

        @contextmanager
        def connection():
            try:
                yield self.db
            except BaseException:
                self.steps.append("rollback")
                raise
            else:
                self.steps.append("commit")

        self.store = SimpleNamespace(
            connection=connection, now=lambda: datetime.now(timezone.utc)
        )
        self.prepare = self.enterContext(
            patch.object(storage, "refresh", side_effect=self.refresh)
        )
        self.claim = self.enterContext(patch.object(storage, "claim_pending"))
        self.enterContext(patch.object(cleanup, "release_memberships", return_value=()))
        self.enterContext(patch.object(resources, "cleanup", return_value=()))

    def query(self, sql, params=()):
        self.assertEqual(sql.count("%s"), len(params))
        result = Mock()
        if "SELECT c.level" in sql:
            self.steps.append("read")
            result.fetchone.return_value = dict(self.owner)
        elif "FOR NO KEY UPDATE" in sql:
            self.assertTrue(sql.endswith("NOWAIT"))
            relation = sql.split(" FROM ")[1].split(" ")[0]
            self.steps.append(relation)
            if relation == "sessions":
                if isinstance(self.session, Exception):
                    raise self.session
                result.fetchone.return_value = self.session
            else:
                result.fetchone.return_value = dict(id=3)
        elif "environmental_reward_entitlements" in sql:
            result.fetchone.return_value = None
        else:
            self.assertIn("SET LOCAL lock_timeout", sql)
        return result

    def refresh(self, db, **kwargs):
        self.assertFalse(kwargs["wait_for_scope"])
        self.steps.append("expiry and admission")
        return dict(instances=[], deliveries=[dict(kind="expired")])

    def publications(self, db, **kwargs):
        self.steps.append("cleanup and resources")
        return ()

    def poll(self):
        with patch.object(
            resources, "pending_publications", side_effect=self.publications
        ):
            return service.refresh(
                self.store,
                3,
                "lease",
                7,
                location=dict(map_id=527, instance_id=0, region_id=17),
                background=True,
            )

    def test_owner_locked_only_after_expiry_and_cleanup(self):
        self.assertEqual(self.poll()["deliveries"], [dict(kind="expired")])
        self.assertEqual(
            self.steps,
            [
                "read",
                "expiry and admission",
                "cleanup and resources",
                "accounts",
                "sessions",
                "characters",
                "read",
                "commit",
            ],
        )
        self.claim.assert_not_called()

    def test_changed_or_busy_session_aborts_all_tentative_work(self):
        for session, error in (
            (None, ValueError),
            (dict(character_id=8), ValueError),
            (LockNotAvailable(), LockNotAvailable),
        ):
            with self.subTest(session=session):
                self.session = session
                with self.assertRaises(error):
                    self.poll()
                self.assertEqual(self.steps[-1], "rollback")
        self.assertNotIn("commit", self.steps)

    def test_fight_roster_level_and_reconnect_each_cancel_a_stale_poll(self):
        for change in (dict(fighting=True), dict(company=True), dict(level=16), {}):
            with self.subTest(change=change):
                self.owner = dict(level=15, company=False, fighting=False)

                def change_owner(*args, **kwargs):
                    self.owner.update(change)
                    if not change:
                        self.world.owned_location.return_value = None
                    return self.refresh(*args, **kwargs)

                self.prepare.side_effect = change_owner
                with self.assertRaises(ValueError):
                    self.poll()
                self.assertEqual(self.steps[-1], "rollback")
        self.assertNotIn("commit", self.steps)

    def test_company_defers_to_socket_without_duplicate_refresh(self):
        self.owner["company"] = True
        self.assertEqual(self.poll(), dict(requires_owner_delivery=True))
        self.prepare.assert_not_called()
        self.claim.assert_not_called()

    def test_resource_batch_compares_current_identity_and_suppresses_stale_packets(
        self,
    ):
        db = Mock()
        db.info.transaction_status = TransactionStatus.INTRANS
        common = dict(
            resource_uid=10,
            reference=20,
            retired_at_ms=None,
            current_reference=20,
            current_stage=2,
        )
        rows = [
            dict(common, publication_id=1, stage=2, current_uid=10),
            dict(common, publication_id=2, stage=0, current_uid=99),
            dict(common, publication_id=3, stage=2, current_uid=None),
            dict(
                common, publication_id=4, stage=0, current_uid=None, retired_at_ms=100
            ),
        ]
        db.execute.return_value.fetchall.return_value = rows
        with patch.dict(
            "sys.modules",
            {
                "wakfu_server.planting": SimpleNamespace(
                    resource_packet=lambda _: "spawn"
                ),
                "wakfu_server.planting_runtime": SimpleNamespace(
                    state_packet=lambda *_: "hide"
                ),
            },
        ):
            result = resources.pending_publications(
                db, map_id=527, instance_id=0, now_ms=200
            )
        self.assertEqual([row["packets"] for row in result], [("spawn",), ("hide",)])
        self.assertEqual(db.execute.call_count, 3)
        self.assertIn(
            "LEFT JOIN planted_resources", db.execute.call_args_list[1].args[0]
        )
        self.assertEqual(db.execute.call_args.args[1], (200, [2, 3]))
