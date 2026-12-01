"""Prayer settlement gates the native edge and preserves daily reward clocks."""

from datetime import datetime, timezone
import struct
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch

from wakfu_server import npc_dialogue, npc_world
from wakfu_server.achievements import local_almanax_prayer as prayer

ANCHOR = 1346457600000
DAY_MS = 86400000
OWNER, ACCOUNT, ACTOR = 11, 21, prayer.ACTOR
NODES = {
    1889: dict(
        id=1889,
        criteria="",
        native_cmT="",
        choices=[
            dict(
                id=6129,
                type=10,
                criteria="",
                native_cmW=False,
            )
        ],
    )
}
ALTAR = dict(prayer.PLACEMENT)
CHARACTER = dict(
    id=OWNER,
    account_id=ACCOUNT,
    level=10,
    hp=1,
    map_id=749,
    instance_id=0,
    x=4,
    y=4,
    z=0,
)
DEFINITIONS = {
    5259: dict(
        d=5259,
        cjT=ANCHOR,
        cjU=86400,
        aqb=False,
        cjJ=[dict(d=10934, ckf=[])],
        cjK=[
            dict(d=9915, aeV=5, ckk=False, ckl=[14168, 1]),
            dict(d=9916, aeV=6, ckk=False, ckl=[10000]),
        ],
    ),
    4249: dict(
        d=4249,
        cjJ=[dict(d=8764, ckf=[dict(ckn=[695])])],
        cjK=[
            dict(d=7975, aeV=5, ckk=False, ckl=[23958, 1, 4]),
        ],
    ),
}


def session():
    value = npc_dialogue.DialogueSession(NODES, {(1889, 6129): 0})
    value.open(1889, ACTOR, lambda actor, node: (actor, node) == (ACTOR, 1889))
    value.almanax_action_id = 230
    return value


