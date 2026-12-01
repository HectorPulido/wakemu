from unittest.mock import patch

from postgres_case import PostgresCase


class NogordPhase4SealProbe(PostgresCase):
    def test_paid_fire_hit_from_water_radiance_removes_water_seal(self):
        from native_paid_party_fixture import (
            NativePartyBuild,
            native_paid_party_fixture,
        )
        from native_recorded_instance_fixture import original_bootstrap_publication
        from native_supreme_paid_component_runtime import PaidComponentRuntime
        from wakfu_server import combat_encounter_roles as roles
        from wakfu_server.combat_effect_dispatch import (
            EffectDispatcher,
            EffectInvocation,
        )
        from wakfu_server.combat_execution_context import constructed_execution_context
        from wakfu_server.combat_hp_raw import set_hp_raw_current
        from wakfu_server.combat_geometry import published_geometry
        from wakfu_server.combat_supreme_scene_policies import resolve_supreme_scene
        from random import Random

        self.enterContext(patch.object(roles, "_database", return_value=self.store))
        roles._version.cache_clear()
        zone_cells = ((-9, 4, 0), (-3, 4, 0), (-3, -4, 0), (-9, -4, 0))
        aim_cells = ((-7, 1, 2), (-5, 1, 2), (-5, -1, 2), (-7, -1, 2))
        build = NativePartyBuild(
            19, 230, (5571, 5564, 5567, 5570, 5591), ((1, 58), (35, 1))
        )
        with original_bootstrap_publication():
            scene = resolve_supreme_scene(3433, published_geometry(1092))
            self.assertTrue(set(zone_cells) <= set(scene["cells"]))
            scene.update(reference=3433, level=200, anchor=zone_cells[0])
            scene["party_placement_cells"] = zone_cells
            center = (-6, 0, 2)
            from wakfu_server.combat_obstacle_condition import footprint

            scene["source"] = center
            scene["boss_footprint"] = frozenset(
                (x, y, center[2]) for x, y in footprint(center, 1)
            )
            # In a prepared phase-4 snapshot Nogord already occupies the center,
            # so its phase-1/2 central Confluence glyph is no longer present.
            scene["native_initial_glyphs"] = tuple(
                row
                for row in scene["native_initial_glyphs"]
                if row["reference"] != 1141
            )
            fight, characters, monsters, decks, *_ = native_paid_party_fixture(
                self.store,
                scene,
                (build,) * 4,
                zone_cells,
                name_prefix="nogord-seal",
                encounter_layout=scene,
                production_scene=True,
            )
        owner = next(iter(characters))

        def apply(ref):
            from wakfu_server.combat_server_spell import server_runtime

            boss = fight.actors[-200]
            factory, _ = server_runtime(
                characters[owner],
                monsters,
                decks[owner],
                action_id=500,
                critical=False,
                player_characters=characters,
                deck_blobs=decks,
                rng=Random(73),
            )
            dispatcher, _ = factory(
                fight, {"native_retained_container": {"present": False}}
            )
            with fight.effect_resolution():
                return dispatcher.execute(
                    EffectInvocation(
                        ref,
                        200,
                        -200,
                        -200,
                        boss.position,
                        native_context_hex=constructed_execution_context()
                        .payload()
                        .hex(),
                    )
                )

        for ref in (186471, 186463, 186506, 186489):
            with original_bootstrap_publication():
                self.assertTrue(apply(ref), ref)
        boss = fight.actors[-200]
        self.assertEqual(boss.position, (-6, 0, 2))
        from wakfu_server.combat.combat_qi_fight import current_registry

        registry = current_registry(fight)
        registered = {
            tuple(row["identity"]) for row in registry.slots if row is not None
        }
        for actor_id, cell in zip(characters, zone_cells):
            self.assertEqual(fight.actors[actor_id].position, cell)
            self.assertIn(("actor", actor_id), registered)
        self.assertIn(("actor", -200), registered)
        phase4_hp = boss.hp
        self.assertIn(
            (4529, 1), {(s.reference, s.level) for s in boss.state_ledger.entries}
        )

        # Each real paid hit starts from an independent prepared phase-4
        # snapshot. The player walks onto the native rune and back to a legal
        # firing line, so both Rayonnement and the 7x7 area marker are earned.
        actions = ((2, 5571, 186535, 186498, 186491),)  # water rune + fire damage
        rune_cells = ((-10, 4, 0), (-2, 4, 0), (-2, -4, 0), (-10, -4, 0))
        rayonnement = (4531, 4533, 4534, 4532)
        seen = []
        original = EffectDispatcher._execute_resolved

        def trace(dispatcher, invocation, **kwargs):
            result = original(dispatcher, invocation, **kwargs)
            if 186480 <= invocation.reference <= 186580:
                seen.append(invocation.reference)
            return result

        from wakfu_server.combat.combat_retained_runtime import (
            native_retained_condition_effects,
        )
        from copy import deepcopy

        for zone_index, spell, listener, removal_effect, marker in actions:
            actor_id = tuple(characters)[zone_index]
            source_cell = zone_cells[zone_index]
            aim_cell = aim_cells[zone_index]
            candidate = deepcopy(fight)
            candidate.turn_index = candidate.order.index(actor_id)
            candidate._begin_turn(record_event=False)
            runtime = PaidComponentRuntime(
                candidate, characters, monsters, decks, map_id=1092
            )
            runtime.runtime.turn_started(arm_deadline=False)
            actor = runtime.fight.actors[actor_id]
            self.assertEqual(actor.position, source_cell)
            to_rune = runtime.path_to(
                actor_id, lambda cell: cell == rune_cells[zone_index]
            )
            self.assertTrue(to_rune)
            self.assertTrue(runtime.player_move_prefix(actor_id, to_rune))
            back = runtime.path_to(actor_id, lambda cell: cell == source_cell)
            self.assertTrue(back)
            self.assertTrue(runtime.player_move_prefix(actor_id, back))
            actor = runtime.fight.actors[actor_id]
            self.assertIn(
                rayonnement[zone_index],
                {entry.reference for entry in actor.state_ledger.entries},
            )
            target_effects = {
                row[0] for row in native_retained_condition_effects(runtime.fight, -200)
            }
            self.assertIn(marker, target_effects)
            before = len(seen)
            with original_bootstrap_publication(), patch.object(
                EffectDispatcher, "_execute_resolved", trace
            ):
                result = runtime.cast(actor_id, spell, -200, aim_cell=aim_cell)
            candidate = runtime.fight
            triggered = tuple(seen[before:])
            self.assertIn(listener, triggered)
            self.assertIn(removal_effect, triggered)
            self.assertEqual(result["before"]["hp"], result["after"]["hp"])
            target_effects = {
                row[0] for row in native_retained_condition_effects(candidate, -200)
            }
            self.assertNotIn(marker, target_effects)
