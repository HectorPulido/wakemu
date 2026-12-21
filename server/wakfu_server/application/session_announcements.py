"""World requests emitted by ciu during selection and repeated by individual UI views."""

from .dispatch_result import DispatchResult


ROUTES = {649: 4, 677: 4, 12225: 3, 1026: 6, 13003: 3, 12010: 3, 14161: 6}


def dispatch(session):
    state = session.state
    runtime = session.runtime
    # These frames arrive after selection, often before the map-ready packet.
    # They must never activate a map or interrupt a pending gameplay action.
    if (
        state.service != "world"
        or state.route != ROUTES[state.opcode]
        or type(state.account_id) is not int
        or state.account_id <= 0
        or state.generation is None
        or not state.selected
        or not isinstance(state.character, dict)
        or type(state.character.get("account_id")) is not int
        or state.character["account_id"] != state.account_id
        or type(state.character.get("id")) is not int
        or state.character["id"] <= 0
    ):
        reason = "Invalid World announcement route or selection"
    else:
        with runtime.LOCK:
            lease = runtime.LIVE.get(state.account_id)
        if lease and lease[0] == state.generation and lease[1] is state.connection:
            if state.opcode in (649, 677):
                from .session_chat_pipes import handle

                state.chat_pipes_active = True
            elif state.opcode == 12225:
                from .session_reward_query import handle
            elif state.opcode == 1026:
                from .session_bootstrap_1026 import handle
            elif state.opcode == 14161:
                from .session_pvp_profile import handle
            else:
                from .session_languages import handle
            return handle(session, state.body)
        reason = "World announcement from a replaced session"
    runtime.record(event="request_rejected", opcode=state.opcode, reason=reason)
    return DispatchResult.CONTINUE


def clear_chat_pipes(session):
    state = session.state
    if getattr(state, "chat_pipes_active", False):
        session.runtime.CHANNELS.clear_subscriptions(state.account_id, state.generation)
        state.chat_pipes_active = False
