"""Owner-only terminal Red Eyes source encounters use normal weekly rewards."""

from types import SimpleNamespace
import time
from unittest.mock import patch

from psycopg.types.json import Jsonb
from postgres_case import PostgresCase
from wakfu_server.characters.progression import level_xp
from wakfu_server.achievements import (
    red_eyes,
    red_eyes_passage,
    source_quest_encounters as source,
    storage,
)
from wakfu_server.combat.combat_state import Actor, Fight
from wakfu_server.combat_test_commands import finish as operator_finish
from wakfu_server.combat import fight_store
from wakfu_server.combat.combat_group_store import PersistentGroups


class RedEyesTerminalSourceTests(PostgresCase):
    def setUp(self):
        super().setUp()
        self.store.clock = lambda: time.time()
        clock_patch = patch(
            "wakfu_server.achievements.lifecycle.time.time_ns",
            side_effect=lambda: int(self.store.clock() * 1_000_000_000),
        )
        clock_patch.start()
        self.addCleanup(clock_patch.stop)
        self.document = next(
            doc
            for doc in source.registered_documents()
            if any(
                row["id"] == "red-eyes-4486-terminal-victory" for row in doc["bindings"]
            )
        )
        self.binding = next(
            row
            for row in self.document["bindings"]
            if row["id"] == "red-eyes-4486-terminal-victory"
        )
        self.week = red_eyes.current_week(int(self.store.now().timestamp() * 1000))
        self.account = self.store.register("red-eyes-terminal", "isolated-password")[
            "id"
        ]
        self.character = self.store.create_character(self.account, "Red Eyes Owner")
        self.generation = self.store.begin_session(self.account)
        self.store.select_character(self.account, self.generation, self.character["id"])
        with self.store.connection() as db:
            db.execute(
                "UPDATE characters SET map_id=1210,instance_id=0,x=45,y=-103,z=-39 WHERE id=%s",
                (self.character["id"],),
            )
            db.execute(
                "UPDATE character_progression SET xp=%s WHERE character_id=%s",
                (level_xp(95), self.character["id"]),
            )
            db.execute(
                "INSERT INTO native_quest_metadata_releases"
                "(revision,source_sha256,source_export,definition_count) "
                "VALUES(%s,%s,%s,1)",
                (
                    self.document["native_metadata_revision"],
                    Jsonb({"fixture": "isolated Red Eyes native definition"}),
                    b"isolated native definition",
                ),
            )
            definition = self.document["definitions"][0]
            db.execute(
                "INSERT INTO native_quest_metadata_definitions"
                "(revision,definition_id,data) VALUES(%s,%s,%s)",
                (
                    self.document["native_metadata_revision"],
                    red_eyes.QUEST,
                    Jsonb(dict(native=definition)),
                ),
            )
            db.execute(
                "INSERT INTO settings(name,value) VALUES"
                "('red_eyes_weekly_enabled','true'::jsonb)"
            )
            source.publish(db, self.document, self.document["native_metadata_revision"])
            self._accept_cycle(db, self.character["id"], self.week)
            self._record_passage(db, self.character, self.week, instance_id=902)

    def _accept_cycle(self, db, character_id, week):
        now_ms = int(self.store.now().timestamp() * 1000)
        db.execute(
            "INSERT INTO character_recurring_mission_cycles"
            "(character_id,definition_id,cycle_index,accepted_at_ms) "
            "VALUES(%s,%s,%s,%s)",
            (character_id, red_eyes.QUEST, week, now_ms),
        )
        state = storage.load_locked(db, character_id)
        state.update(
            running=[red_eyes.QUEST],
            completed=[],
            objectives=[red_eyes.CLUE, red_eyes.PASSAGE],
            active=[red_eyes.QUEST],
            active_periods={},
            tracking=[red_eyes.QUEST],
        )
        storage.store(db, character_id, state)

    def _record_passage(self, db, character, week, *, instance_id):
        storage.record_event(
            db,
            character["id"],
            red_eyes_passage._key(week),
            dict(
                kind="red_eyes_native_annex_exit",
                owner=character["id"],
                account_id=character["account_id"],
                week=week,
                instance_id=instance_id,
                fight_id=900 + week,
                destination=red_eyes_passage.DESTINATION,
            ),
        )

    def _spawn(self, groups, character):
        with self.store.connection() as db:
            return source.on_red_eyes_passage(
                db,
                self.store,
                self.store.character(character["account_id"], character["id"], db),
            )

    def test_weekly_owner_fight_settles_once_and_retires_prior_available_group(self):
        groups = PersistentGroups(self.store)
        character = self.store.character(self.account, self.character["id"])
        with self.store.connection() as db:
            self.assertIsNotNone(
                red_eyes_passage.current_passage(db, self.store, character)
            )
            self.assertIsNotNone(source._publication(db, self.binding))
            state = storage.load_locked(db, character["id"])
            from wakfu_server import dungeon_criteria
            from wakfu_server.achievements import native_effective_eligibility

            queries = __import__(
                "wakfu_server.dungeon_achievement_authority",
                fromlist=["queries_from_state"],
            ).queries_from_state(state)
            native_criterion = native_effective_eligibility.criterion(
                self.document["definitions"][0]
            )
            self.assertTrue(
                dungeon_criteria.evaluate(
                    self.store, native_criterion, character=character, queries=queries
                ),
                native_criterion,
            )
            self.assertTrue(queries["IsAchievementRunning"](red_eyes.QUEST))
            self.assertTrue(queries["IsAchievementObjectiveComplete"](red_eyes.PASSAGE))
            self.assertFalse(source._hero(db, character))
            self.assertTrue(
                source.source_guard(
                    self.binding["action"]["criterion"], state, is_hero=False
                )
            )
            self.assertIsNotNone(
                source._eligible(db, self.store, character, self.binding)
            )
        first = self._spawn(groups, character)
        self.assertIsNotNone(first)
        self.assertEqual(first["binding"], self.binding["id"])
        group_key = next(
            group["key"]
            for group in groups.available(1210, 0)
            if first["target"]["id"] in {m["id"] for m in group["members"]}
        )
        with self.store.connection() as db:
            group_row = db.execute(
                "SELECT members FROM combat_groups WHERE map_id=1210 AND instance_id=0 "
                "AND group_id=%s",
                (group_key[2],),
            ).fetchone()
            members = group_row["members"]
            receipt = db.execute(
                "SELECT payload FROM character_achievement_events WHERE character_id=%s "
                "AND event_key=%s",
                (
                    self.character["id"],
                    f"quest-source-created:{self.binding['id']}:{self.week}",
                ),
            ).fetchone()["payload"]
            self.assertEqual(receipt["red_eyes_week"], self.week)
            self.assertEqual([m["ref"] for m in members], [4882, 4883])
        duplicate = self._spawn(groups, character)
        self.assertEqual(duplicate["target"], first["target"])
        self.assertEqual(duplicate["scene_packet"], first["scene_packet"])

        lease_box = {}

        def bind(db, fight_id):
            lease_box["lease"] = (
                group_key,
                self.generation,
                fight_id,
                1,
            )
            db.execute(
                "UPDATE combat_groups SET status='fighting',generation=%s,fight_id=%s,"
                "revision=1 WHERE map_id=%s AND instance_id=%s AND group_id=%s",
                (self.generation, fight_id, *group_key),
            )
            source.bind_fight(
                db,
                self.store,
                character,
                fight_id,
                members,
                group_key,
                generation=self.generation,
            )

        fight_id = fight_store.create(
            self.store,
            self.account,
            self.generation,
            self.character["id"],
            on_created=bind,
        )
        actors = [
            Actor(
                self.character["id"],
                0,
                (45, -103, -39),
                100,
                6,
                3,
                10,
                95,
                owner_id=self.account,
                controlled=True,
            )
        ]
        for index, member in enumerate(members):
            actors.append(
                Actor(
                    member["id"],
                    1,
                    (46 + index, -103, -39),
                    100,
                    6,
                    3,
                    1,
                    member["level"],
                )
            )
        fight = Fight(
            fight_id,
            actors,
            {(45, -103, -39), (46, -103, -39), (47, -103, -39)},
            {0: [(45, -103, -39)], 1: [(46, -103, -39), (47, -103, -39)]},
        )
        fight.phase = "active"
        outcome = operator_finish(
            fight,
            SimpleNamespace(fight=fight),
            account_id=self.account,
            character_id=self.character["id"],
            win=True,
        )
        fight = outcome.fight
        self.assertTrue(any(e.get("command") == "!winfight" for e in fight.events))
        with self.store.connection() as db:
            fight_store.finish(
                self.store,
                db,
                self.account,
                self.generation,
                self.character["id"],
                fight_id,
            )
            lease = lease_box["lease"]
            self.assertTrue(groups.finish(lease, defeated=True, db=db))
            packets = source.settle(db, self.store, character, fight, members)
            self.assertIn(13832, [opcode for opcode, _ in packets])
            state = storage.load_locked(db, self.character["id"])
            self.assertIn(red_eyes.QUEST, state["completed"])
            cycle = db.execute(
                "SELECT completed_at_ms FROM character_recurring_mission_cycles "
                "WHERE character_id=%s AND definition_id=%s AND cycle_index=%s",
                (self.character["id"], red_eyes.QUEST, self.week),
            ).fetchone()
            self.assertIsNotNone(cycle["completed_at_ms"])
            rewards = db.execute(
                "SELECT cycle_key,reward_key,delivered_at FROM character_achievement_reward_outbox "
                "WHERE character_id=%s AND achievement_id=%s ORDER BY reward_key",
                (self.character["id"], red_eyes.QUEST),
            ).fetchall()
            self.assertEqual(
                {row["cycle_key"] for row in rewards}, {f"cycle:{self.week}"}
            )
            self.assertEqual(len(rewards), 2)
            self.assertTrue(all(row["delivered_at"] is not None for row in rewards))
            self.assertEqual(
                source.settle(db, self.store, character, fight, members), []
            )

        # A separate owner leaves a failed/untouched copy available across the
        # weekly boundary. Its next qualified passage retires only that copy.
        other_account = self.store.register("red-eyes-rollover", "isolated-password")[
            "id"
        ]
        other = self.store.create_character(other_account, "Red Eyes Rollover")
        other_generation = self.store.begin_session(other_account)
        self.store.select_character(other_account, other_generation, other["id"])
        with self.store.connection() as db:
            db.execute(
                "UPDATE characters SET map_id=1210,instance_id=0,x=45,y=-103,z=-39 WHERE id=%s",
                (other["id"],),
            )
            db.execute(
                "UPDATE character_progression SET xp=%s WHERE character_id=%s",
                (level_xp(95), other["id"]),
            )
            self._accept_cycle(db, other["id"], self.week)
            self._record_passage(
                db, dict(other, account_id=other_account), self.week, instance_id=903
            )
        other_character = self.store.character(other_account, other["id"])
        stale = self._spawn(groups, other_character)
        self.assertIsNotNone(stale)
        with self.store.connection() as db:
            stale_payload = db.execute(
                "SELECT payload FROM character_achievement_events WHERE character_id=%s "
                "AND event_key=%s",
                (
                    other["id"],
                    f"quest-source-created:{self.binding['id']}:{self.week}",
                ),
            ).fetchone()["payload"]
        stale_group = next(
            group
            for group in groups.available(1210, 0)
            if stale["target"]["id"] in {m["id"] for m in group["members"]}
        )
        next_week = self.week + 1
        self.store.clock = (
            lambda: (red_eyes.ANCHOR_MS + next_week * red_eyes.WEEK_MS) / 1000 + 30
        )
        with self.store.connection() as db:
            db.execute(
                "UPDATE character_recurring_mission_cycles SET completed_at_ms=%s "
                "WHERE character_id=%s AND definition_id=%s AND cycle_index=%s",
                (
                    int(self.store.now().timestamp() * 1000),
                    other["id"],
                    red_eyes.QUEST,
                    self.week,
                ),
            )
            self._accept_cycle(db, other["id"], next_week)
            state = storage.load_locked(db, other["id"])
            state.update(
                running=[red_eyes.QUEST],
                completed=[],
                objectives=[red_eyes.CLUE, red_eyes.PASSAGE],
                active=[red_eyes.QUEST],
                active_periods={},
            )
            storage.store(db, other["id"], state)
            self._record_passage(
                db, dict(other, account_id=other_account), next_week, instance_id=904
            )
        current = self.store.character(other_account, other["id"])
        new_group = self._spawn(groups, current)
        self.assertIsNotNone(new_group)
        available = groups.available(1210, 0)
        self.assertFalse(any(group["key"] == stale_group["key"] for group in available))
        self.assertTrue(
            any(
                new_group["target"]["id"] in {m["id"] for m in group["members"]}
                for group in available
            )
        )
        with self.store.connection() as db, self.assertRaisesRegex(
            ValueError, "weekly passage"
        ):
            source.bind_fight(
                db,
                self.store,
                current,
                987654,
                stale_payload["members"],
                stale_payload["group_key"],
                generation=other_generation,
            )
