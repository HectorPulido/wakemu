"""Exact La Mädrague bottle interactions and the native rescue waypoint."""

from contextlib import contextmanager
from copy import deepcopy
import gzip
import hashlib
import json
from pathlib import Path
import struct
from types import SimpleNamespace
from unittest.mock import patch
from datetime import datetime, timezone

from psycopg.types.json import Jsonb
from postgres_case import PostgresCase
from tools.install_quest_interactions import install as install_interactions
import wakfu_server
from wakfu_server import npc_dialogue
from wakfu_server.achievements import (
    conversation,
    interactive_missions,
    madrague_dialogue,
    mission_toolkit,
    recurring_turnin,
    storage,
)

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/madrague_native.json"
BOTTLES = (
    ROOT / "wakfu_server/achievements/quest_interaction_profiles/madrague-bottles.json"
)
UPGRADE = ROOT / "migrations/415_madrague_bottle_approaches.sql"
PROFILE = ROOT / "wakfu_server/achievements/mission_profiles/madrague.json"
CATALOG = ROOT.parent / "database/protocol/npc-dialogues.json.gz"
OPEN_MS = int(datetime(2027, 8, 1, 12, tzinfo=timezone.utc).timestamp() * 1000)
CYCLE = {"cycle_policy": "fixed_native_anchor_v1"}


class _PositionRegistry:
    @contextmanager
    def account_barrier(self, _account_id):
        yield


class _Runtime:
    def __init__(self, store):
        self.STORE = store
        self.POSITIONS = _PositionRegistry()

    def flush_positions(self, **_kwargs):
        return None


