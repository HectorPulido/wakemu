"""Read-only PvP ladder entry requested by the passport and ranking views."""

import struct

from .dispatch_result import DispatchResult


def handle(session, payload):
    state = session.state
    if not state.loaded:
        reason = "PvP profile query requires a loaded character"
    elif not isinstance(payload, (bytes, bytearray)) or len(payload) != 8:
        reason = "Invalid PvP profile query length"
    elif struct.unpack(">q", payload)[0] < 0:
        reason = "Invalid PvP profile character ID"
    else:
        # cCB targets a public ladder entry. Zero occurs during client teardown.
        # World has no fxl ladder provider. cDG.dp reads an empty body as null
        # and cik leaves the cache alone. Never substitute the selected player.
        session.runtime.send(state.connection, "world", 14159, b"")
        return DispatchResult.FALLTHROUGH

    session.runtime.record(event="request_rejected", opcode=14161, reason=reason)
    return DispatchResult.CONTINUE
