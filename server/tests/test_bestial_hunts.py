"""Archived Bestial journal admission and paid public hunt settlement."""

from copy import deepcopy
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch

from wakfu_server import bestial_dialogue, monsters
from wakfu_server.achievements import (
    bestial_cuisine,
    bestial_hunts as hunts,
    scoped_combat_missions,
    service,
)
from wakfu_server.objectives import environmental_gameplay

OWNER, ACCOUNT, ACTOR = 12, 34, bestial_dialogue.PASCAL
FIRST_NOW = hunts.FIRST_MS + 60000
DAY_MS = hunts.PERIOD * 1000
CHARACTER = dict(
    id=OWNER,
    account_id=ACCOUNT,
    map_id=527,
    instance_id=0,
    level=10,
    hp=300,
    x=29,
    y=-36,
    z=4,
)


def definition(identity):
    offset = identity - 5514
    return dict(
        d=identity,
        native_class="aJM",
        aqb=False,
        cjG=945,
        cjN=True,
        cjT=hunts.ANCHOR,
        cjU=hunts.PERIOD,
        aHe=hunts.WINDOW,
        cjI=f"GetRealLevel() >= 10 and {hunts.WINDOW}",
        cjJ=[
            dict(
                d=11414 + offset,
                ckb=True,
                ckc="",
                ckd=[],
                cke="",
                ckf=[],
                native_class="aJN",
            )
        ],
        cjK=[
            dict(
                d=10291 + offset, aeV=5, ckk=False, ckl=[32580, 10], native_class="aJP"
            )
        ],
    )


