import json
from pathlib import Path
from struct import pack
from unittest import TestCase
from unittest.mock import MagicMock, patch

from tools.install_quest_interactions import validate_manifest
from wakfu_server import misty_isle_egg_cavern as cavern
from wakfu_server import native_catalog, owned_story_generic_entry, world_static
from wakfu_server.achievements import (
    mission_progress,
    mission_toolkit_contract,
    mission_toolkit_planner,
)
from wakfu_server.combat_geometry import published_geometry, reachable


class MistyIsleEggCavernTest(TestCase):
    @classmethod
    def setUpClass(cls):
        sources = Path(__file__).resolve().parents[1] / "wakfu_server/achievements"
        cls.profile = json.loads(
            (sources / "mission_profiles/misty-isle-egg-cavern-local.json").read_text()
        )
        eggs = json.loads(
            (
                sources / "quest_interactions/misty-isle-egg-observation-5339.json"
            ).read_text()
        )
        with native_catalog._database().connection() as db:
            db.execute("SET TRANSACTION READ ONLY")
            row = db.execute(
                "SELECT revision,data FROM native_quest_metadata_definitions "
                "WHERE definition_id=5339 AND revision=(SELECT revision "
                "FROM native_quest_metadata_releases ORDER BY imported_at DESC LIMIT 1)"
            ).fetchone()
        cls.definition = row["data"]["native"]
        cls.eggs = validate_manifest(eggs, row["revision"])
        mission_toolkit_contract.validate(cls.profile, {5339: cls.definition})

    def test_native_egg_positions_are_reachable_and_require_contact(self):
        geometry = published_geometry(1436)
        floor = reachable((0, 0, 0), geometry.cells, geometry.outgoing)
        self.assertLessEqual(cavern.WORK_AREA, floor)
        sources = {row["id"]: row for row in world_static.objects(1436)}
        actor = dict(id=7, map_id=1436, instance_id=0, level=230)
        state = dict(
            running=[5339],
            completed=[5332],
            objectives=[11296],
            tracking=[],
            variables={},
            recent=[],
            completion_dates={},
        )
        for rule in self.eggs:
            with self.subTest(egg=rule["object_id"]):
                coords = rule["approach_cells"]
                poses = [coords[i : i + 3] for i in range(0, len(coords), 3)]
                native = owned_story_generic_entry.validate_approaches(
                    sources[rule["object_id"]], poses
                )
                self.assertLessEqual(native, floor)
                self.assertEqual(
                    world_static.interaction(
                        actor, pack(">qHH", rule["object_id"], 0, 0)
                    )["type"],
                    rule["object_type"],
                )
                with self.assertRaisesRegex(ValueError, "prerequisite"):
                    mission_progress.advance_objective(
                        state,
                        self.definition,
                        11313,
                        character=actor,
                        store=None,
                        now_ms=1,
                    )

    def test_local_handoffs_preserve_the_native_costs_and_order(self):
        actor = dict(
            id=7, account_id=9, map_id=1436, instance_id=0, x=0, y=-9, z=0, level=230
        )
        store = MagicMock()
        store.character.return_value = actor
        state = dict(
            running=[5339],
            completed=[5332],
            objectives=[11296],
            tracking=[],
            variables={},
            recent=[],
            completion_dates={},
        )

        def plan(_db, _store, current, _token, kind, objective):
            after, _, added, _ = mission_toolkit_planner.plan(
                state,
                {5339: self.definition},
                self.profile,
                dict(kind=kind, reference=objective, quantity=1),
                character=current,
                store=None,
                now_ms=1,
            )
            state.update(after)
            return added

        def pay(_db, _store, current, rule):
            return current, [], [{"consumed": rule["group_coe"]}]

        def receive(command, **changes):
            return cavern.receive(
                store,
                9,
                "selected",
                dict(actor, **changes),
                command,
                loaded=True,
                blocked=False,
            )

        with (
            patch.object(cavern, "_idle"),
            patch.object(cavern, "_payment", side_effect=pay) as payment,
            patch.object(cavern.storage, "load_locked", return_value=state),
            patch.object(cavern.storage, "record_event", return_value=True) as receipt,
            patch.object(cavern.mission_toolkit, "settle", side_effect=plan),
        ):
            self.assertFalse(receive("!supplies")[0])
            with self.assertRaises(ValueError):
                receive("!supplies contact", x=2)
            self.assertEqual(receive("!supplies contact")[0], [11307])
            with self.assertRaisesRegex(ValueError, "Inspect"):
                receive("!supplies deliver 1")
            self.assertNotIn(11313, state["objectives"])
            observed, _, _, _ = mission_progress.advance_objective(
                state, self.definition, 11313, character=actor, store=None, now_ms=1
            )
            state.update(observed)
            with self.assertRaisesRegex(ValueError, "three material"):
                receive("!supplies report")
            for number, objective in (("2", 11301), ("1", 11297), ("3", 11302)):
                self.assertEqual(receive(f"!supplies deliver {number}")[0], [objective])
                self.assertFalse(receive(f"!supplies deliver {number}")[0])
            self.assertEqual(
                [call.args[-1] for call in payment.call_args_list],
                [
                    dict(group_cod=31790, group_coe=10),
                    dict(group_cod=31809, group_coe=30),
                    dict(group_cod=31760, group_coe=10),
                ],
            )
            self.assertEqual(receive("!supplies report")[0], [11358])
            self.assertIn(5339, state["completed"])
            self.assertFalse(receive("!supplies report")[0])
            self.assertEqual(receipt.call_count, 5)
