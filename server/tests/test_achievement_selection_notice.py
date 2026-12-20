"""Deferred bag rewards retain their entitlement and explain how to retry."""

from contextlib import nullcontext
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wakfu_server.achievements import (
    mission_character_events,
    mission_dependencies,
    mission_toolkit,
    rewards,
    service,
    storage,
    wire,
)
from wakfu_server.application import mission_character_dispatch
from wakfu_server.ecology_feedback import information


class SelectionRewardNoticeTests(unittest.TestCase):
    def test_mission_and_linked_achievement_share_one_notice_and_do_not_repeat_it(self):
        character = dict(id=8, account_id=4, level=52)
        db = SimpleNamespace(transaction=nullcontext)
        store = Mock()
        store.character.return_value = character
        before = dict(
            running=[3014], completed=[], objectives=[], tracking=[], variables={}
        )
        after = dict(before, running=[], completed=[3014], objectives=[6350])
        linked = dict(after, completed=[3014, 5496])
        rows = [
            dict(
                achievement_id=owner,
                cycle_key="once",
                reward_key=str(key),
                payload=dict(d=key, aeV=5, ckl=[item, 1]),
            )
            for owner, key, item in (
                (3014, 4820, 20770),
                (3014, 8925, 27928),
                (5496, 10271, 32524),
            )
        ]

        def complete(start, end, pending, *, cascade):
            intents = [(r["achievement_id"], r["payload"]) for r in pending]
            return mission_dependencies.settle(
                db,
                store,
                character,
                start,
                (end, intents, [], [intents[0][0]]),
                {},
                (),
                now_ms=123,
                publish_completions=cascade,
            )["packets"]

        with (
            patch.object(service, "_owner"),
            patch.object(storage, "claim_reward", return_value=True),
            patch.object(storage, "store"),
            patch.object(storage, "load_locked", return_value=linked),
            patch.object(
                storage, "pending_rewards", side_effect=[rows[:2], rows, rows, rows, []]
            ),
            patch.object(storage, "mark_reward_delivered") as mark,
            patch.object(mission_character_events, "level_changed", return_value=[]),
            patch.object(
                mission_toolkit,
                "settle_completions",
                side_effect=lambda *_: complete(after, linked, rows[2:], cascade=False),
            ),
            patch.object(
                rewards, "grant", side_effect=rewards.BagRewardCapacity
            ) as grant,
        ):
            packets = complete(before, after, rows[:2], cascade=True)
            self.assertEqual(packets.count(wire.BAG_REWARD_NOTICE), 1)
            self.assertEqual([op for op, _ in packets].count(13422), 2)
            self.assertEqual(
                service.drain_rewards(
                    db, store, character, notice_for={(3014, "cycle:1", "4820")}
                ),
                [],
            )
            mark.assert_not_called()
            grant.side_effect = None
            grant.return_value = [(12471, b"item")]
            self.assertEqual(
                service.retry_rewards(db, store, character),
                ([(12471, b"item")] * 3, False),
            )
            self.assertEqual(service.retry_rewards(db, store, character), ([], False))
            self.assertEqual(
                [c.args[-1] for c in mark.call_args_list], ["4820", "8925", "10271"]
            )

    def test_only_bag_capacity_requests_a_notice_and_only_delivery_marks_the_row(self):
        character = dict(id=8, account_id=4, level=20)
        db = SimpleNamespace(transaction=nullcontext)
        store = Mock()
        store.character.return_value = character
        row = dict(
            achievement_id=2430,
            cycle_key="once",
            reward_key=1,
            payload=dict(aeV=5, ckl=[7361, 1]),
        )
        with self.assertRaises(rewards.BagRewardCapacity) as blocked:
            rewards._plan_item_capacity([], [], [], 1, 1)
        with (
            patch.object(service, "_owner"),
            patch.object(storage, "pending_rewards", side_effect=[[row]] * 4 + [[]]),
            patch.object(storage, "mark_reward_delivered") as mark,
            patch.object(mission_character_events, "level_changed", return_value=[]),
            patch.object(
                rewards,
                "grant",
                side_effect=[
                    rewards.RewardCapacity("quest inventory"),
                    blocked.exception,
                    blocked.exception,
                    [(12471, b"item")],
                ],
            ) as grant,
        ):
            self.assertEqual(service.retry_rewards(db, store, character), ([], False))
            self.assertEqual(service.drain_rewards(db, store, character), [])
            self.assertEqual(service.retry_rewards(db, store, character), ([], True))
            mark.assert_not_called()
            self.assertEqual(
                service.retry_rewards(db, store, character), ([(12471, b"item")], False)
            )
            self.assertEqual(service.retry_rewards(db, store, character), ([], False))
            mark.assert_called_once_with(db, 8, 2430, "once", 1)
            self.assertEqual(grant.call_count, 4)

    def test_only_the_loaded_owner_gets_one_notice_even_if_ready_repeats(self):
        state = SimpleNamespace(
            selected=True,
            loaded=False,
            character={"id": 9},
            account_id=4,
            generation="current",
            pending_bag_reward_owner=8,
            connection=object(),
            service="world",
        )
        runtime = Mock()
        runtime.POSITIONS.account_barrier.side_effect = lambda _: nullcontext()
        session = SimpleNamespace(state=state, runtime=runtime)
        with patch.object(mission_character_events, "ready", return_value=[]):
            self.assertFalse(mission_character_dispatch.ready(session))
            state.loaded = True
            self.assertTrue(mission_character_dispatch.ready(session))
            runtime.send.assert_not_called()
            state.character = {"id": 8}
            self.assertTrue(mission_character_dispatch.ready(session))
            self.assertTrue(mission_character_dispatch.ready(session))
        runtime.send.assert_called_once_with(
            state.connection,
            "world",
            *information(
                "Your bags are full. Free up space, then select this character again "
                "to receive your saved reward items."
            ),
        )
