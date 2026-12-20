"""Owned native ration drops, delivery counter and ten-unit payment."""

import json
from pathlib import Path
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from psycopg.types.json import Jsonb
from postgres_case import PostgresCase
from tools import install_quest_interactions
from wakfu_server import (
    combat_drop_delivery,
    combat_drops,
    native_quest_complex_loot as loot,
    quest_npc,
)
from wakfu_server.achievements import (
    interactive_missions,
    latatouille,
    mission_toolkit,
    storage,
)
from wakfu_server.achievements.combat_loot_events import settle_received
from wakfu_server.character_levels import XP_BY_LEVEL
from wakfu_server.items import quest_inventory


class RationDrops(unittest.TestCase):
    def test_existing_surplus_blocks_only_new_rations(self):
        db = Mock()
        db.execute.return_value.fetchone.return_value = {"quantity": 12}
        gear = SimpleNamespace(item_reference=17226, success=True, quantity=1)
        ration = SimpleNamespace(item_reference=17540, success=True, quantity=1)
        self.assertEqual(latatouille.limit_new_awards(db, 29, [gear]), (gear,))
        db.execute.assert_not_called()
        self.assertEqual(
            latatouille.limit_new_awards(db, 29, [ration, gear, ration]), (gear,)
        )
        db.execute.assert_called_once()
        self.assertEqual(db.execute.call_args.args[1], (29, 17540))

    def test_only_original_public_winners_while_collecting(self):
        original = [dict(id=-ref, ref=ref) for ref in (2553, 2561)]
        snapshot = dict(running=[1513], active=[1513], completed=[], objectives=[])
        group = dict(
            map_id=1384,
            group_id=4,
            revision=3,
            team=0,
            account_id=55,
            members=original,
            snapshot=snapshot,
        )
        actors = {29: SimpleNamespace(controlled=True, owner_id=55, team=0)}
        for m in original:
            actors[m["id"]] = SimpleNamespace(controlled=False, team=1, hp=0)
        fight = SimpleNamespace(
            id=113,
            phase="finished",
            winner=0,
            actors=actors,
            events=[{"kind": "death", "actor_id": m["id"]} for m in original],
        )
        active = dict(latatouille.PAYMENT, bindings=[latatouille.COUNTER])
        db = Mock()
        db.execute.side_effect = lambda sql, *args: Mock(
            fetchone=Mock(return_value=group if "combat_groups" in sql else active)
        )

        def permission():
            return loot.public_group_permission(
                db, 113, 29, fight=fight, original_monsters=original
            )

        eligible = permission()
        drops = combat_drops.plan_player_drops(
            monsters=[dict(actor_id=m["id"], reference=m["ref"]) for m in original],
            character_id=29,
            prospecting_bonus=0,
            can_loot=True,
            fight_context={"quest_complex_loot": eligible},
            rng=lambda upper: 0,
        )
        self.assertEqual(
            [
                (d.monster_reference, d.quantity)
                for d in drops
                if d.item_reference == 17540
            ],
            [(2553, 1), (2561, 1)],
        )
        with patch.dict(snapshot, running=[], active=[]):
            self.assertIsNone(permission())
        with patch.dict(snapshot, objectives=[2831]):
            self.assertIsNone(permission())
        with patch.dict(group, map_id=1397):
            self.assertIsNone(permission())
        with patch.object(fight, "events", fight.events[:1]):
            self.assertIsNone(permission())
        with patch.dict(active, required_quantity=9):
            with self.assertRaisesRegex(ValueError, "Latatouille"):
                permission()


