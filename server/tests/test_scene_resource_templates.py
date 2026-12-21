"""Scene publication reuses only sealed initial resource projections."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from wakfu_server import combat_actor_snapshot as snapshots, monsters
from wakfu_server.application.world_publication import available_group_packets
from wakfu_server.combat_monster_world import spawn_group
from wakfu_server.combat_published_catalogs import PublishedStaticMapping


def member(identity=-1, level=1, ref=5525):
    return monsters.owned_instance(
        ref, level, identity, map_id=1134, x=identity, y=2, z=0
    )


class SceneResourceTemplateTests(unittest.TestCase):
    def test_owner_filtered_batch_keeps_bytes_and_verifies_every_member(self):
        runtime = SimpleNamespace(owned_scene_spawn_group=spawn_group)
        groups = [
            dict(key=(1134, 0, n), members=[member(-3 * n), member(-3 * n - 1, 2)])
            for n in (1, 2, 3)
        ]
        expected = [
            (12608, spawn_group(group["members"], group_id=group["key"][2]))
            for group in groups
        ]

        def publish():
            return list(
                available_group_packets(
                    runtime, SimpleNamespace(), dict(id=99, map_id=1134), groups
                )
            )

        profiles = snapshots.native_actor_catalog()["npc_profiles"]
        reads = []
        get = PublishedStaticMapping.__getitem__

        def trace(source, key):
            if source is profiles:
                reads.append(key)
            return get(source, key)

        with patch.object(PublishedStaticMapping, "__getitem__", trace):
            for count in (2, 4):
                self.assertEqual(publish(), expected)
                self.assertEqual(reads, ["5525"] * count)
            groups[-1]["members"][1]["hp"] += 1
            with self.assertRaisesRegex(ValueError, "verified own NPC"):
                publish()
            self.assertIsNone(monsters._SCENE_TEMPLATES.get())
            member()
            member()
            self.assertEqual(len(reads), 8)

    def test_bound_nested_scope_fresh_actor_and_validation(self):
        with patch.object(monsters, "_MAX_SCENE_TEMPLATES", 1):
            with monsters.scene_resource_templates():
                baseline = member()
                original = dict(baseline)
                baseline["hp"] = -1
                self.assertEqual(member(), original)
                second = member(-10, 2)
                templates = monsters._SCENE_TEMPLATES.get()
                self.assertEqual(len(templates), 1)
                self.assertEqual(
                    next(iter(templates.values())),
                    tuple(original[key] for key in ("hp", "max_hp", "ap", "mp", "wp")),
                )
                with monsters.scene_resource_templates():
                    self.assertEqual(monsters._SCENE_TEMPLATES.get(), {})
                    self.assertEqual(member(-10, 2), second)
                self.assertIs(monsters._SCENE_TEMPLATES.get(), templates)
                with self.assertRaisesRegex(ValueError, "actor ID"):
                    member(0)
                with self.assertRaisesRegex(ValueError, "monster level"):
                    member(level=True)
        self.assertEqual(member(-10, 2), second)

    def test_custom_provider_and_unsealed_catalog_never_hit_a_template(self):
        catalog = snapshots.native_actor_catalog()
        mutable = dict(catalog, npc_profiles={"5525": catalog["npc_profiles"]["5525"]})
        with monsters.scene_resource_templates():
            expected = member()
            # Another sealed collection in the same revision has a distinct
            # identity. The previous species must not mask a missing profile.
            other = dict(catalog, npc_profiles=catalog["characteristics"])
            with patch.object(snapshots, "native_actor_catalog", return_value=other):
                with self.assertRaisesRegex(ValueError, "Missing native NPC profile"):
                    member()
            with patch.object(snapshots, "native_actor_catalog", return_value=mutable):
                self.assertEqual(member(), expected)
                mutable["npc_profiles"].clear()
                with self.assertRaisesRegex(ValueError, "Missing native NPC profile"):
                    member()
            resources = snapshots.native_npc_creation_values(5525, 1)
            with patch.object(
                snapshots, "native_npc_creation_values", return_value=resources
            ) as provider:
                for hp in (111, 112):
                    resources[1]["current"] = hp
                    self.assertEqual(member()["hp"], hp)
                self.assertEqual(provider.call_count, 2)
            self.assertEqual(member(), expected)
