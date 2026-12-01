"""Focused source and calendar tests for the archived Bestial workshop."""

from copy import deepcopy
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch

from wakfu_server import bestial_dialogue, craft_station, native_generic_rewards
from wakfu_server.achievements import bestial_cuisine as cuisine, bestial_hunts, rewards

NOW = bestial_hunts.FIRST_MS + 60000
_, CYCLE = bestial_hunts.selected(NOW)
CHARACTER = dict(
    id=12, account_id=34, map_id=527, instance_id=0, level=10, hp=300, x=27, y=-36, z=4
)
PERIOD = dict(cycle_index=CYCLE, completed_at_ms=None)


def state():
    return dict(
        variables={},
        running=[5511, 5512],
        completed=[],
        objectives=[11399, 11400, 11401, 11402, 11403, 11412],
        tracking=[],
        recent=[],
        completion_dates={},
    )


def daily():
    rows = [
        dict(
            d=identity,
            ckc=f"IsAchievementObjectiveComplete({previous})" if previous else "",
            cke="",
            ckf=[],
        )
        for identity, previous in zip(cuisine.DAILY_STEPS, (None, *cuisine.DAILY_STEPS))
    ]
    rows[2]["ckf"] = [dict(d=804, ckn=list(cuisine.COUNTERS))]
    return dict(
        d=5512,
        native_class="aJM",
        aqb=False,
        cjG=944,
        cjP=10,
        cjI=f"GetRealLevel() >= 10 and {bestial_hunts.WINDOW}",
        cjJ=rows,
        cjK=[
            dict(d=identity, aeV=kind, ckl=parameters, ckk=False, native_class="aJP")
            for identity, kind, parameters in cuisine.REWARDS[5512]
        ],
        cjT=bestial_hunts.ANCHOR,
        cjU=bestial_hunts.PERIOD,
    )


