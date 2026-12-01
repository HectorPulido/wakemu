"""Focused Etnop seasonal scope, offered choice and at-level final controls."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch

from wakfu_server.achievements import local_etnop_daily as etnop


def time_at(day, hour=10):
    return datetime(2026, 4, day, hour, tzinfo=timezone.utc)


class LocalEtnopDailyTests(TestCase):
    def test_placement_preserves_season_and_level_when_enabled(self):
        db = Mock()
        db.execute.return_value.fetchone.return_value = {
            "value": {"enabled": True, "policy": etnop.POLICY}
        }
        store = Mock()
        owner = {"map_id": 527, "instance_id": 0, "level": 10}
        store.now.return_value = time_at(3)
        self.assertIsNone(etnop.for_owner(db, store, owner))
        db.execute.assert_not_called()
        store.now.return_value = time_at(4)
        self.assertEqual(etnop.for_owner(db, store, owner), etnop.PLACEMENT)
        self.assertIsNone(etnop.for_owner(db, store, dict(owner, level=9)))
        self.assertIsNone(etnop.for_owner(db, store, dict(owner, instance_id=1)))
        store.now.return_value = time_at(17)
        self.assertIsNone(etnop.for_owner(db, store, owner))

    def test_native_offer_requires_the_briefing_and_hides_after_daily(self):
        def choice(identity, kind, criterion=""):
            return dict(id=identity, type=kind, criteria=criterion)

        choice_rows = {
            etnop.ROOT: [
                choice(
                    etnop.OFFER, 5, "GetRealLevel() >= 10 and CanResetAchievement(2574)"
                ),
                choice(
                    etnop.UNAVAILABLE,
                    5,
                    "GetRealLevel() >= 10 and not CanResetAchievement(2574)",
                ),
                choice(etnop.EXIT, 10),
            ],
            etnop.BRIEFING: [choice(etnop.ACCEPT, 5), choice(7916, 10)],
            etnop.REMINDER: [choice(etnop.REMINDER_EXIT, 10)],
        }
        native = {
            "node_index": {
                identity: dict(id=identity, choices=rows, criteria="")
                for identity, rows in choice_rows.items()
            },
            "speakers": [
                dict(
                    ref=etnop.REFERENCE,
                    actions=[dict(id=etnop.ACTION, type=4, criteria="")],
                )
            ],
        }
        owner = dict(etnop.PLACEMENT, id=1, account_id=2)
        with patch("wakfu_server.npc_dialogue.catalog", return_value=native):
            session, _ = etnop.dialogue(lambda: owner, (1, 2), True)
            with self.assertRaises(ValueError):
                session.choose(etnop.BRIEFING, etnop.ACCEPT)
            session.choose(etnop.ROOT, etnop.OFFER)
            self.assertEqual(session.node_id, etnop.BRIEFING)
            session.choose(etnop.BRIEFING, etnop.ACCEPT)
            self.assertIsNone(session.node_id)

            session, _ = etnop.dialogue(lambda: owner, (1, 2), False)
            with self.assertRaises(ValueError):
                session.choose(etnop.ROOT, etnop.OFFER)
            session.choose(etnop.ROOT, etnop.UNAVAILABLE)
            self.assertEqual(session.node_id, etnop.REMINDER)

    def test_final_requires_original_boss_and_owner_effective_level(self):
        from wakfu_server import dungeon_difficulty
        from wakfu_server.achievements import ogrest_wrath_dungeons

        participant = SimpleNamespace(
            controlled=True, owner_id=2, team=0, effective_level=20
        )
        fight = SimpleNamespace(id=3, winner=0, actors={1: participant})
        character = {"id": 1, "account_id": 2, "map_id": 1086, "instance_id": 4}
        event = {"fight_id": 3, "completed_dungeon_id": 90, "original_breeds": [44]}
        final = dict(
            instance_id=4,
            selection_revision=5,
            snapshot=dict(
                schema_version=1,
                instance_id=4,
                selection_revision=5,
                profile_key="native",
            ),
        )
        db = Mock()
        db.execute.return_value.fetchone.return_value = dict(
            created_at=time_at(4),
            final=dict(monsters=[dict(role="boss", ref_id=44)]),
        )
        accepted_at = int(time_at(4, 9).timestamp() * 1000)
        with (
            patch.object(ogrest_wrath_dungeons, "_final", return_value=final),
            patch.object(
                dungeon_difficulty,
                "definition",
                return_value=dict(native_level=12, profile_key="native"),
            ),
        ):
            self.assertEqual(
                etnop._qualified_final(db, character, fight, event, accepted_at),
                (20, 20),
            )
            self.assertIsNone(
                etnop._qualified_final(
                    db, character, fight, dict(event, original_breeds=[1]), accepted_at
                )
            )
            self.assertIsNone(
                etnop._qualified_final(
                    db, character, fight, event, int(time_at(4, 11).timestamp() * 1000)
                )
            )
            participant.effective_level = 21
            self.assertIsNone(
                etnop._qualified_final(db, character, fight, event, accepted_at)
            )

    def test_milestone_completes_at_three_wins_once(self):
        state = dict(
            variables={},
            running=[],
            completed=[],
            objectives=[],
            completion_dates={},
            recent=[],
            tracking=[],
        )
        self.assertFalse(etnop._milestone(state, 1))
        self.assertEqual(state["running"], [2607])
        self.assertFalse(etnop._milestone(state, 2))
        self.assertTrue(etnop._milestone(state, 3))
        self.assertFalse(etnop._milestone(state, 4))
        self.assertEqual(state["variables"], {"514": 4})
        self.assertEqual(state["objectives"], [5170])
        self.assertEqual(state["completion_dates"], {"2607": 3})

    def test_daily_cycle_credits_one_victory_and_awards_milestone_once(self):
        character = {"id": 1, "account_id": 2, "level": 20}
        event = {"fight_id": 3, "completed_dungeon_id": 90}
        fight = SimpleNamespace(id=3)
        store, db = Mock(), MagicMock()
        state = dict(
            variables={},
            running=[],
            completed=[],
            objectives=[],
            completion_dates={},
            recent=[],
            tracking=[],
        )
        daily = dict(
            d=2574,
            aqb=False,
            cjT=1427673600000,
            cjU=86400,
            aHe=f"IsAchievementActive(2574) and ({etnop.WINDOW})",
            cjJ=[dict(d=5093, ckf=[])],
            cjK=[
                dict(d=4130, aeV=5, ckk=False, ckl=[19309, 1], native_class="aJP"),
                dict(d=4151, aeV=6, ckk=False, ckl=[50000], native_class="aJP"),
            ],
        )
        milestone = dict(
            d=2607,
            aqb=True,
            cjJ=[dict(d=5170, ckf=[dict(ckn=[514])])],
            cjK=[dict(d=4144, aeV=5, ckk=False, ckl=[19297, 1], native_class="aJP")],
        )
        receipt = None

        def execute(statement, params):
            if statement.startswith("SELECT r.cycle_index"):
                return Mock(fetchone=Mock(return_value=receipt))
            if statement.startswith("UPDATE character_recurring_mission_cycles"):
                receipt["completed_at_ms"] = params[0]
                return SimpleNamespace(rowcount=1)
            raise AssertionError(statement)

        def save(db, owner, saved):
            nonlocal state
            state = saved

        db.execute.side_effect = execute
        cycles, previous = [], None
        with (
            patch.object(etnop, "_eligible", return_value=True),
            patch.object(
                etnop, "_definitions", return_value={2574: daily, 2607: milestone}
            ),
            patch.object(etnop, "_qualified_final", return_value=(20, 20)),
            patch.object(etnop.storage, "load_locked", side_effect=lambda *_: state),
            patch.object(etnop.storage, "store", side_effect=save),
            patch.object(etnop.storage, "record_event", return_value=True) as facts,
            patch.object(etnop.storage, "claim_reward", return_value=True) as claims,
            patch(
                "wakfu_server.achievements.local_fleaster_chocolate.after_daily",
                return_value=[],
            ) as chocolate,
        ):
            for day in range(4, 7):
                store.now.return_value = time_at(day)
                now_ms = int(time_at(day).timestamp() * 1000)
                state, cycle, accepted = etnop.recurring_missions.begin(
                    state,
                    daily,
                    now_ms=now_ms,
                    previous_cycle=previous,
                    policy=etnop.CYCLE["cycle_policy"],
                )
                self.assertTrue(accepted)
                state["active_periods"]["2574"] = dict(
                    anchor_ms=daily["cjT"],
                    period_seconds=daily["cjU"],
                    accepted_at_ms=now_ms,
                )
                receipt = dict(
                    cycle_index=cycle,
                    accepted_at_ms=now_ms,
                    completed_at_ms=None,
                    payload=etnop._acceptance_fact(1),
                )
                self.assertTrue(etnop.settle(db, store, character, fight, event))
                self.assertEqual(etnop.settle(db, store, character, fight, event), [])
                previous = cycle
                cycles.append(cycle)
            self.assertEqual(state["variables"], {"514": 3})
            self.assertEqual(state["completed"], [2574, 2607])
            self.assertEqual(facts.call_count, 3)
            self.assertEqual(chocolate.call_count, 3)
            self.assertEqual(
                [
                    (call.args[2], call.args[3], call.args[4])
                    for call in claims.call_args_list
                ],
                [
                    (2574, f"cycle:{cycle}", reward_id)
                    for cycle in cycles
                    for reward_id in (4130, 4151)
                ]
                + [(2607, "once", 4144)],
            )
