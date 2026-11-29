"""Amakna variants retain their native category, stage and receipt authority."""

from contextlib import nullcontext
from copy import deepcopy
from datetime import datetime, timezone
from struct import pack
import unittest
from unittest.mock import Mock, patch

from wakfu_server import (
    amakna_weeding_sources,
    mercenary_boards,
    native_generic_rewards,
)
from wakfu_server.achievements import mercenary_board_authoring


class AmaknaWeedingSourcesTests(unittest.TestCase):
    def test_sample_uses_both_running_contracts_and_original_prerequisite(self):
        sample = amakna_weeding_sources.source(1134, 30701)
        self.assertIsNone(amakna_weeding_sources.source(1135, 30701))
        character = {"instance_id": 0}
        ready = {"running": [4268, 4269], "objectives": [8840]}
        sample.require_ready(character, ready)
        for case in (
            dict(ready, running=[4269]),
            dict(ready, running=[4268]),
            dict(ready, objectives=[]),
            dict(ready, objectives=[8840, 8841]),
        ):
            with self.subTest(case=case), self.assertRaises(ValueError):
                sample.require_ready(character, case)
        with self.assertRaises(ValueError):
            sample.require_ready({"instance_id": 9}, ready)

        rule = dict(
            map_id=1134,
            object_id=30701,
            wire_action=0,
            action_criterion="",
            descriptor_id=1375,
            group_cog=2000,
            group_cod=0,
            group_coe=0,
            group_cof=True,
            effects=[
                dict(
                    effect_reference=reference,
                    effect_type=kind,
                    parameters=list(parameters),
                    criterion=sample.criterion,
                )
                for reference, kind, parameters in sample.effects
            ],
        )
        self.assertEqual(native_generic_rewards._timed(rule), 2000)
        changed = deepcopy(rule)
        changed["effects"][1]["criterion"] = ""
        with self.assertRaisesRegex(ValueError, "differs from its native source"):
            native_generic_rewards._timed(changed)

    def test_reviewed_multi_action_board_only_opens_the_selected_native_category(self):
        source = dict(
            id=30097,
            type="GenericActivableInteractiveElement",
            auto=False,
            map_id=1134,
            descriptor_id=1366,
            x=59.0,
            y=-14.0,
        )

        def group(wire_action, category, level):
            return dict(
                cnd=0,
                cod=0,
                coe=0,
                actions=[
                    dict(
                        wire_action=wire_action,
                        raw_cob=1.0,
                        criterion="",
                        effects=[
                            dict(
                                effect_type=11,
                                parameters=[str(category)],
                                criterion=f"GetRealLevel() >= {level}",
                            )
                        ],
                    )
                ],
            )

        descriptor = dict(
            descriptor_id=1366, groups=[group(0, 709, 96), group(1, 706, 36)]
        )
        definition = dict(
            d=4268,
            aeV=3,
            cjW=False,
            isVisible=True,
            cjG=706,
            cjP=36,
            aqb=False,
            cjU=0,
            cjL=0,
            getDuration=0,
            cjI="",
        )
        anchor = (58, -13, 1)
        neighbor = (59, -13, 1)
        declaration = dict(
            object_id=30097,
            native_category=706,
            wire_action=1,
            playable_quests=[4268],
            interaction_anchor=dict(zip("xyz", anchor)),
            anchor_evidence="Original native connected floor.",
        )

        def compile_board(row=declaration, quest=definition):
            return mercenary_board_authoring.compile_contracts(
                [source],
                [descriptor],
                {4268: quest},
                dict(schema="reviewed-native-mercenary-boards-v1", boards=[row]),
                floor_proofs={
                    1134: dict(
                        cells=[anchor, neighbor],
                        edges=[(anchor, neighbor), (neighbor, anchor)],
                        sha256="a" * 64,
                    )
                },
            )

        with self.assertRaisesRegex(ValueError, "action policy"):
            compile_board(dict(declaration, wire_action=0))
        with self.assertRaisesRegex(ValueError, "board category"):
            compile_board(quest=dict(definition, cjP=35))
        configuration = compile_board()
        self.assertEqual(configuration["boards"][0]["native_action"]["wire_action"], 1)
        store = Mock()
        store.connection.return_value = nullcontext(Mock())
        store.now.return_value = datetime(2026, 1, 1, tzinfo=timezone.utc)
        character = dict(id=4, account_id=7, map_id=1134, instance_id=0, level=36)
        state = dict(running=[], completed=[], objectives=[], variables={})
        store.character.return_value = character
        with (
            patch.object(
                mercenary_boards, "_publication", return_value=(configuration, "test")
            ),
            patch.object(mercenary_boards, "_position"),
            patch.object(mercenary_boards.storage, "load_locked", return_value=state),
            patch("wakfu_server.paid_containers._leased_owner"),
            patch("wakfu_server.environment_interactions._guard"),
        ):
            with self.assertRaisesRegex(ValueError, "ACTIVATE"):
                mercenary_boards.open_board(
                    store, 7, "lease", character, pack(">qHH", 30097, 0, 0)
                )
            offer = mercenary_boards.open_board(
                store, 7, "lease", character, pack(">qHH", 30097, 1, 0)
            )
            self.assertEqual(offer.offered, (4268,))
            character["level"] = 35
            with self.assertRaisesRegex(ValueError, "access is not met"):
                mercenary_boards.open_board(
                    store, 7, "lease", character, pack(">qHH", 30097, 1, 0)
                )


