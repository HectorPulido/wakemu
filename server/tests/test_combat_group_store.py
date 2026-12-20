import unittest
from concurrent.futures import ThreadPoolExecutor
from psycopg.types.json import Jsonb
from psycopg.pq import TransactionStatus
from postgres_case import PostgresCase
from wakfu_server import monster_reproduction
from wakfu_server.combat_group_store import PersistentGroups
from wakfu_server.monsters import REFERENCES, owned_instance


class DurableGroupsTests(PostgresCase):
    def setUp(self):
        super().setUp()
        with self.store.connection() as db:
            self.fight_id = db.execute(
                "INSERT INTO combat_fights(status) VALUES('active') RETURNING id"
            ).fetchone()["id"]
        self.groups = PersistentGroups(self.store)
        self.members = [owned_instance(5525, 1, -200, map_id=1134, x=-7, y=-7, z=-1)]
        self.key = self.groups.register(1134, 0, 501, self.members)

    @staticmethod
    def summon_only_mixed_members(instance_id=0, id_start=9000):
        refs = (5373, 5403, 5404, 5373, 5374)
        return [
            owned_instance(
                reference,
                REFERENCES[reference]["min_level"],
                -(id_start + index),
                map_id=1134,
                x=-7 + index,
                y=-7,
                z=-1,
                instance_id=instance_id,
            )
            for index, reference in enumerate(refs)
        ]

    def insert_legacy_group(self, key, members, *, status="available"):
        with self.store.connection() as db, db.transaction():
            db.execute(
                "INSERT INTO combat_groups(map_id,instance_id,group_id,members,status) "
                "VALUES(%s,%s,%s,%s,%s)",
                (*key, Jsonb(members), status),
            )
            for member in members:
                db.execute(
                    "INSERT INTO combat_group_members(map_id,instance_id,monster_id,group_id) "
                    "VALUES(%s,%s,%s,%s)",
                    (key[0], key[1], member["id"], key[2]),
                )

    def persisted_members(self, key):
        with self.store.connection() as db:
            return db.execute(
                "SELECT members,status,revision FROM combat_groups "
                "WHERE map_id=%s AND instance_id=%s AND group_id=%s",
                key,
            ).fetchone()

    def test_public_mixed_group_projects_consistently_without_deleting_legacy_members(
        self,
    ):
        members = self.summon_only_mixed_members()
        key = (1134, 0, 770)
        expected = tuple(
            member for member in members if member["ref"] not in (5403, 5404)
        )
        self.insert_legacy_group(key, members)

        visible = self.groups.available(1134, 0)
        row = next(item for item in visible if item["key"] == key)
        self.assertEqual(row["members"], expected)

        # Seed reconciliation compares the public projection without deleting
        # the still-durable summon-only members from this legacy roster.
        self.assertEqual(self.groups.register_seed(1134, 0, 770, members), key)
        self.assertEqual(self.persisted_members(key)["members"], members)

        moved = [dict(member, x=member["x"] + 1) for member in expected]
        self.assertTrue(self.groups.move_members(key, expected, moved))
        raw_after_move = self.persisted_members(key)["members"]
        self.assertEqual(
            [member for member in raw_after_move if member["ref"] in (5403, 5404)],
            [member for member in members if member["ref"] in (5403, 5404)],
        )
        self.assertEqual(
            [member for member in raw_after_move if member["ref"] not in (5403, 5404)],
            moved,
        )
        self.assertFalse(self.groups.move_members(key, expected, moved))
        moved_raw = [
            (
                member
                if member["ref"] in (5403, 5404)
                else next(updated for updated in moved if updated["id"] == member["id"])
            )
            for member in members
        ]

        lease, claimed = self.groups.claim(key, "summon-only-public", self.fight_id)
        self.assertEqual(claimed, tuple(moved))
        raw = self.persisted_members(key)
        self.assertEqual(raw["members"], moved_raw)
        self.assertEqual(raw["status"], "fighting")

        released = self.groups.release_session("summon-only-public")
        released_row = next(item for item in released if item["key"] == key)
        self.assertEqual(released_row["members"], tuple(moved))
        self.assertEqual(self.persisted_members(key)["members"], moved_raw)

        next_lease, next_members = self.groups.claim(
            key, "summon-only-defeat", self.fight_id
        )
        self.assertEqual(next_members, tuple(moved))
        self.assertTrue(self.groups.finish(next_lease, defeated=True))
        self.assertEqual(self.groups.respawn(key), tuple(moved))
        raw = self.persisted_members(key)
        self.assertEqual(raw["members"], moved_raw)
        self.assertEqual(raw["status"], "available")

    def test_private_group_preserves_summon_only_members_and_all_blocked_claim_is_read_only(
        self,
    ):
        private = self.summon_only_mixed_members(instance_id=37, id_start=9100)
        private_key = (1134, 37, 771)
        self.insert_legacy_group(private_key, private)
        visible = self.groups.available(1134, 37)
        self.assertEqual(visible, [dict(key=private_key, members=tuple(private))])
        self.assertEqual(self.groups.register(1134, 37, 771, private), private_key)
        lease, claimed = self.groups.claim(
            private_key, "private-encounter", self.fight_id
        )
        self.assertEqual(claimed, tuple(private))
        self.assertEqual(
            self.groups.release_session("private-encounter")[0]["members"],
            tuple(private),
        )
        self.assertEqual(self.persisted_members(private_key)["members"], private)

        blocked = [
            member
            for member in self.summon_only_mixed_members(id_start=9300)
            if member["ref"] in (5403, 5404)
        ]
        defeated_blocked = [
            member
            for member in self.summon_only_mixed_members(id_start=9400)
            if member["ref"] in (5403, 5404)
        ]
        available_key = (1134, 0, 772)
        defeated_key = (1134, 0, 773)
        self.insert_legacy_group(available_key, blocked)
        self.insert_legacy_group(defeated_key, defeated_blocked, status="defeated")

        self.assertNotIn(
            available_key, [row["key"] for row in self.groups.available(1134, 0)]
        )
        before = self.persisted_members(available_key)
        with self.assertRaisesRegex(ValueError, "no eligible ordinary monsters"):
            self.groups.claim(available_key, "blocked", self.fight_id)
        after = self.persisted_members(available_key)
        self.assertEqual(
            (after["status"], after["revision"]), (before["status"], before["revision"])
        )

        before_respawn = self.persisted_members(defeated_key)
        with self.assertRaisesRegex(ValueError, "no eligible ordinary monsters"):
            self.groups.respawn(defeated_key)
        after_respawn = self.persisted_members(defeated_key)
        self.assertEqual(
            (after_respawn["status"], after_respawn["revision"]),
            (before_respawn["status"], before_respawn["revision"]),
        )

    def test_register_transaction_requires_caller_transaction(self):
        # Bypass Store.connection's intentional transaction wrapper to model
        # a caller that forgot to open the transaction this helper borrows.
        with self.store.database.pool.connection() as db:
            self.assertEqual(db.info.transaction_status, TransactionStatus.IDLE)
            with self.assertRaisesRegex(ValueError, "active transaction"):
                self.groups.register_transaction(
                    db,
                    1134,
                    0,
                    601,
                    [owned_instance(5525, 1, -601, map_id=1134, x=0, y=0, z=0)],
                )
            self.assertEqual(db.info.transaction_status, TransactionStatus.IDLE)
        self.assertFalse(
            any(row["key"] == (1134, 0, 601) for row in self.groups.snapshot())
        )

    def test_register_transaction_leaves_commit_and_rollback_to_caller(self):
        members = [owned_instance(5525, 1, -602, map_id=1134, x=2, y=3, z=0)]
        key = (1134, 0, 602)
        with self.assertRaisesRegex(RuntimeError, "caller rollback"):
            with self.store.connection() as db, db.transaction():
                self.assertEqual(
                    self.groups.register_transaction(db, *key, members), key
                )
                self.assertEqual(db.info.transaction_status, TransactionStatus.INTRANS)
                # The caller can still see its write in the same transaction.
                self.assertIsNotNone(
                    db.execute(
                        "SELECT 1 FROM combat_groups WHERE map_id=%s AND instance_id=%s AND group_id=%s",
                        key,
                    ).fetchone()
                )
                raise RuntimeError("caller rollback")
        self.assertFalse(any(row["key"] == key for row in self.groups.snapshot()))

        committed_key = (1134, 0, 603)
        committed_members = [owned_instance(5525, 1, -603, map_id=1134, x=4, y=5, z=0)]
        with self.store.connection() as db, db.transaction():
            self.assertEqual(
                self.groups.register_transaction(db, *committed_key, committed_members),
                committed_key,
            )
            self.assertEqual(db.info.transaction_status, TransactionStatus.INTRANS)
        self.assertTrue(
            any(row["key"] == committed_key for row in self.groups.snapshot())
        )

    def test_register_transaction_member_conflict_rolls_back_group_with_caller(self):
        # Member -200 is already owned by group 501. The attempted parent row
        # must not survive the member-identity conflict.
        key = (1134, 0, 604)
        duplicate_member = [owned_instance(5525, 1, -200, map_id=1134, x=8, y=8, z=0)]
        with self.assertRaisesRegex(ValueError, "identity already exists"):
            with self.store.connection() as db, db.transaction():
                self.groups.register_transaction(db, *key, duplicate_member)
        with self.store.connection() as db:
            parent = db.execute(
                "SELECT 1 FROM combat_groups WHERE map_id=%s AND instance_id=%s AND group_id=%s",
                key,
            ).fetchone()
            child = db.execute(
                "SELECT 1 FROM combat_group_members WHERE map_id=1134 AND instance_id=0 AND monster_id=-200 AND group_id=604"
            ).fetchone()
        self.assertIsNone(parent)
        self.assertIsNone(child)

    def test_register_transaction_idempotence_does_not_commit_caller(self):
        key = (1134, 0, 605)
        members = [owned_instance(5525, 1, -605, map_id=1134, x=1, y=2, z=0)]
        with self.store.connection() as db, db.transaction():
            self.assertEqual(self.groups.register_transaction(db, *key, members), key)
        with self.store.connection() as db, db.transaction():
            self.assertEqual(self.groups.register_transaction(db, *key, members), key)
            self.assertEqual(db.info.transaction_status, TransactionStatus.INTRANS)
            self.assertEqual(self.groups.register_transaction(db, *key, members), key)
            self.assertEqual(db.info.transaction_status, TransactionStatus.INTRANS)

    def test_defeated_survives_restart_without_implicit_respawn(self):
        now = [100.0]
        self.groups.clock = lambda: now[0]
        lease, _ = self.groups.claim(self.key, "alpha", self.fight_id)
        self.assertTrue(self.groups.finish(lease, defeated=True))
        now[0] += 86400
        after = PersistentGroups(self.store, recover=True)
        self.assertEqual(after.register(1134, 0, 501, self.members), self.key)
        self.assertEqual(after.available(1134, 0), [])
        with self.store.connection() as db:
            status = db.execute(
                "SELECT status FROM combat_groups WHERE map_id=1134 AND instance_id=0 AND group_id=501"
            ).fetchone()["status"]
        self.assertEqual("defeated", status)
        with self.assertRaisesRegex(ValueError, "unavailable"):
            after.claim(self.key, "late-reclaim", self.fight_id)

    def test_restart_aborts_reserved_and_invalidates_old_lease(self):
        old, _ = self.groups.claim(self.key, "alpha", self.fight_id)
        self.assertEqual(PersistentGroups(self.store).available(1134, 0), [])
        after = PersistentGroups(self.store, recover=True)
        self.assertEqual(len(after.available(1134, 0)), 1)
        new, _ = after.claim(self.key, "alpha", self.fight_id)
        self.assertFalse(after.finish(old, defeated=True))
        self.assertTrue(after.finish(new, defeated=False))

    def test_postgres_serializes_distinct_registry_workers(self):
        second = PersistentGroups(self.store)

        def reserve(pair):
            registry, generation = pair
            try:
                return registry.claim(self.key, generation, self.fight_id)[0]
            except ValueError:
                return None

        with ThreadPoolExecutor(2) as pool:
            claims = list(pool.map(reserve, [(self.groups, "a"), (second, "b")]))
        self.assertEqual(sum(c is not None for c in claims), 1)
        winner = next(c for c in claims if c)
        self.assertEqual(second.release_session("unrelated"), [])
        self.assertEqual(len(second.release_session(winner[1])), 1)
        self.assertFalse(self.groups.finish(winner, defeated=True))

    def test_wander_snapshot_keeps_fighting_and_mixed_rosters_until_defeat(self):
        mixed = (1134, 0, 770)
        self.insert_legacy_group(mixed, self.summon_only_mixed_members())
        self.insert_legacy_group(
            (1134, 1, 771), self.summon_only_mixed_members(instance_id=1, id_start=9100)
        )
        lease, _ = self.groups.claim(self.key, "wander-test", self.fight_id)
        rows = {row["key"]: row for row in self.groups.wander_snapshot(1134, 0)}
        self.assertEqual(set(rows), {mixed, self.key})
        self.assertEqual(rows[self.key]["status"], "fighting")
        self.assertEqual([m["ref"] for m in rows[mixed]["members"]], [5373, 5373, 5374])
        self.assertTrue(self.groups.finish(lease, defeated=True))
        self.assertEqual(self.groups.wander_snapshot(1134, 0), [rows[mixed]])
        self.assertEqual(self.persisted_members(self.key)["status"], "defeated")

    def test_scoped_snapshot_includes_fighting_groups_only_for_requested_location(self):
        other_instance = (1134, 1, 502)
        other_map = (1200, 0, 503)
        self.groups.register(
            *other_instance,
            [
                owned_instance(
                    5525,
                    1,
                    -201,
                    map_id=1134,
                    x=1,
                    y=1,
                    z=0,
                    instance_id=other_instance[1],
                )
            ],
        )
        self.groups.register(
            *other_map,
            [owned_instance(5525, 1, -202, map_id=1200, x=1, y=1, z=0)],
        )
        self.groups.claim(self.key, "snapshot-fight", self.fight_id)

        scoped = self.groups.snapshot(1134, 0)
        self.assertEqual([row["key"] for row in scoped], [self.key])
        self.assertEqual(scoped[0]["status"], "fighting")
        self.assertEqual(
            {row["key"] for row in self.groups.snapshot()},
            {
                self.key,
                other_instance,
                other_map,
            },
        )
        self.assertEqual(
            {row["status"] for row in self.groups.snapshot() if row["key"] == self.key},
            {"fighting"},
        )
        for args in ((1134, None), (None, 0)):
            with self.subTest(args=args), self.assertRaisesRegex(
                ValueError, "map and instance together"
            ):
                self.groups.snapshot(*args)

    def test_failed_claim_and_prepared_birth_never_revive_defeated_group(self):
        adult = owned_instance(
            4, REFERENCES[4]["min_level"], -203, map_id=1134, x=0, y=0, z=0
        )
        adult_key = self.groups.register(1134, 0, 502, [adult])
        lease, _ = self.groups.claim(adult_key, "alpha", self.fight_id)
        self.groups.finish(lease, defeated=True)
        with self.assertRaisesRegex(ValueError, "unavailable"):
            self.groups.claim(adult_key, "post-defeat", self.fight_id)
        with self.store.connection() as db:
            db.execute(
                "INSERT INTO monster_reproduction_timers"
                "(map_id,instance_id,monster_id,reference,remaining_ms,due,cycle) "
                "VALUES(1134,0,-203,4,0,true,1)"
            )
        # Rust lifecycle observation/attachment of defeated groups is covered
        # by lifecycle_contract.rs; World independently refuses this due ticket.
        self.assertIsNone(
            monster_reproduction.attempt(
                self.store,
                dict(
                    map_id=1134,
                    instance_id=0,
                    group_id=502,
                    monster_id=-203,
                    reference=4,
                    cycle=1,
                ),
                present=True,
                indexed=None,
                draw=0.0,
                group_draw=0.0,
                prepared={"expected_members": [adult]},
            )
        )
        with self.store.connection() as db:
            row = db.execute(
                "SELECT status FROM combat_groups WHERE map_id=1134 AND instance_id=0 AND group_id=502"
            ).fetchone()
            receipts = db.execute(
                "SELECT count(*) AS count FROM monster_reproduction_receipts "
                "WHERE map_id=1134 AND instance_id=0 AND monster_id=-203"
            ).fetchone()["count"]
        self.assertEqual("defeated", row["status"])
        self.assertEqual(0, receipts)