class LocalAlmanaxPrayerTests(TestCase):
    def test_unpublished_altar_is_dormant_and_published_action_binds_real_reply(self):
        app = SimpleNamespace(
            runtime=MagicMock(),
            environment_blocked=lambda: False,
            publish_settled_quest_packets=MagicMock(),
            state=SimpleNamespace(
                opcode=13222,
                body=struct.pack(">qq", ACTOR, 230),
                character=CHARACTER,
                npc_dialogue_session=None,
                account_id=ACCOUNT,
                generation="selected lease",
                loaded=True,
                fight=None,
                spectator_session=None,
                bag_session=None,
                environment_ticket=None,
            ),
        )
        store = app.runtime.STORE
        store.character.return_value = CHARACTER
        native = dict(
            nodes=list(NODES.values()),
            speakers=[dict(ref=2028, actions=[dict(id=230, type=4, criteria="")])],
        )
        with patch.object(prayer, "_placement", return_value=None):
            self.assertFalse(prayer.handle(app))
        self.assertIsNone(app.state.npc_dialogue_session)
        self.assertFalse(store.lock_character.called)
        with (
            patch.object(prayer, "_placement", return_value=ALTAR),
            patch.object(npc_world, "catalog", return_value=native),
            patch("wakfu_server.simple_item_actions._idle"),
        ):
            self.assertTrue(prayer.handle(app))
        self.assertTrue(prayer.qualified_placement(ALTAR))
        self.assertFalse(prayer.qualified_placement(ALTAR | {"x": 4}))
        opened = app.state.npc_dialogue_session
        self.assertEqual(
            (opened.speaker_id, opened.node_id, opened.almanax_action_id),
            (ACTOR, 1889, 230),
        )
        self.assertEqual(
            app.publish_settled_quest_packets.call_args.args[0],
            [
                (
                    npc_dialogue.OPEN_RESPONSE,
                    struct.pack(">ibq", 1889, npc_dialogue.NPC_SPEAKER, ACTOR),
                ),
            ],
        )
        app.state.opcode, app.state.body = 12058, struct.pack(">ii", 1889, 6129)

        def settle(
            _db,
            _store,
            account,
            generation,
            owner,
            active,
            *,
            action_id,
            node_id,
            choice_id,
        ):
            self.assertEqual(
                (account, generation, owner), (ACCOUNT, "selected lease", OWNER)
            )
            self.assertIs(active, opened)
            prayer._verify_edge(active, action_id, node_id, choice_id)
            return [active.choose(node_id, choice_id)]

        with patch.object(prayer, "settle", side_effect=settle):
            self.assertTrue(prayer.handle(app))
            self.assertIsNone(app.state.npc_dialogue_session)
            self.assertFalse(prayer.handle(app))

    def test_requires_active_native_choice_and_nearby_eligible_owner(self):
        for action, node, choice in (
            (26910, 1889, 6129),
            (230, 10934, 6129),
            (230, 1889, 2543),
        ):
            with self.subTest(action=action, node=node, choice=choice):
                with self.assertRaisesRegex(ValueError, "offered Almanax prayer"):
                    prayer._verify_edge(session(), action, node, choice)
        opened = session()
        prayer._verify_edge(opened, 230, 1889, 6129)
        opened.close()
        with self.assertRaisesRegex(ValueError, "offered Almanax prayer"):
            prayer._verify_edge(opened, 230, 1889, 6129)
        prayer._verify_altar(CHARACTER, ALTAR, ACTOR)
        for invalid in (
            {"level": 9},
            {"hp": 0},
            {"map_id": 527},
            {"instance_id": 1},
            {"x": 8},
        ):
            with (
                self.subTest(invalid=invalid),
                self.assertRaisesRegex(ValueError, "eligible owner"),
            ):
                prayer._verify_altar(CHARACTER | invalid, ALTAR, ACTOR)

    def test_same_cycle_replay_next_cycle_and_once_milestone(self):
        state = dict(
            variables={"695": 49, "7": 9},
            objectives=[42],
            running=[],
            completed=[],
            tracking=[],
            recent=[],
            completion_dates={},
        )
        db, store = MagicMock(), MagicMock()
        db.execute.return_value.fetchone.return_value = ALTAR
        db.execute.return_value.rowcount = 1
        store.character.return_value = CHARACTER
        store.now.side_effect = [
            datetime.fromtimestamp(value / 1000, timezone.utc)
            for value in (
                ANCHOR + 4 * DAY_MS + 5000,
                ANCHOR + 4 * DAY_MS + 7000,
                ANCHOR + 5 * DAY_MS,
            )
        ]
        previous = dict(cycle_index=4, completed_at_ms=ANCHOR + 4 * DAY_MS + 5000)
        with (
            patch.object(prayer, "_definitions", return_value=DEFINITIONS),
            patch.object(prayer, "_last", side_effect=[None, previous, previous]),
            patch.object(prayer, "drain_rewards", return_value=[]),
            patch.object(prayer.storage, "load_locked", side_effect=lambda *_: state),
            patch.object(
                prayer.storage,
                "store",
                side_effect=lambda _db, _owner, after: state.update(after),
            ),
            patch.object(prayer.storage, "record_event", return_value=True) as record,
            patch.object(prayer.storage, "claim_reward", return_value=True) as reward,
        ):

            def pray():
                active = session()
                packets = prayer.settle(
                    db,
                    store,
                    ACCOUNT,
                    "fresh lease",
                    OWNER,
                    active,
                    action_id=230,
                    node_id=1889,
                    choice_id=6129,
                )
                self.assertIsNone(active.node_id)
                self.assertEqual(packets[-1][0], npc_dialogue.NODE_RESPONSE)
                return packets

            pray()
            self.assertEqual(state["variables"], {"695": 50, "7": 9})
            self.assertEqual(state["completed"], [4249, 5259])
            self.assertEqual(state["objectives"], [42, 8764, 10934])
            self.assertEqual(len(pray()), 1)
            self.assertEqual(state["variables"]["695"], 50)
            self.assertEqual(record.call_count, 1)
            self.assertEqual(reward.call_count, 3)
            rollover = pray()
            self.assertIn(13205, [opcode for opcode, _ in rollover])
            self.assertEqual(state["variables"]["695"], 51)
            self.assertEqual(state["completed"], [4249, 5259])
            self.assertEqual(
                [call.args[2] for call in record.call_args_list],
                [
                    "local-almanax-prayer:4",
                    "local-almanax-prayer:5",
                ],
            )
            self.assertEqual(
                [call.args[2:5] for call in reward.call_args_list],
                [
                    (5259, "cycle:4", 9915),
                    (5259, "cycle:4", 9916),
                    (4249, "once", 7975),
                    (5259, "cycle:5", 9915),
                    (5259, "cycle:5", 9916),
                ],
            )
            self.assertEqual(store.lock_character.call_count, 3)
