"""Routing stays bound to the actor whose SDK was selected."""
import unittest
from threading import RLock
from types import SimpleNamespace
from unittest.mock import patch

from wakfu_server.wakia_bridge.wakfu_ai.bridge import (
    backend_selection,
    world_background,
    world_entry,
    world_host,
)


class RoutingTurnFenceTests(unittest.TestCase):
    def runtime(self, actor_id, turn, *, ack=None):
        fight = SimpleNamespace(
            id=9, phase="active", current=SimpleNamespace(id=actor_id), turn_id=turn
        )
        return SimpleNamespace(fight=fight, awaiting_ack=ack, pending=[])

    def check_refresh_changed_actor(self):
        old = self.runtime(-1, 1)
        new = self.runtime(-2, 2)
        shared = SimpleNamespace(runtime=old, lock=RLock())
        registry = SimpleNamespace(lookup=lambda _: shared)
        adapter = SimpleNamespace(registry=registry)
        calls = []

        def refresh():
            calls.append(None)
            if len(calls) == 2:
                shared.runtime = new

        context = {
            "globals": {
                "combat_session": object(),
                "COMBAT_SESSIONS": adapter,
                "refresh_shared_combat": refresh,
            },
            "scopes": [],
        }
        with patch.object(
            world_entry, "effective_server_controlled", return_value=True
        ), patch.object(
            backend_selection, "pin_backend", return_value={"backend": "jondo"}
        ), patch.object(
            world_host, "effective_server_controlled", return_value=True
        ), patch.object(
            world_background, "effective_server_controlled", return_value=True
        ):
            self.assertEqual(
                list(world_entry.run_npc_turn(old, world_context=context)), []
            )
        self.assertEqual(len(calls), 2)

    def test_jondo_rejects_changed_actor_after_refresh(self):
        self.check_refresh_changed_actor()

    def check_changed_actor_under_schedule_lock(self, module):
        runtime = self.runtime(-2, 2)
        shared = SimpleNamespace(runtime=runtime, fight=runtime.fight, lock=RLock())
        adapter = SimpleNamespace(registry=SimpleNamespace(_member=lambda *_: None))
        with patch.object(module, "effective_server_controlled", return_value=True):
            result = module.schedule(
                shared,
                adapter,
                object(),
                None,
                None,
                None,
                None,
                None,
                expected_turn=(-1, 1),
            )
            self.assertEqual(result, "stale")

    def test_wakia_rejects_changed_actor_under_schedule_lock(self):
        self.check_changed_actor_under_schedule_lock(world_background)

    def test_foreground_coordinator_receives_selected_turn(self):
        from wakfu_server.wakia_bridge.wakfu_ai.bridge import world_shared

        runtime = self.runtime(-1, 1)
        with patch.object(
            world_entry, "effective_server_controlled", return_value=True
        ), patch.object(
            backend_selection, "pin_backend", return_value={"backend": "jondo"}
        ), patch.object(
            world_shared, "run_shared_turn", return_value=iter(())
        ) as run:
            self.assertEqual(
                list(
                    world_entry.run_npc_turn(
                        runtime,
                        shared_adapter=object(),
                        session=object(),
                        _expected_turn=(-1, 1),
                    )
                ),
                [],
            )
        self.assertEqual(run.call_args.kwargs["expected_turn"], (-1, 1))

    def test_background_carries_only_the_native_entry_authority(self):
        from wakfu_server.combat_background_work import NATIVE_WORK
        from wakfu_server.wakia_bridge.wakfu_ai.native.native_commit_capability import (
            _WORLD_NATIVE_RUNNER,
        )

        runtime = self.runtime(-1, 1)
        shared = SimpleNamespace(
            runtime=runtime, fight=runtime.fight, lock=RLock(), sequence=13
        )
        registry = SimpleNamespace(lookup=lambda _: shared, _member=lambda *_: None)
        session = SimpleNamespace(account_id=1, generation="test", character_id=10)
        context = {
            "globals": {
                "combat_session": session,
                "COMBAT_SESSIONS": SimpleNamespace(registry=registry),
                "refresh_shared_combat": lambda: None,
                "connection": SimpleNamespace(),
                "STORE": object(),
                "character": {"id": 10},
                "TEST_MONSTERS_BY_ID": {},
                "record": lambda **_: None,
            },
            "scopes": [],
        }
        pending = []
        with patch.object(
            world_entry, "effective_server_controlled", return_value=True
        ), patch.object(
            backend_selection, "pin_backend", return_value={"backend": "jondo"}
        ), patch.object(
            world_host, "effective_server_controlled", return_value=True
        ), patch.object(
            world_host, "requires_automatic_npc_turn_end", return_value=False
        ), patch.object(
            world_background, "admission", return_value=None
        ), patch.object(
            world_background, "effective_server_controlled", return_value=True
        ), patch.object(
            NATIVE_WORK, "status", return_value=None
        ), patch.object(
            NATIVE_WORK, "submit", side_effect=lambda _, job: pending.append(job)
        ), patch.object(
            world_background, "run_shared_turn", return_value=iter(())
        ) as coordinated:
            self.assertEqual(
                list(world_entry.run_npc_turn(runtime, world_context=context)), []
            )
            self.assertEqual(
                list(world_host.execute(runtime, context, lambda *a, **k: ())), []
            )
            self.assertEqual(len(pending), 2)
            for job in pending:
                job()
        trusted, custom = [call.kwargs for call in coordinated.call_args_list]
        self.assertIs(trusted["native_runner_authority"], _WORLD_NATIVE_RUNNER)
        self.assertIsNone(custom["native_runner_authority"])
        for args in (trusted, custom):
            self.assertEqual(args["expected_turn"], (-1, 1))
            self.assertEqual(args["expected_sequence"], 13)

    def test_acknowledgement_blocks_pinned_turn(self):
        runtime = self.runtime(-1, 1, ack=object())
        context = {"globals": {"_wakia_expected_turn": (-1, 1)}, "scopes": []}
        with patch.object(
            world_host, "effective_server_controlled", return_value=True
        ), patch.object(
            world_host, "requires_automatic_npc_turn_end", return_value=False
        ):
            self.assertEqual(
                list(world_host.execute(runtime, context, lambda *a, **k: ())), []
            )

    def test_shared_runtime_removed_before_pin_is_ignored(self):
        runtime = self.runtime(-1, 1)
        shared = SimpleNamespace(runtime=runtime)

        class DropRuntimeOnLock:
            def __enter__(self):
                shared.runtime = None

            def __exit__(self, *_):
                return False

        shared.lock = DropRuntimeOnLock()
        adapter = SimpleNamespace(registry=SimpleNamespace(lookup=lambda _: shared))
        context = {
            "globals": {
                "combat_session": object(),
                "COMBAT_SESSIONS": adapter,
                "refresh_shared_combat": lambda: None,
            },
            "scopes": [],
        }
        with patch.object(
            world_entry, "effective_server_controlled", return_value=True
        ), patch.object(backend_selection, "pin_backend") as pin:
            self.assertEqual(
                list(world_entry.run_npc_turn(runtime, world_context=context)), []
            )
        pin.assert_not_called()


if __name__ == "__main__":
    unittest.main()
