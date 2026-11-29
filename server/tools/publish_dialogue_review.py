"""Publish the reviewed dialogue batch over its exact local predecessor."""

import json
import os
from pathlib import Path

from psycopg.types.json import Jsonb

from wakfu_server import quest_npc
from wakfu_server.achievements.conversation import _digest
from wakfu_server.postgres import Database

PREDECESSOR = "c582ec752ce5b9d617248a1f4d0248790da80a5e7ed98e73f65edd99d3be5e2e"


def publish(db, document):
    if _digest(document) != quest_npc.source_contract_digest():
        raise ValueError("Dialogue review differs from its attested source")
    row = db.execute(
        "SELECT value FROM settings WHERE name=%s FOR UPDATE", (quest_npc.SETTING,)
    ).fetchone()
    if row is None:
        raise ValueError("Missing quest conversation publication")
    if row["value"] == document:
        quest_npc.publication(db)
        return False
    if _digest(row["value"]) != PREDECESSOR:
        raise ValueError("Quest conversation differs from the reviewed predecessor")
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
            print("Dialogue review updated:", publish(db, document))
    finally:
        database.close()


if __name__ == "__main__":
    main()
