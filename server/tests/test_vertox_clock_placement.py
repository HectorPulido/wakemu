"""Map 916 must retain Vertox's clock floor without a walking edge to it."""

from unittest import TestCase
from unittest.mock import patch

from wakfu_server import combat_encounter_roles as roles
from wakfu_server import combat_encounter_scene_policy as scenes
from wakfu_server.combat_encounter_scene_layout import apply_role_assignment
from wakfu_server.combat_fixed_actor_placement import member_positions
from wakfu_server.combat_geometry import published_geometry
from wakfu_server.combat_placement_policy import _placement_scene
from wakfu_server.combat_terrain import local_arena


class VertoxPlacementTests(TestCase):
    def test_clock_fits_the_native_platform_across_both_recorded_starts(self):
        policy = next(
            row
            for row in scenes._compatibility()
            if row["route_key"] == "native_dungeon_95" and row["policy_version"] == 6
        )
        self.assertIsNone(policy["rooms"][0]["encounter_scene"])
        descriptor = policy["rooms"][1]["encounter_scene"]
        scope = dict(
            map_id=916,
            instance_id=100,
            group_id=30,
            room_order=2,
            route_key=policy["route_key"],
            policy_version=6,
            evidence_hashes={"plan": policy["plan_sha256"]},
        )
        center = (-1, -113, 8)
        native = published_geometry(916)
        room = {
            c
            for c in native.cells
            if -9 <= c[0] <= 7 and -121 <= c[1] <= -105 and c != center
        }
        with self.assertRaisesRegex(ValueError, "reviewed terrain"):
            scenes.prepare_scene(
                descriptor, scope=scope, room_cells=room - {(-1, -120, 9)}
            )
        scene = scenes.prepare_scene(
            descriptor, scope=scope, room_cells=room | {(-1, -104, 8)}
        )
        positions = [
            (-2, -111, 8),
            (-3, -111, 8),
            (-2, -112, 8),
            (-4, -111, 8),
            (-3, -112, 8),
            (-2, -109, 8),
            (0, -111, 8),
        ]
        references = (3398, 3396, 3396, 3395, 3395, 3397, 3397)
        members = [
            dict(id=-i, ref=ref, x=x, y=y, z=z)
            for i, (ref, (x, y, z)) in enumerate(zip(references, positions), start=1)
        ]
        fixed = member_positions(descriptor, members, room_cells=scene["room_cells"])
        role = roles.EncounterRoles(
            "wakemu-vertox-player1-npc0-v1",
            "wakemu-reconstructed-vertox-native-clock-team-contract",
            916,
            tuple(sorted(references)),
            1,
            0,
        )
        player = dict(id=50, map_id=916, instance_id=100, x=-1, y=-109, z=8)
        for seed in (3596, 3597):
            selected = local_arena(
                916,
                50,
                (-1, -109, 8),
                positions,
                variation_seed=seed,
                allowed_cells=scene["room_cells"],
                full_room_scope=True,
                ordinary_npc_placement=True,
                fixed_member_positions=fixed,
                member_radii=(0,) * len(members),
            )
            selected = scenes.arena_scene(scene, selected, player, members)
            with patch.object(roles, "_version", return_value=role):
                selected = apply_role_assignment(selected, role)
            self.assertEqual(
                _placement_scene(
                    selected["native_encounter_scene"],
                    map_id=916,
                    instance_id=100,
                    cells=selected["validated_cells"],
                ),
                scene,
            )
            boss = tuple(selected["participant_positions"][0][1])
            self.assertEqual(boss, (-1, -119, 8))
            self.assertEqual(descriptor["fixed_actor_placements"][0]["direction"], 3)
            self.assertEqual((boss[0], boss[1] + 6, boss[2]), center)
            self.assertEqual(set(selected["validated_cells"]), room | {center})
            self.assertEqual(sum(z == 9 for _, _, z in room), 12)
            self.assertFalse(any(center in edge for edge in selected["valid_edges"]))
            for x, y, expected in ((-1, -113, 255), (-1, -119, 0), (-1, -109, 1)):
                index = (y - selected["y"]) * selected["width"] + x - selected["x"]
                self.assertLess(selected["cell_masks"][index], 64)
                self.assertEqual(selected["cell_flags"][index], expected)
