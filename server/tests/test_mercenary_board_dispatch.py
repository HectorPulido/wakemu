"""Native board selection and rejection preserve the authenticated session."""

from contextlib import contextmanager, nullcontext
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace
import struct
import unittest
from unittest.mock import Mock, patch

from wakfu_server.application import mercenary_board_dispatch
from wakfu_server.application.dispatch_result import DispatchResult


def national_contracts(*, duplicate=False, required=(4250, 4268, 4276, 4257)):
    """Exercise two actions from descriptor 1366 without publishing a contract."""
    from wakfu_server import mercenary_boards as boards
    from wakfu_server.achievements import mercenary_board_authoring

    source = json.loads(boards.SOURCE.read_text())
    low = next(
        b
        for b in source["boards"]
        if b["source"]["id"] == 30097 and b["category"] == 706
    )
    definition = next(d for d in source["definitions"] if d["d"] == 4268)
    effect = dict(
        low["native_effect"],
        action_reference=3131,
        parameters=["712"],
        criterion="GetRealLevel() >= 156"
        + "".join(f"\r\nand IsAchievementComplete({q})" for q in required),
    )
    action = dict(low["native_action"], native_id=1710, wire_action=2, effects=[effect])
    high = dict(low["native_group"], id=1668, clx=375, actions=[action])
    first = dict(
        object_id=30097,
        wire_action=0,
        native_category=706,
        playable_quests=[4268],
        interaction_anchor=low["interaction_anchor"],
        anchor_evidence=low["anchor_evidence"],
    )
    second = dict(first, wire_action=2, native_category=712, playable_quests=[4265])
    anchor, other = (58, -13, 1), (59, -13, 1)
    return mercenary_board_authoring.compile_contracts(
        [low["source"]],
        [dict(descriptor_id=1366, groups=[low["native_group"], high])],
        {4268: definition, 4265: dict(definition, d=4265, cjG=712, cjP=156, cjJ=[])},
        dict(
            schema=source["schema"],
            boards=[first, second] + ([second] if duplicate else []),
        ),
        floor_proofs={
            1134: dict(
                cells=[anchor, other],
                edges=[(anchor, other), (other, anchor)],
                sha256=low["geometry_sha256"],
            )
        },
    )


