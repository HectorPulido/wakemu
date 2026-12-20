import hashlib
import json
import unittest
from contextlib import contextmanager
from unittest.mock import patch
from wakfu_server import combat_sn_path
from wakfu_server.combat_sn_path import (
    NativePhysicalSurface,
    NativeSnColumns,
    NativeSnPathAuthority,
    native_sm_transitions,
)
from wakfu_server.combat_conditions import UnknownCondition


def surface(z=0, *, bld=0, ble=0, blf=0, thickness=1, through=False):
    return NativePhysicalSurface(z, bld, ble, blf, thickness, through)


class NativeSnPathTests(unittest.TestCase):
    def path(
        self,
        *,
        source=(0, 0, 0),
        target=(2, 0, 0),
        columns=None,
        qi_z=lambda x, y: False,
        **options,
    ):
        rows = {(x, 0): (surface(),) for x in range(3)} if columns is None else columns
        return NativeSnPathAuthority(
            source=source,
            target=target,
            height=6,
            radius=options.pop("radius", 0),
            jump=1,
            physical_column=lambda x, y: rows.get((x, y)),
            qi_z=qi_z,
            is_qi=True,
            target_obstacle_present=options.pop("target_obstacle_present", False),
            **options,
        )

    def test_selected_path_masks_visit_source_and_intermediate_not_destination(self):
        visited = []
        self.assertTrue(
            self.path(qi_z=lambda x, y: visited.append((x, y)) or x == 2)(True)
        )
        self.assertEqual(visited, [(0, 0), (1, 0)])
        self.assertFalse(self.path(qi_z=lambda x, y: x == 0)(True))
        self.assertFalse(self.path(qi_z=lambda x, y: x == 1)(True))
        self.assertTrue(self.path(qi_z=lambda x, y: True)(False))

    def test_actual_source_last_duplicate_altitude_is_used(self):
        rows = {
            (0, 0): (surface(ble=64), surface(ble=-128)),
            (1, 0): (surface(ble=-128),),
        }
        self.assertTrue(self.path(target=(1, 0, 0), columns=rows)(False))

    def test_destination_altitude_is_not_rechecked(self):
        self.assertTrue(self.path(target=(2, 0, 123))(False))

    def test_same_xy_different_z_requires_only_source_floor(self):
        self.assertTrue(self.path(target=(0, 0, 123))(True))
        self.assertFalse(self.path(target=(0, 0, 123), columns={})(True))

    def test_identical_full_cell_returns_true_without_physical_columns(self):
        self.assertTrue(self.path(target=(0, 0, 0), columns={})(True))

    def test_missing_floor_or_column_and_noncardinal_are_false(self):
        self.assertFalse(self.path(source=(0, 0, 1))(False))
        self.assertFalse(self.path(columns={(0, 0): (surface(),)})(False))
        self.assertFalse(self.path(target=(2, 1, 0))(False))

    def test_radius_does_not_add_unproved_footprint_checks(self):
        self.assertTrue(self.path(radius=3)(False))

    def test_exclusion_scope_restores_on_unknown_authority(self):
        events = []

        @contextmanager
        def exclude():
            events.append("exclude")
            try:
                yield
            finally:
                events.append("restore")

        def unknown(x, y):
            raise UnknownCondition("Missing current QI masks")

        path = self.path(
            qi_z=unknown, target_obstacle_present=True, target_exclusion=exclude
        )
        with self.assertRaises(UnknownCondition):
            path(True)
        self.assertEqual(events, ["exclude", "restore"])
        events.clear()
        self.assertTrue(
            self.path(target_obstacle_present=True, target_exclusion=exclude)(False)
        )
        self.assertEqual(events, ["exclude", "restore"])

    def test_actual_target_identity_and_exclusion_cannot_default_to_absence(self):
        with self.assertRaises(UnknownCondition):
            NativeSnPathAuthority(
                source=None,
                target=None,
                height=6,
                radius=0,
                jump=1,
                physical_column=lambda x, y: None,
            )
        with self.assertRaises(UnknownCondition):
            self.path(target_obstacle_present=True)

    def test_unknown_physical_rows_and_mask_result_remain_unknown(self):
        with self.assertRaises(UnknownCondition):
            self.path(columns={(0, 0): ((0, 0),)})(False)
        with self.assertRaises(UnknownCondition):
            self.path(qi_z=lambda x, y: None)(True)

    def test_sm_jump_exception_and_ceiling_obstruction(self):
        self.assertEqual(
            native_sm_transitions(0, [surface()], [surface(3)], height=6, jump=1), ()
        )
        self.assertEqual(
            native_sm_transitions(
                0, [surface(blf=64)], [surface(3, blf=64)], height=6, jump=1
            ),
            (0,),
        )
        self.assertEqual(
            native_sm_transitions(
                0, [surface(), surface(5)], [surface(1)], height=6, jump=1
            ),
            (),
        )

    def test_multi_surface_native_candidate_flag_quirk_is_preserved(self):
        # The native multi-surface branch reads candidate.bLf during the source
        # clearance loop, unlike its single-surface branch's overhead flag.
        start = [surface(), surface(3, through=True)]
        single = [surface(1)]
        multiple = [surface(1), surface(20)]
        self.assertEqual(
            native_sm_transitions(0, start, single, height=6, jump=1), (0,)
        )
        self.assertEqual(
            native_sm_transitions(0, start, multiple, height=6, jump=1), ()
        )

    def test_native_fixed_transition_buffer_overflow(self):
        with self.assertRaises(IndexError):
            native_sm_transitions(
                0,
                [surface(blf=64)],
                [surface(i * 10, blf=64) for i in range(33)],
                height=0,
                jump=0,
            )

    def test_signed_physical_fields_reject_boolean_and_out_of_bounds(self):
        with self.assertRaises(ValueError):
            NativePhysicalSurface(True, 0, 0, 0, 1, False)
        with self.assertRaises(ValueError):
            NativePhysicalSurface(0, 128, 0, 0, 1, False)


