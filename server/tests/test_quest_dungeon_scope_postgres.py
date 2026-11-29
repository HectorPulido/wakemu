"""Selected private dungeon members see and use only their scoped quest NPC."""

import struct
from unittest.mock import patch

from postgres_case import PostgresCase
from wakfu_server import npc_dialogue, npc_world, quest_npc
from wakfu_server.achievements import conversation, nyl_hidden_accolade, storage


class QuestDungeonScopePostgresTests(PostgresCase):
    def test_projected_actor_binds_the_selected_eligible_member_and_live_instance(self):
        accounts = [
            self.store.register(f"dungeon-npc-{i}", "local-password")["id"]
            for i in range(2)
        ]
        owners = [
            self.store.create_character(account, f"Dungeon NPC {letter}")["id"]
            for account, letter in zip(accounts, ("A", "B"))
        ]
        generations = [self.store.begin_session(account) for account in accounts]
        for account, generation, owner in zip(accounts, generations, owners):
            self.store.select_character(account, generation, owner)
        source = dict(
            actor_id=-3500000000040170,
            reference_id=4017,
            map_id=1006,
            instance_id=0,
            x=-6,
            y=-4,
            z=0,
            direction=3,
            dialogue_root=3456,
            action_ids=[755],
            interaction_range=1,
            enabled=True,
            provenance=quest_npc.PREFIX + "test-owned-dungeon",
        )
        root = dict(
            id=3456,
            native_cmT="npc4017",
            criteria="GetInstanceId()==1006",
            choices=[
                dict(id=8626, criteria=""),
                dict(
                    id=8978,
                    type=8,
                    criteria="IsAchievementComplete(2910) and not IsAchievementComplete(2961)",
                ),
            ],
        )
        native = {
            "node_index": {3456: root},
            "nodes": [root],
            "speakers": [dict(ref=4017, actions=[dict(id=755)])],
        }
        hidden = {
            "d": 2961,
            "aHe": "False",
            "aqb": True,
            "native_class": "aJM",
            "cjI": "",
            "cjJ": [{"d": 6185, "ckc": "", "cke": "", "ckf": []}],
            "cjK": [
                {
                    "aeV": 5,
                    "ckk": False,
                    "ckl": [19998, 1],
                    "d": 4582,
                    "native_class": "aJP",
                }
            ],
        }
        published = (
            {
                "placements": [
                    dict(
                        row=source,
                        quest_id=2904,
                        activation_policy="already_running",
                        graph=[[3456, 8626, 0], [3456, 8978, 0]],
                        hidden_accolade_choice=dict(
                            quest_id=2961,
                            objective_id=6185,
                            node_id=3456,
                            choice_id=8978,
                        ),
                        dungeon_scope=dict(
                            definition_id=109,
                            template_id=112,
                            criterion="IsAchievementComplete(2895)",
                            evidence="Scoped quest NPC fixture.",
                        ),
                    )
                ]
            },
            {2961: hidden},
            {},
        )
        nyl_hidden_accolade.validate(
            published[0]["placements"][0],
            published[1],
            native["node_index"],
            {(3456, 8978): 0},
            {},
        )
        with self.store.connection() as db:
            party = db.execute(
                "INSERT INTO player_parties(leader_id) VALUES(%s) RETURNING id",
                (owners[0],),
            ).fetchone()["id"]
            for owner in owners:
                db.execute(
                    "INSERT INTO player_party_members(character_id,party_id) VALUES(%s,%s)",
                    (owner, party),
                )
            instance = db.execute(
                "INSERT INTO dungeon_instances(party_id,party_revision,created_by_character_id,"
                "template_id,definition_id,entry_map_id,entry_object_id,entry_destination_id,"
                "start_map_id) VALUES(%s,1,%s,112,109,1053,26470,2427,1006) RETURNING instance_id",
                (party, owners[0]),
            ).fetchone()["instance_id"]
            for owner, generation, role in zip(
                owners, generations, ("leader", "member")
            ):
                db.execute(
                    "INSERT INTO dungeon_instance_members(instance_id,party_id,character_id,"
                    "session_generation,party_revision,role) VALUES(%s,%s,%s,%s,1,%s)",
                    (instance, party, owner, generation, role),
                )
                db.execute(
                    "UPDATE characters SET map_id=1006,instance_id=%s,x=-7,y=-4,z=0 WHERE id=%s",
                    (instance, owner),
                )
            state = storage.load_locked(db, owners[0])
            state["completed"] = sorted(set(state["completed"]) | {2895})
            state["completion_dates"]["2895"] = int(self.store.now().timestamp() * 1000)
            storage.store(db, owners[0], state)
            db.execute(
                "INSERT INTO world_dialogue_npcs(actor_id,reference_id,map_id,instance_id,x,y,z,"
                "direction,dialogue_root,action_ids,interaction_range,enabled,provenance) "
                "VALUES(%s,4017,1006,0,-6,-4,0,3,3456,'[755]',1,true,%s)",
                (source["actor_id"], source["provenance"]),
            )

        def scene(character, instance_id=instance):
            with self.store.connection() as db:
                return npc_world.load_scene(
                    db, 1006, instance_id, character=character, store=self.store
                )

        character, other = [
            self.store.character(account, owner)
            for account, owner in zip(accounts, owners)
        ]
        with (
            patch.object(quest_npc, "publication", return_value=published),
            patch.object(npc_world, "catalog", return_value=native),
            patch.object(npc_dialogue, "catalog", return_value=native),
        ):
            projected = scene(character)
            self.assertEqual([row["instance_id"] for row in projected], [instance])
            self.assertTrue(
                quest_npc.qualified_placement(projected[0], published=published)
            )
            self.assertNotEqual(
                conversation.placement_signature(projected[0]),
                conversation.placement_signature(source),
            )
            self.assertEqual(scene(other), ())
            self.assertEqual(scene(character, 0), ())
            self.assertEqual(scene(character, instance + 1), ())
            session, packets = quest_npc.begin(
                self.store,
                accounts[0],
                generations[0],
                character,
                source["actor_id"],
                755,
                character_provider=lambda: character,
                rows_provider=lambda: scene(character),
            )
            self.assertEqual(packets[0][0], npc_dialogue.OPEN_RESPONSE)
            self.assertEqual(session.quest_dungeon_instance, instance)
            with self.assertRaisesRegex(ValueError, "choice was not offered"):
                quest_npc.choose(
                    self.store,
                    accounts[0],
                    generations[0],
                    character,
                    session,
                    struct.pack(">ii", 3456, 8978),
                )
            with self.store.connection() as db:
                db.execute(
                    "UPDATE dungeon_instance_members SET session_generation='replaced' "
                    "WHERE instance_id=%s AND character_id=%s",
                    (instance, owners[0]),
                )
            self.assertEqual(scene(character), ())
            with self.assertRaisesRegex(ValueError, "Unavailable owned dungeon"):
                quest_npc.choose(
                    self.store,
                    accounts[0],
                    generations[0],
                    character,
                    session,
                    struct.pack(">ii", 3456, 8626),
                )

            with self.store.connection() as db:
                db.execute(
                    "UPDATE dungeon_instance_members SET session_generation=%s "
                    "WHERE instance_id=%s AND character_id=%s",
                    (generations[0], instance, owners[0]),
                )
                state = storage.load_locked(db, owners[0])
                state["completed"] = sorted(set(state["completed"]) | {2910})
                state["completion_dates"]["2910"] = int(
                    self.store.now().timestamp() * 1000
                )
                storage.store(db, owners[0], state)
            outcome = quest_npc.choose(
                self.store,
                accounts[0],
                generations[0],
                character,
                session,
                struct.pack(">ii", 3456, 8978),
            )
            self.assertEqual(outcome["completed"], [2961])
            self.assertEqual(outcome["new_objectives"], [6185])
            self.assertNotIn(13312, {opcode for opcode, _ in outcome["packets"]})
            with self.store.connection() as db:
                rewards = db.execute(
                    "SELECT reward_key,cycle_key,delivered_at IS NOT NULL AS delivered "
                    "FROM character_achievement_reward_outbox "
                    "WHERE character_id=%s AND achievement_id=2961",
                    (owners[0],),
                ).fetchall()
                self.assertEqual(
                    rewards, [dict(reward_key="4582", cycle_key="once", delivered=True)]
                )
                self.assertNotIn(2961, storage.load_locked(db, owners[0])["running"])
