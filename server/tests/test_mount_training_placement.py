"""Reproduce the missing trainer book on a fresh owner's placement bootstrap."""

import json
from pathlib import Path
import unittest

from wakfu_server.combat_actor_snapshot import initialize_fight_snapshots
from wakfu_server.combat_bootstrap import (
    create_placement,
    placement_messages,
    should_rebuild_placement,
)
from wakfu_server.combat_encounter_roles import _ordinary
from wakfu_server.combat_encounter_scene_policy import prepare_scene, bind_scene
from wakfu_server.combat_morph_spellbook import active_morph_book, morph_record
from wakfu_server.combat_protocol_reconstruction import _effect
from wakfu_server.combat_remote_effects import decode_remote_effects
from wakfu_server.combat_spell_level import NativeSpellBook
from wakfu_server.combat_terrain import local_arena
from wakfu_server.combat_wire import decode_bootstrap
from wakfu_server.monsters import owned_instance


class MountPlacementTests(unittest.TestCase):
    def test_controlled_owner_receives_original_trainer_and_keeps_base_book(self):
        from wakfu_server import combat_scene_controlled_states

        profiles = (
            Path(combat_scene_controlled_states.__file__).parents[1]
            / "maps"
            / "owned_story_profiles"
        )
        source = profiles / "astrub-mount-training-879-encounters.json"
        descriptor = json.loads(source.read_text())["rooms"][0]["encounter_scene"]
        player = dict(
            id=7,
            account_id=9,
            breed=19,
            level=35,
            hp=60,
            max_hp=60,
            builds={},
            inventory_items=[],
            map_id=879,
            instance_id=2001,
            x=2,
            y=-8,
            z=0,
            active_build_index=0,
        )
        from wakfu_server.equipment_stats import effective_character

        player["max_hp"] = effective_character(player)["max_hp"]
        monster = owned_instance(
            3173, 30, -200, map_id=879, instance_id=2001, x=3, y=-8, z=0
        )
        arena = local_arena(879, 77, (2, -8, 0), (3, -8, 0), relocate_monsters=False)
        fight, before = create_placement(
            player,
            monster,
            arena,
            fight_id=77,
            player_ap=6,
            player_mp=3,
            player_wp=6,
            player_initiative=0,
            terrain_effect_id=46,
            terrain_instance_id=-300,
        )
        baseline = decode_bootstrap(dict(before)[12847])["participants"]
        payloads = {p["actor_id"]: (p["myE"], p["myF"]) for p in baseline}
        self.assertFalse(decode_remote_effects(payloads[7][1]))
        fight.native_encounter_roles = _ordinary(879, (3173,)).record()
        scope = dict(
            map_id=879,
            instance_id=2001,
            group_id=7,
            room_order=1,
            policy_version=1,
            route_key="mount-879",
            evidence_hashes={},
        )
        arena["native_encounter_scene"] = prepare_scene(
            descriptor, scope=scope, room_cells=arena["validated_cells"]
        )
        bind_scene(fight, arena, {-200: monster})
        initialize_fight_snapshots(
            fight,
            characters={7: player},
            monsters={-200: monster},
            wp_resources={7: (6, 6), -200: (monster["wp"], monster["wp"])},
            running_effects={7: (), -200: ()},
            initial_effect_uid=1,
        )
        self.assertTrue(should_rebuild_placement(fight, ()))

        def encode():
            frames = placement_messages(
                fight,
                arena,
                payloads,
                terrain_effect_id=46,
                terrain_instance_id=-300,
                leaders={0: 7, 1: -200},
            )
            return {
                p["actor_id"]: p
                for p in decode_bootstrap(dict(frames)[12847])["participants"]
            }

        base = NativeSpellBook({5562: 35}, True)
        rows = encode()
        self.assertEqual(encode(), rows)
        self.assertEqual(rows[7]["myE"], payloads[7][0])
        records = decode_remote_effects(rows[7]["myF"])
        states = [
            _effect(r.payload, 310)["state_id"]
            for r in records
            if r.effect_class == 310
        ]
        self.assertEqual(states.count(2998), 1)
        [morph] = [_effect(r.payload, 933) for r in records if r.effect_class == 933]
        self.assertEqual(
            (morph["definition"], morph["value"], morph["target"]), (117799, 3174, 7)
        )
        self.assertEqual(morph["uid"], morph_record(fight, 7)["book_uid"])
        self.assertEqual(morph["additional"][14], [(0, 0)])
        self.assertFalse(
            any(r.effect_class == 933 for r in decode_remote_effects(rows[-200]["myF"]))
        )
        self.assertEqual(
            tuple(active_morph_book(fight, 7, base).levels),
            (4476, 4477, 4480, 4479, 4478),
        )
        self.assertEqual(base.levels, {5562: 35})
        from wakfu_server.combat_ready import prepare_ready
        from wakfu_server.combat_wire import decode_actor_state
        from wakfu_server.combat_morph_spellbook import remove_morph_book

        active, _, start = prepare_ready(
            fight,
            9,
            True,
            initialize=lambda preview, action: (preview, ()),
            stats_serializer=lambda actor: payloads[actor.id][0],
            effects_serializer=lambda: bytes(2),
        )
        initial = [decode_actor_state(op, body) for op, body in start if op == 13912]
        self.assertEqual(
            [r["state"] for r in initial if r["actor_id"] == 7], [rows[7]["myF"]]
        )
        self.assertEqual((active.actors[7].hp, active.actors[7].ap), (60, 6))
        remove_morph_book(active, 7)
        self.assertIs(active_morph_book(active, 7, base), base)
        fight.native_controlled_scene_state_receipt["state_uids"] = []
        with self.assertRaisesRegex(ValueError, "carrier"):
            encode()
