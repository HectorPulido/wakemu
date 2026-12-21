"""Compare native public NPC batches to the ordinary World serializer."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from wakfu_server import combat_monster_world as wire
from wakfu_server import spatial_native
from wakfu_server.application.world_publication import (
    WorldPublication,
    _scene_packets,
    available_group_packets,
)


def member(ref, level, actor_id, *, map_id, x, y, z, team=1, instance_id=0):
    return dict(
        ref=ref,
        level=level,
        id=actor_id,
        map_id=map_id,
        instance_id=instance_id,
        x=x,
        y=y,
        z=z,
        team=team,
        hp=42,
    )


class NativeNpcScenes(unittest.TestCase):
    def setUp(self):
        self.runtime = SimpleNamespace(STORE=None)
        self.runtime.owned_scene_spawn_group = WorldPublication(
            self.runtime
        ).owned_scene_spawn_group
        self.enterContext(patch.object(wire, "owned_instance", member))
        self.enterContext(
            patch.object(
                wire, "reference", side_effect=lambda ref: {"name": f"Ñá {ref}"}
            )
        )
        self.enterContext(patch.object(spatial_native, "KERNELS_ENABLED", True))
        self.groups = []
        for index in range(12):
            refs = (5403,) if index == 0 else (1, 5403, 6)
            members = [
                member(
                    ref,
                    10 + n,
                    -(1 << 63) + index * 3 + n,
                    map_id=1134,
                    x=-(1 << 31),
                    y=12,
                    z=-3,
                )
                for n, ref in enumerate(refs)
            ]
            self.groups.append(
                dict(key=(1134, 0, (1 << 63) - 1 - index), members=members)
            )
        self.groups[1]["members"][0]["environmental_world_action_only"] = True
        self.groups[2]["members"][2]["fixed_actor_placement"] = dict(
            reference=6,
            cell=[-(1 << 31), 12, -3],
            direction=7,
            source=dict(kind="original_native_marker", uri="test", sha256="a" * 64),
        )

    def python_packets(self, groups):
        with patch.object(spatial_native, "KERNELS_ENABLED", False):
            return _scene_packets(self.runtime, groups)

    def test_real_batch_is_byte_exact_after_owner_filtering(self):
        from wakfu_server.achievements import source_quest_encounters as quests

        owner_view = self.groups[:-1]
        expected = self.python_packets(owner_view)
        self.assertEqual(expected[0], (12608, b"\x00\x00"))
        from unittest.mock import MagicMock

        self.runtime.STORE = MagicMock()
        with patch.object(
            quests, "publication_candidates", return_value=True
        ), patch.object(
            quests, "visible_groups", return_value=owner_view
        ), patch.object(
            spatial_native, "kernel_call", wraps=spatial_native.kernel_call
        ) as native, patch.object(
            wire,
            "_encode_world_actor",
            side_effect=AssertionError("Unexpected fallback"),
        ):
            packets = available_group_packets(
                self.runtime, None, {"id": 7, "map_id": 1134}, self.groups
            )
            native.assert_not_called()
            self.assertEqual(tuple(packets), expected)
            self.assertEqual(native.call_count, 1)
            self.assertEqual(native.call_args.args, (130,))

    def test_small_private_special_and_substituted_publications_skip_rust(self):
        with patch.object(spatial_native, "kernel_call") as call:
            small = self.groups[:2]
            self.assertEqual(
                _scene_packets(self.runtime, small), self.python_packets(small)
            )
            for override in ({"instance_id": 37}, {"map_id": 943}):
                first = dict(self.groups[0]["members"][0], **override)
                self.assertIsNone(wire.public_scene_batch(None, [{"members": [first]}]))
            self.runtime.owned_scene_spawn_group = lambda members, group_id: b"fixture"
            self.assertEqual(
                _scene_packets(self.runtime, self.groups),
                ((12608, b"fixture"),) * len(self.groups),
            )
            call.assert_not_called()

    def test_unavailable_truncated_or_wrong_result_falls_back_as_a_whole(self):
        expected = self.python_packets(self.groups)
        for reply in (None, b"\x00", bytes(4), bytes.fromhex("00000001000000020000")):
            with self.subTest(reply=reply), patch.object(
                spatial_native, "kernel_call", return_value=reply
            ):
                self.assertEqual(_scene_packets(self.runtime, self.groups), expected)

    def test_ineligible_actor_still_requires_full_native_validation(self):
        self.groups[-1]["members"][1]["hp"] += 1
        with patch.object(spatial_native, "kernel_call") as call:
            with self.assertRaisesRegex(ValueError, "verified own NPC"):
                _scene_packets(self.runtime, self.groups)
            call.assert_not_called()
