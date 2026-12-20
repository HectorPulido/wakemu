"""Paired 1018 trial in a disposable PG schema, using paid movement only."""

import json
from pathlib import Path
from unittest.mock import patch
from postgres_case import PostgresCase
from test_school_seed_constructor_runtime import assert_seed_collection

SERVER = Path(__file__).resolve().parents[1]
CONFIGURATION = (
    SERVER
    / "wakfu_server/maps/owned_story_profiles/huppermage-seed-1018.configuration.json"
)
MANIFEST = (
    SERVER / "wakfu_server/achievements/mission_batches/school-seed-affiliation-v1.json"
)


class SchoolSeedRolesTests(PostgresCase):
    def scene(self):
        from native_recorded_instance_fixture import original_bootstrap_publication
        from jondo_native_support_probe import build_fixture
        from wakfu_server import combat_encounter_scene_policy as scenes
        from wakfu_server.combat_encounter_scene_layout import prepare_encounter_scene
        from wakfu_server.combat_encounter_roles import role_assignment

        config = json.loads(CONFIGURATION.read_text())
        room = config["topology"]["rooms"][0]
        cells = list(map(tuple, room["cells"]))
        scene = scenes.prepare_scene(
            room["encounter_scene"],
            scope=dict(
                map_id=1018,
                instance_id=0,
                group_id=1,
                room_order=1,
                policy_version=1,
                route_key=config["slug"],
                evidence_hashes=config["evidence_hashes"],
            ),
            room_cells=cells,
        )
        pos = tuple(room["encounter_scene"]["fixed_actor_placements"][0]["cell"])
        role = role_assignment(1018, [3907])

        # The offline builder normally supplies an ordinary arena. Run the
        # live role projection before attaching the signed courtyard scene.
        attach = scenes.arena_scene

        def placed(record, arena, character, members):
            arena = prepare_encounter_scene(character, members, arena)
            return attach(record, arena, character, members)

        with original_bootstrap_publication(), patch.object(
            scenes, "arena_scene", placed
        ):
            case = build_fixture(
                3907,
                1,
                map_id=1018,
                player_position=(-1, -28, -8),
                npc_position=pos,
                allowed_cells=cells,
                full_room_scope=True,
                fixed_member_positions={0: pos},
                encounter_scene_record=scene,
            )
        fight = case.fight
        self.assertEqual(fight.actors[7].team, role.player_team)
        self.assertEqual(fight.actors[-7].team, role.npc_team)
        self.assertEqual(fight.native_morph_spellbooks[7]["levels"], {5599: 1})
        self.assertCountEqual(
            [
                actor.native_summon_source["ref"]
                for actor in fight.actors.values()
                if getattr(actor, "native_summon_source", None)
            ],
            [3908] * 7 + [3909] * 4,
        )
        return case

    def move(self, case, cell):
        for _ in range(128):
            player = case.fight.actors[7]
            if case.fight.phase != "active":
                return False
            if player.position == cell:
                return True
            if case.fight.current.id != 7 or player.mp <= 0:
                case.advance()
                continue
            path = case.path_to(7, lambda c: c == cell)
            self.assertTrue(path, (player.position, cell))
            self.assertTrue(case.player_move_prefix(7, path))
        self.fail(f"Could not reach {cell} with paid movement")

    def hazard(self, case):
        from wakfu_server.combat_diagnostics import combat_diagnostic_scope

        trace = []
        with combat_diagnostic_scope(lambda **fields: trace.append(fields)):
            for x, y in ((-1, -28), (-1, -29), (-1, -30), (-2, -30)):
                if not self.move(case, (x, y, -8)):
                    break
        return {(row.get("effect_reference"), row.get("status")) for row in trace}

    def test_seed_roles_trigger_both_plants_and_allow_protected_collection(self):
        from wakfu_server import combat_encounter_roles as roles
        from tools import install_mission_bundle as bundles

        roles._version.cache_clear()
        self.addCleanup(roles._version.cache_clear)
        self.enterContext(patch.object(roles, "_database", return_value=self.store))
        original = roles.role_assignment(1018, [3907])
        self.assertEqual(original.player_team, 0)
        old = self.scene()
        before = self.hazard(old)
        bundle = bundles.load_bundle(MANIFEST, root=SERVER)
        with self.store.connection() as db:
            for _ in range(2):
                self.assertEqual(
                    bundles._publish_entry(db, bundle["entries"][0])["roles"], 1
                )
        self.assertEqual(roles.roles_from_record(original.record()), original)
        for map_id, roster in (
            (1018, [3907, 3908]),
            (1018, [3908]),
            (1018, [3907, 3907]),
            (1019, [3907]),
        ):
            self.assertEqual(roles.role_assignment(map_id, roster).player_team, 0)
        self.assertEqual(roles.role_assignment(1018, [3907]).player_team, 1)
        candidate = self.scene()
        after = self.hazard(candidate)
        self.assertIn((174963, "skipped_condition"), before)
        self.assertIn((174939, "skipped_condition"), before)
        self.assertEqual(old.fight.phase, "active")
        self.assertIn((174954, "completed"), after)  # Blue plant animation
        self.assertIn((174959, "completed"), after)  # Red plant animation
        self.assertIn((174960, "completed"), after)  # Unprotected hit
        self.assertEqual(candidate.fight.actors[7].hp, 0)
        self.assertEqual(candidate.fight.phase, "finished")
        self.assertEqual(candidate.fight.winner, 0)
        self.collect(self.scene())

    def collect(self, case):
        # Take the east edge, collect the shield and spend it crossing the
        # last exposed cell. Stopping beside the seed permits the real spell.
        for x, y in (
            (0, -28),
            (0, -27),
            (7, -27),
            (7, -34),
            (5, -34),
            (5, -36),
            (4, -36),
            (4, -37),
            (3, -37),
            (1, -37),
            (1, -39),
            (1, -40),
        ):
            self.assertTrue(self.move(case, (x, y, -8)), (x, y))
            if (x, y) in ((3, -37), (1, -39)):
                states = {
                    entry.reference
                    for entry in case.fight.actors[7].state_ledger.entries
                }
                self.assertEqual(4109 in states, (x, y) == (3, -37))
        self.assertEqual(case.fight.current.id, 7)
        self.assertEqual(case.fight.phase, "active")
        self.assertEqual(case.fight.actors[7].position, (1, -40, -8))
        assert_seed_collection(self, case)
