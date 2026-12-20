"""Check the opt-in against the actual exit transaction in an isolated test schema."""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from postgres_case import PostgresCase
from psycopg.types.json import Jsonb


from wakfu_server import owned_story_terminal_returns as returns

PROFILE_PATH = (
    Path(__file__).resolve().parents[1]
    / "wakfu_server/maps/owned_story_profiles/misty-isle-swamp-guard-trial-1401.json"
)
PROFILE = json.loads(PROFILE_PATH.read_text())
TARGET = dict(map_id=1401, instance_id=0, x=57, y=-110, z=2)


class ScopedPolicyTest(TestCase):
    def test_abandonment_requires_explicit_single_owner_policy(self):
        policy = returns.policy(PROFILE)
        self.assertEqual(policy["abandon"], {"kind": "recorded_entry"})
        db = Mock()
        legacy = dict(policy)
        del legacy["abandon"]
        self.assertIsNone(returns._acknowledged_abandon(db, {}, legacy))
        db.execute.assert_not_called()
        with self.assertRaisesRegex(ValueError, "single-owner"):
            returns.policy(dict(PROFILE, maximum_members=2))
        bad = dict(policy, abandon={"kind": "qualified_entry_portal"})
        with self.assertRaisesRegex(ValueError, "recorded-entry"):
            returns.policy(dict(PROFILE, terminal_returns=bad))


