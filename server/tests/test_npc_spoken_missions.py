"""Reviewed NPC speech advances only its active native objective."""

import unittest
from contextlib import contextmanager
import json
import struct
from pathlib import Path
from copy import deepcopy
from unittest.mock import patch

from wakfu_server import quest_npc
from psycopg.types.json import Jsonb
from postgres_case import PostgresCase
from wakfu_server.achievements import (
    conversation,
    mission_toolkit,
    npc_spoken_missions,
    storage,
)


class _DB:
    def execute(self, *_args, **_kwargs):
        return self


class _Store:
    def __init__(self):
        self.db_calls = 0

    @contextmanager
    def connection(self):
        self.db_calls += 1
        yield _DB()

    def lock_character(self, *_args, **_kwargs):
        pass

    def character(self, account_id, character_id, _db):
        return {
            "id": character_id,
            "account_id": account_id,
            "map_id": 527,
            "instance_id": 0,
            "x": 10,
            "y": 20,
            "z": 0,
        }


class _Session:
    def __init__(self, actor_id, digest):
        self.quest_publication_sha256 = digest
        self.quest_conversation_actor_id = actor_id
        self.speaker_id = actor_id
        self.node_id = 10

    def authorize_speaker(self, speaker_id, node_id):
        return speaker_id == self.speaker_id and node_id == self.node_id


