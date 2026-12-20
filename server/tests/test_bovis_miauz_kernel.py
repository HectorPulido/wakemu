"""Native Bovis room 3 pass and death listeners in an isolated combat model."""

import os
import unittest


@unittest.skipUnless(
    os.environ.get("WAKFU_DATABASE_URL"), "requires read-only native catalog"
)
class BovisMiauzKernelTests(unittest.TestCase):
    def fixture(self):
        from wakfu_server import monsters
        from wakfu_server.combat_actor_snapshot import initialize_fight_snapshots
        from wakfu_server.combat_global_pv_collections import (
            initialize_global_pv_collections,
        )
        from wakfu_server.combat_qi_surface_catalog import (
            native_qi_surfaces,
            native_qi_surface_provenance,
        )
        from wakfu_server.combat_state import Actor, Fight
        from wakfu_server.combat_timeline_snapshot import initialize
        from wakfu_server.combat_wire import arena
        from wakfu_server.equipment_stats import effective_character, combat_resources
        from wakfu_server.health import maximum

        members, actors = {}, []
        placement = {0: set(), 1: set()}
        for identity, ref, team, position in (
            (-1, 3842, 0, (33, -12, 0)),
            (-2, 3840, 0, (34, -12, 0)),
            (-3, 3841, 0, (35, -12, 0)),
            (-4, 3854, 1, (33, -14, 0)),
        ):
            level = 25 if ref == 3854 else 26
            row = monsters.owned_instance(
                ref,
                level,
                identity,
                map_id=1002,
                instance_id=99,
                x=position[0],
                y=position[1],
                z=position[2],
                team=team,
            )
            members[identity] = row
            placement[team].add(position)
            actors.append(
                Actor(
                    identity,
                    team,
                    position,
                    row["hp"],
                    row["ap"],
                    row["mp"],
                    row["initiative"],
                    level,
                    max_hp=row["max_hp"],
                    direction=0,
                )
            )
        # Reproduce the solo encounter with a player alongside Mimi.
        character = effective_character(
            dict(
                id=7,
                account_id=3,
                name="Bovis opponent",
                appearance=dict(sex=0, clothIndex=0),
                breed=15,
                level=40,
                hp=maximum(15, 40),
                map_id=1002,
                instance_id=99,
                x=34,
                y=-14,
                z=0,
                sex=0,
                builds={},
                inventory_items=[],
            )
        )
        resources = combat_resources(character)
        placement[1].add((34, -14, 0))
        actors.append(
            Actor(
                7,
                1,
                (34, -14, 0),
                character["hp"],
                resources["ap"],
                resources["mp"],
                resources["initiative"],
                40,
                3,
                True,
                max_hp=character["max_hp"],
            )
        )
        cells = {(x, y, 0) for x in range(31, 37) for y in range(-15, -10)}
        fight = Fight(100, actors, cells, placement)
        terrain = arena(
            1002,
            99,
            sorted(cells),
            placement,
            surface_indices={(x, y): 0 for x, y, z in cells},
            native_surfaces=native_qi_surfaces(1002),
        )
        fight.native_qi_snapshot = {
            name: terrain[name] for name in ("x", "y", "width", "height", "cell_masks")
        }
        fight.native_qi_surface_provenance = native_qi_surface_provenance(1002)
        initialize_global_pv_collections(
            fight, tuple(fight.actors), controller_registration=True
        )
        initialize_fight_snapshots(
            fight,
            characters={7: character},
            monsters=members,
            wp_resources={
                7: (resources["wp"], resources["wp"]),
                **{i: (m["wp"], m["wp"]) for i, m in members.items()},
            },
            running_effects={i: () for i in fight.actors},
            initial_effect_uid=1,
        )
        fight.phase, fight.order = "active", list(fight.actors)
        initialize(fight, fight.order)
        fight.turn_id, fight.native_timeline_round = 1, 1
        return fight, members, {7: character}

    def test_miauz_passes_and_only_its_death_removes_the_two_trainers(self):
        from wakfu_server.combat_automatic_npc_turn import (
            requires_automatic_npc_turn_end,
        )
        from wakfu_server.combat_effect_dispatch import EffectInvocation
        from wakfu_server.combat_npc_initialization import _runtime
        from wakfu_server.combat_summon import (
            SummonSpecification,
            fresh_summon_insertion,
        )
        from wakfu_server.combat_summon_creation import NativeSummonBuilder
        from wakfu_server.combat_summon_initialization import summon_initializer

        fight, members, characters = self.fixture()
        self.assertEqual(fight.current.id, -1)
        self.assertEqual(fight.current.hp, 600)
        self.assertTrue(requires_automatic_npc_turn_end(fight, fight.current))
        fight.end_automatic_npc_turn(-1, fight.turn_id)
        self.assertEqual(fight.current.id, -2)
        self.assertFalse(requires_automatic_npc_turn_end(fight, fight.current))

        # Same native 3851 child as the 5506 cast, without a random species roll.
        factory, _ = _runtime(members, -2, characters=characters)
        spec = SummonSpecification(3851, 26, False, 5, 0, "caster", 1)
        actor, registration = NativeSummonBuilder(
            factory.summon_authority, initialize_states=summon_initializer(factory, [])
        )(fight, spec, -2, 185, (34, -13, 0))
        order, current = fresh_summon_insertion(fight, spec, caster_id=-2, actor_id=185)
        factory.summon_authority.register(
            fight, actor, registration, new_order=order, new_turn_index=current
        )
        factory, _ = _runtime(members, 7, characters=characters)
        dispatcher, _ = factory(
            fight, {"native_retained_container": {"present": False}}
        )

        def defeat(identity):
            target = fight.actors[identity]
            # Apply one installed damage leaf repeatedly without a scripted victory.
            for _ in range(48):
                if target.hp == 0:
                    break
                with fight.effect_resolution():
                    dispatcher.execute(
                        EffectInvocation(
                            8652,
                            20,
                            7,
                            identity,
                            target.position,
                            native_retained_container={"present": False},
                            native_explicit_target=True,
                            native_preselected_target=True,
                        )
                    )
            self.assertEqual(target.hp, 0)

        defeat(185)
        self.assertEqual([fight.actors[i].hp for i in (-1, -2, -3)], [600, 487, 354])
        self.assertEqual(fight.phase, "active", fight.events[-8:])
        self.assertTrue(
            any(
                e["kind"] == "state_applied"
                and e["state_id"] == 3959
                and e["level"] == 2
                for e in fight.events
            ),
            fight.events[-8:],
        )
        defeat(-1)
        self.assertEqual([fight.actors[i].hp for i in (-2, -3)], [0, 0])
        self.assertEqual(
            {
                e["generic_effect"]
                for e in fight.events
                if e["kind"] == "kill_hp_minimum_update" and e["hp_before"] > 0
            },
            {170713, 170723},
        )
        self.assertEqual((fight.phase, fight.winner), ("finished", 1))
