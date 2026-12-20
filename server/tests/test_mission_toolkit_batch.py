"""Mission profile batching and immutable version selection without a live server."""

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from test_mission_toolkit_core import objective, profile, quest, state
from wakfu_server.achievements import mission_toolkit as toolkit

EVENT = dict(kind="character_ready", reference=0, quantity=1)


def publication(number, *, version=1, minimum=1):
    identity = f"publication-{number:04}"
    document = dict(
        profile(
            activations=[
                dict(
                    id=f"activation-{number}",
                    event=dict(kind="character_ready", reference=0),
                    quest_id=number,
                    minimum_level=minimum,
                    admission_evidence="Reviewed synthetic test threshold.",
                )
            ]
        ),
        id=identity,
    )
    return dict(
        profile_id=identity,
        version=version,
        native_revision="revision",
        sha256=toolkit.sha256(toolkit._canonical(document).encode()).hexdigest(),
        document=document,
    )


class Publications:
    def __init__(self, rows):
        self.info = SimpleNamespace(dbname="local")
        self.active = rows
        self.requested = []
        self.barrier = None
        self.omit = None

    def execute(self, sql, args):
        if "mission_toolkit_event_index" in sql:
            self.requested.append("active")
            rows = [
                dict(row, document=row["document"] if len(self.active) == 1 else None)
                for row in self.active
            ]
        elif "mission_toolkit_profiles" in sql:
            ids = set(zip(*args))
            self.requested.append(("documents", len(ids)))
            rows = [
                row
                for row in reversed(self.active)
                if (row["profile_id"], row["version"]) in ids
            ]
        elif "native_quest_metadata_definitions" in sql:
            if self.barrier is not None:
                self.barrier.wait(timeout=2)
            self.requested.append(("native", len(args[1])))
            rows = [
                dict(definition_id=i, data={"native": quest(i, [objective(1000 + i)])})
                for i in reversed(args[1])
                if i != self.omit
            ]
        else:
            raise AssertionError(sql)
        return SimpleNamespace(fetchall=lambda: rows)


def select(db, *, level=10, excluded=()):
    return toolkit._event_profiles(
        db, EVENT, dict(id=7, map_id=527, level=level), excluded
    )


class MissionProfileBatchTests(TestCase):
    def setUp(self):
        cache = patch.object(toolkit, "_CACHE", OrderedDict())
        self.cache = cache.start()
        self.addCleanup(cache.stop)

    def test_large_fanout_keeps_order_and_rechecks_each_character(self):
        rows = [publication(i, minimum=20 if i % 2 else 1) for i in range(1, 156)]
        db = Publications(rows)
        first = select(db)
        self.assertEqual(db.requested, ["active", ("documents", 155), ("native", 155)])
        self.assertEqual(
            [p["id"] for p, _ in first], [r["profile_id"] for r in rows[1::2]]
        )
        db.requested.clear()
        selected = select(db, level=20, excluded=(rows[0]["profile_id"],))
        self.assertEqual(db.requested, ["active"])
        self.assertEqual(
            [p["id"] for p, _ in selected], [r["profile_id"] for r in rows[1:]]
        )
        for number, (declaration, native) in enumerate(selected, 2):
            self.assertEqual(list(native), [number])
        planned = toolkit.planner.plan(
            state(),
            selected[0][1],
            selected[0][0],
            EVENT,
            character=dict(id=7, map_id=527, level=20),
            store=object(),
            now_ms=1,
        )
        self.assertEqual(planned[0]["running"], [2])
        self.assertEqual(planned[1:], ([], [], []))

    def test_changed_version_rollback_digest_revision_and_database(self):
        old = publication(1)
        db = Publications([old, publication(2)])
        self.assertEqual(len(select(db)), 2)
        db.active[0] = publication(1, version=2, minimum=20)
        self.assertEqual(len(select(db)), 1)
        self.assertEqual(db.requested[-2:], [("documents", 1), ("native", 1)])
        db.active[0] = old
        self.assertEqual(len(select(db)), 2)
        self.assertEqual(db.requested[-1], "active")
        db.active = [publication(1, minimum=30)]
        self.assertEqual(select(db), [])
        self.assertEqual(db.requested[-2:], ["active", ("native", 1)])
        db.active[0]["native_revision"] = "next"
        self.assertEqual(len(select(db, level=30)), 1)
        self.assertEqual(db.requested[-1], ("native", 1))
        db.info.dbname = "isolated"
        self.assertEqual(select(db), [])
        self.assertEqual(db.requested[-1], ("native", 1))
        db.active.clear()
        self.assertEqual(select(db), [])

    def test_missing_native_fails_closed_and_eviction_is_bounded(self):
        db = Publications([publication(i) for i in range(1, 5)])
        db.omit = 4
        with self.assertRaisesRegex(ValueError, "missing native"):
            select(db)
        self.assertFalse(self.cache)
        db.omit = None
        with patch.object(toolkit, "_CACHE_LIMIT", 2):
            self.assertEqual(len(select(db)), 4)
            self.assertEqual(len(self.cache), 2)
            self.assertEqual(len(select(db)), 4)
            self.assertEqual(db.requested[-2:], [("documents", 2), ("native", 2)])
            self.assertEqual(len(self.cache), 2)

    def test_two_cold_readers_publish_consistent_results_without_locking_sql(self):
        barrier = Barrier(2)

        def read():
            db = Publications([publication(1), publication(2)])
            db.barrier = barrier
            return select(db)

        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(read) for _ in range(2)]
            self.assertEqual(jobs[0].result(), jobs[1].result())
        self.assertEqual(len(self.cache), 2)
