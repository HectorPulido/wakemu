"""D95 Disc, clock-owned glyphs and Timely on the native platform."""

import os
import struct
import unittest

PLAYER, OWNER, BOSS = 50, 1, -100
CLOCK = (-1, -113, 8)
TIMELY = (-3, -113, 8)
ROSTER = (
    (3398, 178, -1, -119),
    (3396, 168, -8, -112),
    (3396, 168, -6, -112),
    (3395, 162, -7, -111),
    (3395, 162, -7, -113),
    (3397, 164, -8, -110),
    (3397, 164, -8, -114),
)


@unittest.skipUnless(os.environ.get("WAKFU_DATABASE_URL"), "requires native catalog")
class VertoxClockRuntimeTests(unittest.TestCase):
    def ready(self):
        from wakfu_server import monsters
        from wakfu_server.combat_actor_snapshot import initialize_fight_snapshots
        from wakfu_server.combat_encounter_roles import EncounterRoles
        from wakfu_server.combat_geometry import published_geometry
        from wakfu_server.combat_global_pv_collections import (
            initialize_global_pv_collections,
        )
        from wakfu_server.combat_qi_surface_catalog import (
            native_qi_surface_provenance,
            native_qi_surfaces,
        )
        from wakfu_server.combat_ready import prepare_ready
        from wakfu_server.combat_server_spell import prepare_server_initialization
        from wakfu_server.combat_state import Actor, Fight
        from wakfu_server.combat_wire import arena
        from wakfu_server.equipment_stats import combat_resources, effective_character
        from wakfu_server.health import maximum
        from wakfu_server.spells import encode_deck

        player = effective_character(
            dict(
                id=PLAYER,
                account_id=OWNER,
                name="Player",
                breed=19,
                level=210,
                appearance=dict(sex=0, clothIndex=0),
                sex=0,
                hp=maximum(19, 210),
                map_id=916,
                instance_id=99,
                x=-1,
                y=-109,
                z=8,
                builds={},
                inventory_items=[],
            )
        )
        stats = combat_resources(player)
        wp = {PLAYER: (stats["wp"], stats["wp"])}
        actors = [
            Actor(
                PLAYER,
                1,
                (-1, -109, 8),
                player["hp"],
                stats["ap"],
                stats["mp"],
                80,
                210,
                OWNER,
                True,
                max_hp=player["max_hp"],
                direction=5,
            )
        ]
        mobs = {}
        for index, (ref, level, x, y) in enumerate(ROSTER):
            uid = BOSS - index
            mob = mobs[uid] = monsters.owned_instance(
                ref,
                level,
                uid,
                map_id=916,
                instance_id=99,
                x=x,
                y=y,
                z=8,
                team=0,
            )
            wp[uid] = (mob["wp"], mob["wp"])
            actors.append(
                Actor(
                    uid,
                    0,
                    (x, y, 8),
                    mob["hp"],
                    mob["ap"],
                    mob["mp"],
                    mob["initiative"],
                    level,
                    max_hp=mob["max_hp"],
                    direction=3,
                )
            )
        placement = {0: {a.position for a in actors[1:]}, 1: {actors[0].position}}
        cells = {
            cell
            for cell in published_geometry(916).cells
            if -9 <= cell[0] <= 7 and -121 <= cell[1] <= -105
        } | {CLOCK}
        fight = Fight(3599, actors, cells, placement)
        fight.native_encounter_roles = EncounterRoles(
            "wakemu-vertox-player1-npc0-v1",
            "wakemu-reconstructed-vertox-native-clock-team-contract",
            916,
            tuple(sorted(row[0] for row in ROSTER)),
            1,
            0,
        ).record()
        terrain = arena(
            916,
            99,
            sorted(cells),
            placement,
            native_surfaces=native_qi_surfaces(916),
            surface_indices={(x, y): 0 for x, y, z in cells},
        )
        fight.native_qi_snapshot = {
            name: terrain[name] for name in ("x", "y", "width", "height", "cell_masks")
        }
        fight.native_qi_surface_provenance = native_qi_surface_provenance(916)
        initialize_global_pv_collections(
            fight, tuple(fight.actors), controller_registration=True
        )
        initialize_fight_snapshots(
            fight,
            characters={PLAYER: player},
            monsters=mobs,
            wp_resources=wp,
            running_effects={uid: () for uid in fight.actors},
            initial_effect_uid=1,
        )
        deck = encode_deck([5571], (), -1)

        def initialize(preview, action):
            return prepare_server_initialization(
                player,
                mobs,
                preview,
                OWNER,
                deck,
                action_id=action,
                fight_start=True,
                before_fight_start=lambda current: current.finalize_initial_turn(),
            )

        fight, _, _ = prepare_ready(
            fight,
            OWNER,
            True,
            initialize=initialize,
            stats_serializer=lambda a: b"base",
            effects_serializer=lambda: b"\0\0",
        )
        return fight, player, mobs, deck

    def test_disc_activates_the_clock_then_timely_allows_damage_to_vertox(self):
        from wakfu_server.combat_expiration_boundary import collect_expiration_due
        from wakfu_server.combat_resource_pa_notifications import (
            set_resource_current,
            set_resource_maximum,
        )
        from wakfu_server.combat_server_spell import (
            prepare_server_spell,
            prepare_server_turn_end,
            prepare_server_turn_start,
        )

        fight, player, mobs, deck = self.ready()

        def disc(current, target, action):
            return prepare_server_spell(
                struct.pack(">qqiih", PLAYER, (PLAYER << 32) | 5571, *target),
                player,
                mobs,
                current,
                OWNER,
                deck,
                action_id=action,
                line_of_sight=lambda *args: True,
                critical=False,
            ).fight

        self.assertEqual(fight.current.id, BOSS)
        fight.server_move(
            BOSS, [(-2, -119, 8), (-3, -119, 8), (-3, -118, 8), (-3, -117, 8)]
        )
        fight, _ = prepare_server_turn_end(
            player, mobs, fight, deck, actor_id=BOSS, action_id=15
        )
        fight._advance()
        fight, _ = prepare_server_turn_start(
            player,
            mobs,
            fight,
            deck,
            actor_id=PLAYER,
            action_id=16,
            area_callbacks=True,
        )
        for stat, value in ((3, 7), (2, 8)):
            set_resource_maximum(fight, fight.current, stat, value)
            set_resource_current(fight, fight.current, stat, value)
        fight.move(
            OWNER, PLAYER, [(-1, -110, 8), (-1, -111, 8), (-2, -111, 8), (-3, -111, 8)]
        )
        fight = disc(fight, CLOCK, 20)
        (clock,) = (
            g for g in fight.native_effect_areas.values() if g["reference"] == 818
        )
        uid = clock["uid"]
        self.assertNotIn(uid, fight.order)
        self.assertEqual(
            (clock["cell"], clock["direction"], clock["native_faw_hp_current"]),
            (CLOCK, 7, 1337),
        )
        self.assertIn(
            (3278, 1), [(s.reference, s.level) for s in clock["state_ledger"].entries]
        )
        glyphs = [g for g in fight.native_effect_areas.values() if g["owner_id"] == uid]
        self.assertCountEqual([g["reference"] for g in glyphs], [808, 864])
        for glyph in glyphs:
            self.assertEqual(
                TIMELY[:2] in glyph["native_cells_xy"], glyph["reference"] == 808
            )

        # The clock owns two timers but has no turn slot of its own.
        due = collect_expiration_due(
            fight,
            actor_id=PLAYER,
            round_number=3,
            phase="end",
            round_cleanup=True,
        )
        timers = [
            k
            for k, v in fight.native_owned_area_effects.items()
            if v["caster_id"] == uid
        ]
        self.assertEqual(len(timers), 2)
        for key in timers:
            self.assertIn((key, "area", None), due)

        fight.move(OWNER, PLAYER, [(-3, -112, 8), TIMELY])
        self.assertNotIn(
            3285, [s.reference for s in fight.current.state_ledger.entries]
        )
        fight, _ = prepare_server_turn_end(
            player, mobs, fight, deck, actor_id=PLAYER, action_id=21
        )
        # Advance initiative without running unrelated AI actions.
        for _ in range(len(fight.order)):
            fight._advance()
        fight, _ = prepare_server_turn_start(
            player,
            mobs,
            fight,
            deck,
            actor_id=PLAYER,
            action_id=30,
            area_callbacks=True,
        )
        self.assertIn(
            (3285, 1),
            [(s.reference, s.level) for s in fight.current.state_ledger.entries],
        )
        hp = fight.actors[BOSS].hp
        fight = disc(fight, (-3, -117, 8), 31)
        self.assertLess(fight.actors[BOSS].hp, hp)
