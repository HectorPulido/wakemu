import json
import unittest
from unittest.mock import patch

from wakfu_server import native_catalog


class MapCatalogTests(unittest.TestCase):
    def test_shared_endpoints_preserve_native_lists_order_and_invalid_values(self):
        a, b = [1, 2, -3], [2, 2, -3]
        raw = json.dumps(
            {
                "cells": [a, b],
                "edges": [
                    [a, b],
                    [b, a],
                    [a, b],
                    [[True, 2, -3], b],
                    [[1.0, 2, -3], b],
                    [[[]], None],
                    [],
                    "bad",
                ],
            }
        ).encode()
        with patch.object(native_catalog, "read_bytes", return_value=raw):
            data = native_catalog._decoded.__wrapped__("test", "combat-maps/527.json")
        self.assertEqual(json.dumps(data).encode(), raw)
        self.assertIs(data["edges"][0][0], data["cells"][0])
        self.assertIs(data["edges"][1][1], data["cells"][0])
        self.assertIs(data["edges"][2][1], data["cells"][1])
