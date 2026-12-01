"""5708 consumes a real owned entrance and scopes the starter items to the account."""

from contextlib import nullcontext
import json
from unittest import TestCase
from unittest.mock import Mock, patch

from psycopg.pq import TransactionStatus

from wakfu_server import haven_bag, haven_ranch, native_catalog, quest_npc
from wakfu_server.achievements import (
    haven_ranch_mission,
    mission_toolkit_planner,
    rewards,
)
from wakfu_server.dungeon_achievement_authority import queries_from_state
from wakfu_server.paths import SERVER_ROOT


def progress(*, completed=(), running=(), objectives=()):
    return {
        "completed": list(completed),
        "running": list(running),
        "objectives": list(objectives),
        "tracking": [],
        "recent": [],
        "variables": {},
        "completion_dates": {},
    }


class HavenRanchMissionTests(TestCase):
    def test_real_emerald_arrival_requires_personal_custody_and_current_lease(self):
        outside = dict(id=7, account_id=3, map_id=527, instance_id=0, x=1, y=2, z=0)
        bag = haven_bag.HavenBagSession(outside)
        child = haven_ranch.RanchSession(
            bag, bag.inside, haven_ranch.destination(35), lease="one", now_ms=1000
        )
        foreign = haven_bag.HavenBagSession(
            outside, owner=dict(outside, id=8, account_id=4)
        )
        visit = haven_ranch.RanchSession(
            foreign,
            foreign.inside,
            haven_ranch.destination(35),
            lease="one",
            now_ms=1000,
        )
        self.assertTrue(visit.owns(visit.inside))
        store = Mock()
        db = Mock()
        store.connection.return_value = nullcontext(db)
        store.character.return_value = outside
        with patch.object(
            haven_ranch_mission.mission_toolkit, "settle", return_value=["credit"]
        ) as settle:
            self.assertEqual(
                haven_ranch_mission.settle_emerald_entry(
                    store, 3, "one", visit.inside, visit
                ),
                [],
            )
            self.assertEqual(
                haven_ranch_mission.settle_emerald_entry(
                    store, 9, "one", child.inside, child
                ),
                [],
            )
            with self.assertRaisesRegex(ValueError, "Expired ranch actor lease"):
                haven_ranch_mission.settle_emerald_entry(
                    store, 3, "old", child.inside, child
                )
            store.connection.assert_not_called()
            self.assertEqual(
                haven_ranch_mission.settle_emerald_entry(
                    store, 3, "one", child.inside, child
                ),
                ["credit"],
            )
            store.lock_character.assert_called_once_with(db, 3, "one", 7, selected=True)
            bounded = settle.call_args.args[2]
            self.assertEqual(
                (bounded["map_id"], bounded["instance_id"]), (1440, bag.bag_instance_id)
            )
            self.assertEqual((outside["map_id"], outside["instance_id"]), (527, 0))
            self.assertEqual(
                settle.call_args.kwargs, {"only_profile": "haven-ranch-introduction"}
            )

    def test_original_admission_order_and_item_rewards(self):
        profile = json.loads(
            (
                SERVER_ROOT
                / "wakfu_server/achievements/mission_profiles/haven-ranch-introduction.json"
            ).read_bytes()
        )
        with native_catalog._database().connection() as db:
            db.execute("SET TRANSACTION READ ONLY")
            rows = db.execute(
                "SELECT definition_id,data FROM native_quest_metadata_definitions "
                "WHERE revision=(SELECT revision FROM native_quest_metadata_releases ORDER BY imported_at DESC LIMIT 1) "
                "AND definition_id IN (5569,5708)"
            ).fetchall()
        definitions = {row["definition_id"]: row["data"]["native"] for row in rows}
        actor = dict(id=7, account_id=3, level=20, map_id=1440, instance_id=7)

        def plan(state, event, who=actor):
            return mission_toolkit_planner.plan(
                state,
                definitions,
                profile,
                event,
                character=who,
                store=Mock(),
                now_ms=1000,
            )

        ready = dict(kind="character_ready", reference=0, quantity=1)
        self.assertNotIn(5708, plan(progress(), ready)[0]["running"])
        self.assertNotIn(
            5708,
            plan(progress(completed=(5569,)), ready, dict(actor, level=19))[0][
                "running"
            ],
        )
        self.assertIn(5708, plan(progress(completed=(5569,)), ready)[0]["running"])
        entry = dict(kind="haven_ranch_entered", reference=1, quantity=1)
        self.assertFalse(plan(progress(completed=(5569,), running=(5708,)), entry)[2])
        earned = progress(completed=(5569,), running=(5708,), objectives=(11675, 11676))
        self.assertFalse(plan(earned, entry, dict(actor, map_id=527))[2])
        after, intents, objectives, completed = plan(earned, entry)
        self.assertEqual((objectives, completed), ([11677], [5708]))
        self.assertEqual(
            {row["d"]: row["ckl"][0] for _, row in intents if row["ckk"] is True},
            rewards.HAVEN_RANCH_STARTER_REWARDS,
        )
        self.assertEqual(plan(after, entry)[1:], ([], [], []))

    def test_account_claim_is_reused_by_another_eligible_character(self):
        database = Mock()
        database.info.transaction_status = TransactionStatus.INTRANS
        reward = dict(d=10591, aeV=5, ckk=True, ckl=[33032, 1])
        entitlement = dict(
            achievement_id=5708, cycle_key="once", reward_key="10591", payload=reward
        )
        pending = dict(payload=reward, delivered_at=None)
        inserted = dict(reward_id=10591)
        owner = dict(id=7, account_id=3)
        account = dict(id=3)
        database.execute.return_value.fetchone.side_effect = [
            account,
            owner,
            pending,
            inserted,
            account,
            dict(id=8),
            pending,
            None,
            dict(achievement_id=5708, payload=reward),
        ]
        with patch.object(rewards, "_item", return_value=["starter"]) as item:
            store = Mock()
            self.assertEqual(
                rewards.grant(database, store, owner, reward, entitlement=entitlement),
                ["starter"],
            )
            self.assertEqual(
                rewards.grant(
                    database, store, dict(owner, id=8), reward, entitlement=entitlement
                ),
                [],
            )
            with self.assertRaisesRegex(ValueError, "starter reward entitlement"):
                rewards.grant(
                    database,
                    store,
                    owner,
                    reward,
                    entitlement=dict(entitlement, achievement_id=5569),
                )
            item.assert_called_once_with(database, store, owner, 33032, 1)
        claims = [
            entry.args
            for entry in database.execute.call_args_list
            if "INSERT INTO account_achievement_reward_claims" in entry.args[0]
        ]
        self.assertEqual(
            [args[1][:4] for args in claims], [(3, 10591, 5708, 7), (3, 10591, 5708, 8)]
        )

    def test_otomai_native_action_requires_one_installed_tutorial_fact(self):
        action = "GetInstanceId() == 1385 and (IsAchievementObjectiveComplete(10596) or IsAchievementComplete(5154))"
        actor = dict(id=7, account_id=3, level=20, map_id=1385, instance_id=0)
        without = queries_from_state(progress())
        self.assertFalse(quest_npc._criterion(Mock(), actor, action, without))
        for evidence in (progress(completed=(5154,)), progress(objectives=(10596,))):
            authority = queries_from_state(evidence)
            self.assertTrue(quest_npc._criterion(Mock(), actor, action, authority))
            self.assertFalse(
                quest_npc._criterion(Mock(), dict(actor, map_id=527), action, authority)
            )
