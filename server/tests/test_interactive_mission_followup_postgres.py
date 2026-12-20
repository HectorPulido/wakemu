"""The Astrub reserve chest requires a personal victory before its follow-up."""

import hashlib
import json
from pathlib import Path
import struct
import unittest
from types import SimpleNamespace

from psycopg.types.json import Jsonb
from postgres_case import PostgresCase
from tools.install_mission_bundle import install_bundle, load_bundle
from wakfu_server import fight_store
from wakfu_server.combat_group_store import PersistentGroups
from wakfu_server.achievements import source_quest_encounters as source
from tools.install_quest_interactions import install as install_interactions
from wakfu_server.achievements import interactive_missions, mission_toolkit, storage

ROOT = Path(__file__).resolve().parents[1]
NATIVE_FIXTURE = ROOT / "tests/fixtures/native_astrub_low_level_contracts.json"
FOLLOWUP_PROFILE = (
    ROOT / "wakfu_server/achievements/mission_profiles/astrub-forest-followups.json"
)
INTERACTION_MANIFEST = ROOT / "tests/fixtures/legacy_astrub_reserve_interaction.json"


class InteractiveMissionFollowupPostgresTests(PostgresCase):
    def test_native_objective_completion_activates_followup_and_replay_does_not_duplicate_bread(
        self,
    ):
        account = self.store.register("wikan-followup", "isolated-test-password")["id"]
        character = self.store.create_character(account, "Wikan Follow")
        generation = self.store.begin_session(account)
        self.store.select_character(account, generation, character["id"])

        native_bytes = NATIVE_FIXTURE.read_bytes()
        native_document = json.loads(native_bytes)
        definitions = {
            row["d"]: row
            for row in native_document["definitions"]
            if row["d"] in {2158, 2159, 2190, 2191}
        }
        bundle = load_bundle(
            ROOT
            / "wakfu_server/achievements/mission_batches/astrub-reserve-ambush-v1.json"
        )
        revision = bundle["native_metadata_revision"]
        manifest = json.loads(INTERACTION_MANIFEST.read_text())
        body = struct.pack(">qHH", 23650, 0, 0)

        with self.store.connection() as db:
            db.execute(
                "INSERT INTO native_quest_metadata_releases "
                "(revision,source_sha256,source_export,definition_count) VALUES(%s,%s,%s,%s)",
                (
                    revision,
                    Jsonb({"fixture_sha256": hashlib.sha256(native_bytes).hexdigest()}),
                    native_bytes,
                    len(definitions),
                ),
            )
            for identity, definition in definitions.items():
                db.execute(
                    "INSERT INTO native_quest_metadata_definitions(revision,definition_id,data) "
                    "VALUES(%s,%s,%s)",
                    (revision, identity, Jsonb({"native": definition})),
                )
            self.assertEqual(1, install_interactions(db, manifest, revision))
            install_bundle(db, bundle, apply=True)
            install_bundle(db, bundle, apply=True)
            mission_toolkit.install(
                db, json.loads(FOLLOWUP_PROFILE.read_text()), activate=True
            )
            db.execute(
                "UPDATE characters SET map_id=888,instance_id=0,x=4,y=-2,z=0 WHERE id=%s",
                (character["id"],),
            )
            state = storage.load_locked(db, character["id"])
            state["running"] = [2158]
            state["completed"] = []
            state["objectives"] = []
            state["tracking"] = [2158]
            storage.store(db, character["id"], state)

        location = self.store.character(account, character["id"])
        groups = PersistentGroups(self.store)
        self.assertFalse(interactive_missions.binding_exists(self.store, 888, body))
        self.assertFalse(source.recognizes(888, body[:-1]))
        self.assertFalse(source.recognizes(888, struct.pack(">qHH", 23650, 0, 1)))
        self.assertFalse(source.recognizes(527, body))

        def click():
            started = source.interact(
                self.store,
                groups,
                account,
                generation,
                location,
                body,
                loaded=True,
                blocked=False,
            )
            self.assertIsNone(started["target"])
            if "ticket" not in started:
                return started
            return source.complete_operation(
                self.store,
                groups,
                account,
                generation,
                location,
                started["ticket"],
                loaded=True,
                blocked=False,
            )

        self.assertIsNone(click()["target"])
        with self.store.connection() as db:
            state = storage.load_locked(db, character["id"])
            state["objectives"] = [4274]
            storage.store(db, character["id"], state)

        first = click()
        self.assertEqual(first["packets"], [])
        self.assertEqual(first["scene_packet"][0], 12608)
        self.assertFalse(first.get("manual_attack"))
        (selected,) = groups.available(888, 0)
        key, original = selected["key"], list(selected["members"])
        self.assertNotIn((4, -3, 0), [(m["x"], m["y"], m["z"]) for m in original])
        self.assertEqual([(m["ref"], m["level"]) for m in original], [(3259, 2)] * 2)
        self.assertEqual(first["target"]["id"], original[0]["id"])
        with self.store.connection() as db:
            self.assertTrue(source.solo_source_group(db, location, original, key))
            self.assertEqual(
                source.visible_groups(db, [selected], character["id"] + 1), []
            )
            with self.assertRaisesRegex(ValueError, "another character"):
                source.admit(db, dict(location, id=character["id"] + 1), original, key)

        def begin():
            fight_id = fight_store.create(
                self.store,
                account,
                generation,
                character["id"],
                on_created=lambda db, identity: source.bind_fight(
                    db,
                    self.store,
                    location,
                    identity,
                    original,
                    key,
                ),
            )
            lease, claimed = groups.claim(key, generation, fight_id)
            self.assertEqual(list(claimed), original)
            return fight_id, lease

        owner = SimpleNamespace(controlled=True, owner_id=account, team=0)
        fight = SimpleNamespace(
            phase="finished",
            winner=1,
            actors={
                character["id"]: owner,
                **{
                    m["id"]: SimpleNamespace(controlled=False, team=1, hp=0)
                    for m in original
                },
            },
            events=[],
        )
        for withdrawn in (False, True):
            owner.pve_withdrawn = withdrawn
            fight.id, lease = begin()
            with self.store.connection() as db:
                groups.finish(lease, defeated=False, db=db)
                fight_store.finish(
                    self.store, db, account, generation, character["id"], fight.id
                )
                self.assertEqual(
                    source.settle(db, self.store, location, fight, original), []
                )
                state = storage.load_locked(db, character["id"])
                self.assertNotIn(4275, state["objectives"])
                self.assertNotIn(2159, state["running"])
            self.assertEqual(click()["target"]["id"], first["target"]["id"])

        owner.pve_withdrawn = False
        fight.id, lease = begin()
        fight.winner = 0
        fight.events = [dict(kind="death", actor_id=m["id"]) for m in original]
        with self.store.connection() as db:
            groups.finish(lease, defeated=True, db=db)
            fight_store.finish(
                self.store, db, account, generation, character["id"], fight.id
            )
            with self.assertRaisesRegex(ValueError, "original encounter"):
                source.settle(db, self.store, location, fight, original[:-1])
            packets = source.settle(db, self.store, location, fight, original)
            self.assertTrue({13832, 13422} <= {op for op, _ in packets})
            self.assertEqual(
                source.settle(db, self.store, location, fight, original), []
            )
            state = storage.load_locked(db, character["id"])
            self.assertIn(2158, state["completed"])
            self.assertIn(4275, state["objectives"])
            self.assertIn(2159, state["running"])
        self.assertIsNone(click()["target"])
        self.assertFalse(groups.available(888, 0))
        with self.store.connection() as db:
            self.assertEqual(
                db.execute(
                    "SELECT quantity FROM character_quest_items WHERE character_id=%s AND reference=12686",
                    (character["id"],),
                ).fetchone()["quantity"],
                20,
            )
            self.assertEqual(
                db.execute(
                    "SELECT count(*) FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
                    (character["id"], "quest-source-victory:" + source.ASTRUB_RESERVE),
                ).fetchone()["count"],
                1,
            )


if __name__ == "__main__":
    unittest.main()
