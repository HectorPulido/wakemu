"""World-facing incantation and possession gate regressions."""

from contextlib import nullcontext
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wakfu_server import dungeon_gate_payment as payment
from wakfu_server import dungeon_keyed_gate as gates


def config(gate):
    return dict(
        version=gate.version,
        route=dict(
            key=f"native_dungeon_{gate.dungeon_id}", definition_id=gate.dungeon_id
        ),
        topology=dict(asset_map_id=gate.map_id),
    )


def owner(gate):
    return dict(
        id=1830,
        account_id=1746,
        map_id=gate.map_id,
        instance_id=123,
        **dict(zip("xyz", gate.approach)),
    )


def scene(gate):
    state = SimpleNamespace(
        account_id=1746,
        generation=17,
        character=owner(gate),
        loaded=True,
        connection=object(),
        service="world",
        environment_ticket=None,
        body=struct.pack(">qHH", gate.object_id, gate.action, 0),
    )
    runtime = Mock()
    runtime.is_dungeon_run.side_effect = lambda identity: identity == 123
    runtime.POSITIONS.account_barrier.return_value = nullcontext()
    return SimpleNamespace(
        state=state,
        runtime=runtime,
        environment_blocked=lambda: False,
        environment_actor_is_hero=lambda: False,
    )


class DungeonKeyedGateTests(unittest.TestCase):
    def test_native_cut_rejects_unpaid_crossings_and_restores_committed_party_path(
        self,
    ):
        for map_id, entries in gates.GATES.items():
            for gate in entries.values():
                with self.subTest(source=gate.object_id), patch.object(
                    payment, "opened"
                ) as opened:
                    db, character, cfg = object(), owner(gate), config(gate)
                    request = dict(
                        start_position=dict(zip("xyz", gate.approach)),
                        steps=[
                            dict(
                                zip(
                                    ("dx", "dy", "dz"),
                                    (
                                        p - a
                                        for p, a in zip(gate.position, gate.approach)
                                    ),
                                )
                            ),
                            dict(
                                dx=gate.position[0] - gate.approach[0],
                                dy=gate.position[1] - gate.approach[1],
                                dz=0,
                            ),
                        ],
                    )
                    opened.return_value = False
                    self.assertEqual(gates.packets(db, character, cfg), ())
                    with self.assertRaisesRegex(ValueError, "gate"):
                        gates.validate_movement(db, character, cfg, request)
                    opened.return_value = True
                    gates.validate_movement(db, character, cfg, request)
                    expected = tuple(
                        (
                            12344,
                            struct.pack(">qH", i, 19)
                            + bytes.fromhex("01020000000602000000000000000000000000"),
                        )
                        for i in entries
                    )
                    self.assertEqual(gates.packets(db, character, cfg), expected)
                    self.assertEqual(
                        gates.packets(db, dict(character, instance_id=0), cfg), ()
                    )
                    self.assertEqual(
                        gates.packets(db, character, dict(cfg, version=0)), ()
                    )

    def test_wa_wabbit_commits_before_releasing_only_its_scene_and_pays_privately(self):
        gate = gates.GATES[1399][34824]
        session = scene(gate)
        state, runtime = session.state, session.runtime
        # Clip wabbitwa at 190.74 seconds.
        self.assertEqual(state.body, bytes.fromhex("000000000000880800000000"))
        with patch.object(payment, "settle") as settle:
            state.character["instance_id"] = 0
            self.assertFalse(gates.handle(session, gate.object_id))
            state.character["instance_id"] = 123
            state.character["y"] = -84
            with self.assertRaises(ValueError):
                gates.handle(session, gate.object_id)
            state.character["y"] = -85
            state.body = struct.pack(">qHH", gate.object_id, 0, 1)
            with self.assertRaises(ValueError):
                gates.handle(session, gate.object_id)
            state.body = struct.pack(">qHH", gate.object_id, 0, 0)
            session.environment_actor_is_hero = lambda: True
            with self.assertRaises(ValueError):
                gates.handle(session, gate.object_id)
            settle.assert_not_called()
            session.environment_actor_is_hero = lambda: False
            settle.side_effect = ValueError("No incantation")
            with self.assertRaises(ValueError):
                gates.handle(session, gate.object_id)
            runtime.WORLD.emit_location.assert_not_called()
            settle.side_effect = None
            debit = [(12470, struct.pack(">qh", 200, -1))]
            saved = dict(state.character, inventory=[])
            settle.return_value = (saved, debit)
            before = state.character
            self.assertTrue(gates.handle(session, gate.object_id))
            settle.assert_called_with(runtime.STORE, before, gate, generation=17)
            self.assertIs(state.character, saved)
            runtime.WORLD.emit_location.assert_called_once_with(
                1399, 123, *gates._release(gate)
            )
            runtime.send_batch.assert_called_once_with(
                state.connection, state.service, debit
            )

    def test_twin_cut_and_key_inspection_use_the_actual_native_action(self):
        with patch.object(payment, "settle") as settle:
            gate = gates.GATES[1092][33399]
            session = scene(gate)
            settle.return_value = (session.state.character, [])
            self.assertTrue(gates.handle(session, gate.object_id))
            self.assertEqual(settle.call_args.args[2].object_id, 33399)
            self.assertEqual(settle.call_args.args[2].receipt_id, 33398)
            self.assertEqual(
                [
                    struct.unpack_from(">q", c.args[3])[0]
                    for c in session.runtime.WORLD.emit_location.call_args_list
                ],
                [33398, 33399],
            )
            settle.reset_mock()
            gate = gates.GATES[1332][33179]
            session = scene(gate)
            session.state.body = struct.pack(">qHH", gate.object_id, 0, 0)
            self.assertTrue(gates.handle(session, gate.object_id))
            settle.assert_not_called()
            session.runtime.WORLD.emit_location.assert_not_called()
            self.assertEqual(session.runtime.send.call_args.args[2], 349)
            session.state.body = struct.pack(">qHH", gate.object_id, 1, 0)
            settle.return_value = (session.state.character, [])
            self.assertTrue(gates.handle(session, gate.object_id))
            self.assertFalse(settle.call_args.args[2].consume)
            session.runtime.send_batch.assert_not_called()
            session.runtime.WORLD.emit_location.assert_called_once_with(
                1332, 123, *gates._release(gate)
            )