class MadragueNativeSourcesPostgresTests(PostgresCase):
    def test_bottle_sources_and_rescue_marker_use_exact_native_progress(self):
        native_doc = json.loads(FIXTURE.read_text())
        definitions = {
            int(identity): definition
            for identity, definition in native_doc["definitions"].items()
        }
        revision = native_doc["revision"]
        account = self.store.register("madrague-sources", "isolated-test-password")[
            "id"
        ]
        character = self.store.create_character(account, "Madrague Sources")
        character_id = character["id"]
        with patch.object(self.store, "clock", return_value=OPEN_MS / 1000):
            generation = self.store.begin_session(account)
            self.store.select_character(account, generation, character_id)
        manifest = json.loads(BOTTLES.read_text())
        profile = json.loads(PROFILE.read_text())

        with patch.object(
            self.store, "clock", return_value=OPEN_MS / 1000
        ), self.store.connection() as db:
            db.execute(
                "INSERT INTO native_quest_metadata_releases "
                "(revision,source_sha256,source_export,definition_count) "
                "VALUES(%s,%s,%s,%s)",
                (
                    revision,
                    Jsonb(
                        {
                            "fixture_sha256": hashlib.sha256(
                                FIXTURE.read_bytes()
                            ).hexdigest()
                        }
                    ),
                    FIXTURE.read_bytes(),
                    len(definitions),
                ),
            )
            for identity, definition in definitions.items():
                db.execute(
                    "INSERT INTO native_quest_metadata_definitions(revision,definition_id,data) "
                    "VALUES(%s,%s,%s)",
                    (revision, identity, Jsonb({"native": definition})),
                )
            # Upgrade the former publication, then check exact parity with
            # a fresh install, including the three unchanged bindings.
            previous = deepcopy(manifest)
            previous["bindings"][0]["approach_cells"] = []
            self.assertEqual(4, install_interactions(db, previous, revision))
            self.assertEqual(1, db.execute(UPGRADE.read_text()).rowcount)
            self.assertEqual(0, db.execute(UPGRADE.read_text()).rowcount)
            self.assertEqual(4, install_interactions(db, manifest, revision))
            mission_toolkit.install(db, profile, activate=True)
            db.execute(
                "UPDATE characters SET map_id=527,instance_id=0,x=-9,y=3,z=3,level=40 WHERE id=%s",
                (character_id,),
            )
            before = storage.load_locked(db, character_id)
            before["completed"] = [2893]
            before["completion_dates"] = {"2893": OPEN_MS - 1000}
            storage.store(db, character_id, before)
            current = self.store.character(account, character_id, db)
            packets = madrague_dialogue._accept_followups(
                db, self.store, current, definitions, [2893], OPEN_MS
            )
            self.assertTrue(packets)
            self.assertIn(2913, storage.load_locked(db, character_id)["running"])
            self.assertIsNotNone(
                db.execute(
                    "SELECT 1 FROM character_recurring_mission_cycles "
                    "WHERE character_id=%s AND definition_id=2913",
                    (character_id,),
                ).fetchone()
            )

        rows = manifest["bindings"]
        # Each floor is a real native QV approach with incoming walking edges.
        approaches = {
            26699: (124, 16, 0),
            26701: (76, 76, -80),
            26703: (68, -31, -78),
            26704: (103, -74, -60),
        }
        for index, binding in enumerate(rows):
            body = struct.pack(">qHH", binding["object_id"], 0, 0)
            floor = approaches[binding["object_id"]]
            with self.store.connection() as db:
                db.execute(
                    "UPDATE characters SET map_id=%s,instance_id=0,x=%s,y=%s,z=%s WHERE id=%s",
                    (
                        binding["map_id"],
                        *floor,
                        character_id,
                    ),
                )
                location = self.store.character(account, character_id, db)
            native_object = {
                "type": binding["object_type"],
                "x": binding["x"],
                "y": binding["y"],
                "z": binding["z"],
            }
            with patch.object(
                wakfu_server,
                "world_static",
                SimpleNamespace(interaction=lambda *_: native_object),
                create=True,
            ), patch.object(self.store, "clock", return_value=OPEN_MS / 1000):
                if index == 0:
                    # Reject the diagonal walkable floor, the submerged object
                    # center, a wrong height at a valid XY, and a remote click.
                    for invalid in (
                        (123, 16, 0),
                        (124, 17, -2),
                        (124, 16, -1),
                        (144, 16, 0),
                    ):
                        with self.store.connection() as db:
                            db.execute(
                                "UPDATE characters SET x=%s,y=%s,z=%s WHERE id=%s",
                                (*invalid, character_id),
                            )
                            far = self.store.character(account, character_id, db)
                        with self.assertRaisesRegex(ValueError, "out of range"):
                            interactive_missions.interact(
                                self.store,
                                account,
                                generation,
                                far,
                                body,
                                loaded=True,
                                blocked=False,
                            )
                    with self.store.connection() as db:
                        db.execute(
                            "UPDATE characters SET x=%s,y=%s,z=%s WHERE id=%s",
                            (*floor, character_id),
                        )
                        location = self.store.character(account, character_id, db)
                result = interactive_missions.interact(
                    self.store,
                    account,
                    generation,
                    location,
                    body,
                    loaded=True,
                    blocked=False,
                )
            self.assertTrue(result["applied"])
            if index == 0:
                with self.store.connection() as db:
                    db.execute(
                        "UPDATE characters SET x=123,y=17,z=0 WHERE id=%s",
                        (character_id,),
                    )
                    other = self.store.character(account, character_id, db)
                with patch.object(
                    wakfu_server,
                    "world_static",
                    SimpleNamespace(interaction=lambda *_: native_object),
                    create=True,
                ), patch.object(self.store, "clock", return_value=OPEN_MS / 1000):
                    replay = interactive_missions.interact(
                        self.store,
                        account,
                        generation,
                        other,
                        body,
                        loaded=True,
                        blocked=False,
                    )
                self.assertFalse(replay["applied"])
            with self.store.connection() as db:
                self.assertIn(
                    binding["objective_id"],
                    storage.load_locked(db, character_id)["objectives"],
                )

        # Finish the exact native Gnat return after all four bottle objectives.
        catalog = json.loads(gzip.decompress(CATALOG.read_bytes()))
        catalog["node_index"] = {row["id"]: row for row in catalog["nodes"]}
        with patch.object(
            self.store, "clock", return_value=OPEN_MS / 1000
        ), self.store.connection() as db:
            db.execute(
                "UPDATE characters SET map_id=527,instance_id=0,x=-9,y=3,z=3 WHERE id=%s",
                (character_id,),
            )
            current = self.store.character(account, character_id, db)
            with patch.object(npc_dialogue, "catalog", return_value=catalog):
                state = storage.load_locked(db, character_id)
                native, graph = madrague_dialogue._graph(
                    db, self.store, current, definitions, state, OPEN_MS
                )
                self.assertIn((3454, 8726), graph)
                session, _ = madrague_dialogue.dialogue(
                    lambda: current,
                    (character_id, account),
                    lambda: [dict(madrague_dialogue.PLACEMENT)],
                    native,
                    graph,
                )
                completed = conversation.settle(
                    db,
                    self.store,
                    current,
                    session,
                    madrague_dialogue._binding(2913, 5988, 8726),
                    definitions[2913],
                    node_id=3454,
                    choice_id=8726,
                    speaker_row=dict(madrague_dialogue.PLACEMENT),
                )
                self.assertEqual(completed["completed"], [2913])
                packets = madrague_dialogue._accept_followups(
                    db,
                    self.store,
                    current,
                    definitions,
                    completed["completed"],
                    OPEN_MS,
                )
                self.assertTrue(packets)
            state = storage.load_locked(db, character_id)
            self.assertTrue({2899, 2900, 2915} <= set(state["running"]))
            self.assertEqual(state["variables"].get("534"), 0)
            self.assertEqual(state["variables"].get("535"), 0)
            db.execute(
                "UPDATE characters SET map_id=458,instance_id=0,x=-63,y=-31,z=0 WHERE id=%s",
                (character_id,),
            )
            current = self.store.character(account, character_id, db)

        state = SimpleNamespace(
            character=current,
            account_id=account,
            generation=generation,
            loaded=True,
            fight=None,
        )
        app = SimpleNamespace(state=state, runtime=_Runtime(self.store))
        path = [
            {"x": -65, "y": -31, "z": 0},
            {"x": -64, "y": -31, "z": 0},
            {"x": -63, "y": -31, "z": 0},
        ]
        with patch.object(self.store, "clock", return_value=OPEN_MS / 1000):
            packets = madrague_dialogue.walk_checkpoint(app, path)
        self.assertTrue(packets)
        with self.store.connection() as db:
            state = storage.load_locked(db, character_id)
            self.assertIn(2915, state["completed"])
            self.assertIn(5989, state["objectives"])
            self.assertIn(2916, state["running"])
            self.assertIsNotNone(
                db.execute(
                    "SELECT 1 FROM character_recurring_mission_cycles "
                    "WHERE character_id=%s AND definition_id=2916",
                    (character_id,),
                ).fetchone()
            )
            reward_keys = db.execute(
                "SELECT reward_key,delivered_at FROM character_achievement_reward_outbox "
                "WHERE character_id=%s AND achievement_id=2913 ORDER BY reward_key",
                (character_id,),
            ).fetchall()
            self.assertEqual(
                [row["reward_key"] for row in reward_keys], ["4521", "6482", "6483"]
            )
            self.assertTrue(all(row["delivered_at"] is not None for row in reward_keys))

        # The 2915 rescue completion authorizes the native Gnat return 2916.
        with patch.object(
            self.store, "clock", return_value=OPEN_MS / 1000
        ), self.store.connection() as db:
            db.execute(
                "UPDATE characters SET map_id=527,instance_id=0,x=-9,y=3,z=3 WHERE id=%s",
                (character_id,),
            )
            current = self.store.character(account, character_id, db)
            with patch.object(npc_dialogue, "catalog", return_value=catalog):
                state_data = storage.load_locked(db, character_id)
                native, graph = madrague_dialogue._graph(
                    db, self.store, current, definitions, state_data, OPEN_MS
                )
                self.assertIn((3454, 8728), graph)
                session, _ = madrague_dialogue.dialogue(
                    lambda: current,
                    (character_id, account),
                    lambda: [dict(madrague_dialogue.PLACEMENT)],
                    native,
                    graph,
                )
                final = conversation.settle(
                    db,
                    self.store,
                    current,
                    session,
                    madrague_dialogue._binding(2916, 5990, 8728),
                    definitions[2916],
                    node_id=3454,
                    choice_id=8728,
                    speaker_row=dict(madrague_dialogue.PLACEMENT),
                )
                self.assertEqual(final["completed"], [2916])
                replay = conversation.settle(
                    db,
                    self.store,
                    current,
                    session,
                    madrague_dialogue._binding(2916, 5990, 8728),
                    definitions[2916],
                    node_id=3454,
                    choice_id=8728,
                    speaker_row=dict(madrague_dialogue.PLACEMENT),
                )
                self.assertFalse(replay["applied"])
                self.assertEqual(replay["packets"], [])
                packets = madrague_dialogue._accept_followups(
                    db, self.store, current, definitions, final["completed"], OPEN_MS
                )
                self.assertTrue(packets)
                packets = madrague_dialogue._complete_summary_at_gnat(
                    db,
                    self.store,
                    current,
                    definitions,
                    storage.load_locked(db, character_id),
                    OPEN_MS,
                )
                self.assertTrue(packets)
            persisted = storage.load_locked(db, character_id)
            self.assertTrue({2913, 2915, 2916, 2901} <= set(persisted["completed"]))
            reward_keys = db.execute(
                "SELECT achievement_id,cycle_key,reward_key,delivered_at FROM character_achievement_reward_outbox "
                "WHERE character_id=%s AND achievement_id=ANY(%s) ORDER BY achievement_id,reward_key",
                (character_id, [2913, 2915, 2916]),
            ).fetchall()
            self.assertEqual(
                {
                    (row["achievement_id"], row["cycle_key"], row["reward_key"])
                    for row in reward_keys
                },
                {
                    (2913, "once", "4521"),
                    (2913, "once", "6482"),
                    (2913, "once", "6483"),
                    (2915, "once", "4512"),
                    (2915, "once", "4514"),
                    (2915, "once", "4510"),
                    (2915, "once", "4520"),
                    (2916, "once", "4511"),
                    (2916, "once", "4515"),
                    (2916, "once", "4513"),
                },
            )
            self.assertTrue(all(row["delivered_at"] is not None for row in reward_keys))

        # A new selected session reads the committed journals and exact-once
        # reward outbox after the full local route.
        with patch.object(self.store, "clock", return_value=OPEN_MS / 1000):
            new_generation = self.store.begin_session(account)
            self.store.select_character(account, new_generation, character_id)
        with self.store.connection() as db:
            selected = self.store.character(account, character_id, db)
            persisted = storage.load_locked(db, selected["id"])
            self.assertTrue(
                {2893, 2913, 2915, 2916, 2901} <= set(persisted["completed"])
            )
            rows = db.execute(
                "SELECT achievement_id,reward_key,delivered_at FROM character_achievement_reward_outbox "
                "WHERE character_id=%s AND achievement_id=ANY(%s) ORDER BY achievement_id,reward_key",
                (character_id, [2913, 2915, 2916]),
            ).fetchall()
            self.assertEqual(len(rows), 10)
            self.assertTrue(all(row["delivered_at"] is not None for row in rows))
