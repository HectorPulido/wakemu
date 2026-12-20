"""Per-peer native interactive attachment and retained-state publication.

The caller serializes transform and socket writes with its connection write lock.
Native nonautomatic assets require one 13984 attachment per loaded partition;
12344 mutates retained instances without attaching duplicates.
"""

import math
import struct

from . import npc_actor_identity


def refresh_snapshots(body):
    """Share the native snapshot decoder without importing map catalogs."""
    from .scene_wire_native import refresh_snapshots as decode

    return decode(body)


def resource_cell(opcode, body, *, planting_only=False):
    """Recognize qualified native resource coordinates; unknown layouts pass."""
    if opcode == 12782:
        return struct.unpack_from(">ii", body) if len(body) == 24 else None
    if opcode != 13135:
        return None
    cursor = 0
    coordinates = {}
    fields = {}
    planting_layout = True

    def varint():
        nonlocal cursor, planting_layout
        value = 0
        for index in range(10):
            if cursor == len(body):
                raise ValueError("Truncated resource varint")
            byte = body[cursor]
            cursor += 1
            if index == 9 and byte > 1:
                raise ValueError("Overflowing resource varint")
            value |= (byte & 127) << (index * 7)
            if not byte & 128:
                if index and byte == 0:
                    planting_layout = False
                return value
        raise ValueError("Unterminated resource varint")

    try:
        while cursor < len(body):
            tag = varint()
            field, kind = tag >> 3, tag & 7
            if not field or field > (1 << 29) - 1:
                return None
            if kind == 0:
                value = varint()
                if field not in range(1, 9) or field in fields:
                    planting_layout = False
                fields[field] = value
                if field in (2, 3):
                    value = value - (1 << 64) if value >= 1 << 63 else value
                    if not -(1 << 31) <= value < (1 << 31):
                        return None
                    coordinates[field] = value
            elif kind in (1, 2, 5):
                planting_layout = False
                if field in (2, 3):
                    return None
                length = varint() if kind == 2 else (8 if kind == 1 else 4)
                if length > len(body) - cursor:
                    return None
                cursor += length
            else:
                return None
    except ValueError:
        return None
    if planting_only:
        # Qualify only planting.resource_packet's complete public zk layout.
        # Other protobuf forms remain visible but are never deduplicated.
        if (
            not planting_layout
            or tuple(fields) != tuple(range(1, 9))
            or not 0 < fields[1] < 1 << 31
            or not 0 <= fields[5] < 128
            or any(fields[field] != 0 for field in (6, 7, 8))
        ):
            return None
        altitude = fields[4] - (1 << 64) if fields[4] >= 1 << 63 else fields[4]
        if not -(1 << 15) <= altitude < 1 << 15:
            return None
    return (coordinates[2], coordinates[3]) if set(coordinates) == {2, 3} else None


def _resource_appearance(body):
    """Read only the already qualified eight public varint fields.

    Keep publication independent of inventory/world catalogs: this boundary
    must also run during ordinary socket writes before gameplay initialization.
    """
    if resource_cell(13135, body, planting_only=True) is None:
        return None
    fields = {}
    cursor = 0
    while cursor < len(body):
        field = body[cursor] >> 3  # Qualified tags 8--64 occupy one byte.
        cursor += 1
        value, shift = 0, 0
        while True:
            byte = body[cursor]
            cursor += 1
            value |= (byte & 127) << shift
            if not byte & 128:
                break
            shift += 7
        fields[field] = value
    return fields


def _resource_stage_body(body, stage):
    cursor = 0
    while cursor < len(body):
        tag = body[cursor]
        start = cursor + 1
        cursor = start
        while body[cursor] & 128:
            cursor += 1
        cursor += 1
        if tag == 40:
            return body[:start] + bytes((stage,)) + body[cursor:]
    raise ValueError("Public resource appearance has no stage")


def _resource_stage_packet(body, stage):
    fields = _resource_appearance(body)
    if fields is None:
        raise ValueError("Unknown public resource appearance")
    signed = lambda value: value - (1 << 64) if value >= 1 << 63 else value
    return _frame(
        12782,
        struct.pack(
            ">iihhqi",
            signed(fields[2]),
            signed(fields[3]),
            signed(fields[4]),
            stage,
            0,
            0,
        ),
    )