class NpcSpokenMissionTests(unittest.TestCase):
    def setUp(self):
        self.actor_id = -2251799934992019
        self.row = {
            "actor_id": self.actor_id,
            "reference_id": 1322,
            "map_id": 527,
            "instance_id": 0,
            "x": 10,
            "y": 20,
            "z": 0,
            "direction": 0,
            "dialogue_root": 10,
            "action_ids": [431],
            "interaction_range": 2,
        }
        self.spoken = {
            "quest_id": 2675,
            "objective_id": 8330,
            "action_ids": [431],
            "evidence": "Reviewed native conversation event for objective 8330.",
        }
        self.item = {
            "row": self.row,
            "quest_id": 2675,
            "activation_policy": "already_running",
            "graph": [],
            "spoken_objectives": [self.spoken],
        }
        self.document = {"placements": [self.item]}
        self.digest = conversation._digest(self.document)
        self.state = {
            "running": [2675],
            "active": [2675],
            "active_periods": {},
            "completed": [],
            "objectives": [],
            "variables": {},
            "completion_dates": {},
        }

    def call(self, *, session=None, row=None, action_id=431, state=None):
        store = _Store()
        session = session or _Session(self.actor_id, self.digest)
        row = row or self.row
        with (
            patch.object(
                quest_npc, "publication", return_value=(self.document, {}, {})
            ),
            patch.object(quest_npc, "_row", return_value=(self.row, self.item)),
            patch.object(quest_npc, "_nearby_placement", return_value=True),
            patch("wakfu_server.achievements.npc_spoken_missions._owner"),
            patch(
                "wakfu_server.achievements.storage.load_locked",
                return_value=state or self.state,
            ),
        ):
            result = npc_spoken_missions.on_open(
                store,
                7,
                "lease",
                {"id": 41, "account_id": 7},
                row,
                action_id,
                session,
                self.digest,
            )
        return store, result

    def test_authenticated_running_native_speech_settles_exact_objective_and_packets(
        self,
    ):
        packets = [(13405, b"objective-update")]
        with patch(
            "wakfu_server.achievements.mission_toolkit.settle", return_value=packets
        ) as settle:
            store, result = self.call()
        self.assertEqual(result, packets)
        self.assertEqual(store.db_calls, 1)
        self.assertEqual(settle.call_args.kwargs["kind"], "npc_spoken")
        self.assertEqual(settle.call_args.kwargs["reference"], 8330)
        self.assertTrue(
            settle.call_args.kwargs["token"].startswith("native-npc-spoken:")
        )

    def test_stale_open_wrong_action_or_changed_placement_cannot_settle(self):
        for session, row, action in (
            (_Session(self.actor_id, "f" * 64), self.row, 431),
            (_Session(self.actor_id + 1, self.digest), self.row, 431),
            (_Session(self.actor_id, self.digest), self.row, 999),
            (_Session(self.actor_id, self.digest), dict(self.row, x=11), 431),
        ):
            with (
                self.subTest(action=action, actor=session.speaker_id),
                patch("wakfu_server.achievements.mission_toolkit.settle") as settle,
            ):
                with self.assertRaises(ValueError):
                    self.call(session=session, row=row, action_id=action)
                settle.assert_not_called()

    def test_inactive_or_already_completed_objective_is_inert(self):
        completed_objective = dict(self.state, objectives=[8330])
        inactive = dict(self.state, running=[], active=[])
        for state in (completed_objective, inactive):
            with (
                self.subTest(state=state["objectives"], running=state["running"]),
                patch("wakfu_server.achievements.mission_toolkit.settle") as settle,
            ):
                _store, result = self.call(state=state)
                self.assertEqual(result, [])
                settle.assert_not_called()

    def test_distinct_resident_open_uses_stable_receipt_and_phase_guard(self):
        self.item["spoken_only"] = True
        self.item["personal_offer"] = {"label": "Young courier"}
        self.spoken.update(
            distinct_actor=True,
            criterion="IsAchievementObjectiveComplete(8329)",
            text="The letters are ready.",
        )
        self.digest = conversation._digest(self.document)
        after = dict(self.state, objectives=[8329])
        with patch.object(mission_toolkit, "settle", return_value=[]) as settle:
            self.assertEqual(self.call()[1], [])
            settle.assert_not_called()
            for _ in range(2):
                _, packets = self.call(state=after)
                self.assertEqual(packets[0][0], 349)
                self.assertIn(b"The letters are ready.", packets[0][1])
            stable_token = settle.call_args.kwargs["token"]
            self.assertEqual(
                [call.kwargs["token"] for call in settle.call_args_list],
                [stable_token, stable_token],
            )
            self.actor_id += 1
            self.row["actor_id"] = self.actor_id
            self.digest = conversation._digest(self.document)
            self.call(state=after)
            self.assertNotEqual(settle.call_args.kwargs["token"], stable_token)

    def test_walker_speech_uses_the_same_guarded_conversation_as_the_paw(self):
        from wakfu_server.dungeon_achievement_authority import queries_from_state

        item = next(
            p
            for p in quest_npc._reviewed_source()["placements"]
            if p["row"]["actor_id"] == -2251799934991267
        )
        row = item["row"]
        publication = ({"placements": [item]}, {}, {})
        store = _Store()
        character = dict(
            id=41,
            account_id=7,
            level=120,
            map_id=458,
            instance_id=0,
            x=58,
            y=-106,
            z=30,
        )
        state = dict(self.state, running=[1267], active=[1267])

        def open_action(action):
            return quest_npc.begin(
                store,
                7,
                "lease",
                character,
                row["actor_id"],
                action,
                character_provider=lambda: character,
                rows_provider=lambda: [dict(row, _quest_publication=publication)],
            )

        with (
            patch.object(store, "character", return_value=character),
            patch.object(quest_npc, "publication", return_value=publication),
            patch.object(quest_npc, "_row", return_value=(row, item)),
            patch.object(quest_npc, "_owner"),
            patch.object(
                quest_npc, "queries", side_effect=lambda *_: queries_from_state(state)
            ),
            patch.object(mission_toolkit, "settle") as settle,
        ):
            session, packets = open_action(825)
            paw, paw_packets = open_action(325)
            self.assertEqual(packets, paw_packets)
            self.assertEqual(session.node_id, paw.node_id)
            self.assertEqual(paw.node_id, 2081)
            choice = next(c for c in session.nodes[2081]["choices"] if c["id"] == 4898)
            self.assertTrue(session.authorize_choice(choice))
            state["running"] = state["active"] = [1268]
            self.assertFalse(session.authorize_choice(choice))
            with self.assertRaisesRegex(ValueError, "interaction is unavailable"):
                open_action(828)
            character["x"] = 53
            for action in (325, 825):
                with self.assertRaisesRegex(ValueError, "Acércate"):
                    open_action(action)
            settle.assert_not_called()

    def test_disciple_native_hunter_action_requires_its_running_chapter(self):
        from wakfu_server import npc_approach_target, npc_world
        from wakfu_server.dungeon_achievement_authority import queries_from_state

        request = bytes.fromhex("fff7fffff8c502b100000000000001d9")
        actor, action = npc_world.decode_interaction(request)
        self.assertEqual((actor, action), (-2251799934991695, 473))
        item = next(
            p
            for p in quest_npc._reviewed_source()["placements"]
            if p["row"]["actor_id"] == actor
        )
        row = item["row"]
        publication = ({"placements": [item]}, {}, {})
        scene = [dict(row, _quest_publication=publication)]
        store = _Store()
        character = dict(
            id=41, account_id=7, level=120, map_id=527, instance_id=0, x=-94, y=-48, z=2
        )
        state = dict(
            self.state, running=[1717], active=[1717], completed=[1695, 1708, 1715]
        )

        def open_action(identity):
            return quest_npc.begin(
                store,
                7,
                "lease",
                character,
                actor,
                identity,
                character_provider=lambda: character,
                rows_provider=lambda: scene,
            )

        with (
            patch.object(store, "character", return_value=character),
            patch.object(npc_world, "load_scene", return_value=scene),
            patch.object(quest_npc, "publication", return_value=publication),
            patch.object(quest_npc, "_row", return_value=(row, item)),
            patch.object(quest_npc, "_owner"),
            patch.object(storage, "load_locked", return_value=state),
            patch.object(
                quest_npc, "queries", side_effect=lambda *_: queries_from_state(state)
            ),
            patch(
                "wakfu_server.achievements.completed_achievement_sets.recover",
                return_value=[],
            ),
            patch.object(npc_spoken_missions, "on_open", return_value=[]) as spoken,
        ):
            self.assertEqual(
                quest_npc.disciple_greeting_criterion(row, action, publication),
                "IsAchievementRunning(1717)",
            )
            self.assertIsNone(
                quest_npc.disciple_greeting_criterion(
                    dict(row, instance_id=1), action, publication
                )
            )
            self.assertIsNone(
                quest_npc.disciple_greeting_criterion(row, 9999, publication)
            )
            target = npc_approach_target.resolve(store, character, 13222, request)
            self.assertEqual(target["actor_id"], actor)
            session, packets = open_action(action)
            self.assertEqual(session.node_id, 2422)
            self.assertEqual(packets, [(12969, struct.pack(">ibq", 2422, 2, actor))])
            self.assertEqual(spoken.call_args.args[5], 466)
            spoken.reset_mock()
            with self.assertRaises(ValueError):
                open_action(475)
            state.update(
                running=[1719], active=[1719], completed=[1695, 1708, 1715, 1717]
            )
            with self.assertRaises(ValueError):
                open_action(action)
            spoken.assert_not_called()
            self.assertEqual(open_action(475)[0].node_id, 2424)

    def test_hunter_speech_approaches_only_the_two_reviewed_greetings(self):
        from wakfu_server import npc_approach_target, npc_dialogue, npc_world
        from wakfu_server.achievements import npc_dialogue_actions

        contract = quest_npc._reviewed_source()
        for ref, speech, other in (
            (2472, 825, 828),
            (2394, 828, 826),
            (2999, 923, 520),
        ):
            item = next(
                p for p in contract["placements"] if p["row"]["reference_id"] == ref
            )
            row = dict(item["row"], _quest_publication=(contract,))
            character = dict(id=41, account_id=7, map_id=row["map_id"], instance_id=0)

            def resolve(action):
                return npc_approach_target.resolve(
                    _Store(),
                    character,
                    13222,
                    struct.pack(">qq", row["actor_id"], action),
                )

            with (
                self.subTest(ref=ref),
                patch.object(npc_world, "load_scene", return_value=[row]),
            ):
                target = resolve(speech)
                self.assertEqual(target, resolve(row["action_ids"][0]))
                self.assertEqual(
                    {k: target[k] for k in "xyz"}, item["interaction_anchor"]
                )
                self.assertIsNone(resolve(other))
                if ref == 2999:
                    self.assertIsNone(resolve(830))
                    continue
                self.assertIsNone(
                    quest_npc.hunter_greeting(
                        dict(row, instance_id=1), speech, (contract,)
                    )
                )
                with patch.object(
                    npc_dialogue_actions, "resolve", return_value={"root": 1}
                ):
                    self.assertIsNone(
                        quest_npc.hunter_greeting(row, speech, (contract,))
                    )
                native = next(
                    s for s in npc_dialogue.catalog()["speakers"] if s["ref"] == ref
                )
                changed = deepcopy(native)
                next(a for a in changed["actions"] if a["id"] == speech)[
                    "criteria"
                ] = "False"
                with patch.object(
                    npc_dialogue, "catalog", return_value={"speakers": [changed]}
                ):
                    self.assertIsNone(resolve(speech))

    def test_goomy_reports_wait_for_their_own_last_native_reply(self):
        from wakfu_server.dungeon_achievement_authority import queries_from_state

        item = next(
            p
            for p in quest_npc._reviewed_source()["placements"]
            if p["row"]["reference_id"] == 5408
        )
        row = item["row"]
        publication = ({"placements": [item]}, {}, {})
        store = _Store()
        character = dict(
            id=41,
            account_id=7,
            level=105,
            map_id=1359,
            instance_id=0,
            x=15,
            y=-35,
            z=-42,
        )
        state = dict(
            self.state,
            running=[5051],
            active=[5051],
            completed=[5047],
            objectives=[10411, 10412, 10479, 10414, 10415],
        )

        def begin():
            session, packets = quest_npc.begin(
                store,
                7,
                "lease",
                character,
                row["actor_id"],
                1210,
                character_provider=lambda: character,
                rows_provider=lambda: [dict(row, _quest_publication=publication)],
            )
            self.assertEqual(session.node_id, 5543)
            self.assertEqual(len(packets), 1)
            return session

        def choose(node, reply):
            return quest_npc.choose(
                store, 7, "lease", character, session, struct.pack(">ii", node, reply)
            )["packets"]

        def report(*args, reference, kind, token):
            self.assertEqual(kind, "npc_spoken")
            self.assertTrue(token.startswith("native-npc-spoken:"))
            self.assertEqual(reference, 10416 if 5051 in state["running"] else 10419)
            state["objectives"].append(reference)
            state["completed"].extend(state["running"])
            state["active"] = state["running"] = [5052] if reference == 10416 else []
            return [(13832, struct.pack(">qi", 41, reference))]

        with (
            patch.object(store, "character", return_value=character),
            patch.object(quest_npc, "publication", return_value=publication),
            patch.object(quest_npc, "_row", return_value=(row, item)),
            patch.object(quest_npc, "_owner"),
            patch.object(quest_npc, "_nearby_placement", return_value=True),
            patch.object(
                quest_npc, "queries", side_effect=lambda *_: queries_from_state(state)
            ),
            patch.object(storage, "load_locked", return_value=state),
            patch(
                "wakfu_server.achievements.completed_achievement_sets.recover",
                return_value=[],
            ),
            patch.object(npc_spoken_missions, "on_open", side_effect=AssertionError),
            patch.object(mission_toolkit, "settle", side_effect=report) as settle,
        ):
            session = begin()
            with self.assertRaises(ValueError):
                choose(5588, 13019)
            choose(5543, 13018)
            self.assertEqual(session.node_id, 5588)
            settle.assert_not_called()
            self.assertEqual(
                choose(5588, 13019)[0], (13832, struct.pack(">qi", 41, 10416))
            )
            with self.assertRaises(ValueError):
                choose(5588, 13019)
            # A character with the previous on-open receipt must keep it and
            # see neither report until the genuine notebook read.
            session = begin()
            for choice in (13018, 13021):
                with self.assertRaises(ValueError):
                    choose(5543, choice)
            choose(5543, 13006)
            state["objectives"].extend([10417, 10418])
            session = begin()
            choose(5543, 13021)
            self.assertEqual(session.node_id, 5589)
            choose(5589, 13022)
            self.assertEqual(session.node_id, 5590)
            state["objectives"].remove(10418)
            with self.assertRaises(ValueError):
                choose(5590, 13023)
            self.assertEqual(settle.call_count, 1)
            state["objectives"].append(10418)
            self.assertEqual(
                choose(5590, 13023)[0], (13832, struct.pack(">qi", 41, 10419))
            )
            session = begin()
            with self.assertRaises(ValueError):
                choose(5543, 13021)
            self.assertEqual(settle.call_count, 2)

    def test_lenald_offer_requires_qualified_acceptance_and_leaves_1397_unbound(self):
        from datetime import datetime, timezone
        from wakfu_server.dungeon_achievement_authority import queries_from_state

        source = quest_npc._reviewed_source()
        item = next(p for p in source["placements"] if p["row"]["reference_id"] == 2613)
        row = item["row"]
        definitions = {
            d["d"]: d for d in source["definitions"] if d["d"] in (1418, 1419, 1513)
        }
        publication = (dict(placements=[item]), definitions, {})
        character = dict(
            id=41,
            account_id=7,
            map_id=1384,
            instance_id=0,
            level=120,
            effective_level=120,
            **item["interaction_anchor"],
        )
        store = _Store()
        store.now = lambda: datetime.now(timezone.utc)
        state = dict(
            self.state,
            running=[5177],
            active=[5177],
            tracking=[],
            objectives=[10743, 10744],
            completed=[1418, 1419],
        )

        def open_menu():
            session, _ = quest_npc.begin(
                store,
                7,
                "lease",
                character,
                row["actor_id"],
                353,
                character_provider=lambda: character,
                rows_provider=lambda: [dict(row, _quest_publication=publication)],
            )
            return session

        def choose(session, node, reply):
            return quest_npc.choose(
                store, 7, "lease", character, session, struct.pack(">ii", node, reply)
            )

        with (
            patch.object(store, "character", return_value=character),
            patch.object(quest_npc, "publication", return_value=publication),
            patch.object(quest_npc, "_row", return_value=(row, item)),
            patch.object(quest_npc, "_owner"),
            patch.object(storage, "record_event", return_value=True) as record,
            patch.object(
                storage,
                "store",
                side_effect=lambda _db, _owner, after: state.update(after),
            ),
            patch.object(
                quest_npc, "queries", side_effect=lambda *_: queries_from_state(state)
            ),
            patch.object(
                storage, "load_locked", side_effect=lambda *_: deepcopy(state)
            ),
            patch.object(npc_spoken_missions, "on_open", return_value=[]),
            patch.object(conversation, "settle", side_effect=AssertionError),
            patch.object(mission_toolkit, "settle", side_effect=AssertionError),
        ):
            session = open_menu()
            state["objectives"].append(10745)
            character["effective_level"] = 119
            for node, reply in ((2174, 5343), (2174, 99999), (5873, 13470)):
                with self.assertRaises(ValueError):
                    choose(session, node, reply)
                self.assertEqual(session.node_id, 2174)
            character["effective_level"] = 120
            character["x"] += 10
            with self.assertRaises(quest_npc.npc_dialogue.DialogueSpeakerUnavailable):
                choose(session, 2174, 5343)
            character["x"] -= 10
            before = deepcopy(state)
            self.assertNotIn((2174, 5350), session.graph)
            outcome = choose(session, 2174, 5350)
            self.assertFalse(outcome["applied"])
            self.assertEqual(outcome["packets"][0], (12218, bytes(4)))
            self.assertEqual(outcome["packets"][1][0], 349)
            self.assertIsNone(session.node_id)
            self.assertEqual(state, before)
            with self.assertRaises(ValueError):
                choose(session, 2174, 5350)

            for node, reply, exit_id in ((2174, 5343, 5219), (5873, 13470, 13466)):
                if node == 5873:
                    state.update(
                        active=[5181], running=[5181], completed=[1418, 1419, 5178]
                    )
                    self.assertEqual(
                        choose(open_menu(), 5873, 13475)["packets"],
                        [(12218, struct.pack(">i", 5879))],
                    )
                self.assertEqual(
                    choose(open_menu(), node, exit_id)["packets"], [(12218, bytes(4))]
                )
                before = deepcopy(state)
                session = open_menu()
                with self.assertRaises(ValueError):
                    choose(session, 2233, 5345)
                for current, choice, target in (
                    (node, reply, 2233),
                    (2233, 5428, 2260),
                    (2260, 5427, 2233),
                    (2233, 5430, 0),
                ):
                    self.assertEqual(
                        choose(session, current, choice)["packets"],
                        [(12218, struct.pack(">i", target))],
                    )
                self.assertEqual(state, before)
                record.assert_not_called()
                session = open_menu()
                choose(session, node, reply)
                for field in ("effective_level", "level"):
                    character[field] = 119
                    with self.assertRaises(ValueError):
                        choose(session, 2233, 5345)
                    character[field] = 120
                record.assert_not_called()
                packets = choose(session, 2233, 5345)["packets"]
                self.assertEqual(packets[0], (13295, struct.pack(">qiq", 41, 320, 0)))
                self.assertIn((13312, struct.pack(">qi", 41, 1513)), packets)
                self.assertEqual(packets[-1], (12218, bytes(4)))
                self.assertIn(1513, state["running"])
                self.assertEqual(state["objectives"], before["objectives"])
                self.assertEqual(state["variables"], {"320": 0})
                with self.assertRaises(ValueError):
                    choose(session, 2233, 5345)
                with self.assertRaises(ValueError):
                    choose(open_menu(), node, reply)
                record.assert_called_once()
                record.reset_mock()
                state.clear()
                state.update(before)

    def test_pandiego_spoken_progress_precedes_choices_and_exit_stays_local(self):
        from wakfu_server.dungeon_achievement_authority import queries_from_state

        source = quest_npc._reviewed_source()
        placements = [
            item for item in source["placements"] if item["row"]["reference_id"] == 5152
        ]
        courtyard, inn = sorted(placements, key=lambda item: item["row"]["map_id"])
        key = (5152, 1125, 4660, 11495)
        binding = next(
            conversation.QualifiedConversation(**row)
            for row in source["bindings"]
            if row["reference_id"] == 5152 and row["choice_id"] == 11495
        )
        self.assertEqual(
            binding.placement_sha256, conversation.placement_signature(inn["row"])
        )
        publication = (dict(placements=placements), {4660: {}}, {key: binding})
        store = _Store()
        character = dict(id=41, account_id=7, level=164, instance_id=0)
        state = dict(
            self.state,
            running=[4659, 4660],
            active=[4659, 4660],
            objectives=[9576, 9577],
        )
        update = (13832, struct.pack(">qi", 41, 9681))

        def open_at(item):
            row = item["row"]
            character.update(map_id=row["map_id"], **item["interaction_anchor"])
            return quest_npc.begin(
                store,
                7,
                "lease",
                character,
                row["actor_id"],
                1125,
                character_provider=lambda: character,
                rows_provider=lambda: [dict(row, _quest_publication=publication)],
            )

        def choose(session, reply):
            return quest_npc.choose(
                store,
                7,
                "lease",
                character,
                session,
                struct.pack(">ii", 4660, reply),
                paired_position_accounts={7},
            )

        def spoken(*_):
            state.update(
                running=[4659], completed=[4660], objectives=[9576, 9577, 9681, 9578]
            )
            return [update]

        with (
            patch.object(store, "character", return_value=character),
            patch.object(quest_npc, "publication", return_value=publication),
            patch.object(
                quest_npc, "_row", return_value=(courtyard["row"], courtyard)
            ) as placed,
            patch.object(quest_npc, "_owner"),
            patch.object(quest_npc, "personal_offer_visible", return_value=True),
            patch.object(
                quest_npc, "queries", side_effect=lambda *_: queries_from_state(state)
            ),
            patch.object(npc_spoken_missions, "on_open", side_effect=spoken),
            patch.object(
                conversation, "settle", side_effect=ValueError("inn settlement")
            ) as settle,
            patch("wakfu_server.npc_paired_travel.qualify", return_value={}) as travel,
        ):
            session, packets = open_at(courtyard)
            self.assertEqual(
                packets,
                [
                    update,
                    (12969, struct.pack(">ibq", 4660, 2, courtyard["row"]["actor_id"])),
                ],
            )
            self.assertTrue(
                session.authorize_choice(
                    next(c for c in session.nodes[4660]["choices"] if c["id"] == 11561)
                )
            )
            character["x"] += 10
            with self.assertRaises(quest_npc.npc_dialogue.DialogueSpeakerUnavailable):
                choose(session, 11495)
            character["x"] -= 10
            self.assertEqual(
                choose(session, 11495),
                dict(applied=False, packets=[(12218, struct.pack(">i", 0))]),
            )
            self.assertIsNone(session.node_id)
            with self.assertRaisesRegex(ValueError, "Stale"):
                choose(session, 11495)
            settle.assert_not_called()
            travel.assert_not_called()

            state.update(running=[4659, 4660], completed=[], objectives=[9576])
            placed.return_value = (inn["row"], inn)
            session, _ = open_at(inn)
            with self.assertRaisesRegex(ValueError, "inn settlement"):
                choose(session, 11495)
            settle.assert_called_once()
            travel.assert_called_once()

    def test_begin_calls_spoken_adapter_only_after_session_open_metadata_is_set(self):
        events = []

        class OpenedSession:
            def __init__(self, *_args, **_kwargs):
                self.speaker_id = None
                self.node_id = None

            def open(self, root, actor_id, _authorize):
                self.speaker_id = actor_id
                self.node_id = root
                events.append("open")
                return b"native-open"

        with (
            patch.object(
                quest_npc, "publication", return_value=(self.document, {}, {})
            ),
            patch.object(quest_npc, "_row", return_value=(self.row, self.item)),
            patch.object(quest_npc, "_nearby_placement", return_value=True),
            patch.object(quest_npc, "_owner"),
            patch.object(
                quest_npc.npc_dialogue,
                "catalog",
                return_value={"node_index": {10: {"id": 10, "choices": []}}},
            ),
            patch.object(quest_npc.npc_dialogue, "DialogueSession", OpenedSession),
            patch.object(quest_npc, "_criterion", return_value=True),
            patch.object(
                npc_spoken_missions,
                "on_open",
                side_effect=lambda _store, _account, _generation, _character, row, _action, session, digest: (
                    events.append("spoken")
                    or self.assertEqual(events, ["open", "spoken"])
                    or self.assertEqual(session.quest_publication_sha256, digest)
                    or self.assertEqual(
                        session.quest_conversation_actor_id, row["actor_id"]
                    )
                    or [(13405, b"objective-update")]
                ),
            ),
        ):
            session, packets = quest_npc.begin(
                _Store(),
                7,
                "lease",
                {"id": 41, "account_id": 7},
                self.actor_id,
                431,
                character_provider=lambda: {"id": 41, "account_id": 7},
                rows_provider=lambda: [self.row],
            )
        self.assertEqual(events, ["open", "spoken"])
        self.assertEqual(packets, [(13405, b"objective-update"), b"native-open"])
        self.assertEqual(session.quest_conversation_actor_id, self.actor_id)


