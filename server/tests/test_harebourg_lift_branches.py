"""Retain exact, mutually exclusive native phases at the Gallery lift."""

from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wakfu_server import owned_story_generic_entry as entry
from wakfu_server.application import owned_story_generic_entry_dispatch as dispatch


class HarebourgLiftBranchTests(unittest.TestCase):
    def setUp(self):
        manifest = (
            Path(__file__).parents[1]
            / "wakfu_server/maps/owned_story_profiles/harebourg-excavation-602.instance.json"
        )
        self.excavation = json.loads(manifest.read_text())["entry"]
        self.defense = deepcopy(self.excavation)
        self.defense.update(
            effect_reference=352,
            phase_quests=[1493, 1420],
            scripted_trial=dict(
                schema="owned-native-script-entry-v1",
                map_id=601,
                arrival=[-14, 1, 0],
                direction=3,
                evidence="Original local defense on verified gallery terrain.",
            ),
        )
        self.native = self.excavation["source"]
        self.actor = dict(id=385, map_id=601, instance_id=0, level=102)
        source = patch("wakfu_server.world_static.objects", return_value=[self.native])
        floor = patch(
            "wakfu_server.combat_geometry.published_geometry",
            return_value=SimpleNamespace(cells={(-17, -1, 1)}),
        )
        source.start()
        floor.start()
        self.addCleanup(source.stop)
        self.addCleanup(floor.stop)

    def route(self, metadata):
        _, _, _, effect, target, _ = entry.validate_entry(metadata)
        return {
            "configuration": {
                "route": dict(
                    key=f"gallery-{effect['action_reference']}",
                    entry_map_id=601,
                    entry_object_id=19712,
                    destination_id=effect["action_reference"],
                    registration_policy=entry.KIND,
                    start_map_id=target["map_id"],
                    criterion=effect["criterion"],
                    native_generic_entry=metadata,
                )
            }
        }

    def select(self, running, completed, *, active=None, rows=None):
        if rows is None:
            rows = [self.route(self.excavation), self.route(self.defense)]
        snapshot = dict(
            running=running,
            completed=completed,
            objectives=[],
            active=running + completed if active is None else active,
        )
        return entry._select_phase(rows, object(), self.actor, snapshot)["route"]["key"]

    def test_exact_owner_phase_selects_only_its_native_effect(self):
        self.assertEqual(self.select([1493], [1419]), "gallery-352")
        self.assertEqual(self.select([1420], [1493]), "gallery-352")
        self.assertEqual(self.select([1421], [1420]), "gallery-354")
        self.assertEqual(self.select([1492], [1420, 1421]), "gallery-354")
        target = entry.validate_entry(self.excavation)[4]
        self.assertEqual(target, dict(map_id=602, instance_id=0, x=0, y=-1, z=1))

    def test_future_missing_and_ambiguous_phases_fail_closed(self):
        for running, completed in (
            ([], [1419]),
            ([1421], [1493]),
            ([1492], [1421]),
            ([1493], [1420]),
        ):
            with self.subTest(running=running, completed=completed):
                with self.assertRaisesRegex(ValueError, "unavailable"):
                    self.select(running, completed)
        with self.assertRaisesRegex(ValueError, "multiple active phases"):
            self.select([1493, 1421], [1420], active=[1493, 1421])

    def test_exact_program_requires_explicit_two_branch_policy(self):
        changed = deepcopy(self.excavation)
        del changed["phase_quests"]
        with self.assertRaisesRegex(ValueError, "one immediate native"):
            entry.validate_entry(changed)
        changed = deepcopy(self.excavation)
        changed["program"]["groups"][0]["actions"][0]["effects"][1]["criterion"] = ""
        with self.assertRaisesRegex(ValueError, "two free immediate"):
            entry.validate_entry(changed)
        with self.assertRaisesRegex(ValueError, "not exclusive"):
            self.select([1421], [1420], rows=[self.route(self.excavation)] * 2)

    def test_transfer_publishes_source_and_queues_owned_destination_packets(self):
        from wakfu_server.application.session_travel import TravelSessionMixin

        source_packets = [(13832, b"source")]
        entry_packets = [(13832, b"destination")]
        calls = []
        state = SimpleNamespace(
            character=self.actor,
            account_id=311,
            generation="owner-lease",
            connection=object(),
            service="world",
        )
        runtime = Mock()
        runtime.send_batch.side_effect = lambda *_args: calls.append("source")

        def deliver(*, before_action):
            self.assertTrue(before_action)
            self.assertEqual(
                state.owned_entry_quest_packets,
                (385, "owner-lease", 701, entry_packets),
            )
            calls.append("bootstrap")

        app = SimpleNamespace(
            state=state, runtime=runtime, deliver_dungeon_transitions=deliver
        )
        app.queue_dungeon_entry_missions = (
            TravelSessionMixin.queue_dungeon_entry_missions.__get__(app)
        )
        with patch(
            "wakfu_server.dungeon_position_barrier.run_party_entry",
            return_value=dict(
                instance_id=701,
                source_packets=source_packets,
                entry_mission_packets=entry_packets,
            ),
        ):
            self.assertTrue(
                dispatch._transition(
                    app,
                    self.route(self.excavation)["configuration"],
                    b"native",
                    owned=True,
                )
            )
        self.assertEqual(calls, ["source", "bootstrap"])
