"""Fixed source actors reserve native bodies without moving ordinary scenes."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch
from wakfu_server.combat_arena_selection import full_room_encounter
from wakfu_server.combat_fixed_actor_placement import (
    declarations,
    member_positions,
    bind_initial_directions,
)
from wakfu_server.combat_placement_footprints import covered_cells


class FixedActorPlacementTests(unittest.TestCase):
    def geometry(self):
        cells = {(x, y, 0) for x in range(12) for y in range(12)}
        edges = {
            (c, (c[0] + dx, c[1] + dy, 0))
            for c in cells
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))
            if (c[0] + dx, c[1] + dy, 0) in cells
        }
        return dict(map_id=1, cells=cells, edges=edges)

    def descriptor(self):
        return dict(
            fixed_actor_placements=[
                dict(
                    reference=71,
                    cell=[9, 2, 0],
                    direction=5,
                    source=dict(
                        kind="original_native_marker",
                        uri="test-native-marker",
                        sha256="a" * 64,
                    ),
                )
            ]
        )

    def test_fixed_body_precedes_party_and_other_members_including_reserved_arrival(
        self,
    ):
        g = self.geometry()
        members = [(3, 3, 0), (4, 3, 0), (5, 3, 0)]
        body = covered_cells((9, 2, 0), 1, g["cells"])
        for origin in ((1, 10, 0), (9, 2, 0)):
            with self.subTest(origin=origin):
                result = full_room_encounter(
                    g,
                    origin,
                    members,
                    member_radii=(1, 0, 0),
                    player_slots=3,
                    placement_ground_cells=g["cells"],
                    fixed_member_positions={0: (9, 2, 0)},
                )
                self.assertEqual(
                    result["participant_positions"][0], ((3, 3, 0), (9, 2, 0))
                )
                self.assertFalse(body.intersection(result["party_reserved_cells"]))
                other = [
                    destination
                    for _, destination in result["participant_positions"][1:]
                ]
                self.assertFalse(body.intersection(other))
                self.assertEqual(len(set(other)), 2)
                self.assertEqual(set(result["cells"]), g["cells"])
                if origin in body:
                    self.assertEqual(
                        result["participant_player_position"][0], list(origin)
                    )
                    self.assertNotIn(
                        tuple(result["participant_player_position"][1]), body
                    )

    def test_relocation_uses_full_native_body_and_separate_spawn_slots(self):
        from wakfu_server.combat_encounter_scene_policy import prepare_scene
        from wakfu_server.combat_initial_player_relocation import validated_destination

        g = self.geometry()
        center, origin, spawn = (9, 2, 0), (8, 2, 0), (0, 10, 0)
        selected = full_room_encounter(
            g,
            origin,
            [(3, 3, 0)],
            member_radii=(1,),
            fixed_member_positions={0: center},
            reserved_cells=[spawn],
        )
        scene = prepare_scene(
            dict(
                self.descriptor(),
                schema_version=1,
                policy_id="test-fixed-body",
                authority="fixture",
                source_uri="native:fixture",
                full_room_scope=True,
                native_initial_spawn_cells=[list(spawn)],
            ),
            scope=dict(
                map_id=1,
                instance_id=0,
                group_id=1,
                room_order=1,
                policy_version=1,
                route_key="fixture",
                evidence_hashes={},
            ),
            room_cells=g["cells"],
        )
        actor = dict(reference=71, position=center, physical_radius=1)
        arena = dict(
            selected,
            validated_cells=g["cells"],
            valid_edges=g["edges"],
            placement_cells=selected["placement"],
            native_encounter_scene=scene,
            native_environment_participant_footprints=dict(map_id=1, actors=[actor]),
        )
        catalog = dict(npc_profiles={"71": dict(physical_radius=1)})
        with patch(
            "wakfu_server.combat_actor_snapshot.native_actor_catalog",
            return_value=catalog,
        ):
            destination = validated_destination(arena, original=origin)
            self.assertNotIn(destination, covered_cells(center, 1, g["cells"]))
            actor["physical_radius"] = 0
            with self.assertRaisesRegex(ValueError, "admitted native actor"):
                validated_destination(arena, original=origin)

    def test_unique_initial_reference_and_native_facing_are_preserved(self):
        desc = self.descriptor()
        cells = self.geometry()["cells"]
        self.assertEqual(
            member_positions(desc, [{"ref": 72}, {"ref": 71}], room_cells=cells),
            {1: (9, 2, 0)},
        )
        actor = SimpleNamespace(
            controlled=False,
            position=(9, 2, 0),
            direction=1,
            native_fight_property_counts={51: 1},
        )
        bind_initial_directions(
            SimpleNamespace(actors={-3: actor}), desc, {-3: {"ref": 71}}
        )
        self.assertEqual(actor.direction, 5)
        self.assertEqual(actor.native_fight_property_counts, {51: 1})
        for members in ([{"ref": 72}], [{"ref": 71}, {"ref": 71}]):
            with self.assertRaisesRegex(ValueError, "one admitted initial actor"):
                member_positions(desc, members, room_cells=cells)
        desc["fixed_actor_placements"][0]["cell"] = [99, 99, 0]
        with self.assertRaises(ValueError):
            declarations(desc, room_cells=cells)

    def test_duplicate_native_refs_bind_by_stable_occurrence_and_reject_bad_bindings(
        self,
    ):
        g = self.geometry()
        source = self.descriptor()["fixed_actor_placements"][0]["source"]
        desc = dict(
            fixed_actor_placements=[
                dict(
                    reference=71,
                    occurrence=0,
                    cell=[9, 2, 0],
                    direction=5,
                    source=source,
                ),
                dict(
                    reference=71,
                    occurrence=1,
                    cell=[8, 2, 0],
                    direction=6,
                    source=source,
                ),
            ]
        )
        members = [{"ref": 72}, {"ref": 71}, {"ref": 71}]
        self.assertEqual(
            member_positions(desc, members, room_cells=g["cells"]),
            {1: (9, 2, 0), 2: (8, 2, 0)},
        )

        actors = {
            -4: SimpleNamespace(
                controlled=False,
                position=(9, 2, 0),
                direction=1,
                native_fight_property_counts={},
            ),
            -3: SimpleNamespace(
                controlled=False,
                position=(8, 2, 0),
                direction=2,
                native_fight_property_counts={},
            ),
        }
        bind_initial_directions(
            SimpleNamespace(actors=actors),
            desc,
            {-4: {"ref": 71}, -3: {"ref": 71}},
        )
        self.assertEqual((actors[-4].direction, actors[-3].direction), (5, 6))

        legacy = self.descriptor()
        self.assertEqual(
            member_positions(legacy, [{"ref": 71}], room_cells=g["cells"]),
            {0: (9, 2, 0)},
        )
        with self.assertRaisesRegex(ValueError, "one admitted initial actor"):
            member_positions(legacy, [{"ref": 71}, {"ref": 71}], room_cells=g["cells"])

        for occurrence in (-1, True, [], 1.0):
            malformed = self.descriptor()
            malformed["fixed_actor_placements"][0]["occurrence"] = occurrence
            with self.subTest(occurrence=occurrence), self.assertRaisesRegex(
                ValueError, "unique native terrain/source"
            ):
                declarations(malformed, room_cells=g["cells"])

        ambiguous = dict(
            fixed_actor_placements=[
                dict(reference=71, cell=[9, 2, 0], direction=5, source=source),
                dict(
                    reference=71,
                    occurrence=0,
                    cell=[8, 2, 0],
                    direction=6,
                    source=source,
                ),
            ]
        )
        with self.assertRaisesRegex(ValueError, "duplicate bindings"):
            member_positions(ambiguous, [{"ref": 71}], room_cells=g["cells"])

        out_of_bounds = dict(
            fixed_actor_placements=[
                dict(
                    reference=71,
                    occurrence=2,
                    cell=[9, 2, 0],
                    direction=5,
                    source=source,
                )
            ]
        )
        with self.assertRaisesRegex(ValueError, "one admitted initial actor"):
            member_positions(
                out_of_bounds, [{"ref": 71}, {"ref": 71}], room_cells=g["cells"]
            )

    def test_ordinary_formation_is_unchanged_without_an_opt_in(self):
        g = self.geometry()
        kwargs = dict(
            member_radii=(1, 0), player_slots=3, placement_ground_cells=g["cells"]
        )
        ordinary = full_room_encounter(g, (1, 10, 0), [(4, 4, 0), (5, 4, 0)], **kwargs)
        self.assertEqual(
            ordinary,
            full_room_encounter(
                g,
                (1, 10, 0),
                [(4, 4, 0), (5, 4, 0)],
                fixed_member_positions={},
                **kwargs
            ),
        )

    def test_authored_native_body_can_use_nonordinary_ground_without_relaxing_other_actors(
        self,
    ):
        g = self.geometry()
        body = covered_cells((9, 2, 0), 1, g["cells"])
        ground = g["cells"] - body
        result = full_room_encounter(
            g,
            (1, 10, 0),
            [(3, 3, 0), (4, 3, 0)],
            member_radii=(1, 0),
            player_slots=3,
            placement_ground_cells=ground,
            fixed_member_positions={0: (9, 2, 0)},
        )
        self.assertEqual(result["participant_positions"][0][1], (9, 2, 0))
        self.assertTrue(set(result["party_reserved_cells"]) <= ground)
        self.assertIn(result["participant_positions"][1][1], ground)
        self.assertFalse(body & set(result["party_reserved_cells"]))
        ordinary = full_room_encounter(
            g,
            (1, 10, 0),
            [(3, 3, 0), (4, 3, 0)],
            member_radii=(1, 0),
            player_slots=3,
            placement_ground_cells=ground,
        )
        self.assertTrue(
            all(target in ground for _, target in ordinary["participant_positions"])
        )
        with self.assertRaisesRegex(ValueError, "overlaps an initial native obstacle"):
            full_room_encounter(
                g,
                (1, 10, 0),
                [(3, 3, 0), (4, 3, 0)],
                member_radii=(1, 0),
                placement_ground_cells=ground,
                fixed_member_positions={0: (9, 2, 0)},
                reserved_cells={(9, 2, 0)},
            )
        missing = dict(
            g,
            cells=g["cells"] - {(10, 3, 0)},
            edges={edge for edge in g["edges"] if (10, 3, 0) not in edge},
        )
        with self.assertRaisesRegex(
            ValueError, "footprint exceeds selected native terrain"
        ):
            full_room_encounter(
                missing,
                (1, 10, 0),
                [(3, 3, 0), (4, 3, 0)],
                member_radii=(1, 0),
                placement_ground_cells=ground,
                fixed_member_positions={0: (9, 2, 0)},
            )