class NpcSpokenMissionPostgresTests(PostgresCase):
    def test_native_8330_guard_then_spoken_8331_advances_once_with_hud_packets(self):
        fixture = json.loads(
            (
                Path(__file__).parent
                / "fixtures/native_quest_2676_spoken_objectives.json"
            ).read_text()
        )
        definition = fixture["definition"]
        account = self.store.register("spoken-native", "isolated-test-password")["id"]
        character = self.store.create_character(account, "Spoken Native")
        generation = self.store.begin_session(account)
        self.store.select_character(account, generation, character["id"])
        with self.store.connection() as db:
            db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account,))
            db.execute(
                "UPDATE characters SET map_id=527,instance_id=0 WHERE id=%s",
                (character["id"],),
            )
            revision = "b" * 64
            db.execute(
                "INSERT INTO native_quest_metadata_releases(revision,source_sha256,source_export,definition_count) VALUES(%s,%s,%s,%s)",
                (
                    revision,
                    Jsonb({"fixture": revision}),
                    b"native 2676 spoken objective",
                    1,
                ),
            )
            db.execute(
                "INSERT INTO native_quest_metadata_definitions(revision,definition_id,data) VALUES(%s,%s,%s)",
                (revision, 2676, Jsonb({"native": definition})),
            )
            profile = {
                "version": 1,
                "id": "npc-spoken-8331-test",
                "evidence": [
                    "Native 2676 objective 8331 requires prior objective 8330."
                ],
                "bindings": [
                    {
                        "id": "spoken-8331",
                        "quest_id": 2676,
                        "objective_id": 8331,
                        "event": {"kind": "npc_spoken", "reference": 8331},
                        "count": "operation",
                        "maps": [527],
                        "instances": [0],
                    }
                ],
                "links": [],
                "activations": [],
            }
            mission_toolkit.install(db, profile, activate=True)
            state = storage.load_locked(db, character["id"])
            state["running"] = [2676]
            state["completed"] = [2675]
            state["active"] = [2676]
            state["active_unknown"] = []
            storage.store(db, character["id"], state)

        actor_id = -2251799934992019
        row = {
            "actor_id": actor_id,
            "reference_id": 1322,
            "map_id": 527,
            "instance_id": 0,
            "x": 0,
            "y": 0,
            "z": 0,
            "direction": 0,
            "dialogue_root": 10,
            "action_ids": [431],
            "interaction_range": 2,
        }
        item = {
            "row": row,
            "quest_id": 2676,
            "spoken_objectives": [
                {
                    "quest_id": 2676,
                    "objective_id": 8331,
                    "action_ids": [431],
                    "evidence": "Reviewed native NPC opening for objective 8331.",
                }
            ],
        }
        document = {"placements": [item]}
        digest = conversation._digest(document)

        class Session:
            quest_publication_sha256 = digest
            quest_conversation_actor_id = actor_id
            speaker_id = actor_id
            node_id = 10

            @staticmethod
            def authorize_speaker(speaker_id, node_id):
                return (speaker_id, node_id) == (actor_id, 10)

        session = Session()
        with (
            patch.object(
                quest_npc,
                "publication",
                return_value=(document, {2676: definition}, {}),
            ),
            patch.object(quest_npc, "_row", return_value=(row, item)),
            patch.object(quest_npc, "_nearby_placement", return_value=True),
        ):
            # The native ckc on 8331 is not met yet, so the planner must not
            # advance it or persist a producer receipt.
            with self.store.connection() as db:
                before = storage.load_locked(db, character["id"])
            self.assertNotIn(8331, before["objectives"])
            first = npc_spoken_missions.on_open(
                self.store, account, generation, character, row, 431, session, digest
            )
            with self.store.connection() as db:
                after = storage.load_locked(db, character["id"])
            self.assertEqual(first, [])
            self.assertNotIn(8331, after["objectives"])
            with self.store.connection() as db:
                db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account,))
                after = storage.load_locked(db, character["id"])
                after["objectives"] = [8330]
                storage.store(db, character["id"], after)
            packets = npc_spoken_missions.on_open(
                self.store, account, generation, character, row, 431, session, digest
            )
            with self.store.connection() as db:
                settled = storage.load_locked(db, character["id"])
            self.assertIn(8331, settled["objectives"])
            self.assertTrue(packets)
            replay = npc_spoken_missions.on_open(
                self.store, account, generation, character, row, 431, session, digest
            )
            self.assertEqual(replay, [])
            with self.store.connection() as db:
                self.assertEqual(
                    storage.load_locked(db, character["id"])["objectives"].count(8331),
                    1,
                )


