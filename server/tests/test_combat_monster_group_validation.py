"""The native group encoder verifies each original actor once per publication."""

import struct
import unittest
from unittest.mock import patch

from wakfu_server import combat_monster_world as world
from wakfu_server.monsters import owned_instance, reference


class MonsterGroupValidationTests(unittest.TestCase):
    @staticmethod
    def roster(references, instance_id=0):
        return tuple(
            owned_instance(
                ref,
                reference(ref)["min_level"],
                -100 - index,
                map_id=1134,
                x=index - 7,
                y=-7,
                z=-1,
                instance_id=instance_id,
            )
            for index, ref in enumerate(references)
        )

    @staticmethod
    def standalone_packet(members):
        entries = []
        for member in members:
            body = world.world_actor(member, group_id=91, members=members, direction=5)
            entries.append(struct.pack(">BqH", 1, member["id"], len(body)) + body)
        return bytes((0, len(members))) + b"".join(entries)

    def test_each_original_member_verified_once_even_when_filtered(self):
        for refs, instance in (
            ((5525,), 0),
            ((5525, 4168, 5525), 0),
            ((5373, 5403, 5404, 5373), 0),
            ((5403, 5404), 0),
            ((5373, 5403, 5404, 5373), 81),
        ):
            with self.subTest(refs=refs, instance=instance):
                members = self.roster(refs, instance)
                visible = tuple(
                    m for m in members if instance or m["ref"] not in (5403, 5404)
                )
                expected = self.standalone_packet(visible)
                with patch.object(
                    world, "owned_instance", wraps=owned_instance
                ) as verify:
                    packet = world.spawn_group(iter(members), group_id=91, direction=5)
                self.assertEqual(packet, expected)
                self.assertEqual(
                    [call.args[2] for call in verify.call_args_list],
                    [member["id"] for member in members],
                )

    def test_every_publication_checks_excluded_members_and_ownership(self):
        first, excluded = self.roster((5373, 5403))
        world.spawn_group((first, excluded), group_id=91)
        for change in (
            dict(hp=excluded["hp"] + 1),
            dict(id=first["id"]),
            dict(id=123),
            dict(map_id=527),
            dict(instance_id=12),
            dict(environmental_world_action_only=False),
        ):
            with self.subTest(change=change):
                members = (first, dict(excluded, **change))
                with self.assertRaises(ValueError):
                    world.spawn_group(members, group_id=91)
                with self.assertRaises(ValueError):
                    world.world_actor(first, group_id=91, members=members)

    def test_standalone_actor_requires_its_own_verified_descriptor(self):
        (member,) = self.roster((5525,))
        # Equality alone cannot authorize a float alias for a native integer.
        alias = dict(member, x=float(member["x"]))
        self.assertEqual(alias, member)
        with self.assertRaises(ValueError):
            world.world_actor(alias, group_id=91, members=(member,))
        with self.assertRaises(ValueError):
            world.world_actor(member, group_id=91, members=(alias,))

    def test_replacement_actor_encoder_keeps_public_dispatch(self):
        member = dict(id=-42, ref=5525, instance_id=31)
        with patch.object(world, "world_actor", return_value=b"fixture") as encoder:
            packet = world.spawn_group([member], group_id=91)
        encoder.assert_called_once_with(
            member, group_id=91, direction=3, members=(member,), world_context=None
        )
        self.assertEqual(packet, struct.pack(">BBBqH", 0, 1, 1, -42, 7) + b"fixture")
