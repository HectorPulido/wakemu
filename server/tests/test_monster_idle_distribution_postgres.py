"""Durable empty-map plans change positions once and cancel on reoccupation."""

from unittest.mock import patch
import threading

from postgres_case import PostgresCase
from psycopg.types.json import Jsonb
from wakfu_server import monster_idle_distribution_store as idle
from wakfu_server.combat_group_store import PersistentGroups
from wakfu_server.monsters import REFERENCES, owned_instance
from test_ecology_mobs_apply import FakeHarvests
from wakfu_server import ecology_mobs
from wakfu_server.world import World


def grid(size):
    """Explicit native-geometry fixture; no ecology placement implementation."""
    cells = [(x, y, 0) for x in range(size) for y in range(size)]
    return dict(cells=cells, edges=[])


class IdleDistributionPostgresTests(PostgresCase):
    @staticmethod
    def synthetic_native_surfaces(*, flags=None):
        """All-ordinary published Sn stand-in for the synthetic map 999999."""
        from wakfu_server.combat_sn_path import NativeSnColumns
        import wakfu_server.combat_ground_support as ground

        flags = flags or {}
        source_hash = "cd" * 32
        chunks = []
        for origin_x in range(0, 72, 18):
            for origin_y in range(0, 72, 18):
                columns = [
                    [
                        x,
                        y,
                        [[0, 0, 0, flags.get((x, y), 0), 0, False]],
                    ]
                    for x in range(origin_x, origin_x + 18)
                    for y in range(origin_y, origin_y + 18)
                ]
                chunks.append(
                    {
                        "x": origin_x,
                        "y": origin_y,
                        "width": 18,
                        "height": 18,
                        "columns": columns,
                    }
                )
        columns = NativeSnColumns(
            {
                "schema": "native-Sn-Vy-columns-v1",
                "map_id": 999999,
                "source_sha256": source_hash,
                "chunks": chunks,
            },
            map_id=999999,
            source_sha256=source_hash,
        )
        return (
            patch.object(NativeSnColumns, "from_published", return_value=columns),
            patch.object(ground, "supported", return_value=True),
        )

    def frozen_fixture(self, *, epoch, scope, generation, chunks):
        """Install an explicit Rust proposal contract, without running a planner.

        Chunk membership is supplied by each fixture. Rust freeze/replanning
        behavior is covered by idle_planner_contract.rs against its real owner.
        """
        with self.store.connection() as db:
            run = db.execute(
                "INSERT INTO monster_idle_distribution_runs "
                "(world_epoch,map_id,instance_id,empty_generation,status) "
                "VALUES(%s,%s,%s,%s,'pending') RETURNING id",
                (epoch, *scope, generation),
            ).fetchone()["id"]
            ordinal = 0
            for chunk_index, moves in enumerate(chunks):
                for move in moves:
                    db.execute(
                        "INSERT INTO monster_idle_distribution_moves "
                        "(run_id,ordinal,chunk_index,group_id,expected_members,moved_members) "
                        "VALUES(%s,%s,%s,%s,%s,%s)",
                        (
                            run,
                            ordinal,
                            chunk_index,
                            move["group_id"],
                            Jsonb(move["expected_members"]),
                            Jsonb(move["moved_members"]),
                        ),
                    )
                    ordinal += 1
        return run, [
            dict(
                kind="idle_distribution",
                world_epoch=epoch,
                scope=list(scope),
                empty_generation=generation,
                run_id=run,
                chunk_index=index,
            )
            for index in range(len(chunks))
        ]

    def assert_no_pending(self, run):
        with self.store.connection() as db:
            pending = db.execute(
                "SELECT count(*) AS n FROM monster_idle_distribution_moves "
                "WHERE run_id=%s AND status='pending'",
                (run,),
            ).fetchone()["n"]
        self.assertEqual(pending, 0)

    def test_independent_chunks_commit_in_reverse_order_once_without_changing_owned_data(
        self,
    ):
        scope = (999999, 0)
        groups = PersistentGroups(self.store)
        moves = []
        for index in range(9):
            member = owned_instance(
                4,
                REFERENCES[4]["min_level"],
                -9000 - index,
                map_id=scope[0],
                x=index,
                y=0,
                z=0,
            )
            groups.register(*scope, 9000 + index, [member])
            moves.append(
                dict(
                    group_id=9000 + index,
                    expected_members=[member],
                    moved_members=[dict(member, x=index + 10, y=10)],
                )
            )
        run, proposals = self.frozen_fixture(
            epoch="reverse",
            scope=scope,
            generation=1,
            chunks=[moves[:8], moves[8:]],
        )
        self.assertEqual([p["chunk_index"] for p in proposals], [0, 1])
        self.assertEqual(
            [len(idle.read_chunk(self.store, p)) for p in proposals], [8, 1]
        )
        native_columns_patch, ground_patch = self.synthetic_native_surfaces()
        with (
            patch("wakfu_server.combat_terrain.map_geometry", return_value=grid(32)),
            native_columns_patch,
            ground_patch,
        ):
            prepared = [idle.validate_chunk(self.store, p) for p in proposals]
        for proposal, chunk in reversed(list(zip(proposals, prepared))):
            outcomes = idle.commit(
                self.store, groups, proposal, episode_current=True, prepared=chunk
            )
            self.assertTrue(outcomes)
            self.assertTrue(all(row["status"] == "applied" for row in outcomes))
            self.assertEqual(
                idle.commit(
                    self.store, groups, proposal, episode_current=True, prepared=chunk
                ),
                [],
            )
        self.assert_no_pending(run)
        with self.store.connection() as db:
            rows = db.execute(
                "SELECT group_id,members,revision FROM combat_groups "
                "WHERE map_id=%s AND instance_id=%s ORDER BY group_id",
                scope,
            ).fetchall()
            membership = db.execute(
                "SELECT monster_id,group_id FROM combat_group_members "
                "WHERE map_id=%s AND instance_id=%s",
                scope,
            ).fetchall()
        self.assertEqual(len(rows), 9)
        self.assertEqual(
            {(row["monster_id"], row["group_id"]) for row in membership},
            {(move["expected_members"][0]["id"], move["group_id"]) for move in moves},
        )
        for row, move in zip(rows, moves):
            self.assertEqual(row["members"], move["moved_members"])
            self.assertEqual(row["revision"], 1)
            self.assertEqual(
                {
                    k: v
                    for k, v in row["members"][0].items()
                    if k not in ("x", "y", "z")
                },
                {
                    k: v
                    for k, v in move["expected_members"][0].items()
                    if k not in ("x", "y", "z")
                },
            )

    def test_world_apply_cancels_a_join_race_and_applies_the_next_empty_episode_once(
        self,
    ):
        scope = (999999, 0)
        groups = PersistentGroups(self.store)
        member = owned_instance(
            4, REFERENCES[4]["min_level"], -8300, map_id=scope[0], x=0, y=0, z=0
        )
        groups.register(*scope, 8300, [member])
        world = World(lambda _: (0, b""), lambda _: (0, b""), lambda *_: None)
        player = dict(
            id=1,
            account_id=1,
            map_id=scope[0],
            instance_id=0,
            x=0,
            y=0,
            z=0,
            direction=0,
        )
        world.join("first", object(), player)
        world.leave(1, "first")
        generation = world.empty_scope_generation(*scope)
        moved = [dict(member, x=10, y=10)]
        moves = [dict(group_id=8300, expected_members=[member], moved_members=moved)]
        _, proposals = self.frozen_fixture(
            epoch="race",
            scope=scope,
            generation=generation,
            chunks=[moves],
        )
        proposal = proposals[0]
        prepared = threading.Event()
        continue_commit = threading.Event()
        outcomes, errors = [], []
        original_validate = idle.validate_chunk

        def pause_after_validation(store, proposal):
            result = original_validate(store, proposal)
            prepared.set()
            if not continue_commit.wait(3):
                raise AssertionError(
                    "Join race did not release prepared idle distribution"
                )
            return result

        def apply():
            try:
                outcomes.append(
                    ecology_mobs.apply(
                        self.store,
                        groups,
                        FakeHarvests(),
                        world,
                        proposal,
                        world_epoch="race",
                    )
                )
            except BaseException as error:
                errors.append(error)

        native_columns_patch, ground_patch = self.synthetic_native_surfaces()
        with (
            patch("wakfu_server.combat_terrain.map_geometry", return_value=grid(32)),
            native_columns_patch,
            ground_patch,
            patch.object(idle, "validate_chunk", side_effect=pause_after_validation),
        ):
            worker = threading.Thread(target=apply, daemon=True)
            worker.start()
            try:
                self.assertTrue(prepared.wait(3))
                world.join("returned", object(), player)
            finally:
                continue_commit.set()
                worker.join(timeout=3)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(outcomes[0]["status"], "stale")
        with self.store.connection() as db:
            row = db.execute(
                "SELECT members,revision FROM combat_groups WHERE map_id=%s "
                "AND instance_id=%s AND group_id=8300",
                scope,
            ).fetchone()
        self.assertEqual(row["members"], [member])
        self.assertEqual(row["revision"], 0)

        world.leave(1, "returned")
        next_generation = world.empty_scope_generation(*scope)
        self.assertNotEqual(generation, next_generation)
        _, proposals = self.frozen_fixture(
            epoch="race",
            scope=scope,
            generation=next_generation,
            chunks=[moves],
        )
        proposal = proposals[0]
        native_columns_patch, ground_patch = self.synthetic_native_surfaces()
        with (
            patch("wakfu_server.combat_terrain.map_geometry", return_value=grid(32)),
            native_columns_patch,
            ground_patch,
        ):
            applied = ecology_mobs.apply(
                self.store, groups, FakeHarvests(), world, proposal, world_epoch="race"
            )
            replay = ecology_mobs.apply(
                self.store, groups, FakeHarvests(), world, proposal, world_epoch="race"
            )
        self.assertEqual(applied["status"], "applied")
        self.assertEqual(applied["applied_groups"], 1)
        self.assertEqual(replay["status"], "duplicate")
        with self.store.connection() as db:
            row = db.execute(
                "SELECT members,revision FROM combat_groups WHERE map_id=%s "
                "AND instance_id=%s AND group_id=8300",
                scope,
            ).fetchone()
        self.assertEqual(row["members"], moved)
        self.assertEqual(row["revision"], 1)

    def test_frozen_episode_cas_preserves_owned_rosters_and_cancels_after_reentry(self):
        scope = (999999, 0)
        groups = PersistentGroups(self.store)
        members = [
            owned_instance(
                4,
                REFERENCES[4]["min_level"],
                -8100 - index,
                map_id=scope[0],
                x=index,
                y=0,
                z=0,
            )
            for index in range(8)
        ]
        second = [
            owned_instance(
                4, REFERENCES[4]["min_level"], -8200, map_id=scope[0], x=-10, y=0, z=0
            )
        ]
        groups.register(*scope, 8100, members)
        groups.register(*scope, 8200, second)
        # Existing durable health is independent of a newly constructed native
        # actor's full-health descriptor. Distribution must retain this state.
        for index, member in enumerate(members):
            member["hp"] = max(1, member["max_hp"] - index - 1)
        with self.store.connection() as db:
            db.execute(
                "UPDATE combat_groups SET members=%s WHERE map_id=%s "
                "AND instance_id=%s AND group_id=8100",
                (Jsonb(members), *scope),
            )
        moved = [
            dict(member, x=30 + index, y=10) for index, member in enumerate(members)
        ]
        moves = [
            dict(group_id=8100, expected_members=members, moved_members=moved),
            dict(
                group_id=8200,
                expected_members=second,
                moved_members=[dict(second[0], x=40, y=10)],
            ),
        ]
        run, proposals = self.frozen_fixture(
            epoch="idle-test",
            scope=scope,
            generation=1,
            chunks=[moves],
        )
        proposal = proposals[0]
        self.assertEqual(
            idle.read_chunk(self.store, proposal)[0]["moved_members"], moved
        )
        stale = [dict(second[0], x=-11)]
        self.assertTrue(groups.move_members((*scope, 8200), second, stale))
        with self.store.connection() as db:
            membership_before = db.execute(
                "SELECT monster_id,group_id FROM combat_group_members "
                "WHERE map_id=%s AND instance_id=%s ORDER BY monster_id",
                scope,
            ).fetchall()
        native_columns_patch, ground_patch = self.synthetic_native_surfaces()
        with (
            patch("wakfu_server.combat_terrain.map_geometry", return_value=grid(64)),
            native_columns_patch,
            ground_patch,
        ):
            prepared = idle.validate_chunk(self.store, proposal)
        outcomes = idle.commit(
            self.store, groups, proposal, episode_current=True, prepared=prepared
        )
        self.assertEqual(
            outcomes,
            [
                dict(group_id=8100, status="applied"),
                dict(group_id=8200, status="skipped"),
            ],
        )
        self.assertEqual(
            idle.commit(
                self.store, groups, proposal, episode_current=True, prepared=prepared
            ),
            [],
        )
        self.assert_no_pending(run)
        with self.store.connection() as db:
            rows = db.execute(
                "SELECT group_id,members,revision FROM combat_groups "
                "WHERE map_id=%s AND instance_id=%s ORDER BY group_id",
                scope,
            ).fetchall()
            membership_after = db.execute(
                "SELECT monster_id,group_id FROM combat_group_members "
                "WHERE map_id=%s AND instance_id=%s ORDER BY monster_id",
                scope,
            ).fetchall()
        self.assertEqual(rows[0]["members"], moved)
        self.assertEqual(rows[0]["revision"], 1)
        self.assertEqual(rows[1]["members"], stale)
        self.assertEqual(membership_before, membership_after)
        for before, after in zip(members, rows[0]["members"]):
            self.assertEqual(
                {k: v for k, v in before.items() if k not in ("x", "y", "z")},
                {k: v for k, v in after.items() if k not in ("x", "y", "z")},
            )

        next_moves = [
            dict(
                group_id=8100,
                expected_members=moved,
                moved_members=[dict(m, y=20) for m in moved],
            )
        ]
        next_run, next_proposals = self.frozen_fixture(
            epoch="idle-test",
            scope=scope,
            generation=2,
            chunks=[next_moves],
        )
        self.assertNotEqual(run, next_run)
        next_proposal = next_proposals[0]
        native_columns_patch, ground_patch = self.synthetic_native_surfaces()
        with (
            patch("wakfu_server.combat_terrain.map_geometry", return_value=grid(64)),
            native_columns_patch,
            ground_patch,
        ):
            prepared = idle.validate_chunk(self.store, next_proposal)
        self.assertEqual(
            idle.commit(
                self.store,
                groups,
                next_proposal,
                episode_current=False,
                prepared=prepared,
            ),
            [],
        )
        self.assert_no_pending(next_run)
        with self.store.connection() as db:
            self.assertEqual(
                db.execute(
                    "SELECT status FROM monster_idle_distribution_runs WHERE id=%s",
                    (next_run,),
                ).fetchone()["status"],
                "cancelled",
            )
            durable = db.execute(
                "SELECT members,revision FROM combat_groups WHERE map_id=%s "
                "AND instance_id=%s AND group_id=8100",
                scope,
            ).fetchone()
        self.assertEqual(durable["members"], moved)
        self.assertEqual(durable["revision"], 1)

    def test_native_mob_sterile_destination_is_skipped_and_legal_recovery_applies(self):
        """Idle point moves honor native NPC terrain while permitting recovery."""
        from wakfu_server.combat_sn_path import NativeSnColumns
        import wakfu_server.combat_ground_support as ground

        scope = (999999, 0)
        groups = PersistentGroups(self.store)
        sources = [(1, 1), (4, 1), (7, 1)]
        destinations = [(1, 5), (4, 5), (7, 5)]
        members = []
        moves = []
        for index, (source, destination) in enumerate(zip(sources, destinations)):
            member = owned_instance(
                4,
                REFERENCES[4]["min_level"],
                -9400 - index,
                map_id=scope[0],
                x=source[0],
                y=source[1],
                z=0,
            )
            group_id = 9400 + index
            groups.register(*scope, group_id, [member])
            members.append(member)
            moves.append(
                dict(
                    group_id=group_id,
                    expected_members=[member],
                    moved_members=[dict(member, x=destination[0], y=destination[1])],
                )
            )

        run, proposals = self.frozen_fixture(
            epoch="native-sterile",
            scope=scope,
            generation=1,
            chunks=[moves],
        )
        proposal = proposals[0]
        rows = []
        for x in range(18):
            for y in range(18):
                flags = 519 if (x, y) in {destinations[0], sources[2]} else 0
                rows.append([x, y, [[0, 0, 0, flags, 0, False]]])
        source_hash = "ab" * 32
        columns = NativeSnColumns(
            {
                "schema": "native-Sn-Vy-columns-v1",
                "map_id": scope[0],
                "source_sha256": source_hash,
                "chunks": [
                    {"x": 0, "y": 0, "width": 18, "height": 18, "columns": rows}
                ],
            },
            map_id=scope[0],
            source_sha256=source_hash,
        )
        with (
            patch("wakfu_server.combat_terrain.map_geometry", return_value=grid(18)),
            patch.object(NativeSnColumns, "from_published", return_value=columns),
            patch.object(ground, "supported", return_value=True),
        ):
            prepared = idle.validate_chunk(self.store, proposal)
            outcomes = idle.commit(
                self.store, groups, proposal, episode_current=True, prepared=prepared
            )

        self.assertEqual(prepared["ineligible"], {moves[0]["group_id"]})
        self.assertEqual(
            outcomes,
            [
                dict(group_id=9400, status="skipped"),
                dict(group_id=9401, status="applied"),
                dict(group_id=9402, status="applied"),
            ],
        )
        self.assert_no_pending(run)
        with self.store.connection() as db:
            run_status = db.execute(
                "SELECT status FROM monster_idle_distribution_runs WHERE id=%s",
                (run,),
            ).fetchone()["status"]
            rows = db.execute(
                "SELECT m.group_id,m.status,m.reason,g.members,g.revision "
                "FROM monster_idle_distribution_moves m JOIN combat_groups g "
                "ON g.map_id=%s AND g.instance_id=0 AND g.group_id=m.group_id "
                "WHERE m.run_id=%s ORDER BY m.ordinal",
                (scope[0], run),
            ).fetchall()
        self.assertEqual(run_status, "completed")
        self.assertEqual(rows[0]["status"], "skipped")
        self.assertEqual(rows[0]["reason"], "native_npc_destination_ineligible")
        self.assertEqual(rows[0]["members"], [members[0]])
        self.assertEqual(rows[0]["revision"], 0)
        self.assertEqual(rows[1]["members"], moves[1]["moved_members"])
        self.assertEqual(rows[1]["revision"], 1)
        self.assertEqual(rows[2]["members"], moves[2]["moved_members"])
        self.assertEqual(rows[2]["revision"], 1)
