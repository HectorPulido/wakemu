"""Archived local hunt qualification, separate acceptance, and exact victory."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch

from wakfu_server.objectives import (
    environmental_daily_boss_groups,
    environmental_recurring_storage,
)
from wakfu_server.objectives import local_maine_goon_hunt as hunt


class LocalMaineGoonHuntTests(TestCase):
    def setUp(self):
        self.owner = {"id": 11, "account_id": 3, "level": 6}
        self.now = hunt.ANCHOR_MS + hunt.DAY_MS
        self.period = 1
        self.contract = SimpleNamespace(
            period=lambda now: (now - hunt.ANCHOR_MS) // hunt.DAY_MS,
            period_ms=hunt.DAY_MS,
        )
        self.data = {
            "definition_id": hunt.DEFINITION,
            "version": hunt.VERSION,
            "objective_id": hunt.OBJECTIVE,
            "minimum_level": hunt.MINIMUM_LEVEL,
            "required_distinct": 1,
            "anchor_ms": hunt.ANCHOR_MS,
            "period_ms": hunt.DAY_MS,
            "interpretation_policy": hunt.POLICY,
        }

    def test_discovery_only_for_enabled_native_magnum_interaction(self):
        from wakfu_server import weekly_hunter_npc

        store = MagicMock()
        actor, action = weekly_hunter_npc.ACTOR, weekly_hunter_npc.ACTION
        self.assertIsNone(hunt.discovery_packet(store, self.owner, 0, action))
        self.assertIsNone(
            hunt.discovery_packet(store, dict(self.owner, level=5), actor, action)
        )
        store.connection.assert_not_called()
        with patch.object(hunt, "enabled", return_value=False):
            self.assertIsNone(hunt.discovery_packet(store, self.owner, actor, action))
        with patch.object(hunt, "enabled", return_value=True):
            opcode, body = hunt.discovery_packet(store, self.owner, actor, action)
        self.assertEqual(opcode, 349)
        self.assertIn(b"!localhunt maine-goon", body)

    def test_pins_archived_source_and_exact_local_final_formation(self):
        rooms = [
            {
                "order": 3,
                "monsters": [
                    {"ref_id": breed, "role": role, "count": count}
                    for breed, role, count in hunt.FORMATION
                ],
            }
        ]
        config = {"compiled_plan": {"document_sha256": "catalog"}}
        archive = {"aHe": "False", "cjI": "False"}
        targets = [{"boss_reference": hunt.BOSS}]
        fields = ("reward_id", "native_type", "reference", "amount", "native_flag")
        rewards = [dict(zip(fields, value)) for value in hunt.REWARDS]
        attest = Mock()
        with (
            patch.object(
                hunt.lifecycle, "_native", return_value={hunt.DEFINITION: archive}
            ),
            patch.object(hunt, "ARCHIVE_SHA256", hunt.canonical_hash(archive)),
            patch.object(hunt, "pinned_configuration", return_value=config),
            patch("wakfu_server.dungeon_entry_paths.frozen_rooms", return_value=rooms),
        ):
            authority = hunt.load(Mock(), self.data, targets, rewards, attest=attest)
            assert authority["final_roster"] == (1816, 2616, 2617)
            with self.assertRaisesRegex(ValueError, "archived source"):
                hunt.load(
                    Mock(),
                    self.data,
                    targets,
                    [dict(rewards[0], amount=1), rewards[1]],
                    attest=attest,
                )
        attest.assert_called_once_with(
            hunt.CATALOG_REVISION,
            "monsters.json",
            hunt.MONSTERS_SHA256,
            hunt.BOSS,
            hunt.ROUTE_KEY,
            hunt.ROUTE_VERSION,
            hunt.PLAN_SHA256,
            hunt.DUNGEON,
            hunt.FINAL_ORDER,
        )

    def test_local_receipt_pins_owner_source_and_period_and_requires_opt_in(self):
        fact = hunt.receipt_fact(self.owner, self.period)
        key = hunt.receipt_key(self.period)
        with patch.object(hunt, "enabled", return_value=True):
            hunt.validate_acceptance(
                Mock(), self.owner, self.contract, fact, key=key, accepted_at=self.now
            )
            for bad in (
                dict(fact, account_id=9),
                dict(fact, period_index=2),
                dict(fact, actor_id=-1),
            ):
                with self.assertRaises(ValueError):
                    hunt.validate_acceptance(
                        Mock(),
                        self.owner,
                        self.contract,
                        bad,
                        key=key,
                        accepted_at=self.now,
                    )
        with patch.object(hunt, "enabled", return_value=False), self.assertRaises(
            ValueError
        ):
            hunt.validate_acceptance(
                Mock(), self.owner, self.contract, fact, key=key, accepted_at=self.now
            )

    def test_local_committed_acceptance_replays_without_native_rotation_lookup(self):
        db = Mock()
        fact = hunt.receipt_fact(self.owner, self.period)
        key = hunt.receipt_key(self.period)
        db.execute.side_effect = [
            Mock(
                **{
                    "fetchone.return_value": {
                        "payload": fact,
                        "created_at": datetime.fromtimestamp(
                            self.now / 1000, timezone.utc
                        ),
                    }
                }
            ),
            Mock(
                **{
                    "fetchone.return_value": {
                        "definition_id": hunt.DEFINITION,
                        "version": hunt.VERSION,
                        "period_index": self.period,
                    }
                }
            ),
            Mock(**{"fetchone.return_value": {"level": self.owner["level"]}}),
        ]
        with (
            patch.object(environmental_recurring_storage, "_owner"),
            patch.object(
                environmental_recurring_storage, "_now", return_value=self.now
            ),
            patch.object(
                environmental_recurring_storage,
                "_load",
                return_value=(self.data, self.contract, []),
            ),
            patch.object(
                environmental_recurring_storage, "synchronize", return_value=[]
            ),
            patch.object(hunt, "enabled", return_value=True),
        ):
            result = environmental_recurring_storage.accept_from_receipt(
                db,
                Mock(),
                self.owner,
                hunt.DEFINITION,
                receipt_key=key,
            )
        self.assertEqual(
            result,
            dict(
                applied=False,
                definition_id=hunt.DEFINITION,
                period=self.period,
                packets=[],
            ),
        )
        self.assertEqual(db.execute.call_count, 3)

    def test_only_the_exact_completed_dungeon_final_group_counts(self):
        authority = {
            "dungeon_definition_id": hunt.DUNGEON,
            "route_key": hunt.ROUTE_KEY,
            "route_policy_version": hunt.ROUTE_VERSION,
            "catalog_hash": "catalog",
            "final_room_order": hunt.FINAL_ORDER,
            "frozen_rooms": ["frozen"],
            "final_roster": (1816, 2616, 2617),
            "boss_references": (1816,),
        }
        run = {
            "definition_id": hunt.DUNGEON,
            "context_route_key": hunt.ROUTE_KEY,
            "context_policy_version": hunt.ROUTE_VERSION,
            "catalog_hash": "catalog",
            "room_order": hunt.FINAL_ORDER,
            "rooms": ["frozen"],
        }
        event = {
            "fight_id": 20,
            "completed_dungeon_id": hunt.DUNGEON,
            "original_monsters": [[-5, 1816], [-6, 2616], [-7, 2617]],
        }
        check = environmental_daily_boss_groups.winning_targets
        self.assertEqual(check(20, event, authority, run), {1816})
        self.assertFalse(
            check(20, dict(event, completed_dungeon_id=None), authority, run)
        )
        self.assertFalse(
            check(20, dict(event, original_monsters=[[-5, 1816]]), authority, run)
        )
        self.assertFalse(check(20, event, authority, dict(run, room_order=2)))
