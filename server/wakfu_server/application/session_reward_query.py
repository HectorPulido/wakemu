"""Read-only native Rewards view requested by csD at login and dialog open."""

import struct

from .dispatch_result import DispatchResult


# cAB.dp reads an int32 byte length, then ciu passes exactly those bytes to
# AZ.cT (rewards.proto Rewards, only repeated RewardsContainer field 1).
# Local World has no claimable RewardsContainer source. Achievement and task
# outboxes deliver separately, and 13369 publishes the independent Gifts list.
_EMPTY_REWARDS = struct.pack(">i", 0)


def handle(session, payload):
    """The dispatcher admits selected World sessions on route 3, even pre-load."""
    state = session.state
    character = state.character
    if not isinstance(payload, (bytes, bytearray)) or len(payload) != 8:
        reason = "Invalid reward query length"
    elif (
        not isinstance(character, dict)
        or type(character.get("id")) is not int
        or character["id"] <= 0
        or type(character.get("account_id")) is not int
        or character["account_id"] != state.account_id
        or struct.unpack(">q", payload)[0] != character["id"]
    ):
        reason = "Reward query does not match selected character"
    else:
        session.runtime.send(state.connection, state.service, 12317, _EMPTY_REWARDS)
        return DispatchResult.FALLTHROUGH

    session.runtime.record(event="request_rejected", opcode=12225, reason=reason)
    return DispatchResult.FALLTHROUGH
