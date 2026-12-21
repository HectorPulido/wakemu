"""World dispatch must preserve ownership and handle invalid routing safely."""
import unittest
from types import ModuleType, SimpleNamespace
from threading import RLock
from unittest.mock import patch
import sys

from wakfu_server.wakia_bridge.wakfu_ai.bridge import (
    backend_selection,
    world_entry,
    world_host,
)


class WakIADispatchSafetyTests(unittest.TestCase):
    def setUp(self):
        # Isolate the local import from the combat catalog and real TCP.
        name = world_entry.__package__ + ".jondo_entry"
        self.entry = ModuleType(name)
        self.entry.run_npc_turn = None
        self.enterContext(patch.dict(sys.modules, {name: self.entry}))

    def runtime(self):
        actor = SimpleNamespace(id=-1)
        fight = SimpleNamespace(id=7, phase="active", current=actor, turn_id=3)
        return SimpleNamespace(
            fight=fight,
            awaiting_ack=None,
            pending=[],
            end_server_turn=lambda actor_id, turn_id: [(actor_id, turn_id)],
        )

    def test_noncontrolled_actor_is_not_pinned(self):
        runtime = self.runtime()
        with patch.object(
            world_entry, "effective_server_controlled", return_value=False
        ), patch.object(backend_selection, "pin_backend") as pin, patch.object(
            world_host, "execute", return_value=iter(())
        ):
            self.assertEqual(
                list(
                    world_entry.run_npc_turn(
                        runtime, world_context={"globals": {}, "scopes": []}
                    )
                ),
                [],
            )
        pin.assert_not_called()

    def test_routing_error_reaches_turn_boundary_without_retry(self):
        runtime = self.runtime()

        def execute(runtime, context, runner, **_kwargs):
            yield from runner(runtime)

        with patch.object(
            world_entry, "effective_server_controlled", return_value=True
        ), patch.object(
            backend_selection, "pin_backend", side_effect=ValueError("bad config")
        ) as pin, patch.object(
            world_host, "execute", side_effect=execute
        ), patch(
            "wakfu_server.combat_automatic_npc_turn.requires_automatic_npc_turn_end",
            return_value=False,
        ):
            outcomes = list(
                world_entry.run_npc_turn(
                    runtime, world_context={"globals": {}, "scopes": []}
                )
            )
        self.assertEqual(pin.call_count, 1)
        self.assertEqual(outcomes[-1][0], [(-1, 3)])
        self.assertEqual(outcomes[-1][1]["reason"], "complete_native_bridge_rejected")
        self.assertEqual(outcomes[-1][1]["detail"], "bad config")

    def test_shared_routing_error_stays_in_selected_transaction(self):
        from wakfu_server.wakia_bridge.wakfu_ai.bridge import world_shared

        runtime = self.runtime()
        shared = SimpleNamespace(runtime=runtime, lock=RLock())
        adapter = SimpleNamespace(registry=SimpleNamespace(lookup=lambda _: shared))
        session = object()
        context = {
            "globals": {
                "combat_session": session,
                "COMBAT_SESSIONS": adapter,
                "refresh_shared_combat": lambda: None,
            },
            "scopes": [],
        }

        def execute(runtime, _context, runner, **_kwargs):
            yield from runner(runtime, shared_adapter=adapter, session=session)

        def coordinated(runtime, adapter, session, runner, **kwargs):
            yield from runner(runtime)

        with patch.object(
            world_entry, "effective_server_controlled", return_value=True
        ), patch.object(
            backend_selection,
            "pin_backend",
            side_effect=ValueError("bad config"),
        ) as pin, patch.object(
            self.entry, "run_npc_turn"
        ) as runner, patch.object(
            world_host, "execute", side_effect=execute
        ), patch.object(
            world_shared, "run_shared_turn", side_effect=coordinated
        ), patch(
            "wakfu_server.combat_automatic_npc_turn.requires_automatic_npc_turn_end",
            return_value=False,
        ):
            outcomes = list(world_entry.run_npc_turn(runtime, world_context=context))
        self.assertEqual(pin.call_count, 1)
        runner.assert_not_called()
        self.assertEqual(outcomes[-1][0], [(-1, 3)])
        self.assertEqual(outcomes[-1][1]["reason"], "complete_native_bridge_rejected")

    def test_unavailable_selected_runner_ends_the_pinned_turn_once(self):
        runtime = self.runtime()

        def execute(runtime, context, runner, **_kwargs):
            yield from runner(runtime)

        with patch.object(
            world_entry, "effective_server_controlled", return_value=True
        ), patch.object(
            backend_selection,
            "read_config",
            return_value={"version": 1, "backend": "jondo"},
        ) as read, patch.object(
            self.entry,
            "run_npc_turn",
            side_effect=OSError("planner unavailable"),
        ) as runner, patch.object(
            world_host, "execute", side_effect=execute
        ), patch(
            "wakfu_server.combat_automatic_npc_turn.requires_automatic_npc_turn_end",
            return_value=False,
        ):
            outcomes = list(
                world_entry.run_npc_turn(
                    runtime, world_context={"globals": {}, "scopes": []}
                )
            )
        read.assert_called_once()
        runner.assert_called_once()
        self.assertEqual([packets for packets, _ in outcomes if packets], [[(-1, 3)]])
        self.assertEqual(outcomes[-1][1]["reason"], "complete_native_bridge_rejected")
        self.assertEqual(outcomes[-1][1]["detail"], "planner unavailable")


if __name__ == "__main__":
    unittest.main()