class RationDelivery(PostgresCase):
    def test_receipts_replay_counter_and_paid_storeroom(self):
        account = self.store.register("latatouille", "local-ration-test")["id"]
        owner = self.store.create_character(account, "Ration Runner")["id"]
        generation = self.store.begin_session(account)
        self.store.select_character(account, generation, owner)
        base = Path(latatouille.__file__).parent
        quest = next(
            row
            for row in quest_npc._reviewed_source()["definitions"]
            if row["d"] == 1513
        )
        revision = "a" * 64
        with self.store.connection() as db:
            db.execute(
                "INSERT INTO native_quest_metadata_releases"
                "(revision,source_sha256,source_export,definition_count) VALUES(%s,%s,%s,1)",
                (revision, Jsonb({"fixture": "Latatouille"}), b"ration"),
            )
            db.execute(
                "INSERT INTO native_quest_metadata_definitions(revision,definition_id,data) "
                "VALUES(%s,1513,%s)",
                (revision, Jsonb({"native": quest})),
            )
            mission_toolkit.install(
                db,
                json.loads(
                    (base / "mission_profiles/wabbit-latatouille.json").read_text()
                ),
                activate=True,
            )
            install_quest_interactions.install(
                db,
                json.loads(
                    (base / "quest_interactions/wabbit-latatouille.json").read_text()
                ),
                revision,
            )
            for row in loot.contracts():
                if row["quest_id"] == 1513:
                    latatouille.validate_consumer(db, row)
            db.execute(
                "UPDATE characters SET level=125,map_id=1384,instance_id=0,x=-61,y=-49,z=6 "
                "WHERE id=%s",
                (owner,),
            )
            db.execute(
                "UPDATE character_progression SET xp=%s WHERE character_id=%s",
                (XP_BY_LEVEL[125], owner),
            )
            state = storage.load_locked(db, owner)
            state["running"] = [1513]
            state["variables"]["320"] = 0
            storage.store(db, owner, state)

        def activate():
            return interactive_missions.interact(
                self.store,
                account,
                generation,
                self.store.character(account, owner),
                struct.pack(">qHH", 19887, 0, 0),
                loaded=True,
                blocked=False,
            )

        def receive(refs, expected):
            with self.store.connection() as db:
                fight = db.execute(
                    "INSERT INTO combat_fights(status) VALUES('finished') RETURNING id"
                ).fetchone()["id"]
                db.execute(
                    "INSERT INTO combat_fight_participants(fight_id,character_id,account_id,team) "
                    "VALUES(%s,%s,%s,0)",
                    (fight, owner, account),
                )
                members = [dict(id=-n, ref=ref) for n, ref in enumerate(refs, 1)]
                db.execute(
                    "INSERT INTO combat_groups(map_id,instance_id,group_id,members,status,"
                    "generation,fight_id,revision) VALUES(1384,0,%s,%s,'fighting',%s,%s,1)",
                    (fight, Jsonb(members), generation, fight),
                )
                db.execute(
                    "INSERT INTO fight_rewards(generation,fight_id,character_id,account_id,xp,kamas,"
                    "created_at,start_xp,end_xp,start_level,end_level) "
                    "VALUES(%s,%s,%s,%s,0,0,CURRENT_TIMESTAMP,0,0,125,125)",
                    (generation, fight, owner, account),
                )
                result = dict(
                    winner_team=0,
                    winners=[dict(player=True, character_id=owner)],
                    losers=[dict(monster_reference=ref) for ref in refs],
                )
                db.execute(
                    "INSERT INTO fight_reward_policy_receipts(fight_id,character_id,account_id,"
                    "generation,policy_version,snapshot,snapshot_sha256,xp,kamas) "
                    "VALUES(%s,%s,%s,%s,1,%s,%s,0,0)",
                    (
                        fight,
                        owner,
                        account,
                        generation,
                        Jsonb(dict(context=result)),
                        "0" * 64,
                    ),
                )
                permission = loot.permission(db, fight, owner)
                args = dict(
                    account_id=account,
                    generation=generation,
                    character_id=owner,
                    fight_id=fight,
                    monsters=[
                        dict(actor_id=m["id"], reference=m["ref"]) for m in members
                    ],
                    prospecting_bonus=0,
                    can_loot=True,
                    rng=lambda upper: upper // 5,
                    fight_context={"quest_complex_loot": permission},
                )
                batch = combat_drops.resolve(self.store, db, **args)
                report = combat_drops.report_loots(batch)
                self.assertEqual(
                    sum(r["quantity"] for r in report if r["reference"] == 17540),
                    expected,
                )
                self.assertEqual(
                    sum(r["reference"] == 17226 for r in report), refs.count(2553)
                )
                combat_drop_delivery.apply(self.store, db, batch)
                character = self.store.character(account, owner, db)
                settle_received(db, self.store, character, fight_id=fight)
                replay = combat_drops.resolve(self.store, db, **args)
                self.assertTrue(replay.replayed)
                self.assertCountEqual(combat_drops.report_loots(replay), report)
                combat_drop_delivery.apply(self.store, db, replay)
                self.assertEqual(
                    settle_received(db, self.store, character, fight_id=fight), []
                )
                return storage.load_locked(db, owner)

        for _ in range(3):
            early = receive([2553] * 3, 3)
        self.assertEqual(early["variables"]["320"], 9)
        self.assertNotIn(2831, early["objectives"])
        self.assertFalse(activate()["applied"])
        ready = receive([2553, 2561, 2553], 1)
        self.assertEqual(ready["variables"]["320"], 10)
        self.assertIn(2831, ready["objectives"])
        self.assertEqual(
            quest_inventory.quantity(self.store.character(account, owner), [17540]), 10
        )
        self.assertEqual(activate()["completed"], [1513])
        self.assertFalse(activate()["applied"])
        with self.store.connection() as db:
            self.assertIn(1513, storage.load_locked(db, owner)["completed"])
            self.assertFalse(
                any(r["reference"] == 17540 for r in quest_inventory.load(db, owner))
            )
            self.assertEqual(
                db.execute(
                    "SELECT count(*) AS n FROM character_achievement_reward_outbox "
                    "WHERE character_id=%s AND achievement_id=1513 AND reward_key='2661' "
                    "AND delivered_at IS NOT NULL",
                    (owner,),
                ).fetchone()["n"],
                1,
            )
