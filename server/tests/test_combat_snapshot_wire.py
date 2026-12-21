import json
import struct
import unittest
from collections import OrderedDict
from types import SimpleNamespace
from unittest.mock import patch
from wakfu_server.combat_characteristic_order import health_dependency_order
from wakfu_server.combat_snapshot_wire import snapshot_characteristics
from wakfu_server.combat_actor import actual_actor_stats, actual_monster_actor_stats


class SnapshotWireTests(unittest.TestCase):
    def actor(self, controlled=True):
        values = {1: 80, 2: 8, 3: 2, 4: 3, 20: 125, 35: 10, 92: 15, 97: 50, 100: 5}
        maxima = {k: 2147483647 for k in values}
        maxima.update({1: 120, 2: 9, 3: 3, 4: 6, 20: 50000, 92: 30})
        return SimpleNamespace(
            id=1 if controlled else -1,
            controlled=controlled,
            native_controlled_by_ai=False,
            team=0 if controlled else 1,
            position=(1, 2, 0),
            hp=80,
            max_hp=120,
            ap=8,
            max_ap=9,
            mp=2,
            max_mp=3,
            initiative=10,
            native_obstacle_id=101,
            effect_stats=values,
            effect_minima={k: 0 for k in values},
            effect_base_minima={k: 0 for k in values},
            effect_maxima=maxima,
            effect_percentages={k: 20 if k == 1 else 0 for k in values},
            effect_base_maxima=dict(maxima),
        )

    def decode(self, blob, offset=0):
        count = struct.unpack_from(">H", blob, offset)[0]
        return {
            row[0]: row[1:]
            for row in (
                struct.unpack_from(">Biiii", blob, offset + 2 + n * 17)
                for n in range(count)
            )
        }

    def test_health_order_preserves_every_raw_row_and_duplicate(self):
        def table(*rows):
            return struct.pack(">H", len(rows)) + b"".join(rows)

        hp = struct.pack(">Biiii", 1, 80, -1, 100, 20)
        other_hp = struct.pack(">Biiii", 1, 70, 0, 90, 0)
        virtual = struct.pack(">Biiii", 92, 0, 0, 30, 0)
        other_virtual = struct.pack(">Biiii", 92, 10, 0, 45, -5)
        # HP and VIRTUAL_HP bytes in raw values must not count as row IDs.
        stat = struct.pack(">Biiii", 20, 1, 0, 92, 0)
        for rows in ((), (stat,), (hp, stat), (virtual, stat), (virtual, stat, hp)):
            with self.subTest(ids=[row[0] for row in rows]):
                payload = table(*rows)
                self.assertEqual(health_dependency_order(payload), payload)
        self.assertEqual(
            health_dependency_order(table(hp, stat, virtual)),
            table(stat, virtual, hp),
        )
        self.assertEqual(
            health_dependency_order(table(virtual, hp, stat, other_virtual, other_hp)),
            table(virtual, stat, other_virtual, hp, other_hp),
        )

    def test_health_order_rejects_incomplete_or_miscounted_tables(self):
        payload = struct.pack(">HBiiii", 1, 1, 80, 0, 100, 0)
        for invalid in (
            b"",
            payload[:1],
            payload[:-1],
            payload + b"\x00",
            bytearray(payload),
        ):
            with self.subTest(kind=type(invalid), size=len(invalid)):
                with self.assertRaises(ValueError):
                    health_dependency_order(invalid)

    def test_zero_percentage_retains_strict_signed_wire_bounds(self):
        actor = self.actor()
        actor.effect_base_maxima[1] = 100
        low, high = -(1 << 31), (1 << 31) - 1
        rows = {
            str(key): dict(hard_minimum=low, hard_maximum=high)
            for key in actor.effect_stats
        }
        actor.effect_base_minima[20] = actor.effect_minima[20] = low
        actor.effect_base_maxima[20] = actor.effect_maxima[20] = high
        with patch(
            "wakfu_server.combat_snapshot_wire.native_actor_catalog",
            return_value={"characteristics": rows},
        ):
            for current in (low, high):
                actor.effect_stats[20] = current
                self.assertEqual(
                    self.decode(snapshot_characteristics(actor))[20],
                    (current, low, high, 0),
                )
            for field in (
                "effect_stats",
                "effect_base_minima",
                "effect_base_maxima",
                "effect_percentages",
            ):
                for invalid in (low - 1, high + 1, False, 0.0):
                    with self.subTest(field=field, invalid=invalid), patch.dict(
                        getattr(actor, field), {20: invalid}
                    ):
                        with self.assertRaisesRegex(
                            ValueError, "Invalid native wire characteristic"
                        ):
                            snapshot_characteristics(actor)

    def player_sections(self, data):
        self.assertEqual(data[0], 3)
        first = self.decode(data, 39)
        # The rK component contains a presence byte, u16 count and signed
        # property/counter pairs. Breed and AI control follow the last pair.
        properties = 39 + 2 + 17 * len(first)
        present, count = struct.unpack_from(">BH", data, properties)
        self.assertEqual(present, 1)
        offset = properties + 3 + 2 * count + struct.calcsize(">hB")
        second = self.decode(data, offset)
        self.assertEqual(
            len(data), offset + 2 + 17 * len(second) + struct.calcsize(">qBqBh")
        )
        return first, second

    def test_sparse_custom_bound_changes_are_observed_on_each_refresh(self):
        actor = self.actor()
        actor.effect_base_maxima[1] = 100
        rows = {
            str(key): dict(hard_minimum=0, hard_maximum=value)
            for key, value in actor.effect_maxima.items()
        }
        with patch(
            "wakfu_server.combat_snapshot_wire.native_actor_catalog",
            return_value={"characteristics": rows},
        ):
            expected = snapshot_characteristics(actor)
            rows["2"]["hard_maximum"] -= 1
            with self.assertRaisesRegex(ValueError, "bound mutation"):
                snapshot_characteristics(actor)
            rows["2"]["hard_maximum"] += 1
            self.assertEqual(snapshot_characteristics(actor), expected)

    def test_sealed_bounds_reuse_actor_index_and_recover_per_generation(self):
        from wakfu_server import combat_actor_snapshot as snapshots
        from wakfu_server.combat_published_catalogs import (
            POLICY,
            resolve_static_catalog_descriptor,
        )

        actor = self.actor()
        actor.effect_base_maxima[1] = 100
        rows = {
            str(key): dict(hard_minimum=0, hard_maximum=2147483647)
            for key in sorted(set(actor.effect_stats) | {9, 32})
        }
        reads = []

        class Reader:
            representation = "native_json"

            def __init__(self, revision, ap_limit):
                self.descriptor = dict(
                    policy=POLICY,
                    revision=revision,
                    manifest_sha256=revision,
                    collection="snapshot-wire/characteristics",
                    count=len(rows),
                    ordered_keys_sha256="c" * 64,
                )
                self.records = rows | {"2": dict(rows["2"], hard_maximum=ap_limit)}

            def __iter__(self):
                return iter(self.records)

            def get_many_bytes(self, keys):
                reads.append(tuple(keys))
                if len(reads) == 1:
                    raise OSError("interrupted catalog read")
                return {key: json.dumps(self.records[key]).encode() for key in keys}

        def published(revision, ap_limit):
            reader = Reader(revision, ap_limit)
            with patch(
                "wakfu_server.native_compiled_catalog.published_collection",
                return_value=reader,
            ):
                return resolve_static_catalog_descriptor(reader.descriptor)

        catalog = {"characteristics": rows}
        with (
            patch.object(snapshots, "_CHARACTERISTIC_INDEX", OrderedDict()),
            patch.object(snapshots, "_CHARACTERISTIC_INDEX_BYTES", 0),
            patch(
                "wakfu_server.combat_snapshot_wire.native_actor_catalog",
                return_value=catalog,
            ),
        ):
            expected = snapshot_characteristics(actor)
            catalog["characteristics"] = published("a" * 64, 9)
            with self.assertRaisesRegex(OSError, "interrupted catalog read"):
                snapshot_characteristics(actor)
            snapshots.native_characteristic_definitions(catalog)
            self.assertEqual(snapshot_characteristics(actor), expected)
            actor.ap = actor.effect_stats[2] = 6
            self.assertEqual(self.decode(snapshot_characteristics(actor))[2][0], 6)
            self.assertEqual(reads, [tuple(rows)] * 2)
            catalog["characteristics"] = published("b" * 64, 8)
            with self.assertRaisesRegex(ValueError, "bound mutation"):
                snapshot_characteristics(actor)
            self.assertEqual(reads, [tuple(rows)] * 3)

    def test_native_raw_max_and_percentage_are_preserved(self):
        actor = self.actor()
        actor.effect_base_maxima[1] = 100
        rows = self.decode(snapshot_characteristics(actor))
        self.assertEqual(rows[1], (80, 0, 100, 20))
        self.assertEqual(rows[20][0], 125)
        self.assertEqual(
            (rows[2][0], rows[4][0], rows[92][0], rows[97][0]), (8, 3, 15, 50)
        )

    def test_initiative_current_stat_updates_snapshot_without_reordering_turns(self):
        from wakfu_server.combat_stat_handler import _write

        actor = self.actor()
        actor.effect_base_maxima[1] = 100
        other = self.actor(controlled=False)
        other.effect_base_maxima[1] = 100
        other.id = -1
        other.initiative = 20
        other.effect_stats[35] = 20
        for current in (actor, other):
            current.effect_maxima[35] = 1000
            current.effect_base_maxima[35] = 1000
        fight = SimpleNamespace(
            actors={actor.id: actor, other.id: other},
            current=actor,
            order=[-1, actor.id],
            turn_index=1,
            apply_effect_damage=lambda *args: None,
            apply_effect_healing=lambda *args: None,
        )
        original_order = list(fight.order)

        _write(fight, actor.id, actor, 35, 22)

        self.assertEqual((actor.effect_stats[35], actor.initiative), (22, 22))
        self.assertEqual(
            (fight.order, fight.current, fight.turn_index),
            (original_order, actor, 1),
        )
        self.assertEqual(self.decode(snapshot_characteristics(actor))[35][0], 22)

        _write(fight, actor.id, actor, 35, 10)
        self.assertEqual((actor.effect_stats[35], actor.initiative), (10, 10))
        self.assertEqual(
            (fight.order, fight.current, fight.turn_index),
            (original_order, actor, 1),
        )
        self.assertEqual(self.decode(snapshot_characteristics(actor))[35][0], 10)

    def test_expandable_raw_current_is_serialized_without_changing_effective_actor(
        self,
    ):
        from wakfu_server.combat_resource_pa_notifications import RAW_SOURCE

        actor = self.actor()
        actor.effect_base_maxima[1] = 100
        actor.ap = actor.effect_stats[2] = 9
        actor.effect_resource_raw_currents = {2: 12, 3: 2}
        actor.native_resource_raw_current_source = RAW_SOURCE
        rows = self.decode(snapshot_characteristics(actor))
        self.assertEqual(rows[2], (12, 0, 9, 0))
        self.assertEqual(actor.ap, 9)
        actor.effect_resource_raw_currents[2] = 8
        with self.assertRaisesRegex(ValueError, "raw/effective current disagreement"):
            snapshot_characteristics(actor)

    def test_both_player_sections_and_npc_section_use_actual_snapshot(self):
        char = dict(
            id=1,
            account_id=2,
            breed=8,
            level=6,
            map_id=1,
            x=1,
            y=2,
            z=0,
            hp=80,
            max_hp=120,
        )
        actor = self.actor()
        actor.effect_base_maxima[1] = 100
        data = actual_actor_stats(char, actor, 77, wp_current=3, wp_maximum=6)
        first, second = self.player_sections(data)
        self.assertEqual(first, second)
        self.assertEqual(first[97][0], 50)
        npc = self.actor(False)
        npc.effect_base_maxima[1] = 100
        monster = dict(id=-1, ref=5525, level=8, map_id=1)
        data = actual_monster_actor_stats(monster, npc, 77, wp_current=3, wp_maximum=6)
        self.assertEqual(self.decode(data, 31), first)

    def test_stale_percentage_metadata_rejects_and_plain_maximum_buff_works(self):
        actor = self.actor()
        actor.effect_base_maxima[1] = 100
        actor.max_ap = 10
        actor.effect_maxima[2] = 10
        actor.effect_base_maxima[2] = 10
        self.assertEqual(self.decode(snapshot_characteristics(actor))[2][2], 10)
        actor.max_hp = 130
        actor.effect_maxima[1] = 130
        with self.assertRaises(ValueError):
            snapshot_characteristics(actor)
        actor.effect_percentages = None
        with self.assertRaises(ValueError):
            snapshot_characteristics(actor)

    def test_raw_negative_minimum_survives_refresh(self):
        actor = self.actor()
        actor.effect_base_maxima[1] = 100
        actor.effect_base_minima[3] = -1
        self.assertEqual(self.decode(snapshot_characteristics(actor))[3][1], -1)

    def test_class_resource_updates_reach_both_native_player_sections(self):
        # These are distinct native characteristics, not aliases of WP or a
        # state level. Serializing a refresh must not cache the initial zero.
        from wakfu_server.combat_actor_snapshot import native_actor_catalog

        definitions = native_actor_catalog()["characteristics"]
        for resource, value in ((67, 35), (50, 35), (111, 35), (117, 25), (123, 4)):
            with self.subTest(resource=resource):
                actor = self.actor()
                actor.effect_base_maxima[1] = 100
                row = definitions[str(resource)]
                actor.effect_stats[resource] = 0
                actor.effect_minima[resource] = row["minimum"]
                actor.effect_base_minima[resource] = row["minimum"]
                actor.effect_maxima[resource] = row["maximum"]
                actor.effect_base_maxima[resource] = row["maximum"]
                actor.effect_percentages[resource] = 0
                character = dict(
                    id=1,
                    account_id=2,
                    breed=8,
                    level=20,
                    map_id=1,
                    x=1,
                    y=2,
                    z=0,
                    hp=80,
                    max_hp=120,
                )
                for current in (0, value):
                    actor.effect_stats[resource] = current
                    data = actual_actor_stats(
                        character, actor, 77, wp_current=3, wp_maximum=6
                    )
                    first, second = self.player_sections(data)
                    self.assertEqual(first[resource][0], current)
                    self.assertEqual(second[resource], first[resource])
                    self.assertEqual(first[4][0], 3)
