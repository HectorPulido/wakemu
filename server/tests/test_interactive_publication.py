import struct
import unittest
from contextlib import nullcontext
from types import SimpleNamespace

from wakfu_server.application.transport import Connection
from wakfu_server.interactive_publication import (
    InteractivePublication,
    resource_cell,
)


def frame(opcode, body=b""):
    return struct.pack(">IH", 6 + len(body), opcode) + body


def snapshot(*records):
    return frame(
        13984,
        struct.pack(">h", len(records))
        + b"".join(
            struct.pack(">qH", identity, len(payload)) + payload
            for identity, payload in records
        ),
    )


def decode(data):
    result = []
    while data:
        size, opcode = struct.unpack_from(">IH", data)
        result.append((opcode, data[6:size]))
        data = data[size:]
    return result


class InteractivePublicationTests(unittest.TestCase):
    # Actual V16 native13135: reference630 at(-186,-32,0), stage1.
    resource_body = bytes.fromhex(
        "08f60410c6feffffffffffffff0118e0ffffffffffffffff0120002801300038004000"
    )

    def test_resource_create_lifetime_preserves_changes_unknowns_scopes_and_reentry(
        self,
    ):
        loader = frame(12318, struct.pack(">ii", -195, -33))
        resource = frame(13135, self.resource_body)
        self.publisher.clear()
        self.assertEqual(
            self.publish(resource), b"", "pre-loader appearance must not poison memo"
        )
        self.assertEqual(self.publish(loader + resource), loader + resource)
        combat = frame(12608, b"unchanged-combat")
        self.assertEqual(self.publish(resource + combat + resource), combat)
        overlap = frame(12318, struct.pack(">ii", -177, -33))
        self.assertEqual(self.publish(overlap + resource), overlap)
        changed = frame(13135, self.resource_body.replace(b"\x28\x01", b"\x28\x02"))
        altitude = frame(13135, self.resource_body.replace(b"\x20\x00", b"\x20\x01"))
        stage_two = frame(12782, struct.pack(">iihhqi", -186, -32, 0, 2, 0, 0))
        self.assertEqual(self.publish(changed + altitude), stage_two + altitude)
        for update in (
            frame(12782, struct.pack(">iihhqi", -186, -32, 0, 0, 0, 0)),
            frame(12782, b"unknown-layout"),
        ):
            self.assertEqual(self.publish(update + resource), update + resource)
            self.assertEqual(self.publish(resource), b"")
        for body in (
            self.resource_body + b"\x48\x01",
            self.resource_body.replace(b"\x38\x00", b"\x38\x01"),
            b"\x40\x00" + self.resource_body[:-2],
            self.resource_body.replace(b"\x30\x00", b"\x30\x80\x00"),
        ):
            unknown = frame(13135, body)
            self.assertEqual(self.publish(unknown + unknown), unknown + unknown)
        away = frame(12318, struct.pack(">ii", 0, 0))
        self.assertEqual(self.publish(away + resource), away)
        self.assertEqual(self.publish(loader + resource), loader + resource)
        for opcode in (13256, 13974):
            reset = frame(opcode, b"scene")
            self.assertEqual(
                self.publish(reset + loader + resource), reset + loader + resource
            )
            self.assertEqual(self.publish(resource), b"")
        for field, value in (
            ("session_id", "replacement"),
            ("generation", 9),
            ("account_id", 77),
            ("map_id", 527),
            ("instance_id", 7),
        ):
            self.publisher.clear()
            self.publish(loader + resource)
            self.assertEqual(
                self.publish(loader + resource, **{field: value}), loader + resource
            )

    def test_actual_connection_write_failure_clears_resource_memo_before_retry(self):
        writes = []

        def fail(data):
            raise OSError("actual socket-write boundary failed")

        runtime = SimpleNamespace(
            PROFILER=SimpleNamespace(span=lambda _: nullcontext()),
            record=lambda **event: None,
        )
        peer = Connection(SimpleNamespace(sendall=fail), runtime=runtime)
        peer.interactive_scope = lambda: self.scope
        peer.interactive_publication = self.publisher
        self.scope["instance_id"] = (1 << 57) + 1
        packed = ((-186 + 131071) << 28) | ((-32 + 131071) << 10) | 511
        parts = struct.pack(
            ">BBIBiihBq?i", 1, 3, 6, 0, -186, -32, 0, 1, 8, False, 17885
        )
        pickup = frame(
            13664,
            struct.pack(">HqqH", 1, 1 << 50, 1234, len(parts))
            + parts
            + struct.pack(">Q", packed),
        )
        loader = frame(12318, struct.pack(">ii", -195, -33))
        resource = frame(13135, self.resource_body)
        with self.assertRaises(OSError):
            peer.sendall(loader + resource + pickup)
        self.assertIsNone(self.publisher.visible)
        peer.socket.sendall = writes.append
        peer.sendall(loader + resource + pickup)
        peer.sendall(resource + pickup)
        self.assertEqual(writes, [loader + resource + pickup])

    def setUp(self):
        self.rows = [
            dict(id=1, x=0, y=0, auto=False),
            dict(id=2, x=1, y=1, auto=True),
            dict(id=3, x=90, y=0, auto=False),
        ]
        self.scope = dict(
            session_id="peer",
            generation=1,
            account_id=7,
            character_id=8,
            map_id=1385,
            instance_id=0,
        )
        self.events = []
        self.publisher = InteractivePublication(
            lambda map_id: self.rows, self.events.append
        )
        self.loader = frame(12318, struct.pack(">ii", 0, 0))
        self.publish(self.loader)

    def publish(self, data, **scope):
        return self.publisher.transform(data, dict(self.scope, **scope))

    def test_owned_pickup_replays_only_after_removal_unload_or_scene_rebuild(self):
        uid = 1125900107337856
        self.scope.update(instance_id=(1 << 57) + 1049, map_id=718)
        loader = frame(12318, struct.pack(">ii", -11, 55))
        position = ((-14 + 131071) << 28) | ((59 + 131071) << 10) | (-24 + 511)
        parts = struct.pack(
            ">BBIBiihBq?i", 1, 3, 6, 0, -14, 59, -24, 2, 8, False, 17885
        )

        def create(identity=uid, payload=parts):
            return frame(
                13664,
                struct.pack(">HqqH", 1, identity, 1234, len(payload))
                + payload
                + struct.pack(">Q", position),
            )

        pickup = create()
        # Victory is followed by scene teardown, then the real map load.
        victory = loader + pickup + frame(13256) + frame(13974, b"map")
        self.assertEqual(self.publish(victory), victory)
        self.assertEqual(self.publish(loader + pickup), loader + pickup)
        self.assertEqual(self.publish(pickup), b"")
        overlap = frame(12318, struct.pack(">ii", 0, 55))
        self.assertEqual(self.publish(overlap + pickup), overlap)
        other = create(uid + 128)
        self.assertEqual(self.publish(other + pickup + other), other)
        remove = frame(13082, struct.pack(">Hqq", 2, uid, uid + 256))
        self.assertEqual(self.publish(remove + other + pickup), remove + pickup)
        changed = create(payload=parts + b"extra")
        self.assertEqual(self.publish(changed + changed), changed)
        self.assertEqual(self.publish(pickup), pickup)
        away = frame(12318, struct.pack(">ii", 36, 55))
        for reset in (away, frame(13256), frame(13974, b"map")):
            replay = reset + loader + pickup
            self.assertEqual(self.publish(replay + pickup), replay)
        self.assertEqual(self.publish(pickup, character_id=12), pickup)
        self.assertEqual(self.publish(loader + pickup, generation=2), loader + pickup)
        self.assertEqual(
            self.publish(loader + pickup, instance_id=(1 << 57) + 10), loader + pickup
        )

    def test_owned_pickup_filter_preserves_unqualified_creations_and_atomicity(self):
        data = struct.pack(">HqqH", 1, 1 << 50, 1234, 1) + b"x"
        packed = struct.pack(">Q", (131071 << 28) | (131071 << 10) | 511)
        pickup = frame(13664, data + packed)
        self.assertEqual(self.publish(pickup * 2), pickup * 2)
        self.scope["instance_id"] = (1 << 57) + 1
        self.publish(self.loader)
        with self.assertRaises(ValueError):
            self.publish(pickup + frame(12318, b"short"))
        self.assertEqual(self.publish(pickup * 2), pickup)
        for body in (
            b"short",
            data[:-1] + packed,
            data + b"extra" + packed,
            struct.pack(">Hq", 1, 12) + data[10:] + packed,
            struct.pack(">H", 2) + (data[2:] + packed) * 2,
        ):
            unqualified = frame(13664, body)
            self.assertEqual(self.publish(unqualified * 2), unqualified * 2)
        malformed = frame(13082, b"short")
        self.assertEqual(self.publish(malformed + pickup), malformed + pickup)

    def test_dungeon_refresh_keeps_authoritative_gate_and_chest_states(self):
        from wakfu_server.dungeon_object_states import state_payload

        self.scope["instance_id"] = (1 << 57) + 1
        self.rows[0]["type"] = "Door"
        self.rows[1]["type"] = "GenericActivableInteractiveElement"
        closed = state_payload(visible=True, usable=False, state_id=1)
        opened = state_payload(visible=True, usable=False, state_id=2)
        chest_open = state_payload(visible=True, usable=False, state_id=3)
        self.publisher = InteractivePublication(
            lambda _: self.rows, baseline_state=lambda _map, _id: closed
        )

        def update(object_id, payload):
            return frame(12344, struct.pack(">qH", object_id, len(payload)) + payload)

        baseline = snapshot((1, closed), (2, closed))
        authority = update(1, opened) + update(2, chest_open)
        self.publish(self.loader)
        self.assertEqual(decode(self.publish(baseline))[0][0], 13984)
        self.assertEqual(self.publish(authority), authority)
        for _ in range(2):
            self.assertEqual(self.publish(baseline), b"")
            self.assertEqual(self.publish(authority), b"")

        # Real revert/close (even when equal to the baseline) still goes out.
        explicit_close = update(1, closed)
        self.assertEqual(self.publish(explicit_close), explicit_close)
        scenario = frame(13411, b"native scene")
        self.assertEqual(self.publish(scenario), scenario)
        self.assertEqual(self.publish(explicit_close), explicit_close)
        partial = update(2, b"unqualified field")
        self.assertEqual(self.publish(partial), partial)
        self.assertEqual(self.publish(baseline), b"")
        self.assertEqual(self.publish(update(2, chest_open)), update(2, chest_open))

        # Returning to an unloaded partition, or receiving a new map context,
        # starts a new client-side lifetime and must restore both objects.
        away = frame(12318, struct.pack(">ii", 90, 0))
        for reset in (away, frame(13974, b"context")):
            self.publish(reset)
            self.publish(self.loader)
            self.assertEqual(
                [opcode for opcode, _ in decode(self.publish(baseline))], [13984, 12344]
            )
            self.assertEqual(self.publish(authority), authority)

    def test_first_attachment_then_changed_state_updates_in_place(self):
        self.assertEqual(self.publish(snapshot((1, b"a"))), snapshot((1, b"a")))
        result = decode(self.publish(snapshot((1, b"changed"))))
        self.assertEqual(result, [(12344, struct.pack(">qH", 1, 7) + b"changed")])

    def test_automatic_asset_never_receives_attachment(self):
        for _ in range(2):
            self.assertEqual(decode(self.publish(snapshot((2, b"a"))))[0][0], 12344)

    def test_loaded_neighborhood_filters_distant_known_objects(self):
        result = self.publish(
            frame(12318, struct.pack(">ii", 0, 0)) + snapshot((3, b"a"))
        )
        self.assertEqual([opcode for opcode, _ in decode(result)], [12318])
        self.assertNotIn(3, self.publisher.attached)

    def test_unload_then_return_allows_new_attachment(self):
        self.publish(frame(12318, struct.pack(">ii", 0, 0)) + snapshot((1, b"a")))
        self.publish(frame(12318, struct.pack(">ii", 90, 0)))
        self.assertNotIn(1, self.publisher.attached)
        result = self.publish(
            frame(12318, struct.pack(">ii", 0, 0)) + snapshot((1, b"a"))
        )
        self.assertEqual([opcode for opcode, _ in decode(result)], [12318, 13984])
        self.assertTrue(any(event["operation"] == "unload" for event in self.events))

    def test_overlapping_neighborhood_retains_attachment(self):
        self.publish(frame(12318, struct.pack(">ii", 0, 0)) + snapshot((1, b"a")))
        result = self.publish(
            frame(12318, struct.pack(">ii", 18, 0)) + snapshot((1, b"b"))
        )
        self.assertEqual([opcode for opcode, _ in decode(result)], [12318, 12344])

    def test_scope_change_and_reconnect_require_new_attachment(self):
        for field, value in (
            ("instance_id", 42),
            ("map_id", 9),
            ("generation", 2),
            ("session_id", "new"),
            ("account_id", 9),
        ):
            with self.subTest(field=field):
                self.publisher.clear()
                self.publish(self.loader)
                self.publish(snapshot((1, b"a")))
                self.assertEqual(
                    decode(
                        self.publish(
                            self.loader + snapshot((1, b"a")), **{field: value}
                        )
                    )[-1][0],
                    13984,
                )

    def test_independent_publishers_do_not_share_membership(self):
        self.publish(snapshot((1, b"a")))
        other = InteractivePublication(lambda map_id: self.rows)
        self.assertEqual(
            other.transform(self.loader + snapshot((1, b"a")), self.scope),
            self.loader + snapshot((1, b"a")),
        )

    def test_scene_reset_allows_new_attachment(self):
        for opcode in (13256, 13974):
            self.publish(snapshot((1, b"a")))
            result = self.publish(
                frame(opcode, b"scene") + self.loader + snapshot((1, b"b"))
            )
            self.assertEqual(
                [code for code, _ in decode(result)], [opcode, 12318, 13984]
            )

    def test_malformed_batch_does_not_commit_partial_state(self):
        malformed = frame(13984, struct.pack(">hqH", 1, 2, 5) + b"a")
        with self.assertRaises(ValueError):
            self.publish(snapshot((1, b"a")) + malformed)
        self.assertEqual(self.publisher.attached, set())
        self.assertEqual(self.events, [])
        self.assertEqual(self.publish(snapshot((1, b"a"))), snapshot((1, b"a")))

    def test_malformed_tcp_and_loader_frames_are_atomic(self):
        for malformed in (b"abc", frame(12318, b"bad"), struct.pack(">IH", 90, 1)):
            with self.subTest(malformed=malformed), self.assertRaises(ValueError):
                self.publish(snapshot((1, b"a")) + malformed)
            self.assertEqual(self.publisher.attached, set())

    def test_unrelated_combat_and_resource_frames_are_byte_identical(self):
        data = (
            frame(12608, bytes(range(70)))
            + frame(13852, b"path")
            + frame(13579, b"fight")
        )
        self.assertEqual(self.publish(data), data)

    def test_unknown_ids_passthrough_and_legitimate_updates_not_suppressed(self):
        unknown = snapshot((999, b"unknown"))
        self.assertEqual(self.publish(unknown), unknown)
        self.assertEqual(self.publish(unknown), unknown)
        update = frame(12344, struct.pack(">qH", 1, 1) + b"x")
        self.assertEqual(self.publish(update + update), update + update)

    def test_clear_after_socket_failure_allows_retry(self):
        self.publish(snapshot((1, b"a")))
        self.publisher.clear()
        self.publish(self.loader)
        self.assertEqual(self.publish(snapshot((1, b"a"))), snapshot((1, b"a")))

    def test_hero_change_preserves_same_native_loader_membership(self):
        self.publish(snapshot((1, b"a")))
        result = self.publish(snapshot((1, b"b")), character_id=12)
        self.assertEqual([opcode for opcode, _ in decode(result)], [12344])
        self.assertEqual(self.events[-1]["character_id"], 12)

    def test_same_world_ready_rebuilds_native_partition_membership(self):
        self.publish(snapshot((1, b"a")))
        # Original ciu 13974 unconditionally clears cdE before rebuilding it.
        result = self.publish(frame(13974, b"ready") + snapshot((1, b"b")))
        self.assertEqual([opcode for opcode, _ in decode(result)], [13974])
        self.assertEqual(self.publisher.attached, set())
        result = self.publish(self.loader + snapshot((1, b"b")))
        self.assertEqual([opcode for opcode, _ in decode(result)], [12318, 13984])
        self.assertEqual(
            [opcode for opcode, _ in decode(self.publish(snapshot((1, b"c"))))],
            [12344],
        )

    def test_before_loader_does_not_poison_first_attachment(self):
        self.publisher.clear()
        self.assertEqual(self.publish(snapshot((1, b"a"))), b"")
        self.assertEqual(self.publisher.attached, set())
        self.assertEqual(
            self.publish(self.loader + snapshot((1, b"a"))),
            self.loader + snapshot((1, b"a")),
        )

    def test_unrelated_frames_do_not_load_catalog(self):
        publisher = InteractivePublication(
            lambda _: self.fail("Unexpected catalog lookup")
        )
        self.assertEqual(
            publisher.transform(frame(13579, b"combat"), self.scope),
            frame(13579, b"combat"),
        )
        self.assertEqual(publisher.transform(b"unframed", None), b"unframed")

    def test_resource_updates_respect_visibility_without_deduplication(self):
        near = frame(12782, struct.pack(">iihhqi", 1, 2, 3, 4, 0, 0))
        changed = frame(12782, struct.pack(">iihhqi", 1, 2, 3, 5, 0, 0))
        far = frame(12782, struct.pack(">iihhqi", 90, 2, 3, 4, 0, 0))
        self.assertEqual(
            self.publish(near + changed + near + far), near + changed + near
        )

    def test_resource_stage_deltas_preserve_presence_and_snapshots_deduplicate(self):
        resource = frame(13135, self.resource_body)
        stage_two = frame(13135, self.resource_body.replace(b"\x28\x01", b"\x28\x02"))
        delta = frame(12782, struct.pack(">iihhqi", -186, -32, 0, 2, 0, 0))
        loader = frame(12318, struct.pack(">ii", -195, -33))
        self.publisher.clear()
        self.assertEqual(self.publish(resource), b"")
        self.assertEqual(self.publish(loader + resource), loader + resource)
        self.assertEqual(self.publish(stage_two), delta)
        # A later snapshot of the already-mutated appearance is redundant.
        self.assertEqual(self.publish(stage_two), b"")
        self.assertEqual(self.publish(delta), delta)
        # Nonzero native growth stages leave the planted appearance present.
        self.assertEqual(self.publish(stage_two), b"")

    def test_resource_retirement_allows_a_later_replant(self):
        resource = frame(13135, self.resource_body)
        retirement = frame(12782, struct.pack(">iihhqi", -186, -32, 0, 0, 0, 0))
        loader = frame(12318, struct.pack(">ii", -195, -33))
        self.publisher.clear()
        self.assertEqual(self.publish(loader + resource), loader + resource)
        self.assertEqual(self.publish(retirement), retirement)
        self.assertEqual(self.publish(resource), resource)

    def test_resource_replacement_identity_reference_and_altitude_are_published(self):
        resource = frame(13135, self.resource_body)
        replacements = (
            self.resource_body.replace(b"\x08\xf6\x04", b"\x08\xf7\x04"),
            self.resource_body.replace(b"\x10\xc6\xfe", b"\x10\xc8\xfe"),
            self.resource_body.replace(b"\x20\x00", b"\x20\x01"),
        )
        for body in replacements:
            with self.subTest(body=body):
                self.publisher.clear()
                loader = frame(12318, struct.pack(">ii", -195, -33))
                self.assertEqual(self.publish(loader + resource), loader + resource)
                replacement = frame(13135, body)
                self.assertEqual(self.publish(replacement), replacement)

    def test_resource_initial_defer_and_partition_reentry(self):
        resource = frame(13135, b"\x08\x01\x10\x01\x18\x02\x28\x01")
        self.publisher.clear()
        self.assertEqual(self.publish(resource), b"")
        self.assertEqual(self.publish(self.loader + resource), self.loader + resource)
        self.publish(frame(12318, struct.pack(">ii", 90, 0)))
        self.assertEqual(self.publish(resource), b"")
        self.assertEqual(self.publish(self.loader + resource), self.loader + resource)

    def test_resource_negative_coordinates_use_floor_partition(self):
        negative = b"\xff" * 9 + b"\x01"
        resource = frame(13135, b"\x10" + negative + b"\x18" + negative)
        self.assertEqual(resource_cell(13135, resource[6:]), (-1, -1))
        self.assertEqual(self.publish(resource), resource)
        loader = frame(12318, struct.pack(">ii", 18, 18))
        self.assertEqual(self.publish(loader + resource), loader)

    def test_resource_proto_unknown_fields_are_skipped(self):
        body = (
            b"\x10\x01\x18\x02"
            + b"\x49"
            + b"a" * 8
            + b"\x52\x03abc"
            + b"\x5d"
            + b"b" * 4
            + b"\x60\x01"
        )
        self.assertEqual(resource_cell(13135, body), (1, 2))
        resource = frame(13135, body)
        self.assertEqual(self.publish(resource + resource), resource + resource)

    def test_unqualified_resource_layouts_passthrough(self):
        bodies = (
            b"",
            b"\x10\x80",
            b"\x10" + b"\xff" * 11,
            b"\x10\x01\x18\x02\x52\x09x",
            b"\x14",
            b"\x12\x01x\x18\x02",
            b"\x10\x01",
            b"\x00",
        )
        for body in bodies:
            with self.subTest(body=body):
                self.assertIsNone(resource_cell(13135, body))
                resource = frame(13135, body)
                self.assertEqual(self.publish(resource), resource)
        invalid_fixed = frame(12782, b"unknown-layout")
        self.assertEqual(self.publish(invalid_fixed), invalid_fixed)

    def test_trace_filter_and_bound_do_not_change_delivery(self):
        events = []
        publisher = InteractivePublication(
            lambda map_id: self.rows,
            events.append,
            trace_ids={1},
            trace_account_id=7,
            trace_limit=1,
        )
        publisher.transform(self.loader + snapshot((1, b"a"), (2, b"b")), self.scope)
        publisher.transform(snapshot((1, b"a")), self.scope)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["id"], 1)
        self.assertEqual(events[0]["operation"], "attach")
        self.assertEqual(events[0]["account_id"], 7)


if __name__ == "__main__":
    unittest.main()