class NpcSpokenPublicationTests(unittest.TestCase):
    source = (
        Path(__file__).resolve().parents[1]
        / "wakfu_server/maps/native_quest_conversation_contracts.json"
    )
    native_definition = (
        Path(__file__).resolve().parent
        / "fixtures/native_quest_2676_spoken_objectives.json"
    )

    def test_spoken_only_publication_requires_native_objective_action_and_source(self):
        document = json.loads(self.source.read_text())
        placement = next(
            item
            for item in document["placements"]
            if any(
                s.get("quest_id") == 2676 and s.get("objective_id") == 8331
                for s in item.get("spoken_objectives", [])
            )
        )
        native_definition = json.loads(self.native_definition.read_text())["definition"]
        published_definition = next(
            item for item in document["definitions"] if item["d"] == 2676
        )
        self.assertEqual(published_definition, native_definition)
        document = {
            key: document[key]
            for key in ("schema", "admission_policy", "native_source_sha256")
        }
        document.update(
            definitions=[published_definition],
            placements=[deepcopy(placement)],
            bindings=[],
        )
        rows_by_node = {}
        for node_id, choice_id, _target in placement["graph"]:
            rows_by_node.setdefault(node_id, set()).add(choice_id)
        native = {
            "speakers": [{"ref": 3275, "actions": [{"id": 596}]}],
            "node_index": {
                identity: {
                    "id": identity,
                    "criteria": "",
                    "choices": [{"id": choice} for choice in choices],
                }
                for identity, choices in rows_by_node.items()
            },
        }

        class DB:
            def __init__(self, value):
                self.value = value

            def execute(self, *_args):
                return self

            def fetchone(self):
                return {"value": self.value}

        def publish(candidate):
            with (
                patch.object(
                    quest_npc,
                    "source_contract_digest",
                    return_value=conversation._digest(candidate),
                ),
                patch.object(quest_npc.npc_dialogue, "catalog", return_value=native),
            ):
                return quest_npc.publication(DB(candidate))

        accepted = publish(document)
        self.assertEqual(accepted[0]["placements"], [placement])
        self.assertEqual(
            placement["spoken_objectives"],
            [
                {
                    "quest_id": 2676,
                    "objective_id": 8331,
                    "action_ids": [596],
                    "evidence": placement["spoken_objectives"][0]["evidence"],
                }
            ],
        )

        cases = []
        unbound_actor = deepcopy(document)
        unbound_actor["placements"][0].pop("spoken_objectives")
        cases.append(("unbound actor", unbound_actor))
        malformed_action = deepcopy(document)
        malformed_action["placements"][0]["spoken_objectives"][0]["action_ids"] = [597]
        cases.append(("malformed action", malformed_action))
        foreign_objective = deepcopy(document)
        foreign_objective["placements"][0]["spoken_objectives"][0][
            "objective_id"
        ] = 999999
        cases.append(("foreign objective", foreign_objective))
        for label, candidate in cases:
            with self.subTest(label=label), self.assertRaises(ValueError):
                publish(candidate)


if __name__ == "__main__":
    unittest.main()
