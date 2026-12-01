"""Check visibility-gated environment SQL through the World session entry point."""

from contextlib import contextmanager
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from wakfu_server.application.session_ecology import EcologySessionMixin


class StoreProbe:
    def __init__(self, rows=()):
        self.rows = rows
        self.calls = []

    @contextmanager
    def connection(self):
        yield self

    def execute(self, query, parameters):
        self.calls.append((query, parameters))
        return SimpleNamespace(fetchall=lambda: self.rows)

    def now(self):
        return 0


class EnvironmentSceneScaleTests(unittest.TestCase):
    def publish(self, store, nearby, *, account_id=7, character_id=71):
        from wakfu_server import world_static

        sent = []
        subject = SimpleNamespace(
            state=SimpleNamespace(
                loaded=True,
                character=dict(id=character_id, map_id=1384, instance_id=0, x=0, y=0),
                account_id=account_id,
                fight=None,
                combat_session=None,
                spectator_session=None,
                environment_scene_identity=None,
                environment_scene_states={},
                connection=object(),
                service="world",
            ),
            runtime=SimpleNamespace(
                STORE=store,
                world_static=world_static,
                send=lambda _peer, _service, *packet: sent.append(packet),
            ),
        )
        with patch("wakfu_server.world_scene_sync.chunk", return_value=(0, 0)), patch(
            "wakfu_server.world_scene_sync.nearby_object_ids", return_value=nearby
        ):
            EcologySessionMixin.publish_environment_scene(subject, force=True)
        return sent

    def test_empty_and_unmanaged_neighborhoods_use_at_most_one_read(self):
        store = StoreProbe()
        self.assertEqual(self.publish(store, set()), [])
        self.assertEqual(store.calls, [])
        for _ in range(32):
            self.assertEqual(self.publish(store, {3, 1}), [])
        self.assertEqual(len(store.calls), 32)
        self.assertTrue(all(params == (1384, [1, 3]) for _, params in store.calls))

    def test_visible_private_states_keep_owner_and_sanctuary_generator(self):
        store = StoreProbe([dict(kind="declared", objects=[10])])
        declared = (12344, struct.pack(">q", 10) + b"private")
        sanctuary = (12344, struct.pack(">q", 11) + b"gate")
        with patch(
            "wakfu_server.declared_treasure_rewards.snapshots", return_value=(declared,)
        ) as receipt, patch(
            "wakfu_server.misty_sanctuary_barriers.snapshots",
            return_value=iter([sanctuary]),
        ):
            self.assertEqual(
                self.publish(store, {10, 11}),
                [declared, sanctuary],
            )
        receipt.assert_called_once_with(
            store, 7, 1384, character_id=71, object_ids={10}
        )

    def test_seat_observer_sends_free_state_without_mutating_leases(self):
        from wakfu_server import environment_seats

        store = StoreProbe()
        with patch.object(
            environment_seats.world_static,
            "objects",
            return_value=[dict(id=10, type="Stool"), dict(id=11, type="Stool")],
        ):
            packets = environment_seats.snapshots(store, 1384, object_ids={10})
        self.assertEqual(packets, [environment_seats.occupancy(10, 0)])
        query, params = store.calls[0]
        self.assertTrue(query.startswith("SELECT"))
        self.assertIn("s.expires_at>%s", query)
        self.assertEqual(params, (0, 1384, [10]))