class AmaknaOriginalSampleTests(unittest.TestCase):
    def test_actual_owner_normal_victory_grants_sample_with_objective_only_once(self):
        from types import SimpleNamespace

        from wakfu_server.achievements import amakna_sample_encounter as encounter
        from wakfu_server.achievements import source_quest_encounters as source

        path = source.SOURCE.with_name("amakna-mutant-sample.v1.json")
        document = source._read_document(path)
        (binding,) = document["bindings"]
        character = dict(id=7, account_id=2, map_id=1134, instance_id=0)
        roster = [dict(id=-101, ref=95)]
        receipt = dict(
            schema=source.SCHEMA,
            binding=encounter.BINDING,
            owner=7,
            source_sha256=source.digest(document),
            group_key=[1134, 0, 55],
            members=roster,
            fight_id=55,
        )
        owner = SimpleNamespace(controlled=True, owner_id=2, team=0)
        opponent = SimpleNamespace(controlled=False, team=1, hp=0)
        fight = SimpleNamespace(
            id=55,
            phase="finished",
            winner=0,
            actors={7: owner, -101: opponent},
            events=[dict(kind="death", actor_id=-101)],
        )
        db = Mock()
        rows = [
            {"payload": receipt},
            {"members": roster, "status": "defeated"},
            {"status": "finished", "team": 0},
        ]
        with (
            patch.object(source, "_all_bindings", return_value=(binding,)),
            patch.object(
                source, "_source_digest", return_value=source.digest(document)
            ),
            patch.object(source, "candidate_monsters", return_value=True),
            patch.object(
                source, "_advance", side_effect=[[(13832, b"objective")], []]
            ) as advance,
            patch.object(
                encounter, "award_sample", return_value=[(1, b"item")]
            ) as grant,
        ):
            db.execute.return_value.fetchone.side_effect = rows
            self.assertEqual(
                source.settle(db, None, character, fight, roster),
                [(13832, b"objective"), (1, b"item")],
            )
            grant.assert_called_once_with(db, None, character)
            self.assertEqual(advance.call_args.args[3]["objective_id"], 8839)
            db.execute.return_value.fetchone.side_effect = rows
            self.assertEqual(source.settle(db, None, character, fight, roster), [])
            fight.events.append(
                dict(
                    kind="administrative_outcome",
                    command="!winfight",
                    winner=0,
                    account_id=2,
                    character_id=7,
                )
            )
            db.execute.return_value.fetchone.side_effect = rows[:1]
            self.assertEqual(source.settle(db, None, character, fight, roster), [])
            grant.assert_called_once()
