"""D144 Remington's bomb line with real player snapshots and native effects."""

import os
import unittest


@unittest.skipUnless(os.environ.get("WAKFU_DATABASE_URL"), "requires native catalog")
class RemingtonBombLineTests(unittest.TestCase):
    def fixture(self, second):
        from wakfu_server import monsters
        from wakfu_server.combat_actor_snapshot import initialize_fight_snapshots
        from wakfu_server.combat_global_pv_collections import (
            initialize_global_pv_collections,
        )
        from wakfu_server.combat_npc_initialization import _runtime
        from wakfu_server.combat_qi_surface_catalog import (
            native_qi_surface_provenance,
            native_qi_surfaces,
        )
        from wakfu_server.combat_state import Actor, Fight
        from wakfu_server.combat_timeline_snapshot import initialize
        from wakfu_server.combat_wire import arena
        from wakfu_server.equipment_stats import combat_resources, effective_character
        from wakfu_server.health import maximum

        center = (-89, -18, 8)
        boss = monsters.owned_instance(
            2018,
            178,
            -7,
            map_id=1250,
            instance_id=99,
            x=center[0],
            y=center[1],
            z=center[2],
            team=1,
        )
        characters, actors = {}, []
        wp = {-7: (boss["wp"], boss["wp"])}
        for uid, cell in enumerate(((-90, -18, 8), second), 1):
            if cell is None:
                continue
            player = effective_character(
                dict(
                    id=uid,
                    account_id=uid,
                    name=f"Player{uid}",
                    breed=15,
                    appearance=dict(sex=0, clothIndex=0),
                    level=180,
                    sex=0,
                    hp=maximum(15, 180),
                    map_id=1250,
                    instance_id=99,
                    x=cell[0],
                    y=cell[1],
                    z=cell[2],
                    builds={},
                    inventory_items=[],
                )
            )
            characters[uid] = player
            stats = combat_resources(player)
            wp[uid] = (stats["wp"], stats["wp"])
            actors.append(
                Actor(
                    uid,
                    0,
                    cell,
                    player["hp"],
                    stats["ap"],
                    stats["mp"],
                    stats["initiative"],
                    180,
                    uid,
                    True,
                    max_hp=player["max_hp"],
                    direction=5,
                )
            )
        placement = {0: {a.position for a in actors}, 1: {center}}
        actors.append(
            Actor(
                -7,
                1,
                center,
                boss["hp"],
                boss["ap"],
                boss["mp"],
                boss["initiative"],
                178,
                max_hp=boss["max_hp"],
                direction=5,
            )
        )
        cells = {(x, y, 8) for x in range(-91, -86) for y in range(-19, -15)}
        fight = Fight(100, actors, cells, placement)
        terrain = arena(
            1250,
            99,
            sorted(cells),
            placement,
            native_surfaces=native_qi_surfaces(1250),
            surface_indices={(x, y): 0 for x, y, z in cells},
        )
        fight.native_qi_snapshot = {
            name: terrain[name] for name in ("x", "y", "width", "height", "cell_masks")
        }
        fight.native_qi_surface_provenance = native_qi_surface_provenance(1250)
        initialize_global_pv_collections(
            fight, tuple(fight.actors), controller_registration=True
        )
        initialize_fight_snapshots(
            fight,
            characters=characters,
            monsters={-7: boss},
            wp_resources=wp,
            running_effects={i: () for i in fight.actors},
            initial_effect_uid=1,
        )
        fight.phase, fight.order = "active", list(fight.actors)
        initialize(fight, fight.order)
        fight.turn_id, fight.native_timeline_round = 1, 1
        fight.current.turn_count = 1
        fight.native_start_event_delivered = True
        factory, _ = _runtime({-7: boss}, 1, characters=characters)
        dispatcher, _ = factory(
            fight, {"native_retained_container": {"present": False}}
        )
        return fight, dispatcher, characters

    def test_only_aligned_bombs_remove_remington_immunity(self):
        from wakfu_server.combat_effect_dispatch import EffectInvocation
        from wakfu_server.combat_turn_boundary import (
            execute_turn_delivery,
            prepare_turn_delivery,
        )

        for second, aligned in (
            ((-87, -18, 8), True),
            ((-87, -17, 8), False),
            (None, False),
        ):
            with self.subTest(second=second):
                fight, dispatcher, players = self.fixture(second)
                boss = fight.actors[-7]

                def apply(effect, uid):
                    dispatcher.execute(
                        EffectInvocation(
                            effect,
                            1,
                            boss.id,
                            uid,
                            fight.actors[uid].position,
                            native_retained_container={"present": False},
                            native_explicit_target=True,
                            native_preselected_target=True,
                        )
                    )

                def marks():
                    return [
                        (s.target_id, s.caster_id)
                        for uid in players
                        for s in fight.actors[uid].state_ledger.entries
                        if s.reference == 7427
                    ]

                # Execute the original immunity and mark leaves without the HP gate.
                apply(335140, boss.id)
                for uid in players:
                    apply(335047, uid)
                expected = [(uid, boss.id) for uid in players]
                self.assertEqual(marks(), expected)
                (immunity,) = (
                    s.uid for s in boss.state_ledger.entries if s.reference == 7426
                )
                # The marked player's end-turn listener runs the four directions of 7436.
                boundary = prepare_turn_delivery(
                    fight, actor_id=1, phase="end", event_id=1002
                )
                execute_turn_delivery(dispatcher, boundary)
                self.assertEqual(
                    [
                        (e["source_id"], e["actor_id"])
                        for e in fight.events
                        if e.get("state_id") == 7436 and e["kind"] == "state_applied"
                    ],
                    [(boss.id, 1)],
                )
                self.assertEqual(marks(), expected)
                lines = [
                    (e["source_id"], e["level"])
                    for e in fight.events
                    if e.get("state_id") == 7410 and e["kind"] == "state_applied"
                ]
                self.assertEqual(lines, [(1, 2)] if aligned else [])
                # The boss consumes his glyph. The empty cell retains its own glyph.
                glyphs = [
                    (g["owner_id"], tuple(g["cell"]))
                    for g in fight.native_effect_areas.values()
                    if g["reference"] == 1734
                ]
                self.assertEqual(glyphs, [(1, (-88, -18, 8))] if aligned else [])
                removals = [
                    (e["actor_id"], e["uid"], e["source"])
                    for e in fight.events
                    if e["kind"] == "state_removed" and e["reference"] == 7426
                ]
                self.assertEqual(
                    removals, [(boss.id, immunity, "decurse321")] if aligned else []
                )
                self.assertEqual(
                    {s.reference for s in boss.state_ledger.entries},
                    {5599, 7422} if aligned else {5599, 7422, 7426},
                )
