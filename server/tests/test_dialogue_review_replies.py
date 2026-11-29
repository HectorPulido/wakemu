"""Exercise the repaired local routes through native dialogue packets."""

import gzip
import json
from pathlib import Path
import struct
import unittest
from unittest.mock import patch

from wakfu_server import npc_dialogue, quest_npc
from wakfu_server.achievements import misty_context_hints
from wakfu_server.dungeon_achievement_authority import queries_from_state


class DialogueReviewReplyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = Path(quest_npc.__file__).with_name(
            "native_quest_conversation_contracts.json"
        )
        cls.placements = json.loads(source.read_text())["placements"]
        catalog = (
            Path(__file__).resolve().parents[2]
            / "database/protocol/npc-dialogues.json.gz"
        )
        with gzip.open(catalog, "rt") as stream:
            cls.nodes = {node["id"]: node for node in json.load(stream)["nodes"]}

    def open(self, reference, state, *, root=None):
        (placement,) = [
            item
            for item in self.placements
            if item["row"]["reference_id"] == reference
            and (
                root is None
                or root == item["row"]["dialogue_root"]
                or root in item.get("native_opening_roots", ())
                or root in item.get("running_roots", {}).values()
            )
        ]
        row = placement["row"]
        graph = {(node, choice): target for node, choice, target in placement["graph"]}

        def available(item):
            return quest_npc._criterion(
                None,
                {"id": 1, "level": 60},
                item["criteria"],
                queries_from_state(state),
            )

        session = npc_dialogue.DialogueSession(
            self.nodes, graph, authorize_node=available, authorize_choice=available
        )
        session.open(
            row["dialogue_root"] if root is None else root,
            row["actor_id"],
            lambda actor, _: actor == row["actor_id"],
        )
        return session

    def assert_path(self, session, path):
        for source, choice, target in path:
            with self.subTest(choice=choice):
                self.assertEqual(
                    session.choose(source, choice),
                    (npc_dialogue.NODE_RESPONSE, struct.pack(">i", target)),
                )

    def test_bossowl_information_and_return(self):
        session = self.open(1709, dict(running=[], completed=[], objectives=[]))
        self.assert_path(
            session,
            [
                (2437, 5912, 2438),
                (2438, 5914, 2439),
                (2439, 5922, 2438),
                (2438, 5915, 2440),
                (2440, 5923, 2438),
                (2438, 5918, 2446),
                (2446, 5930, 2438),
                (2438, 5913, 2437),
                (2437, 5911, 0),
            ],
        )

    def test_school_registration_acceptance_and_decline_after_credit(self):
        for choice in (8180, 8181):
            state = dict(running=[2776], completed=[], objectives=[])
            session = self.open(3913, state)
            request = dict(node_id=3309, choice_id=8177)
            offered = quest_npc._offered_mutation_choice(session, request)
            state["objectives"].append(5596)
            self.assertEqual(
                quest_npc._choose_after_mutation(session, request, offered),
                (npc_dialogue.NODE_RESPONSE, struct.pack(">i", 3310)),
            )
            self.assert_path(session, [(3310, choice, 0)])

    def test_ereboria_start_opens_guarded_response_and_followup(self):
        state = dict(running=[], completed=[], objectives=[])
        session = self.open(5409, state)
        request = dict(node_id=5559, choice_id=12945)
        offered = quest_npc._offered_mutation_choice(session, request)
        state["running"].append(5048)
        self.assertEqual(
            quest_npc._choose_after_mutation(session, request, offered),
            (npc_dialogue.NODE_RESPONSE, struct.pack(">i", 5560)),
        )
        self.assert_path(
            session,
            [(5560, 12954, 5561), (5561, 12955, 5562), (5562, 12956, 0)],
        )

    def test_literal_goodbyes_close_native_dialogue(self):
        state = dict(running=[], completed=[2170], objectives=[])
        for reference, root, choice in (
            (2777, 2301, 5553),
            (1134, 2767, 6675),
            (3819, 3225, 8077),
            (3592, 3150, 7807),
        ):
            self.assert_path(
                self.open(reference, state, root=root), [(root, choice, 0)]
            )

    def test_magnum_replies_to_the_report_instead_of_the_farewell(self):
        leaving = dict(running=[2706], completed=[], objectives=[])
        self.assert_path(self.open(3819, leaving, root=3225), [(3225, 8079, 0)])

        reporting = dict(running=[2709], completed=[], objectives=[])
        session = self.open(3819, reporting, root=3225)
        request = dict(node_id=3225, choice_id=8083)
        offered = quest_npc._offered_mutation_choice(session, request)
        reporting["running"].clear()
        reporting["completed"].append(2709)
        self.assertEqual(
            quest_npc._choose_after_mutation(session, request, offered),
            (npc_dialogue.NODE_RESPONSE, struct.pack(">i", 3278)),
        )
        self.assert_path(session, [(3278, 8081, 0)])

    def test_ahabar_explains_the_sap_after_accepting_the_spring_report(self):
        from wakfu_server.ecology_feedback import information

        state = dict(running=[1847], completed=[1749], objectives=[])
        session = self.open(2978, state, root=2574)
        request = dict(node_id=2574, choice_id=6202)
        offered = quest_npc._offered_mutation_choice(session, request)
        state.update(running=[1750], completed=[1749, 1847])
        self.assertEqual(
            quest_npc._choose_after_mutation(session, request, offered),
            (npc_dialogue.NODE_RESPONSE, struct.pack(">i", 2572)),
        )
        self.assert_path(session, [(2572, 6190, 0)])
        ahabar = next(p for p in self.placements if p["row"]["reference_id"] == 2978)
        self.assertEqual(
            quest_npc._choice_feedback(
                ahabar, dict(node_id=2572, choice_id=6190), settled=False
            ),
            information(
                "Ahabar: You'll find Juicy Cacti in the Castuc Grove. Wear the protective gloves and collect ten measures of sap. Bring them back here."
            ),
        )

    def test_tom_keeps_the_greeting_separate_from_the_cooking_notes(self):
        greeting = dict(running=[5179], completed=[], objectives=[10751])
        session = self.open(5538, greeting, root=5810)
        with self.assertRaisesRegex(ValueError, "not offered"):
            session.choose(5810, 13383)
        self.assert_path(session, [(5810, 13385, 0)])

        report = dict(running=[5179, 5180], completed=[], objectives=[10751, 10754])
        self.assert_path(self.open(5538, report, root=5810), [(5810, 13383, 5811)])

    def test_ahabar_uses_the_late_greeting_even_after_finishing_the_expedition(self):
        ahabar = next(p for p in self.placements if p["row"]["reference_id"] == 2978)
        character = {"id": 1, "level": 200}
        with patch.object(
            npc_dialogue, "catalog", return_value={"node_index": self.nodes}
        ):
            initial = dict(running=[1749], completed=[], objectives=[])
            end = dict(running=[], completed=[1749, 1860], objectives=[])
            self.assertEqual(
                quest_npc._native_opening_root(None, character, ahabar, initial), 2544
            )
            self.assertEqual(
                quest_npc._native_opening_root(None, character, ahabar, end), 2574
            )
        session = npc_dialogue.DialogueSession(
            self.nodes,
            {(source, choice): target for source, choice, target in ahabar["graph"]},
            authorize_node=lambda node: quest_npc._criterion(
                None, character, node["criteria"], queries_from_state(end)
            ),
            authorize_choice=lambda choice: quest_npc._criterion(
                None, character, choice["criteria"], queries_from_state(end)
            ),
        )
        session.open(2574, ahabar["row"]["actor_id"], lambda *_: True)
        with self.assertRaisesRegex(ValueError, "not offered"):
            session.choose(2574, 6233)
        self.assert_path(session, [(2574, 6234, 2599), (2599, 6235, 0)])

    def test_prison_guards_keep_the_aligias_question_after_the_initial_receipt(self):
        character = {"id": 1, "level": 200}
        for map_id in (1225, 1226, 1227, 1228):
            (guard,) = [
                p
                for p in self.placements
                if p["row"]["actor_id"] == -2251799934916000 - map_id
            ]
            offer = guard["personal_offer"]
            for objectives, root in (
                ([], 7336),
                ([11703], 7339),
                ([11703, 11704], None),
            ):
                with self.subTest(map_id=map_id, objectives=objectives):
                    state = dict(running=[5716], completed=[], objectives=objectives)
                    self.assertEqual(
                        any(
                            quest_npc._criterion(
                                None, character, criterion, queries_from_state(state)
                            )
                            for criterion in (
                                offer["criterion"],
                                *offer["additional_criteria"],
                            )
                        ),
                        root is not None,
                    )
                    if root is not None:
                        self.assertEqual(
                            quest_npc._running_root(None, character, guard, state), root
                        )

    def test_misty_hints_use_a_fresh_receipt_in_the_correct_location(self):
        event = dict(kind="transport_entered", reference=4726)
        before = dict(objectives=[], running=[5339])
        outcome = dict(state=before, new_objectives=[11296], completed=[])
        packets = misty_context_hints.packets(event, {"map_id": 1436}, before, outcome)
        [(opcode, payload)] = packets
        self.assertEqual(opcode, 349)
        self.assertIn(b"!supplies contact", payload)
        self.assertEqual(
            misty_context_hints.packets(event, {"map_id": 1423}, before, outcome), []
        )
        before["objectives"] = [11296]
        self.assertEqual(
            misty_context_hints.packets(event, {"map_id": 1436}, before, outcome), []
        )