class RecordedAbandonExitTest(PostgresCase):
    def test_ack_exits_with_no_merit_and_updates_instance_party_outbox(self):
        self._exercise_ack_exit(PROFILE, TARGET, (5622, 14139), (58, -110, 0), 11178)

    def test_automatic_solo_trial_exits_only_on_confirmed_abandon(self):
        def load(name):
            return json.loads(PROFILE_PATH.with_name(name + ".json").read_text())

        seed = load("huppermage-seed-1018")
        for name in ("discovery", "intermediate", "expert"):
            board = load(f"huppermage-sokoban-{name}-1019")
            self.assertEqual(
                returns.policy(board)["abandon"], {"kind": "recorded_entry"}
            )
        for other in (
            dict(seed, maximum_members=2),
            dict(seed, automatic_room_start=None),
            dict(
                seed,
                steps=[seed["steps"][0], dict(seed["steps"][1], kind="room_defeat")],
            ),
        ):
            self.assertNotIn("abandon", returns.policy(other))
        self._exercise_ack_exit(
            seed,
            dict(map_id=1018, instance_id=0, x=34, y=-35, z=-15),
            (3916, 8198),
            (0, -27, -8),
            5670,
        )
        self.assertNotIn("abandon", seed["terminal_returns"])

    def _exercise_ack_exit(self, profile, target, entry, arrival, objective):
        from wakfu_server.position_buffer import Positions

        map_id = target["map_id"]
        exterior = tuple(target[key] for key in ("x", "y", "z"))

        account = self.store.register(
            "isolated-swamp-abandon", "isolated-test-password"
        )["id"]
        owner = self.store.create_character(account, "Swamp Abandon")["id"]
        generation = self.store.begin_session(account)
        self.store.select_character(account, generation, owner)
        route = "isolated-swamp-abandon"
        with self.store.connection() as db:
            db.execute(
                "INSERT INTO dungeon_context_policy_versions(route_key,policy_version,template_id,definition_id,max_level,min_level,"
                "difficulty_level,is_difficulty_available,can_increase_difficulty,is_competitive_cancelled,allowed_ids,provenance) "
                "VALUES(%s,1,1,1,0,0,1,false,false,false,'{}','isolated test')",
                (route,),
            )
            party = db.execute(
                "INSERT INTO player_parties(leader_id,dungeon_solo) VALUES(%s,true) RETURNING id",
                (owner,),
            ).fetchone()["id"]
            db.execute(
                "INSERT INTO player_party_members(character_id,party_id) VALUES(%s,%s)",
                (owner, party),
            )
            instance = db.execute(
                "INSERT INTO dungeon_instances(party_id,party_revision,created_by_character_id,template_id,definition_id,"
                "entry_map_id,entry_object_id,entry_destination_id,start_map_id,context_route_key,context_policy_version) "
                "VALUES(%s,1,%s,1,1,%s,%s,%s,%s,%s,1) RETURNING instance_id",
                (party, owner, map_id, *entry, map_id, route),
            ).fetchone()["instance_id"]
            db.execute(
                "INSERT INTO dungeon_instance_members(instance_id,party_id,character_id,session_generation,party_revision,role) "
                "VALUES(%s,%s,%s,%s,1,'leader')",
                (instance, party, owner, generation),
            )
            db.execute(
                "INSERT INTO dungeon_transition_outbox(instance_id,party_id,transition_revision,character_id,session_generation,"
                "source_map_id,source_instance_id,source_x,source_y,source_z,destination_map_id,destination_instance_id,"
                "destination_x,destination_y,destination_z,transition_kind) "
                "VALUES(%s,%s,1,%s,%s,%s,0,%s,%s,%s,%s,%s,%s,%s,%s,'enter')",
                (
                    instance,
                    party,
                    owner,
                    generation,
                    map_id,
                    *exterior,
                    map_id,
                    instance,
                    *arrival,
                ),
            )
            db.execute(
                "UPDATE characters SET map_id=%s,instance_id=%s,x=%s,y=%s,z=%s WHERE id=%s",
                (map_id, instance, *arrival, owner),
            )
            db.execute(
                "INSERT INTO dungeon_room_runs(instance_id,party_id,catalog_hash,rooms) VALUES(%s,%s,%s,%s)",
                (instance, party, "a" * 64, Jsonb([{}])),
            )
            fight = db.execute(
                "INSERT INTO combat_fights(status) VALUES('aborted') RETURNING id"
            ).fetchone()["id"]
            db.execute(
                "INSERT INTO combat_fight_participants(fight_id,character_id,account_id,team,session_generation) VALUES(%s,%s,%s,0,%s)",
                (fight, owner, account, generation),
            )
            db.execute(
                "INSERT INTO dungeon_room_encounters(fight_id,instance_id,room_order,player_team) VALUES(%s,%s,1,0)",
                (fight, instance),
            )
            db.execute(
                "INSERT INTO fight_health_exits(fight_id,character_id,generation,reason) VALUES(%s,%s,%s,'abort')",
                (fight, owner, generation),
            )

        character = self.store.character(account, owner)
        positions = Positions(
            self.store, lease_active=lambda a, g, _c: (a, g) == (account, generation)
        )
        positions.attach(account, generation, character)
        runtime = SimpleNamespace(
            STORE=self.store,
            POSITIONS=positions,
            flush_positions=lambda **scope: positions.flush(**scope),
            COMBAT_SESSIONS=Mock(**{"lookup_character.return_value": None}),
            send_batch=Mock(),
        )
        state = SimpleNamespace(
            character=character,
            loaded=True,
            fight=None,
            combat_session=None,
            spectator_session=None,
            account_id=account,
            generation=generation,
            connection=Mock(),
            service=2,
        )
        session = SimpleNamespace(
            state=state, runtime=runtime, deliver_dungeon_transitions=Mock()
        )
        with (
            patch(
                "wakfu_server.owned_story_controller.recognizes_instance",
                side_effect=lambda _db, i: i == instance,
            ),
            patch(
                "wakfu_server.owned_story_controller._scope",
                return_value=(profile, {profile["steps"][0]["id"]}),
            ),
            patch.object(returns, "settle_return_objectives") as award,
        ):
            self.assertFalse(returns.poll(session))
            with self.store.connection() as db:
                db.execute(
                    "UPDATE fight_health_exits SET abandon_return_acknowledged_at=now() WHERE fight_id=%s",
                    (fight,),
                )
            self.assertTrue(returns.poll(session))
            award.assert_not_called()

        saved = self.store.character(account, owner)
        self.assertEqual({key: saved[key] for key in target}, target)
        session.deliver_dungeon_transitions.assert_called_once_with(before_action=True)
        state.character = saved
        self.assertFalse(returns.poll(session))
        with self.store.connection() as db:
            self.assertEqual(
                db.execute(
                    "SELECT status FROM dungeon_instances WHERE instance_id=%s",
                    (instance,),
                ).fetchone()["status"],
                "closed",
            )
            self.assertEqual(
                db.execute(
                    "SELECT status FROM dungeon_instance_members WHERE instance_id=%s",
                    (instance,),
                ).fetchone()["status"],
                "returned",
            )
            self.assertIsNone(
                db.execute(
                    "SELECT 1 FROM player_party_members WHERE party_id=%s", (party,)
                ).fetchone()
            )
            self.assertIsNone(
                db.execute(
                    "SELECT leader_id FROM player_parties WHERE id=%s", (party,)
                ).fetchone()["leader_id"]
            )
            encounter = db.execute(
                "SELECT status,result FROM dungeon_room_encounters WHERE fight_id=%s",
                (fight,),
            ).fetchone()
            self.assertEqual(encounter["status"], "aborted")
            self.assertTrue(encounter["result"]["aborted"])
            self.assertEqual(
                list(
                    db.execute(
                        "SELECT transition_kind,status,destination_instance_id FROM dungeon_transition_outbox WHERE instance_id=%s ORDER BY event_id",
                        (instance,),
                    )
                ),
                [
                    dict(
                        transition_kind="enter",
                        status="superseded",
                        destination_instance_id=instance,
                    ),
                    dict(
                        transition_kind="exit",
                        status="pending",
                        destination_instance_id=0,
                    ),
                ],
            )
            from wakfu_server.achievements import storage

            self.assertNotIn(objective, storage.load_locked(db, owner)["objectives"])
            self.assertIsNone(
                db.execute(
                    "SELECT 1 FROM character_achievement_events WHERE character_id=%s AND event_key LIKE 'owned-story-terminal-return:%%'",
                    (owner,),
                ).fetchone()
            )


if __name__ == "__main__":
    import unittest

    unittest.main()
