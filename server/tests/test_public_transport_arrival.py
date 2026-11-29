"""Preserve native facing semantics during committed public travel."""

from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from wakfu_server.application.session_travel import TravelSessionMixin


class PublicTransportArrivalTest(unittest.TestCase):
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