class NativeSnColumnsTests(unittest.TestCase):
    def data(self):
        return dict(
            schema="native-Sn-Vy-columns-v1",
            map_id=1,
            source_sha256="a" * 64,
            chunks=[
                dict(
                    x=0,
                    y=0,
                    width=18,
                    height=18,
                    columns=[[0, 0, [[0, 0, 0, 0, 1, False]]]],
                )
            ],
        )

    def load_verified(self, data, *, checksum=None):
        raw = json.dumps(data).encode()
        manifest = json.dumps(
            {
                "schema": "native-Sn-Vy-bulk-v1",
                "maps": [
                    {
                        "status": "exported",
                        "map_id": 1,
                        "output_sha256": checksum or hashlib.sha256(raw).hexdigest(),
                        "source_sha256": "a" * 64,
                    }
                ],
            }
        ).encode()
        publication = {
            "schema": "native-Sn-publication-v1",
            "bulk_manifest_sha256": hashlib.sha256(manifest).hexdigest(),
        }
        catalog = combat_sn_path.protocol_catalog
        with (
            patch.object(catalog, "load", return_value=publication),
            patch.object(catalog, "read_bytes", side_effect=[manifest, raw]),
        ):
            return NativeSnColumns._load_published(1)

    def test_shared_ordered_columns_remain_local_to_verified_map(self):
        data = self.data()
        low = [0, 0, 0, 0, 1, False]
        high = [9, -1, 0, -5, 3, True]
        data["chunks"][0]["columns"].extend(
            [
                [1, 0, [low, high, low]],
                [2, 0, [high, low, low]],
            ]
        )
        data["chunks"].append(
            dict(x=-18, y=0, width=18, height=18, columns=[[-1, 0, [low, high, low]]])
        )
        loaded = self.load_verified(data)
        direct = NativeSnColumns(data, map_id=1, source_sha256="a" * 64)
        self.assertEqual(loaded.chunks, direct.chunks)
        column = loaded.column(1, 0)
        self.assertIs(column, loaded.column(-1, 0))
        self.assertIsNot(column, direct.column(1, 0))
        self.assertIsNot(column[0], direct.column(0, 0)[0])
        self.assertIs(column[0], column[2])
        self.assertIs(column[0], loaded.column(0, 0)[0])
        self.assertIs(column[1], loaded.column(2, 0)[0])
        self.assertNotEqual(column, loaded.column(2, 0))
        self.assertFalse(hasattr(column[0], "__dict__"))

    def test_cache_hits_cannot_hide_invalid_raw_types_or_publication(self):
        for index, value in enumerate((False, 0.0, False, 0.0, True, 0)):
            with self.subTest(index=index):
                data = self.data()
                rows = data["chunks"][0]["columns"]
                duplicate = list(rows[0][2][0])
                duplicate[index] = value
                rows.append([1, 0, [duplicate]])
                with self.assertRaises(ValueError):
                    self.load_verified(data)
        with self.assertRaisesRegex(ValueError, "physical map changed"):
            self.load_verified(self.data(), checksum="0" * 64)
        with self.assertRaisesRegex(ValueError, "provenance"):
            self.load_verified(dict(self.data(), source_sha256="b" * 64))
        with self.assertRaises(ValueError):
            self.load_verified(dict(self.data(), chunks=[[[0, 0, 18, 18], {}]]))

    def test_complete_native_columns_distinguish_empty_from_missing_chunk(self):
        columns = NativeSnColumns(self.data(), map_id=1, source_sha256="a" * 64)
        self.assertEqual(columns.column(0, 0), (surface(),))
        self.assertEqual(columns.column(1, 0), ())
        self.assertIsNone(columns.column(18, 0))

    def test_spatial_chunk_index_matches_ordered_bounds_scan_at_offsets_and_edges(self):
        chunks = []
        for x in (-19, -1):
            for y in (-19, -1):
                chunks.append(
                    dict(
                        x=x,
                        y=y,
                        width=18,
                        height=18,
                        columns=[
                            [x, y, [[x, 0, 0, 0, 1, False]]],
                            [x + 17, y + 17, [[x + 17, 0, 0, 0, 1, False]]],
                        ],
                    )
                )
        data = self.data()
        data["chunks"] = chunks
        columns = NativeSnColumns(data, map_id=1, source_sha256="a" * 64)

        def ordered_scan(x, y):
            for (cx, cy, width, height), rows in columns.chunks:
                if cx <= x < cx + width and cy <= y < cy + height:
                    return rows.get((x, y), ())
            return None

        # Includes negative floor-division buckets, non-aligned chunk origins,
        # each seam, in-chunk missing columns, and coordinates outside chunks.
        for x in range(-22, 20):
            for y in range(-22, 20):
                with self.subTest(x=x, y=y):
                    self.assertEqual(columns.column(x, y), ordered_scan(x, y))
        self.assertEqual(columns.column(-19, -19), (surface(-19),))
        self.assertEqual(columns.column(-1, -1), (surface(-1),))
        self.assertEqual(columns.column(-18, -18), ())
        self.assertIsNone(columns.column(17, 0))

    def test_spatial_chunk_index_handles_signed_coordinate_limits(self):
        minimum = -(1 << 31)
        maximum_start = (1 << 31) - 20
        data = self.data()
        data["chunks"] = [
            dict(x=minimum, y=minimum, width=18, height=18, columns=[]),
            dict(x=maximum_start, y=maximum_start, width=18, height=18, columns=[]),
        ]
        columns = NativeSnColumns(data, map_id=1, source_sha256="a" * 64)
        self.assertEqual(columns.column(minimum, minimum), ())
        self.assertEqual(columns.column(minimum + 17, minimum + 17), ())
        with self.assertRaisesRegex(ValueError, "coordinates"):
            columns.column(minimum - 1, minimum)
        self.assertEqual(columns.column(maximum_start, maximum_start), ())
        self.assertEqual(columns.column(maximum_start + 17, maximum_start + 17), ())
        self.assertIsNone(columns.column(maximum_start + 18, maximum_start))

    def test_matching_topology_provenance_and_signed_fields_are_required(self):
        with self.assertRaises(ValueError):
            NativeSnColumns(self.data(), map_id=2, source_sha256="a" * 64)
        data = self.data()
        data["chunks"][0]["columns"][0][2][0][1] = 128
        with self.assertRaises(ValueError):
            NativeSnColumns(data, map_id=1, source_sha256="a" * 64)

    def test_overlapping_chunks_are_rejected(self):
        data = self.data()
        data["chunks"].append(dict(x=1, y=0, width=18, height=18, columns=[]))
        with self.assertRaises(ValueError):
            NativeSnColumns(data, map_id=1, source_sha256="a" * 64)