_SCOPE_FIELDS = ("session_id", "generation", "account_id", "map_id", "instance_id")
_STATE_OBJECT_TYPES = {
    "Door",
    "GenericActivableInteractiveElement",
    "Stele",
    "Teleporter",
}
_STATE_HEADER = bytes.fromhex("01020000000602")


def _frame(opcode, body):
    return struct.pack(">IH", len(body) + 6, opcode) + body


def _complete_element_state(record):
    """Only the standalone field-2 layout with no additional actions."""
    return (
        len(record) == 29
        and record[8:10] == b"\x00\x13"
        and record[10:17] == _STATE_HEADER
        and all(flag in (0, 1) for flag in record[19:25])
        and record[25:] == b"\x00" * 4
    )


def _object_partition(row):
    return math.floor(row["x"] / 18), math.floor(row["y"] / 18)


def _story_pickup(body):
    """Recognize one cwG placement allocated from the private story UID range."""
    if len(body) < 29:
        return None
    count, uid, template, size = struct.unpack_from(">HqqH", body)
    if (
        count != 1
        or not npc_actor_identity.MINIMUM <= uid <= npc_actor_identity.MAXIMUM
        or template <= 0
        or size + 28 != len(body)
    ):
        return None
    packed = struct.unpack_from(">Q", body, len(body) - 8)[0]
    if packed >> 46:
        return None
    x = (packed >> 28) - 131071
    y = ((packed >> 10) & 0x3FFFF) - 131071
    return uid, (x // 18, y // 18)


class InteractivePublication:
    def __init__(
        self,
        catalog,
        trace=None,
        *,
        trace_ids=None,
        trace_account_id=None,
        trace_limit=512,
        attachment_projector=None,
        baseline_state=None,
    ):
        self.catalog = catalog
        self.trace = trace
        self.trace_ids = None if trace_ids is None else frozenset(trace_ids)
        self.trace_account_id = trace_account_id
        self.trace_limit = max(0, int(trace_limit))
        self.trace_count = 0
        self.attachment_projector = attachment_projector
        self.baseline_state = baseline_state
        self._catalog_cache = {}
        self.clear()

    def clear(self):
        self.scene_context = object()
        self.identity = None
        self.visible = None
        self.attached = set()
        self.resource_appearances = {}
        self.element_states = {}
        self.paid_steles = {}
        self.pickups = {}

    def transform(self, data, scope):
        """Validate an entire framed write before committing publication state."""
        if not scope:
            return data
        frames = []
        cursor = 0
        while cursor < len(data):
            if len(data) - cursor < 6:
                raise ValueError("Truncated outgoing frame")
            length, opcode = struct.unpack_from(">IH", data, cursor)
            if length < 6 or length > len(data) - cursor:
                raise ValueError("Invalid outgoing frame length")
            body = data[cursor + 6 : cursor + length]
            records = refresh_snapshots(body) if opcode == 13984 else None
            if opcode == 12318 and len(body) != 8:
                raise ValueError("Invalid interactive loader position")
            frames.append((opcode, body, records, data[cursor : cursor + length]))
            cursor += length
        instance = scope.get("instance_id")
        private = type(instance) is int and (1 << 57) < instance < (1 << 60)
        if not any(
            opcode in (13984, 12344, 12318, 13256, 13974, 13135, 12782)
            or self.element_states
            and opcode in (13411, 13664)
            or private
            and opcode == 13664
            or self.pickups
            and opcode == 13082
            for opcode, _, _, _ in frames
        ):
            return data
        identity = tuple(scope.get(key) for key in _SCOPE_FIELDS)
        scene_context = self.scene_context if identity == self.identity else object()
        visible = self.visible if identity == self.identity else None
        attached = set(self.attached) if identity == self.identity else set()
        resource_appearances = (
            dict(self.resource_appearances) if identity == self.identity else {}
        )
        element_states = dict(self.element_states) if identity == self.identity else {}
        # Stele payments belong to the visit. The same client may unload a
        # partition or reload this map after a failed attempt within that visit.
        paid_steles = dict(self.paid_steles) if identity == self.identity else {}
        pickups = dict(self.pickups) if identity == self.identity else {}
        track_elements = (
            self.baseline_state is not None and (scope.get("instance_id") or 0) > 0
        )
        map_id = scope.get("map_id")
        if map_id not in self._catalog_cache:
            self._catalog_cache[map_id] = {
                row["id"]: dict(row) for row in self.catalog(map_id)
            }
        rows = self._catalog_cache[map_id]
        output = []
        events = []

        def emit_event(object_id, source, opcode, operation):
            events.append(
                dict(
                    scope,
                    id=object_id,
                    source_opcode=source,
                    opcode=opcode,
                    operation=operation,
                )
            )

        for opcode, body, records, original in frames:
            # Native ciu handles every 13974 by clearing cdE, even when the
            # map and instance are unchanged and no 13256 precedes it.
            if opcode in (13256, 13974):
                scene_context = object()
                attached.clear()
                resource_appearances.clear()
                element_states.clear()
                pickups.clear()
                visible = None
                output.append(original)
            elif opcode == 12318:
                x, y = struct.unpack(">ii", body)
                cx, cy = math.floor(x / 18), math.floor(y / 18)
                visible = frozenset(
                    (cx + dx, cy + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)
                )
                retained = set()
                for object_id in attached:
                    row = rows[object_id]
                    cell = _object_partition(row)
                    if cell in visible:
                        retained.add(object_id)
                    else:
                        emit_event(object_id, 12318, None, "unload")
                attached = retained
                pickups = {
                    uid: entry for uid, entry in pickups.items() if entry[0] in visible
                }
                element_states = {
                    object_id: state
                    for object_id, state in element_states.items()
                    if _object_partition(rows[object_id]) in visible
                }
                resource_appearances = {
                    position: payload
                    for position, payload in resource_appearances.items()
                    if (math.floor(position[0] / 18), math.floor(position[1] / 18))
                    in visible
                }
                output.append(original)
            elif opcode in (13135, 12782):
                position = resource_cell(opcode, body)
                if position is None:
                    # Unknown resource traffic cannot certify that a previous
                    # appearance still exists, including unknown12782 retirements.
                    resource_appearances.clear()
                    output.append(original)
                elif visible is not None:
                    cell = (math.floor(position[0] / 18), math.floor(position[1] / 18))
                    if cell in visible:
                        if opcode == 12782:
                            _x, _y, _z, stage, owner, metadata = struct.unpack(
                                ">iihhqi", body
                            )
                            previous = resource_appearances.get(position)
                            if (
                                previous is not None
                                and 0 < stage < 128
                                and owner == metadata == 0
                            ):
                                # cFJ mutates the resource already registered at
                                # XY. Only stage zero starts native retirement;
                                # growth must not forget this peer's appearance.
                                resource_appearances[position] = _resource_stage_body(
                                    previous, stage
                                )
                            else:
                                resource_appearances.pop(position, None)
                        elif resource_appearances.get(position) == body:
                            continue
                        elif (
                            resource_cell(opcode, body, planting_only=True) is not None
                        ):
                            previous = resource_appearances.get(position)
                            before = (
                                _resource_appearance(previous)
                                if previous is not None
                                else None
                            )
                            after = _resource_appearance(body)
                            if before is not None and all(
                                before[field] == after[field]
                                for field in (1, 2, 3, 4, 6, 7, 8)
                            ):
                                # A snapshot of an existing resource's new
                                # stage is a native cFJ update, not another
                                # cFL constructor at the occupied XY.
                                output.append(_resource_stage_packet(body, after[5]))
                                if after[5] == 0:
                                    resource_appearances.pop(position, None)
                                else:
                                    resource_appearances[position] = body
                                continue
                            resource_appearances[position] = body
                        else:
                            resource_appearances.pop(position, None)
                        output.append(original)
            elif opcode == 13984:
                additions = []
                updates = []
                for record in records:
                    object_id = struct.unpack_from(">q", record)[0]
                    row = rows.get(object_id)
                    if row is None:
                        additions.append(record)
                        emit_event(object_id, opcode, 13984, "passthrough")
                        continue
                    cell = _object_partition(row)
                    if visible is None:
                        emit_event(object_id, opcode, None, "awaiting_loader")
                        continue
                    if cell not in visible:
                        emit_event(object_id, opcode, None, "outside_visible")
                        continue
                    if track_elements and row.get("type") in _STATE_OBJECT_TYPES:
                        if object_id in paid_steles and _complete_element_state(record):
                            record = paid_steles[object_id]
                        previous, authoritative = element_states.get(
                            object_id, (None, False)
                        )
                        if _complete_element_state(record):
                            retained = row.get("auto", False) or object_id in attached
                            # A movement snapshot carries the installed default.
                            # Once the run publishes its own state, that default
                            # cannot overwrite a retained object.
                            if retained and (
                                record == previous
                                or authoritative
                                and record[10:]
                                == self.baseline_state(map_id, object_id)
                            ):
                                continue
                            element_states[object_id] = (record, authoritative)
                        elif previous is not None or authoritative:
                            element_states[object_id] = (None, authoritative)
                    if row.get("auto", False) or object_id in attached:
                        updates.append(record)
                        emit_event(object_id, opcode, 12344, "update")
                    else:
                        projected = (
                            None
                            if self.attachment_projector is None
                            else self.attachment_projector(row, scope)
                        )
                        if projected is None:
                            additions.append(record)
                        else:
                            output.append(_frame(*projected))
                            element_states.pop(object_id, None)
                        attached.add(object_id)
                        emit_event(
                            object_id,
                            opcode,
                            13984 if projected is None else projected[0],
                            "attach",
                        )
                if additions:
                    output.append(
                        _frame(
                            13984,
                            struct.pack(">h", len(additions)) + b"".join(additions),
                        )
                    )
                output.extend(_frame(12344, record) for record in updates)
            elif opcode == 12344 and len(body) >= 10:
                object_id, size = struct.unpack_from(">qH", body)
                row = rows.get(object_id)
                if (
                    track_elements
                    and row is not None
                    and row.get("type") == "Stele"
                    and _complete_element_state(body)
                ):
                    if body[17:19] == b"\x00\x01":
                        paid_steles[object_id] = body
                    else:
                        paid_steles.pop(object_id, None)
                    # A distant party member cannot update a nonexistent bDS.
                    # Its first real 13984 attachment will carry the paid state.
                    if (
                        visible is None
                        or _object_partition(row) not in visible
                        or not (row.get("auto", False) or object_id in attached)
                    ):
                        continue
                if (
                    track_elements
                    and row is not None
                    and row.get("type") in _STATE_OBJECT_TYPES
                    and visible is not None
                    and _object_partition(row) in visible
                    and (row.get("auto", False) or object_id in attached)
                ):
                    previous, authoritative = element_states.get(
                        object_id, (None, False)
                    )
                    if _complete_element_state(body):
                        element_states[object_id] = (body, True)
                        if body == previous:
                            continue
                    elif previous is not None or authoritative:
                        element_states[object_id] = (None, authoritative)
                output.append(original)
                if size == len(body) - 10:
                    emit_event(object_id, opcode, opcode, "update")
            else:
                if opcode == 13411:
                    # A native scene may change an object's local animation.
                    element_states = {
                        object_id: (None, authoritative)
                        for object_id, (_, authoritative) in element_states.items()
                    }
                elif opcode == 13664 and len(body) >= 8:
                    element_states.pop(struct.unpack_from(">q", body)[0], None)
                    # Combat settlement and scene hydration share this write gate.
                    # A retained dynamic IE cannot be created twice in one partition.
                    placement = _story_pickup(body) if private else None
                    if placement is not None:
                        uid, region = placement
                        entry = (region, scope.get("character_id"), body)
                        previous = pickups.pop(uid, None)
                        if visible is not None and region in visible:
                            if len(pickups) < 64:
                                pickups[uid] = entry
                            if previous == entry:
                                continue
                elif opcode == 13082 and pickups:
                    # cwH can remove several instances in one packet.
                    if len(body) < 2 or 2 + 8 * struct.unpack_from(">H", body)[
                        0
                    ] != len(body):
                        pickups.clear()
                    else:
                        for (uid,) in struct.iter_unpack(">q", body[2:]):
                            pickups.pop(uid, None)
                output.append(original)
        result = b"".join(output)
        self.scene_context = scene_context
        self.identity, self.visible, self.attached = identity, visible, attached
        self.resource_appearances = resource_appearances
        self.element_states = element_states
        self.paid_steles = paid_steles
        self.pickups = pickups
        for event in events:
            if (
                self.trace is None
                or self.trace_count >= self.trace_limit
                or self.trace_ids is not None
                and event["id"] not in self.trace_ids
                or self.trace_account_id is not None
                and event.get("account_id") != self.trace_account_id
            ):
                continue
            self.trace_count += 1
            self.trace(event)
        return result