class BestialHuntsTests(TestCase):
    def test_native_window_has_one_daily_and_never_reopens_current_dates(self):
        self.assertIsNone(hunts.selected(hunts.FIRST_MS))
        self.assertIsNone(hunts.selected(hunts.LAST_MS))
        self.assertIsNone(hunts.selected(hunts.LAST_MS + DAY_MS))
        first_quest, first_cycle = hunts.selected(FIRST_NOW)
        next_day = hunts.ANCHOR + (first_cycle + 1) * DAY_MS
        self.assertEqual(hunts.selected(next_day - 1), (first_quest, first_cycle))
        self.assertEqual(hunts.selected(next_day), (first_quest + 1, first_cycle + 1))
        self.assertEqual(
            hunts.selected(hunts.FIRST_MS + DAY_MS + 1),
            (first_quest + 1, first_cycle + 1),
        )
        self.assertEqual(len(hunts.HABITATS), 31)
        self.assertEqual(
            [hunts.selected(FIRST_NOW + i * DAY_MS)[0] for i in range(32)],
            [*range(5514, 5545), 5514],
        )

    def test_daily_acceptance_native_winning_reward_replay_and_rollover(self):
        state = dict(
            variables={},
            running=[5512],
            completed=[],
            objectives=[11403],
            tracking=[],
            recent=[],
            completion_dates={},
        )
        events, periods = {}, []
        now = [FIRST_NOW]
        world_group = [dict(id=-101, ref=1, x=1, y=1, z=0)]
        scene = dict(map_id=527, instance_id=0, admission_regions={ACCOUNT: 76101})
        fight = SimpleNamespace(id=987)
        native_event = dict(
            fight_id=987,
            original_breeds=[1],
            original_monsters=[[-101, 1]],
            completed_dungeon_id=None,
        )
        session = SimpleNamespace(
            bestial_action_id=1391,
            node_id=6874,
            speaker_id=ACTOR,
            graph={(6874, 14898): 6876},
            nodes={6874: {"choices": [dict(id=14898, type=5)]}},
            authorize_speaker=lambda speaker, node: (speaker, node) == (ACTOR, 6874),
            authorize_choice=lambda _choice: True,
        )
        store, db = MagicMock(), MagicMock()
        store.now.side_effect = lambda: datetime.fromtimestamp(
            now[0] / 1000, timezone.utc
        )
        store.character.return_value = CHARACTER

        def execute(sql, args):
            if sql.startswith("SELECT value FROM settings"):
                payload = dict(value=dict(policy=hunts.POLICY, revision="a" * 64))
            elif sql.startswith("SELECT data->'native' AS definition"):
                payload = dict(definition=definition(args[1]))
            elif sql.startswith("SELECT payload FROM character_achievement_events"):
                value = events.get(args[1])
                payload = None if value is None else dict(payload=value)
            elif sql.startswith("SELECT a.payload,f.created_at"):
                payload = dict(
                    payload=native_event,
                    created_at=datetime.fromtimestamp(
                        (FIRST_NOW + 1000) / 1000, timezone.utc
                    ),
                )
            else:
                payload = None
            if sql.startswith("INSERT INTO character_recurring_mission_cycles"):
                _, quest, cycle, admitted = args
                periods.insert(
                    0,
                    dict(
                        definition_id=quest,
                        cycle_index=cycle,
                        accepted_at_ms=admitted,
                        completed_at_ms=None,
                    ),
                )
            if sql.startswith("UPDATE character_recurring_mission_cycles"):
                periods[0]["completed_at_ms"] = args[0]
            return SimpleNamespace(
                fetchone=lambda: payload, fetchall=lambda: list(periods[:2]), rowcount=1
            )

        def record(_db, _owner, key, fact):
            self.assertNotIn(key, events)
            events[key] = fact
            return True

        db.execute.side_effect = execute
        with (
            patch.object(
                hunts.storage, "load_locked", side_effect=lambda *_: deepcopy(state)
            ),
            patch.object(
                hunts.storage,
                "store",
                side_effect=lambda _db, _owner, after: state.update(after),
            ),
            patch.object(hunts.storage, "record_event", side_effect=record),
            patch.object(hunts.storage, "claim_reward", return_value=True) as claims,
            patch.object(
                scoped_combat_missions,
                "_admitted_world_roster",
                return_value=world_group,
            ),
            patch.object(service, "_owner"),
            patch.object(service, "_event", return_value=native_event),
            patch.object(service, "drain_rewards", return_value=[]),
            patch.object(bestial_cuisine, "hunt_completed", return_value=[]) as cuisine,
            patch.object(
                monsters,
                "reference",
                side_effect=[dict(family_id=79), dict(family_id=68)],
            ),
            patch.object(environmental_gameplay, "_native_region", return_value=76101),
        ):

            def accept():
                return hunts.accept(
                    db,
                    store,
                    ACCOUNT,
                    "selected-lease",
                    OWNER,
                    session,
                    action_id=1391,
                    node_id=6874,
                    choice_id=14898,
                )

            packets = accept()
            self.assertTrue(packets)
            self.assertEqual(state["running"], [5512, 5514])
            self.assertEqual(accept(), [])
            self.assertEqual(len(periods), 1)
            now[0] += 2000

            def win(origin):
                return hunts.settle(
                    db, store, CHARACTER, fight, world_group, world_group, origin
                )

            self.assertEqual(win(scene | {"instance_id": 7}), [])
            self.assertEqual(win(scene | {"admission_regions": {ACCOUNT: 75601}}), [])
            self.assertEqual(win(scene), [])  # Real wrong-family defeat.
            self.assertTrue(win(scene))
            self.assertEqual(state["completed"], [5514])
            self.assertEqual(state["running"], [5512])
            self.assertEqual(state["objectives"], [11403, 11414])
            self.assertEqual(win(scene), [])
            cuisine.assert_called_once_with(
                db, store, CHARACTER, now[0], "a" * 64, 277, 987
            )
            claims.assert_called_once_with(
                db, OWNER, 5514, "cycle:277", 10291, definition(5514)["cjK"][0]
            )
            now[0] += DAY_MS
            self.assertIn(13205, [opcode for opcode, _ in accept()])
            self.assertEqual(state["running"], [5512, 5515])
            self.assertEqual(state["objectives"], [11403])
            self.assertEqual(len(periods), 2)
            self.assertEqual(len(events), 3)
