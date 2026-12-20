"""Real native sessions must finish a guarded owned graph before progress."""

from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
import gzip
import json
from pathlib import Path
import struct
import unittest
from unittest.mock import Mock, patch

from wakfu_server import owned_story_npcs


class Store:
    def character(self, account_id, character_id, _db):
        return dict(
            id=character_id,
            account_id=account_id,
            level=65,
            map_id=945,
            instance_id=(1 << 57) + 77,
            x=155,
            y=3,
            z=0,
        )

    @contextmanager
    def connection(self):
        yield self


class OwnedStoryNpcGraphTests(unittest.TestCase):
    def test_chapel_report_accepts_only_its_native_terminal_choices(self):
        row = dict(
            dialogue_root=5333,
            binding_node_id=5334,
            choice_id=12593,
            native_chapel_choice=True,
        )
        for node, choices in ((5334, range(12593, 12596)), (5335, range(12596, 12599))):
            for choice in choices:
                with self.subTest(node=node, choice=choice):
                    self.assertTrue(
                        owned_story_npcs._settlement_choice(row, node, choice)
                    )
        for node, choice in (
            (5333, 12592),
            (5333, 12599),
            (5334, 12596),
            (5335, 12593),
        ):
            with self.subTest(node=node, choice=choice):
                self.assertFalse(owned_story_npcs._settlement_choice(row, node, choice))

        row["native_chapel_choice"] = False
        self.assertTrue(owned_story_npcs._settlement_choice(row, 5334, 12593))
        self.assertFalse(owned_story_npcs._settlement_choice(row, 5335, 12596))

    def fixture(self):
        root = Path(__file__).resolve().parents[2]
        native = json.loads(
            gzip.decompress(
                (root / "database/protocol/npc-dialogues.json.gz").read_bytes()
            )
        )
        native["node_index"] = {n["id"]: n for n in native["nodes"]}
        profile = json.loads(
            (
                root
                / "server/wakfu_server/maps/owned_story_npc_profiles/kelba-shop-945-late.json"
            ).read_text()
        )
        row = dict(
            profile["npcs"][0],
            actor_id=owned_story_npcs.actor_id((1 << 57) + 77, 1),
            map_id=945,
            instance_id=(1 << 57) + 77,
        )
        character = dict(
            id=8,
            account_id=7,
            level=65,
            map_id=945,
            instance_id=row["instance_id"],
            x=155,
            y=3,
            z=0,
        )
        state = dict(
            running=[2538], completed=[2537], objectives=[], active=[2537, 2538]
        )
        return native, profile, row, character, state

    def test_wild_estate_chief_lore_and_farewell_do_not_settle_quests(self):
        native, _, _, character, _ = self.fixture()
        character.update(map_id=726, x=-2, y=-14, z=0)
        actor = owned_story_npcs.actor_id(character["instance_id"], 1)
        store = Store()
        paths = (
            (
                (2319, 5745, 2368),
                (2368, 5746, 2369),
                (2369, 5747, 2370),
                (2370, 5748, 0),
            ),
            ((2319, 5624, 0),),
        )
        for quest, phase in (
            (1637, "wild-estate-chief-726"),
            (1665, "wild-estate-chief-726-return"),
        ):
            with self.subTest(quest=quest):
                profile = next(
                    row for row in owned_story_npcs.profiles() if row["id"] == phase
                )
                row = dict(
                    profile["npcs"][0],
                    actor_id=actor,
                    map_id=726,
                    instance_id=character["instance_id"],
                )
                state = dict(
                    running=[quest], completed=[], objectives=[], active=[quest]
                )
                with (
                    patch.object(store, "character", return_value=character),
                    patch.object(
                        owned_story_npcs,
                        "_locked",
                        return_value=(character, profile, row, state),
                    ),
                    patch.object(
                        owned_story_npcs.npc_dialogue, "catalog", return_value=native
                    ),
                    patch.object(
                        owned_story_npcs.mission_toolkit, "settle", return_value=[]
                    ) as settle,
                ):
                    for path in paths:
                        session, _ = owned_story_npcs.begin(
                            store, 7, 1, character, actor, 438
                        )
                        for node, choice, target in path:
                            result = owned_story_npcs.choose(
                                store,
                                7,
                                1,
                                character,
                                session,
                                struct.pack(">ii", node, choice),
                            )
                            self.assertEqual(
                                result["packets"],
                                [
                                    (
                                        owned_story_npcs.npc_dialogue.NODE_RESPONSE,
                                        struct.pack(">i", target),
                                    )
                                ],
                            )
                        self.assertIsNone(session.node_id)
                    settle.assert_not_called()

    def test_full_native_path_emits_only_at_real_terminal_and_replay_is_rejected(self):
        native, profile, row, character, state = self.fixture()
        with (
            patch.object(
                owned_story_npcs,
                "_locked",
                return_value=(character, profile, row, state),
            ),
            patch.object(owned_story_npcs.npc_dialogue, "catalog", return_value=native),
            patch.object(
                owned_story_npcs.mission_toolkit, "settle", return_value=[]
            ) as settle,
        ):
            session, _ = owned_story_npcs.begin(
                Store(), 7, 1, character, row["actor_id"], 673
            )
            self.assertEqual(session.node_id, 3106)
            for i, (node, choice, target) in enumerate(row["native_guard_path"]):
                owned_story_npcs.choose(
                    Store(), 7, 1, character, session, struct.pack(">ii", node, choice)
                )
                self.assertEqual(settle.call_count, int(i == 5))
                self.assertEqual(session.node_id, target or None)
            self.assertEqual(settle.call_args.args[-2:], ("npc_spoken", 5037))
            with self.assertRaises(ValueError):
                owned_story_npcs.choose(
                    Store(), 7, 1, character, session, struct.pack(">ii", 3111, 7734)
                )
            self.assertEqual(settle.call_count, 1)

    def test_tavern_debrief_opens_and_earns_only_from_exact_native_choice(self):
        from wakfu_server import owned_story_mechanics

        native, _, _, character, _ = self.fixture()
        profile = next(
            p
            for p in owned_story_npcs.profiles()
            if p["id"] == "saharach-tavern-little-feet-debrief"
        )
        character.update(map_id=799, level=115, x=-1, y=-4, z=1)
        actor_id = owned_story_npcs.actor_id(character["instance_id"], 1)
        row = dict(
            profile["npcs"][0],
            actor_id=actor_id,
            map_id=799,
            instance_id=character["instance_id"],
        )
        state = dict(running=[1748], completed=[], objectives=[], active=[1748])
        controller = {"id": profile["controller_id"]}
        store = Store()
        with (
            patch.object(store, "character", return_value=character),
            patch.object(
                owned_story_npcs,
                "_locked",
                return_value=(character, profile, row, state),
            ),
            patch.object(owned_story_npcs.npc_dialogue, "catalog", return_value=native),
            patch.object(
                owned_story_npcs.owned_story_controller,
                "_scope",
                return_value=(controller, {"tavern-entered"}),
            ),
            patch.object(owned_story_mechanics, "executor"),
            patch.object(
                owned_story_npcs.owned_story_controller,
                "_settle",
                return_value={"packets": []},
            ) as settle,
        ):
            with self.assertRaisesRegex(ValueError, "differs from its native contract"):
                owned_story_npcs.begin(store, 7, 1, character, actor_id, 516)
            state["completed"].append(1747)
            state["active"].append(1747)
            session, packets = owned_story_npcs.begin(
                store, 7, 1, character, actor_id, 516
            )
            self.assertEqual(session.node_id, 2543)
            self.assertEqual(packets[0][0], owned_story_npcs.npc_dialogue.OPEN_RESPONSE)
            settle.assert_not_called()
            with self.assertRaises(ValueError):
                owned_story_npcs.choose(
                    store, 7, 1, character, session, struct.pack(">ii", 2543, 6133)
                )
            settle.assert_not_called()
            choice = struct.pack(">ii", 2543, 6131)
            outcome = owned_story_npcs.choose(store, 7, 1, character, session, choice)
            self.assertEqual(
                outcome["packets"],
                [(owned_story_npcs.npc_dialogue.NODE_RESPONSE, b"\0" * 4)],
            )
            self.assertEqual(settle.call_args.kwargs["kind"], "npc_spoken")
            self.assertEqual(settle.call_args.kwargs["reference"], 6131)
            with self.assertRaises(ValueError):
                owned_story_npcs.choose(store, 7, 1, character, session, choice)
            settle.assert_called_once()

    def test_royal_temple_requires_earned_guardian_and_exact_native_wa_choice(self):
        native, _, _, character, _ = self.fixture()
        profile = next(
            p
            for p in owned_story_npcs.profiles()
            if p["id"] == "wabbit-royal-temple-622-wa"
        )
        character.update(map_id=622, level=125, x=-12, y=-28, z=0)
        actor = owned_story_npcs.actor_id(character["instance_id"], 1)
        row = dict(
            profile["npcs"][0],
            actor_id=actor,
            map_id=622,
            instance_id=character["instance_id"],
        )
        state = dict(
            running=[5169],
            completed=[5168],
            objectives=[10646, 10647, 10648],
            active=[5168, 5169],
        )
        store = Store()
        with (
            patch.object(store, "character", return_value=character),
            patch.object(
                owned_story_npcs,
                "_locked",
                return_value=(character, profile, row, state),
            ),
            patch.object(owned_story_npcs.npc_dialogue, "catalog", return_value=native),
            patch.object(
                owned_story_npcs.mission_toolkit, "settle", return_value=[]
            ) as settle,
        ):
            with self.assertRaises(ValueError):
                owned_story_npcs.begin(store, 7, 1, character, actor, 412)
            state["objectives"].append(10649)
            session, _ = owned_story_npcs.begin(store, 7, 1, character, actor, 412)
            self.assertEqual(session.node_id, 2265)
            owned_story_npcs.choose(
                store, 7, 1, character, session, struct.pack(">ii", 2265, 5446)
            )
            settle.assert_not_called()
            session, _ = owned_story_npcs.begin(store, 7, 1, character, actor, 412)
            owned_story_npcs.choose(
                store, 7, 1, character, session, struct.pack(">ii", 2265, 5448)
            )
            self.assertEqual(settle.call_args.args[-2:], ("npc_spoken", 10650))
            settle.assert_called_once()

    def test_terminal_rechecks_running_guard_after_earlier_native_dialogue(self):
        native, profile, row, character, state = self.fixture()
        with (
            patch.object(
                owned_story_npcs,
                "_locked",
                return_value=(character, profile, row, state),
            ),
            patch.object(owned_story_npcs.npc_dialogue, "catalog", return_value=native),
            patch.object(
                owned_story_npcs.mission_toolkit, "settle", return_value=[]
            ) as settle,
        ):
            session, _ = owned_story_npcs.begin(
                Store(), 7, 1, character, row["actor_id"], 673
            )
            for node, choice, _ in row["native_guard_path"][:-1]:
                owned_story_npcs.choose(
                    Store(), 7, 1, character, session, struct.pack(">ii", node, choice)
                )
            state["running"] = []
            state["completed"].append(2538)
            with self.assertRaises(ValueError):
                owned_story_npcs.choose(
                    Store(), 7, 1, character, session, struct.pack(">ii", 3111, 7734)
                )
            settle.assert_not_called()

    def test_merkator_dialogue_publishes_xp_only_when_no_return_is_due(self):
        from wakfu_server import owned_story_mechanics

        native, _, _, character, _ = self.fixture()
        profile = next(
            p
            for p in owned_story_npcs.profiles()
            if p["id"] == "nations-nemotilus-merkator-1099-audience"
        )
        selected = json.loads(
            (
                Path(owned_story_npcs.__file__).parent
                / "owned_story_profiles"
                / f"{profile['controller_id']}.json"
            ).read_text()
        )
        character.update(map_id=1099, x=-6, y=-108, z=0)
        actor = owned_story_npcs.actor_id(character["instance_id"], 1)
        row = dict(
            profile["npcs"][0],
            actor_id=actor,
            map_id=1099,
            instance_id=character["instance_id"],
            enabled=True,
        )
        state = dict(running=[3011], completed=[], active=[3011], objectives=[])
        store = Store()
        store.now = lambda: datetime.now(timezone.utc)
        controller = owned_story_npcs.owned_story_controller
        delta = (13613, struct.pack(">BBqqhB", 1, 1, character["id"], 1_800_000, 1, 0))
        rewards = [(13422, b"complete"), delta, (12753, b"wallet"), (13205, b"next")]
        for automatic in (True, False):
            story = deepcopy(selected)
            if not automatic:
                # A terminal reply can end the dialogue without ending the visit.
                story.pop("terminal_returns")
            grant = Mock(return_value=rewards)
            with (
                self.subTest(automatic=automatic),
                patch.object(store, "character", return_value=character),
                patch.object(
                    owned_story_npcs,
                    "_locked",
                    return_value=(character, profile, row, state),
                ),
                patch.object(
                    owned_story_npcs.npc_dialogue, "catalog", return_value=native
                ),
                patch.object(
                    controller, "_scope", return_value=(story, {"audience-arrived"})
                ),
                patch.object(
                    controller.storage, "record_event", return_value=True
                ) as record,
                patch.object(owned_story_mechanics, "executor", return_value=grant),
            ):
                session, _ = owned_story_npcs.begin(store, 7, 1, character, actor, 814)
                result = owned_story_npcs.choose(
                    store, 7, 1, character, session, struct.pack(">ii", 3711, 9369)
                )
                grant.assert_called_once()
                self.assertEqual(
                    grant.call_args.args[-1],
                    [dict(kind="quest_objective", quest_id=3011, objective_id=6335)],
                )
                record.assert_called_once()
                self.assertEqual(
                    record.call_args.args[-1]["step"], "agreement-accepted"
                )
                self.assertTrue(result["story_confirmed"])
                self.assertIsNone(session.node_id)
                self.assertEqual(
                    [packet for packet in result["packets"] if packet in rewards],
                    [rewards[0], *rewards[2:]] if automatic else rewards,
                )

    def test_milo_hangar_native_cancel_closes_without_confirming_the_story(self):
        native, _, _, character, _ = self.fixture()
        profile = next(
            p
            for p in owned_story_npcs.profiles()
            if p["id"] == "nations-sufokia-hangar-1096-milo"
        )
        character.update(map_id=1096, x=-6, y=3, z=0)
        actor = owned_story_npcs.actor_id(character["instance_id"], 1)
        row = dict(
            profile["npcs"][0],
            actor_id=actor,
            map_id=1096,
            instance_id=character["instance_id"],
            enabled=True,
        )
        state = dict(running=[3010], completed=[], active=[3010], objectives=[6314])
        store = Store()
        controller = owned_story_npcs.owned_story_controller

        def reply(session, choice):
            return owned_story_npcs.choose(
                store, 7, 1, character, session, struct.pack(">ii", 3707, choice)
            )

        with (
            patch.object(store, "character", return_value=character),
            patch.object(
                owned_story_npcs,
                "_locked",
                return_value=(character, profile, row, state),
            ),
            patch.object(owned_story_npcs.npc_dialogue, "catalog", return_value=native),
            patch.object(controller, "_scope", return_value=({}, {"hangar-arrived"})),
            patch.object(controller, "_settle", return_value={"packets": []}) as settle,
            patch.object(owned_story_npcs.mission_toolkit, "settle") as grant,
        ):
            session, _ = owned_story_npcs.begin(store, 7, 1, character, actor, 807)
            self.assertEqual(session.node_id, 3707)
            with self.assertRaisesRegex(ValueError, "choice was not offered"):
                reply(session, 999999)
            result = reply(session, 9455)
            self.assertEqual(result["packets"], [(12218, struct.pack(">i", 0))])
            self.assertFalse(result["story_confirmed"])
            self.assertIsNone(session.node_id)
            with self.assertRaisesRegex(ValueError, "Stale or unsolicited"):
                reply(session, 9365)
            settle.assert_not_called()
            grant.assert_not_called()

            session, _ = owned_story_npcs.begin(store, 7, 1, character, actor, 807)
            state["objectives"].clear()
            with self.assertRaisesRegex(ValueError, "choice was not offered"):
                reply(session, 9365)
            settle.assert_not_called()
            state["objectives"].append(6314)
            self.assertTrue(reply(session, 9365)["story_confirmed"])
            settle.assert_called_once()
            self.assertEqual(settle.call_args.kwargs["reference"], 9365)
            grant.assert_not_called()

    def test_milo_aftermath_keeps_predecessor_guard_and_rechecks_running_quest(self):
        from wakfu_server import owned_story_mechanics

        native, _, _, character, _ = self.fixture()
        profile = next(
            p
            for p in owned_story_npcs.profiles()
            if p["id"] == "nations-aftermath-1117-milo"
        )
        character.update(map_id=1117, level=45, x=-20, y=12, z=-4)
        actor = owned_story_npcs.actor_id(character["instance_id"], 2)
        row = dict(
            profile["npcs"][0],
            actor_id=actor,
            map_id=1117,
            instance_id=character["instance_id"],
        )
        state = dict(running=[3014], completed=[], active=[3014], objectives=[6348])
        story = {"id": profile["controller_id"]}
        store = Store()
        with (
            patch.object(store, "character", return_value=character),
            patch.object(
                owned_story_npcs,
                "_locked",
                return_value=(character, profile, row, state),
            ),
            patch.object(owned_story_npcs.npc_dialogue, "catalog", return_value=native),
            patch.object(
                owned_story_npcs.owned_story_controller,
                "_scope",
                return_value=(story, {"ullu-scene-complete"}),
            ),
            patch.object(owned_story_mechanics, "executor"),
            patch.object(
                owned_story_npcs.owned_story_controller,
                "_settle",
                return_value={"packets": []},
            ) as settle,
        ):
            with self.assertRaises(ValueError):
                owned_story_npcs.begin(store, 7, 1, character, actor, 807)
            state["completed"].append(3013)
            session, _ = owned_story_npcs.begin(store, 7, 1, character, actor, 807)
            self.assertEqual(session.node_id, 3774)
            choice = struct.pack(">ii", 3774, 9442)
            state["running"].clear()
            denied = owned_story_npcs.choose(store, 7, 1, character, session, choice)
            self.assertFalse(denied["story_confirmed"])
            settle.assert_not_called()
            state["running"].append(3014)
            session, _ = owned_story_npcs.begin(store, 7, 1, character, actor, 807)
            owned_story_npcs.choose(store, 7, 1, character, session, choice)
            settle.assert_called_once()
            self.assertEqual(settle.call_args.kwargs["reference"], 9442)

    def test_native_default_greeting_remains_after_story_and_active_flags_survive(self):
        native, profile, row, character, state = self.fixture()
        state.update(
            running=[], completed=[2537, 2538, 2543], active=[2537, 2538, 2543]
        )
        self.assertTrue(
            owned_story_npcs._criterion(
                Store(), character, state, "IsAchievementActive(2538)"
            )
        )
        with (
            patch.object(
                owned_story_npcs,
                "_locked",
                return_value=(character, profile, row, state),
            ),
            patch.object(owned_story_npcs.npc_dialogue, "catalog", return_value=native),
        ):
            session, _ = owned_story_npcs.begin(
                Store(), 7, 1, character, row["actor_id"], 673
            )
            self.assertEqual(session.node_id, 3080)

    def test_alternate_native_predecessor_cannot_bypass_bound_path(self):
        native, profile, row, _, _ = self.fixture()
        row = deepcopy(row)
        next(e for e in row["graph"] if e[:2] == [3106, 7736])[2] = 3111
        with self.assertRaises(ValueError):
            owned_story_npcs._dialogue_contract(profile, row, native)

    def test_private_scene_choice_requires_exact_native_map_and_running_quest(self):
        native, _, _, character, state = self.fixture()
        profile = dict(map_id=536, quest_id=1237)
        row = dict(
            dialogue_root=2060,
            binding_node_id=2061,
            choice_id=4774,
            controller_choice_reference=4774,
            native_map_guard=True,
            graph=[[2060, 4773, 2061], [2061, 4774, 0], [2061, 4777, 0]],
        )
        graph, roots, terminal, guard = owned_story_npcs._dialogue_contract(
            profile, row, native
        )
        self.assertEqual((roots, terminal), ([2060], 2061))
        self.assertEqual(graph[2060, 4773], 2061)
        character["map_id"] = 536
        state["running"] = [1237]
        with self.subTest("owner presently eligible"):
            self.assertTrue(
                owned_story_npcs._criterion(Store(), character, state, guard)
            )
        with self.subTest("finished quest"):
            self.assertFalse(
                owned_story_npcs._criterion(
                    Store(), character, dict(state, running=[]), guard
                )
            )
        with self.subTest("same NPC elsewhere"):
            self.assertFalse(
                owned_story_npcs._criterion(
                    Store(), dict(character, map_id=507), state, guard
                )
            )
        with self.assertRaisesRegex(ValueError, "native map guard"):
            owned_story_npcs._dialogue_contract(dict(profile, map_id=507), row, native)

    def test_initial_bootstrap_can_render_before_world_ready_without_unlocking_talk(
        self,
    ):
        native, profile, row, character, state = self.fixture()
        opcode, body = owned_story_npcs.npc_world.spawn(
            row, native, enabled_actions=row["action_ids"]
        )
        self.assertEqual(opcode, 12608)
        self.assertIn(struct.pack(">q", row["actor_id"]), body)

        class Database:
            def execute(self, *args):
                return self

            def fetchone(self):
                return {"context_policy_version": 1}

        with (
            patch.object(owned_story_npcs, "profiles", return_value=(profile,)),
            patch.object(
                owned_story_npcs.owned_story_controller,
                "recognizes_instance",
                return_value=True,
            ),
            patch.object(
                owned_story_npcs.owned_story_controller,
                "_scope",
                return_value=({"id": profile["controller_id"]}, set()),
            ),
            patch.object(
                owned_story_npcs.owned_story_refresh, "pending", return_value=None
            ),
            patch.object(owned_story_npcs.storage, "load_locked", return_value=state),
        ):
            self.assertEqual(
                len(
                    owned_story_npcs._rows(
                        Database(), Store(), character, rendering=True
                    )
                ),
                1,
            )
            self.assertEqual(owned_story_npcs._rows(Database(), Store(), character), [])
