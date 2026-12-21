"""Exact advisory reuse; real SDK/World paths with small sealed native inputs."""
from copy import deepcopy
import gc
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import weakref

from wakfu_server.wakia_bridge.wakfu_ai.bridge.jondo_los import casting_visible
from wakfu_server.wakia_bridge.wakfu_ai.bridge.jondo_los_cache import (
    AdvisoryLosCache,
    cache_for_oracle,
)
from wakfu_server import native_catalog, prepared_los, combat_native_los_ray as ray
from wakfu_server import combat_input_observation as observation
from wakfu_server.combat_los_geometry import prepare_los_geometry
from wakfu_server.combat_obstacle_condition import footprint


REVISION = "a" * 64


@unittest.skipUnless(
    hasattr(ray, "sealed_generation"), "Requires staged native static seal"
)
class AdvisoryLosCacheTests(unittest.TestCase):
    def setUp(self):
        if (
            self._testMethodName
            == "test_real_snapshot_cache_hits_still_reject_a_changed_native_source"
        ):
            # The real snapshot imports combat packet and entity definitions.
            # Load those before installing the LOS-only catalog below.
            from server.tests import test_wakia_bridge
            from wakfu_server import combat_ordinary_authority

            self.bridge_tests = test_wakia_bridge
        ray.topology_columns.cache_clear()
        ray.ray_program.cache_clear()
        ray.static_ray.cache_clear()
        self.program = dict(
            schema="native-Sf-bfZ-int-v1",
            instructions=[
                ["aload", 0],
                ["constant", 2147483647],
                ["putfield", "bnU"],
                ["aload", 0],
                ["constant", 0],
                ["constant", 0],
                ["constant", 0],
                ["invokevirtual", "m"],
                ["aload", 0],
                ["constant", 1],
                ["constant", 0],
                ["constant", 0],
                ["invokevirtual", "m"],
                ["aload", 0],
                ["invokevirtual", "bfX"],
                ["ireturn"],
            ],
        )

        def read(name):
            if name == "native-los-ray-program.json":
                return json.dumps(self.program).encode()
            map_id = int(name.rsplit("/", 1)[1].split(".")[0])
            return json.dumps(
                dict(
                    schema="native-Sf-Vz-columns-v1",
                    map_id=map_id,
                    columns=[
                        [x, y, [[0, 0, True]]]
                        for x in range(-1, 7)
                        for y in range(-1, 3)
                    ],
                )
            ).encode()

        for patched in (
            patch.object(native_catalog, "read_published_bytes", side_effect=read),
            patch.object(native_catalog, "release", return_value=REVISION),
            patch.object(native_catalog, "_exists", return_value=True),
            patch.object(prepared_los, "published_columns", return_value=None),
        ):
            patched.start()
            self.addCleanup(patched.stop)

        def actor(identity, position):
            return SimpleNamespace(
                id=identity,
                hp=100,
                ap=6,
                position=position,
                physical_radius=0,
                native_los_height=6,
                native_obstacle_id=identity - 1,
            )

        self.fight = SimpleNamespace(
            actors={
                1: actor(1, (0, 0, 0)),
                2: actor(2, (3, 0, 0)),
                3: actor(3, (2, 1, 0)),
            },
            walkable={
                (x, y, z) for x in range(-1, 7) for y in range(-1, 3) for z in (0, 1)
            },
            native_qi_visibility_ignored_slots=[],
            native_los_ignored_affiliations=frozenset(),
        )
        self.cache = AdvisoryLosCache(catalog_revision=REVISION)

    def read(self, *, cache=True, map_id=17, target=None, prepared=True):
        fight = self.fight
        token = prepare_los_geometry(map_id, fight.walkable) if prepared else object()
        bodies = {
            actor.id: footprint(actor.position, actor.physical_radius)
            for actor in fight.actors.values()
            if actor.hp > 0
        }
        return casting_visible(
            map_id,
            fight.actors[1].position,
            fight.actors[2].position if target is None else target,
            fight,
            blocking_footprints=bodies,
            prepared_geometry=token,
            advisory_cache=self.cache if cache else None,
        )

    def test_positive_hp_ap_changes_reuse_exact_fact_with_fresh_prepared_terrain(self):
        self.assertTrue(self.read())
        first = self.cache.metrics()
        self.fight.actors[2].hp -= 1
        self.fight.actors[1].ap -= 2
        self.assertTrue(self.read())
        self.assertEqual(self.cache.metrics()["hits"], first["hits"] + 1)
        self.assertEqual(self.cache.metrics()["misses"], first["misses"])
        self.assertEqual(self.read(), self.read(cache=False))

    def test_movement_radius_and_world_slot_exclusions_are_fresh(self):
        self.assertTrue(self.read())
        self.fight.actors[3].position = (1, 0, 0)
        self.assertFalse(self.read())
        self.assertFalse(self.read())  # Measured false is a reusable Boolean.
        self.fight.native_los_ignored_affiliations = frozenset({2})
        self.assertTrue(self.read())
        self.fight.native_los_ignored_affiliations = frozenset()
        self.fight.actors[3].position = (1, 1, 0)
        self.fight.actors[3].physical_radius = 1
        self.assertFalse(self.read())
        self.assertEqual(self.read(), self.read(cache=False))

    def test_cast_ignored_slots_and_qk_byte_change_invalidate(self):
        self.fight.actors[3].position = (1, 0, 0)
        self.assertFalse(self.read())
        self.fight.native_qi_visibility_ignored_slots = [2]
        self.assertTrue(self.read())
        misses = self.cache.metrics()["misses"]
        self.fight.actors[3].native_obstacle_id = 4
        self.assertFalse(self.read())
        self.assertEqual(self.cache.metrics()["misses"], misses + 1)

    def test_roster_death_resurrection_floor_and_heights_invalidate(self):
        self.assertTrue(self.read())
        for actor, field, value in (
            (3, "hp", 0),
            (3, "hp", 100),
            (1, "native_los_height", 12),
            (2, "position", (3, 0, 1)),
        ):
            before = self.cache.metrics()["misses"] + self.cache.metrics()["hits"]
            setattr(self.fight.actors[actor], field, value)
            self.assertEqual(self.read(), self.read(cache=False))
            # Returning to an EXACT previously observed semantic roster may
            # reuse that earlier fact; a dead roster cannot reuse a live key.
            self.assertEqual(
                self.cache.metrics()["misses"] + self.cache.metrics()["hits"],
                before + 1,
            )

    def test_target_body_side_uses_fresh_height_and_ambiguity_rejects_before_lookup(
        self,
    ):
        self.fight.actors[2].physical_radius = 1
        before = deepcopy(vars(self.fight.actors[2]))
        self.assertTrue(self.read(target=(4, 0, 0)))
        self.assertEqual(vars(self.fight.actors[2]), before)
        misses = self.cache.metrics()["misses"]
        self.fight.actors[2].native_los_height = 15
        self.assertTrue(self.read(target=(4, 0, 0)))
        self.assertEqual(self.cache.metrics()["misses"], misses + 1)
        self.fight.actors[3].position = (4, 0, 0)
        with self.assertRaisesRegex(ValueError, "unambiguous target body"):
            self.read(target=(4, 0, 0))

    def test_terrain_change_map_and_static_program_generation_never_reuse_stale_fact(
        self,
    ):
        self.assertTrue(self.read())
        self.fight.walkable.remove((1, 0, 0))
        self.fight.walkable.remove((1, 0, 1))
        self.assertFalse(self.read())
        misses = self.cache.metrics()["misses"]
        self.assertFalse(self.read(map_id=18))
        self.assertEqual(self.cache.metrics()["misses"], misses + 1)
        self.program["instructions"] = [["constant", 0], ["ireturn"]]
        ray.ray_program.cache_clear()
        ray.static_ray.cache_clear()
        self.assertFalse(self.read())
        self.assertEqual(self.cache.metrics()["misses"], misses + 2)

    def test_mutable_unknown_static_proof_and_unknown_terrain_bypass(self):
        self.assertTrue(self.read())
        actual = ray.topology_columns(17)
        with patch.object(ray, "topology_columns", return_value=dict(actual)):
            before = self.cache.metrics()["bypasses"]
            self.assertTrue(self.read())
            self.assertEqual(self.cache.metrics()["bypasses"], before + 1)
        before = self.cache.metrics()["bypasses"]
        self.assertTrue(self.read(prepared=False))
        self.assertEqual(self.cache.metrics()["bypasses"], before + 1)

    def test_capture_and_replay_bypass_with_equivalent_catalog_evidence(self):
        self.assertTrue(self.read())
        before = self.cache.metrics()["hits"]
        with observation.observe_combat_inputs() as cached_capture:
            self.assertTrue(self.read())
        with observation.observe_combat_inputs() as ordinary_capture:
            self.assertTrue(self.read(cache=False))
        self.assertEqual(cached_capture.snapshot(), ordinary_capture.snapshot())
        token = observation._replaying.set(object())
        try:
            self.assertTrue(self.read())
        finally:
            observation._replaying.reset(token)
        self.assertEqual(self.cache.metrics()["hits"], before)

    def test_native_errors_are_not_cached_as_false(self):
        self.fight.actors[1].native_los_height = None
        for _ in range(2):
            with self.assertRaises(ValueError):
                self.read()
        self.assertEqual(self.cache.metrics()["rays"], 0)
        self.assertEqual(self.cache.metrics()["misses"], 2)

    def test_session_miss_keeps_world_validation_and_every_hit_checks_live_terrain(
        self,
    ):
        from wakfu_server import combat_los_geometry

        session = self.cache.snapshot_session()
        prepared = prepare_los_geometry(17, self.fight.walkable)
        bodies = {
            a.id: footprint(a.position, a.physical_radius)
            for a in self.fight.actors.values()
        }

        def query(target):
            return casting_visible(
                17,
                (0, 0, 0),
                target,
                self.fight,
                blocking_footprints=bodies,
                prepared_geometry=prepared,
                advisory_cache=session,
            )

        with patch.object(
            combat_los_geometry,
            "prepared_permitted_xy",
            wraps=combat_los_geometry.prepared_permitted_xy,
        ) as checked:
            self.assertTrue(query((3, 0, 0)))
            before = checked.call_count
            self.assertTrue(
                query((4, 0, 0))
            )  # MISS: unchanged World reader validates it.
            self.assertEqual(checked.call_count, before + 1)
            before = checked.call_count
            self.assertTrue(
                query((3, 0, 0))
            )  # Pending HIT: still one fresh proof check.
            self.assertEqual(checked.call_count, before + 1)
        self.assertEqual(self.cache.metrics()["rays"], 0)
        session.publish()
        self.assertEqual(self.cache.metrics()["rays"], 2)
        session = self.cache.snapshot_session()
        self.assertTrue(query((3, 0, 0)))
        self.fight.walkable.remove((1, 0, 0))
        self.fight.walkable.remove((1, 0, 1))
        self.assertFalse(
            query((3, 0, 0))
        )  # Cached key alone cannot grant a stale clear.
        session.publish()
        self.fight.walkable.update({(1, 0, 0), (1, 0, 1)})
        self.assertTrue(self.read())  # Failed HIT did not overwrite the old true fact.

    def test_distinct_oracles_share_verified_cache_only_in_one_shared_turn(self):
        from wakfu_server.wakia_bridge.wakfu_ai.planning.turn_continuation import scope

        source = dict(
            fightInstanceId="abc",
            fightId=1,
            actorId=7,
            turnId=3,
            catalogRevision=REVISION,
        )
        with scope(publication_required=True):
            first = cache_for_oracle(object(), source)
            self.assertIsNotNone(first)
            self.assertIs(first, cache_for_oracle(object(), source))
            self.assertIsNot(first, cache_for_oracle(object(), dict(source, actorId=8)))
        with scope(publication_required=True):
            self.assertIsNot(first, cache_for_oracle(object(), source))
        self.assertIsNone(cache_for_oracle(object(), source))

    def test_static_evidence_is_requested_even_after_a_boolean_hit(self):
        self.read()
        self.read()
        observed = []
        bodies = {
            actor.id: footprint(actor.position, actor.physical_radius)
            for actor in self.fight.actors.values()
        }
        casting_visible(
            17,
            self.fight.actors[1].position,
            self.fight.actors[2].position,
            self.fight,
            blocking_footprints=bodies,
            prepared_geometry=prepare_los_geometry(17, self.fight.walkable),
            advisory_cache=self.cache,
            static_rays_observer=observed.append,
        )
        self.assertTrue(observed)

    def test_private_weak_owner_turn_scope_and_ray_context_memory_bounds(self):
        class Owner:
            pass

        owner = Owner()
        source = dict(
            fightInstanceId="private",
            fightId=1,
            actorId=1,
            turnId=1,
            catalogRevision=REVISION,
        )
        first = cache_for_oracle(owner, source)
        self.assertIs(first, cache_for_oracle(owner, source))
        changed = dict(source, turnId=2)
        self.assertIsNot(first, cache_for_oracle(owner, changed))
        owner_ref = weakref.ref(owner)
        del owner
        gc.collect()
        self.assertIsNone(owner_ref())
        self.cache = AdvisoryLosCache(
            catalog_revision=REVISION, max_rays=3, max_contexts=2, max_units=100
        )
        for x in (2, 3, 4, 5):
            self.fight.actors[3].position = (x, 1, 0)
            self.read()
        self.assertLessEqual(self.cache.metrics()["contexts"], 2)
        self.assertLessEqual(self.cache.metrics()["rays"], 3)
        self.assertLessEqual(self.cache.metrics()["units"], 100)
        for target in ((3, 0, 0), (4, 0, 0), (5, 0, 0), (6, 0, 0)):
            self.read(target=target)
        self.assertEqual(self.cache.metrics()["rays"], 3)
        self.assertLessEqual(self.cache.metrics()["contexts"], 2)

    def _point_scene(self):
        from wakfu_server.combat_state import Actor, Fight

        # Consume both synthetic probe results so the VM can validate the
        # program's stack before comparing native batches with scalar rays.
        instructions = []
        for row in self.program["instructions"]:
            instructions.append(row)
            if row == ["invokevirtual", "m"]:
                instructions.append(["istore", 7])
        self.program["instructions"] = instructions

        fight = Fight.__new__(Fight)
        fight.__dict__.update(vars(self.fight))
        fight.walkable = frozenset(fight.walkable)
        fight.actors = {}
        for identity, item in self.fight.actors.items():
            actor = Actor.__new__(Actor)
            actor.__dict__.update(vars(item))
            fight.actors[identity] = actor
        return fight, prepare_los_geometry(17, fight.walkable)

    def test_forward_batch_matches_scalar_and_rechecks_each_new_origin(self):
        from wakfu_server.wakia_bridge.wakfu_ai.bridge.jondo_los_cache import (
            forward_visibility,
        )

        fight, token = self._point_scene()
        targets = [(x, 0, 0) for x in range(-1, 7)]
        origin = fight.actors[1].position

        def batch():
            session = self.cache.snapshot_session()
            bodies = {
                i: footprint(a.position, a.physical_radius)
                for i, a in fight.actors.items()
                if a.hp > 0
            }
            actual = forward_visibility(
                session, 17, origin, targets, fight, bodies, token
            )
            for target, value in actual.items():
                self.assertIs(
                    value,
                    casting_visible(
                        17,
                        origin,
                        target,
                        fight,
                        blocking_footprints=bodies,
                        prepared_geometry=token,
                    ),
                )
            session.publish()
            return actual

        from wakfu_server import combat_los_kernel

        with patch.object(combat_los_kernel, "forward", return_value=None):
            self.assertEqual(len(batch()), len(targets))
        with patch.object(combat_los_kernel, "forward") as skipped:
            self.assertEqual(len(batch()), len(targets))
            skipped.assert_not_called()
        self.assertEqual(self.cache.metrics()["hits"], len(targets))
        fight.actors[3].position = (1, 0, 0)
        self.assertEqual(len(batch()), len(targets))
        self.assertEqual(self.cache.metrics()["hits"], len(targets))
        fight.native_qi_visibility_ignored_slots.append(2)
        self.assertEqual(len(batch()), len(targets))
        self.assertEqual(self.cache.metrics()["hits"], len(targets))
        fight.actors[2].position = (3, 0, 1)
        self.assertNotIn((3, 0, 0), batch())
        fight.actors[3].position = (3, 0, 0)
        self.assertEqual(batch(), {})
        fight.actors[3].position = (2, 1, 0)
        fight.actors[3].physical_radius = 1
        self.assertEqual(batch(), {})
        fight.actors[3].physical_radius = 0
        with patch("wakfu_server.combat_los.authoritative_visible") as custom:
            self.assertEqual(batch(), {})
            custom.assert_not_called()
        fight.walkable = set(fight.walkable)
        self.assertEqual(batch(), {})

    def test_reverse_batch_moves_only_the_endpoint_and_rechecks_blockers(self):
        from wakfu_server.wakia_bridge.wakfu_ai.bridge.jondo_los_cache import (
            forward_visibility,
        )

        fight, token = self._point_scene()
        traveler, attacker, other = fight.actors.values()
        reachable = [(x, 0, 0) for x in range(-1, 7)]
        session = self.cache.snapshot_session()

        def batch(origin, *, compare=True):
            traveler.position = origin
            bodies = {
                a.id: footprint(a.position, a.physical_radius)
                for a in fight.actors.values()
            }
            reverse = {}
            forward_visibility(
                session,
                17,
                origin,
                reachable[:4],
                fight,
                bodies,
                token,
                threats={attacker.position},
                reachable=reachable,
                reverse=reverse,
            )
            if compare:
                self.assertEqual(
                    reverse,
                    {
                        attacker.position: casting_visible(
                            17,
                            attacker.position,
                            origin,
                            fight,
                            blocking_footprints=bodies,
                            prepared_geometry=token,
                        )
                    },
                )
            return reverse.get(attacker.position)

        # The program probes (0,0) and (1,0) unless they are endpoints.
        # Neither the initial nor any hypothetical point remains behind.
        with patch.object(ray, "forward_points", wraps=ray.forward_points) as grouped:
            self.assertTrue(batch((0, 0, 0)))
            self.assertTrue(batch((1, 0, 0)))
            self.assertTrue(batch((4, 0, 0)))
            self.assertEqual(grouped.call_count, 1)
            self.assertNotIn(attacker.position, grouped.call_args.args[4])
            self.assertNotIn((0, 0), grouped.call_args.args[6])
            other.position = (1, 0, 0)
            self.assertFalse(batch((4, 0, 0)))
            fight.native_los_ignored_affiliations = frozenset(
                {other.native_obstacle_id}
            )
            self.assertTrue(batch((4, 0, 0)))
            fight.native_los_ignored_affiliations = frozenset()
            fight.native_qi_visibility_ignored_slots = [other.native_obstacle_id]
            self.assertTrue(batch((5, 0, 0)))
            self.assertEqual(grouped.call_count, 4)
            attacker.native_los_height = 9
            self.assertTrue(batch((5, 0, 0)))
            self.assertEqual(grouped.call_count, 5)
            self.assertIsNone(batch((1, 0, 0), compare=False))
            other.physical_radius = 1
            self.assertIsNone(batch((5, 0, 0), compare=False))
            self.assertEqual(grouped.call_count, 5)

        other.physical_radius = 0
        session.publish()
        session = self.cache.snapshot_session()
        with patch.object(ray, "forward_points", return_value=None) as unavailable:
            self.assertTrue(batch((5, 0, 0)))
            unavailable.assert_not_called()
            self.assertTrue(batch((6, 0, 0)))
            unavailable.assert_called_once()

    def test_paired_forward_visibility_validates_handles_heights_and_results(self):
        from wakfu_server import combat_los_kernel as kernel, spatial_native

        token = ray.sealed_generation(17)
        origin, target = (0, 0, 32767), (4, 0, 32767)
        with patch.object(spatial_native, "KERNELS_ENABLED", True), patch.object(
            kernel, "_lookup", return_value=42
        ), patch.object(spatial_native, "kernel_call") as call:

            def run(height=6, target_height=9, generation=token):
                return ray.forward_points(
                    17, generation, origin, height, {target: target_height}, b"", []
                )

            for height, other in ((None, 6), (-3, 6), (6, 128), (6, True)):
                self.assertIsNone(run(height, other))
            self.assertIsNone(run(generation=object()))
            call.assert_not_called()
            for malformed in (None, b"", b"\x02", b"\x00\x01"):
                call.return_value = malformed
                self.assertIsNone(run())
            call.return_value = b"\x01"
            self.assertEqual(run(), {target: True})
            self.assertEqual(call.call_args.args, (102,))
            self.assertEqual(call.call_args.kwargs["integers"], (42, 0, 0, -32765))
            self.assertEqual(
                kernel._ENDPOINT.unpack(call.call_args.kwargs["buffers"][0]),
                (4, 0, 32767, -32762),
            )

    def test_real_snapshot_cache_hits_still_reject_a_changed_native_source(self):
        from wakfu_server.wakia_bridge.wakfu_ai.bridge.jondo_snapshot import (
            build_snapshot,
        )

        class Owner:
            pass

        original, _, _ = self.bridge_tests.JondoSnapshotLosTests().fixture()
        owner = Owner()
        owner.__dict__.update(vars(original))
        owner.state_identity = lambda runtime: owner.identity
        mutation = [False]
        source = dict(
            fightInstanceId="private-snapshot",
            fightId=7,
            actorId=1,
            turnId=1,
            catalogRevision=REVISION,
            nativeIdentity="source",
        )

        def baseline(oracle):
            if mutation[0]:
                oracle.identity = "changed-after-baseline"
            return dict(source)

        with patch(
            "wakfu_server.wakia_bridge.wakfu_ai.bridge.jondo_snapshot.source",
            side_effect=baseline,
        ), patch(
            "wakfu_server.wakia_bridge.wakfu_ai.bridge.jondo_snapshot.effective_affiliation",
            side_effect=lambda f, a: a.team,
        ), patch(
            "wakfu_server.combat_tackle_movement.movement_tackle_cost",
            return_value=(0, 0),
        ):
            first = build_snapshot(owner)
            self.assertTrue(first["board"]["lineOfSight"])
            cache = cache_for_oracle(owner, source)
            mutation[0] = True
            with self.assertRaisesRegex(ValueError, "Native source changed"):
                build_snapshot(owner)
            self.assertGreater(cache.metrics()["hits"], 0)
            cold = Owner()
            cold.__dict__.update(vars(original))
            cold.state_identity = lambda runtime: cold.identity
            with self.assertRaisesRegex(ValueError, "Native source changed"):
                build_snapshot(cold)
            self.assertEqual(cache_for_oracle(cold, source).metrics()["rays"], 0)


if __name__ == "__main__":
    unittest.main()
