"""The timed Canyon controls require the actor's genuine finished owned run."""

from contextlib import ExitStack, nullcontext
from datetime import datetime, timedelta, timezone
import struct
from unittest import TestCase
from unittest.mock import Mock, patch

from postgres_case import PostgresCase
from wakfu_server import native_generic_rewards as service
from wakfu_server.achievements import storage


class CanyonMemberPostgresTests(PostgresCase):
    def test_only_current_winning_member_of_completed_main_run_qualifies(self):
        accounts = [
            self.store.register(f"canyon-owner-{i}", "local-fixture-password")["id"]
            for i in range(2)
        ]
        owners = [
            self.store.create_character(account, name)["id"]
            for account, name in zip(accounts, ("Canyon Leader", "Canyon Member"))
        ]
        generations = [self.store.begin_session(account) for account in accounts]
        for account, generation, owner in zip(accounts, generations, owners):
            self.store.select_character(account, generation, owner)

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
            db.execute(
                "INSERT INTO dungeon_context_policy_versions(route_key,policy_version,template_id,"
                "definition_id,max_level,min_level,difficulty_level,is_difficulty_available,"
                "can_increase_difficulty,is_competitive_cancelled,allowed_ids,provenance) "
                "VALUES('native_dungeon_156',4,159,156,0,186,1,true,true,false,'{}','Canyon fixture') "
                "ON CONFLICT DO NOTHING"
            )
            instance = db.execute(
                "INSERT INTO dungeon_instances(party_id,party_revision,created_by_character_id,"
                "template_id,definition_id,entry_map_id,entry_object_id,entry_destination_id,"
                "start_map_id,context_route_key,context_policy_version) "
                "VALUES(%s,1,%s,159,156,1252,31867,4035,1257,'native_dungeon_156',4) "
                "RETURNING instance_id",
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
                "INSERT INTO dungeon_room_runs(instance_id,party_id,catalog_hash,rooms,current_room) "
                "VALUES(%s,%s,%s,'[{},{},{}]',3)",
                (instance, party, "a" * 64),
            )
            fight = db.execute(
                "INSERT INTO combat_fights(status) VALUES('finished') RETURNING id"
            ).fetchone()["id"]
            db.execute(
                "INSERT INTO combat_fight_participants(fight_id,character_id,account_id,team) "
                "VALUES(%s,%s,%s,0)",
                (fight, owners[0], accounts[0]),
            )
            db.execute(
                "INSERT INTO dungeon_room_encounters(fight_id,instance_id,room_order,player_team,"
                "status,result_revision,result) VALUES(%s,%s,3,0,'victory',1,'{\"victory\":true}')",
                (fight, instance),
            )
            leader, member = [
                dict(id=owner, account_id=account, map_id=1257, instance_id=instance)
                for owner, account in zip(owners, accounts)
            ]
            self.assertFalse(
                service._completed_canyon_member(db, leader, generations[0])
            )
            db.execute(
                "UPDATE dungeon_room_runs SET status='completed' WHERE instance_id=%s",
                (instance,),
            )
            self.assertFalse(
                service._completed_canyon_member(db, leader, generations[0])
            )
            db.execute(
                'UPDATE dungeon_room_encounters SET result=\'{"victory":true,"completed":true}\' '
                "WHERE fight_id=%s",
                (fight,),
            )
            self.assertTrue(
                service._completed_canyon_member(db, leader, generations[0])
            )
            self.assertFalse(
                service._completed_canyon_member(db, member, generations[1])
            )
            self.assertFalse(service._completed_canyon_member(db, leader, "replaced"))
            self.assertFalse(
                service._completed_canyon_member(
                    db, dict(leader, instance_id=0), generations[0]
                )
            )
            db.execute(
                "UPDATE dungeon_instance_members SET status='returned',ended_at=now() "
                "WHERE instance_id=%s AND character_id=%s",
                (instance, owners[0]),
            )
            self.assertFalse(
                service._completed_canyon_member(db, leader, generations[0])
            )


