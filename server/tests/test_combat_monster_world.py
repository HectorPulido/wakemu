import struct, unittest
from unittest.mock import patch
from protocol_codec import Reader
from wakfu_server.monsters import owned_instance
from wakfu_server.combat_monster_world import spawn_monster, world_actor


class MonsterWorldTests(unittest.TestCase):
    def test_weakened_amybia_world_idle_preserves_the_private_fight_facing(self):
        import json
        from copy import deepcopy
        from pathlib import Path
        from types import SimpleNamespace
        from wakfu_server import owned_story_attack_menu
        from wakfu_server.combat_fixed_actor_placement import bind_initial_directions
        from wakfu_server.combat_monster_world import spawn_group
        from wakfu_server.dungeon_encounters import room_members
        from wakfu_server.monsters import reference

        profiles = Path(__file__).parents[1] / "wakfu_server/maps/owned_story_profiles"
        config = json.loads(
            (profiles / "ohwymi-sanctuary-807.configuration.v2.json").read_text()
        )
        room = config["topology"]["rooms"][0]
        scene = room["encounter_scene"]
        (source,) = config["compiled_plan"]["rooms"][0]["monsters"]
        roster = [
            dict(
                ref_id=source["ref_id"],
                count=source["count"],
                min_level=source["native_min_level"],
                max_level=source["native_max_level"],
            )
        ]
        run = dict(
            status="active",
            instance_id=88,
            current_room=1,
            rooms=[dict(order=1, monsters=roster)],
        )
        (member,) = room_members(
            run,
            asset_map_id=807,
            group_id=500,
            anchor=tuple(room["anchor"]),
            geometry={"cells": [tuple(cell) for cell in room["cells"]]},
            fixed_actor_placements=scene["fixed_actor_placements"],
            configuration=config,
            select_level=lambda native, row: native["min_level"],
        )
        original = deepcopy(member)
        self.assertEqual(
            (member["ref"], member["fixed_actor_placement"]["direction"]), (3049, 3)
        )

        def direction(blob, *, appearance=3049, ref=3049, group=500, map_id=807):
            reader = Reader(blob)
            self.assertEqual(reader.number("B"), 11)
            reader.take(17)  # actor id, actor type and account id
            self.assertEqual(reader.text("H"), reference(ref)["name"])
            self.assertEqual(
                tuple(reader.number(kind) for kind in ("h", "i", "i", "h", "q")),
                (appearance, 4, 5, 0, map_id),
            )
            facing = reader.number("B")
            reader.take(1 + 5 + 11)  # position tail, visible level and fight fields
            if reader.number("B"):
                reader.take(2 * reader.number("H"))  # corpse world properties
            # The tooltip adds the visible breed as an extra actor if its row is missing.
            self.assertEqual(
                tuple(reader.number(kind) for kind in ("q", "H", "h", "h")),
                (group, 1, appearance, 115 if ref == 3049 else 1),
            )
            return facing

        runtime = SimpleNamespace(owned_scene_spawn_group=spawn_group)
        with patch.object(owned_story_attack_menu, "_active_room", return_value=None):
            opcode, body = owned_story_attack_menu.group_packets(
                runtime, [member], group_id=500
            )[0]
        self.assertEqual(opcode, 12608)
        packet = Reader(body)
        self.assertEqual(
            tuple(packet.number(k) for k in ("B", "B", "B", "q")),
            (0, 1, 1, member["id"]),
        )
        self.assertEqual(direction(packet.take(packet.number("H")), appearance=3022), 1)
        packet.finish()
        self.assertEqual(direction(world_actor(member, group_id=500, dead=True)), 3)
        summon = dict(member, id=901)
        self.assertEqual(
            direction(world_actor(summon, group_id=500, summon_identity=True)), 3
        )
        foreign = deepcopy(member)
        foreign["fixed_actor_placement"]["source"]["uri"] = "unrelated-placement"
        self.assertEqual(direction(world_actor(foreign, group_id=500)), 3)
        self.assertEqual(
            direction(world_actor(dict(member, instance_id=0), group_id=500)), 3
        )
        self.assertEqual(
            direction(world_actor(dict(member, map_id=805), group_id=500), map_id=805),
            3,
        )
        ordinary = dict(member)
        ordinary.pop("fixed_actor_placement")
        self.assertEqual(direction(world_actor(ordinary, group_id=500, direction=7)), 7)
        other = owned_instance(5525, 1, -901, map_id=807, instance_id=88, x=4, y=5, z=0)
        other["fixed_actor_placement"] = dict(
            member["fixed_actor_placement"], reference=5525
        )
        self.assertEqual(
            direction(
                world_actor(other, group_id=501, direction=7),
                appearance=5525,
                ref=5525,
                group=501,
            ),
            3,
        )

        fighter = SimpleNamespace(
            id=member["id"], controlled=False, position=(4, 5, 0), native_obstacle_id=1
        )
        fight = SimpleNamespace(
            id=50, actors={fighter.id: fighter}, _in_play=lambda actor: actor is fighter
        )
        bind_initial_directions(fight, scene, {fighter.id: member})
        self.assertEqual(fighter.direction, 3)
        self.assertEqual(
            direction(
                world_actor(
                    member,
                    group_id=500,
                    direction=fighter.direction,
                    fighter=fighter,
                    fight=fight,
                )
            ),
            3,
        )
        self.assertEqual(member, original)

    @staticmethod
    def summon_only_members(instance_id=0, id_start=8700):
        from wakfu_server.monsters import REFERENCES

        return [
            owned_instance(
                ref,
                REFERENCES[ref]["min_level"],
                -(id_start + index),
                map_id=1134,
                x=-7 + index,
                y=-7,
                z=-1,
                instance_id=instance_id,
            )
            for index, ref in enumerate((5373, 5403, 5404, 5373, 5374))
        ]

    def test_spawn_group_projects_legacy_public_roster_but_keeps_private_roster(self):
        from wakfu_server.combat_monster_world import spawn_group

        public = self.summon_only_members(id_start=8700)
        eligible = tuple(
            member for member in public if member["ref"] not in (5403, 5404)
        )

        def decode_rosters(packet, members):
            r = Reader(packet)
            self.assertEqual((r.number("B"), r.number("B")), (0, len(members)))
            decoded = []
            for member in members:
                self.assertEqual((r.number("B"), r.number("q")), (1, member["id"]))
                e = Reader(r.take(r.number("H")))
                e.number("B")
                e.number("q")
                e.number("B")
                e.number("q")
                e.text("H")
                e.number("h")
                e.take(20)  # position and visibility
                e.take(5 + 11 + 1)  # level, properties, fight and world props
                e.number("q")  # group ID
                count = e.number("H")
                decoded.append(
                    tuple((e.number("h"), e.number("h")) for _ in range(count))
                )
            r.finish()
            return decoded

        public_packet = spawn_group(public, group_id=870)
        expected_public = tuple((member["ref"], member["level"]) for member in eligible)
        self.assertEqual(
            decode_rosters(public_packet, eligible), [expected_public] * len(eligible)
        )

        private = self.summon_only_members(instance_id=37, id_start=8800)
        private_packet = spawn_group(private, group_id=880)
        expected_private = tuple((member["ref"], member["level"]) for member in private)
        self.assertEqual(
            decode_rosters(private_packet, private), [expected_private] * len(private)
        )

        blocked_packet = spawn_group([public[1], public[2]], group_id=881)
        self.assertEqual(blocked_packet, b"\x00\x00")
        with self.assertRaisesRegex(ValueError, "verified own NPC"):
            spawn_group([public[1], {**public[2], "map_id": 999}], group_id=882)

        # The native summon serializer remains available for these references.
        self.assertTrue(spawn_monster(public[1], group_id=883))

    def test_world_spawn_r_e_carries_each_native_direction(self):
        from protocol_codec import Reader

        npc = owned_instance(5525, 1, -200, map_id=1134, x=-10, y=-2, z=-1)
        for direction in range(8):
            with self.subTest(direction=direction):
                body = world_actor(npc, group_id=200, direction=direction)
                reader = Reader(body)
                self.assertEqual(reader.number("B"), 11)
                reader.number("q")
                reader.number("B")
                reader.number("q")
                reader.text("H")
                reader.number("h")
                x, y, z, map_id, encoded_direction, present = (
                    reader.number(kind) for kind in ("i", "i", "h", "q", "B", "B")
                )
                self.assertEqual(
                    (-10, -2, -1, 1134, direction, 0),
                    (x, y, z, map_id, encoded_direction, present),
                )
                reader.take(len(body) - reader.pos)
                reader.finish()

        for invalid in (True, -1, 8):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                world_actor(npc, group_id=200, direction=invalid)

    def test_console_large_identities_survive_native_wire_fields(self):
        # Actual !mob identities reported by the current client inspector. This
        # protects the i64 contract; it does not claim that UI picking succeeds.
        from wakfu_server.combat_monster_world import spawn_group

        for group_id in (2532662579537660980, 4498523304664558568):
            npc = owned_instance(5525, 1, -group_id, map_id=1134, x=-10, y=-2, z=-1)
            r = Reader(spawn_group([npc], group_id=group_id))
            self.assertEqual(
                (r.number("B"), r.number("B"), r.number("B"), r.number("q")),
                (0, 1, 1, -group_id),
            )
            e = Reader(r.take(r.number("H")))
            r.finish()
            self.assertEqual(
                (e.number("B"), e.number("q"), e.number("B"), e.number("q")),
                (11, -group_id, 1, -1),
            )
            e.text("H")
            e.number("h")
            e.take(20)
            e.take(5)
            e.take(11)
            e.take(1)
            self.assertEqual(e.number("q"), group_id)
            self.assertEqual(e.number("H"), 1)
            self.assertEqual((e.number("h"), e.number("h")), (5525, 1))

    def test_spawn_has_own_npc_identity_name_and_ref(self):
        npc = owned_instance(5525, 1, -200, map_id=1134, x=-7, y=-7, z=-1)
        body = spawn_monster(npc, group_id=200, name="Monstruo local")
        r = Reader(body)
        self.assertEqual(
            (r.number("B"), r.number("B"), r.number("B"), r.number("q")),
            (0, 1, 1, -200),
        )
        blob = r.take(r.number("H"))
        r.finish()
        e = Reader(blob)
        self.assertEqual(
            (e.number("B"), e.number("q"), e.number("B"), e.number("q")),
            (11, -200, 1, -1),
        )
        self.assertEqual((e.text("H"), e.number("h")), ("Monstruo local", 5525))
        self.assertEqual(
            tuple(e.number(t) for t in ("i", "i", "h", "q", "B", "B")),
            (-7, -7, -1, 1134, 3, 0),
        )
        self.assertEqual(e.number("B"), 1)
        self.assertEqual(len(blob), 114)
        with self.assertRaises(ValueError):
            world_actor({**npc, "ref": 999999}, group_id=200)
        with self.assertRaises(ValueError):
            world_actor({**npc, "hp": 999}, group_id=200)
        with self.assertRaises(ValueError):
            world_actor(npc, group_id=0)

    def test_mixed_group_resolves_individual_names_and_preserves_full_roster(self):
        from wakfu_server.combat_monster_world import spawn_group
        from wakfu_server.monsters import reference

        members = [
            owned_instance(
                ref,
                reference(ref)["min_level"],
                identity,
                map_id=1134,
                x=-7,
                y=-7,
                z=-1,
            )
            for ref, identity in ((5525, -200), (4168, -201))
        ]
        expected_roster = [(m["ref"], m["level"]) for m in members]
        # Repeated publication models join/return/respawn: names must not depend
        # on a previous serialization or on the leader's reference.
        for _ in range(2):
            r = Reader(spawn_group(members, group_id=200))
            self.assertEqual((r.number("B"), r.number("B")), (0, 2))
            for member, expected_name in zip(members, ("Wonejo", "Dragonito vivaz")):
                self.assertEqual((r.number("B"), r.number("q")), (1, member["id"]))
                e = Reader(r.take(r.number("H")))
                self.assertEqual(
                    (e.number("B"), e.number("q"), e.number("B"), e.number("q")),
                    (11, member["id"], 1, -1),
                )
                self.assertEqual(
                    (e.text("H"), e.number("h")), (expected_name, member["ref"])
                )
                e.take(20 + 5 + 11 + 1)
                self.assertEqual((e.number("q"), e.number("H")), (200, 2))
                self.assertEqual(
                    [(e.number("h"), e.number("h")) for _ in members], expected_roster
                )
            r.finish()

    def test_missing_name_is_not_replaced_with_debug_label_and_group_not_registered(
        self,
    ):
        from wakfu_server.combat_groups import Groups

        npc = owned_instance(5525, 1, -200, map_id=1134, x=-7, y=-7, z=-1)
        groups = Groups()
        with patch(
            "wakfu_server.combat_monster_world.reference", return_value={"name": ""}
        ):
            with self.assertRaises(ValueError):
                groups.register(1134, 0, 200, [npc])
        self.assertEqual(groups.available(1134, 0), [])
