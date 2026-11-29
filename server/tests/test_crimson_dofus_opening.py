import json
from pathlib import Path
import struct
from unittest import TestCase
from unittest.mock import Mock, patch

from wakfu_server import generic_transports, native_catalog, npc_dialogue, quest_npc
from wakfu_server.achievements import (
    conversation,
    mission_toolkit,
    mission_toolkit_planner,
    native_transport_objectives,
)
from wakfu_server.dungeon_achievement_authority import queries_from_state


class CrimsonDofusOpeningTest(TestCase):
    def test_combined_native_opening_earns_only_the_first_two_objectives(self):
        profiles = Path(mission_toolkit.__file__).with_name("mission_profiles")
        profile = json.loads((profiles / "crimson-dofus-opening.json").read_text())
        with native_catalog._database().connection() as db:
            db.execute("SET TRANSACTION READ ONLY")
            native = mission_toolkit.definitions(db, profile)

        required = [11685, 11686, 11687, 11688, 11689]
        self.assertEqual([entry["d"] for entry in native[5712]["cjJ"]], required)
        self.assertEqual(profile["activations"], [])
        source = quest_npc._reviewed_source()
        definitions, bindings = conversation.validate_rules(source)
        self.assertEqual(definitions[5712], native[5712])
        placements = {
            row["row"]["reference_id"]: row
            for row in source["placements"]
            if row["quest_id"] == 5712
        }
        fisher, stranger = placements[5902], placements[5903]
        starts = fisher["choice_starts"]
        self.assertEqual(
            [
                (start["node_id"], start["choice_id"], start["quest_id"])
                for start in starts
            ],
            [(7232, 15437, 5712)],
        )
        # The native opening dialogue has a two-step path to the quest offer:
        # ask about the hold, then ask about the survivor before the offer.
        self.assertIn([7230, 15433, 7231], fisher["graph"])
        self.assertIn([7231, 15435, 7232], fisher["graph"])
        self.assertIn([7232, 15437, 0], fisher["graph"])
        # The adjacent native responses are valid too: leave the dialogue, or
        # explain that the survivor is already below deck.
        self.assertIn([7230, 15434, 0], fisher["graph"])
        self.assertIn([7232, 15436, 7232], fisher["graph"])
        self.assertFalse(any(choice == 15438 for _, choice, _ in fisher["graph"]))

        empty = dict(
            running=[],
            completed=[],
            objectives=[],
            tracking=[],
            variables={},
            recent=[],
            completion_dates={},
        )
        owner = dict(
            id=7,
            account_id=9,
            map_id=1360,
            instance_id=0,
            x=37,
            y=3,
            z=-51,
            level=156,
            effective_level=155,
        )
        port = owner | fisher["interaction_anchor"]
        store, db = Mock(), Mock()
        store.now.return_value.timestamp.return_value = 1
        for foreign in (port | {"map_id": 1492}, port | {"instance_id": 1}):
            self.assertFalse(
                quest_npc._nearby_placement(foreign, fisher["row"], fisher)
            )
        self.assertTrue(quest_npc._nearby_placement(port, fisher["row"], fisher))

        with (
            patch.object(
                quest_npc.storage, "load_locked", return_value=empty
            ) as journal,
            patch.object(
                quest_npc.storage, "record_event", return_value=True
            ) as receipt,
            patch.object(quest_npc.storage, "store") as save,
            patch.object(quest_npc.wire, "changes", return_value=["start"]),
        ):
            below_gate = port | {"level": 155, "effective_level": 156}
            with self.assertRaisesRegex(ValueError, "Native quest availability"):
                quest_npc._activate(db, store, below_gate, fisher["row"], native[5712])
            receipt.assert_not_called()
            self.assertEqual(
                quest_npc._activate(db, store, port, fisher["row"], native[5712]),
                ["start"],
            )
            active = save.call_args.args[2]
            self.assertEqual(active["running"], [5712])
            journal.return_value = active
            self.assertEqual(
                quest_npc._activate(db, store, port, fisher["row"], native[5712]),
                [],
            )
            receipt.assert_called_once()

        route = generic_transports.resolve(
            owner,
            struct.pack(">qiBi", 36101, 4813, 0, 2),
            source_allowed=lambda character, source: character == owner,
        )
        self.assertEqual(route["native_definition_id"], 4482)
        self.assertEqual(
            route["destination"], dict(map_id=1492, instance_id=0, x=0, y=-3, z=0)
        )
        cabin = owner | route["destination"]

        def transport(state, actor, reference):
            return mission_toolkit_planner.plan(
                state,
                native,
                profile,
                dict(kind="transport_entered", reference=reference, quantity=1),
                character=actor,
                store=store,
                now_ms=1,
            )

        self.assertEqual(transport(empty, cabin, 4813), (empty, [], [], []))
        self.assertEqual(transport(active, cabin, 4812), (active, [], [], []))
        self.assertFalse(
            quest_npc._criterion(
                store,
                cabin,
                stranger["personal_offer"]["criterion"],
                queries_from_state(active),
            )
        )

        def settle(_db, _store, actor, *, token, kind, reference):
            nonlocal active
            self.assertEqual(kind, "transport_entered")
            active, awards, objectives, closed = transport(active, actor, reference)
            self.assertEqual((awards, closed), ([], []))
            return objectives

        with patch.object(mission_toolkit, "settle", side_effect=settle):
            transition = native_transport_objectives.on_transition
            self.assertEqual(transition(db, store, owner, cabin | {"id": 8}, route), [])
            self.assertEqual(transition(db, store, owner, cabin | {"x": 1}, route), [])
            self.assertEqual(transition(db, store, owner, cabin, route), [11685])
            self.assertEqual(transition(db, store, owner, cabin, route), [])

        binding = bindings[(5903, 1454, 7238, 15445)]
        self.assertEqual(binding.objective_id, 11686)
        approach = cabin | stranger["interaction_anchor"]
        criteria = lambda value: quest_npc._criterion(
            store,
            approach,
            value,
            queries_from_state(active),
        )
        self.assertTrue(criteria(stranger["personal_offer"]["criterion"]))
        session = npc_dialogue.DialogueSession(
            graph={(node, reply): target for node, reply, target in stranger["graph"]},
            authorize_node=lambda row: criteria(row.get("criteria")),
            authorize_choice=lambda row: criteria(row.get("criteria")),
        )
        session.quest_nearby = lambda actor, row: quest_npc._nearby_placement(
            actor, row, stranger
        )
        session.open(7234, stranger["row"]["actor_id"], lambda actor, node: True)
        session.choose(7234, 15439)
        for invalid in (approach | {"map_id": 1360}, approach | {"instance_id": 1}):
            with self.assertRaisesRegex(ValueError, "Unqualified or stale"):
                conversation.authorize_fact(
                    invalid,
                    stranger["row"],
                    session,
                    binding,
                    native[5712],
                    node_id=7238,
                    choice_id=15445,
                )
        fact = conversation.authorize_fact(
            approach,
            stranger["row"],
            session,
            binding,
            native[5712],
            node_id=7238,
            choice_id=15445,
        )
        after, rewards, gained, completed = conversation.advance(
            active,
            fact,
            native[5712],
            character=approach,
            store=store,
            now_ms=1,
        )
        self.assertEqual((rewards, gained, completed), ([], [11686], []))
        self.assertEqual(after["objectives"], required[:2])
        self.assertEqual(after["running"], [5712])
        self.assertEqual(
            conversation.advance(
                after,
                fact,
                native[5712],
                character=approach,
                store=store,
                now_ms=1,
            ),
            (after, [], [], []),
        )