class CanyonBombTimerTests(TestCase):
    def test_same_winner_and_original_pose_are_rechecked_after_five_seconds(self):
        owner = dict(id=7, account_id=2, map_id=1257, instance_id=84, x=-52, y=-3, z=1)
        start = datetime(2026, 11, 25, tzinfo=timezone.utc)
        store, db = Mock(), Mock()
        store.connection.return_value = nullcontext(db)
        store.now.return_value = start
        store.character.return_value = owner
        action = service._TIMED_CANYON_ACTIONS[32112]
        rule = dict(
            policy_id=100,
            map_id=1257,
            object_id=32112,
            descriptor_id=1417,
            wire_action=0,
            group_cog=5000,
            group_cod=0,
            group_coe=0,
            group_cof=False,
            action_criterion="",
            lifecycle_mode="ONCE_PER_CHARACTER_RECONSTRUCTED",
            approaches=[[-52, -3, 1], [-51, -4, 1]],
            effects=[
                dict(
                    effect_reference=3218,
                    effect_type=1,
                    parameters=["false"],
                    criterion=action.criterion,
                )
            ],
        )
        progress = dict(running=[4671], completed=[], objectives=[9651])
        body = struct.pack(">qHH", 32112, 0, 0)
        events = {}

        def record(_db, _actor, key, payload):
            if key in events:
                return False
            events[key] = dict(payload)
            return True

        def execute(query, params=()):
            payload = (
                events.get(params[1])
                if "character_achievement_events" in query
                else None
            )
            return Mock(fetchone=lambda: {"payload": payload} if payload else None)

        db.execute.side_effect = execute

        def begin():
            return service.begin_operation(
                store, 2, "lease", owner, body, loaded=True, blocked=False
            )

        def claim(ticket):
            return service.claim(
                store, 2, "lease", owner, body, loaded=True, operation_ticket=ticket
            )

        with ExitStack() as checks:
            for patched in (
                patch.object(service, "_rule", return_value=rule),
                patch.object(service, "_source"),
                patch.object(service, "external_quest_scripts", return_value=set()),
                patch("wakfu_server.paid_containers._leased_owner"),
                patch("wakfu_server.simple_item_actions._idle"),
                patch(
                    "wakfu_server.dungeon_optional_votes.reward_scope",
                    return_value=None,
                ),
                patch(
                    "wakfu_server.achievements.chest_scripts.packets",
                    return_value=[(13270, b"native")],
                ),
                patch("wakfu_server.dungeon_criteria.evaluate", return_value=True),
                patch.object(storage, "load_locked", return_value=progress),
                patch.object(storage, "record_event", side_effect=record),
            ):
                checks.enter_context(patched)
            authorized = checks.enter_context(
                patch.object(service, "_completed_canyon_member", return_value=False)
            )
            settle = checks.enter_context(
                patch(
                    "wakfu_server.achievements.mission_toolkit.settle", return_value=[]
                )
            )
            with self.assertRaisesRegex(ValueError, "unfinished quest stage"):
                begin()
            authorized.return_value = True
            progress["objectives"] = []
            with self.assertRaisesRegex(ValueError, "unfinished quest stage"):
                begin()
            progress["objectives"] = [9651]
            ticket = begin()
            store.now.return_value = start + timedelta(milliseconds=4999)
            with self.assertRaisesRegex(ValueError, "original occupation"):
                claim(ticket)
            store.now.return_value = start + timedelta(seconds=5)
            owner.update(x=-51, y=-4)
            with self.assertRaisesRegex(ValueError, "original occupation"):
                claim(ticket)
            owner.update(x=-52, y=-3)
            authorized.return_value = False
            with self.assertRaisesRegex(ValueError, "unfinished quest stage"):
                claim(ticket)
            settle.assert_not_called()
            authorized.return_value = True
            self.assertEqual(claim(ticket)["visual_packets"], [(13270, b"native")])
            with self.assertRaisesRegex(ValueError, "already completed"):
                claim(ticket)
            settle.assert_called_once()
            self.assertEqual(
                settle.call_args.args[-2:], ("generic_action_completed", 32112)
            )
