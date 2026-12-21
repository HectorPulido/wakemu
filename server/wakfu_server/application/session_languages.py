"""Native World language advertisements for the authenticated connection."""

from .dispatch_result import DispatchResult


# ciu, bTe and dft pass ML.aVN() (Locale.getLanguage in lower case) to
# cpo. BV.aS emits raw UTF-8 without a size prefix. Both JP and JA emit ja.
_LOCALES = frozenset(b"fr en es pt de it nl ja ru ko ms tl".split())

# ddH.fgU sends cqp with the four bWw.blb checkboxes and a separate UH.d().
# UH's wire IDs skip 10. UNKNOWN_COMMUNITY is -1 narrowed to a byte.
_COMMUNITIES = frozenset((0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 12, 13, 14, 255))


def handle(session, payload):
    """Apply display settings without changing account policy or map readiness."""
    state = session.state
    opcode = state.opcode
    if type(payload) is bytes and len(payload) == 2:
        if opcode == 13003 and payload in _LOCALES:
            state.client_locale = payload.decode("utf-8")
            return DispatchResult.CONTINUE
        if opcode == 12010:
            mask, community = payload
            # ML.aK also accepts an empty selection. bWD stores these filters
            # per account and ddH.fgT applies them locally before advertising.
            if mask <= 0x0F and community in _COMMUNITIES:
                state.chat_language_mask = mask
                state.client_community = -1 if community == 255 else community
                return DispatchResult.CONTINUE
    session.runtime.record(
        event="request_rejected",
        opcode=opcode,
        reason="Invalid client locale"
        if opcode == 13003
        else "Invalid chat language preferences",
    )
    return DispatchResult.CONTINUE
