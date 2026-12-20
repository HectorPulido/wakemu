"""Authority checks for the two level 156 mercenary contracts."""

from contextlib import nullcontext
from copy import deepcopy
from pathlib import Path
import struct
from unittest import TestCase
from unittest.mock import Mock, patch

from wakfu_server import brakmar_sidimote_sources as sources
from wakfu_server.achievements import national_mine_contracts as mine
from wakfu_server.achievements import mission_toolkit, storage
from wakfu_server.achievements import source_quest_encounters as encounters


class NationalMineTests(TestCase):
    def test_sufokia_rail_credits_the_first_approved_crossing_once(self):
        before, rail, beyond = (-101, 36, 1), (-101, 37, 1), (-101, 38, 1)
        literal = (-102, 37, 0)
        self.assertIn((-101, 37, 0), sources.footprint(1208))
        self.assertNotIn(rail, sources.footprint(1208))
        self.assertTrue(sources.enters(1208, [before, rail, beyond]))
        for path in (
            [rail, beyond],
            [rail, literal],
            [literal, rail],
            [before, (-101, 37, 2)],
            [(-101, 51, 4), (-101, 52, 4)],
        ):
            self.assertFalse(sources.enters(1208, path))

        owner = dict(id=33, map_id=1208, instance_id=0, x=-101, y=37, z=1)
        session = Mock()
        session.state.character = owner
        session.environment_blocked.return_value = False
        runtime = session.runtime
        runtime.POSITIONS.account_barrier.return_value = nullcontext()
        runtime.STORE.connection.return_value = nullcontext(Mock())
        runtime.STORE.character.return_value = owner
        path = [dict(zip("xyz", p)) for p in (before, rail)]
        event = (13832, struct.pack(">qi", 33, 8957))
        with (
            patch.object(sources, "_idle"),
            patch.object(
                storage,
                "load_locked",
                side_effect=[
                    dict(running=[4285], objectives=[]),
                    dict(running=[4285], objectives=[8956]),
                    dict(running=[4285], objectives=[8956, 8957]),
                ],
            ),
            patch.object(mission_toolkit, "settle", return_value=[event]) as settle,
        ):
            sources.handle_walk(session, path)
            settle.assert_not_called()
            sources.handle_walk(session, path)
            session.publish_settled_quest_packets.assert_called_once_with([event])
            sources.handle_walk(session, path)
            settle.assert_called_once()
            self.assertEqual(settle.call_args.kwargs["kind"], "world_walk_checkpoint")
            self.assertEqual(settle.call_args.kwargs["reference"], 31451)

    def test_sidimote_crossing_hint_follows_only_the_second_inspection_credit(self):
        path = encounters.SOURCE.with_name("brakmar-sidimote-inspections.v1.json")
        first, second = encounters._read_document(path)["bindings"]
        self.assertNotIn((26, -173, 0), sources.footprint(1137))
        self.assertTrue(sources.enters(1137, [(27, -169, 0), (27, -168, 0)]))
        owner = dict(map_id=1137, instance_id=0, id=33)
        first_packet = (13832, struct.pack(">qi", 33, 9737))
        credit = (13832, struct.pack(">qi", 33, 9738))
        with patch.object(
            encounters, "_advance", side_effect=[[first_packet], [credit], []]
        ):

            def inspect(row):
                return encounters._finish_action(None, None, None, owner, row)[
                    "packets"
                ]

            self.assertEqual(inspect(first), [first_packet])
            journal, (opcode, body) = inspect(second)
            self.assertEqual((journal, opcode), (credit, 349))
            self.assertIn(b"(27, -169) to (27, -168)", body)
            self.assertIn(b"(30, -165)", body)
            self.assertEqual(inspect(second), [])

    def test_three_native_timers_require_their_own_ordered_victories(self):
        path = encounters.SOURCE.with_name("amakna-mine-4275.v1.json")
        rows = encounters._read_document(path)["bindings"]
        self.assertEqual([row["objective_id"] for row in rows], [8867, 8868, 8869])
        for index, row in enumerate(rows):
            self.assertEqual(row["mode"], "encounter")
            self.assertEqual(row["native_occupation_ms"], 3000)
            self.assertEqual(
                [m["reference"] for m in row["roster"]], [4534, 4535, 4536][: index + 1]
            )
            gate = encounters._ordinary_interaction_handoff(row)["criterion"]
            state = dict(
                running=[4265, 4275],
                objectives=list(range(8867, 8867 + index)),
                completed=[],
            )
            self.assertTrue(encounters.source_guard(gate, state, is_hero=False))
            self.assertFalse(encounters.source_guard(gate, state, is_hero=True))
            if index:
                self.assertFalse(
                    encounters.source_guard(
                        gate, dict(state, objectives=[]), is_hero=False
                    )
                )
            for change in (
                dict(mode="gather"),
                dict(native_occupation_ms=0),
                dict(roster=[]),
            ):
                with self.assertRaises(ValueError):
                    encounters._ordinary_interaction_handoff(dict(row, **change))

    def test_seated_break_requires_the_claimed_table_and_earlier_inspection(self):
        owner = dict(map_id=1207, instance_id=0, id=33)
        with (
            patch.object(storage, "load_locked") as load,
            patch.object(mission_toolkit, "settle", return_value=["quest"]) as settle,
        ):
            for seat in (29270, 29271, 29272):
                self.assertFalse(mine.seated(None, None, owner, seat))
            load.assert_not_called()
            for running, facts in (([], [8826]), ([4266], []), ([4266], [8826, 8827])):
                load.return_value = dict(running=running, objectives=facts)
                self.assertFalse(mine.seated(None, None, owner, 29267))
            settle.assert_not_called()
            load.return_value = dict(running=[4266], objectives=[8826])
            for seat in (29267, 29268, 29269):
                self.assertEqual(mine.seated(None, None, owner, seat), ["quest"])
                self.assertEqual(settle.call_args.kwargs["reference"], seat)

    def test_both_mines_require_a_real_entrance_crossing(self):
        for m, outside, inside in (
            (1134, (103, -44, 0), (103, -45, 0)),
            (1208, (-101, 36, 0), (-101, 37, 0)),
        ):
            self.assertTrue(sources.enters(m, [outside, inside]))
            self.assertFalse(sources.enters(m, [inside, inside]))
            self.assertFalse(sources.enters(m, [inside, outside]))

    def test_two_actual_decisions_select_one_report_without_granting_hidden_progress(
        self,
    ):
        owner = dict(id=11, account_id=17, map_id=1135, instance_id=0)
        db = Mock()
        item = dict(
            graph=[
                [4207, 11315, 4584],
                [4207, 11316, 4585],
                [4207, 11317, 4587],
                [4207, 11318, 4589],
            ]
        )
        owner["quest_items"] = [dict(character_id=11, reference=26583, quantity=1)]
        original = {9184, 9255, 9256, 9257}
        self.enterContext(
            patch.object(
                storage,
                "load_locked",
                return_value=dict(
                    running=[4285], completed=[4509], objectives=list(original)
                ),
            )
        )
        for a in (11180, 11181):
            for b in (11305, 11306):
                rows = []
                for step, choice in ((9256, a), (9257, b)):
                    ref, action, node, _, pin = mine._CHOICES[step]
                    rows.append(
                        dict(
                            event_key=f"native-quest-conversation:4509:{step}",
                            payload=dict(
                                character_id=11,
                                account_id=17,
                                quest_id=4509,
                                objective_id=step,
                                kind="qualified_native_quest_conversation_v1",
                                reference_id=ref,
                                action_id=action,
                                node_id=node,
                                choice_id=choice,
                                placement_sha256=pin,
                                native_definition_sha256=mine._DEFINITION,
                            ),
                        )
                    )
                db.execute.return_value.fetchall.return_value = rows
                root = {
                    (11180, 11305): 4589,
                    (11180, 11306): 4587,
                    (11181, 11305): 4585,
                    (11181, 11306): 4584,
                }[a, b]
                self.assertEqual(mine.report_root(db, owner, item), root)
                self.assertIsNone(
                    mine.report_root(db, dict(owner, quest_items=[]), item)
                )
                self.assertIsNone(mine.report_root(db, owner, dict(graph=[])))
                self.assertFalse(mine.decisions(rows[:1], owner))
                self.assertFalse(mine.decisions(rows, dict(owner, id=12)))
                stale = deepcopy(rows)
                stale[0]["payload"]["choice_id"] = b
                self.assertFalse(mine.decisions(stale, owner))
                self.assertFalse(mine.decisions([rows[0], rows[0]], owner))
