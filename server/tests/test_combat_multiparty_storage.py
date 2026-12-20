import struct
import threading
from psycopg.types.json import Jsonb
from unittest.mock import patch
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor

from postgres_case import PostgresCase
from wakfu_server.combat_state import Actor, Fight
from wakfu_server.fight_checkpoint_store import Checkpoints
from wakfu_server.fight_store import (
    create,
    join_participant,
    settle_shared,
    takeover_participant,
)
from wakfu_server.combat_session_adapter import CombatSessionAdapter


class SharedFightStorageTests(PostgresCase):
    def setUp(self):
        super().setUp()
        self.store.clock = lambda: 1000
        self.left_account, self.left_char, self.left_gen = self._player("Shared Left")
        self.right_account, self.right_char, self.right_gen = self._player(
            "Shared Right"
        )
        self.fight_id = create(
            self.store, self.left_account, self.left_gen, self.left_char
        )
        with self.store.connection() as db:
            self.assertTrue(
                join_participant(
                    self.store,
                    db,
                    self.right_account,
                    self.right_gen,
                    self.right_char,
                    self.fight_id,
                    target_character_id=self.left_char,
                    team=0,
                )
            )
        self.fight = Fight(
            self.fight_id,
            [
                Actor(
                    self.left_char,
                    0,
                    (0, 0, 0),
                    50,
                    6,
                    3,
                    100,
                    1,
                    self.left_account,
                    True,
                ),
                Actor(
                    self.right_char,
                    0,
                    (1, 0, 0),
                    45,
                    6,
                    3,
                    90,
                    1,
                    self.right_account,
                    True,
                ),
                Actor(-200, 1, (3, 0, 0), 12, 4, 2, 10, 1),
            ],
            {(x, 0, 0) for x in range(4)},
            {0: {(0, 0, 0), (1, 0, 0)}, 1: {(3, 0, 0)}},
        )
        self.checkpoints = Checkpoints(self.store)

    def _player(self, name):
        account = self.store.register(name.lower().replace(" ", "-"), "test-password")[
            "id"
        ]
        character = self.store.create_character(account, name)["id"]
        generation = self.store.begin_session(account)
        self.store.select_character(account, generation, character)
        return account, character, generation

    def _settled_levelup_peer(self, *, wound=38, combat_damage=12):
        """Return a shared peer with an actual level-up reward and frozen entry HP."""
        from copy import deepcopy
        from wakfu_server import health_policy, health_store
        from wakfu_server.combat_rewards import Policy, award_shared_member
        from wakfu_server.fight_store import settle_shared
        from wakfu_server.progression import level_xp

        with self.store.connection() as db:
            db.execute("UPDATE characters SET level=18 WHERE id=%s", (self.right_char,))
            db.execute(
                "UPDATE character_progression SET xp=%s WHERE character_id=%s",
                (level_xp(18), self.right_char),
            )
        current = health_store.initialize(
            self.store, self.right_account, self.right_gen, self.right_char
        )
        if wound is None:
            wound = current["max_hp"] + 5
        entry_hp = max(1, current["max_hp"] - wound)
        with self.store.connection() as db:
            if wound < current["max_hp"]:
                health_policy.apply(db, current, entry_hp)
            else:
                health_policy.apply_damage(db, current, wound, False)
            current = self.store.character(self.right_account, self.right_char, db)
            db.execute(
                "UPDATE combat_fight_participants SET entry_hp=%s,entry_max_hp=%s,"
                "entry_hp_damage=%s,entry_health_dead=%s "
                "WHERE fight_id=%s AND character_id=%s",
                (
                    current["hp"],
                    current["max_hp"],
                    current["hp_damage"],
                    current["health_dead"],
                    self.fight_id,
                    self.right_char,
                ),
            )
        entry_character = deepcopy(current)
        actor = self.fight.actors[self.right_char]
        actor.max_hp = current["max_hp"]
        actor.hp = current["hp"]
        actor.hp -= combat_damage
        self.fight.phase = "finished"
        self.fight.winner = 0

        def settle(db, members, fight):
            results = []
            for member in members:
                xp = (
                    level_xp(20) - level_xp(18)
                    if member["character_id"] == self.right_char
                    else 0
                )
                results.append(
                    award_shared_member(
                        self.store,
                        db,
                        member["account_id"],
                        member["session_generation"],
                        member["character_id"],
                        fight,
                        Policy(xp=xp),
                    )
                )
            return results

        rewards = settle_shared(
            self.store,
            self.left_account,
            self.left_gen,
            self.left_char,
            self.fight,
            settle,
        )
        self.assertEqual(len(rewards), 2)
        with self.store.connection() as db:
            receipt = db.execute(
                "SELECT start_level,end_level FROM fight_rewards "
                "WHERE fight_id=%s AND character_id=%s",
                (self.fight_id, self.right_char),
            ).fetchone()
        self.assertEqual((receipt["start_level"], receipt["end_level"]), (18, 20))
        return entry_character

    def test_settled_peer_levelup_accepts_frozen_entry_health_on_return(self):
        from wakfu_server.combat_health import persist

        entry = self._settled_levelup_peer()
        result = persist(
            self.store, self.right_account, self.right_gen, entry, self.fight
        )
        self.assertTrue(result["applied"])
        self.assertEqual(result["character"]["level"], 20)
        self.assertEqual(result["character"]["hp_damage"], entry["hp_damage"] + 12)
        self.assertEqual(
            result["character"]["hp"],
            result["character"]["max_hp"] - entry["hp_damage"] - 12,
        )

    def test_settled_peer_levelup_accepts_fresh_canonical_health_on_return(self):
        from wakfu_server.combat_health import persist

        self._settled_levelup_peer()
        canonical = self.store.character(self.right_account, self.right_char)
        result = persist(
            self.store, self.right_account, self.right_gen, canonical, self.fight
        )
        self.assertTrue(result["applied"])
        self.assertEqual(result["character"]["level"], 20)
        self.assertEqual(result["character"]["hp_damage"], canonical["hp_damage"] + 12)

    def test_settled_peer_levelup_preserves_hidden_wounds_across_maximum_change(self):
        from wakfu_server.combat_health import persist

        entry = self._settled_levelup_peer(wound=None, combat_damage=0)
        result = persist(
            self.store, self.right_account, self.right_gen, entry, self.fight
        )
        self.assertTrue(result["applied"])
        self.assertGreater(result["character"]["max_hp"], entry["max_hp"])
        self.assertEqual(result["character"]["hp_damage"], entry["hp_damage"])

    def test_settled_peer_levelup_rejects_unattested_health_and_stale_lease(self):
        from copy import deepcopy
        from wakfu_server.combat_health import persist

        entry = self._settled_levelup_peer()
        with self.store.connection() as db:
            db.execute(
                "UPDATE characters SET hp_damage=hp_damage+1 WHERE id=%s",
                (self.right_char,),
            )
        with self.assertRaisesRegex(ValueError, "Stale fight exit HP"):
            persist(self.store, self.right_account, self.right_gen, entry, self.fight)

        # Restore the attested values, then demonstrate that a replacement
        # owner lease cannot reuse the old participant's health receipt.
        with self.store.connection() as db:
            db.execute(
                "UPDATE characters SET hp_damage=hp_damage-1 WHERE id=%s",
                (self.right_char,),
            )
            db.execute("SAVEPOINT missing_reward_receipt")
            db.execute(
                "DELETE FROM fight_rewards WHERE fight_id=%s AND character_id=%s",
                (self.fight_id, self.right_char),
            )
            with self.assertRaisesRegex(ValueError, "Stale fight exit HP"):
                persist(
                    self.store,
                    self.right_account,
                    self.right_gen,
                    entry,
                    self.fight,
                    db=db,
                )
            db.execute("ROLLBACK TO SAVEPOINT missing_reward_receipt")
            db.execute("RELEASE SAVEPOINT missing_reward_receipt")
        replacement = self.store.begin_session(self.right_account)
        self.store.select_character(self.right_account, replacement, self.right_char)
        with self.assertRaisesRegex(ValueError, "Sesión o personaje inválidos"):
            persist(
                self.store,
                self.right_account,
                self.right_gen,
                deepcopy(entry),
                self.fight,
            )
        with self.store.connection() as db:
            self.assertEqual(
                db.execute(
                    "SELECT count(*) AS n FROM fight_health_exits "
                    "WHERE fight_id=%s AND character_id=%s",
                    (self.fight_id, self.right_char),
                ).fetchone()["n"],
                0,
            )

    def test_settled_peer_levelup_encoder_failure_rolls_back_and_duplicate_is_idempotent(
        self,
    ):
        import struct
        from unittest.mock import patch
        from wakfu_server.combat_lifecycle import return_to_world
        from wakfu_server.combat_runtime_messages import RuntimeMessages

        entry = self._settled_levelup_peer()
        body = struct.pack(">iB", self.fight_id, 0)
        runtime = RuntimeMessages(self.fight)
        before = self.store.character(self.right_account, self.right_char)
        with patch(
            "wakfu_server.combat_lifecycle.outside_progression",
            side_effect=ValueError("injected progression encoder failure"),
        ):
            with self.assertRaisesRegex(
                ValueError, "injected progression encoder failure"
            ):
                return_to_world(
                    self.store,
                    self.right_account,
                    self.right_gen,
                    entry,
                    runtime,
                    body,
                    wp=6,
                )
        self.assertEqual(
            self.store.character(self.right_account, self.right_char)["hp"],
            before["hp"],
        )
        with self.store.connection() as db:
            self.assertEqual(
                db.execute(
                    "SELECT count(*) AS n FROM fight_health_exits "
                    "WHERE fight_id=%s AND character_id=%s",
                    (self.fight_id, self.right_char),
                ).fetchone()["n"],
                0,
            )
        result = return_to_world(
            self.store,
            self.right_account,
            self.right_gen,
            entry,
            runtime,
            body,
            wp=6,
        )
        self.assertTrue(result["applied"])
        current = self.store.character(self.right_account, self.right_char)
        with self.store.connection() as db:
            from wakfu_server import health_policy

            health_policy.apply(db, current, 7)
        duplicate = return_to_world(
            self.store,
            self.right_account,
            self.right_gen,
            entry,
            runtime,
            body,
            wp=6,
        )
        self.assertFalse(duplicate["applied"])
        self.assertEqual(duplicate["character"]["hp"], 7)

    def test_join_is_transactional_same_team_placement_only_and_idempotent(self):
        with self.store.connection() as db:
            self.assertFalse(
                join_participant(
                    self.store,
                    db,
                    self.right_account,
                    self.right_gen,
                    self.right_char,
                    self.fight_id,
                    target_character_id=self.left_char,
                    team=0,
                )
            )
        with self.store.connection() as db:
            rows = tuple(
                db.execute(
                    "SELECT character_id,account_id,team,session_generation "
                    "FROM combat_fight_participants WHERE fight_id=%s ORDER BY character_id",
                    (self.fight_id,),
                )
            )
        self.assertEqual(
            [(r["character_id"], r["account_id"], r["team"]) for r in rows],
            [
                (self.left_char, self.left_account, 0),
                (self.right_char, self.right_account, 0),
            ],
        )
        self.assertEqual(
            {r["session_generation"] for r in rows}, {self.left_gen, self.right_gen}
        )

        with self.assertRaises(ValueError):
            with self.store.connection() as db:
                join_participant(
                    self.store,
                    db,
                    self.right_account,
                    self.right_gen,
                    self.right_char,
                    self.fight_id,
                    target_character_id=self.left_char,
                    team=1,
                )
        with self.store.connection() as db:
            db.execute(
                "UPDATE combat_fights SET status='active' WHERE id=%s", (self.fight_id,)
            )
        third_account, third_char, third_gen = self._player("Shared Third")
        with self.assertRaisesRegex(ValueError, "open for participant admission"):
            with self.store.connection() as db:
                join_participant(
                    self.store,
                    db,
                    third_account,
                    third_gen,
                    third_char,
                    self.fight_id,
                    target_character_id=self.left_char,
                    team=0,
                )

    def test_one_shared_checkpoint_has_membership_authorization_and_global_cas(self):
        self.assertEqual(
            self.checkpoints.save(self.left_account, self.left_gen, self.fight), 1
        )
        self.assertEqual(
            self.checkpoints.read(self.right_account, self.fight_id)["revision"], 1
        )
        self.fight.actors[self.right_char].hp -= 7
        self.assertEqual(
            self.checkpoints.save(
                self.right_account, self.right_gen, self.fight, expected_revision=1
            ),
            2,
        )
        left_view = self.checkpoints.read(self.left_account, self.fight_id)
        self.assertEqual(left_view["revision"], 2)
        self.assertEqual(
            left_view["snapshot"]["actors"][str(self.right_char)]["hp"], 38
        )
        outsider_account, _, _ = self._player("Shared Outsider")
        with self.assertRaisesRegex(ValueError, "does not belong"):
            self.checkpoints.read(outsider_account, self.fight_id)
        with self.assertRaises(ValueError):
            self.checkpoints.save(
                self.left_account, self.left_gen, self.fight, expected_revision=1
            )

        stale = self.store.begin_session(self.right_account)
        self.store.select_character(self.right_account, stale, self.right_char)
        with self.assertRaisesRegex(ValueError, "stale"):
            self.checkpoints.save(
                self.right_account, self.right_gen, self.fight, expected_revision=2
            )
        self.assertTrue(
            takeover_participant(
                self.store,
                self.right_account,
                stale,
                self.right_char,
                self.fight_id,
                previous_generation=self.right_gen,
            )
        )
        self.assertEqual(
            self.checkpoints.save(
                self.right_account, stale, self.fight, expected_revision=2
            ),
            3,
        )

    def _finish(self):
        self.fight.phase = "finished"
        self.fight.winner = 0

    def _award_all(self, db, members, fight, *, fail_after_first=False):
        from wakfu_server.combat_rewards import Policy, award_shared_member

        results = []
        for index, member in enumerate(members):
            results.append(
                award_shared_member(
                    self.store,
                    db,
                    member["account_id"],
                    member["session_generation"],
                    member["character_id"],
                    fight,
                    Policy(xp=101 + index, kamas=7 + index),
                )
            )
            if fail_after_first and index == 0:
                raise ValueError("injected second-owner settlement failure")
        return results

    def test_settlement_rolls_back_all_members_then_commits_and_replays_once(self):
        self._finish()
        before = {
            self.left_char: self.store.character(self.left_account, self.left_char)[
                "xp"
            ],
            self.right_char: self.store.character(self.right_account, self.right_char)[
                "xp"
            ],
        }
        with self.assertRaisesRegex(ValueError, "second-owner"):
            settle_shared(
                self.store,
                self.left_account,
                self.left_gen,
                self.left_char,
                self.fight,
                lambda db, members, fight: self._award_all(
                    db, members, fight, fail_after_first=True
                ),
            )
        with self.store.connection() as db:
            self.assertEqual(
                db.execute(
                    "SELECT status FROM combat_fights WHERE id=%s", (self.fight_id,)
                ).fetchone()["status"],
                "placement",
            )
            self.assertEqual(
                db.execute("SELECT count(*) AS n FROM fight_rewards").fetchone()["n"], 0
            )
        self.assertEqual(
            self.store.character(self.left_account, self.left_char)["xp"],
            before[self.left_char],
        )

        # Replace the second owner's socket generation. The final live owner is
        # still allowed to settle the frozen durable roster exactly once.
        replacement = self.store.begin_session(self.right_account)
        self.store.select_character(self.right_account, replacement, self.right_char)
        results = settle_shared(
            self.store,
            self.left_account,
            self.left_gen,
            self.left_char,
            self.fight,
            self._award_all,
        )
        self.assertEqual([item["awarded"] for item in results], [True, True])
        self.assertEqual(
            [
                self.store.character(self.left_account, self.left_char)["xp"]
                - before[self.left_char],
                self.store.character(self.right_account, self.right_char)["xp"]
                - before[self.right_char],
            ],
            [101, 102],
        )
        replay = settle_shared(
            self.store,
            self.left_account,
            self.left_gen,
            self.left_char,
            self.fight,
            self._award_all,
        )
        self.assertEqual([item["awarded"] for item in replay], [False, False])
        with self.store.connection() as db:
            self.assertEqual(
                db.execute("SELECT count(*) AS n FROM fight_rewards").fetchone()["n"], 2
            )
            self.assertEqual(
                db.execute(
                    "SELECT status FROM combat_fights WHERE id=%s", (self.fight_id,)
                ).fetchone()["status"],
                "finished",
            )

    def test_concurrent_finalizers_serialize_and_apply_each_owner_once(self):
        self._finish()
        barrier = threading.Barrier(2)

        def finalize(account, generation, character):
            barrier.wait(timeout=5)
            return settle_shared(
                self.store,
                account,
                generation,
                character,
                self.fight,
                self._award_all,
            )

        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(
                workers.map(
                    lambda args: finalize(*args),
                    (
                        (self.left_account, self.left_gen, self.left_char),
                        (self.right_account, self.right_gen, self.right_char),
                    ),
                )
            )
        awarded = sorted(item["awarded"] for batch in results for item in batch)
        self.assertEqual(awarded, [False, False, True, True])
        with self.store.connection() as db:
            self.assertEqual(
                db.execute(
                    "SELECT count(*) AS n FROM fight_rewards WHERE fight_id=%s",
                    (self.fight_id,),
                ).fetchone()["n"],
                2,
            )

    def test_settlement_waits_for_intergame_before_locking_the_session(self):
        from time import monotonic, sleep
        from wakfu_server.account_bans import require_access
        from wakfu_server.achievements.service import _owner
        from wakfu_server.intergame_domain import Intergame

        self._finish()
        identity = dict(account_id=self.left_account, generation=self.left_gen)

        def progression(db, members, fight):
            for member in members:
                _owner(
                    db, dict(account_id=member["account_id"], id=member["character_id"])
                )
            return self._award_all(db, members, fight)

        with ThreadPoolExecutor(max_workers=1) as pool:
            with self.store.connection() as db:
                # Pause an actual heartbeat between its account and session locks.
                require_access(db, self.left_account, self.store.now())
                result = pool.submit(
                    settle_shared,
                    self.store,
                    self.left_account,
                    self.left_gen,
                    self.left_char,
                    self.fight,
                    progression,
                )
                deadline = monotonic() + 3
                while monotonic() < deadline:
                    if db.execute(
                        "SELECT 1 FROM pg_locks WHERE NOT granted "
                        "AND pg_backend_pid()=ANY(pg_blocking_pids(pid)) LIMIT 1"
                    ).fetchone():
                        break
                    if result.done():
                        self.fail(
                            f"Settlement bypassed the account guard: {result.result()}"
                        )
                    sleep(0.01)
                else:
                    self.fail("Settlement never waited for the heartbeat account lock")
                db.execute("SET LOCAL lock_timeout='500ms'")
                Intergame(self.store)._authorize(db, identity)
            self.assertEqual(
                [item["awarded"] for item in result.result(timeout=5)], [True, True]
            )

    def test_finalizer_must_take_over_durable_generation_before_settlement(self):
        self._finish()
        replacement = self.store.begin_session(self.left_account)
        self.store.select_character(self.left_account, replacement, self.left_char)
        with self.assertRaisesRegex(ValueError, "durable fight lease"):
            settle_shared(
                self.store,
                self.left_account,
                replacement,
                self.left_char,
                self.fight,
                self._award_all,
            )
        with self.store.connection() as db:
            self.assertEqual(
                db.execute(
                    "SELECT status FROM combat_fights WHERE id=%s", (self.fight_id,)
                ).fetchone()["status"],
                "placement",
            )
            self.assertEqual(
                db.execute("SELECT count(*) AS n FROM fight_rewards").fetchone()["n"],
                0,
            )

        self.assertTrue(
            takeover_participant(
                self.store,
                self.left_account,
                replacement,
                self.left_char,
                self.fight_id,
                previous_generation=self.left_gen,
            )
        )
        awards = settle_shared(
            self.store,
            self.left_account,
            replacement,
            self.left_char,
            self.fight,
            self._award_all,
        )
        self.assertEqual([award["awarded"] for award in awards], [True, True])

    def test_shared_lifecycle_awards_and_builds_private_reports_for_every_owner(self):
        from wakfu_server.combat_lifecycle import prepare_finish_shared
        from wakfu_server.combat_rewards import Policy
        from wakfu_server.combat_runtime_messages import RuntimeMessages

        self._finish()
        runtime = RuntimeMessages(self.fight)
        metadata = {
            self.left_char: dict(
                kind="player",
                account_id=self.left_account,
                name="Shared Left",
                breed=2,
                is_male=True,
            ),
            self.right_char: dict(
                kind="player",
                account_id=self.right_account,
                name="Shared Right",
                breed=2,
                is_male=False,
            ),
            -200: dict(kind="monster", ref=5525),
        }

        def policy(db, member, character):
            return Policy(xp=101, kamas=7)

        def loot(db, member, reward):
            return {
                "loots": [dict(reference=2026, quantity=1)],
                "packets": [(13713, str(member["character_id"]).encode())],
            }

        runtime.awaiting_ack = {"turn": 17}
        runtime.pending = [(12916, b"pending")]

        def fail_on_second_owner(db, member, reward):
            if member["character_id"] == self.right_char:
                raise ValueError("injected second-owner loot failure")
            return loot(db, member, reward)

        with self.assertRaisesRegex(ValueError, "second-owner loot"):
            prepare_finish_shared(
                self.store,
                self.left_account,
                self.left_gen,
                self.left_char,
                runtime,
                metadata,
                duration_ms=100,
                fight_instance_id=self.fight_id,
                policy_resolver=policy,
                loot_resolver=fail_on_second_owner,
            )
        self.assertEqual(runtime.awaiting_ack, {"turn": 17})
        self.assertEqual(runtime.pending, [(12916, b"pending")])
        with self.store.connection() as db:
            self.assertEqual(
                db.execute(
                    "SELECT count(*) AS n FROM fight_rewards WHERE fight_id=%s",
                    (self.fight_id,),
                ).fetchone()["n"],
                0,
            )
            self.assertEqual(
                db.execute(
                    "SELECT status FROM combat_fights WHERE id=%s", (self.fight_id,)
                ).fetchone()["status"],
                "placement",
            )

        # Packet framing is part of settlement validity. An opcode that cannot
        # fit the transport header must fail before the rewards transaction
        # commits, rather than failing later in the socket writer.
        with patch(
            "wakfu_server.combat_lifecycle.combat_results.finish_messages",
            return_value=[(0x10000, b"invalid opcode")],
        ):
            with self.assertRaisesRegex(ValueError, "invalid native packet"):
                prepare_finish_shared(
                    self.store,
                    self.left_account,
                    self.left_gen,
                    self.left_char,
                    runtime,
                    metadata,
                    duration_ms=100,
                    fight_instance_id=self.fight_id,
                    policy_resolver=policy,
                    expected_accounts={self.left_account, self.right_account},
                )
        with self.store.connection() as db:
            self.assertEqual(
                db.execute(
                    "SELECT count(*) AS n FROM fight_rewards WHERE fight_id=%s",
                    (self.fight_id,),
                ).fetchone()["n"],
                0,
            )
            self.assertEqual(
                db.execute(
                    "SELECT status FROM combat_fights WHERE id=%s", (self.fight_id,)
                ).fetchone()["status"],
                "placement",
            )

        result = prepare_finish_shared(
            self.store,
            self.left_account,
            self.left_gen,
            self.left_char,
            runtime,
            metadata,
            duration_ms=100,
            fight_instance_id=self.fight_id,
            policy_resolver=policy,
            loot_resolver=loot,
        )
        self.assertEqual(set(result), {self.left_account, self.right_account})
        self.assertTrue(
            all(
                any(opcode == 12755 for opcode, payload in packets)
                for packets in result.values()
            )
        )
        self.assertNotEqual(
            next(
                payload
                for opcode, payload in result[self.left_account]
                if opcode == 12755
            ),
            next(
                payload
                for opcode, payload in result[self.right_account]
                if opcode == 12755
            ),
        )
        self.assertEqual(
            [
                self.store.character(self.left_account, self.left_char)["xp"],
                self.store.character(self.right_account, self.right_char)["xp"],
            ],
            [101, 101],
        )
        with self.store.connection() as db:
            self.assertEqual(
                db.execute(
                    "SELECT count(*) AS n FROM fight_rewards WHERE fight_id=%s",
                    (self.fight_id,),
                ).fetchone()["n"],
                2,
            )
            self.assertEqual(
                db.execute(
                    "SELECT status FROM combat_fights WHERE id=%s", (self.fight_id,)
                ).fetchone()["status"],
                "finished",
            )

    def test_adapter_settled_takeover_replays_owner_batch_and_fences_return(self):
        adapter = CombatSessionAdapter(self.store)
        left = adapter.session(
            self.left_account,
            self.left_gen,
            self.store.character(self.left_account, self.left_char),
        )
        right_actor = self.fight.actors.pop(self.right_char)
        adapter.registry.register(self.fight, left, runtime={"shared": self.fight})
        right_character = self.store.character(self.right_account, self.right_char)
        right = adapter.session(self.right_account, self.right_gen, right_character)
        adapter.join(
            right,
            struct.pack(">qB", self.left_char, 0),
            right_actor,
            actor_payload=lambda *args: (b"actor", b"effects"),
            bootstrap_packets=lambda *args: ((12847, b"joined"),),
        )
        shared_fight = adapter.registry.lookup(self.fight_id).fight
        self.fight = shared_fight
        self._finish()
        settle_shared(
            self.store,
            self.left_account,
            self.left_gen,
            self.left_char,
            self.fight,
            lambda db, members, fight: None,
        )
        adapter.settle_finished(
            left,
            self.fight_id,
            lambda shared: {
                self.left_account: ((12755, b"left-result"),),
                self.right_account: ((12755, b"right-result"),),
            },
        )
        adapter.disconnect(right)
        replacement_generation = self.store.begin_session(self.right_account)
        self.store.select_character(
            self.right_account, replacement_generation, self.right_char
        )
        replacement = adapter.session(
            self.right_account, replacement_generation, right_character
        )
        adapter.takeover_settled(replacement, self.fight_id)
        replay = adapter.drain(replacement, self.fight_id)
        self.assertEqual(
            [batch.packets for batch in replay], [((12755, b"right-result"),)]
        )
        with self.store.connection() as db:
            row = db.execute(
                "SELECT session_generation FROM combat_fight_participants "
                "WHERE fight_id=%s AND character_id=%s",
                (self.fight_id, self.right_char),
            ).fetchone()
        self.assertEqual(row["session_generation"], replacement_generation)
        self.assertFalse(adapter.mark_returned(replacement, self.fight_id))
        with self.assertRaisesRegex(ValueError, "unavailable"):
            adapter.takeover_settled(replacement, self.fight_id)

    def test_terminal_checkpoint_world_recovery_returns_one_owner_idempotently(self):
        """A fresh world login returns one settled owner without fight replay.

        The native client has no fight model after its world bootstrap, so
        cached terminal frames are not replayed into that connection. Rewards
        remain settled once; HP return and owner-index release are independent
        of the other participant's pending result ACK.
        """
        from wakfu_server.combat_lifecycle import prepare_finish_shared, return_to_world
        from wakfu_server.combat_rewards import Policy
        from wakfu_server.combat_runtime_messages import RuntimeMessages

        adapter = CombatSessionAdapter(self.store)
        left_character = self.store.character(self.left_account, self.left_char)
        left = adapter.session(self.left_account, self.left_gen, left_character)
        right_character = self.store.character(self.right_account, self.right_char)
        right_actor = self.fight.actors.pop(self.right_char)
        shared = adapter.register(left, self.fight, runtime=RuntimeMessages(self.fight))
        right = adapter.session(self.right_account, self.right_gen, right_character)
        adapter.join(
            right,
            struct.pack(">qB", self.left_char, 0),
            right_actor,
            actor_payload=lambda *args: (b"actor", b"effects"),
            bootstrap_packets=lambda *args: ((12847, b"joined"),),
        )
        self.fight = shared.fight
        # Model the incident: the last checkpoint committed while active, then
        # the result/rewards committed but the later terminal checkpoint write
        # failed. World recovery must close this stale active row atomically.
        self.fight.phase = "active"
        self.checkpoints.save_shared(shared, self.left_account, self.left_gen)
        with self.store.connection() as db:
            legacy_active_snapshot = db.execute(
                "SELECT snapshot FROM fight_checkpoints WHERE fight_id=%s",
                (self.fight_id,),
            ).fetchone()["snapshot"]
        self._finish()
        runtime = shared.runtime
        metadata = {
            self.left_char: dict(
                kind="player",
                account_id=self.left_account,
                name="Shared Left",
                breed=2,
                is_male=True,
            ),
            self.right_char: dict(
                kind="player",
                account_id=self.right_account,
                name="Shared Right",
                breed=2,
                is_male=False,
            ),
            -200: dict(kind="monster", ref=5525),
        }

        def finish(current):
            return prepare_finish_shared(
                self.store,
                self.left_account,
                self.left_gen,
                self.left_char,
                current.runtime,
                metadata,
                duration_ms=74_000,
                fight_instance_id=self.fight_id,
                policy_resolver=lambda db, member, character: Policy(xp=101, kamas=7),
                expected_accounts={self.left_account, self.right_account},
            )

        adapter.settle_finished(left, self.fight_id, finish)
        with self.store.connection() as db:
            durable_terminal = db.execute(
                "SELECT status,revision,snapshot FROM fight_checkpoints WHERE fight_id=%s",
                (self.fight_id,),
            ).fetchone()
            self.assertEqual(durable_terminal["status"], "ended")
            self.assertEqual(durable_terminal["snapshot"]["phase"], "finished")
            # Recreate the historical mixed state from a pre-terminal build:
            # fight settlement committed, but only an active combat snapshot
            # survived. The in-memory recovery path repairs this when present.
            db.execute(
                "UPDATE fight_checkpoints SET status='active',revision=revision+1,"
                "snapshot=%s WHERE fight_id=%s",
                (Jsonb(legacy_active_snapshot), self.fight_id),
            )
        with self.store.connection() as db:
            before = {
                "reward_count": db.execute(
                    "SELECT count(*) AS n FROM fight_rewards WHERE fight_id=%s",
                    (self.fight_id,),
                ).fetchone()["n"],
                "fight_status": db.execute(
                    "SELECT status FROM combat_fights WHERE id=%s",
                    (self.fight_id,),
                ).fetchone()["status"],
                "checkpoint_status": db.execute(
                    "SELECT status,snapshot FROM fight_checkpoints WHERE fight_id=%s",
                    (self.fight_id,),
                ).fetchone(),
            }
        checkpoint_before = before["checkpoint_status"]
        before["checkpoint_snapshot_phase"] = checkpoint_before["snapshot"]["phase"]
        before["checkpoint_status"] = checkpoint_before["status"]
        self.assertEqual(
            before,
            {
                "reward_count": 2,
                "fight_status": "finished",
                "checkpoint_status": "active",
                "checkpoint_snapshot_phase": "active",
            },
        )
        left_xp = self.store.character(self.left_account, self.left_char)["xp"]
        right_xp = self.store.character(self.right_account, self.right_char)["xp"]

        # The result was committed, but this socket closed before any return
        # ACK. A new login receives world state, not native fight result frames.
        adapter.disconnect(right)
        self.store.end_session(self.right_account, self.right_gen)
        replacement_generation = self.store.begin_session(self.right_account)
        self.store.select_character(
            self.right_account, replacement_generation, self.right_char
        )
        replacement_character = self.store.character(
            self.right_account, self.right_char
        )
        replacement = adapter.session(
            self.right_account, replacement_generation, replacement_character
        )
        # A restarted process has no terminal runtime, and the old active
        # snapshot cannot prove final HP. Startup preserves the finished fight
        # row but the empty Registry correctly refuses to infer a return.
        self.checkpoints.recover_interrupted()
        restarted_adapter = CombatSessionAdapter(self.store)
        self.assertIsNone(
            restarted_adapter.recover_settled_world(
                restarted_adapter.session(
                    self.right_account, replacement_generation, replacement_character
                ),
                replacement_character,
                wp=6,
            )
        )
        with patch(
            "wakfu_server.combat_health.persist",
            side_effect=ValueError("injected return persistence failure"),
        ):
            with self.assertRaisesRegex(ValueError, "injected return"):
                adapter.recover_settled_world(replacement, replacement_character, wp=6)
        with self.store.connection() as db:
            row = db.execute(
                "SELECT p.session_generation,c.status AS checkpoint_status "
                "FROM combat_fight_participants p JOIN fight_checkpoints c "
                "ON c.fight_id=p.fight_id WHERE p.fight_id=%s AND p.character_id=%s",
                (self.fight_id, self.right_char),
            ).fetchone()
            self.assertEqual(row["session_generation"], self.right_gen)
            self.assertEqual(row["checkpoint_status"], "active")
            self.assertEqual(
                db.execute(
                    "SELECT count(*) AS n FROM fight_health_exits WHERE fight_id=%s",
                    (self.fight_id,),
                ).fetchone()["n"],
                0,
            )
        self.assertIs(adapter.registry.lookup_character(self.right_char), shared)

        recovered = adapter.recover_settled_world(
            replacement, replacement_character, wp=6
        )
        self.assertIsNotNone(recovered)
        self.assertTrue(recovered["applied"])
        opcodes = [opcode for opcode, _ in recovered["packets"]]
        self.assertIn(13713, opcodes)
        self.assertIn(13078, opcodes)
        self.assertIn(12436, opcodes)
        self.assertIn(13021, opcodes)
        self.assertNotIn(12238, opcodes)
        self.assertNotIn(12755, opcodes)
        self.assertNotIn(13420, opcodes)
        self.assertIsNone(adapter.registry.lookup_character(self.right_char))
        self.assertIs(adapter.registry.lookup_character(self.left_char), shared)
        self.assertNotEqual(
            adapter.registry.by_actor.get(self.right_char), self.fight_id
        )
        with self.store.connection() as db:
            checkpoint = db.execute(
                "SELECT status,revision,snapshot FROM fight_checkpoints WHERE fight_id=%s",
                (self.fight_id,),
            ).fetchone()
            self.assertEqual(checkpoint["status"], "ended")
            self.assertEqual(checkpoint["revision"], 4)
            self.assertEqual(checkpoint["snapshot"]["phase"], "finished")
        self.assertEqual(
            self.store.character(self.left_account, self.left_char)["xp"], left_xp
        )
        self.assertEqual(
            self.store.character(self.right_account, self.right_char)["xp"], right_xp
        )
        with self.store.connection() as db:
            self.assertEqual(
                db.execute(
                    "SELECT count(*) AS n FROM fight_rewards WHERE fight_id=%s",
                    (self.fight_id,),
                ).fetchone()["n"],
                before["reward_count"],
            )
            self.assertEqual(
                db.execute(
                    "SELECT count(*) AS n FROM fight_health_exits WHERE fight_id=%s",
                    (self.fight_id,),
                ).fetchone()["n"],
                1,
            )

        # A subsequent login no longer resolves the returned character to the
        # old fight, and its world snapshot reads committed inventory/wallet.
        self.store.end_session(self.right_account, replacement_generation)
        next_generation = self.store.begin_session(self.right_account)
        self.store.select_character(
            self.right_account, next_generation, self.right_char
        )
        next_character = self.store.character(self.right_account, self.right_char)
        next_session = adapter.session(
            self.right_account, next_generation, next_character
        )
        self.assertIsNone(
            adapter.recover_settled_world(next_session, next_character, wp=6)
        )
        self.assertIs(adapter.registry.lookup(self.fight_id), shared)

        with self.store.connection() as db:
            exit_row = db.execute(
                "SELECT reason,return_acknowledged_at FROM fight_health_exits "
                "WHERE fight_id=%s AND character_id=%s",
                (self.fight_id, self.right_char),
            ).fetchone()
            self.assertEqual(exit_row["reason"], "return")
            self.assertIsNotNone(exit_row["return_acknowledged_at"])
            self.assertEqual(
                db.execute(
                    "SELECT count(*) AS n FROM fight_health_exits WHERE fight_id=%s",
                    (self.fight_id,),
                ).fetchone()["n"],
                1,
            )

        # The second owner still has its independent result/return window.
        left_batch = adapter.drain(left, self.fight_id)
        self.assertTrue(
            any(opcode == 12755 for batch in left_batch for opcode, _ in batch.packets)
        )
        left_result = return_to_world(
            self.store,
            self.left_account,
            self.left_gen,
            left_character,
            runtime,
            struct.pack(">iB", self.fight_id, 0),
            wp=6,
        )
        self.assertTrue(left_result["applied"])
        self.assertTrue(adapter.mark_returned(left, self.fight_id))
        with self.assertRaisesRegex(ValueError, "Unknown shared fight"):
            adapter.registry.lookup(self.fight_id)
        self.assertIsNone(adapter.registry.lookup_character(self.left_char))
        self.assertIsNone(adapter.registry.lookup_character(self.right_char))
        with self.store.connection() as db:
            self.assertEqual(
                db.execute(
                    "SELECT count(*) AS n FROM fight_rewards WHERE fight_id=%s",
                    (self.fight_id,),
                ).fetchone()["n"],
                2,
            )
        self.assertEqual(
            db.execute(
                "SELECT count(*) AS n FROM fight_health_exits WHERE fight_id=%s",
                (self.fight_id,),
            ).fetchone()["n"],
            2,
        )

    def test_terminal_snapshot_recovers_after_registry_restart_without_reward(self):
        """Finished NPC victories survive restart without a player reward row."""
        from wakfu_server.combat_runtime_messages import RuntimeMessages
        from wakfu_server.combat_lifecycle import prepare_finish_shared
        from wakfu_server.combat_shared import Session
        from wakfu_server.fight_store import recoverable_finished_fight

        adapter = CombatSessionAdapter(self.store)
        left_character = self.store.character(self.left_account, self.left_char)
        left = adapter.session(self.left_account, self.left_gen, left_character)
        right_character = self.store.character(self.right_account, self.right_char)
        right_actor = self.fight.actors.pop(self.right_char)
        shared = adapter.register(left, self.fight, runtime=RuntimeMessages(self.fight))
        right = adapter.session(self.right_account, self.right_gen, right_character)
        adapter.join(
            right,
            struct.pack(">qB", self.left_char, 0),
            right_actor,
            actor_payload=lambda *args: (b"actor", b"effects"),
            bootstrap_packets=lambda *args: ((12847, b"joined"),),
        )
        self.fight = shared.fight
        self.fight.phase = "active"
        self.checkpoints.save_shared(shared, self.left_account, self.left_gen)
        self._finish()
        self.fight.winner = 1  # The NPC team won; neither player receives a reward.
        metadata = {
            self.left_char: dict(
                kind="player",
                account_id=self.left_account,
                name="Shared Left",
                breed=2,
                is_male=True,
            ),
            self.right_char: dict(
                kind="player",
                account_id=self.right_account,
                name="Shared Right",
                breed=2,
                is_male=False,
            ),
            -200: dict(kind="monster", ref=5525),
        }

        def finish(current):
            return prepare_finish_shared(
                self.store,
                self.left_account,
                self.left_gen,
                self.left_char,
                current.runtime,
                metadata,
                duration_ms=10_000,
                fight_instance_id=self.fight_id,
                policy_resolver=lambda *args: self.fail(
                    "NPC victory must not award a player"
                ),
                expected_accounts={self.left_account, self.right_account},
            )

        adapter.settle_finished(left, self.fight_id, finish)
        with self.store.connection() as db:
            self.assertEqual(
                db.execute(
                    "SELECT count(*) AS n FROM fight_rewards WHERE fight_id=%s",
                    (self.fight_id,),
                ).fetchone()["n"],
                0,
            )
            checkpoint = db.execute(
                "SELECT status,snapshot FROM fight_checkpoints WHERE fight_id=%s",
                (self.fight_id,),
            ).fetchone()
            self.assertEqual(checkpoint["status"], "ended")
            self.assertEqual(checkpoint["snapshot"]["phase"], "finished")
            # A terminal snapshot with a lagging status is still safe at startup.
            db.execute(
                "UPDATE fight_checkpoints SET status='active' WHERE fight_id=%s",
                (self.fight_id,),
            )

        self.store.end_session(self.left_account, self.left_gen)
        self.store.end_session(self.right_account, self.right_gen)
        self.checkpoints.recover_interrupted()
        with self.store.connection() as db:
            self.assertEqual(
                db.execute(
                    "SELECT status FROM combat_fights WHERE id=%s", (self.fight_id,)
                ).fetchone()["status"],
                "finished",
            )
            self.assertEqual(
                db.execute(
                    "SELECT status FROM fight_checkpoints WHERE fight_id=%s",
                    (self.fight_id,),
                ).fetchone()["status"],
                "active",
            )

        replacement_generation = self.store.begin_session(self.left_account)
        self.store.select_character(
            self.left_account, replacement_generation, self.left_char
        )
        replacement_character = self.store.character(self.left_account, self.left_char)
        replacement_adapter = CombatSessionAdapter(self.store)
        replacement = replacement_adapter.session(
            self.left_account, replacement_generation, replacement_character
        )
        stale_session = Session(
            self.left_account,
            self.left_char,
            self.left_gen,
            replacement_character["map_id"],
            replacement_character.get("instance_id", 0),
        )
        with self.assertRaises(ValueError):
            replacement_adapter.recover_settled_world(
                stale_session, replacement_character, wp=6
            )
        with self.store.connection() as db:
            self.assertEqual(
                db.execute(
                    "SELECT status FROM fight_checkpoints WHERE fight_id=%s",
                    (self.fight_id,),
                ).fetchone()["status"],
                "active",
            )
            self.assertEqual(
                db.execute(
                    "SELECT count(*) AS n FROM fight_health_exits WHERE fight_id=%s",
                    (self.fight_id,),
                ).fetchone()["n"],
                0,
            )
        recovered = replacement_adapter.recover_settled_world(
            replacement, replacement_character, wp=6
        )
        self.assertIsNotNone(recovered)
        self.assertEqual(recovered["fight_id"], self.fight_id)
        self.assertNotIn(12238, [opcode for opcode, _ in recovered["packets"]])
        self.assertNotIn(12755, [opcode for opcode, _ in recovered["packets"]])
        self.assertNotIn(
            -200,
            [
                struct.unpack(">q", payload[:8])[0]
                for opcode, payload in recovered["packets"]
                if opcode == 13046 and len(payload) >= 8
            ],
        )
        self.assertFalse(recovered["applied"] is False)
        self.assertIsNone(
            replacement_adapter.recover_settled_world(
                replacement,
                self.store.character(self.left_account, self.left_char),
                wp=6,
            )
        )
        self.assertIsNone(
            recoverable_finished_fight(self.store, self.left_account, self.left_char)
        )
        self.assertGreater(
            create(
                self.store, self.left_account, replacement_generation, self.left_char
            ),
            self.fight_id,
        )
        with self.store.connection() as db:
            self.assertEqual(
                db.execute(
                    "SELECT status,snapshot FROM fight_checkpoints WHERE fight_id=%s",
                    (self.fight_id,),
                ).fetchone()["status"],
                "ended",
            )
            self.assertEqual(
                db.execute(
                    "SELECT count(*) AS n FROM fight_health_exits WHERE fight_id=%s",
                    (self.fight_id,),
                ).fetchone()["n"],
                1,
            )

    def test_unreturned_finished_participant_can_take_over_but_acknowledged_cannot(
        self,
    ):
        self._finish()
        settle_shared(
            self.store,
            self.left_account,
            self.left_gen,
            self.left_char,
            self.fight,
            lambda db, members, fight: (),
        )
        replacement = self.store.begin_session(self.right_account)
        self.store.select_character(self.right_account, replacement, self.right_char)
        self.assertTrue(
            takeover_participant(
                self.store,
                self.right_account,
                replacement,
                self.right_char,
                self.fight_id,
                previous_generation=self.right_gen,
            )
        )
        with self.store.connection() as db:
            db.execute(
                "INSERT INTO fight_health_exits(generation,fight_id,character_id,reason,created_at,return_acknowledged_at) "
                "VALUES(%s,%s,%s,'return',%s,%s)",
                (
                    replacement,
                    self.fight_id,
                    self.right_char,
                    self.store.now(),
                    self.store.now(),
                ),
            )
        newer = self.store.begin_session(self.right_account)
        self.store.select_character(self.right_account, newer, self.right_char)
        with self.assertRaisesRegex(ValueError, "already acknowledged return"):
            takeover_participant(
                self.store,
                self.right_account,
                newer,
                self.right_char,
                self.fight_id,
                previous_generation=replacement,
            )

    def test_session_adapter_persists_join_before_publishing_shared_batches(self):
        from unittest.mock import patch

        # Session world coordinates must agree with the durable admission
        # authority; newly created test characters otherwise retain spawn map.
        with self.store.connection() as db:
            for character_id, x in ((self.left_char, 0), (self.right_char, 1)):
                db.execute(
                    "UPDATE characters SET map_id=1134,instance_id=0,x=%s,y=0,z=0 "
                    "WHERE id=%s",
                    (x, character_id),
                )
        adapter = CombatSessionAdapter(self.store)
        left = adapter.session(
            self.left_account,
            self.left_gen,
            {"id": self.left_char, "map_id": 1134, "instance_id": 0},
        )
        right = adapter.session(
            self.right_account,
            self.right_gen,
            {"id": self.right_char, "map_id": 1134, "instance_id": 0},
        )
        starter_fight = Fight(
            self.fight_id,
            [
                deepcopy(self.fight.actors[self.left_char]),
                deepcopy(self.fight.actors[-200]),
            ],
            self.fight.walkable,
            self.fight.placement,
        )
        shared = adapter.register(left, starter_fight)
        actor = adapter.player_actor(right, team=0)
        from wakfu_server.combat_orientation import INITIAL_PLAYER_DIRECTION

        self.assertEqual(actor.direction, INITIAL_PLAYER_DIRECTION)
        load_character = self.store.character

        def transaction_character(account_id, character_id, db=None):
            self.assertIsNotNone(db)
            return load_character(account_id, character_id, db)

        with patch.object(self.store, "character", transaction_character):
            joined = adapter.join(
                right,
                struct.pack(">qB", self.left_char, 0),
                actor,
                bootstrap_packets=lambda *_: [(12847, b"native-placement")],
            )
        self.assertIs(joined, shared)
        joined_actor = shared.fight.actors[self.right_char]
        payload, _effects = adapter.actor_payload(shared.fight, joined_actor, right)
        self.assertEqual(payload[27], joined_actor.direction)
        with self.store.connection() as db:
            rows = tuple(
                db.execute(
                    "SELECT character_id,account_id,session_generation "
                    "FROM combat_fight_participants WHERE fight_id=%s "
                    "ORDER BY character_id",
                    (self.fight_id,),
                )
            )
        self.assertEqual(
            [
                (row["character_id"], row["account_id"], row["session_generation"])
                for row in rows
            ],
            [
                (self.left_char, self.left_account, self.left_gen),
                (self.right_char, self.right_account, self.right_gen),
            ],
        )
        adapter.publish(left, self.fight_id, [(12502, b"shared-turn")])
        left_batches = adapter.drain(left, self.fight_id)
        right_batches = adapter.drain(right, self.fight_id)
        # Placement publishes authoritative coordinates (13652); 13026 is
        # the distinct combat roster refresh, not this admission snapshot.
        self.assertEqual(
            [packet[0] for packet in left_batches[0].packets], [12436, 13091, 13652]
        )
        # Admission freezes regeneration for the actual joining actor on both
        # transports before publishing its appearance/placement.
        regeneration = (12436, struct.pack(">qii", self.right_char, joined_actor.hp, 0))
        self.assertEqual(left_batches[0].packets[0], regeneration)
        self.assertEqual(
            right_batches[0].packets,
            (regeneration, (12847, b"native-placement")),
        )
        with self.store.connection() as db:
            regen = db.execute(
                "SELECT initial_hp,coefficient FROM character_regeneration "
                "WHERE character_id=%s",
                (self.right_char,),
            ).fetchone()
        self.assertEqual(
            (regen["initial_hp"], regen["coefficient"]), (joined_actor.hp, 0)
        )
        self.assertEqual(left_batches[1].packets, ((12502, b"shared-turn"),))
        self.assertEqual(right_batches[1].packets, ((12502, b"shared-turn"),))
        self.assertEqual(left_batches[1].sequence, right_batches[1].sequence)
        self.assertEqual(left_batches[1].sequence, 2)
