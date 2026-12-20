"""One inspection per personal battle and one successful three-wave run."""

import struct
from types import SimpleNamespace

from postgres_case import PostgresCase
from psycopg.types.json import Jsonb
from wakfu_server import fight_store
from wakfu_server.achievements import (
    combat_adapter,
    source_quest_encounters as source,
    storage,
)
from wakfu_server.combat_group_store import PersistentGroups


class ObservatoryWaveTests(PostgresCase):
    def test_owner_only_wave_loss_reset_and_single_completion(self):
        account = self.store.register("observatory", "fixture-password")["id"]
        hero = self.store.create_character(account, "Rift Keeper")["id"]
        generation = self.store.begin_session(account)
        self.store.select_character(account, generation, hero)
        document = source._read_document(
            source.SOURCE.with_name("xelorium-observatory-2497.v1.json")
        )
        revision = document["native_metadata_revision"]
        with self.store.connection() as db:
            db.execute(
                "INSERT INTO native_quest_metadata_releases(revision,source_sha256,source_export,definition_count) VALUES(%s,%s,%s,1)",
                (revision, Jsonb({}), b"observatory"),
            )
            db.execute(
                "INSERT INTO native_quest_metadata_definitions(revision,definition_id,data) VALUES(%s,2497,%s)",
                (revision, Jsonb(dict(native=document["definitions"][0]))),
            )
            db.execute(
                "UPDATE characters SET level=156,map_id=929,instance_id=0,x=4,y=-10,z=0 WHERE id=%s",
                (hero,),
            )
            ledger = storage.load_locked(db, hero)
            ledger.update(
                running=[2497],
                active=[2490, 2495, 2497],
                tracking=[2497],
                objectives=[],
                completed=[2490, 2495],
                completion_dates={"2490": 1, "2495": 1},
            )
            storage.store(db, hero, ledger)
            source.publish(db, document, revision)
        now = [self.store.clock()]
        self.store.clock = lambda: now[0]
        groups = PersistentGroups(self.store)
        body = struct.pack(">qHH", 25063, 0, 0)
        self.assertTrue(source.recognizes(929, body))
        self.assertFalse(source.recognizes(929, body[:-1]))
        owner = self.store.character(account, hero)

        def inspect():
            return source.interact(
                self.store,
                groups,
                account,
                generation,
                owner,
                body,
                loaded=True,
                blocked=False,
            )["ticket"]

        def finish(ticket):
            return source.complete_operation(
                self.store,
                groups,
                account,
                generation,
                owner,
                ticket,
                loaded=True,
                blocked=False,
            )

        seen = set()
        for wave, won in ((1, True), (2, False), (1, True), (2, True), (3, True)):
            ticket = inspect()
            self.assertIsNone(finish(ticket)["target"])
            now[0] += 3.1
            result = finish(ticket)
            self.assertIsNone(finish(ticket)["target"])
            self.assertIn(f"wave {wave} of 3".encode(), result["packets"][0][1])
            (selected,) = groups.available(929, 0)
            key, members = selected["key"], list(selected["members"])
            self.assertEqual(result["target"], members[0])
            self.assertEqual([m["ref"] for m in members], [3539, 3538, 3537][:wave])
            self.assertTrue(all(m["level"] == 156 for m in members))
            self.assertNotIn(key, seen)
            seen.add(key)
            with self.store.connection() as db:
                self.assertTrue(source.solo_source_group(db, owner, members, key))
                self.assertEqual(source.visible_groups(db, [selected], hero + 1), [])
                with self.assertRaisesRegex(ValueError, "another character"):
                    source.admit(db, dict(owner, id=hero + 1), members, key)
                self.assertNotIn(4941, storage.load_locked(db, hero)["objectives"])
            stale = inspect()
            fight_id = fight_store.create(
                self.store,
                account,
                generation,
                hero,
                on_created=lambda db, fid: source.bind_fight(
                    db, self.store, owner, fid, members, key
                ),
            )
            lease, _ = groups.claim(key, generation, fight_id)
            actors = {hero: SimpleNamespace(controlled=True, owner_id=account, team=0)}
            for m in members:
                actors[m["id"]] = SimpleNamespace(
                    controlled=False, team=1, hp=0 if won else 12
                )
            fight = SimpleNamespace(
                id=fight_id,
                phase="finished",
                winner=0 if won else 1,
                actors=actors,
                events=(
                    [dict(kind="death", actor_id=m["id"]) for m in members]
                    if won
                    else []
                ),
            )
            with self.store.connection() as db:
                groups.finish(lease, defeated=won, db=db)
                fight_store.finish(self.store, db, account, generation, hero, fight.id)
                if won:
                    packets = source.settle(db, self.store, owner, fight, members)
                else:
                    packets = combat_adapter.settle_participants(
                        db,
                        self.store,
                        fight,
                        [dict(account_id=account, character_id=hero)],
                        members,
                    )["packets_by_owner"][account]
                    self.assertIn(b"reset", packets[0][1])
                self.assertTrue(packets)
                self.assertEqual(
                    source.settle(db, self.store, owner, fight, members), []
                )
                ledger = storage.load_locked(db, hero)
                self.assertEqual(2497 in ledger["completed"], wave == 3)
                if wave < 3:
                    self.assertNotIn(4941, ledger["objectives"])
            now[0] += 3.1
            self.assertIsNone(finish(stale)["target"])
            self.assertFalse(groups.available(929, 0))
        with self.store.connection() as db:
            receipts = db.execute(
                "SELECT payload FROM character_achievement_events WHERE character_id=%s "
                "AND event_key='quest-source-victory:xel-2497-25063'",
                (hero,),
            ).fetchall()
            self.assertEqual([r["payload"]["fight_id"] for r in receipts], [fight_id])
