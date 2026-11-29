"""Owner-only timed local hunt using the installed alley hiding places."""

from uuid import uuid4

from wakfu_server.achievements import storage
from wakfu_server.ecology_feedback import information

SOURCES = (22366, 22371, 22375, 22407)
HINTS = (
    "The scout left a trace near (-21, -6). You have three minutes to follow it.",
    "The scout moved on. Check the trace near (-52, -5).",
    "The trail turns toward (-45, -36).",
    "The scout is close. Search near (-20, -34).",
)
ATTEMPT_PREFIX = "srambad-hunt-attempt:"
WINDOW_MS = 180_000


def _now_ms(store):
    return int(store.now().timestamp() * 1000)


def on_alley_arrival(db, store, owner):
    """Called only after saving the authenticated native 1695 arrival in this transaction."""
    state = storage.load_locked(db, owner["id"])
    if 1975 not in state["running"]:
        return []
    token = uuid4().hex
    if not storage.record_event(
        db,
        owner["id"],
        ATTEMPT_PREFIX + token,
        {"token": token, "expires_ms": _now_ms(store) + WINDOW_MS},
    ):
        raise ValueError("Srambad hunt attempt token collided")
    return [information(HINTS[0])]


def expected_source(attempt, completed, now_ms):
    if attempt is None or now_ms >= attempt["expires_ms"]:
        return None
    prefix = list(SOURCES[: len(completed)])
    if list(completed) != prefix or len(prefix) == len(SOURCES):
        return None
    return SOURCES[len(prefix)]


def current(db, store, owner):
    attempt = db.execute(
        "SELECT payload FROM character_achievement_events "
        "WHERE character_id=%s AND event_key LIKE %s "
        "ORDER BY created_at DESC,event_key DESC LIMIT 1",
        (owner["id"], ATTEMPT_PREFIX + "%"),
    ).fetchone()
    if attempt is None:
        return None, None
    value = attempt["payload"]
    rows = db.execute(
        "SELECT payload FROM character_achievement_events "
        "WHERE character_id=%s AND event_key LIKE %s "
        "ORDER BY created_at,event_key",
        (owner["id"], "srambad-hunt-clue:" + value["token"] + ":%"),
    ).fetchall()
    return value, expected_source(
        value, [row["payload"]["source"] for row in rows], _now_ms(store)
    )


def attempt_for_source(db, store, owner, source):
    attempt, expected = current(db, store, owner)
    return attempt["token"] if expected == source else None


def allowed(db, store, owner, source):
    return attempt_for_source(db, store, owner, source) is not None


def finish_clue(db, store, owner, source):
    """The existing source ticket and approach fence qualify this timed clue."""
    attempt, expected = current(db, store, owner)
    if source != expected or source not in SOURCES[:-1]:
        return []
    if not storage.record_event(
        db,
        owner["id"],
        "srambad-hunt-clue:" + attempt["token"] + ":" + str(source),
        {"source": source},
    ):
        return []
    return [information(HINTS[SOURCES.index(source) + 1])]