class MercenaryBoardDispatchTests(unittest.TestCase):
    def session(self):
        state = SimpleNamespace(
            opcode=12864,
            body=struct.pack(">iqB", 2140, -1, 1),
            account_id=314,
            generation="owned-generation",
            character={"id": 388},
            connection=object(),
            service="world",
            environment_ticket=None,
        )
        runtime = SimpleNamespace(
            POSITIONS=SimpleNamespace(account_barrier=lambda _: nullcontext()),
            STORE=object(),
            flush_positions=Mock(),
            record=Mock(),
            send=Mock(),
        )
        return SimpleNamespace(
            state=state,
            runtime=runtime,
            environment_blocked=lambda: False,
            publish_settled_quest_packets=Mock(),
        )

    @contextmanager
    def board_session(self, map_id, x, y, *, document=None):
        from wakfu_server import mercenary_boards as boards

        session = self.session()
        state = session.state
        state.character.update(map_id=map_id, instance_id=0, x=x, y=y, z=0, level=6)
        state.movement_state = object()
        start = datetime(2026, 12, 17, tzinfo=timezone.utc)
        store = session.runtime.STORE = Mock()
        store.connection.side_effect = lambda: nullcontext(object())
        store.character.return_value = state.character
        ledger = dict(
            running=[],
            completed=[],
            tracking=[],
            variables={},
            recent=[],
            objectives=[],
            completion_dates={},
        )
        publication = (document or json.loads(boards.SOURCE.read_text()), "published")
        criteria = (
            patch.object(boards.dungeon_criteria, "evaluate", return_value=True)
            if document is None
            else nullcontext()
        )

        def request(seconds, opcode, body):
            store.now.return_value = start + timedelta(seconds=seconds)
            clock.return_value = seconds
            state.opcode, state.body = opcode, body
            self.assertIs(
                mercenary_board_dispatch.dispatch(session), DispatchResult.CONTINUE
            )

        with (
            patch.object(mercenary_board_dispatch, "time") as time,
            patch.object(boards, "_publication", return_value=publication),
            patch("wakfu_server.paid_containers._leased_owner"),
            patch("wakfu_server.environment_interactions._guard"),
            patch.object(boards, "_position") as position,
            criteria,
            patch.object(
                boards.storage, "load_locked", side_effect=lambda *_: ledger.copy()
            ),
            patch.object(
                boards.storage,
                "store",
                side_effect=lambda db, cid, new: ledger.update(new),
            ),
            patch.object(boards.storage, "record_event", return_value=True) as receipt,
        ):
            clock = time.monotonic
            yield session, request, ledger, position, receipt, clock

    def test_cania_boards_admit_the_exact_lower_plaza_and_keep_upper_promenade(self):
        from wakfu_server import mercenary_boards as boards

        published = json.loads(boards.SOURCE.read_text())["boards"]
        for uid, x in ((31080, 2), (31081, 4)):
            entries = [row for row in published if row["source"]["id"] == uid]
            self.assertTrue(entries)
            plaza = dict(map_id=1136, instance_id=0, x=x, y=54, z=-67)
            for board in entries:
                with self.subTest(board=uid, category=board["category"]):
                    self.assertTrue(boards._nearby(plaza, board))
                    self.assertTrue(boards._nearby(dict(plaza, y=52, z=-50), board))
                    self.assertTrue(boards._nearby(dict(plaza, y=48, z=-49), board))
                    for changes in (
                        dict(z=-66),
                        dict(instance_id=9),
                        dict(map_id=1135),
                        dict(x=x + 1),
                        dict(y=61),
                        dict(y=47, z=-50),
                    ):
                        self.assertFalse(
                            boards._nearby(dict(plaza, **changes), board), changes
                        )

    def test_national_actions_preserve_prior_publication_and_reject_reduced_gate(self):
        from psycopg.pq import TransactionStatus
        from wakfu_server import mercenary_boards as boards

        with self.assertRaisesRegex(ValueError, "Duplicate"):
            national_contracts(duplicate=True)
        with self.assertRaisesRegex(ValueError, "board category"):
            national_contracts(required=(4250, 4268, 4276))
        document = national_contracts()
        db = Mock()
        db.info.transaction_status = TransactionStatus.INTRANS
        prior = dict(
            document,
            boards=document["boards"][:1],
            definitions=document["definitions"][:1],
        )
        db.execute.return_value.fetchone.return_value = {"value": prior}
        with patch.object(boards, "SOURCE") as source:
            source.read_bytes.return_value = json.dumps(document).encode()
            self.assertEqual(boards.install(db, document)["boards"], 2)
            missing = dict(document, boards=document["boards"][1:])
            source.read_bytes.return_value = json.dumps(missing).encode()
            with self.assertRaisesRegex(ValueError, "replace an existing board"):
                boards.install(db, missing)

    def test_national_action_binds_early_selection_and_rechecks_all_completions(self):
        with self.board_session(
            1134, 58, -13, document=national_contracts()
        ) as fixture:
            session, request, ledger, _, receipt, _ = fixture
            state = session.state
            state.character.update(level=156, z=1)
            required = [4250, 4268, 4276, 4257]
            low = struct.pack(">qHH", 30097, 0, 0)
            high = struct.pack(">qHH", 30097, 2, 0)
            choose = struct.pack(">iqB", 4265, -1, 1)
            for missing in required:
                ledger["completed"] = [q for q in required if q != missing]
                request(1, 12870, high)
                self.assertIsNone(state.mercenary_board_offer)
            ledger["completed"] = required
            state.character["level"] = 155
            request(2, 12870, high)
            self.assertIsNone(state.mercenary_board_offer)
            state.character["level"] = 156
            state.mercenary_board_walk = (3, state.movement_state)
            request(4, 12864, choose)
            self.assertEqual(
                state.pending_mercenary_selection.expected_board,
                (30097, 2, "published"),
            )
            request(5, 12870, low)
            self.assertEqual(state.mercenary_board_offer.wire_action, 0)
            request(6, 12870, high)
            self.assertEqual(state.mercenary_board_offer.offered, (4265,))
            ledger["completed"] = required[:-1]
            request(7, 12864, choose)
            receipt.assert_not_called()
            ledger["completed"] = required
            request(8, 12870, high)
            request(9, 12864, choose)
            self.assertEqual(ledger["running"], [4265])
            receipt.assert_called_once()
            self.assertEqual(receipt.call_args.args[-1]["category"], 712)

    def test_sewer_board_accepts_two_contracts_without_extending_the_offer(self):
        with self.board_session(546, -20, 14) as fixture:
            session, request, ledger, position, receipt, _ = fixture
            state = session.state
            # The sewerboard recording has a single ACTIVATE and two selections.
            request(0, 12870, struct.pack(">qHH", 24110, 0, 0))
            offer = state.mercenary_board_offer
            self.assertIsNotNone(offer)
            for seconds, quest in ((16, 2147), (34, 2149)):
                request(seconds, 12864, struct.pack(">iqB", quest, -1, 1))
                self.assertIs(state.mercenary_board_offer, offer)
                self.assertIn(
                    (13312, struct.pack(">qi", state.character["id"], quest)),
                    session.publish_settled_quest_packets.call_args.args[0],
                )
            self.assertEqual(ledger["running"], [2147, 2149])
            session.runtime.send.assert_not_called()
            self.assertEqual(position.call_count, 3)
            request(35, 12864, struct.pack(">iqB", 2147, -1, 1))
            self.assertEqual(receipt.call_count, 2)
            self.assertIsNone(state.mercenary_board_offer)
            session.runtime.send.assert_called_once()

    def test_ground_contracts_append_one_private_hint_after_the_journal(self):
        for quest, sites in (
            (3280, "(37, -94), (20, -131), (28, -179), (-26, -61)"),
            (3281, "(26, -163), (52, -93), (3, -14), (7, 26)"),
            (3282, "(-31, -59), (41, -98), (23, -132), (27, -178)"),
            (3283, "(26, -32), (15, -74)"),
            (3284, None),  # Dungeon
            (3317, "(8, 45)"),
            (3318, None),  # Different native view
            (3319, "(10, 1), (-2, 10), (-14, -3)"),
            (3320, "(-40, -50), (40, 22), (47, -32), (10, -49)"),
        ):
            board, location, z = (
                (27818, (1118, 0, -39), 0)
                if quest < 3300
                else (27820, (1119, 51, 29), 8)
            )
            with self.subTest(quest=quest), self.board_session(*location) as fixture:
                session, request, _, _, receipt, _ = fixture
                session.state.character.update(level=125, z=z)
                publish = session.publish_settled_quest_packets
                request(0, 12870, struct.pack(">qHH", board, 0, 0))
                publish.assert_called_once_with([])
                publish.reset_mock()
                choose = struct.pack(">iqB", quest, -1, 1)
                request(1, 12864, choose)
                packets = publish.call_args.args[0]
                self.assertIn(
                    (13312, struct.pack(">qi", session.state.character["id"], quest)),
                    packets,
                )
                hints = [p for p in packets if p[0] == 349]
                if sites is None:
                    self.assertEqual(hints, [])
                else:
                    self.assertEqual(hints, [packets[-1]])
                    text = hints[0][1][4:].decode()
                    self.assertIn(sites, text)
                    self.assertIn("center", text)
                    self.assertIn("stand still", text)
                    if quest == 3283:
                        self.assertIn("Mishell", text)
                        self.assertIn("3 seconds", text)
                        self.assertNotIn("(8, -29)", text)
                    else:
                        self.assertIn("6 seconds", text)
                session.runtime.send.assert_not_called()
                request(2, 12864, choose)
                publish.assert_called_once()
                receipt.assert_called_once()
                session.runtime.send.assert_called_once()

    def test_schnek_dungeon_hint_requires_the_exact_board_and_map(self):
        from dataclasses import replace
        from wakfu_server import mercenary_boards as boards

        with self.board_session(1119, 51, 29) as fixture:
            session, request, ledger, _, receipt, _ = fixture
            session.state.character.update(level=125, z=8)
            request(0, 12870, struct.pack(">qHH", 27820, 0, 0))
            offer = session.state.mercenary_board_offer
            self.assertIsNone(
                boards._ground_hint(replace(offer, board_id=27818), {"d": 3321})
            )
            self.assertIsNone(
                boards._ground_hint(replace(offer, map_id=1118), {"d": 3321})
            )
            publish = session.publish_settled_quest_packets
            publish.reset_mock()
            choose = struct.pack(">iqB", 3321, -1, 1)
            request(1, 12864, choose)
            self.assertEqual(ledger["running"], [3321])
            packets = publish.call_args.args[0]
            self.assertIn(
                (13312, struct.pack(">qi", session.state.character["id"], 3321)),
                packets[:-1],
            )
            self.assertEqual(
                [packet for packet in packets if packet[0] == 349], [packets[-1]]
            )
            text = packets[-1][1][4:].decode()
            self.assertIn("Stand at (4, -53) in Schnek Cave", text)
            self.assertIn("right edge of the tile at (4, -54)", text)
            self.assertIn("castle icon", text)
            session.runtime.send.assert_not_called()
            request(2, 12864, choose)
            publish.assert_called_once()
            receipt.assert_called_once()

    def test_lower_slope_hint_targets_only_the_faint_dungeon_entrance(self):
        from dataclasses import replace
        from wakfu_server import mercenary_boards as boards

        with self.board_session(1120, -69, -21) as fixture:
            session, request, _, _, receipt, _ = fixture
            session.state.character.update(level=125)
            request(0, 12870, struct.pack(">qHH", 27823, 0, 0))
            offer = session.state.mercenary_board_offer
            self.assertIsNone(
                boards._ground_hint(replace(offer, board_id=27822), {"d": 3322})
            )
            self.assertIsNone(
                boards._ground_hint(replace(offer, map_id=1119), {"d": 3322})
            )
            publish = session.publish_settled_quest_packets
            for second, quest in enumerate((3325, 3326, 3323, 3324, 3322), 1):
                publish.reset_mock()
                request(second, 12864, struct.pack(">iqB", quest, -1, 1))
                publish.assert_called_once()
                packets = publish.call_args.args[0]
                self.assertIn(
                    (13312, struct.pack(">qi", session.state.character["id"], quest)),
                    packets,
                )
                hints = [packet for packet in packets if packet[0] == 349]
                if quest != 3322:
                    self.assertEqual(hints, [])
                    continue
                self.assertEqual(hints, [packets[-1]])
                text = packets[-1][1][4:].decode()
                for clue in (
                    "(-77, -30)",
                    "Lower Slope",
                    "(-77, -31)",
                    "left",
                    "castle icon",
                ):
                    self.assertIn(clue, text)
                self.assertNotIn("seconds", text)
            self.assertEqual(receipt.call_count, 5)
            session.runtime.send.assert_not_called()

    def test_city_selection_waits_for_late_activate_and_allows_reading(self):
        with self.board_session(527, 17, 47) as fixture:
            session, request, ledger, position, receipt, _ = fixture
            state = session.state
            state.mercenary_board_walk = (52.101, state.movement_state)
            first = struct.pack(">iqB", 2135, -1, 1)
            request(63.392, 12864, first)
            pending = state.pending_mercenary_selection
            self.assertEqual(pending.expected_board[0], 23865)
            request(63.7, 12864, first)
            self.assertIs(state.pending_mercenary_selection, pending)
            receipt.assert_not_called()
            session.publish_settled_quest_packets.assert_not_called()
            request(64.307, 12870, struct.pack(">qHH", 23865, 0, 0))
            self.assertIsNone(state.pending_mercenary_selection)
            self.assertEqual(ledger["running"], [2135])
            self.assertEqual(receipt.call_count, 1)
            original = state.mercenary_board_offer
            request(130.088, 12864, struct.pack(">iqB", 2140, -1, 1))
            self.assertIs(state.mercenary_board_offer, original)
            self.assertEqual(ledger["running"], [2135, 2140])
            self.assertEqual(receipt.call_count, 2)
            self.assertEqual(position.call_count, 4)
            session.runtime.send.assert_not_called()

    def test_early_selection_requires_matching_board_owner_and_timely_activation(self):
        for case in (
            "late",
            "timeout",
            "wrong board",
            "new owner",
            "cancel",
            "ineligible",
        ):
            with self.subTest(case=case), self.board_session(527, 17, 47) as fixture:
                session, request, ledger, _, receipt, clock = fixture
                state = session.state
                state.mercenary_board_walk = (1, state.movement_state)
                request(10, 12864, struct.pack(">iqB", 2135, -1, 1))
                self.assertIsNotNone(state.pending_mercenary_selection)
                if case in ("timeout", "cancel"):
                    clock.return_value = 15 if case == "timeout" else 11
                    mercenary_board_dispatch.expire_pending(
                        session, cancel=case == "cancel"
                    )
                if case == "new owner":
                    state.generation = "replacement"
                if case == "ineligible":
                    ledger["completed"] = [2135]
                board = 24162 if case == "wrong board" else 23865
                request(
                    14 if case == "late" else 11,
                    12870,
                    struct.pack(">qHH", board, 0, 0),
                )
                self.assertIsNone(state.pending_mercenary_selection)
                self.assertEqual(ledger["running"], [])
                receipt.assert_not_called()
                session.runtime.send.assert_called_once()

    def test_unqualified_requests_get_immediate_feedback(self):
        for case in (
            "stale walk",
            "wrong scene",
            "far",
            "malformed",
            "completed",
            "foreign",
        ):
            with self.subTest(case=case), self.board_session(527, 17, 47) as fixture:
                session, request, ledger, _, receipt, _ = fixture
                state = session.state
                state.mercenary_board_walk = (
                    0 if case == "stale walk" else 29,
                    state.movement_state,
                )
                if case == "wrong scene":
                    state.character["instance_id"] = 99
                if case == "far":
                    state.character["x"] = 100
                if case == "completed":
                    ledger["completed"] = [2135]
                quest = 2147 if case == "foreign" else 2135
                body = struct.pack(">iqB", quest, -1, 1)
                request(30, 12864, body[:-1] if case == "malformed" else body)
                self.assertIsNone(state.pending_mercenary_selection)
                receipt.assert_not_called()
                session.runtime.send.assert_called_once()

    def test_duplicate_selection_sends_feedback_without_an_ambient_state_callback(self):
        session = self.session()
        state, runtime = session.state, session.runtime
        with patch(
            "wakfu_server.mercenary_boards.select",
            side_effect=ValueError("Mercenary selection was not offered to this owner"),
        ):
            result = mercenary_board_dispatch.dispatch(session)
        self.assertIs(result, DispatchResult.CONTINUE)
        runtime.send.assert_called_once()
        args = runtime.send.call_args.args
        self.assertEqual(args[:3], (state.connection, "world", 349))
        self.assertIn(b"Reopen the mercenary board", args[3])
        self.assertIsNone(state.mercenary_board_offer)
        session.publish_settled_quest_packets.assert_not_called()


if __name__ == "__main__":
    unittest.main()
