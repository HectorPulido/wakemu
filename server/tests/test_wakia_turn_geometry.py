"""Geometry acknowledgements belong to one peer and one live turn."""
import json
import math
import socket
import unittest
from unittest.mock import Mock, patch

from wakfu_server.wakia_bridge.wakfu_ai.bridge.jondo_facing import defensive_facing
from wakfu_server.wakia_bridge.wakfu_ai.bridge.jondo_geometry import (
    GeometryProjectionCache,
)
from wakfu_server.wakia_bridge.wakfu_ai.planning.turn_continuation import scope
from wakfu_server.wakia_bridge.wakfu_ai.transport import framed


class FramedTimingTests(unittest.TestCase):
    def test_fragmented_reply_records_phases_and_failure_clears_the_sample(self):
        client = framed.FramedClient("localhost", 8091)
        self.assertIsNone(client.last_timing)
        channel, server = socket.socketpair()
        with channel, server:
            # A local socket pair has no TCP options. Keep the real I/O and
            # force both the four-byte header and the JSON body to fragment.
            peer = Mock(wraps=channel)
            peer.setsockopt = Mock()
            peer.recv.side_effect = lambda size: channel.recv(min(size, 2))
            with patch.object(
                framed.socket, "create_connection", return_value=peer
            ) as connect:
                reply = framed.encode_frame(
                    dict(id=1, status=200, payload={"ok": True})
                )
                server.sendall(reply)
                self.assertEqual(
                    client.request("/jondo/decide", {}), (200, {"ok": True})
                )
                self.assertGreater(peer.recv.call_count, 3)
                self.assertEqual(
                    set(client.last_timing),
                    {
                        "lockMs",
                        "connectMs",
                        "encodeMs",
                        "sendMs",
                        "headerMs",
                        "bodyMs",
                        "decodeMs",
                    },
                )
                for value in client.last_timing.values():
                    self.assertIn(type(value), (int, float))
                    self.assertTrue(math.isfinite(value))
                    self.assertGreaterEqual(value, 0)
                # The second reply ends in the middle of the body.
                server.sendall(
                    framed.encode_frame(dict(id=2, status=200, payload={}))[:-1]
                )
                server.shutdown(socket.SHUT_WR)
                with self.assertRaises(ConnectionError):
                    client.request("/jondo/decide", {})
                self.assertIsNone(client.last_timing)
                connect.assert_called_once()
                self.assertEqual(peer.sendall.call_count, 2)
                peer.close.assert_called_once()


class TurnGeometryTests(unittest.TestCase):
    def setUp(self):
        self.client = framed.FramedClient("localhost", 8091)
        self.addCleanup(self.client.close)
        self.requests = []
        self.ack = True
        self.source = dict(
            fightInstanceId="test",
            fightId=3,
            turnId=4,
            actorId=5,
            catalogRevision="catalog",
            stateRevision=7,
        )
        self.actor = dict(id=5, cell=0, hp=15, hidden=False)
        self.board = dict(actors=[self.actor], portalEdges=[])
        self.payload = dict(board=self.board, source=self.source)
        self.cells = {(0, 0, 0), (0, 0, 1), (1, 0, 0)}
        self.cache = GeometryProjectionCache()
        self.geometry = self.cache.get(self.cells, (), catalog_revision="catalog")
        peer = Mock()
        peer.sendall.side_effect = lambda frame: self.requests.append(
            json.loads(frame[4:])
        )
        self.peer = peer
        for hook in (
            patch.object(framed.socket, "create_connection", return_value=peer),
            patch.object(framed, "read_frame", side_effect=self.reply),
        ):
            hook.start()
            self.addCleanup(hook.stop)

    def reply(self, *args, **kwargs):
        identity = self.requests[-1]["id"]
        body = {"geometryId": identity} if self.ack else {}
        return dict(id=identity, status=200, payload=body)

    def request(self):
        self.client.request("/jondo/decide", self.payload, geometry=self.geometry)
        return self.requests[-1]["payload"]["board"]

    def test_legacy_peer_and_reconnect_always_receive_full_geometry(self):
        self.ack = False
        self.assertIn("cells", self.request())
        self.assertIn("cells", self.request())
        self.ack = True
        self.assertIn("edges", self.request())
        self.assertFalse(self.client.last_geometry_reused)
        full_bytes = self.client.last_payload_bytes
        self.actor["hp"] = 6
        self.source["stateRevision"] += 1
        repeated = self.request()
        self.assertTrue(self.client.last_geometry_reused)
        self.assertLess(self.client.last_payload_bytes, full_bytes)
        self.assertEqual(repeated["geometryRef"], 3)
        self.assertEqual(repeated["actors"][0]["hp"], 6)
        self.assertNotIn("cells", repeated)
        self.assertNotIn("edges", repeated)
        self.client.close()
        self.assertIn("edges", self.request())
        self.assertEqual(self.client.tcp_opens, 2)

    def test_topology_turn_height_and_portals_cannot_use_stale_receipt(self):
        self.request()
        self.geometry = self.cache.get(
            self.cells, (((0, 0, 0), (1, 0, 0)),), catalog_revision="catalog"
        )
        self.assertEqual(self.request()["edges"], [[0, 2]])
        self.actor["cell"] = 1
        self.assertIn("cells", self.request())
        for key, value in (
            ("turnId", 8),
            ("catalogRevision", "new"),
            ("fightInstanceId", "other"),
            ("fightId", 9),
        ):
            self.source[key] = value
            self.assertIn("edges", self.request())
        self.board["portalEdges"] = [dict(fromCell=1, toCell=2)]
        with self.assertRaisesRegex(ValueError, "Ambiguous"):
            self.request()
        self.assertIsNone(self.client._peer)

    def test_failed_socket_forgets_reference_without_automatic_replay(self):
        self.request()
        self.peer.sendall.side_effect = ConnectionError("dropped")
        with self.assertRaises(ConnectionError):
            self.request()
        self.assertIsNone(self.client._geometry)
        self.assertEqual(self.client.tcp_opens, 1)

    def test_compact_facing_uses_current_actor_cells_and_checks_bounds(self):
        full = dict(self.payload, board=self.request())
        expected = defensive_facing(full)
        self.assertIsNotNone(expected)
        self.assertEqual(
            defensive_facing(self.payload, geometry=self.geometry), expected
        )
        self.actor["cell"] = -1
        self.assertIsNone(defensive_facing(self.payload, geometry=self.geometry))

    def test_channel_lifetime_spans_publications_and_ends_on_exception(self):
        with self.assertRaisesRegex(ValueError, "interrupted"):
            with scope(publication_required=True) as holder:
                holder.planner_channel = self.client
                self.request()
                holder.discard()
                self.assertEqual(self.request()["geometryRef"], 1)
                raise ValueError("interrupted")
        self.peer.close.assert_called_once()
        self.assertIsNone(self.client._geometry)
