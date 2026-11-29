import json
import struct
import unittest
import uuid

from psycopg.types.json import Jsonb
from postgres_case import PostgresCase
from wakfu_server.characters import hero_wire, nation_state, social
from wakfu_server.company_authority import CompanySnapshot


ALLEGIANCE_DEFINITION = json.loads(
    '{"aHe":"False","aeV":2,"aqb":true,"bwX":2,"cjG":98,"cjH":false,"cjI":"",'
    '"cjJ":[{"ckb":false,"ckc":"","ckd":[],"cke":"","ckf":[],"d":4332,"native_class":"aJN"}],'
    '"cjK":[],"cjL":0,"cjM":false,"cjN":false,"cjO":false,"cjP":35,"cjQ":1,"cjR":false,'
    '"cjS":-1,"cjT":0,"cjU":0,"cjV":false,"cjW":false,"cjX":0,"cjY":0,"cjZ":6,"cka":"",'
    '"d":2192,"getDuration":0,"isVisible":false,"native_class":"aJM"}'
)


class NationCodecTests(unittest.TestCase):
    def test_public_chooser_command_and_exact_native_list(self):
        self.assertTrue(nation_state.local_selection_request(" !NACION "))
        for text in ("!naciones", "hola", ""):
            self.assertFalse(nation_state.local_selection_request(text))
        with self.assertRaisesRegex(ValueError, "Uso"):
            nation_state.local_selection_request("!nacion 30")
        opcode, body = nation_state.selection_packet({30: 1, 31: 2, 34: 1})
        self.assertEqual(opcode, 14006)
        self.assertEqual(struct.unpack_from(">i", body)[0], 4)
        self.assertEqual(len(body), 100)
        for index, identity in enumerate((30, 31, 32, 33)):
            row = struct.unpack_from(">iifiii", body, 4 + index * 24)
            self.assertEqual(
                row, (identity, 0, {30: 0.25, 31: 0.5}.get(identity, 0), 0, 0, 0)
            )
        with self.assertRaises(ValueError):
            nation_state.selection_packet({1: 1})

    def test_native_ids_and_exact_enrollment_layout(self):
        for value in (30, 31, 32, 33):
            body = struct.pack(">i", value) + bytes(2)
            self.assertEqual(nation_state.decode_enrollment(body), value)
            self.assertEqual(nation_state.nation_id({"nation_id": value}), value)
            self.assertEqual(nation_state.synchro({"nation_id": value}), bytes(27))
        for body in (
            bytes(6),
            struct.pack(">i", 1) + bytes(2),
            struct.pack(">i", 30),
            struct.pack(">i", 30) + b"\0\1",
        ):
            with self.assertRaises(ValueError):
                nation_state.decode_enrollment(body)
        self.assertEqual(nation_state.nation_id({"nation_id": 34}), 34)
        with self.assertRaises(ValueError):
            nation_state.decode_enrollment(struct.pack(">i", 34) + bytes(2))
        for value in (True, -1, 1, 35, "30"):
            with self.assertRaises(ValueError):
                nation_state.nation_id({"nation_id": value})

    def test_company_uses_authoritative_character_nation(self):
        self.assertEqual(
            struct.unpack_from(
                ">i",
                social.company(
                    7,
                    {
                        "id": 9,
                        "nation_id": 32,
                        "equipment_criterion_context": {
                            "company_snapshot": CompanySnapshot(
                                7, 9, 32, 0, 3, True
                            ).record()
                        },
                    },
                ),
                16,
            )[0],
            32,
        )
        self.assertEqual(nation_state.nation_id(None), 0)
        opcode, body = hero_wire.company(
            7, 9, nation_id=34, company_snapshot=CompanySnapshot(7, 9, 34, 0, 1, True)
        )
        self.assertEqual(opcode, 13873)
        self.assertEqual(struct.unpack_from(">i", body, 24)[0], 34)


