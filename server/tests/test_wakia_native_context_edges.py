"""Directed edges preserve the original native graph on the JSON wire."""
import json
import unittest

from wakfu_server.wakia_bridge.wakfu_ai.context.native_context import (
    NativeGraph,
    encode,
    encode_bytes,
)
from wakfu_server.wakia_bridge.wakfu_ai.native.native_deadline import bounded


class NativeContextEdgeTests(unittest.TestCase):
    def wire(self, value):
        expected = json.dumps(encode(value), separators=(",", ":"), allow_nan=False)
        actual = encode_bytes(value)
        self.assertEqual(actual, expected.encode())
        return actual

    def test_directed_edges_preserve_shared_and_equal_but_independent_cells(self):
        start = (-7, 3, 1)
        same_position = tuple(list(start))
        end = (12, -2, 9)
        edge = (start, end)
        values = [edge, edge, (end, start), (same_position, end), (start, start)]
        graph = NativeGraph(self.wire(values))
        refs = graph.root["items"]
        self.assertEqual(refs[0], refs[1])
        first, second = graph.resolve(refs[0])["items"]
        self.assertEqual(graph.resolve(refs[2])["items"], [second, first])
        independent, shared = graph.resolve(refs[3])["items"]
        self.assertNotEqual(first, independent)
        self.assertEqual(graph.plain(first), graph.plain(independent))
        self.assertEqual(second, shared)
        self.assertEqual(graph.resolve(refs[4])["items"], [first, first])

    def test_subclasses_and_mutable_cyclic_endpoints_keep_their_content(self):
        class Cell(tuple):
            pass

        class Edge(tuple):
            pass

        cell = Cell((3, 4, 5))
        cell.floor = "upper"
        endpoint = [6, 7, 8]
        edge = ((cell, endpoint), (9, 10, 11))
        endpoint.append(edge)
        values = [edge, (cell, (1, 2)), (endpoint, cell), Edge(edge)]
        before = self.wire(values)
        endpoint[2] = -1
        after = self.wire(values)
        self.assertNotEqual(before, after)
        cell.floor = "lower"
        self.assertNotEqual(after, self.wire(values))

    def test_deadline_interrupts_edges_even_when_both_cells_are_already_known(self):
        visited = []
        start, end = (1, 2, 3), (4, 5, 6)

        class Edges(list):
            def __iter__(self):
                for edge in super().__iter__():
                    visited.append(edge)
                    yield edge

        edges = Edges((start, end) for _ in range(512))
        with bounded(20, clock=lambda: len(visited)):
            with self.assertRaises(TimeoutError):
                encode_bytes(edges)
        self.assertGreaterEqual(len(visited), 20)
        self.assertLess(len(visited), len(edges))
