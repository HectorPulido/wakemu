"""The Ghost fight reply starts a retained, owner-only ordinary encounter."""

from pathlib import Path
import struct
from unittest import TestCase
from unittest.mock import patch

from postgres_case import PostgresCase
from psycopg.types.json import Jsonb
from tools.install_mission_bundle import load_bundle
from wakfu_server import npc_dialogue, quest_npc
from wakfu_server.achievements import (
    conversation,
    pandalucia_ghost_ambush as ghost,
    source_quest_encounters as source,
    storage,
)
from wakfu_server.combat_group_store import PersistentGroups


def terminal_choice(actor, document):
    session = npc_dialogue.DialogueSession(graph={(4686, 11545): 0})
    session.open(4686, actor, lambda *_: True)
    session.quest_conversation_actor_id = actor
    session.quest_publication_sha256 = conversation._digest(document)
    return session, [session.choose(4686, 11545)]


class GhostAmbushTests(TestCase):
    def test_requires_the_real_terminal_native_reply_from_the_qualified_actor(self):
        location = dict(map_id=1252, instance_id=0)
        session, packets = terminal_choice(ghost.ACTOR, {})
        self.assertTrue(ghost.accepted(session, location, ghost.CHOICE_BODY, packets))
        for body, reply in ((b"invalid", packets), (ghost.CHOICE_BODY, [])):
            self.assertFalse(ghost.accepted(session, location, body, reply))
        self.assertFalse(
            ghost.accepted(
                session, dict(location, instance_id=1), ghost.CHOICE_BODY, packets
            )
        )
        other, other_packets = terminal_choice(ghost.ACTOR + 1, {})
        self.assertFalse(
            ghost.accepted(other, location, ghost.CHOICE_BODY, other_packets)
        )
        self.assertFalse(source.recognizes(1252, struct.pack(">qHH", 11545, 0, 0)))


class GhostAmbushPostgresTests(PostgresCase):
    def test_actual_source_publication_spawns_only_the_same_owner_group_on_retry(self):
        bundle = load_bundle(
            Path(__file__).resolve().parents[1]
            / "wakfu_server/achievements/mission_batches/line24-pandalucia-ghost-ambush.json"
        )
        document = bundle["entries"][0]["document"]
        revision = bundle["native_metadata_revision"]
        native = document["definitions"][0]
        account = self.store.register("ghost-ambush", "test-fixture-password")["id"]
        owner = self.store.create_character(account, "Ghost Ambush")["id"]
        generation = self.store.begin_session(account)
        self.store.select_character(account, generation, owner)
        with self.store.connection() as db:
            db.execute(
                "UPDATE characters SET level=186,map_id=1252,instance_id=0,x=29,y=-186,z=-60 WHERE id=%s",
                (owner,),
            )
            db.execute(
                "INSERT INTO native_quest_metadata_releases "
                "(revision,source_sha256,source_export,definition_count) VALUES (%s,%s,%s,1)",
                (revision, Jsonb({}), b"ghost-ambush-metadata-fixture"),
            )
            db.execute(
                "INSERT INTO native_quest_metadata_definitions(revision,definition_id,data) VALUES (%s,4673,%s)",
                (revision, Jsonb({"native": native})),
            )
            state = storage.load_locked(db, owner)
            state.update(
                running=[4673], active=[4673], objectives=[9662, 9663, 9664, 9665]
            )
            storage.store(db, owner, state)
            source.publish(db, document, revision)
        location = self.store.character(account, owner)
        groups = PersistentGroups(self.store)
        speaker = dict(
            actor_id=ghost.ACTOR,
            reference_id=5092,
            action_ids=[1108],
            map_id=1252,
            instance_id=0,
            x=30,
            y=-186,
            z=-60,
            interaction_range=1,
        )
        placement = dict(
            row=speaker,
            graph=[[4686, 11545, 0]],
            interaction_anchor=dict(x=29, y=-186, z=-60),
        )
        publication = {"placements": [placement]}
        session, packets = terminal_choice(ghost.ACTOR, publication)

        def start():
            return ghost.start(
                self.store,
                groups,
                account,
                generation,
                location,
                session,
                ghost.CHOICE_BODY,
                packets,
            )

        with (
            patch.object(quest_npc, "publication", return_value=(publication, {}, {})),
            patch.object(quest_npc, "_row", return_value=(speaker, placement)),
        ):
            with self.assertRaisesRegex(ValueError, "owner's ritual"):
                start()
            self.assertFalse(groups.available(1252, 0))
            with self.store.connection() as db:
                state = storage.load_locked(db, owner)
                state["objectives"].append(9666)
                storage.store(db, owner, state)
            first = start()
            retry = start()
            self.assertEqual(first["target"], retry["target"])
            self.assertEqual(first["target"]["ref"], 5093)
        (group,) = groups.available(1252, 0)
        with self.store.connection() as db:
            self.assertTrue(
                ghost.owns_group(db, location, group["members"], group["key"])
            )
            self.assertEqual(source.visible_groups(db, [group], owner), [group])
            self.assertEqual(source.visible_groups(db, [group], owner + 1), [])
            with self.assertRaisesRegex(ValueError, "belongs to another character"):
                source.admit(
                    db, dict(location, id=owner + 1), group["members"], group["key"]
                )
            self.assertNotIn(9667, storage.load_locked(db, owner)["objectives"])