class NationPersistenceTests(PostgresCase):
    def test_enrollment_is_durable_character_scoped_and_cannot_reenroll(self):
        account = self.store.register("nation" + uuid.uuid4().hex[:10], "password")[
            "id"
        ]
        first = self.store.create_character(account, "NationAlpha")
        sibling = self.store.create_character(account, "NationBravo")
        previous_citizen = self.store.create_character(account, "NationCharlie")
        generation = self.store.begin_session(account, ttl=10000)
        self.store.select_character(account, generation, previous_citizen["id"])
        nation_state.enroll(
            self.store,
            account,
            generation,
            previous_citizen["id"],
            struct.pack(">i", 32) + bytes(2),
        )
        with self.store.connection() as db:
            db.execute(
                "INSERT INTO native_quest_metadata_releases"
                "(revision,source_sha256,source_export,definition_count) "
                "VALUES(%s,%s,%s,1)",
                (
                    nation_state.ALLEGIANCE_REVISION,
                    Jsonb({}),
                    b"test native definition",
                ),
            )
            db.execute(
                "INSERT INTO native_quest_metadata_definitions(revision,definition_id,data) "
                "VALUES(%s,2192,%s)",
                (
                    nation_state.ALLEGIANCE_REVISION,
                    Jsonb({"native": dict(ALLEGIANCE_DEFINITION, cjI="False")}),
                ),
            )
        self.store.select_character(account, generation, first["id"])
        self.assertEqual(
            nation_state.open_selection(self.store, account, generation, first["id"]),
            nation_state.selection_packet({32: 1}),
        )
        with self.assertRaisesRegex(ValueError, "Unqualified native allegiance"):
            nation_state.enroll(
                self.store,
                account,
                generation,
                first["id"],
                struct.pack(">i", 30) + bytes(2),
            )
        self.assertEqual(self.store.character(account, first["id"])["nation_id"], 0)
        with self.store.connection() as db:
            db.execute(
                "UPDATE native_quest_metadata_definitions SET data=%s WHERE revision=%s "
                "AND definition_id=2192",
                (
                    Jsonb({"native": ALLEGIANCE_DEFINITION}),
                    nation_state.ALLEGIANCE_REVISION,
                ),
            )
        enrolled, packets = nation_state.enroll_with_progress(
            self.store,
            account,
            generation,
            first["id"],
            struct.pack(">i", 30) + bytes(2),
        )
        self.assertEqual(enrolled["nation_id"], 30)
        self.assertIn((13832, struct.pack(">qi", first["id"], 4332)), packets)
        completion_packets = [body for opcode, body in packets if opcode == 13422]
        self.assertEqual(len(completion_packets), 1)
        self.assertEqual(
            struct.unpack_from(">qi", completion_packets[0]), (first["id"], 2192)
        )
        with self.assertRaises(ValueError):
            nation_state.open_selection(self.store, account, generation, first["id"])
        self.assertEqual(self.reopen().character(account, first["id"])["nation_id"], 30)
        self.assertEqual(self.store.character(account, sibling["id"])["nation_id"], 0)
        with self.assertRaises(ValueError):
            nation_state.enroll(
                self.store,
                account,
                generation,
                first["id"],
                struct.pack(">i", 31) + bytes(2),
            )
        with self.assertRaises(ValueError):
            nation_state.enroll(
                self.store,
                account,
                generation,
                sibling["id"],
                struct.pack(">i", 31) + bytes(2),
            )
        generation = self.store.begin_session(account, ttl=10000)
        self.assertEqual(
            self.store.select_character(account, generation, first["id"])["nation_id"],
            30,
        )
        self.store.select_character(account, generation, sibling["id"])
        self.assertEqual(
            nation_state.open_selection(self.store, account, generation, sibling["id"]),
            nation_state.selection_packet({30: 1, 32: 1}),
        )
        with self.assertRaises(ValueError):
            nation_state.open_selection(self.store, account, "stale", sibling["id"])
        with self.assertRaises(ValueError):
            nation_state.enroll(
                self.store,
                account,
                "stale",
                first["id"],
                struct.pack(">i", 32) + bytes(2),
            )
        self.store.select_character(account, generation, previous_citizen["id"])
        with self.store.connection() as db:
            first_state, sibling_state, previous_state = tuple(
                db.execute(
                    "SELECT snapshot FROM character_achievement_authority WHERE character_id=%s",
                    (character_id,),
                ).fetchone()["snapshot"]
                for character_id in (first["id"], sibling["id"], previous_citizen["id"])
            )
            self.assertIn(4332, first_state["objectives"])
            self.assertIn(2192, first_state["completed"])
            self.assertNotIn(4332, sibling_state["objectives"])
            self.assertNotIn(2192, sibling_state["completed"])
            self.assertNotIn(4332, previous_state["objectives"])
            self.assertNotIn(2192, previous_state["completed"])
            self.assertEqual(
                db.execute(
                    "SELECT character_id,payload FROM character_achievement_events "
                    "WHERE event_key='nation-enrollment:2192'"
                ).fetchall(),
                [
                    {
                        "character_id": first["id"],
                        "payload": dict(
                            previous_nation_id=0,
                            nation_id=30,
                            achievement_id=2192,
                            objective_id=4332,
                        ),
                    }
                ],
            )
