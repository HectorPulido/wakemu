"""The final Zinit quest consumes a durable raid score for surviving owners."""

import json
from pathlib import Path

from psycopg.types.json import Jsonb

from postgres_case import PostgresCase
from wakfu_server import boss_score
from wakfu_server.achievements import mission_toolkit, ogrest_score_mission, storage
from wakfu_server.combat_boss_score_policy import OGREST_SCORE
from wakfu_server.combat_state import Actor, Fight


class OgrestScoreMissionPostgresTests(PostgresCase):
    def test_only_owned_survivor_earns_the_frozen_team_threshold_once(self):
        owner = self.store.register("ogrest-mission", "local-password")["id"]
        ally = self.store.register("ogrest-ally", "local-password")["id"]
        recipient = self.store.create_character(owner, "Ogrest Mission")["id"]
        contributor = self.store.create_character(ally, "Ogrest Ally")["id"]
        source = (
            Path(ogrest_score_mission.__file__).with_name("mission_profiles")
            / "zinit-ogrest-final-confrontation.json"
        )
        with self.store.connection() as db:
            revision = "a" * 64
            db.execute(
                "INSERT INTO native_quest_metadata_releases"
                "(revision,source_sha256,source_export,definition_count) VALUES(%s,%s,%s,2)",
                (revision, Jsonb({"fixture": "Ogrest mission metadata"}), b"fixture"),
            )
            for quest, objective, requirement, rewards in (
                (3696, 7663, "", []),
                (
                    3873,
                    8193,
                    "GetRealLevel() >= 186 and IsAchievementComplete(3696)",
                    [{"d": 6893, "aeV": 5, "ckk": False, "ckl": [24027, 1]}],
                ),
            ):
                definition = dict(
                    d=quest,
                    aqb=False,
                    native_class="aJM",
                    cjI=requirement,
                    cjJ=[dict(d=objective, ckc="", cke="", ckf=[])],
                    cjK=rewards,
                    cjL=0,
                    cjU=0,
                    getDuration=0,
                )
                db.execute(
                    "INSERT INTO native_quest_metadata_definitions(revision,definition_id,data) "
                    "VALUES(%s,%s,%s)",
                    (revision, quest, Jsonb({"native": definition})),
                )
            db.execute("UPDATE characters SET level=186 WHERE id=%s", (recipient,))
            character = self.store.character(owner, recipient, db)
            journal = storage.load_locked(db, recipient)
            journal["completed"] = [3696]
            storage.store(db, recipient, journal)
            mission_toolkit.install(db, json.loads(source.read_text()), activate=True)
            mission_toolkit.settle(
                db,
                self.store,
                character,
                "fixture-character-ready",
                "character_ready",
                0,
            )
            self.assertIn(3873, storage.load_locked(db, recipient)["running"])

            profile = dict(
                policy=boss_score.POLICY,
                encounter_controller=OGREST_SCORE.name,
                bosses={"-200": {"reference": 4378}},
                player_ids=sorted((recipient, contributor)),
                player_team=0,
                round_limit=18,
                minimum_score=0,
                loot_minimum_score=1_000_000,
                terminal_table_limit=20,
                terminal_source=OGREST_SCORE.terminal_source,
            )
            party = db.execute(
                "INSERT INTO player_parties(leader_id) VALUES(%s) RETURNING id",
                (recipient,),
            ).fetchone()["id"]
            db.execute(
                "INSERT INTO player_party_members(character_id,party_id) VALUES(%s,%s)",
                (recipient, party),
            )
            db.execute(
                "INSERT INTO dungeon_context_policy_versions(route_key,policy_version,"
                "template_id,definition_id,max_level,min_level,difficulty_level,"
                "is_difficulty_available,can_increase_difficulty,is_competitive_cancelled,allowed_ids,provenance) "
                "VALUES('native_dungeon_131',1,134,131,0,0,1,true,true,false,'{}','Ogrest test fixture')"
            )
            instance = db.execute(
                "INSERT INTO dungeon_instances(party_id,party_revision,created_by_character_id,"
                "template_id,definition_id,entry_map_id,entry_object_id,entry_destination_id,"
                "start_map_id,context_route_key,context_policy_version) "
                "VALUES(%s,1,%s,134,131,1124,28582,2904,1156,'native_dungeon_131',1) RETURNING instance_id",
                (party, recipient),
            ).fetchone()["instance_id"]
            db.execute(
                "INSERT INTO dungeon_instance_members(instance_id,party_id,character_id,"
                "session_generation,party_revision,role) VALUES(%s,%s,%s,'fixture',1,'leader')",
                (instance, party, recipient),
            )
            db.execute(
                "INSERT INTO dungeon_room_runs(instance_id,party_id,catalog_hash,rooms,status) "
                "VALUES(%s,%s,%s,'[{}]','completed')",
                (instance, party, revision),
            )

            def finish(amount, *, terminal=True, room_bound=True):
                identity = db.execute(
                    "INSERT INTO combat_fights(status,fight_kind) VALUES('active','pve') RETURNING id"
                ).fetchone()["id"]
                for player, account in ((recipient, owner), (contributor, ally)):
                    db.execute(
                        "INSERT INTO combat_fight_participants(fight_id,character_id,account_id,team) "
                        "VALUES(%s,%s,%s,0)",
                        (identity, player, account),
                    )
                if room_bound:
                    db.execute(
                        "INSERT INTO dungeon_room_encounters(fight_id,instance_id,room_order,player_team,"
                        "status,result_revision,result) VALUES(%s,%s,1,0,'victory',1,'{}')",
                        (identity, instance),
                    )
                boss_score.freeze_snapshot(db, identity, profile)
                boss_score.record_damage(
                    db,
                    identity,
                    event_id="fixture-team-damage",
                    source_id=contributor,
                    target_id=-200,
                    owner_actor_id=contributor,
                    post_mitigation_damage=amount,
                    armor_absorbed=0,
                    round_number=18,
                )
                db.execute(
                    "UPDATE combat_fights SET status='finished' WHERE id=%s",
                    (identity,),
                )
                if terminal:
                    boss_score.finalize(
                        db,
                        identity,
                        completed_rounds=18,
                        survived=True,
                        winning_team=0,
                        terminal_authority=dict(
                            policy=OGREST_SCORE.name,
                            result="victory",
                            boss_id=-200,
                            actor_id=contributor,
                            table=19,
                            source="actual_owned_player_turn_end",
                            area_reference=1255,
                            score=amount,
                        ),
                    )
                positions = ((0, 0, 0), (1, 0, 0))
                fight = Fight(
                    identity,
                    [
                        Actor(recipient, 0, positions[0], 1, 6, 3, 1, 186, owner, True),
                        Actor(-200, 1, positions[1], 1, 6, 3, 1, 200),
                    ],
                    positions,
                    {team: [position] for team, position in enumerate(positions)},
                )
                fight.phase = "finished"
                fight.winner = 0
                fight.boss_score_profile = profile
                return fight

            self.assertIsNone(
                ogrest_score_mission.settle(
                    db, self.store, character, finish(1_499_999)
                )
            )
            self.assertIsNone(
                ogrest_score_mission.settle(
                    db, self.store, character, finish(1_500_000, terminal=False)
                )
            )
            self.assertIsNone(
                ogrest_score_mission.settle(
                    db, self.store, character, finish(1_500_000, room_bound=False)
                )
            )
            fight = finish(1_500_000)
            self.assertFalse(hasattr(fight, "map_id"))
            actor = fight.actors[recipient]
            actor.hp = 0
            self.assertIsNone(
                ogrest_score_mission.settle(db, self.store, character, fight)
            )
            actor.hp = 1
            actor.owner_id = ally
            self.assertIsNone(
                ogrest_score_mission.settle(
                    db, self.store, dict(character, account_id=ally), fight
                )
            )
            actor.owner_id = owner
            self.assertNotIn(8193, storage.load_locked(db, recipient)["objectives"])

            delivery = ogrest_score_mission.settle(db, self.store, character, fight)
            self.assertIn(13832, [opcode for opcode, _ in delivery["packets"]])
            self.assertIsNone(
                ogrest_score_mission.settle(db, self.store, character, fight)
            )
            earned = storage.load_locked(db, recipient)
            self.assertIn(8193, earned["objectives"])
            self.assertIn(3873, earned["completed"])
            awards = db.execute(
                "SELECT reward_key,delivered_at IS NOT NULL AS delivered "
                "FROM character_achievement_reward_outbox WHERE character_id=%s AND achievement_id=3873",
                (recipient,),
            ).fetchall()
            self.assertEqual(awards, [{"reward_key": "6893", "delivered": True}])
            self.assertTrue(
                db.execute(
                    "SELECT 1 FROM character_achievement_notifications "
                    "WHERE character_id=%s AND event_key=%s",
                    (recipient, delivery["notification_key"]),
                ).fetchone()
            )
