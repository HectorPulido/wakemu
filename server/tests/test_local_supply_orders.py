from contextlib import nullcontext
from copy import deepcopy
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch

from wakfu_server.application import misty_isle_supplies_dispatch
from wakfu_server.objectives import local_supply_orders as supply


class LocalSupplyOrdersTests(TestCase):
    def setUp(self):
        self.profile = deepcopy(supply.profile("astrub"))
        self.order = self.profile["orders"][0]
        self.character = dict(self.profile["actor"], id=51, account_id=8, level=21)
        self.character["inventory_items"] = [
            {"uid": 77, "reference": 2702, "quantity": 12}
        ]
        self.definition = {
            "d": 2967,
            "aHe": "False",
            "cjP": 21,
            "aqb": False,
            "cjI": "GetRealLevel() >= 21",
            "cjT": 1346457600000,
            "cjU": 86400,
            "cjJ": [{"d": 6206, "ckf": []}],
            "cjK": [{"d": 4648, "aeV": 5, "ckl": [20672, 4]}],
        }
        self.definitions = {}
        for order in self.profile["orders"]:
            definition = self.definition | {
                "d": order["quest_id"],
                "cjP": order["minimum_level"],
                "cjJ": [{"d": order["objective_id"], "ckf": []}],
            }
            self.definitions[order["quest_id"]] = definition
            order["definition_sha256"] = supply.conversation._digest(definition)
        self.db = MagicMock()
        self.store = MagicMock()
        self.store.connection.side_effect = lambda: nullcontext(self.db)
        self.store.character.return_value = self.character
        self.store.now.return_value = datetime.fromtimestamp(1346457601, timezone.utc)
        self.enabled = True
        self.additional_tiers = []
        self.proof = None
        self.cycle = None
        self.idle = MagicMock()

        def lookup(query, params):
            if "FROM settings" in query:
                row = (
                    {"value": {"astrub": True, "astrub_tiers": self.additional_tiers}}
                    if self.enabled
                    else None
                )
            elif "FROM world_native_npc_placements" in query:
                row = dict(self.profile["actor"], native_action_ids=[703])
            elif "FROM character_achievement_events" in query:
                row = self.proof
            elif "FROM character_recurring_mission_cycles" in query:
                row = self.cycle
            elif "FROM character_achievement_progress" in query:
                row = {"state": {"running": [], "completed": []}}
            else:
                row = None
            result = MagicMock()
            result.fetchone.return_value = row
            return result

        self.db.execute.side_effect = lookup

    def receive(self, text, character=None, blocked=False):
        with (
            patch.object(supply, "profile", return_value=self.profile),
            patch.object(supply.lifecycle, "_native", return_value=self.definitions),
            patch.dict(
                "sys.modules",
                {
                    "wakfu_server.items.simple_item_actions": SimpleNamespace(
                        _idle=self.idle
                    )
                },
            ),
        ):
            return supply.receive(
                self.store,
                8,
                "lease",
                character or self.character,
                text,
                loaded=True,
                blocked=blocked,
            )

    def test_station_is_off_by_default_and_hint_follows_authenticated_magnum(self):
        self.enabled = False
        self.assertIsNone(
            supply.discovery_packet(
                self.store, self.character, self.character["actor_id"], 703
            )
        )
        with self.assertRaisesRegex(ValueError, "currently unavailable"):
            self.receive("!supplies astrub")
        self.store.lock_character.assert_not_called()
        self.enabled = True
        self.assertIsNone(
            supply.discovery_packet(
                self.store, self.character, self.character["actor_id"], 704
            )
        )
        self.assertIsNone(
            supply.discovery_packet(
                self.store,
                self.character | {"level": 20},
                self.character["actor_id"],
                703,
            )
        )
        self.assertIn(
            b"!supplies astrub",
            supply.discovery_packet(
                self.store, self.character, self.character["actor_id"], 703
            )[1],
        )
        with self.assertRaisesRegex(ValueError, "Stand near"):
            self.receive(
                "!supplies astrub accept 2967", self.character | {"instance_id": 5}
            )
        with self.assertRaisesRegex(ValueError, "Stand near"):
            self.receive("!supplies astrub accept 2967", blocked=True)
        with self.assertRaisesRegex(ValueError, "not offered"):
            self.receive("!supplies astrub accept 2966")

    def test_delivery_uses_reviewed_owned_acceptance_and_exact_payment_contract(self):
        self.cycle = {"cycle_index": 0, "completed_at_ms": None}
        with patch.object(supply.recurring_turnin, "deliver") as deliver:
            self.assertIn(
                "unavailable", self.receive("!supplies astrub deliver 2967")[1][0]
            )
            deliver.assert_not_called()
            self.proof = {"payload": supply._source_fact(self.profile, self.order, 0)}
            deliver.return_value = {"applied": True, "packets": [(42, b"paid")]}
            self.assertEqual(
                self.receive("!supplies astrub deliver 2967")[0], [(42, b"paid")]
            )
            deliver.assert_called_once_with(
                self.db, self.store, self.character, self.definition, self.order
            )
            self.assertEqual(
                (self.order["item_reference"], self.order["item_quantity"]), (2702, 10)
            )
            self.store.lock_character.assert_called_with(
                self.db, 8, "lease", 51, selected=True
            )
            self.idle.assert_called_with(self.db, 51, self.store.now.return_value)
            self.cycle["completed_at_ms"] = 1346457601000
            self.assertIn(
                "delivered", self.receive("!supplies astrub deliver 2967")[1][0]
            )
            deliver.assert_called_once()

    def test_menu_lists_all_exact_orders_with_inventory_and_rejects_source_drift(self):
        packets, messages = self.receive("!supplies astrub")
        self.assertEqual(packets, [])
        self.assertEqual(
            [int(row.split()[0]) for row in messages[1:-1]], list(range(2967, 2973))
        )
        self.assertIn("(12/10) — available", messages[1])
        self.assertIn("(0/10) — available", messages[2])
        self.definitions[2968]["cjP"] = 22
        with self.assertRaisesRegex(ValueError, "differs from the reviewed source"):
            self.receive("!supplies astrub")

    def test_level_36_orders_require_explicit_tier_and_preserve_level_21_menu(self):
        self.character["level"] = 36
        with self.assertRaisesRegex(ValueError, "not offered"):
            self.receive("!supplies astrub accept 4420")
        self.assertEqual(len(self.receive("!supplies astrub")[1][1:-1]), 6)
        self.additional_tiers = [36]
        active = self.receive("!supplies astrub")[1][1:-1]
        self.assertEqual(
            [int(row.split()[0]) for row in active],
            [
                2967,
                2968,
                2969,
                2970,
                2971,
                2972,
                1325,
                1326,
                2254,
                2255,
                4420,
                4421,
                5105,
                5106,
                5107,
                5108,
            ],
        )
        self.character["level"] = 35
        for action in ("accept", "deliver"):
            with self.assertRaisesRegex(ValueError, "real level 36"):
                self.receive(f"!supplies astrub {action} 4420")
        self.assertEqual(len(self.receive("!supplies astrub")[1][1:-1]), 6)
        with self.assertRaisesRegex(ValueError, "real level 36"):
            self.receive("!supplies astrub accept 5105")

    def test_three_enabled_tiers_default_to_highest_and_allow_explicit_list(self):
        self.character["level"] = 51
        self.additional_tiers = [36, 51, 999]
        self.profile["orders"] = [
            row for row in self.profile["orders"] if row["minimum_level"] <= 36
        ]
        future = self.definition | {"d": 900001, "cjP": 51}
        self.definitions[900001] = future
        self.profile["orders"].append(
            self.order
            | {
                "quest_id": 900001,
                "minimum_level": 51,
                "definition_sha256": supply.conversation._digest(future),
            }
        )
        _, menu = self.receive("!supplies astrub")
        self.assertIn("Available tiers: 21, 36, 51", menu[0])
        self.assertEqual([row.split()[0] for row in menu[1:-1]], ["900001"])
        _, menu = self.receive("!supplies astrub list 21")
        self.assertEqual(
            [int(row.split()[0]) for row in menu[1:-1]], list(range(2967, 2973))
        )
        self.character["level"] = 36
        with self.assertRaisesRegex(ValueError, "unavailable for your level"):
            self.receive("!supplies astrub list 51")
        _, menu = self.receive("!supplies astrub")
        self.assertIn("Available tiers: 21, 36", menu[0])
        self.assertEqual(
            {int(row.split()[0]) for row in menu[1:-1]},
            {
                order["quest_id"]
                for order in self.profile["orders"]
                if order["minimum_level"] == 36
            },
        )

    def test_expired_owned_acceptance_is_replaced_only_with_new_period_receipt(self):
        self.cycle = {"cycle_index": 0, "completed_at_ms": None}
        self.store.now.return_value = datetime.fromtimestamp(1346544001, timezone.utc)

        def accept(*_):
            self.cycle["cycle_index"] = 1
            return [(13205, b"reset")]

        with (
            patch.object(
                supply.recurring_turnin, "accept", side_effect=accept
            ) as start,
            patch.object(supply.storage, "record_event", return_value=True) as receipt,
        ):
            self.assertEqual(
                self.receive("!supplies astrub accept 2967")[0], [(13205, b"reset")]
            )
            start.assert_called_once()
            receipt.assert_called_once_with(
                self.db,
                51,
                "local-supply:astrub:2967:1:accept",
                supply._source_fact(self.profile, self.order, 1),
            )

    def test_dispatch_adds_only_qualified_astrub_subcommand_and_returns_packets(self):
        app = MagicMock()
        app.state.character = self.character
        app.state.position = {key: self.character[key] for key in ("x", "y", "z")}
        app.state.environment_ticket = None
        app.state.loaded = True
        app.environment_blocked.return_value = False
        app.environment_actor_is_hero.return_value = False
        app.runtime.POSITIONS.account_barrier.side_effect = lambda _: nullcontext()
        with patch.object(
            supply, "receive", return_value=([(42, b"paid")], ["Delivered."])
        ) as receive:
            misty_isle_supplies_dispatch.handle(app, "!supplies astrub deliver 2967")
            self.assertEqual(
                receive.call_args.args[-1], "!supplies astrub deliver 2967"
            )
            app.publish_settled_quest_packets.assert_called_once_with([(42, b"paid")])
            app.environment_actor_is_hero.return_value = True
            misty_isle_supplies_dispatch.handle(app, "!supplies astrub accept 2967")
            receive.assert_called_once()
