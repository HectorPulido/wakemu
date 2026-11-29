"""Qualify the installed Misty Isle laboratory gate and interaction profile."""

import json
import os
from pathlib import Path
from struct import pack, unpack_from
import unittest

from test_mission_toolkit_core import state
from tools.install_quest_interactions import validate_manifest
from wakfu_server import dungeon_criteria, generic_transports, world_static
from wakfu_server.achievements import mission_progress, mission_toolkit_planner
from wakfu_server.combat_geometry import published_geometry, reachable
from wakfu_server.combat_sn_path import NativeSnColumns
from wakfu_server.dungeon_achievement_authority import queries_from_state
from wakfu_server.native_interaction_approaches import native_interaction_approaches
from wakfu_server.postgres import Database


PROFILES = Path(__file__).resolve().parents[1] / "wakfu_server/achievements"
QUEST = 5462
ACTOR = {"id": 7, "account_id": 2, "map_id": 1407, "instance_id": 0, "level": 230}
LAB = (124, -104, 0)
JOURNAL = state(running=[5334], objectives=[11211])


class MistyIsleLaboratoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        database = Database(
            os.environ["WAKFU_DATABASE_URL"],
            password_file=os.environ.get("WAKFU_DATABASE_PASSWORD_FILE"),
            min_size=1,
            max_size=1,
        )
        try:
            with database.connection() as db:
                row = db.execute(
                    "SELECT revision,data->'native' AS definition "
                    "FROM native_quest_metadata_definitions WHERE definition_id=%s "
                    "AND revision=(SELECT revision FROM native_quest_metadata_releases "
                    "ORDER BY imported_at DESC LIMIT 1)",
                    (QUEST,),
                ).fetchone()
        finally:
            database.close()
        cls.definition = row["definition"]
        cls.admission = json.loads(
            (
                PROFILES / "mission_profiles/misty-isle-laboratory-5462-admission.json"
            ).read_text()
        )
        cls.rows = validate_manifest(
            json.loads(
                (
                    PROFILES / "quest_interactions/misty-isle-laboratory-5462.json"
                ).read_text()
            ),
            row["revision"],
        )

    def plan(self, before, *, ref=4730, level=230, map_id=1407, instance_id=0):
        return mission_toolkit_planner.plan(
            before,
            [self.definition],
            self.admission,
            {"kind": "transport_entered", "reference": ref, "quantity": 1},
            character=dict(ACTOR, level=level, map_id=map_id, instance_id=instance_id),
            store=object(),
            now_ms=1,
        )

    def allowed(self, row, journal):
        return dungeon_criteria.evaluate(
            object(),
            row["native_criterion"],
            character=ACTOR,
            queries=queries_from_state(journal),
            now_ms=1,
        )

    def test_exact_laboratory_destination_admits_without_crediting_an_object(self):
        for source_map, source_id, destination_id, expected in (
            (1401, 35166, 4728, (1407, 4, 9, 0)),
            (1407, 35167, 4730, (1407, *LAB)),
        ):
            row = generic_transports.source(source_map, source_id)
            (target,) = [
                d for d in row["destinations"] if d["destination_id"] == destination_id
            ]
            self.assertEqual(
                tuple(target[key] for key in ("map_id", "x", "y", "z")), expected
            )
            self.assertTrue(target["native_altitude_walkable"])
        start = generic_transports.source(1407, 35167)["destinations"][0]["criterion"]
        finish = generic_transports.source(1401, 35166)["destinations"][0]["criterion"]
        self.assertEqual(finish, "IsAchievementComplete(5333)")
        self.assertEqual(
            start,
            "IsAchievementActive(5334)\r\nand IsAchievementObjectiveComplete(11211)",
        )
        journal, rewards, objectives, completed = self.plan(JOURNAL)
        self.assertIn(QUEST, journal["running"])
        self.assertEqual((rewards, objectives, completed), ([], [], []))
        self.assertEqual(self.plan(journal)[0], journal)
        for kwargs in (
            {"ref": 4728},
            {"level": 229},
            {"map_id": 1401},
            {"instance_id": 8},
        ):
            with self.subTest(kwargs=kwargs):
                self.assertEqual(self.plan(JOURNAL, **kwargs), (JOURNAL, [], [], []))
        before = state(running=[5334])
        self.assertEqual(self.plan(before), (before, [], [], []))

    def test_all_seven_objects_have_exact_reachable_native_approaches(self):
        geometry = published_geometry(1407)
        columns = NativeSnColumns.from_published(1407)
        connected = reachable(LAB, geometry.cells, geometry.outgoing)
        sources = {row["id"]: row for row in world_static.objects(1407)}
        self.assertEqual(
            {row["object_id"] for row in self.rows},
            {35147, 35148, 35149, 35150, 35151, 35152, 35161},
        )
        for row in self.rows:
            with self.subTest(object_id=row["object_id"]):
                points = row["approach_cells"]
                approaches = {
                    tuple(points[i : i + 3]) for i in range(0, len(points), 3)
                }
                source = sources[row["object_id"]]
                raw = bytes.fromhex(source["payload_hex"])
                native = native_interaction_approaches(
                    geometry,
                    [int(source[key]) for key in ("x", "y", "z")],
                    direction=raw[30],
                    approach_mask=unpack_from(">H", raw, 31)[0],
                    physical_columns=columns,
                    center_allowed=False,
                )
                self.assertEqual(approaches, set(native))
                self.assertLessEqual(approaches, connected)
                result = world_static.interaction(
                    ACTOR,
                    pack(">qHH", row["object_id"], row["action_id"], row["parameter"]),
                )
                self.assertEqual(result["type"], row["object_type"])
                self.assertEqual(
                    tuple(result[key] for key in ("x", "y", "z")),
                    tuple(row[key] for key in ("x", "y", "z")),
                )
                self.assertEqual((row["script_id"], row["required_item"]), (0, 0))

    def test_desk_requires_archives_and_cryo_alternatives_reward_once(self):
        journal = self.plan(JOURNAL)[0]
        by_object = {row["object_id"]: row for row in self.rows}
        self.assertFalse(self.allowed(by_object[35152], journal))
        self.assertFalse(self.allowed(by_object[35147], JOURNAL))
        for identity in (35147, 35148, 35149, 35150, 35161, 35152):
            row = by_object[identity]
            self.assertTrue(self.allowed(row, journal))
            journal, rewards, added, completed = mission_progress.advance_objective(
                journal,
                self.definition,
                row["objective_id"],
                character=ACTOR,
                store=object(),
                now_ms=1,
            )
            self.assertEqual(added, [row["objective_id"]])
            self.assertFalse(self.allowed(row, journal))
            if identity == 35150:
                self.assertFalse(self.allowed(by_object[35151], journal))
            if identity != 35152:
                self.assertEqual((rewards, completed), ([], []))
        self.assertEqual(completed, [QUEST])
        self.assertEqual(
            [(quest, reward["d"], reward["ckl"]) for quest, reward in rewards],
            [(QUEST, 10253, [32341, 1])],
        )
