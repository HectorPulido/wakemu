import json
from pathlib import Path
import struct
import unittest
from unittest.mock import patch

from wakfu_server import (
    owned_story_controller,
    owned_story_encounters,
    owned_story_generic_entry,
    owned_story_generic_transfer,
    owned_story_npc_sources,
    owned_story_npcs,
    owned_story_terminal_returns,
)

MAPS = Path(__file__).resolve().parents[1] / "wakfu_server" / "maps"


def profile(name):
    return json.loads((MAPS / "owned_story_profiles" / f"{name}.json").read_text())


class NemotilusStoryTests(unittest.TestCase):
    def test_ship_hints_identify_the_next_clickable_landmark(self):
        ship = profile("nations-nemotilus-1098")
        steps = {step["id"]: step for step in ship["steps"]}
        for phase, landmark in (
            ("navigation-reported", b"ladder"),
            ("hatch-inspected", b"lever"),
            ("release-secured", b"ladder"),
        ):
            hint = owned_story_controller.progression_hint(ship, steps[phase]["id"])
            self.assertIn(landmark, hint[1])

    def test_original_hatch_uses_three_distinct_wires_and_preserves_journal_order(self):
        ship = profile("nations-nemotilus-1098")
        seabed = profile("nations-nemotilus-seabed-1099")
        merkator = profile("nations-nemotilus-merkator-1099")
        self.assertEqual(
            [
                effect["objective_id"]
                for controller in (ship, seabed, merkator)
                for step in controller["steps"]
                for effect in step["effects"]
                if effect["kind"] == "quest_objective"
            ],
            [6327, 6328, 6326, 6330, 6331, 6332, 6333, 6329, 6334, 6335],
        )
        for name, wire, effect_id, pose in (
            ("seabed-1099", 1, 2657, (2, 0, 0)),
            ("merkator-1099", 2, 2661, (-4, -108, 0)),
        ):
            entry = profile(f"nations-nemotilus-{name}.instance")["entry"]
            _, _, action, effect, target, _ = owned_story_generic_entry.validate_entry(
                entry
            )
            self.assertEqual(action["wire_action"], wire)
            self.assertEqual(effect["action_reference"], effect_id)
            self.assertEqual(tuple(target[key] for key in "xyz"), pose)
        configuration = {"topology": {"owned_story_controller": ship}}
        onward = owned_story_generic_transfer.selection(
            configuration, struct.pack(">qHH", 27263, 1, 0)
        )
        self.assertEqual(onward["handoff_step"], "hatch-traversed")
        self.assertIsNone(
            owned_story_generic_transfer.selection(
                configuration, struct.pack(">qHH", 27263, 0, 0)
            )
        )
        from wakfu_server import owned_story_generic_return

        terminal = owned_story_generic_return.selection(
            configuration, struct.pack(">qHH", 27263, 3, 0)
        )
        self.assertEqual(
            terminal["target"],
            {"map_id": 1100, "instance_id": 0, "x": 0, "y": 1, "z": 0},
        )

    def test_locked_inspection_cannot_settle_the_later_hatch_handoff(self):
        ship = profile("nations-nemotilus-1098")
        completed = {step["id"] for step in ship["steps"]} - {"hatch-traversed"}
        position = {"map_id": 1098, "x": 9, "y": 0, "z": 0}
        with patch.object(
            owned_story_controller, "_scope", return_value=(ship, completed)
        ):
            with self.assertRaisesRegex(ValueError, "exact native travel action"):
                owned_story_controller.interact(
                    None,
                    None,
                    position,
                    struct.pack(">qHH", 27263, 0, 0),
                    apply_effects=lambda *_: [],
                    inspect_only=True,
                )
            result = owned_story_controller.interact(
                None,
                None,
                position,
                struct.pack(">qHH", 27263, 1, 0),
                apply_effects=lambda *_: [],
                inspect_only=True,
                transfer=True,
            )
        self.assertEqual(result["step"]["id"], "hatch-traversed")

    def test_native_dialogue_and_recorded_return_are_source_qualified(self):
        for name, choice in (
            ("nations-nemotilus-1098-nautilor", 9390),
            ("nations-nemotilus-merkator-1099-audience", 9369),
        ):
            npc = json.loads(
                (MAPS / "owned_story_npc_profiles" / f"{name}.json").read_text()
            )
            native = owned_story_npc_sources.catalog(npc)
            template = npc["npcs"][0]
            graph, _, _, guard = owned_story_npcs._dialogue_contract(
                npc, template, native
            )
            self.assertIn("IsAchievementRunning(3011)", guard)
            self.assertIsNone(graph[template["dialogue_root"], choice])
        selected = profile("nations-nemotilus-merkator-1099")
        return_policy = owned_story_terminal_returns.policy(selected)
        self.assertEqual(return_policy["after_steps"], ["agreement-accepted"])
        self.assertEqual(return_policy["destination"], {"kind": "recorded_entry"})

    def test_passive_target_uses_the_native_actor_and_solo_room_quest_receipt(self):
        from wakfu_server.monsters import reference

        selected = profile("nations-nemotilus-seabed-1099")
        configuration = {
            "topology": {
                "owned_story_controller": selected,
                "rooms": [{"order": 1, "passive_targets": [4135]}],
            }
        }
        self.assertTrue(
            owned_story_encounters.passive_target_admission(
                configuration, 1, 4135, reference(4135)
            )
        )
        self.assertFalse(
            owned_story_encounters.passive_target_admission(
                configuration, 1, 4134, reference(4134)
            )
        )
        with self.assertRaisesRegex(ValueError, "native quest encounter"):
            owned_story_encounters.passive_target_admission(
                configuration,
                1,
                4135,
                dict(reference(4135), native_abilities=[{"spell_id": 1}]),
            )