class BestialCuisineTests(TestCase):
    def test_native_replies_follow_intro_and_current_cycle(self):
        journal = dict(state(), running=[5511], objectives=[])
        self.assertEqual(
            bestial_dialogue._edges(2297, journal, None, CYCLE), {(2297, 14862): None}
        )
        self.assertEqual(bestial_dialogue._edges(4149, journal, None, CYCLE), {})
        journal["objectives"] = [11399]
        self.assertEqual(
            bestial_dialogue._edges(4149, journal, None, CYCLE), {(4149, 14859): None}
        )
        self.assertEqual(bestial_dialogue._edges(6874, state(), PERIOD, CYCLE), {})
        self.assertEqual(
            bestial_dialogue._edges(6874, state(), PERIOD, CYCLE + 1),
            {(6874, 14898): None},
        )
        cooked = state()
        cooked["objectives"].append(11413)
        self.assertEqual(
            bestial_dialogue._edges(6872, cooked, PERIOD, CYCLE),
            {(6872, 14884): 6879, (6879, 14885): None},
        )

    def test_actual_workshop_reach_capacity_payment_and_one_craft(self):
        self.assertEqual(
            craft_station.native_interactions()[(527, 35247)]["cells"], ((27, -36, 4),)
        )
        with self.assertRaisesRegex(ValueError, "not reachable"):
            cuisine._require_workshop(dict(CHARACTER, x=28))
        cuisine._require_workshop(CHARACTER)
        progress = state()
        db, store = MagicMock(), MagicMock()
        db.execute.return_value.fetchone.return_value = {"definition": daily()}
        store.now.return_value = datetime.fromtimestamp(NOW / 1000, timezone.utc)
        store.clock.return_value = NOW / 1000
        with (
            patch.object(cuisine, "_last", return_value=PERIOD),
            patch.object(bestial_hunts, "_publication", return_value="a" * 64),
            patch.object(
                cuisine.storage,
                "load_locked",
                side_effect=lambda *_: deepcopy(progress),
            ),
            patch.object(
                cuisine.storage,
                "store",
                side_effect=lambda _db, _owner, after: progress.update(after),
            ),
            patch.object(cuisine.storage, "record_event", return_value=True) as record,
            patch.object(
                native_generic_rewards,
                "_payment",
                return_value=(CHARACTER, [], [dict(uid=222, consumed=10)]),
            ) as pay,
            patch.object(rewards, "grant", return_value=[]) as grant,
        ):
            self.assertTrue(cuisine.make_meatballs(db, store, CHARACTER, NOW))
            pay.assert_called_once_with(
                db, store, CHARACTER, dict(group_cod=32580, group_coe=10)
            )
            self.assertEqual(grant.call_args.args[-1]["ckl"], [32581, 1])
            self.assertEqual(progress["variables"], {"808": 1})
            self.assertIn(11413, progress["objectives"])
            self.assertEqual(
                record.call_args.args[-1]["payment"], [dict(uid=222, consumed=10)]
            )
            with self.assertRaisesRegex(ValueError, "daily hunt's meat"):
                cuisine.make_meatballs(db, store, CHARACTER, NOW)
            self.assertEqual(pay.call_count, 1)

    def test_current_and_closed_season_never_offer_or_debit(self):
        db, store = MagicMock(), MagicMock()
        store.now.return_value = datetime.fromtimestamp(
            bestial_hunts.LAST_MS / 1000, timezone.utc
        )
        self.assertEqual(bestial_dialogue.for_owner(db, store, CHARACTER), ())
        with self.assertRaisesRegex(ValueError, "closed"):
            cuisine.make_meatballs(db, store, CHARACTER, bestial_hunts.LAST_MS)
        db.execute.assert_not_called()

    def test_karn_debits_one_crafted_dish_and_completes_two_journals(self):
        from wakfu_server.achievements import service

        progress = state()
        progress["objectives"].append(11413)
        progress["variables"]["808"] = 1
        intro = dict(
            daily(),
            d=5511,
            cjT=0,
            cjU=0,
            cjI=daily()["cjI"]
            + '\r\nand not GetBooleanSystemConfiguration("beta.mode")',
            cjJ=[
                dict(d=objective, ckc="", cke="", ckf=[])
                for objective in cuisine.INTRO_STEPS
            ],
            cjK=[
                dict(
                    d=identity, aeV=kind, ckl=parameters, ckk=False, native_class="aJP"
                )
                for identity, kind, parameters in cuisine.REWARDS[5511]
            ],
        )
        db, store = MagicMock(), MagicMock()
        db.execute.side_effect = lambda sql, args: SimpleNamespace(
            rowcount=1,
            fetchone=lambda: {"definition": intro if args[1] == 5511 else daily()},
        )
        store.clock.return_value = NOW / 1000
        actor = bestial_dialogue.KARN
        session = SimpleNamespace(
            bestial_action_id=1393,
            bestial_actor=actor,
            node_id=6879,
            speaker_id=actor,
            graph={(6879, 14885): None},
            authorize_speaker=lambda who, node: (who, node) == (actor, 6879),
        )
        with (
            patch.object(cuisine, "_last", return_value=PERIOD),
            patch.object(
                cuisine.storage,
                "load_locked",
                side_effect=lambda *_: deepcopy(progress),
            ),
            patch.object(
                cuisine.storage,
                "store",
                side_effect=lambda _, __, after: progress.update(after),
            ),
            patch.object(cuisine.storage, "record_event", return_value=True),
            patch.object(cuisine.storage, "claim_reward", return_value=True) as claim,
            patch.object(service, "drain_rewards", return_value=[]),
            patch.object(
                native_generic_rewards,
                "_payment",
                return_value=(CHARACTER, [], [dict(uid=333, consumed=1)]),
            ) as pay,
        ):
            with self.assertRaisesRegex(ValueError, "did not offer"):
                bestial_dialogue._reply(
                    db,
                    store,
                    CHARACTER,
                    session,
                    dict(node_id=6879, choice_id=14886),
                    "a" * 64,
                    CYCLE,
                    NOW,
                )
            pay.assert_not_called()
            self.assertTrue(
                bestial_dialogue._reply(
                    db,
                    store,
                    CHARACTER,
                    session,
                    dict(node_id=6879, choice_id=14885),
                    "a" * 64,
                    CYCLE,
                    NOW,
                )
            )
            self.assertEqual(progress["completed"], [5511, 5512])
            self.assertEqual(
                [c.args[2:5] for c in claim.call_args_list],
                [
                    (5512, f"cycle:{CYCLE}", 10288),
                    (5512, f"cycle:{CYCLE}", 10334),
                    (5511, "once", 10289),
                    (5511, "once", 10335),
                ],
            )
            pay.assert_called_once_with(
                db, store, CHARACTER, dict(group_cod=32581, group_coe=1)
            )
