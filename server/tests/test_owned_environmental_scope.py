"""Regression covering shared territorial admission and durable scope isolation."""
from test_environmental_regional_schedule import EnvironmentalRegionalScheduleTests


class OwnedEnvironmentalScopeTests(EnvironmentalRegionalScheduleTests):
    def select_fixture_location(self, instance):
        self.location = dict(map_id=527, instance_id=instance, region_id=17)
        actor = dict(self.character, instance_id=instance)
        self.presence_world.join(self.generation, object(), actor)

    def owned_visit(self):
        owner = self.character["id"]
        with self.store.connection() as db:
            party = db.execute(
                "INSERT INTO player_parties(leader_id,dungeon_solo) VALUES(%s,true) RETURNING id",
                (owner,),
            ).fetchone()["id"]
            db.execute(
                "INSERT INTO player_party_members(character_id,party_id) VALUES(%s,%s)",
                (owner, party),
            )
            visit = db.execute(
                "INSERT INTO dungeon_instances(party_id,party_revision,created_by_character_id,"
                "template_id,definition_id,entry_map_id,entry_object_id,entry_destination_id,start_map_id) "
                "VALUES(%s,1,%s,1,1,527,1,1,527) RETURNING instance_id",
                (party, owner),
            ).fetchone()["instance_id"]
            db.execute(
                "INSERT INTO dungeon_instance_members(instance_id,party_id,character_id,"
                "session_generation,party_revision,role) VALUES(%s,%s,%s,%s,1,'leader')",
                (visit, party, owner, self.generation),
            )
        return visit

    def check_isolation(self, profile):
        owned = self.owned_visit()
        with self.store.connection() as db:
            archived = db.execute(
                "INSERT INTO environmental_event_instances "
                "(profile_key,version,map_id,world_instance_id,region_id,cycle_key,"
                "started_at_ms,deadline_ms,state,terminal_at_ms) "
                "VALUES(%s,1,527,%s,17,90,%s,%s,'expired',%s) RETURNING *",
                (
                    profile,
                    owned,
                    self.now_ms - 100000,
                    self.now_ms - 40000,
                    self.now_ms - 40000,
                ),
            ).fetchone()

        self.select_fixture_location(owned)
        self.assertEqual(
            self.direct_refresh(self.account, self.character, self.now_ms)["instances"],
            [],
        )
        with self.store.connection() as db:
            self.assertEqual(
                db.execute(
                    "SELECT * FROM environmental_event_instances WHERE world_instance_id=%s",
                    (owned,),
                ).fetchall(),
                [archived],
            )
            self.assertIsNone(
                db.execute(
                    "SELECT 1 FROM environmental_regional_schedule_slots WHERE world_instance_id=%s",
                    (owned,),
                ).fetchone()
            )
            self.assertIsNone(
                db.execute(
                    "SELECT 1 FROM environmental_participants WHERE instance_id=%s",
                    (archived["instance_id"],),
                ).fetchone()
            )

        # An independent live environmental scope with a nonzero ID remains
        # legal; authority comes from ownership rows, not coordinate or ID guesses.
        for instance in (17, 0):
            self.select_fixture_location(instance)
            result = self.direct_refresh(self.account, self.character, self.now_ms)
            (event,) = result["instances"]
            self.assertEqual(
                (event["profile_key"], event["world_instance_id"]), (profile, instance)
            )

    def test_owned_run_excludes_round_robin_territorial_admission(self):
        self.bulk_profiles(count=1)
        self.check_isolation("bulk-000")

    def test_owned_run_excludes_unscheduled_territorial_admission(self):
        self.profile()
        self.check_isolation("test-policy")
