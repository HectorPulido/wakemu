"""Odgard's sign-up must only advance through the owned contest battle."""

import struct
from types import SimpleNamespace
from unittest.mock import patch

from postgres_case import PostgresCase
from psycopg.types.json import Jsonb
from wakfu_server import fight_store, npc_dialogue, quest_npc
from wakfu_server.achievements import (
    amakna_moogrr_contest as contest,
    conversation,
    source_quest_encounters as source,
    storage,
)
from wakfu_server.application import source_quest_encounter_dispatch
from wakfu_server.combat_group_store import PersistentGroups


class MoogrrContestTests(PostgresCase):
    def test_owner_only_retry_then_genuine_victory(self):
        account = self.store.register("moogrr-contest", "fixture-password")["id"]
        hero = self.store.create_character(account, "Moogrr Trial")["id"]
        generation = self.store.begin_session(account)
        self.store.select_character(account, generation, hero)
        document = source._read_document(source.SOURCE.with_name("amakna-4250.v1.json"))
        revision = document["native_metadata_revision"]
        with self.store.connection() as db:
            db.execute(
                "INSERT INTO native_quest_metadata_releases(revision,source_sha256,source_export,definition_count) VALUES(%s,%s,%s,%s)",
                (revision, Jsonb({}), b"contest", len(document["definitions"])),
            )
            for native in document["definitions"]:
                db.execute(
                    "INSERT INTO native_quest_metadata_definitions(revision,definition_id,data) VALUES(%s,%s,%s)",
                    (revision, native["d"], Jsonb(dict(native=native))),
                )
            db.execute(
                "UPDATE characters SET level=36,map_id=1134,instance_id=0,x=86,y=48,z=4 WHERE id=%s",
                (hero,),
            )
            state = storage.load_locked(db, hero)
            state.update(running=[4250, 4252], active=[4250, 4252], objectives=[])
            storage.store(db, hero, state)
            source.publish(db, document, revision)

        groups = PersistentGroups(self.store)
        owner = self.store.character(account, hero)
        speaker = dict(
            actor_id=contest.ACTOR,
            reference_id=4785,
            action_ids=[994],
            map_id=1134,
            instance_id=0,
            x=85,
            y=48,
            z=4,
            interaction_range=1,
        )
        placement = dict(
            row=speaker,
            graph=[[4292, 10599, 0]],
            interaction_anchor=dict(x=86, y=48, z=4),
        )
        publication = {"placements": [placement]}
        sent = []
        state = SimpleNamespace(
            character=owner,
            account_id=account,
            generation=generation,
            connection=None,
            service=None,
            loaded=True,
        )
        session = SimpleNamespace(
            state=state,
            environment_blocked=lambda: False,
            runtime=SimpleNamespace(
                STORE=self.store,
                COMBAT_GROUPS=groups,
                send=lambda connection, service, *packet: sent.append(packet),
            ),
            publish_settled_quest_packets=sent.extend,
        )

        def sign_up():
            dialogue = npc_dialogue.DialogueSession(
                graph={(4292, 10599): 0}, authorize_node=lambda node: node["id"] == 4292
            )
            dialogue.open(4292, contest.ACTOR, lambda *_: True)
            dialogue.quest_conversation_actor_id = contest.ACTOR
            dialogue.quest_publication_sha256 = conversation._digest(publication)
            state.npc_dialogue_session = dialogue
            state.outcome = dict(packets=[dialogue.choose(4292, 10599)])
            state.pending_guardian_attack = None
            for body in (b"bad", struct.pack(">ii", 4293, 10600)):
                state.body = body
                source_quest_encounter_dispatch.moogrr_contest(session)
                self.assertIsNone(state.pending_guardian_attack)
            state.body = struct.pack(">ii", 4292, 10599)
            with (
                patch.object(
                    quest_npc, "publication", return_value=(publication, {}, {})
                ),
                patch.object(quest_npc, "_row", return_value=(speaker, placement)),
            ):
                source_quest_encounter_dispatch.moogrr_contest(session)
            self.assertIn(b"beauty minigame", sent[-2][1])
            self.assertEqual(sent[-1][0], 12608)
            return struct.unpack(">qiihB", state.pending_guardian_attack)[0]

        with self.assertRaisesRegex(ValueError, "contract stage"):
            sign_up()
        self.assertFalse(groups.available(1134, 0))
        with self.store.connection() as db:
            ledger = storage.load_locked(db, hero)
            ledger.update(completed=[4251], completion_dates={"4251": 1})
            ledger["active"].append(4251)
            storage.store(db, hero, ledger)

        identity = sign_up()
        (selected,) = groups.available(1134, 0)
        key, members = selected["key"], list(selected["members"])
        (moogrr,) = members
        self.assertEqual(
            (moogrr["id"], moogrr["ref"], moogrr["level"]), (identity, 4757, 40)
        )
        self.assertNotEqual(tuple(moogrr[k] for k in "xyz"), (85, 48, 4))
        with self.store.connection() as db:
            self.assertTrue(source.solo_source_group(db, owner, members, key))
            self.assertEqual(source.visible_groups(db, [selected], hero + 1), [])
            with self.assertRaisesRegex(ValueError, "another character"):
                source.admit(db, dict(owner, id=hero + 1), members, key)
            self.assertNotIn(8804, storage.load_locked(db, hero)["objectives"])

        for winner in (1, 0):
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
            fight = SimpleNamespace(
                id=fight_id,
                phase="finished",
                winner=winner,
                actors={
                    hero: SimpleNamespace(controlled=True, owner_id=account, team=0),
                    identity: SimpleNamespace(
                        controlled=False, team=1, hp=100 if winner else 0
                    ),
                },
                events=[] if winner else [dict(kind="death", actor_id=identity)],
            )
            with self.store.connection() as db:
                groups.finish(lease, defeated=winner == 0, db=db)
                fight_store.finish(self.store, db, account, generation, hero, fight_id)
                result = source.settle(db, self.store, owner, fight, members)
                self.assertEqual(
                    source.settle(db, self.store, owner, fight, members), []
                )
                ledger = storage.load_locked(db, hero)
                self.assertEqual(bool(result), winner == 0)
                self.assertEqual(8804 in ledger["objectives"], winner == 0)
                self.assertNotIn(8805, ledger["objectives"])
                self.assertIn(4252, ledger["running"])
            if winner:
                self.assertEqual(sign_up(), identity)
        with self.assertRaisesRegex(ValueError, "contract stage"):
            sign_up()
