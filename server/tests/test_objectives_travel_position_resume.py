"""Committed travel retries only its position attachment after contention."""

from __future__ import annotations

import ast
from contextlib import nullcontext
from source_view import WorldSourcePath
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from psycopg.errors import LockNotAvailable
from wakfu_server import mission_transport
from wakfu_server.application.session_travel import TravelSessionMixin
from wakfu_server.custom_tasks import player_actions
from wakfu_server import objectives

ROOT = WorldSourcePath(__file__).resolve().parents[2]
SERVER_SOURCE = ROOT / "server" / "local_game_server.py"


class _DB:
    def __init__(self, events):
        self.events = events

    def execute(self, sql, params=()):
        self.events.append(("sql", " ".join(sql.split())[:40]))
        if "SELECT 1 FROM combat_fight_participants" in sql:
            return SimpleNamespace(fetchone=lambda: None)
        if "SELECT character_id FROM account_hero_slots" in sql:
            return SimpleNamespace(fetchall=lambda: [])
        if "SELECT id FROM accounts" in sql:
            return SimpleNamespace(fetchall=lambda: [])
        return SimpleNamespace(fetchone=lambda: (1,), fetchall=lambda: [])


class _Store:
    def __init__(self, events):
        self.events = events

    def connection(self):
        store = self

        class Connection:
            def __enter__(self):
                return _DB(store.events)

            def __exit__(self, *_args):
                return False

        return Connection()

    def lock_character(self, *_args, **_kwargs):
        self.events.append(("selected-lock",))

    def transition_map_in_transaction(
        self,
        db,
        account_id,
        generation,
        character_id,
        character,
        destination,
        *,
        companion_arrivals=None,
    ):
        self.events.append(("transition", destination))
        self.saved = dict(character, **destination)
        return self.saved

    def character(self, account_id, character_id, db):
        return self.saved


class _Positions:
    def __init__(self, events):
        self.events = events
        self.fail_once = True

    def account_barrier(self, _account_id):
        return nullcontext()

    def release(self, account_id, generation, character_id):
        self.events.append(("release", account_id, generation, character_id))

    def attach(self, account_id, generation, saved):
        self.events.append(("attach", account_id, generation, saved["id"]))
        if self.fail_once:
            self.fail_once = False
            raise LockNotAvailable("isolated position lock contention")


class _Travel(TravelSessionMixin):
    def __init__(self, events, character, positions):
        self.state = SimpleNamespace(
            character=character,
            account_id=6,
            generation=4,
            pending_travel_resume=None,
            bag_session=None,
            ranch_session=None,
            connection=object(),
            service=object(),
        )
        self.runtime = SimpleNamespace(
            STORE=_Store(events),
            POSITIONS=positions,
            WORLD=SimpleNamespace(leave=lambda *_args: events.append(("leave",))),
            Movement=lambda position: SimpleNamespace(position=position),
            flush_positions=lambda **_kwargs: None,
            owned_native_bootstrap=lambda _character: [(1, b"bootstrap")],
            record=lambda **row: events.append(("record", row["event"])),
            redact=str,
            send=lambda _connection, _service, opcode, packet: events.append(
                ("send", opcode, packet)
            ),
            join_world=lambda *_args, **_kwargs: events.append(("join",)),
            wire=SimpleNamespace(account_kamas_update=lambda _kamas: b"kamas"),
        )
        self.events = events

    def mark_static_sync_pending(self):
        self.events.append(("static-sync",))

    def cancel_crafting(self):
        self.events.append(("cancel-crafting",))

    def publish_settled_quest_packets(self, packets):
        self.events.append(("quests", packets))


