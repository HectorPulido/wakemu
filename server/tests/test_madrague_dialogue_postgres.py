"""Selected-owner Madrague admission and paid dialogue regression."""
import gzip
import json
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from psycopg.types.json import Jsonb
from postgres_case import PostgresCase
from wakfu_server import npc_dialogue
from wakfu_server.achievements import madrague_dialogue as madrague
from wakfu_server.achievements import mission_toolkit, recurring_turnin, storage


ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "server/tests/fixtures/madrague_native.json"
CATALOG = ROOT / "database/protocol/npc-dialogues.json.gz"
OPEN_MS = int(datetime(2027, 8, 1, 12, tzinfo=timezone.utc).timestamp() * 1000)


class MadragueDialoguePostgresTests(PostgresCase):
    def test_selected_owner_admission_completion_and_native_turnins(self):
        source = json.loads(FIXTURE.read_text())
        definitions = {int(key): row for key, row in source["definitions"].items()}
        catalog = json.loads(gzip.decompress(CATALOG.read_bytes()))
        catalog["node_index"] = {row["id"]: row for row in catalog["nodes"]}
        with self.store.connection() as db:
            db.execute(
                "INSERT INTO native_quest_metadata_releases(revision,source_sha256,source_export,definition_count) "
                "VALUES(%s,'{}',%s,3)",
                (source["revision"], b"madrague-test-fixture"),
            )
            for identity, definition in definitions.items():
                db.execute(
                    "INSERT INTO native_quest_metadata_definitions(revision,definition_id,data) "
                    "VALUES(%s,%s,%s)",
                    (source["revision"], identity, Jsonb({"native": definition})),
                )
            mission_toolkit.install(
                db,
                json.loads(
                    (
                        ROOT
                        / "server/wakfu_server/achievements/mission_profiles/madrague.json"
                    ).read_text()
                ),
                activate=True,
            )

        account = self.store.register("madrague-owner", "isolated-test-password")["id"]
        character = self.store.create_character(account, "Madrague Owner")
        character_id = character["id"]
        with self.store.connection() as db:
            db.execute(
                "UPDATE characters SET map_id=527,instance_id=0,x=-9,y=3,z=3,level=40 WHERE id=%s",
                (character_id,),
            )
            before = storage.load_locked(db, character_id)
            before["active"] = sorted(set(before.get("active", ())) | set(definitions))
            before["active_unknown"] = []
            before["completed"] = sorted(set(before["completed"]) | {2901})
            storage.store(db, character_id, before)
            current = self.store.character(account, character_id, db)

            from wakfu_server.achievements import lifecycle

            with patch.object(
                self.store, "clock", return_value=OPEN_MS / 1000
            ) as clock_patch, patch.object(
                npc_dialogue, "catalog", return_value=catalog
            ), patch.object(
                lifecycle,
                "_acceptance_clocks",
                return_value={identity: OPEN_MS - 1000 for identity in definitions},
            ):
                now_ms = int(self.store.now().timestamp() * 1000)
                self.assertTrue(madrague.event_window_open(now_ms))
                self.assertFalse(
                    madrague.event_window_open(
                        int(
                            datetime(2027, 7, 27, 10, tzinfo=timezone.utc).timestamp()
                            * 1000
                        )
                    )
                )
                self.assertFalse(
                    madrague.event_window_open(
                        int(
                            datetime(2027, 8, 31, 10, tzinfo=timezone.utc).timestamp()
                            * 1000
                        )
                    )
                )
                placement = madrague.for_owner(db, self.store, current)
                self.assertIsNotNone(placement)
                state = storage.load_locked(db, character_id)
                packets = madrague._start_shells(
                    db, self.store, current, definitions[2893], state, now_ms
                )
                self.assertTrue(packets)
                state = storage.load_locked(db, character_id)
                native, graph = madrague._graph(
                    db, self.store, current, definitions, state, now_ms
                )
                self.assertIn((3454, 8722), graph)
                selected = [current]
                session, _ = madrague.dialogue(
                    lambda: selected[0],
                    (character_id, account),
                    lambda: [placement],
                    native,
                    graph,
                )
                self.assertTrue(session.authorize_speaker(madrague.ACTOR, 3454))
                other_account = self.store.register(
                    "madrague-other", "isolated-test-password"
                )["id"]
                other = self.store.create_character(other_account, "Other Owner")
                selected[0] = dict(current, id=other["id"], account_id=other_account)
                self.assertFalse(session.authorize_speaker(madrague.ACTOR, 3454))
                selected[0] = current
                binding = madrague._binding(2893, 5894, 8722)
                from wakfu_server.achievements import conversation

                result = conversation.settle(
                    db,
                    self.store,
                    current,
                    session,
                    binding,
                    definitions[2893],
                    node_id=3454,
                    choice_id=8722,
                    speaker_row=placement,
                )
                self.assertTrue(result["applied"])
                self.assertIn(2893, storage.load_locked(db, character_id)["completed"])

                # The native daily choice remains unavailable until its real
                # 2913 prerequisite is present, then accepts and charges only
                # the exact ten-item stack. Repeat for the post-2901 payment.
                state = storage.load_locked(db, character_id)
                state["completed"] = [
                    value for value in state["completed"] if value != 2913
                ]
                state["running"] = [
                    value for value in state["running"] if value != 2898
                ]
                storage.store(db, character_id, state)
                _, graph = madrague._graph(
                    db, self.store, current, definitions, state, now_ms
                )
                self.assertNotIn((3454, 8638), graph)
                state["completed"] = sorted(set(state["completed"]) | {2913})
                storage.store(db, character_id, state)
                state = storage.load_locked(db, character_id)
                packets = madrague._accept_followups(
                    db, self.store, current, definitions, [2913], now_ms
                )
                self.assertTrue(packets)
                state = storage.load_locked(db, character_id)
                self.assertTrue({2899, 2900, 2915} <= set(state["running"]))
                self.assertEqual(state["variables"].get("534"), 0)
                self.assertEqual(state["variables"].get("535"), 0)
                _, graph = madrague._graph(
                    db, self.store, current, definitions, state, now_ms
                )
                self.assertIn((3454, 8638), graph)
                self.assertTrue(
                    madrague._can_offer(
                        db, self.store, current, definitions[2898], state, now_ms
                    )
                )
                recurring_turnin.accept(
                    db, self.store, current, definitions[2898], madrague.CYCLE
                )
                _add_stack(db, character_id, 20413, 10)
                paid = recurring_turnin.deliver(
                    db,
                    self.store,
                    current,
                    definitions[2898],
                    {
                        "cycle_policy": "fixed_native_anchor_v1",
                        "objective_id": 5901,
                        "item_reference": 20413,
                        "item_quantity": 10,
                    },
                )
                self.assertTrue(paid["applied"])
                self.assertEqual(_quantity(db, character_id, 20413), 0)
                madrague._settle_daily_milestone(
                    db,
                    self.store,
                    current,
                    "madrague-test-daily-completion-1",
                )
                state = storage.load_locked(db, character_id)
                self.assertEqual(state["variables"].get("534"), 1)
                replay = madrague._settle_daily_milestone(
                    db,
                    self.store,
                    current,
                    "madrague-test-daily-completion-1",
                )
                self.assertEqual(replay, [])
                self.assertEqual(
                    storage.load_locked(db, character_id)["variables"].get("534"), 1
                )
                for day in range(1, 5):
                    daily_ms = OPEN_MS + day * 86_400_000
                    with patch.object(
                        self.store, "clock", return_value=daily_ms / 1000
                    ):
                        recurring_turnin.accept(
                            db, self.store, current, definitions[2898], madrague.CYCLE
                        )
                        _add_stack(db, character_id, 20413, 10)
                        next_paid = recurring_turnin.deliver(
                            db,
                            self.store,
                            current,
                            definitions[2898],
                            {
                                "cycle_policy": "fixed_native_anchor_v1",
                                "objective_id": 5901,
                                "item_reference": 20413,
                                "item_quantity": 10,
                            },
                        )
                        self.assertTrue(next_paid["applied"])
                        madrague._settle_daily_milestone(
                            db,
                            self.store,
                            current,
                            f"madrague-test-daily-completion-{day + 1}",
                        )
                        state = storage.load_locked(db, character_id)
                        self.assertEqual(state["variables"].get("534"), day + 1)
                state = storage.load_locked(db, character_id)
                self.assertIn(2899, state["completed"])
                self.assertEqual(state["variables"].get("535"), 1)
                self.assertEqual(
                    db.execute(
                        "SELECT count(*) FROM character_achievement_reward_outbox "
                        "WHERE character_id=%s AND achievement_id=2899",
                        (character_id,),
                    ).fetchone()["count"],
                    3,
                )
                for week_index in (1, 2):
                    previous_day = 4 + (week_index - 1) * 5
                    accept_ms = OPEN_MS + previous_day * 86_400_000
                    clock_patch.return_value = accept_ms / 1000
                    state = storage.load_locked(db, character_id)
                    packets = madrague._accept_available_followups(
                        db, self.store, current, definitions, state, accept_ms
                    )
                    self.assertTrue(packets)
                    self.assertEqual(
                        storage.load_locked(db, character_id)["variables"].get("534"),
                        0,
                    )
                    for day in range(previous_day + 1, previous_day + 6):
                        daily_ms = OPEN_MS + day * 86_400_000
                        with patch.object(
                            self.store, "clock", return_value=daily_ms / 1000
                        ):
                            recurring_turnin.accept(
                                db,
                                self.store,
                                current,
                                definitions[2898],
                                madrague.CYCLE,
                            )
                            _add_stack(db, character_id, 20413, 10)
                            next_paid = recurring_turnin.deliver(
                                db,
                                self.store,
                                current,
                                definitions[2898],
                                {
                                    "cycle_policy": "fixed_native_anchor_v1",
                                    "objective_id": 5901,
                                    "item_reference": 20413,
                                    "item_quantity": 10,
                                },
                            )
                            self.assertTrue(next_paid["applied"])
                            madrague._settle_daily_milestone(
                                db,
                                self.store,
                                current,
                                f"madrague-test-week-{week_index}-daily-{day}",
                            )
                    state = storage.load_locked(db, character_id)
                    self.assertIn(2899, state["completed"])
                    self.assertEqual(state["variables"].get("534"), 5)
                    self.assertEqual(state["variables"].get("535"), week_index + 1)
                self.assertIn(2900, storage.load_locked(db, character_id)["completed"])
                self.assertEqual(
                    db.execute(
                        "SELECT count(*) FROM character_achievement_reward_outbox "
                        "WHERE character_id=%s AND achievement_id=2900",
                        (character_id,),
                    ).fetchone()["count"],
                    3,
                )
                now_ms = OPEN_MS + 14 * 86_400_000
                clock_patch.return_value = now_ms / 1000

                state = storage.load_locked(db, character_id)
                self.assertIn(2901, state["completed"])
                state["completed"] = [
                    value for value in state["completed"] if value != 2901
                ]
                storage.store(db, character_id, state)
                _, graph = madrague._graph(
                    db, self.store, current, definitions, state, now_ms
                )
                self.assertNotIn((3454, 8642), graph)
                state["completed"] = sorted(set(state["completed"]) | {2901})
                storage.store(db, character_id, state)
                state = storage.load_locked(db, character_id)
                _, graph = madrague._graph(
                    db, self.store, current, definitions, state, now_ms
                )
                self.assertIn((3454, 8642), graph)
                self.assertTrue(
                    madrague._can_offer(
                        db, self.store, current, definitions[2903], state, now_ms
                    )
                )
                recurring_turnin.accept(
                    db, self.store, current, definitions[2903], madrague.CYCLE
                )
                _add_stack(db, character_id, 20414, 10)
                paid = recurring_turnin.deliver(
                    db,
                    self.store,
                    current,
                    definitions[2903],
                    {
                        "cycle_policy": "fixed_native_anchor_v1",
                        "objective_id": 5906,
                        "item_reference": 20414,
                        "item_quantity": 10,
                    },
                )
                self.assertTrue(paid["applied"])
                self.assertEqual(_quantity(db, character_id, 20414), 0)

        # A fresh selection read sees the durable journal and native reward
        # entitlements after the dialogue transaction has committed.
        final_ms = now_ms
        with patch.object(self.store, "clock", return_value=final_ms / 1000):
            generation = self.store.begin_session(account)
            self.store.select_character(account, generation, character_id)
        with self.store.connection() as db:
            self.store.character(account, character_id, db)
            persisted = storage.load_locked(db, character_id)
            self.assertTrue({2893, 2898, 2903} <= set(persisted["completed"]))
            self.assertTrue({2899, 2900} <= set(persisted["completed"]))
            self.assertEqual(persisted["variables"].get("534"), 5)
            self.assertEqual(persisted["variables"].get("535"), 3)
            self.assertTrue({5894, 5901, 5906} <= set(persisted["objectives"]))
            rewards = db.execute(
                "SELECT achievement_id,reward_key,cycle_key,delivered_at FROM character_achievement_reward_outbox "
                "WHERE character_id=%s ORDER BY achievement_id,reward_key",
                (character_id,),
            ).fetchall()
            self.assertEqual(
                {(row["achievement_id"], row["reward_key"]) for row in rewards},
                {
                    (2893, "4471"),
                    (2893, "4472"),
                    (2898, "4477"),
                    (2898, "4478"),
                    (2899, "4481"),
                    (2899, "4482"),
                    (2899, "4483"),
                    (2900, "4484"),
                    (2900, "4485"),
                    (2900, "4486"),
                    (2903, "4487"),
                    (2903, "4488"),
                    (2903, "4489"),
                },
            )
            self.assertTrue(all(row["delivered_at"] is not None for row in rewards))
            cycle_rows = db.execute(
                "SELECT achievement_id,cycle_key,reward_key,delivered_at "
                "FROM character_achievement_reward_outbox WHERE character_id=%s "
                "AND achievement_id=ANY(%s) ORDER BY achievement_id,cycle_key,reward_key",
                (character_id, [2898, 2899, 2900, 2903]),
            ).fetchall()
            expected_cycles = (
                {
                    (2898, f"cycle:{cycle}", reward)
                    for cycle in range(5, 20)
                    for reward in ("4477", "4478")
                }
                | {
                    (2899, f"cycle:{cycle}", reward)
                    for cycle in (0, 1, 2)
                    for reward in ("4481", "4482", "4483")
                }
                | {(2900, "cycle:0", reward) for reward in ("4484", "4485", "4486")}
                | {(2903, "cycle:0", reward) for reward in ("4487", "4488", "4489")}
            )
            self.assertEqual(
                {
                    (row["achievement_id"], row["cycle_key"], row["reward_key"])
                    for row in cycle_rows
                },
                expected_cycles,
            )
            self.assertTrue(all(row["delivered_at"] is not None for row in cycle_rows))
            periodic_rewards = db.execute(
                "SELECT achievement_id,cycle_key,reward_key FROM character_achievement_reward_outbox "
                "WHERE character_id=%s AND achievement_id=ANY(%s) ORDER BY achievement_id,cycle_key,reward_key",
                (character_id, [2899, 2900]),
            ).fetchall()
            expected_periodic = {
                (2899, f"cycle:{cycle}", reward)
                for cycle in (0, 1, 2)
                for reward in ("4481", "4482", "4483")
            } | {(2900, "cycle:0", reward) for reward in ("4484", "4485", "4486")}
            self.assertEqual(
                {
                    (row["achievement_id"], row["cycle_key"], row["reward_key"])
                    for row in periodic_rewards
                },
                expected_periodic,
            )


def _add_stack(db, character_id, reference, quantity):
    bag = db.execute(
        "SELECT uid FROM inventory_containers WHERE character_id=%s AND kind=0 ORDER BY uid LIMIT 1",
        (character_id,),
    ).fetchone()
    db.execute(
        "INSERT INTO inventory_items(character_id,reference,quantity,container,slot) VALUES(%s,%s,%s,%s,%s)",
        (character_id, reference, quantity, bag["uid"], 19 + (reference % 10)),
    )


def _quantity(db, character_id, reference):
    row = db.execute(
        "SELECT COALESCE(sum(quantity),0) AS quantity FROM inventory_items WHERE character_id=%s AND reference=%s",
        (character_id, reference),
    ).fetchone()
    return row["quantity"]
