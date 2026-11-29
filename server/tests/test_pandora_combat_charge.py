"""Verify the native Pandora counter against authenticated combat facts."""

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch

from wakfu_server.achievements import (
    enurado_combat_charge,
    mission_toolkit,
    mission_toolkit_planner,
    pandora_combat_charge,
)


def combat():
    candidates = [
        {"id": identity, "level": level}
        for identity, level in enumerate((129, 130, 150, 151, 145, 145), 1)
    ]
    actors = {
        row["id"]: SimpleNamespace(effective_level=row["level"]) for row in candidates
    }
    actors[5].effective_level = 146
    events = [
        {"kind": "death", "actor_id": identity} for identity in (1, 2, 3, 4, 5, 99)
    ]
    return SimpleNamespace(id=87, actors=actors, events=events), candidates


class PandoraCombatChargeTests(TestCase):
    def test_real_grade_bounds_feed_native_398_once_until_completed(self):
        fight, candidates = combat()
        definitions = {
            1957: {
                "d": 1957,
                "native_class": "aJM",
                "aqb": False,
                "cjI": "GetRealLevel() >= 140 and IsAchievementComplete(1955)",
                "cjJ": [
                    {
                        "d": 3972,
                        "native_class": "aJN",
                        "ckb": True,
                        "ckc": "",
                        "cke": "",
                        "ckf": [
                            {
                                "ckm": 'GetAchievementVariable("nbQuestDDCH0WakfuRecolted")>=10',
                                "ckn": [398],
                            }
                        ],
                    },
                    {
                        "d": 4057,
                        "native_class": "aJN",
                        "ckb": True,
                        "ckc": "",
                        "cke": "",
                        "ckf": [],
                    },
                ],
                "cjK": [],
            }
        }
        profile = {
            "version": 1,
            "id": "pandora-charge-fixture",
            "evidence": ["Native 1957 objective 3972 counts variable 398."],
            "bindings": [
                {
                    "id": "pandora-wakfu-real-graded-enemies",
                    "quest_id": 1957,
                    "objective_id": 3972,
                    "event": {"kind": "graded_monster_defeat", "reference": 1957},
                    "count": "quantity",
                    "variable_id": 398,
                }
            ],
            "activations": [],
            "links": [],
        }
        journal = {
            "variables": {"398": 9, "453": 7},
            "tracking": [],
            "recent": [],
            "completion_dates": {},
            "running": [1957],
            "completed": [1955],
            "objectives": [],
        }
        character = {"id": 369, "map_id": 854, "level": 155}
        db = MagicMock()
        store = object()

        def apply_event(_db, _store, _character, *, token, kind, reference, quantity):
            nonlocal journal
            self.assertEqual(token, "fight:87")
            self.assertEqual(quantity, 2)
            journal, _, objectives, _ = mission_toolkit_planner.plan(
                journal,
                definitions,
                profile,
                dict(kind=kind, reference=reference, quantity=quantity),
                character=character,
                store=store,
                now_ms=1,
            )
            return objectives

        with patch.object(mission_toolkit, "settle", side_effect=apply_event) as settle:
            self.assertEqual(
                pandora_combat_charge.settle(
                    db, store, character, fight, candidates, journal
                ),
                [3972],
            )
            self.assertEqual(journal["variables"], {"398": 10, "453": 7})
            self.assertEqual(journal["running"], [1957])
            self.assertEqual(journal["objectives"], [3972])
            self.assertEqual(
                pandora_combat_charge.settle(
                    db, store, character, fight, candidates, journal
                ),
                [],
            )
            settle.assert_called_once()
            db.transaction.assert_called_once()

        self.assertEqual(
            enurado_combat_charge.qualifying_kills(fight, candidates), (3, 4)
        )

    def test_unearned_administrative_and_rift_results_do_not_submit_events(self):
        fight, candidates = combat()
        db = MagicMock()
        character = {"id": 369}
        running = {"running": [1957], "objectives": []}
        inactive = {"running": [], "objectives": []}
        with patch.object(mission_toolkit, "settle") as settle:
            self.assertEqual(
                pandora_combat_charge.settle(
                    db, None, character, fight, candidates, inactive
                ),
                [],
            )
            fight.events.append({"kind": "administrative_outcome"})
            self.assertEqual(
                pandora_combat_charge.settle(
                    db, None, character, fight, candidates, running
                ),
                [],
            )
            fight.events.pop()
            fight.rift_wave_state = {}
            self.assertEqual(
                pandora_combat_charge.settle(
                    db, None, character, fight, candidates, running
                ),
                [],
            )
            settle.assert_not_called()
            db.transaction.assert_not_called()
