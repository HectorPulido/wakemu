"""Play the Bestial dialogues and recipe around one durable victory fixture."""

from collections import Counter
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
import json
import struct
from unittest.mock import patch

from psycopg.types.json import Jsonb

from postgres_case import PostgresCase
from wakfu_server import bestial_dialogue, monsters, native_catalog, npc_dialogue
from wakfu_server.achievements import (
    bestial_hunts,
    catalog,
    combat_adapter,
    lifecycle,
    storage,
)
from wakfu_server.combat import fight_store
from wakfu_server.combat.combat_group_store import PersistentGroups
from wakfu_server.combat_inventory_date_conditions import complete_owned_item_quantity
from wakfu_server.progression import XP_BY_LEVEL


class BestialCuisinePostgresTests(PostgresCase):
    def test_authenticated_intro_hunt_workshop_and_meal_persist(self):
        store = self.store
        store.clock = lambda: (bestial_hunts.FIRST_MS + 60_000) / 1000
        clock = SimpleNamespace(time_ns=lambda: int(store.clock() * 1_000_000_000))
        self.enterContext(patch.object(lifecycle, "time", clock))
        account = store.register("bestial-season-owner", "isolated-password")["id"]
        owner = store.create_character(account, "Bestial Cook")["id"]
        generation = store.begin_session(account)
        store.select_character(account, generation, owner)
        with native_catalog._database().connection() as published:
            published.execute("SET TRANSACTION READ ONLY")
            revision = published.execute(
                "SELECT revision FROM native_quest_metadata_releases "
                "ORDER BY imported_at DESC LIMIT 1"
            ).fetchone()["revision"]
            definitions = published.execute(
                "SELECT definition_id,data FROM native_quest_metadata_definitions "
                "WHERE revision=%s AND definition_id IN (5511,5512,5514)",
                (revision,),
            ).fetchall()
            seats = published.execute(
                "SELECT actor_id,reference_id,map_id,instance_id,x,y,z,direction,"
                "dialogue_root,action_ids,interaction_range,enabled,provenance,"
                "native_capture_id,native_publication_authorized "
                "FROM world_dialogue_npcs WHERE actor_id=ANY(%s)",
                ([bestial_dialogue.YEAST, bestial_dialogue.GOULTARD],),
            ).fetchall()
            captured = published.execute(
                "SELECT * FROM native_captured_npc_contracts WHERE actor_id=%s",
                (bestial_dialogue.GOULTARD,),
            ).fetchone()
        self.assertEqual(len(definitions), 3)
        self.assertEqual(len(seats), 2)
        rules = json.loads(
            Path(catalog.__file__).with_name("qualified_rules.json").read_bytes()
        )
        rules.update(definitions=[], variable_bindings=[])
        with store.connection() as db:
            self.assertEqual(
                db.execute(
                    "UPDATE achievement_scaled_xp_active SET enabled=true WHERE singleton"
                ).rowcount,
                1,
            )
            db.execute(
                "INSERT INTO native_quest_metadata_releases "
                "(revision,source_sha256,source_export,definition_count) VALUES(%s,%s,%s,3)",
                (revision, Jsonb({}), b"isolated installed source subset"),
            )
            for definition in definitions:
                db.execute(
                    "INSERT INTO native_quest_metadata_definitions VALUES(%s,%s,%s)",
                    (revision, definition["definition_id"], Jsonb(definition["data"])),
                )
            db.execute(
                "INSERT INTO settings(name,value) VALUES(%s,%s),(%s,%s) "
                "ON CONFLICT(name) DO UPDATE SET value=EXCLUDED.value",
                (
                    bestial_hunts.SETTING,
                    Jsonb(dict(policy=bestial_hunts.POLICY, revision=revision)),
                    catalog.SETTING,
                    Jsonb(rules),
                ),
            )
            db.execute(
                "INSERT INTO native_captured_npc_contracts "
                "(actor_id,reference_id,map_id,x,y,z,direction,dialogue_root,"
                "action_ids,publication_authorized,source_sha256,provenance,speaker_type,speaker_id) "
                "VALUES(%(actor_id)s,%(reference_id)s,%(map_id)s,%(x)s,%(y)s,%(z)s,"
                "%(direction)s,%(dialogue_root)s,%(action_ids)s,%(publication_authorized)s,"
                "%(source_sha256)s,%(provenance)s,%(speaker_type)s,%(speaker_id)s) "
                "ON CONFLICT(actor_id) DO NOTHING",
                dict(captured, action_ids=Jsonb(captured["action_ids"])),
            )
            for seat in seats:
                db.execute(
                    "INSERT INTO world_dialogue_npcs "
                    "(actor_id,reference_id,map_id,instance_id,x,y,z,direction,"
                    "dialogue_root,action_ids,interaction_range,enabled,provenance,"
                    "native_capture_id,native_publication_authorized) "
                    "VALUES(%(actor_id)s,%(reference_id)s,%(map_id)s,%(instance_id)s,"
                    "%(x)s,%(y)s,%(z)s,%(direction)s,%(dialogue_root)s,%(action_ids)s,"
                    "%(interaction_range)s,%(enabled)s,%(provenance)s,"
                    "%(native_capture_id)s,%(native_publication_authorized)s) "
                    "ON CONFLICT(actor_id) DO NOTHING",
                    dict(seat, action_ids=Jsonb(seat["action_ids"])),
                )
            db.execute("UPDATE characters SET level=10 WHERE id=%s", (owner,))
            db.execute(
                "UPDATE character_progression SET xp=%s WHERE character_id=%s",
                (XP_BY_LEVEL[10], owner),
            )

        state = SimpleNamespace(
            account_id=account,
            generation=generation,
            loaded=True,
            npc_dialogue_session=None,
            fight=None,
            spectator_session=None,
            bag_session=None,
            environment_ticket=None,
            connection=object(),
            service="world",
        )
        packets, refusals = [], []
        app = SimpleNamespace(
            state=state,
            runtime=SimpleNamespace(
                STORE=store,
                POSITIONS=SimpleNamespace(account_barrier=lambda _: nullcontext()),
                flush_positions=lambda **_: None,
                send=lambda *args: refusals.append(args[-1]),
            ),
            environment_blocked=lambda: False,
            publish_settled_quest_packets=packets.extend,
        )
        positions = {
            row["actor_id"]: tuple(row[axis] for axis in "xyz")
            for row in [*seats, *bestial_dialogue.LOCAL.values()]
        }

        def place(point):
            with store.connection() as db:
                db.execute(
                    "UPDATE characters SET map_id=527,instance_id=0,x=%s,y=%s,z=%s WHERE id=%s",
                    (*point, owner),
                )
            state.character = store.character(account, owner)

        def receive(opcode, body):
            state.opcode, state.body = opcode, body
            self.assertTrue(bestial_dialogue.handle(app))

        def talk(actor, action, node):
            place(positions[actor])
            receive(13222, struct.pack(">qq", actor, action))
            self.assertEqual(state.npc_dialogue_session.node_id, node)

        def choose(node, choice):
            receive(npc_dialogue.CHOICE_REQUEST, struct.pack(">ii", node, choice))

        for actor, action, node, choice in (
            (bestial_dialogue.YEAST, 429, 2297, 14862),
            (bestial_dialogue.GOULTARD, 969, 4149, 14859),
            (bestial_dialogue.KARN, 1392, 6873, 14872),
            (bestial_dialogue.PASCAL, 1391, 6874, 14890),
            (bestial_dialogue.PASCAL, 1391, 6874, 14898),
        ):
            talk(actor, action, node)
            choose(node, choice)
        with store.connection() as db:
            journal = storage.load_locked(db, owner)
            self.assertTrue({5511, 5512, 5514} <= set(journal["running"]))
            self.assertNotIn(11400, journal["objectives"])

        # Everything after the battle uses the normal callback. Only the
        # single encounter's starting location and terminal actors are fixtures.
        place((-264, -41, 0))
        original = [
            monsters.owned_instance(41, 10, -801, map_id=527, x=-265, y=-41, z=0)
        ]
        groups = PersistentGroups(store)
        key = groups.register(527, 0, 800, original)

        def born(db, identity):
            db.execute(
                "UPDATE combat_fights SET created_at=%s WHERE id=%s",
                (store.now(), identity),
            )

        identity = fight_store.create(
            store, account, generation, owner, on_created=born
        )
        lease, roster = groups.claim(key, generation, identity)
        fight = SimpleNamespace(
            id=identity,
            phase="finished",
            winner=0,
            actors={
                owner: SimpleNamespace(controlled=True, owner_id=account, team=0, hp=1),
                -801: SimpleNamespace(controlled=False, team=1, hp=0),
            },
            events=[dict(kind="death", actor_id=-801)],
        )
        with store.connection() as db:
            self.assertTrue(groups.finish(lease, defeated=True, db=db))
            fight_store.finish(store, db, account, generation, owner, identity)
            combat_adapter.settle_participants(
                db,
                store,
                fight,
                [dict(account_id=account, character_id=owner)],
                roster,
                environmental_scene=dict(
                    map_id=527,
                    instance_id=0,
                    group_lease=lease,
                    admission_regions={account: 76101},
                ),
            )
            self.assertIn(11400, storage.load_locked(db, owner)["objectives"])
        self.assertEqual(
            complete_owned_item_quantity(store.character(account, owner), (32580,)), 10
        )

        talk(bestial_dialogue.PASCAL, 1391, 6874)
        choose(6874, 14899)
        place((27, -36, 4))
        bestial_dialogue.command(app, "!bestial meatballs")
        self.assertEqual(refusals, [])
        bestial_dialogue.command(app, "!bestial meatballs")
        self.assertEqual(len(refusals), 1)
        self.assertEqual(
            complete_owned_item_quantity(store.character(account, owner), (32581,)), 1
        )
        talk(bestial_dialogue.KARN, 1393, 6872)
        choose(6872, 14884)
        choose(6879, 14885)

        reopened = self.reopen()
        reopened.clock = store.clock
        selected = reopened.select_character(
            account, reopened.begin_session(account), owner
        )
        self.assertEqual(complete_owned_item_quantity(selected, (32581,)), 0)
        self.assertEqual(complete_owned_item_quantity(selected, (32580,)), 50)
        with reopened.connection() as db:
            journal = storage.load_locked(db, owner)
            self.assertTrue({5511, 5512, 5514} <= set(journal["completed"]))
            rows = db.execute(
                "SELECT reward_key,delivered_at IS NOT NULL AS delivered "
                "FROM character_achievement_reward_outbox WHERE character_id=%s "
                "AND achievement_id IN (5511,5512,5514)",
                (owner,),
            ).fetchall()
            self.assertEqual(
                Counter((row["reward_key"], row["delivered"]) for row in rows),
                Counter(
                    (str(key), True) for key in (10289, 10335, 10288, 10334, 10291)
                ),
            )
