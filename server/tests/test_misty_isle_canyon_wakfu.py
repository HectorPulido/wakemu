import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import MagicMock, patch

from wakfu_server import misty_isle_canyon_wakfu as canyon, native_catalog
from wakfu_server.achievements import mission_progress, mission_toolkit_contract
from wakfu_server.achievements import (
    mission_toolkit_planner,
    native_effective_eligibility,
)
from wakfu_server.combat_geometry import published_geometry, reachable


class MistyIsleCanyonWakfuTest(TestCase):
    @classmethod
    def setUpClass(cls):
        profile = Path(__file__).resolve().parents[1] / (
            "wakfu_server/achievements/mission_profiles/misty-isle-canyon-wakfu-5344.json"
        )
        with native_catalog._database().connection() as db:
            db.execute("SET TRANSACTION READ ONLY")
            rows = db.execute(
                "SELECT definition_id,data FROM native_quest_metadata_definitions "
                "WHERE definition_id IN (5332,5343,5344) AND revision=(SELECT revision "
                "FROM native_quest_metadata_releases ORDER BY imported_at DESC LIMIT 1)"
            ).fetchall()
            cls.configuration = db.execute(
                "SELECT configuration FROM dungeon_runtime_configurations "
                "JOIN dungeon_runtime_active_configurations USING(route_key,policy_version) "
                "WHERE route_key='native_dungeon_198'"
            ).fetchone()["configuration"]
        cls.definitions = {row["definition_id"]: row["data"]["native"] for row in rows}
        cls.profile = mission_toolkit_contract.validate(
            json.loads(profile.read_text()), cls.definitions
        )

    def test_the_source_location_belongs_to_the_retained_native_final_room(self):
        topology = self.configuration["topology"]
        self.assertEqual(topology["policy"], "native_physical_door_victory_policy")
        room = topology["rooms"][1]
        self.assertIn(list(canyon.EXAM_POSITION), room["cells"])
        final_exit = next(
            row for row in topology["physical_exit_objects"] if row["room_order"] == 2
        )
        self.assertEqual(
            (final_exit["source_id"], final_exit["destination_id"]), (34972, 4683)
        )
        geometry = published_geometry(1415)
        terrain = reachable(tuple(room["anchor"]), geometry.cells, geometry.outgoing)
        self.assertIn(canyon.EXAM_POSITION, terrain)
        self.assertIn((6, -59, 0), terrain)
        with native_catalog._database().connection() as db:
            self.assertIsNone(
                canyon._final_victory(
                    db,
                    {"instance_id": -1, "id": -1, "account_id": -1},
                    "00000000-0000-0000-0000-000000000000",
                )
            )

    def test_only_the_exact_circular_criterion_is_repaired(self):
        definition = self.definitions[5344]
        objective = next(row for row in definition["cjJ"] if row["d"] == 11311)
        self.assertEqual(
            native_effective_eligibility.objective_criteria(definition, objective),
            (
                "IsAchievementObjectiveComplete(11310)",
                "",
            ),
        )
        with self.assertRaisesRegex(ValueError, "Unqualified Misty Isle"):
            native_effective_eligibility.objective_criteria(
                dict(definition, cjI=""), objective
            )

    def test_mixed_payment_then_owned_examination_and_one_orb(self):
        owner = dict(
            id=7,
            account_id=9,
            map_id=1401,
            instance_id=0,
            level=230,
            x=-126,
            y=-100,
            z=12,
            inventory_items=[],
        )
        store = MagicMock()
        store.character.return_value = owner
        db = store.connection.return_value.__enter__.return_value
        state = dict(
            running=[],
            completed=[5332],
            objectives=[],
            tracking=[],
            variables={},
            recent=[],
            completion_dates={},
        )
        receipts = {}

        def plan(_db, _store, character, _token, kind, event):
            after, _, added, _ = mission_toolkit_planner.plan(
                state,
                self.definitions,
                self.profile,
                dict(kind=kind, reference=event, quantity=1),
                character=character,
                store=None,
                now_ms=1,
            )
            state.update(after)
            return added

        def pay(_db, _store, character, rule):
            item = next(
                row
                for row in character["inventory_items"]
                if row["reference"] == rule["group_cod"]
            )
            item["quantity"] -= rule["group_coe"]
            character["inventory_items"] = [
                row for row in character["inventory_items"] if row["quantity"]
            ]
            return character, [], [{"consumed": rule["group_coe"]}]

        def execute(sql, operands):
            result = MagicMock()
            found = (
                receipts.get(operands[1])
                if "character_achievement_events" in sql
                else None
            )
            result.fetchone.return_value = (
                found
                if found
                and all(
                    found.get(key) == value for key, value in operands[2].obj.items()
                )
                else None
            )
            return result

        def record(_db, _actor, token, facts):
            if token in receipts:
                return False
            receipts[token] = facts
            return True

        def receive(order):
            return canyon.receive(
                store,
                9,
                "lease",
                owner,
                f"!supplies cavern {order}",
                loaded=True,
                blocked=False,
            )

        db.execute.side_effect = execute
        with (
            patch.object(canyon, "_idle"),
            patch.object(canyon, "_payment", side_effect=pay) as payment,
            patch.object(canyon, "_final_victory", return_value=None) as victory,
            patch.object(canyon.storage, "load_locked", return_value=state),
            patch.object(canyon.storage, "record_event", side_effect=record),
            patch.object(canyon.mission_toolkit, "settle", side_effect=plan),
            patch.object(canyon.quest_inventory, "load", return_value=[]),
            patch.object(
                canyon.quest_inventory, "grant", return_value={"quest_packet": "orb"}
            ) as grant,
        ):
            with self.assertRaisesRegex(ValueError, "excavation"):
                receive("start")
            state["completed"].append(5343)
            receive("start")
            self.assertIn(5344, state["running"])
            owner["inventory_items"] = [dict(uid=1, reference=31767, quantity=2)]
            with self.assertRaisesRegex(ValueError, "fifty Ogrest Tears"):
                receive("pay")
            payment.assert_not_called()
            owner["inventory_items"].append(dict(uid=2, reference=24029, quantity=50))
            self.assertEqual(receive("pay")[0], [11308, 11309])
            self.assertFalse(receive("pay")[0])
            self.assertFalse(owner["inventory_items"])
            self.assertEqual(payment.call_count, 2)
            with self.assertRaisesRegex(ValueError, "final dungeon"):
                receive("report")

            owner.update(map_id=1415, instance_id=31, x=6, y=-58, z=0)
            with self.assertRaisesRegex(ValueError, "final guardian"):
                receive("examine")
            native_result, _, _, _ = mission_progress.advance_objective(
                state,
                self.definitions[5344],
                11310,
                character=owner,
                store=None,
                now_ms=1,
            )
            state.update(native_result)
            with self.assertRaisesRegex(ValueError, "your own"):
                receive("examine")
            victory.return_value = {"fight_id": 44}
            self.assertEqual(receive("examine")[0], [11311])
            self.assertEqual(receipts[canyon._key(11311)]["fight_id"], 44)
            grant.assert_not_called()
            owner.update(map_id=1401, instance_id=0, x=-126, y=-100, z=12)
            self.assertEqual(receive("report")[0], [11312, "orb"])
            self.assertIn(5344, state["completed"])
            self.assertFalse(receive("report")[0])
            self.assertFalse(canyon._grant_orb(db, owner))
            grant.assert_called_once_with(db, 7, 32421, 1)
