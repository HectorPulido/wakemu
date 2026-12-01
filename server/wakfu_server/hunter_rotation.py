"""Local hunter rotation day, independent of the world and combat clocks."""

DAY_MS = 86_400_000
SETTING = "local_hunter_rotation_day"


def effective_ms(db, now_ms):
    row = db.execute("SELECT value FROM settings WHERE name=%s", (SETTING,)).fetchone()
    if row is None:
        return now_ms
    day = row["value"]
    if type(day) is not int or not 0 <= day <= (2**63 - 1) // DAY_MS:
        raise ValueError("Invalid local hunter rotation day")
    return max(now_ms, day * DAY_MS)


def store_ms(store):
    now_ms = int(store.now().timestamp() * 1000)
    with store.connection() as db:
        return effective_ms(db, now_ms)
