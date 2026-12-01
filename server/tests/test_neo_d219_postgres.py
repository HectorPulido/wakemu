"""Isolated D219 admission, actual score receipts, payout and native return."""

import json
from pathlib import Path
import struct
from types import SimpleNamespace
from unittest.mock import patch

from postgres_case import PostgresCase
from psycopg.types.json import Jsonb
from test_neo_raid_208_postgres import fixture_app
from wakfu_server import (
    combat_terrain,
    dungeon_entry_access,
    dungeon_exit,
    dungeon_fight_binding,
    dungeon_instances,
    dungeon_progression,
    dungeon_runtime,
    dungeon_runtime_config,
    dungeon_transport,
    native_catalog,
    native_scene_start,
    neo_d219_challenge as challenge,
    neo_raid_dialogue,
    neo_raid_route,
    neo_regeneration,
)
from wakfu_server.achievements import (
    neo_raid_claims,
    neo_raid_scope,
    rewards,
    service,
    storage,
)
from wakfu_server.combat import fight_store
from wakfu_server.combat_group_store import PersistentGroups
from wakfu_server.combat_inventory_date_conditions import complete_owned_item_quantity
from wakfu_server.maps import boss_score, boss_score_runtime
from wakfu_server.progression import XP_BY_LEVEL

FIXTURE = Path(
    ".runtime/quest-archetypes/line38-neo-raids/d219-local-challenge-config.json"
)


