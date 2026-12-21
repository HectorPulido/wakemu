"""Publish native HP dependencies before notifying TOTAL_HP subscribers."""
import struct


def health_dependency_order(payload):
    """Preserve every tA row, applying VIRTUAL_HP before the final HP row.

    Native bkG/bkC derives TOTAL_HP from HP and VIRTUAL_HP. ffh.b writes
    bounds directly, then notifies only when the row's current value changes.
    Publishing HP first can therefore cache a total using the old virtual
    maximum, without a later notification when virtual current stays zero.
    """
    if not isinstance(payload, bytes) or len(payload) < 2:
        raise ValueError("Invalid native characteristic table")
    count = struct.unpack_from(">H", payload)[0]
    if len(payload) != 2 + count * 17:
        raise ValueError("Invalid native characteristic table length")
    identities = payload[2::17]
    hp = identities.find(b"\x01")
    if hp < 0 or 92 not in identities or hp == count - 1:
        return payload
    if identities.rfind(b"\x01") == hp:
        start = 2 + hp * 17
        return payload[:start] + payload[start + 17 :] + payload[start : start + 17]
    # Preserve the relative order of duplicate rows in externally built tables.
    rows = [payload[start : start + 17] for start in range(2, len(payload), 17)]
    # Other native row ordering and all raw values remain untouched.
    return (
        payload[:2]
        + b"".join(row for row in rows if row[0] != 1)
        + b"".join(row for row in rows if row[0] == 1)
    )
