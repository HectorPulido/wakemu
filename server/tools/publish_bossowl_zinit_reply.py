"""Publish the reviewed Bossowl dialogue repair over its exact predecessor."""

from copy import deepcopy
import json
import os
from pathlib import Path

from psycopg.types.json import Jsonb

from wakfu_server import quest_npc
from wakfu_server.postgres import Database


def publish(db, document):
    row = db.execute(
        "SELECT value FROM settings WHERE name=%s FOR UPDATE", (quest_npc.SETTING,)
    ).fetchone()
    if row is None:
        raise ValueError("Missing quest conversation publication")
    if row["value"] == document:
        quest_npc.publication(db)
        return False

    previous = deepcopy(document)
    bossowl = next(
        item
        for item in previous["placements"]
        if item["row"]["actor_id"] == -2251799934981709
    )
    graph = bossowl["graph"]
    graph[graph.index([2437, 10322, 4131])] = [2437, 10322, 0]
    graph.remove([4131, 10318, 2437])
    del bossowl["running_roots"], bossowl["running_root_branches"]
    if row["value"] != previous:
        raise ValueError("Current quest publication differs from expected predecessor")
    db.execute(
        "UPDATE settings SET value=%s WHERE name=%s",
        (Jsonb(document), quest_npc.SETTING),
    )
    quest_npc.publication(db)
    return True


def main():
    source = Path(quest_npc.__file__).with_name(
        "native_quest_conversation_contracts.json"
    )
    document = json.loads(source.read_text())
    database = Database(
        os.environ["WAKFU_DATABASE_URL"],
        password_file=os.environ.get("WAKFU_DATABASE_PASSWORD_FILE"),
    )
    try:
        with database.connection() as db, db.transaction():
            print("Bossowl Zinit reply updated:", publish(db, document))
    finally:
        database.close()


if __name__ == "__main__":
    main()