class NeoD219PostgresTests(PostgresCase):
    def test_practice_and_scored_branch_preserve_key_and_only_scored_credits(self):
        if not FIXTURE.exists():
            self.skipTest("Prepare the detached D219 configuration")
        config = json.loads(FIXTURE.read_bytes())
        account = self.store.register("neo-d219-test", "isolated-password")["id"]
        owner = self.store.create_character(account, "Neo Score Tester")["id"]
        generation = self.store.begin_session(account)
        self.store.select_character(account, generation, owner)
        with native_catalog._database().connection() as source:
            difficulty = source.execute(
                "SELECT value FROM settings WHERE name='dungeon_difficulty_catalog'"
            ).fetchone()["value"]
            metadata = source.execute(
                "SELECT revision,definition_id,data FROM native_quest_metadata_definitions "
                "WHERE revision=(SELECT revision FROM native_quest_metadata_releases "
                "ORDER BY imported_at DESC LIMIT 1) AND definition_id IN (3696,5607,5608,5609,5610)"
            ).fetchall()
        revision = metadata[0]["revision"]
        key_reward = self.exact_key_reward(metadata)
        with self.store.connection() as db:
            dungeon_runtime_config.install_configuration(db, config)
            db.execute(
                "INSERT INTO native_quest_metadata_releases "
                "(revision,source_sha256,source_export,definition_count) VALUES (%s,%s,%s,%s)",
                (
                    revision,
                    Jsonb({}),
                    b"Isolated D219 scoped receipt fixture",
                    len(metadata),
                ),
            )
            for row in metadata:
                db.execute(
                    "INSERT INTO native_quest_metadata_definitions VALUES (%s,%s,%s)",
                    (revision, row["definition_id"], Jsonb(row["data"])),
                )
            db.execute(
                "UPDATE achievement_scaled_xp_active SET enabled=TRUE WHERE singleton"
            )
            for name, value in (
                ("dungeon_difficulty_catalog", difficulty),
                (
                    neo_raid_scope.SETTING,
                    dict(
                        version=1,
                        revision=revision,
                        unlocked=11,
                        owners=[[account, owner]],
                        routes=[[219, challenge.ROUTE, config["version"]]],
                    ),
                ),
            ):
                db.execute(
                    "INSERT INTO settings(name,value) VALUES(%s,%s) "
                    "ON CONFLICT(name) DO UPDATE SET value=EXCLUDED.value",
                    (name, Jsonb(value)),
                )
            db.execute(
                "UPDATE characters SET map_id=1464,instance_id=0,x=3,y=6,z=0,level=200 WHERE id=%s",
                (owner,),
            )
            db.execute(
                "UPDATE character_progression SET xp=%s WHERE character_id=%s",
                (XP_BY_LEVEL[200], owner),
            )
            journal = storage.load_locked(db, owner)
            journal["completed"] = sorted(set(journal["completed"]) | {5609})
            journal["objectives"] = sorted(
                set(journal["objectives"]) | {11563, 11564, 11565}
            )
            storage.store(db, owner, journal)
            hq_player = self.store.character(account, owner, db)
        app = fixture_app(self.store, account, generation, hq_player)
        app.state.body = neo_raid_dialogue.TABLE_ACTION
        self.assertTrue(neo_raid_dialogue.visit_table(app))
        self.assertTrue(neo_raid_dialogue.command(app, "!neo hunt 5607"))
        groups = PersistentGroups(self.store)
        geometry = combat_terrain.map_geometry(challenge.MAP)
        routes = dungeon_instances._load_routes([config["route"]])

        for wire in (0, 1):
            with self.subTest(wire=wire), patch.object(
                dungeon_instances, "_ROUTES", {**dungeon_instances._ROUTES, **routes}
            ):
                with self.store.connection() as db:
                    if wire == 1:
                        # Fixture inventory through the actual installed reward
                        # adapter. The public story quest is outside this case.
                        rewards.grant(
                            db,
                            self.store,
                            self.store.character(account, owner, db),
                            key_reward,
                        )
                    db.execute(
                        "UPDATE characters SET map_id=1124,x=-17,y=-127,z=22 WHERE id=%s",
                        (owner,),
                    )
                resolved = dungeon_transport.resolve_route(
                    1124, 28582, 4743, flag=1, mode=1
                )
                admission = dungeon_transport.enter_resolved(
                    self.store,
                    account,
                    generation,
                    owner,
                    resolved,
                    criterion_allowed=lambda who, criterion: dungeon_entry_access.evaluate(
                        self.store,
                        criterion,
                        character=who,
                        destination_map_id=challenge.MAP,
                    ),
                    source_allowed=lambda who, source: tuple(who[k] for k in "xyz")
                    in {
                        tuple(p[k] for k in "xyz") for p in source["approach_positions"]
                    },
                    initialize_instance=lambda db, row: dungeon_runtime.initialize_instance(
                        db,
                        row,
                        groups=groups,
                        geometry=geometry,
                        store=self.store,
                    ),
                    resolve_destination=dungeon_runtime.entry_destination,
                )
                instance = admission["instance_id"]
                self.ack(account, generation, owner, "enter")
                with self.store.connection() as db:
                    _, projected = dungeon_runtime.configuration_for_instance(
                        db, instance
                    )
                    self.assertFalse(
                        native_scene_start.can_spawn(projected["topology"])
                    )
                    db.execute(
                        "UPDATE characters SET x=%s,y=%s,z=%s WHERE id=%s",
                        (*challenge.APPROACH, owner),
                    )

                def start(action):
                    return native_scene_start.start(
                        self.store,
                        account,
                        generation,
                        self.store.character(account, owner),
                        struct.pack(">qHH", challenge.SOURCE, action, 0),
                        groups=groups,
                        geometry=geometry,
                        blocked=False,
                        is_hero=False,
                    )

                with self.assertRaisesRegex(ValueError, "does not match your key"):
                    start(1 - wire)
                started = start(wire)
                self.assertEqual(started["payment"], [])
                self.assertTrue(start(wire)["replay"])
                self.assertEqual(
                    complete_owned_item_quantity(
                        started["character"], (challenge.KEY,)
                    ),
                    wire,
                )
                self.settle_attempt(
                    account,
                    generation,
                    owner,
                    instance,
                    groups,
                    started,
                    scored=wire == 1,
                )
                with self.store.connection() as db:
                    saved = storage.load_locked(db, owner)
                    self.assertEqual(5607 in saved["completed"], wire == 1)
                    self.assertEqual(11561 in saved["objectives"], wire == 1)
                    self.assertEqual(
                        neo_raid_claims._lifetime(db, owner), {219} if wire else set()
                    )
                    db.execute(
                        "UPDATE characters SET x=58,y=-26,z=1 WHERE id=%s", (owner,)
                    )
                exterior = dungeon_exit.leave(
                    self.store,
                    account,
                    generation,
                    owner,
                    struct.pack(">qiBi", 35344, 2905, 0, 2),
                    source_allowed=lambda who, source: tuple(who[k] for k in "xyz")
                    == tuple(source[k] for k in "xyz"),
                    in_fight=lambda _character: False,
                )
                self.assertEqual(
                    tuple(
                        exterior[k] for k in ("map_id", "instance_id", "x", "y", "z")
                    ),
                    (1124, 0, -16, -127, 20),
                )
                self.ack(account, generation, owner, "exit")

        reopened = self.reopen()
        next_generation = reopened.begin_session(account)
        player = reopened.select_character(account, next_generation, owner)
        self.assertEqual(
            tuple(player[k] for k in ("map_id", "instance_id", "x", "y", "z")),
            (1124, 0, -16, -127, 20),
        )
        self.assertEqual(complete_owned_item_quantity(player, (challenge.KEY,)), 1)
        self.assertEqual(complete_owned_item_quantity(player, (20752,)), 1)
        self.assertEqual(complete_owned_item_quantity(player, (32817,)), 10)
        with reopened.connection() as db:
            receipts = db.execute(
                "SELECT reward_key,delivered_at IS NOT NULL AS delivered "
                "FROM character_achievement_reward_outbox WHERE character_id=%s "
                "AND achievement_id=5607 ORDER BY reward_key",
                (owner,),
            ).fetchall()
            self.assertEqual(
                receipts,
                [
                    dict(reward_key=str(key), delivered=True)
                    for key in (10477, 10478, 10479)
                ],
            )

    def ack(self, account, generation, owner, kind):
        (event,) = dungeon_instances.pending_transitions(
            self.store, account, generation, owner
        )
        self.assertEqual(event["transition_kind"], kind)
        self.assertTrue(
            dungeon_instances.acknowledge_transition(
                self.store, account, generation, owner, event["event_id"]
            )
        )

    @staticmethod
    def exact_key_reward(metadata):
        definition = next(
            row["data"] for row in metadata if row["definition_id"] == 3696
        )
        (reward,) = (row for row in definition["native"]["cjK"] if row.get("d") == 9414)
        if reward["ckl"] != [29616, 1, 4]:
            raise AssertionError("The installed 3696 key reward changed")
        return reward

    def settle_attempt(
        self, account, generation, owner, instance, groups, start, *, scored
    ):
        entrant = start["character"]
        group_key = (challenge.MAP, instance, start["group"]["group_id"])
        fight = SimpleNamespace(phase="placement", events=[], native_timeline_round=1)
        fight._event = lambda kind, **fields: fight.events.append(
            dict(kind=kind, **fields)
        )
        fight._in_play = lambda actor: actor.hp > 0

        def bind(db, fight_id):
            dungeon_fight_binding.bind_room_group(db, group_key, owner, fight_id)
            self.assertTrue(neo_raid_route.freeze_scoped_mode(db, entrant, fight_id))
            self.assertTrue(
                neo_regeneration.freeze_fight_configuration(db, fight, scoped_neo=True)
            )

        fight.id = fight_store.create(
            self.store, account, generation, owner, on_created=bind
        )
        lease, roster = groups.claim(group_key, generation, fight.id)
        actor = SimpleNamespace(
            id=owner, level=200, controlled=True, owner_id=account, team=0, hp=10000
        )
        (boss,) = roster
        boss_actor = SimpleNamespace(
            id=boss["id"], controlled=False, team=1, hp=50000000
        )
        fight.actors = {owner: actor, boss["id"]: boss_actor}
        with self.store.connection() as db:
            score = boss_score.prepare_snapshot(
                db,
                fight.id,
                monsters={boss["id"]: dict(ref=boss["ref"], team=1)},
                player_ids=(owner,),
                player_team=0,
            )
            boss_score_runtime.install(fight, score)
            fight.phase = "active"
            for number in range(1, challenge.ROUNDS + 1):
                fight.native_timeline_round = number
                # Represent accepted ordinary damage via the production ledger
                # input. No fabricated score/terminal row or killed boss.
                boss_score_runtime.stage_damage(
                    fight,
                    action_id=number,
                    runner_uid=1,
                    source=actor,
                    target=boss_actor,
                    result=dict(
                        hp_requested=3000, virtual_hp_absorbed=0, armor_absorbed=0
                    ),
                )
                self.assertFalse(boss_score_runtime.finish_survival(fight))
            fight.native_timeline_round += 1
            self.assertTrue(boss_score_runtime.finish_survival(fight))
            self.assertEqual(fight.winner, 0)
            fight_store.finish(self.store, db, account, generation, owner, fight.id)
            terminal = boss_score_runtime.finalize(db, fight)
            self.assertEqual(terminal["eligible"], scored)
            self.assertEqual(terminal["score"], 12000)
            self.assertTrue(groups.finish(lease, defeated=True, db=db))
            self.assertTrue(
                dungeon_progression.settle_encounter(db, fight)["completed"]
            )
            service.settle(db, self.store, entrant, fight, [])
            saved = storage.load_locked(db, owner)
            service.settle(db, self.store, entrant, fight, [])
            self.assertEqual(storage.load_locked(db, owner), saved)


if __name__ == "__main__":
    import unittest

    unittest.main()
