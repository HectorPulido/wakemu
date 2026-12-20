"""The local introduction earns credit from the committed Bilbyza boat."""

import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from test_mission_toolkit_core import state

from wakfu_server import native_boats
from wakfu_server.achievements import (
    mission_toolkit,
    mission_toolkit_planner,
    native_effective_eligibility,
    native_transport_objectives,
    wire,
)
from wakfu_server.combat_geometry import published_geometry
from wakfu_server.postgres import Database

PROFILE = (
    Path(__file__).resolve().parents[1]
    / "wakfu_server/achievements/mission_profiles/bilbyza-boat-introduction.json"
)


class BilbyzaBoatIntroductionTests(unittest.TestCase):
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
                definition = db.execute(
                    "SELECT data->'native' AS definition "
                    "FROM native_quest_metadata_definitions "
                    "WHERE definition_id=1512 AND revision=("
                    "SELECT revision FROM native_quest_metadata_releases "
                    "ORDER BY imported_at DESC LIMIT 1)"
                ).fetchone()["definition"]
        finally:
            database.close()
        cls.definitions = {1512: definition}
        cls.profile = json.loads(PROFILE.read_text())

    source = dict(
        id=7, account_id=2, map_id=1134, instance_id=0, level=85, x=-59, y=-4, z=6
    )

    def plan(self, current, kind, reference, *, character=None):
        return mission_toolkit_planner.plan(
            current,
            self.definitions,
            self.profile,
            {"kind": kind, "reference": reference, "quantity": 1},
            character=self.source if character is None else character,
            store=object(),
            now_ms=123456,
        )

    def test_intro_admits_level_85_outside_bilbyza_without_legacy_overlap(self):
        after, rewards, objectives, completed = self.plan(state(), "character_ready", 0)
        self.assertEqual(after["running"], [1512])
        self.assertEqual((rewards, objectives, completed), ([], [], []))
        for current, character in (
            (state(), dict(self.source, level=84)),
            (state(), dict(self.source, map_id=458)),
            (state(), dict(self.source, instance_id=42)),
            (state(running=[1510]), self.source),
            (state(completed=[1510]), self.source),
            (state(running=[1260]), self.source),
        ):
            with self.subTest(current=current, character=character):
                result = self.plan(current, "character_ready", 0, character=character)
                self.assertEqual(result, (current, [], [], []))
        changed = dict(self.definitions[1512], cjI="")
        with self.assertRaisesRegex(ValueError, "Unqualified Bilbyza"):
            native_effective_eligibility.criterion(changed)

    def test_accepted_voyage_survives_island_arrival_and_kiosk_progress(self):
        for before in (
            state(running=[1260, 1512], tracking=[1260, 1512]),
            state(running=[1261, 1512], completed=[1260], objectives=[2389]),
        ):
            with self.subTest(running=before["running"]):
                for event in (
                    ("map_enter", 458),
                    ("transport_entered", 19715),
                    ("boat_departure", 20694),
                ):
                    self.assertEqual(self.plan(before, *event), (before, [], [], []))
                after, rewards, objectives, completed = self.plan(
                    before, "boat_departure", 19715
                )
                self.assertEqual((objectives, completed), ([2830], [1512]))
                self.assertEqual(
                    [(quest, row["d"]) for quest, row in rewards], [(1512, 2654)]
                )
                self.assertEqual(after["running"], before["running"][:-1])
                self.assertEqual(after["completed"], before["completed"] + [1512])
                self.assertEqual(after["objectives"], before["objectives"] + [2830])
                self.assertEqual(
                    after["tracking"], [q for q in before["tracking"] if q != 1512]
                )
                self.assertEqual(
                    self.plan(after, "boat_departure", 19715), (after, [], [], [])
                )

    def test_running_island_story_does_not_admit_or_relax_other_voyage_gates(self):
        blocked = state(running=[1260])
        for event in (
            ("character_ready", 0),
            ("map_departure", 458),
            ("boat_departure", 19715),
        ):
            self.assertEqual(self.plan(blocked, *event), (blocked, [], [], []))
        running = state(running=[1260, 1512])
        for before, character in (
            (running, dict(self.source, level=84)),
            (running, dict(self.source, map_id=458)),
            (running, dict(self.source, instance_id=42)),
            (state(running=[1260, 1510, 1512]), self.source),
            (state(running=[1260, 1512], completed=[1510]), self.source),
        ):
            with self.subTest(before=before, character=character):
                self.assertEqual(
                    self.plan(before, "boat_departure", 19715, character=character),
                    (before, [], [], []),
                )

    def test_committed_boat_settles_departure_before_preserved_arrival_event(self):
        before = state()
        running, *changes = self.plan(before, "map_departure", 458)
        self.assertEqual((running["running"], changes), ([1512], [[], [], []]))
        journal = wire.changes(7, before, running, [], [], 123456)
        self.assertIn(13312, [opcode for opcode, _ in journal])
        for kind, reference in (
            ("map_departure", 458),
            ("map_enter", 458),
            ("transport_entered", 19715),
            ("boat_departure", 20694),
        ):
            self.assertEqual(self.plan(running, kind, reference), (running, [], [], []))

        resolved = native_boats.resolve(
            self.source,
            (31317).to_bytes(8, "big") + (19715).to_bytes(8, "big"),
            source_allowed=lambda *_: True,
            geometry=lambda map_id: {"edges": published_geometry(map_id).edges},
        )
        self.assertEqual(resolved["native_link_id"], 793)
        destination = dict(self.source, **resolved["destination"])
        evaluated = []

        def settle(_db, _store, character, *, kind, reference, token):
            evaluated.append((kind, reference, character, token))
            if kind == "transport_entered":
                return ["entry"]
            after, rewards, objectives, completed = self.plan(
                running, kind, reference, character=character
            )
            self.assertEqual((objectives, completed), ([2830], [1512]))
            self.assertEqual(
                [(quest, row["d"]) for quest, row in rewards], [(1512, 2654)]
            )
            self.assertEqual(self.plan(after, kind, reference), (after, [], [], []))
            return ["departure"]

        with patch.object(mission_toolkit, "settle", side_effect=settle):
            for route, saved in (
                ({}, destination),
                (dict(resolved, native_link_id=0), destination),
                (resolved, dict(destination, x=destination["x"] + 1)),
            ):
                self.assertEqual(
                    native_transport_objectives.on_transition(
                        None, None, self.source, saved, route
                    ),
                    [],
                )
            self.assertEqual(evaluated, [])
            self.assertEqual(
                native_transport_objectives.on_transition(
                    None, None, self.source, destination, resolved
                ),
                ["departure", "entry"],
            )
        self.assertEqual(
            [entry[:3] for entry in evaluated],
            [
                ("boat_departure", 19715, self.source),
                ("transport_entered", 19715, destination),
            ],
        )
