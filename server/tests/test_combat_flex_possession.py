"""The owned lab excludes the journal owner and delegates its real Flex actor."""
from contextlib import nullcontext
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from wakfu_server import combat_flex_possession as possession, monsters
from wakfu_server.combat_actor_snapshot import initialize_fight_snapshots
from wakfu_server.combat_bootstrap import create_placement
from wakfu_server.combat_cast import resolve_owned_spell_action
from wakfu_server.combat_effective_control import effective_input_owner
from wakfu_server.combat_encounter_scene_helpers import (
    adapt_helper_placement,
    prepare_scene_roster,
    scene_helper_controller_records,
)
from wakfu_server.combat_global_pv_collections import global_fighter_registered
from wakfu_server.combat_mission_allies import EREBORIA_FLEX_POLICY, admit
from wakfu_server.combat_native_timing_context import native_state_timeline
from wakfu_server.combat_qi_fight import current_registry
from wakfu_server.combat_ready import prepare_ready
from wakfu_server.combat_wire import arena
from wakfu_server.equipment_stats import effective_character
from wakfu_server.progression import level_xp


class CombatFlexPossessionTests(unittest.TestCase):
    def placement(self):
        character = dict(
            id=100,
            account_id=7,
            breed=8,
            level=216,
            xp=level_xp(216),
            hp=120,
            max_hp=120,
            map_id=1383,
            instance_id=701,
            x=0,
            y=0,
            z=0,
            active_build_index=0,
            inventory_items=[],
            builds={},
        )
        character["max_hp"] = effective_character(character)["max_hp"]
        original = tuple(
            monsters.owned_instance(
                reference,
                monsters.reference(reference)["min_level"],
                -200 - index,
                map_id=1383,
                instance_id=701,
                x=6,
                y=index,
                z=0,
            )
            for index, reference in enumerate((5397, 5398, 5398))
        )
        admission = admit(character, original, policy=EREBORIA_FLEX_POLICY, room=1)
        store = SimpleNamespace(connection=lambda: nullcontext(None))
        with patch(
            "wakfu_server.combat_encounter_scene_helpers._cells",
            return_value=[(2, 0, 0)],
        ), patch("wakfu_server.npc_actor_identity.allocate_block", return_value=100000):
            members, manifest = prepare_scene_roster(
                store, character, original, mission_allies=admission
            )
        self.members = {member["id"]: member for member in members}
        cells = {(x, y, 0) for x in range(9) for y in range(6)}
        placement = {
            0: {(x, y, 0) for x in range(4) for y in range(3)},
            1: {(x, y, 0) for x in range(5, 9) for y in range(5)},
        }
        scene = arena(1383, 0, sorted(cells), placement)
        scene.update(
            validated_cells=cells,
            valid_edges=None,
            placement_cells=placement,
            native_encounter_scene_helpers=manifest,
        )
        adapt_helper_placement(character, members, scene)
        fight, _ = create_placement(
            character,
            members,
            scene,
            fight_id=19,
            player_ap=6,
            player_mp=3,
            player_wp=6,
            player_initiative=10000,
            terrain_effect_id=46,
            terrain_instance_id=701,
        )
        initialize_fight_snapshots(
            fight,
            characters={character["id"]: character},
            monsters={member["id"]: member for member in members},
            wp_resources={
                character["id"]: (6, 6),
                **{member["id"]: (member["wp"], member["wp"]) for member in members},
            },
            running_effects={identity: () for identity in fight.actors},
            initial_effect_uid=1,
        )
        possession.bind_placement(fight)
        return character, original, fight

    def test_ready_retires_only_the_principal_and_uses_native_owned_input(self):
        character, _, fight = self.placement()
        principal = fight.actors[character["id"]]
        flex = fight.actors[fight.native_flex_possession["flex_id"]]
        slot = principal.native_obstacle_id

        fight.ready(character["account_id"])
        self.assertTrue(global_fighter_registered(fight, principal.id))
        self.assertEqual(principal.hp, 120)
        self.assertFalse(getattr(principal, "pve_withdrawn", False))
        self.assertEqual(principal.native_obstacle_id, -1)
        self.assertIsNone(current_registry(fight).slots[slot])
        self.assertNotIn(principal.id, fight.order)
        self.assertEqual(principal.turn_count, 0)
        self.assertEqual(
            native_state_timeline(fight, principal.id).clock_actor_index, -1
        )
        self.assertEqual(effective_input_owner(fight, flex), character["account_id"])
        records = scene_helper_controller_records(
            fight, include_excluded_principal=True
        )
        self.assertEqual(
            [(row.actor_id, row.status, row.current_controller_id) for row in records],
            [
                (principal.id, "OUT_OF_PLAY", principal.id),
                (flex.id, "IN_PLAY", principal.id),
            ],
        )
        while fight.current is not flex:
            fight.end_server_turn(fight.current.id, fight.turn_id)
        request = {"actor_id": flex.id, "spell_uid": 7632}
        actor, reference, level = resolve_owned_spell_action(
            request, character, fight, character["account_id"], b""
        )
        self.assertEqual((actor.id, reference, level), (flex.id, 7632, 230))
        with self.assertRaises(ValueError):
            resolve_owned_spell_action(request, character, fight, 999, b"")
        with self.assertRaises(ValueError):
            resolve_owned_spell_action(
                dict(request, spell_uid=123456),
                character,
                fight,
                character["account_id"],
                b"",
            )

    def test_victory_rejects_wrong_room_ordinary_or_operator_win(self):
        character, original, fight = self.placement()
        fight.ready(character["account_id"])
        flex = fight.actors[fight.native_flex_possession["flex_id"]]
        fight.phase = "finished"
        fight.winner = flex.team
        for enemy in original:
            fight.actors[enemy["id"]].hp = 0
            fight._event("death", actor_id=enemy["id"])
        self.assertFalse(
            possession.qualified_victory(fight, character["id"], 1, original)
        )
        fight.phase = "active"
        possession.observe_cast(fight, flex.id, 7632, 7632)
        fight.phase = "finished"
        self.assertTrue(
            possession.qualified_victory(fight, character["id"], 1, original)
        )
        self.assertFalse(
            possession.qualified_victory(fight, character["id"], 2, original)
        )
        self.assertFalse(
            possession.qualified_victory(fight, character["id"], 1, original[:-1])
        )
        preview = deepcopy(fight)
        preview._event("administrative_outcome", command="!winfight", winner=0)
        self.assertFalse(
            possession.qualified_victory(preview, character["id"], 1, original)
        )

    def test_ready_publishes_the_excluded_first_timeline(self):
        from wakfu_server.combat_server_spell import prepare_server_initialization
        from wakfu_server.spells import default_deck

        character, _, fight = self.placement()

        def initialize(candidate, action_id):
            return prepare_server_initialization(
                character,
                self.members,
                candidate,
                character["account_id"],
                default_deck(character),
                action_id=action_id,
                fight_start=True,
                before_fight_start=lambda preview: preview.finalize_initial_turn(),
            )

        result, _, packets = prepare_ready(
            fight,
            character["account_id"],
            True,
            initialize=initialize,
            stats_serializer=lambda _: b"",
            effects_serializer=lambda: b"",
        )
        opcodes = [opcode for opcode, _ in packets]
        self.assertEqual(fight.phase, "placement")
        self.assertEqual(result.phase, "active")
        self.assertIn(12053, opcodes)
        self.assertIn(12514, opcodes)
        self.assertNotIn(character["id"], result.order)
        self.assertTrue(result.native_start_event_delivered)
        self.assertNotIn(
            character["id"], getattr(result, "native_class_initializations", {})
        )

    def test_registered_flex_spell_kills_guards_and_settles_for_owner(self):
        from struct import pack, unpack_from

        from wakfu_server.combat_hp_raw import set_hp_raw_current
        from wakfu_server.combat_results import finish_messages
        from wakfu_server.combat_runtime_messages import RuntimeMessages
        from wakfu_server.combat_server_spell import prepare_server_spell
        from wakfu_server.spells import default_deck

        character, originals, fight = self.placement()
        fight.ready(character["account_id"])
        flex_id = fight.native_flex_possession["flex_id"]
        for index, original in enumerate(originals):
            while fight.current.id != flex_id:
                fight.end_server_turn(fight.current.id, fight.turn_id)
            target = fight.actors[original["id"]]
            set_hp_raw_current(target, 1)
            result = prepare_server_spell(
                pack(">qqiih", flex_id, 7632, *target.position),
                character,
                self.members,
                fight,
                character["account_id"],
                default_deck(character),
                action_id=2 + index,
                line_of_sight=lambda *_: True,
                critical=False,
            )
            fight = result.fight
            self.assertEqual(fight.actors[target.id].hp, 0)
            if fight.phase == "active":
                fight.end_turn(
                    character["account_id"], flex_id, fight.current.turn_count
                )

        self.assertEqual((fight.phase, fight.winner), ("finished", 0))
        self.assertTrue(
            possession.qualified_victory(fight, character["id"], 1, originals)
        )
        principal = fight.actors[character["id"]]
        self.assertTrue(global_fighter_registered(fight, principal.id))
        self.assertEqual(principal.hp, 120)
        metadata = {
            identity: {"kind": "monster", "ref": member["ref"]}
            for identity, member in self.members.items()
        }
        metadata[principal.id] = {
            "kind": "player",
            "account_id": character["account_id"],
            "name": "Lab owner",
            "breed": character["breed"],
            "is_male": True,
        }
        report, (opcode, body) = finish_messages(
            RuntimeMessages(fight),
            metadata,
            duration_ms=100,
            fight_instance_id=character["instance_id"],
            initiator_id=principal.id,
        )
        self.assertEqual(report[0], 12755)
        self.assertIn(b"Lab owner", report[1])
        self.assertEqual(opcode, 12238)
        self.assertIn(principal.id, unpack_from(f">{body[13]}q", body, 14))
        self.assertTrue(
            any(
                event["kind"] == "ereboria_flex_cast"
                and event["actor_id"] == flex_id
                and event["spell_id"] == 7632
                for event in fight.events
            )
        )
