"""Preserve native facing semantics during committed public travel."""

from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wakfu_server.application.session_travel import TravelSessionMixin


class PublicTransportArrivalTest(unittest.TestCase):
    def test_public_walk_on_ignores_only_one_exact_unreachable_landing_echo(self):
        from wakfu_server import mission_transport
        from wakfu_server.application import session_travel
        from wakfu_server.movement import Movement

        # Public 843, cpJ for 22489/1734. The client re-sent the same
        # request 1.37 s later when the source reappeared after loading.
        body = bytes.fromhex("00000000000057d9000006c60000000002")
        start = dict(x=72, y=-12, z=27)
        source = dict(start, id=1830, map_id=843, instance_id=0, direction=7)
        landing = dict(source, y=1, z=-13, direction=3)
        for case in ("echo", "return", "expired", "lease", "position", "body", "route"):
            with self.subTest(case=case), patch.object(
                mission_transport, "transition", return_value=(landing, ())
            ) as settle, patch.object(session_travel, "time") as clock:
                clock.monotonic.return_value = 299.83
                runtime = Mock(
                    Movement=Movement, DUNGEON_TRANSITION_OUTBOX_AVAILABLE=False
                )
                runtime.STORE.clock.return_value = 123.0
                runtime.transports.CATALOG = {"routes": []}
                runtime.owned_native_bootstrap.return_value = [
                    (13256, b""),
                    (13974, b""),
                ]
                runtime.is_dungeon_run.return_value = False
                session = TravelSessionMixin()
                session.runtime = runtime
                session.cancel_crafting = session.mark_static_sync_pending = Mock()
                state = session.state = SimpleNamespace(
                    account_id=311,
                    generation="lease",
                    connection=object(),
                    service="world",
                    character=source,
                    position=start,
                    movement_state=Movement(start),
                    opcode=12296,
                    body=body,
                    artifact_action_request=False,
                )
                session.handle_transport_travel()
                self.assertEqual(settle.call_count, 1)
                self.assertEqual(
                    settle.call_args.args[4]["destination"],
                    dict(map_id=843, instance_id=0, x=72, y=1, z=-13),
                )
                self.assertEqual(
                    [c.args[2] for c in runtime.send.call_args_list], [13256, 13974]
                )
                runtime.send.reset_mock()
                clock.monotonic.return_value = 301.05
                if case == "return":
                    state.movement_state.commit({(72, 1, -13), (72, -12, 27)})
                elif case == "expired":
                    clock.monotonic.return_value = 303.0
                elif case == "lease":
                    state.generation = "new"
                elif case == "position":
                    state.position["x"] += 1
                elif case == "body":
                    state.body = body[:-1] + b"\x01"
                elif case == "route":
                    state.movement_state = Movement(state.position)
                session.handle_transport_travel()
                if case == "return":
                    self.assertEqual(settle.call_count, 2)
                    self.assertEqual(
                        [c.args[2] for c in runtime.send.call_args_list], [13256, 13974]
                    )
                    continue
                if case == "echo":
                    runtime.send.assert_not_called()
                    self.assertEqual(runtime.join_world.call_count, 1)
                    session.handle_transport_travel()
                self.assertEqual(settle.call_count, 1)
                self.assertEqual(
                    [c.args[2] for c in runtime.send.call_args_list], [349, 13974]
                )

    def test_native_unset_direction_preserves_facing(self):
        source = dict(id=385, map_id=507, instance_id=0, x=17, y=-15, z=0, direction=7)
        saved = dict(source, map_id=533, x=0, y=0)
        for native_direction, boot_direction in ((-1, None), (3, 3)):
            with self.subTest(direction=native_direction):
                runtime = Mock()
                runtime.owned_native_bootstrap.return_value = ()
                session = Mock(
                    runtime=runtime,
                    state=SimpleNamespace(
                        character=source,
                        account_id=311,
                        generation="lease",
                        connection=object(),
                        service="world",
                    ),
                )
                route = dict(
                    direction=native_direction,
                    item_payment=dict(reference=16102, quantity=1),
                )
                TravelSessionMixin.publish_public_transport(
                    session, route, saved, generic_route=True
                )
                runtime.owned_native_bootstrap.assert_called_once_with(
                    saved, direction=boot_direction
                )
                session.publish_entry_inventory.assert_called_once_with(source)
                self.assertEqual(saved["direction"], 7)
