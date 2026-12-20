"""The city board's marked crate is a clue, not the original ambush."""

from types import SimpleNamespace
import struct

from psycopg.types.json import Jsonb
from postgres_case import PostgresCase
from wakfu_server import fight_store
from wakfu_server.achievements import source_quest_encounters as source, storage
from wakfu_server.combat_group_store import PersistentGroups


class AstrubRatifusTests(PostgresCase):
    def test_false_leads_and_owned_dock_victory(self):
        account = self.store.register("dock-ratifus", "isolated-password")["id"]
        hero = self.store.create_character(account, "Dock Search")["id"]
        generation = self.store.begin_session(account)
        self.store.select_character(account, generation, hero)
        document = source._read_document(
            source.SOURCE.with_name("astrub-city-2141.v1.json")
        )
        revision = document["native_metadata_revision"]
        (definition,) = document["definitions"]
        with self.store.connection() as db:
            db.execute(
                "INSERT INTO native_quest_metadata_releases(revision,source_sha256,source_export,definition_count) VALUES(%s,%s,%s,1)",
                (revision, Jsonb({"fixture": "Ratifus Rex"}), b"astrub city"),
            )
            db.execute(
                "INSERT INTO native_quest_metadata_definitions(revision,definition_id,data) VALUES(%s,2141,%s)",
                (revision, Jsonb(dict(native=definition))),
            )
            db.execute(
                "UPDATE characters SET level=21,map_id=527,instance_id=0 WHERE id=%s",
                (hero,),
            )
            state = storage.load_locked(db, hero)
            state.update(
                running=[2141],
                active=[2135, 2140, 2141],
                completed=[2135, 2140],
                objectives=[],
                tracking=[2141],
                completion_dates={"2135": 1, "2140": 1},
                active_periods={},
                active_unknown=[],
            )
            storage.store(db, hero, state)
            self.assertEqual(
                source.publish(db, document, revision), dict(quests=1, sources=4)
            )

        groups = PersistentGroups(self.store)
        now = [self.store.clock()]
        self.store.clock = lambda: now[0]

        def search(identity, x, y):
            with self.store.connection() as db:
                db.execute(
                    "UPDATE characters SET x=%s,y=%s,z=0 WHERE id=%s", (x, y, hero)
                )
            character = self.store.character(account, hero)
            body = struct.pack(">qHH", identity, 0, 0)
            self.assertTrue(source.recognizes(527, body))
            self.assertFalse(source.recognizes(527, body[:-1]))
            self.assertFalse(source.recognizes(527, body[:-1] + b"\x01"))
            result = source.interact(
                self.store,
                groups,
                account,
                generation,
                character,
                body,
                loaded=True,
                blocked=False,
            )
            self.assertEqual(result["packets"], [])
            self.assertIsNone(result["target"])

            def finish():
                return source.complete_operation(
                    self.store,
                    groups,
                    account,
                    generation,
                    character,
                    result["ticket"],
                    loaded=True,
                    blocked=False,
                )

            now[0] += 2.9
            self.assertIn("ticket", finish())
            now[0] += 0.2
            ended = finish()
            replay = finish()
            self.assertEqual(replay["packets"], [])
            self.assertIsNone(replay["target"])
            return character, ended

        for source_id, x, y in ((23937, 107, -6), (23939, 103, -11), (23938, 104, -19)):
            _, clue = search(source_id, x, y)
            self.assertIsNone(clue["target"])
            ((opcode, payload),) = clue["packets"]
            self.assertEqual(
                (opcode, struct.unpack_from(">qi", payload)), (13270, (hero, 1567))
            )
            self.assertFalse(groups.available(527, 0))

        owner, encounter = search(23936, 97, -26)
        self.assertEqual(encounter["scene_packet"][0], 12608)
        self.assertFalse(encounter.get("manual_attack"))
        (selected,) = groups.available(527, 0)
        members = list(selected["members"])
        (rex,) = members
        self.assertEqual((rex["ref"], rex["level"]), (3277, 18))
        self.assertEqual(encounter["target"]["id"], rex["id"])
        key = selected["key"]
        with self.store.connection() as db:
            self.assertNotIn(4235, storage.load_locked(db, hero)["objectives"])
            self.assertEqual(source.visible_groups(db, [selected], hero + 1), [])
            with self.assertRaisesRegex(ValueError, "another character"):
                source.admit(db, dict(owner, id=hero + 1), members, key)

        actors = {
            hero: SimpleNamespace(controlled=True, owner_id=account, team=0),
            rex["id"]: SimpleNamespace(controlled=False, team=1, hp=0),
        }
        for winner in (1, 0):
            fight_id = fight_store.create(
                self.store,
                account,
                generation,
                hero,
                on_created=lambda db, identity: source.bind_fight(
                    db, self.store, owner, identity, members, key
                ),
            )
            lease, _ = groups.claim(key, generation, fight_id)
            fight = SimpleNamespace(
                id=fight_id,
                phase="finished",
                winner=winner,
                actors=actors,
                events=[] if winner else [dict(kind="death", actor_id=rex["id"])],
            )
            with self.store.connection() as db:
                self.assertEqual(
                    source.started_packet(db, owner, fight, members),
                    (13411, struct.pack(">BiiB", 0, 14449, 1743, 0)),
                )
                groups.finish(lease, defeated=winner == 0, db=db)
                fight_store.finish(self.store, db, account, generation, hero, fight_id)
                packets = source.settle(db, self.store, owner, fight, members)
                self.assertEqual(
                    source.settle(db, self.store, owner, fight, members), []
                )
                state = storage.load_locked(db, hero)
                if winner:
                    self.assertEqual(packets, [])
                    self.assertNotIn(4235, state["objectives"])
                else:
                    self.assertEqual(
                        packets[0],
                        (13411, struct.pack(">BiiBq", 0, 14452, 1743, 1, key[2])),
                    )
                    self.assertIn(4235, state["objectives"])
                    self.assertIn(2141, state["completed"])
                    awards = db.execute(
                        "SELECT reward_key FROM character_achievement_reward_outbox "
                        "WHERE character_id=%s AND achievement_id=2141",
                        (hero,),
                    ).fetchall()
                    self.assertEqual(len(awards), 2)
            if winner:
                owner, retry = search(23936, 97, -26)
                self.assertEqual(retry["target"]["id"], rex["id"])
