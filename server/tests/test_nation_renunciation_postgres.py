"""Migrant Song settlement through the published Bossowl quest dialogue."""

import hashlib
import json
from pathlib import Path
import struct

from psycopg.types.json import Jsonb

from postgres_case import PostgresCase
from wakfu_server import quest_npc
from wakfu_server.achievements import nation_renunciation, storage


ROOT = Path(__file__).resolve().parents[1]
CONTRACT = ROOT / "wakfu_server/maps/native_quest_conversation_contracts.json"
ACTOR = nation_renunciation.ACTOR
NATIVE_1323 = {
    "d": 1323,
    "aHe": "IsAchievementActive(1323)",
    "aeV": 4,
    "aqb": False,
    "bwX": 178,
    "cjG": 99,
    "cjH": True,
    "cjI": "not IsHero()",
    "cjJ": [
        {
            "d": 2440,
            "ckb": True,
            "ckc": "",
            "ckd": [
                {
                    "ckg": 0,
                    "ckh": 20,
                    "cki": 0,
                    "ckj": 527,
                    "native_class": "aJO",
                }
            ],
            "cke": "",
            "ckf": [],
            "native_class": "aJN",
        }
    ],
    "cjK": [],
    "cjL": 2592000,
    "cjM": False,
    "cjN": True,
    "cjO": False,
    "cjP": 1,
    "cjQ": 1,
    "cjR": True,
    "cjS": 1,
    "cjT": 0,
    "cjU": 0,
    "cjV": False,
    "cjW": False,
    "cjX": 0,
    "cjY": 0,
    "cjZ": 9,
    "cka": "",
    "isVisible": True,
    "getDuration": 0,
    "native_class": "aJM",
}


class NationRenunciationPostgresTests(PostgresCase):
    def test_bossowl_offer_debits_once_and_keeps_neutrality(self):
        from datetime import datetime, timedelta, timezone

        now = [datetime(2026, 1, 1, tzinfo=timezone.utc)]
        self.store.clock = lambda: now[0].timestamp()
        account = self.store.register("nation-renunciation", "isolated-password")["id"]
        character_id = self.store.create_character(account, "Migration Song")["id"]
        with self.store.connection() as db:
            db.execute(
                "UPDATE characters SET level=20,map_id=527,instance_id=0,x=86,y=4,z=0 WHERE id=%s",
                (character_id,),
            )
            db.execute(
                "INSERT INTO character_chat_nations(character_id,nation_id) VALUES(%s,30)",
                (character_id,),
            )
            db.execute(
                "UPDATE account_wallets SET kamas=4999 WHERE account_id=%s",
                (account,),
            )

            native_bytes = json.dumps([NATIVE_1323], separators=(",", ":")).encode()
            revision = hashlib.sha256(native_bytes).hexdigest()
            db.execute(
                "INSERT INTO native_quest_metadata_releases"
                "(revision,source_sha256,source_export,definition_count)"
                " VALUES(%s,%s,%s,%s)",
                (revision, Jsonb({"fixture_native_1323": revision}), native_bytes, 1),
            )
            db.execute(
                "INSERT INTO native_quest_metadata_definitions"
                "(revision,definition_id,data) VALUES(%s,%s,%s)",
                (revision, 1323, Jsonb({"native": NATIVE_1323})),
            )
            document = json.loads(CONTRACT.read_bytes())
            quest_npc.install(db, document, actor_ids={ACTOR})
            publication = quest_npc.publication(db)
            row = dict(
                db.execute(
                    "SELECT * FROM world_dialogue_npcs WHERE actor_id=%s", (ACTOR,)
                ).fetchone(),
                _quest_publication=publication,
            )

        generation = self.store.begin_session(account)
        self.store.select_character(account, generation, character_id)

        def owner():
            return self.store.character(account, character_id)

        def open_bossowl():
            return quest_npc.begin(
                self.store,
                account,
                generation,
                owner(),
                ACTOR,
                nation_renunciation.ACTION,
                character_provider=owner,
                rows_provider=lambda: [row],
            )[0]

        def choose(session, node, choice):
            return quest_npc.choose(
                self.store,
                account,
                generation,
                owner(),
                session,
                struct.pack(">ii", node, choice),
            )

        session = open_bossowl()
        choose(session, 2437, 10309)
        choose(session, 4128, 10310)
        with self.store.connection() as db:
            self.assertIn(1323, storage.load_locked(db, character_id)["running"])
            balance = db.execute(
                "SELECT kamas FROM account_wallets WHERE account_id=%s", (account,)
            ).fetchone()["kamas"]
            self.assertEqual(balance, 4999)
        with self.assertRaisesRegex(ValueError, "Dialogue choice was not offered"):
            choose(session, 4129, 10312)
        choose(session, 4129, 10316)

        with self.store.connection() as db:
            db.execute(
                "UPDATE account_wallets SET kamas=5000 WHERE account_id=%s",
                (account,),
            )
        session = open_bossowl()
        choose(session, 2437, 10314)
        choose(session, 4129, 10312)
        with self.store.connection() as db:
            state = storage.load_locked(db, character_id)
            balance = db.execute(
                "SELECT kamas FROM account_wallets WHERE account_id=%s", (account,)
            ).fetchone()["kamas"]
            self.assertEqual(balance, 0)
            self.assertIn(1323, state["completed"])
            self.assertIn(2440, state["objectives"])
            self.assertNotIn(1323, state["running"])
            self.assertIsNone(
                db.execute(
                    "SELECT 1 FROM character_chat_nations WHERE character_id=%s",
                    (character_id,),
                ).fetchone()
            )
            event_count = db.execute(
                "SELECT count(*) AS n FROM character_achievement_events WHERE character_id=%s AND left(event_key,27)='native-nation-renunciation:'",
                (character_id,),
            ).fetchone()["n"]
            from wakfu_server.characters import nation_state

            self.assertEqual(event_count, 1)
            self.assertEqual(nation_state.load(db, character_id), 0)

        # Refresh selection while neutral, then use the native enrollment flow.
        generation = self.store.begin_session(account)
        self.store.select_character(account, generation, character_id)
        from wakfu_server.characters import nation_state

        nation_state.enroll_with_progress(
            self.store,
            account,
            generation,
            character_id,
            struct.pack(">i", 31) + bytes(2),
        )
        # Re-enrollment is an ordinary player action; the native cooldown still
        # hides acceptance until the exact duration boundary.
        session = open_bossowl()
        choose(session, 2437, 10309)
        with self.assertRaisesRegex(ValueError, "Dialogue choice was not offered"):
            choose(session, 4128, 10310)
        now[0] += timedelta(seconds=NATIVE_1323["cjL"])
        generation = self.store.begin_session(account)
        self.store.select_character(account, generation, character_id)
        session = open_bossowl()
        choose(session, 2437, 10309)
        choose(session, 4128, 10310)
        with self.store.connection() as db:
            self.assertIn(1323, storage.load_locked(db, character_id)["running"])
        with self.assertRaises(ValueError):
            choose(session, 4129, 10312)
        with self.store.connection() as db:
            self.assertEqual(nation_state.load(db, character_id), 31)
            balance = db.execute(
                "SELECT kamas FROM account_wallets WHERE account_id=%s", (account,)
            ).fetchone()["kamas"]
            self.assertEqual(balance, 0)
