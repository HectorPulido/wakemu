"""Parent progress when a child finishes before its native prerequisite."""

import json
from pathlib import Path
import struct

from psycopg.types.json import Jsonb

from postgres_case import PostgresCase
from test_conversation_mission_link_settlement_postgres import (
    CONVERSATION_CONTRACT,
    OfferedConversation,
)
from wakfu_server.achievements import (
    conversation,
    mission_character_events,
    mission_toolkit,
    storage,
)


class EarlyChildLinksTests(PostgresCase):
    def prepare(self, *, objectives, children, active=True):
        account = self.store.register("early-child", "isolated-test-password")["id"]
        character = self.store.create_character(account, "Early Child")
        generation = self.store.begin_session(account)
        self.store.select_character(account, generation, character["id"])
        contract = json.loads(CONVERSATION_CONTRACT.read_text())
        profile = json.loads(
            (
                Path(mission_toolkit.__file__).parent
                / "mission_profiles"
                / "ereboria-pirate-continuation.json"
            ).read_text()
        )
        profile.update(bindings=[], activations=[])
        definitions = {
            row["d"]: row
            for row in contract["definitions"]
            if row["d"] in (5059, 5046, 5052, 5050)
        }
        with self.store.connection() as db:
            revision = "d" * 64
            db.execute(
                "INSERT INTO native_quest_metadata_releases"
                "(revision,source_sha256,source_export,definition_count) "
                "VALUES(%s,%s,%s,%s)",
                (
                    revision,
                    Jsonb({"fixture": "early-child"}),
                    b"child",
                    len(definitions),
                ),
            )
            for identity, definition in definitions.items():
                db.execute(
                    "INSERT INTO native_quest_metadata_definitions"
                    "(revision,definition_id,data) VALUES(%s,%s,%s)",
                    (revision, identity, Jsonb({"native": definition})),
                )
            mission_toolkit.install(db, profile, activate=active)
            db.execute(
                "UPDATE characters SET level=230,map_id=1360,instance_id=0,"
                "x=12,y=-38,z=-50 WHERE id=%s",
                (character["id"],),
            )
            owner = self.store.character(account, character["id"], db)
            state = storage.load_locked(db, owner["id"])
            state.update(
                running=[5059],
                tracking=[5059],
                objectives=objectives,
                completed=children,
                completion_dates={str(i): 123456 for i in children},
            )
            storage.store(db, owner["id"], state)
        return owner, generation, contract, definitions[5059]

    def test_native_reply_unlocks_only_earned_children_in_order(self):
        owner, _, contract, definition = self.prepare(
            objectives=[10462], children=[5046, 5052]
        )
        speaker = next(
            row["row"]
            for row in contract["placements"]
            if row["row"]["reference_id"] == 5406
        )
        binding = conversation.QualifiedConversation(
            **next(
                row
                for row in contract["bindings"]
                if row["quest_id"] == 5059 and row["objective_id"] == 10463
            )
        )
        session = OfferedConversation(speaker["actor_id"], 5607, 13047)
        with self.store.connection() as db:
            self.assertEqual(
                mission_toolkit.reconcile_parent_links(db, self.store, owner), []
            )

            def reply():
                return conversation.settle(
                    db,
                    self.store,
                    owner,
                    session,
                    binding,
                    definition,
                    node_id=5607,
                    choice_id=13047,
                    speaker_row=speaker,
                )

            result = reply()
            self.assertEqual(result["new_objectives"], [10463, 10464, 10465])
            self.assertEqual(result["completed"], [])
            self.assertEqual(reply()["packets"], [])
            self.assertEqual(
                storage.load_locked(db, owner["id"])["objectives"],
                [10462, 10463, 10464, 10465],
            )

    def test_selected_owner_recovers_earned_link_once_with_no_child_reward_replay(self):
        owner, generation, _, _ = self.prepare(
            objectives=[10462, 10463], children=[5046, 5050], active=False
        )

        def ready():
            return mission_character_events.ready(
                self.store, owner["account_id"], generation, owner
            )

        self.assertEqual(ready(), [])
        with self.store.connection() as db:
            mission_toolkit.activate(db, "ereboria-pirate-continuation", 1)
        self.assertIn((13832, struct.pack(">qi", owner["id"], 10464)), ready())
        self.assertEqual(ready(), [])
        with self.store.connection() as db:
            state = storage.load_locked(db, owner["id"])
            self.assertEqual(state["objectives"], [10462, 10463, 10464])
            self.assertEqual(state["running"], [5059])
            self.assertEqual(state["completed"], [5046, 5050])
            self.assertEqual(
                state["completion_dates"], {"5046": 123456, "5050": 123456}
            )
            self.assertIsNone(
                db.execute(
                    "SELECT 1 FROM character_achievement_reward_outbox "
                    "WHERE character_id=%s",
                    (owner["id"],),
                ).fetchone()
            )

    def test_earned_child_settles_a_different_parent_reward_once(self):
        from test_mission_toolkit_settlement_postgres import objective, quest

        owner, _, _, _ = self.prepare(objectives=[10462], children=[5046])
        parent = 910001
        native = quest(
            parent, [objective(910011)], [dict(d=910021, aeV=3, ckl=[20008])]
        )
        with self.store.connection() as db:
            db.execute(
                "INSERT INTO native_emote_definitions(emote_id) VALUES (20008) "
                "ON CONFLICT DO NOTHING"
            )
            db.execute(
                "INSERT INTO native_quest_metadata_definitions"
                "(revision,definition_id,data) VALUES(%s,%s,%s)",
                ("d" * 64, parent, Jsonb({"native": native})),
            )
            mission_toolkit.install(
                db,
                dict(
                    version=1,
                    id="early-child-reward",
                    evidence=["Isolated nonrecurring parent reward and child link."],
                    bindings=[],
                    activations=[],
                    links=[
                        dict(
                            parent_quest_id=parent,
                            objective_id=910011,
                            child_quest_id=5046,
                        )
                    ],
                ),
                activate=True,
            )
            state = storage.load_locked(db, owner["id"])
            state["running"].append(parent)
            storage.store(db, owner["id"], state)
            self.assertTrue(
                mission_toolkit.reconcile_parent_links(db, self.store, owner)
            )
            self.assertEqual(
                mission_toolkit.reconcile_parent_links(db, self.store, owner), []
            )
            after = storage.load_locked(db, owner["id"])
            self.assertEqual(after["running"], [5059])
            self.assertEqual(after["completed"], [5046, parent])
            self.assertEqual(after["objectives"], [10462, 910011])
            self.assertEqual(
                db.execute(
                    "SELECT achievement_id,reward_key,delivered_at IS NOT NULL AS delivered "
                    "FROM character_achievement_reward_outbox WHERE character_id=%s",
                    (owner["id"],),
                ).fetchall(),
                [{"achievement_id": parent, "reward_key": "910021", "delivered": True}],
            )
