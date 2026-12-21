import json
import unittest

from wakfu_server.combat_qi_snapshot import NativeQISnapshot
from wakfu_server.combat_qi_surfaces import NativeQISurfaces, NativeSurface


class NativeQISurfacesTests(unittest.TestCase):
    MAP_ID = 1134
    SOURCE = "a" * 64

    def provider(self, chunks, *, encoded=False):
        data = {
            "schema": "native-QI-Vy-columns-v1",
            "map_id": self.MAP_ID,
            "source_sha256": self.SOURCE,
            "chunks": chunks,
        }
        return NativeQISurfaces(
            json.dumps(data).encode() if encoded else data,
            map_id=self.MAP_ID,
            source_sha256=self.SOURCE,
            _encoded=encoded,
        )

    def chunk(self, columns, *, x=10, y=20, width=1, height=1):
        return {
            "x": x,
            "y": y,
            "width": width,
            "height": height,
            "columns": columns,
        }

    def qi(self, masks, *, x=10, y=20, width=None, height=1):
        width = len(masks) if width is None else width
        return NativeQISnapshot(
            {"x": x, "y": y, "width": width, "height": height, "cell_masks": masks}
        )

    def test_surface_selection_uses_mask_index_and_preserves_native_order(self):
        surfaces = self.provider([self.chunk([[10, 20, [[-2, 3], [4, 5], [6, -2]]]])])
        qi = self.qi([0x100 | 2])

        self.assertEqual(surfaces.i(qi, 10, 20, 6), NativeSurface(6, -2))
        self.assertTrue(surfaces.j(qi, 10, 20, 6))
        # A matching altitude at another index cannot override the selected surface.
        self.assertIsNone(surfaces.i(qi, 10, 20, 4))
        self.assertFalse(surfaces.j(qi, 10, 20, 4))

    def test_only_exact_negative_one_is_blocked_and_mask_block_bit_does_not_block(self):
        surfaces = self.provider([self.chunk([[10, 20, [[1, -1], [2, -7], [3, 9]]]])])

        self.assertFalse(surfaces.j(self.qi([0x100]), 10, 20, 1))
        self.assertTrue(surfaces.j(self.qi([0x100 | 1]), 10, 20, 2))

    def test_index_outside_column_count_and_first_empty_column_return_none(self):
        surfaces = self.provider(
            [self.chunk([[10, 20, [[0, 1]]], [11, 20, []]], width=2)]
        )
        qi = self.qi([1, 0], width=2)

        self.assertIsNone(surfaces.i(qi, 10, 20, 0))
        self.assertFalse(surfaces.j(qi, 10, 20, 0))
        self.assertIsNone(surfaces.i(qi, 11, 20, 0))
        self.assertFalse(surfaces.j(qi, 11, 20, 0))

    def test_first_matching_empty_chunk_does_not_fall_through_to_later_chunk(self):
        surfaces = self.provider(
            [
                self.chunk([]),
                self.chunk([[10, 20, [[0, 7]]]]),
            ]
        )
        qi = self.qi([0])

        self.assertIsNone(surfaces.i(qi, 10, 20, 0))
        self.assertFalse(surfaces.j(qi, 10, 20, 0))

    def test_out_of_bounds_and_missing_chunk_are_absent(self):
        surfaces = self.provider([self.chunk([[10, 20, [[0, 0]]]])])
        qi = self.qi([0], width=1)

        self.assertIsNone(surfaces.i(qi, 9, 20, 0))
        self.assertIsNone(surfaces.i(qi, 11, 20, 0))
        self.assertTrue(surfaces.j(qi, 10, 20, 0))

    def test_missing_or_mismatched_provenance_is_rejected(self):
        valid = {
            "schema": "native-QI-Vy-columns-v1",
            "map_id": self.MAP_ID,
            "source_sha256": self.SOURCE,
            "chunks": [],
        }
        cases = (
            ({**valid, "source_sha256": "b" * 64}, self.MAP_ID, self.SOURCE),
            (valid, 999, self.SOURCE),
            ({**valid, "schema": "unknown"}, self.MAP_ID, self.SOURCE),
            (valid, self.MAP_ID, "missing"),
        )
        for data, map_id, source_hash in cases:
            with self.subTest(map_id=map_id, source_hash=source_hash):
                with self.assertRaisesRegex(ValueError, "provenance"):
                    NativeQISurfaces(data, map_id=map_id, source_sha256=source_hash)

    def test_malformed_ordered_columns_and_signed_surface_values_reject(self):
        malformed = (
            [[10, 20, [[32768, 0]]]],
            [[10, 20, [[0, -129]]]],
            [[11, 20, [[0, 0]]]],
        )
        for columns in malformed:
            with self.subTest(columns=columns):
                with self.assertRaises(ValueError):
                    self.provider([self.chunk(columns)])
        with self.assertRaisesRegex(ValueError, "columns"):
            self.provider([self.chunk(None)])

    def test_repeated_values_preserve_order_without_aliasing_input(self):
        raw = [[10, 20, [[1, 2], [3, -1], [1, 2]]]]
        provider = self.provider([self.chunk(raw)])
        ordered = provider.chunks[0][1][(10, 20)]
        self.assertEqual(
            ordered, (NativeSurface(1, 2), NativeSurface(3, -1), NativeSurface(1, 2))
        )
        self.assertIs(ordered[0], ordered[2])
        raw[0][2][0][0] = 99
        self.assertEqual(provider.i(self.qi([0]), 10, 20, 1), NativeSurface(1, 2))
        with self.assertRaises(AttributeError):
            ordered[0].z = 99

    def test_repeated_equal_values_cannot_hide_invalid_types(self):
        for invalid in ([True, 2], [1, True], [1.0, 2], [1, 2.0]):
            with self.subTest(invalid=invalid):
                with self.assertRaisesRegex(ValueError, "signed native"):
                    self.provider([self.chunk([[10, 20, [[1, 2], invalid]]])])

    def test_equal_ordered_columns_share_tuples_only_within_one_provider(self):
        chunks = [
            self.chunk(
                [
                    [10, 20, [[1, 2]]],
                    [11, 20, [[1, 2], [1, 2], [3, -1]]],
                    [12, 20, [[3, -1], [1, 2], [1, 2]]],
                ],
                width=3,
            ),
            self.chunk(
                [
                    [13, 20, [[1, 2]]],
                    [14, 20, [[1, 2], [1, 2], [3, -1]]],
                ],
                x=13,
                width=2,
            ),
        ]
        provider = self.provider(chunks)
        left, right = (columns for bounds, columns in provider.chunks)
        self.assertIs(left[10, 20], right[13, 20])
        self.assertIs(left[11, 20], right[14, 20])
        self.assertIs(left[10, 20][0], left[11, 20][1])
        self.assertIsNot(left[11, 20], left[12, 20])
        encoded = self.provider(chunks, encoded=True)
        self.assertEqual(provider.chunks, encoded.chunks)
        other = encoded.chunks[0][1]
        self.assertIs(other[11, 20], encoded.chunks[1][1][14, 20])
        self.assertIsNot(left[10, 20], other[10, 20])
        self.assertIsNot(left[11, 20], other[11, 20])
        qi = self.qi([0, 2, 2, 0, 1])
        for current in (provider, encoded):
            self.assertEqual(
                [current.X(qi, x, 20) for x in range(10, 15)], [1, 3, 1, 1, 1]
            )
        # A boolean would compare equal to the previously interned altitude.
        chunks[1]["columns"][1][2][1][0] = True
        for encoded_input in (False, True):
            with self.assertRaisesRegex(ValueError, "signed native"):
                self.provider(chunks, encoded=encoded_input)

    def test_chunk_decoder_preserves_overlap_priority_and_rejects_malformed_rows(self):
        valid = self.chunk([[10, 20, [[0, 1]]]])
        for encoded in (False, True):
            provider = self.provider([self.chunk([]), valid], encoded=encoded)
            self.assertIsNone(provider.i(self.qi([0]), 10, 20, 0))
            for malformed in (
                None,
                [[10, 20, 1, 1], {}],
                {"x": 10, "y": 20, "width": 1, "height": 1},
                self.chunk([[10, 20, []], [10, 20, []]]),
                self.chunk([[11, 20, []]]),
                self.chunk([[10, 20, [[0, 1.0]]]]),
            ):
                with self.subTest(encoded=encoded, malformed=malformed):
                    with self.assertRaises(ValueError):
                        self.provider([valid, malformed], encoded=encoded)

    def test_signed_boundaries_remain_exact(self):
        values = [[-32768, -128], [32767, 127], [0, -1]]
        provider = self.provider([self.chunk([[10, 20, values]])])
        for index, (z, bld) in enumerate(values):
            with self.subTest(index=index):
                self.assertEqual(
                    provider.i(self.qi([index]), 10, 20, z), NativeSurface(z, bld)
                )

    def test_X_returns_selected_height_and_native_short_sentinel(self):
        surfaces = self.provider(
            [
                self.chunk([[10, 20, [[-2, -1], [4, 3]]]]),
                self.chunk([[10, 20, [[8, 0], [9, 0], [10, 0]]]]),
            ]
        )
        self.assertEqual(surfaces.X(self.qi([0x100 | 1]), 10, 20), 4)
        self.assertEqual(surfaces.X(self.qi([2]), 10, 20), -32768)
        self.assertEqual(surfaces.X(self.qi([0]), 10, 20), -2)
        with self.assertRaises(ValueError):
            surfaces.X(self.qi([0]), 9, 20)


if __name__ == "__main__":
    unittest.main()
