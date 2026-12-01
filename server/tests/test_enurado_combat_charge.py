"""Verify Enurado's authenticated administrative defeat counter."""

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from wakfu_server.achievements import enurado_combat_charge, mission_toolkit
from wakfu_server.combat_test_commands import finish


class Fight(SimpleNamespace):
    def _event(self, kind, **values):
        self.events.append(dict(kind=kind, **values))


class EnuradoCombatChargeTests(TestCase):
    def setUp(self):
        self.roster = [
            {"id": identity, "ref": 10, "level": level}
            for identity, level in enumerate((134, 135, 155, 156, 145), 1)
        ]
        fight = Fight(
            id=87,
            phase="active",
            winner=None,
            events=[],
            actors={
                8: SimpleNamespace(team=0, controlled=True, owner_id=12, hp=10),
                9: SimpleNamespace(team=0, controlled=True, owner_id=13, hp=10),
                99: SimpleNamespace(
                    team=1, controlled=False, hp=20, effective_level=145
                ),
                **{
                    row["id"]: SimpleNamespace(
                        team=1, controlled=False, hp=20, effective_level=row["level"]
                    )
                    for row in self.roster
                },
            },
        )
        fight.actors[5].effective_level = 146
        self.fight = finish(
            fight, SimpleNamespace(fight=fight), account_id=12, character_id=8, win=True
        ).fight
        self.journal = {"running": [2000], "objectives": []}
        self.member = {"id": 9, "account_id": 13}

    def test_verified_winner_counts_only_frozen_qualified_actors(self):
        db, store = object(), object()
        with patch.object(mission_toolkit, "settle", return_value=[4105]) as settle:
            self.assertEqual(
                enurado_combat_charge.settle(
                    db, store, self.member, self.fight, self.roster, self.journal
                ),
                [4105],
            )
            settle.assert_called_once_with(
                db,
                store,
                self.member,
                token="fight:87",
                kind="graded_monster_defeat",
                reference=2000,
                quantity=2,
            )
            self.assertEqual(
                enurado_combat_charge.settle(
                    db,
                    store,
                    self.member,
                    self.fight,
                    self.roster,
                    {"running": [2000], "objectives": [4105]},
                ),
                [],
            )
            settle.assert_called_once()
        self.assertEqual(
            enurado_combat_charge.qualifying_kills(self.fight, self.roster), ()
        )
        self.assertFalse(any(row["kind"] == "death" for row in self.fight.events))

    def test_forged_marker_or_rift_state_rejects_administrative_credit(self):
        events = list(self.fight.events)
        with patch.object(mission_toolkit, "settle") as settle:
            for invalid in (
                {"account_id": 13},
                {"character_id": {}},
                {"command": "!losefight"},
                {"winner": 1},
            ):
                with self.subTest(invalid=invalid):
                    self.fight.events[:] = [*events, events[0] | invalid]
                    self.assertEqual(
                        enurado_combat_charge.settle(
                            None,
                            None,
                            self.member,
                            self.fight,
                            self.roster,
                            self.journal,
                        ),
                        [],
                    )
            self.fight.events[:] = events
            self.fight.rift_wave_state = {"pending_wave": None}
            self.assertEqual(
                enurado_combat_charge.settle(
                    None, None, self.member, self.fight, self.roster, self.journal
                ),
                [],
            )
            settle.assert_not_called()
