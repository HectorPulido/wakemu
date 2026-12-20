"""Exercise the repaired local routes through native dialogue packets."""

from contextlib import nullcontext
import gzip
import json
from pathlib import Path
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wakfu_server import npc_dialogue, quest_npc
from wakfu_server.achievements import misty_context_hints
from wakfu_server.dungeon_achievement_authority import queries_from_state


class DialogueReviewReplyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = Path(quest_npc.__file__).with_name(
            "native_quest_conversation_contracts.json"
        )
        cls.document = json.loads(source.read_text())
        cls.placements = cls.document["placements"]
        catalog = (
            Path(__file__).resolve().parents[2]
            / "database/protocol/npc-dialogues.json.gz"
        )
        with gzip.open(catalog, "rt") as stream:
            cls.nodes = {node["id"]: node for node in json.load(stream)["nodes"]}

    def open(self, reference, state, *, root=None, inventory_items=()):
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
        roots = {row["dialogue_root"], *(t for t in graph.values() if t)}
        if root is not None:
            roots.add(root)
        npc_dialogue.add_native_exits(graph, self.nodes, roots)

        def available(item):
            return quest_npc._criterion(
                None,
                {
                    "id": 1,
                    "level": 60,
                    "map_id": row["map_id"],
                    "instance_id": row["instance_id"],
                    "inventory_items": inventory_items,
                },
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

    def test_goultard_tour_overlay_keeps_the_warrior_conversation(self):
        from wakfu_server import percedal_training_dialogue

        state = dict(running=[5569], completed=[], objectives=[11516, 11517, 11518])
        self.assert_path(
            self.open(4688, state, root=4149),
            percedal_training_dialogue.WARRIOR_DIALOGUE,
        )

    def test_otomai_gear_recovery_requires_the_original_trophies(self):
        for root, stage, opening, node, accept, cancel, trophies, quantity in (
            (2420, 1715, 11595, 4703, 11575, 11576, (9256, 12827, 14828), 2),
            (2420, 1715, 11596, 4704, 11577, 11578, (9550, 20668, 20675), 2),
            (2431, 2871, 11586, 4705, 11579, 11580, (17264, 17239, 18148), 20),
        ):
            state = dict(running=[stage], completed=[1695, 1708, 2870], objectives=[])
            items = [
                dict(
                    uid=reference,
                    character_id=1,
                    reference=reference,
                    quantity=quantity,
                )
                for reference in trophies
            ]
            eligible = self.open(2873, state, root=root, inventory_items=items)
            self.assert_path(eligible, [(root, opening, node), (node, accept, 0)])
            short = self.open(2873, state, root=root, inventory_items=items[:-1])
            self.assert_path(short, [(root, opening, node)])
            with self.assertRaises(ValueError):
                short.choose(node, accept)
            self.assert_path(short, [(node, cancel, 0)])

    def test_astrub_mount_speakers_answer_social_questions_without_active_quests(self):
        state = dict(running=[], completed=[], objectives=[])
        paths = (
            (
                2777,
                [
                    (2301, 13883, 6172),
                    (6172, 13884, 6173),
                    (6173, 13885, 6174),
                    (6174, 13886, 6175),
                    (6175, 13887, 6176),
                    (6176, 13888, 0),
                ],
            ),
            (2805, [(2315, 5973, 2462), (2462, 5959, 2465), (2465, 5969, 0)]),
            (
                2805,
                [
                    (2315, 6802, 2809),
                    (2809, 6797, 2810),
                    (2810, 6798, 2811),
                    (2811, 6799, 2812),
                    (2812, 6800, 0),
                ],
            ),
            (
                2805,
                [
                    (2315, 13929, 6216),
                    (6216, 13938, 6217),
                    (6217, 13939, 6218),
                    (6218, 13940, 0),
                ],
            ),
            (
                2775,
                [
                    (2297, 13852, 6146),
                    *(
                        (node, 13853 + node - 6146, node + 1)
                        for node in range(6146, 6153)
                    ),
                    (6153, 13860, 0),
                ],
            ),
        )
        for reference, path in paths:
            self.assert_path(self.open(reference, state), path)

        blocked = self.open(2805, state)
        self.assert_path(blocked, [(2315, 5973, 2462)])
        with self.assertRaises(ValueError):
            blocked.choose(2462, 5956)
        eligible = self.open(2805, dict(state, completed=[2158]))
        self.assert_path(
            eligible,
            [
                (2315, 5973, 2462),
                (2462, 5956, 2464),
                (2464, 5968, 2462),
                (2462, 5953, 0),
            ],
        )

    def test_donalangelo_answers_without_starting_or_completing_the_nest_quest(self):
        state = dict(running=[], completed=[], objectives=[])
        paths = (
            [(2136, 5982, 2474), (2474, 5985, 0)],
            [
                (2136, 5982, 2474),
                (2474, 5986, 2473),
                (2473, 5983, 2474),
                (2474, 5990, 2476),
                (2476, 5989, 2474),
                (2474, 5984, 0),
            ],
            [
                (2136, 13910, 6200),
                (6200, 13919, 6201),
                (6201, 13920, 6202),
                (6202, 13921, 6203),
                (6203, 13918, 0),
            ],
        )
        for path in paths:
            self.assert_path(self.open(2542, state), path)
        settled = self.open(2542, dict(state, completed=[1721, 1726, 2170]))
        self.assert_path(settled, [(2136, 5982, 2474)])
        for choice in (5986, 5990):
            with self.subTest(choice=choice):
                with self.assertRaises(ValueError):
                    settled.choose(2474, choice)

        (placement,) = [p for p in self.placements if p["row"]["reference_id"] == 2542]
        opened_choices = {choice for path in paths for _, choice, _ in path}
        self.assertFalse(
            opened_choices & {row["choice_id"] for row in placement["choice_starts"]}
        )
        self.assertFalse(
            opened_choices
            & {
                row["choice_id"]
                for row in self.document["bindings"]
                if row["reference_id"] == 2542
            }
        )

    def test_astrub_ecosystem_questions_offer_guidance(self):
        from wakfu_server.ecology_feedback import information

        state = dict(running=[], completed=[], objectives=[])
        for reference, node, choice in (
            (4057, 3637, 9217),
            (4067, 3617, 9218),
            (2542, 2136, 9214),
        ):
            with self.subTest(reference=reference):
                self.assert_path(self.open(reference, state), [(node, choice, 0)])
                (placement,) = [
                    row
                    for row in self.placements
                    if row["row"]["reference_id"] == reference
                ]
                (reply,) = [
                    row
                    for row in placement["choice_feedback"]
                    if row["choice_id"] == choice
                ]
                self.assertIn("ecosystem panel", reply["text"])
                self.assertEqual(
                    quest_npc._choice_feedback(
                        placement, dict(node_id=node, choice_id=choice), settled=False
                    ),
                    information(reply["text"]),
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

    def test_yan_golfet_explains_boarding_when_the_ready_panel_opens(self):
        from wakfu_server.ecology_feedback import information

        request = dict(node_id=3358, choice_id=8296)
        placement = next(
            p
            for p in self.placements
            if (p["row"]["reference_id"], p["row"]["dialogue_root"]) == (3934, 3358)
        )
        self.assertIn([3358, 8296, 3359], placement["graph"])
        self.assertEqual(placement["choice_routes"][0]["choice_id"], 8297)
        (reply,) = placement["choice_feedback"]
        self.assertIn("School of Huppermagic", reply["text"])
        self.assertIn("travel alone", reply["text"])
        self.assertEqual(
            quest_npc._choice_feedback(placement, request, settled=False),
            information(reply["text"]),
        )
        self.assertIsNone(
            quest_npc._choice_feedback(
                placement, dict(node_id=3359, choice_id=8298), settled=False
            )
        )

    def test_laetitia_accepts_dismissal_without_another_quest_action(self):
        state = dict(running=[2777], completed=[], objectives=[5652, 5597])
        session = self.open(3913, state)
        self.assert_path(session, [(3309, 8207, 3316), (3316, 8209, 0)])
        self.assertIsNone(session.node_id)
        self.assertFalse(
            any(
                (binding["reference_id"], binding["node_id"], binding["choice_id"])
                == (3913, 3316, 8209)
                for binding in self.document["bindings"]
            )
        )

    def test_janine_resources_shortcut_reuses_the_existing_payment_choice(self):
        inventory = [
            {"uid": 1, "reference": 13144, "quantity": 50},
            {"uid": 2, "reference": 15221, "quantity": 15},
        ]
        for ready in (False, True):
            state = dict(running=[2786], completed=[], objectives=[5625])
            session = self.open(3916, state, inventory_items=inventory if ready else [])
            opening = dict(node_id=3311, choice_id=8267)
            offered = quest_npc._offered_mutation_choice(session, opening)
            state["objectives"].append(5630)
            self.assertEqual(
                quest_npc._choose_after_mutation(session, opening, offered),
                (npc_dialogue.NODE_RESPONSE, struct.pack(">i", 3336)),
            )
            if ready:
                self.assert_path(session, [(3336, 8270, 3339), (3339, 8271, 0)])
            else:
                with self.assertRaisesRegex(
                    ValueError, "Dialogue choice was not offered"
                ):
                    session.choose(3336, 8270)
                self.assert_path(
                    session, [(3336, 8265, 3337), (3337, 8268, 3338), (3338, 8269, 0)]
                )
        self.assertEqual(
            [
                (row["node_id"], row["choice_id"], row["items"])
                for row in self.document["turnins"]
                if row["reference_id"] == 3916 and row["node_id"] in (3336, 3339)
            ],
            [
                (
                    3339,
                    8271,
                    [
                        {"item_reference": 13144, "quantity": 50},
                        {"item_reference": 15221, "quantity": 15},
                    ],
                )
            ],
        )

    def test_thomas_directs_the_player_to_the_sword_trial_entrance(self):
        from wakfu_server.ecology_feedback import information

        state = dict(running=[2785], completed=[], objectives=[5621, 5623])
        session = self.open(3917, state)
        self.assert_path(session, [(3324, 8231, 3327), (3327, 8240, 0)])
        (placement,) = [p for p in self.placements if p["row"]["reference_id"] == 3917]
        (reply,) = [r for r in placement["choice_feedback"] if r["choice_id"] == 8240]
        self.assertIn("basement door", reply["text"])
        self.assertEqual(
            quest_npc._choice_feedback(
                placement, dict(node_id=3327, choice_id=8240), settled=False
            ),
            information(reply["text"]),
        )

    def test_thomas_replay_guidance_requires_a_completed_sword_trial(self):
        completed = dict(running=[], completed=[2785], objectives=[5622, 5624])
        self.assert_path(self.open(3917, completed), [(3324, 8222, 0)])
        (placement,) = [p for p in self.placements if p["row"]["reference_id"] == 3917]
        request = dict(node_id=3324, choice_id=8222)
        (reply,) = [r for r in placement["choice_feedback"] if r["choice_id"] == 8222]
        from wakfu_server.ecology_feedback import information

        self.assertEqual(
            quest_npc._choice_feedback(placement, request, settled=False),
            information(reply["text"]),
        )
        unfinished = self.open(3917, dict(running=[2785], completed=[], objectives=[]))
        with self.assertRaises(ValueError):
            unfinished.choose(3324, 8222)

    def test_unmapped_native_farewell_closes_a_published_followup(self):
        session = self.open(
            4803, dict(running=[4699], completed=[], objectives=[]), root=4515
        )
        self.assert_path(session, [(4515, 11034, 0)])

    def test_informant_farewell_after_1999_closes_without_replaying_credit(self):
        state = dict(running=[1999], completed=[1998], objectives=[4042, 4115])
        session = self.open(3116, state, root=2635)
        self.assert_path(
            session,
            [
                (2635, 6325, 2690),
                (2690, 6450, 2691),
                (2691, 6451, 2692),
                (2692, 6452, 2693),
                (2693, 6453, 2694),
                (2694, 6454, 2636),
                (2636, 6326, 2695),
            ],
        )
        (item,) = [
            p for p in self.placements if p["row"]["actor_id"] == session.speaker_id
        ]
        row = item["row"]
        key = (3116, 551, 2695, 6455)
        bindings = {
            (b["reference_id"], b["action_id"], b["node_id"], b["choice_id"]): b
            for b in self.document["bindings"]
        }
        self.assertFalse(quest_npc._expired_farewell(session, row, key, bindings))
        state.update(
            running=[2000], completed=[1998, 1999], objectives=[4042, 4115, 4044]
        )
        self.assertFalse(session.authorize_node(session.nodes[2695]))
        for wrong in ((3116, 551, 2636, 6326), (3116, 551, 2695, 6454)):
            self.assertFalse(quest_npc._expired_farewell(session, row, wrong, bindings))
        self.assertFalse(quest_npc._expired_farewell(session, row, key, {}))
        self.assertFalse(
            quest_npc._expired_farewell(session, row, key, {**bindings, key: None})
        )
        with patch.object(session, "authorize_speaker", return_value=False):
            with self.assertRaises(npc_dialogue.DialogueSpeakerUnavailable):
                quest_npc._expired_farewell(session, row, key, bindings)
        with patch.object(session, "authorize_choice", return_value=False):
            with self.assertRaisesRegex(ValueError, "not offered"):
                quest_npc._expired_farewell(session, row, key, bindings)

        session.quest_conversation_actor_id = row["actor_id"]
        session.quest_publication_sha256 = quest_npc.conversation._digest(self.document)
        store = Mock()
        store.connection.return_value = nullcontext(Mock())
        request = (
            store,
            1,
            "generation",
            {"id": 1},
            session,
            struct.pack(">ii", 2695, 6455),
        )
        with (
            patch.object(quest_npc, "_owner"),
            patch.object(
                quest_npc, "publication", return_value=(self.document, {}, bindings)
            ),
            patch.object(quest_npc, "_row", return_value=(row, item)),
            patch.object(quest_npc.conversation, "settle") as settle,
            patch.object(quest_npc, "_followups", return_value=[]) as followups,
        ):
            self.assertEqual(
                quest_npc.choose(*request),
                dict(
                    applied=False,
                    packets=[(npc_dialogue.NODE_RESPONSE, struct.pack(">i", 0))],
                ),
            )
            self.assertIsNone(session.node_id)
            self.assertIsNone(session.speaker_id)
            self.assertFalse(quest_npc._expired_farewell(session, row, key, bindings))
            settle.assert_not_called()
            followups.assert_not_called()

    def test_sage_retires_only_after_the_authenticated_last_line(self):
        from wakfu_server import npc_world
        from wakfu_server.application.session_objectives import ObjectivesSessionMixin
        from wakfu_server.combat_monster_world import remove_message

        state = dict(running=[2444], completed=[2000], objectives=[4056])
        session = self.open(3116, state, root=2640)
        actor = session.speaker_id
        (item,) = [i for i in self.placements if i["row"]["actor_id"] == actor]
        row = item["row"]
        session.quest_conversation_actor_id = actor
        session.quest_publication_sha256 = quest_npc.conversation._digest(self.document)
        self.assert_path(session, [(2640, 7591, 3051)])
        state.update(completed=[2000, 2444], running=[2446], objectives=[4056, 4847])
        character = dict(
            id=1,
            account_id=2,
            map_id=853,
            instance_id=0,
            direction=3,
            level=160,
            **item["interaction_anchor"],
        )
        last = struct.pack(">ii", 3051, 7592)
        packets = [
            (13832, struct.pack(">qi", 1, 4847)),
            (12218, struct.pack(">i", 3051)),
        ]
        self.assertIsNone(quest_npc.retiring_farewell(session, character, packets[1:]))
        app = ObjectivesSessionMixin()
        app.state = SimpleNamespace(
            character=character,
            account_id=2,
            generation="lease",
            position=item["interaction_anchor"],
            npc_dialogue_session=session,
            connection=object(),
            service="world",
        )
        app.refresh_owned_character = lambda current: current
        app.runtime = Mock()
        store = app.runtime.STORE
        store.character.return_value = character
        db = Mock()
        db.execute.return_value.fetchall.return_value = [row]
        db.execute.return_value.fetchone.return_value = row
        store.connection.return_value = nullcontext(db)
        sent = []
        app.runtime.send_batch.side_effect = lambda conn, service, batch: sent.extend(
            batch
        )

        def visible(body):
            return npc_world.load_scene(
                db,
                853,
                0,
                character=character,
                store=store,
                continuing_actor=quest_npc.continuing_speaker(session, 12058, body),
            )

        with (
            patch.object(quest_npc, "_owner"),
            patch.object(
                quest_npc, "publication", return_value=(self.document, {}, {})
            ),
            patch.object(quest_npc, "personal_offer_visible", return_value=False),
            patch.object(quest_npc.conversation, "settle") as settle,
        ):
            self.assertFalse(visible(last))
            app.publish_settled_quest_packets(packets)
            self.assertEqual(sent, packets)
            self.assertEqual([r["actor_id"] for r in visible(last)], [actor])
            self.assertFalse(visible(struct.pack(">ii", 2640, 7591)))
            self.assertFalse(visible(struct.pack(">ii", 3051, 7591)))
            session.authorize_speaker = lambda speaker, node: any(
                r["actor_id"] == speaker and npc_world.nearby(character, r)
                for r in visible(last)
            )
            request = (store, 2, "lease", character, session, last)
            with patch.object(store, "character", return_value=dict(character, x=0)):
                with self.assertRaises(npc_dialogue.DialogueSpeakerUnavailable):
                    quest_npc.choose(*request)
            with patch.object(session, "authorize_choice", return_value=False):
                with self.assertRaisesRegex(ValueError, "not offered"):
                    quest_npc.choose(*request)
            outcome = quest_npc.choose(*request)
            self.assertFalse(outcome["applied"])
            app.publish_settled_quest_packets(outcome["packets"])
            self.assertEqual(
                sent, packets + [(12218, bytes(4)), remove_message([actor])]
            )
            self.assertIsNone(session.node_id)
            self.assertFalse(visible(last))
            settle.assert_not_called()

            # An invalidated range still closes the UI and retires the
            # already-held actor, without authorizing another reply.
            session.quest_held_farewell = (actor, 3051, 7592)
            app.state.npc_dialogue = npc_dialogue
            app.state.opcode = npc_dialogue.CHOICE_REQUEST
            app.close_unavailable_npc_dialogue(
                npc_dialogue.DialogueSpeakerUnavailable()
            )
            self.assertIsNone(app.state.npc_dialogue_session)
            self.assertEqual(sent[-2:], [(12218, bytes(4)), remove_message([actor])])
            self.assertIsNone(session.quest_held_farewell)

    def test_jenry_university_reminders_follow_the_current_stage(self):
        from wakfu_server.ecology_feedback import information

        def open_jenry(quest, objectives=()):
            state = dict(running=[quest], completed=[2753], objectives=list(objectives))
            return self.open(3828, state, root=3335)

        self.assert_path(open_jenry(2754), [(3335, 8263, 3345), (3345, 8281, 0)])
        for quest, choice in ((2754, 8260), (2755, 8264), (2756, 8286), (2757, 8286)):
            self.assert_path(open_jenry(quest), [(3335, choice, 0)])

        (placement,) = [p for p in self.placements if p["row"]["dialogue_root"] == 3335]
        for choice, fragment in (
            (8264, "professor's desk"),
            (8286, "inner library"),
            (8260, "They watch over the University"),
        ):
            (reply,) = [
                r for r in placement["choice_feedback"] if r["choice_id"] == choice
            ]
            self.assertIn(fragment, reply["text"])
            self.assertEqual(
                quest_npc._choice_feedback(
                    placement, dict(node_id=3335, choice_id=choice), settled=False
                ),
                information(reply["text"]),
            )

        for quest, objective, choice in ((2754, 5555, 8263), (2755, 5557, 8264)):
            with self.assertRaises(ValueError):
                open_jenry(quest, [objective]).choose(3335, choice)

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

    def test_berylbell_directions_require_a_fresh_beer_handover(self):
        from wakfu_server.ecology_feedback import information

        (placement,) = [p for p in self.placements if p.get("quest_id") == 5048]
        request = dict(node_id=5563, choice_id=12960)
        state = dict(running=[5048], completed=[], objectives=[10400])
        empty = self.open(5409, state)
        self.assert_path(empty, [(5559, 12946, 5563)])
        with self.assertRaises(ValueError):
            quest_npc._offered_mutation_choice(empty, request)
        self.assertIsNone(quest_npc._choice_feedback(placement, request, settled=False))
        self.assert_path(empty, [(5563, 12961, 0)])

        beer = [dict(uid=1, character_id=1, reference=10332, quantity=1)]
        session = self.open(5409, state, inventory_items=beer)
        self.assert_path(session, [(5559, 12946, 5563)])
        offered = quest_npc._offered_mutation_choice(session, request)
        state["objectives"].append(10401)
        beer.clear()
        self.assertEqual(
            quest_npc._choose_after_mutation(session, request, offered),
            (npc_dialogue.NODE_RESPONSE, struct.pack(">i", 0)),
        )
        self.assertEqual(
            quest_npc._choice_feedback(placement, request, settled=True),
            information(
                "Stay in these caverns. Ignore the journal marker at the pirate camp. "
                "Hunt ten Bitter-Hammers near (68, -137), then return to me."
            ),
        )
        with self.assertRaises(ValueError):
            session.choose(**request)
        with self.assertRaises(ValueError):
            self.open(5409, state).choose(5559, 12946)
        report = next(
            r for r in placement["choice_feedback"] if r["choice_id"] == 12947
        )
        self.assertEqual(
            quest_npc._choice_feedback(placement, report, settled=True),
            information(report["text"]),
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
        for quest, farewell in ((2706, 8079), (2708, 8082)):
            state = dict(running=[quest], completed=[], objectives=[])
            session = self.open(3819, state, root=3225)
            with self.assertRaises(ValueError):
                session.choose(3225, 8083)
            self.assert_path(session, [(3225, farewell, 0)])

        for quest, choice, reply, followup in (
            (2707, 8080, 3278, [(3278, 8081, 0)]),
            (2709, 8083, 3279, [(3279, 8084, 3280), (3280, 8085, 0)]),
        ):
            with self.subTest(quest=quest):
                state = dict(running=[quest], completed=[quest - 1], objectives=[])
                session = self.open(3819, state, root=3225)
                request = dict(node_id=3225, choice_id=choice)
                offered = quest_npc._offered_mutation_choice(session, request)
                state["running"] = [quest + 1]
                state["completed"].append(quest)
                self.assertEqual(
                    quest_npc._choose_after_mutation(session, request, offered),
                    (npc_dialogue.NODE_RESPONSE, struct.pack(">i", reply)),
                )
                self.assert_path(session, followup)

    def test_laura_reminds_the_player_about_the_active_excavation(self):
        from wakfu_server.ecology_feedback import information

        active = dict(running=[2698], completed=[2692], objectives=[])
        self.assert_path(self.open(3814, active), [(3219, 8012, 3224), (3224, 8007, 0)])
        for completed in ([2692], [2692, 2698]):
            session = self.open(3814, dict(active, running=[], completed=completed))
            with self.assertRaises(ValueError):
                session.choose(3219, 8012)

        (placement,) = [p for p in self.placements if p["row"]["reference_id"] == 3814]
        (reply,) = [r for r in placement["choice_feedback"] if r["choice_id"] == 8012]
        self.assertIn("four scrolls in order", reply["text"])
        self.assertEqual(
            quest_npc._choice_feedback(
                placement, dict(node_id=3219, choice_id=8012), settled=False
            ),
            information(reply["text"]),
        )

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