class CommittedTravelResumeTests(unittest.TestCase):
    def test_committed_travel_retries_attach_without_recharging_or_retransitioning(
        self,
    ):
        events = []
        character = dict(id=78, map_id=1134, instance_id=0, x=1, y=2, z=0)
        destination = dict(map_id=1264, instance_id=0, x=4, y=5, z=0)
        action = dict(
            id=123,
            account_id=6,
            character_id=78,
            generation=4,
            action_key="travel.dungeon.47",
            target=dict(kind="travel", destination=destination, cost_kamas=500),
        )
        travel = _Travel(events, character, _Positions(events))

        def arrival(db, store, source, saved, *, companions):
            self.assertEqual((source["map_id"], saved["map_id"]), (1134, 1264))
            return [(12000, b"quest")]

        with (
            patch.object(player_actions, "lock_running"),
            patch.object(player_actions, "charge_travel", return_value=500) as charge,
            patch.object(player_actions, "finish", return_value=True) as finish,
            patch.object(
                objectives,
                "player_travel",
                SimpleNamespace(
                    resolve=Mock(
                        return_value={"target": destination, "cost_kamas": 500}
                    )
                ),
                create=True,
            ),
            patch.object(mission_transport, "departure_packets", return_value=[]),
            patch.object(
                mission_transport, "arrival_packets", side_effect=arrival
            ) as settle,
            patch(
                "wakfu_server.application.session_travel.time.monotonic",
                side_effect=iter(range(100, 120)),
            ),
        ):
            result = travel.execute_objectives_travel(action)
            self.assertTrue(result["success"])
            self.assertEqual(travel.state.character, dict(character, **destination))
            self.assertFalse(travel.committed_travel_holds_request(314))
            self.assertFalse(travel.committed_travel_holds_request(23354))
            self.assertTrue(travel.committed_travel_holds_request(77))
            settle.assert_called_once()
            self.assertEqual(events.count(("attach", 6, 4, 78)), 0)

            quests = ("quests", [(12000, b"quest")])
            self.assertNotIn(quests, events)
            travel.continue_committed_travel()
            self.assertEqual(events.count(("attach", 6, 4, 78)), 1)
            self.assertNotIn(quests, events)
            travel.continue_committed_travel()
            self.assertFalse(travel.continue_committed_travel())

        charge.assert_called_once()
        finish.assert_called_once()
        settle.assert_called_once()
        self.assertEqual(events.count(("transition", destination)), 1)
        self.assertEqual(events.count(("attach", 6, 4, 78)), 2)
        self.assertEqual(events.count(("join",)), 1)
        self.assertEqual(events.count(("leave",)), 1)
        self.assertEqual(events.count(quests), 1)
        self.assertGreater(events.index(quests), events.index(("join",)))
        self.assertGreater(
            events.index(quests), events.index(("send", 12753, b"kamas"))
        )

    def test_stale_selection_and_noncontention_errors_propagate_without_publish(self):
        events = []
        saved = {"id": 78, "map_id": 910}
        travel = _Travel(events, saved, _Positions(events))
        travel.queue_committed_travel_resume(
            saved, lambda: events.append(("published",)), "a-1"
        )
        travel.state.character = {"id": 79}
        with self.assertRaisesRegex(ValueError, "selection changed"):
            travel.continue_committed_travel()
        self.assertNotIn(("published",), events)

        events.clear()
        travel = _Travel(events, saved, _Positions(events))

        def fail_noncontention(*_args):
            raise RuntimeError("checkpoint failed")

        travel.runtime.POSITIONS.attach = fail_noncontention
        travel.queue_committed_travel_resume(
            saved, lambda: events.append(("published",)), "a-2"
        )
        with self.assertRaisesRegex(RuntimeError, "checkpoint failed"):
            travel.continue_committed_travel()
        self.assertNotIn(("published",), events)

    def test_source_guards_stop_objective_and_idle_work_while_travel_is_pending(self):
        tree = ast.parse(SERVER_SOURCE.read_text())
        session = next(
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name == "session"
        )
        nested = {
            node.name: node
            for node in session.body
            if isinstance(node, ast.FunctionDef)
        }
        poll = nested["poll_external_objectives"]
        pending_return = next(
            index
            for index, node in enumerate(poll.body)
            if isinstance(node, ast.If)
            and ast.unparse(node.test) == "pending_travel_resume is not None"
            and any(isinstance(child, ast.Return) for child in ast.walk(node))
        )
        drain = next(
            index
            for index, node in enumerate(poll.body)
            if isinstance(node, ast.Expr)
            and isinstance(node.value, ast.Call)
            and ast.unparse(node.value.func) == "drain_objectives_player_actions"
        )
        self.assertGreater(pending_return, drain)

        idle = nested["idle"]
        invalid_health_return = next(
            node
            for node in ast.walk(idle)
            if isinstance(node, ast.If)
            and ast.unparse(node.test) == "not session_health['valid']"
            and any(isinstance(child, ast.Return) for child in ast.walk(node))
        )
        continue_call = next(
            node
            for node in ast.walk(idle)
            if isinstance(node, ast.Call)
            and ast.unparse(node.func) == "continue_committed_travel"
        )
        self.assertGreater(continue_call.lineno, invalid_health_return.lineno)


if __name__ == "__main__":
    unittest.main()
