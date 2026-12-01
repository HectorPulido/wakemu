"""Own selected Stasis publication drives Excarnus' actual totem producers."""

from io import BytesIO
import json
import random
import struct
from unittest.mock import patch

from postgres_case import PostgresCase


class ExcarnusNativeDifficultyTotemTests(PostgresCase):
    def test_owned_selected_five_and_eight_publish_and_produce_both_native_totems(self):
        from wakfu_server import (
            native_catalog,
            dungeon_instances,
            dungeon_difficulty,
            dungeon_context,
            dungeon_runtime_config,
            dungeon_transport,
            dungeon_runtime,
            combat_encounter_roles,
            generic_transports,
            player_parties,
            health_store,
            fight_store,
        )
        from wakfu_server.combat_geometry import prepare_geometry
        from wakfu_server.paths import DATA_ROOT
        from native_paid_party_fixture import (
            NativePartyBuild,
            persisted_party_character,
        )
        from wakfu_server.equipment_stats import combat_resources
        from wakfu_server.combat_bootstrap import create_placement
        from wakfu_server.combat_encounter_scene_layout import prepare_encounter_scene
        from wakfu_server.combat_group_store import PersistentGroups
        from wakfu_server.combat_heroes import player_actor
        from wakfu_server.combat_join_registration import register_joined_fighter
        from wakfu_server.combat_terrain import local_arena, map_geometry
        from wakfu_server.combat_actor_snapshot import initialize_fight_snapshots
        from wakfu_server.combat_instance_publication import (
            InstancePublicationTracker,
            bind_party_encounter,
        )
        from wakfu_server.combat_server_spell import (
            prepare_server_initialization,
            prepare_server_turn_end,
            prepare_server_turn_start,
            server_runtime,
        )
        from wakfu_server.combat_runtime_messages import RuntimeMessages
        from wakfu_server.combat_effect_dispatch import EffectDispatcher
        from tests.native_supreme_paid_component_runtime import PaidComponentRuntime
        from wakfu_server.combat_qi_fight import current_registry

        # Copy the real published route/policy into only this disposable schema.
        with native_catalog._database().connection() as source:
            config = source.execute(
                "SELECT c.configuration FROM dungeon_runtime_configurations c "
                "JOIN dungeon_runtime_active_configurations a USING(route_key,policy_version) "
                "WHERE c.route_key='native_dungeon_4'"
            ).fetchone()["configuration"]
            native = source.execute(
                "SELECT value->'definitions'->'4' AS definition FROM settings "
                "WHERE name='dungeon_difficulty_catalog'"
            ).fetchone()["definition"]
        self.assertTrue(native["difficulty_available"])
        self.assertEqual(config["route"]["definition_id"], 4)
        with self.store.connection() as db:
            dungeon_runtime_config.install_configuration(db, config)
            db.execute(
                "INSERT INTO settings(name,value) VALUES('dungeon_difficulty_catalog',%s::jsonb) "
                "ON CONFLICT(name) DO UPDATE SET value=EXCLUDED.value",
                (json.dumps(dict(definitions={"4": native})),),
            )
        routes = dungeon_instances._load_routes([config["route"]])
        source = generic_transports.source(711, 20704)
        approach = source["approach_positions"][0]
        initial_position = tuple(approach[k] for k in ("x", "y", "z"))
        board = frozenset(map(tuple, config["topology"]["rooms"][0]["cells"]))
        geometry = prepare_geometry(
            native_catalog.load(DATA_ROOT / "combat-maps/360.json")
        )
        self.assertLessEqual(board, geometry.cells)
        bosses = [
            cell
            for cell in board
            if all(
                (cell[0] + dx, cell[1] + dy, cell[2]) in board
                for dx in (-1, 0, 1)
                for dy in (-1, 0, 1)
            )
        ]
        boss_cell = min(bosses, key=lambda c: (abs(c[0]) + abs(c[1]) + abs(c[2]), c))
        candidates = sorted(
            (
                cell
                for cell in board
                if cell[2] == boss_cell[2]
                and 6 <= abs(cell[0] - boss_cell[0]) + abs(cell[1] - boss_cell[1]) <= 8
            ),
            key=lambda c: (abs(c[0] - boss_cell[0]) + abs(c[1] - boss_cell[1]), c),
        )
        first = candidates[0]
        second = min(
            (c for c in candidates if c != first),
            key=lambda c: (abs(c[0] - first[0]) + abs(c[1] - first[1]), c),
        )
        positions = (first, second)

        with patch.object(
            dungeon_instances, "_ROUTES", {**dungeon_instances._ROUTES, **routes}
        ):
            for difficulty in (5, 8):
                with self.subTest(difficulty=difficulty):
                    owners = []
                    for index in range(2):
                        build = NativePartyBuild(8, 80, (4780,), ((1, 19), (8, 1)))
                        (
                            char,
                            generation,
                            deck,
                            resources,
                            gear,
                        ) = persisted_party_character(
                            self.store,
                            build,
                            name="excarnus-"
                            + ("five" if difficulty == 5 else "eight")
                            + "-"
                            + chr(97 + index),
                            map_id=711,
                            position=initial_position,
                        )
                        owners.append((char, generation, deck))
                    leader, generation, _ = owners[0]
                    partner = owners[1][0]
                    invitation = player_parties.invite(
                        self.store,
                        leader["account_id"],
                        generation,
                        leader["id"],
                        partner["id"],
                    )
                    player_parties.answer(
                        self.store,
                        partner["account_id"],
                        owners[1][1],
                        partner["id"],
                        invitation,
                        True,
                    )
                    entered = dungeon_transport.enter(
                        self.store,
                        leader["account_id"],
                        generation,
                        leader["id"],
                        711,
                        struct.pack(">qiBi", 20704, 878, 0, 2),
                        initialize_instance=lambda db, session: dungeon_runtime.initialize_instance(
                            db,
                            session,
                            groups=PersistentGroups(self.store),
                            geometry=map_geometry(360),
                            store=self.store,
                        ),
                        criterion_allowed=lambda character, criterion: criterion == "",
                        source_allowed=lambda character, selected: character["map_id"]
                        == selected["map_id"]
                        and any(
                            tuple(character[k] for k in ("x", "y", "z"))
                            == tuple(position[k] for k in ("x", "y", "z"))
                            for position in selected["approach_positions"]
                        ),
                    )
                    instance = entered["instance_id"]
                    selected = dungeon_difficulty.select(
                        self.store,
                        leader["account_id"],
                        generation,
                        leader["id"],
                        stasis_level=difficulty,
                        competitive=True,
                        expected_instance_id=instance,
                    )
                    self.assertEqual(selected["stasis_level"], difficulty)
                    self.assertEqual(selected["competitive_max_level"], 80)
                    characters, decks, generations, resources = {}, {}, {}, {}
                    for (char, gen, deck), position in zip(owners, positions):
                        with self.store.connection() as db:
                            db.execute(
                                "UPDATE characters SET x=%s,y=%s,z=%s WHERE id=%s",
                                (*position, char["id"]),
                            )
                        char = health_store.initialize(
                            self.store, char["account_id"], gen, char["id"]
                        )
                        self.assertEqual(
                            (char["map_id"], char["instance_id"]), (360, instance)
                        )
                        characters[char["id"]], decks[char["id"]] = char, deck
                        generations[char["id"]] = gen
                        resources[char["id"]] = combat_resources(char)
                    leader = characters[leader["id"]]
                    fight_id = fight_store.create(
                        self.store, leader["account_id"], generation, leader["id"]
                    )
                    with self.store.connection() as db:
                        group = db.execute(
                            "SELECT members FROM combat_groups WHERE map_id=360 AND instance_id=%s",
                            (instance,),
                        ).fetchone()
                    (monster,) = group["members"]
                    self.assertEqual(monster["ref"], 1986)
                    boss_id = monster["id"]
                    monster_position = tuple(monster[k] for k in ("x", "y", "z"))
                    arena = local_arena(
                        360,
                        leader["id"],
                        positions[0],
                        monster_position,
                        compact=False,
                        relocate_monsters=False,
                        allowed_cells=board,
                    )
                    with patch.object(
                        combat_encounter_roles, "_database", lambda: self.store
                    ):
                        arena = prepare_encounter_scene(leader, [monster], arena)
                        values = resources[leader["id"]]
                        fight, _ = create_placement(
                            leader,
                            [monster],
                            arena,
                            fight_id=fight_id,
                            player_ap=values["ap"],
                            player_mp=values["mp"],
                            player_wp=values["wp"],
                            player_initiative=values["initiative"],
                            terrain_effect_id=46,
                            terrain_instance_id=9001,
                        )
                    initialize_fight_snapshots(
                        fight,
                        characters={leader["id"]: leader},
                        monsters={boss_id: monster},
                        wp_resources={
                            leader["id"]: (values["wp"], values["wp"]),
                            boss_id: (monster["wp"], monster["wp"]),
                        },
                        running_effects={i: () for i in fight.actors},
                        initial_effect_uid=1,
                    )
                    team = fight.actors[leader["id"]].team
                    self.assertEqual((team, fight.actors[boss_id].team), (1, 0))
                    peer = player_actor(characters[partner["id"]], team)
                    occupied = {a.position for a in fight.actors.values()}
                    register_joined_fighter(
                        fight, peer, min(fight.placement[team] - occupied)
                    )
                    opcode, body = dungeon_context.update_packet(
                        self.store, instance, fight_in_progress=False
                    )
                    trackers = []
                    for identity, char in characters.items():
                        tracker = InstancePublicationTracker()
                        scope = (
                            char["account_id"],
                            generations[identity],
                            identity,
                            char["map_id"],
                            instance,
                        )
                        frame = struct.pack(">IH", 6 + len(body), opcode) + body
                        transport = BytesIO()
                        self.assertEqual(transport.write(frame), len(frame))
                        tracker.after_write(transport.getvalue(), scope)
                        trackers.append((tracker, scope))
                    self.assertTrue(
                        bind_party_encounter(
                            fight, publications=tuple(trackers), npc_ids=(boss_id,)
                        )
                    )
                    for char in characters.values():
                        fight.ready(char["account_id"])
                    rng = random.Random(7)
                    for number, char in enumerate(characters.values(), 1):
                        fight, _ = prepare_server_initialization(
                            char,
                            {boss_id: monster},
                            fight,
                            char["account_id"],
                            decks[char["id"]],
                            action_id=number,
                            rng=rng,
                            fight_start=number == len(characters),
                            player_characters=characters,
                            deck_blobs=decks,
                        )
                    self.assertEqual(
                        fight.native_instance_difficulty_snapshots[boss_id].difficulty,
                        difficulty,
                    )
                    calls = []
                    execute = EffectDispatcher.execute

                    def observe(dispatcher, invocation, *args, **kwargs):
                        if invocation.reference in (333623, 333625, 333694, 333696):
                            calls.append(invocation.reference)
                        return execute(dispatcher, invocation, *args, **kwargs)

                    common = dict(
                        player_characters=characters, deck_blobs=decks, rng=rng
                    )
                    runtime = RuntimeMessages(
                        fight,
                        turn_end_provider=lambda p, **kw: prepare_server_turn_end(
                            leader,
                            {boss_id: monster},
                            p,
                            decks[leader["id"]],
                            **common,
                            **kw
                        ),
                        turn_start_provider=lambda p, **kw: prepare_server_turn_start(
                            leader,
                            {boss_id: monster},
                            p,
                            decks[leader["id"]],
                            **common,
                            **kw
                        ),
                        expiration_runtime_factory=lambda *, action_id: server_runtime(
                            leader,
                            {boss_id: monster},
                            decks[leader["id"]],
                            action_id=action_id,
                            critical=False,
                            **common
                        )[0],
                    )
                    self.assertEqual(runtime.fight.current.id, boss_id)
                    with patch.object(EffectDispatcher, "execute", observe):
                        runtime.turn_started(arm_deadline=False)
                    summons = [
                        a
                        for a in runtime.fight.actors.values()
                        if (getattr(a, "native_summon_source", None) or {}).get(
                            "caster_id"
                        )
                        == boss_id
                    ]
                    self.assertEqual(
                        {a.native_summon_source["ref"] for a in summons} & {5359, 5360},
                        {5359, 5360},
                    )
                    self.assertLessEqual(
                        {333694, 333696} if difficulty == 5 else {333623, 333625},
                        set(calls),
                    )
                    for summoned in summons:
                        self.assertIn(
                            summoned.id, runtime.fight.native_summon_registrations
                        )
                        self.assertIn(summoned.position, board)
                    current_registry(runtime.fight)
                    case = PaidComponentRuntime(
                        runtime.fight,
                        characters,
                        {boss_id: monster},
                        decks,
                        map_id=360,
                        seed=7,
                    )
                    case.runtime = runtime
                    first_totems = {
                        a.id
                        for a in summons
                        if a.native_summon_source["ref"] in (5359, 5360)
                    }
                    original_hp = {
                        identity: case.fight.actors[identity].hp
                        for identity in characters
                    }
                    for _ in range(12):
                        case.advance()
                        if (
                            case.fight.native_timeline_round == 2
                            and case.fight.current is not None
                            and case.fight.current.id == boss_id
                        ):
                            break
                    else:
                        self.fail("The second Excarnus turn did not start")
                    living = {
                        a.id: a.native_summon_source["ref"]
                        for a in case.fight.actors.values()
                        if a.hp > 0
                        and (getattr(a, "native_summon_source", None) or {}).get("ref")
                        in (5359, 5360)
                    }
                    self.assertCountEqual(living.values(), (5359, 5360))
                    self.assertTrue(
                        any(
                            case.fight.actors[i].hp < hp
                            for i, hp in original_hp.items()
                        )
                    )
                    if difficulty == 8:
                        self.assertTrue(first_totems.isdisjoint(living))
                        self.assertTrue(
                            all(case.fight.actors[i].hp == 0 for i in first_totems)
                        )
                    else:
                        self.assertEqual(first_totems, set(living))
