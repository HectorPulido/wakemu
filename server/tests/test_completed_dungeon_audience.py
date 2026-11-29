"""Verify the opt-in audience requires the selected winner of this completed run."""

from unittest.mock import patch

from postgres_case import PostgresCase
from wakfu_server import quest_npc

from wakfu_server import quest_dungeon_scope as scope


class CompletedDungeonAudienceTests(PostgresCase):
    def test_real_membership_and_exact_final_receipt(self):
        selected = []
        for label in ("A", "B"):
            account = self.store.register(f"postboss-{label}", "fixture-password")["id"]
            owner = self.store.create_character(account, f"Postboss {label}")["id"]
            generation = self.store.begin_session(account)
            self.store.select_character(account, generation, owner)
            selected.append((account, owner, generation))
        with self.store.connection() as db:
            party = db.execute(
                "INSERT INTO player_parties(leader_id) VALUES(%s) RETURNING id",
                (selected[0][1],),
            ).fetchone()["id"]
            for account, owner, generation in selected:
                db.execute(
                    "INSERT INTO player_party_members(character_id,party_id) VALUES(%s,%s)",
                    (owner, party),
                )
            visit = db.execute(
                "INSERT INTO dungeon_instances(party_id,party_revision,created_by_character_id,"
                "template_id,definition_id,entry_map_id,entry_object_id,entry_destination_id,start_map_id) "
                "VALUES(%s,1,%s,156,153,1210,25350,2218,963) RETURNING instance_id",
                (party, selected[0][1]),
            ).fetchone()["instance_id"]
            for index, (account, owner, generation) in enumerate(selected):
                db.execute(
                    "INSERT INTO dungeon_instance_members(instance_id,party_id,character_id,"
                    "session_generation,party_revision,role) VALUES(%s,%s,%s,%s,1,%s)",
                    (visit, party, owner, generation, "member" if index else "leader"),
                )
                db.execute(
                    "UPDATE characters SET map_id=963,instance_id=%s,x=41,y=-27,z=-20 WHERE id=%s",
                    (visit, owner),
                )
            actors = [
                self.store.character(account, owner, db)
                for account, owner, _ in selected
            ]
            declaration = {
                "row": {"map_id": 963, "instance_id": 0},
                "activation_policy": "already_running",
                "dungeon_scope": {
                    "definition_id": 153,
                    "template_id": 156,
                    "criterion": "IsAchievementRunning(5715)",
                    "evidence": "Exact private dungeon audience fixture.",
                },
            }
            scope.validate(declaration, lambda _: None)
            with patch.object(quest_npc, "personal_offer_visible", return_value=True):
                self.assertEqual(
                    scope.qualified_instance(db, self.store, actors[0], declaration),
                    visit,
                )
                declaration["dungeon_scope"]["requires_completed_run"] = True
                scope.validate(declaration, lambda _: None)
                self.assertIsNone(
                    scope.qualified_instance(db, self.store, actors[0], declaration)
                )
                db.execute(
                    "INSERT INTO dungeon_room_runs(instance_id,party_id,catalog_hash,rooms,current_room,"
                    "status,revision) VALUES(%s,%s,%s,'[{},{}]',2,'completed',2)",
                    (visit, party, "a" * 64),
                )
                self.assertIsNone(
                    scope.qualified_instance(db, self.store, actors[0], declaration)
                )
                fight = db.execute(
                    "INSERT INTO combat_fights(status) VALUES('finished') RETURNING id"
                ).fetchone()["id"]
                db.execute(
                    "INSERT INTO dungeon_room_encounters(fight_id,instance_id,room_order,player_team,"
                    "status,result_revision,result) "
                    """VALUES(%s,%s,2,0,'victory',2,'{"completed":true,"victory":true}')""",
                    (fight, visit),
                )
                for team, (account, owner, _) in enumerate(selected):
                    db.execute(
                        "INSERT INTO combat_fight_participants(fight_id,character_id,account_id,team) "
                        "VALUES(%s,%s,%s,%s)",
                        (fight, owner, account, team),
                    )
                self.assertEqual(
                    scope.qualified_instance(
                        db, self.store, actors[0], declaration, lock=True
                    ),
                    visit,
                )
                self.assertIsNone(
                    scope.qualified_instance(db, self.store, actors[1], declaration)
                )
                self.assertIsNone(
                    scope.qualified_instance(
                        db,
                        self.store,
                        dict(actors[0], instance_id=visit + 1),
                        declaration,
                    )
                )


if __name__ == "__main__":
    import unittest

    unittest.main()
