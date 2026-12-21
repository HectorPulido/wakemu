import sys
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wakfu_server.wakia_bridge import placement_records as records


class PlacementRecordTests(unittest.TestCase):
    def test_opening_detaches_only_bounded_start_groups_and_areas_until_expiry(self):
        def group(ref, event):
            return dict(
                invocation=dict(reference=ref),
                native_subscription_masks=[
                    None,
                    None,
                    None,
                    None,
                    None,
                    [event],
                    None,
                ],
            )

        groups = {0: group(123, 1002)}
        areas = {}
        fight = SimpleNamespace(
            phase="active",
            turn_id=1,
            native_owned_group_effects=groups,
            native_effect_areas=areas,
        )
        with patch.object(
            records._WORK, "submit", return_value="submitted"
        ) as submit, patch.object(records, "monotonic", return_value=10.0):
            records.schedule_opening(fight)
            groups.update({i: group(500 + i, 1001) for i in range(1, 28)})
            groups[-1] = group(501, 1001)
            areas.update({i: dict(reference=900 + i) for i in range(10)})
            fight.turn_id = 2
            records.schedule_opening(fight)
            fight.turn_id, fight.phase = 1, "placement"
            records.schedule_opening(fight)
            submit.assert_not_called()
            fight.phase = "active"
            self.assertEqual(records.schedule_opening(fight), "submitted")
            key, job = submit.call_args.args

        groups[1]["invocation"]["reference"] = 123
        groups[1]["native_subscription_masks"][5].clear()
        areas[0]["reference"] = 5
        groups.clear()
        areas.clear()
        hints = (tuple(range(501, 525)), tuple(range(900, 908)))
        self.assertEqual(key, ("opening", hints))
        self.assertIs(job.func, records._prepare)
        self.assertEqual(job.args, ((), 10.2))
        self.assertEqual(job.keywords, {"opening": hints})
        with patch.object(records, "monotonic", return_value=10.2), patch(
            "builtins.__import__", side_effect=AssertionError("expired read")
        ):
            job()

    def test_birth_reads_detach_the_new_book_only_and_never_queue_live_actors(self):
        def summon(
            reference, *, controlled=False, hp=1, producer="big.new_bje.bz.aQc.bPD"
        ):
            return SimpleNamespace(
                hp=hp,
                controlled=controlled,
                native_summon_action_book=dict(
                    producer=producer, actions=[dict(reference=reference, level=110)]
                ),
            )

        previous = SimpleNamespace(actors={1: summon(1234)})
        after = SimpleNamespace(
            actors={
                **previous.actors,
                2: summon(6194),
                3: summon(6194),
                4: summon(0),
                5: summon(125, controlled=True),
                6: summon(126, hp=0),
                7: summon(127, producer="copy"),
            }
        )
        with patch.object(records._WORK, "submit", return_value="submitted") as submit:
            records.schedule_births(previous, previous)
            submit.assert_not_called()
            self.assertEqual(records.schedule_births(previous, after), "submitted")
            key, operation = submit.call_args.args
            after.actors[2].native_summon_action_book["actions"][0]["level"] = 1
            self.assertEqual(key, ("birth", ((6194, 110),)))
            self.assertEqual(operation.args[0], ())
            self.assertEqual(operation.args[2], key[1])
            self.assertIsInstance(operation.args[1], float)

    def test_unavailable_startup_sdk_can_retry_during_placement(self):
        from wakfu_server.wakia_bridge import sdk

        sdk.warm_initial_entry.cache_clear()
        self.addCleanup(sdk.warm_initial_entry.cache_clear)
        entry = SimpleNamespace(__module__="test_build.wakfu_ai.bridge.world_entry")
        with patch.object(
            sdk, "load_entry", side_effect=[ImportError(), entry]
        ) as load, patch.object(sdk.importlib, "import_module") as module:
            self.assertFalse(sdk.try_warm_initial_entry())
            self.assertTrue(sdk.try_warm_initial_entry())
            self.assertTrue(sdk.try_warm_initial_entry())
            self.assertEqual(load.call_count, 2)
            for name in ("npc_retirement", "jondo_capabilities"):
                module.assert_any_call("test_build.wakfu_ai.bridge." + name)

    def test_optional_sdk_imports_once_and_live_calls_follow_the_selected_version(self):
        from wakfu_server.wakia_bridge import sdk

        sdk.warm_initial_entry.cache_clear()
        self.addCleanup(sdk.warm_initial_entry.cache_clear)
        entry = SimpleNamespace(__module__="test_build.wakfu_ai.bridge.world_entry")
        with patch.object(sdk, "load_entry", return_value=entry) as load, patch.object(
            sdk.importlib, "import_module"
        ) as module:
            sdk.warm_initial_entry()
            sdk.warm_initial_entry()
            load.assert_called_once()
            self.assertIn(
                "test_build.wakfu_ai.bridge.jondo_entry",
                [call.args[0] for call in module.call_args_list],
            )
            self.assertIn(
                "test_build.wakfu_ai.bridge.jondo_los_cache",
                [call.args[0] for call in module.call_args_list],
            )
            self.assertIn(
                "test_build.wakfu_ai.planning.team_blackboard",
                [call.args[0] for call in module.call_args_list],
            )
            self.assertIn(
                "test_build.wakfu_ai.native.native_damage_observer",
                [call.args[0] for call in module.call_args_list],
            )
        from tempfile import TemporaryDirectory
        from pathlib import Path

        with TemporaryDirectory() as temp:
            directory = Path(temp)
            source = directory / "world_loader.py"
            for value in (1, 2):
                source.write_text(f"def load_entry(directory): return {value}\n")
                name = (
                    "_wakfu_world_ai_loader_"
                    + sdk.hashlib.sha256(source.read_bytes()).hexdigest()
                )
                self.addCleanup(sys.modules.pop, name, None)
                self.assertEqual(sdk.load_entry(directory), value)

    def test_only_original_npcs_cross_the_queue_as_detached_pairs(self):
        actors = {
            1: SimpleNamespace(effective_level=10, controlled=True),
            2: SimpleNamespace(effective_level=11, controlled=False),
            3: SimpleNamespace(effective_level=11, controlled=False),
        }
        fight = SimpleNamespace(phase="placement", actors=actors)
        monsters = {i: dict(id=i, ref=100) for i in range(1, 5)}
        with patch.object(records._WORK, "submit", return_value="submitted") as submit:
            self.assertEqual(records.schedule(fight, monsters), "submitted")
            key, operation = submit.call_args.args
            actors[2].effective_level = 99
            monsters[2]["ref"] = 7
            self.assertEqual(key, ((100, 11),))
            self.assertEqual(operation.args[0], key)
            self.assertIsInstance(operation.args[1], float)
            fight.phase = "active"
            records.schedule(fight, monsters)
            submit.assert_called_once()

    def test_slow_reader_does_not_block_placement_or_start_duplicate_workers(self):
        worker = records.BackgroundWork(max_jobs=2, max_workers=1)
        started, release = Event(), Event()
        seen = []

        def slow(books, until):
            seen.append(books)
            started.set()
            release.wait(3)

        actor = SimpleNamespace(effective_level=6, controlled=False)
        fight = SimpleNamespace(phase="placement", actors={1: actor})

        def schedule(ref):
            return records.schedule(fight, {1: dict(id=1, ref=ref)})

        with patch.object(records, "_WORK", worker), patch.object(
            records, "_prepare", slow
        ):
            try:
                self.assertEqual(schedule(1), "submitted")
                self.assertTrue(started.wait(1))
                self.assertEqual(schedule(1), "duplicate")
                self.assertEqual(schedule(2), "submitted")
                self.assertEqual(schedule(3), "capacity")
                self.assertEqual(seen, [((1, 6),)])
            finally:
                release.set()
                if worker.executor is not None:
                    worker.executor.shutdown(wait=True)
        self.assertEqual(seen, [((1, 6),), ((2, 6),)])

    def test_fixed_state_summon_area_and_child_links_stop_at_cycles(self):
        states = {11: [2], 12: [3], 13: [4]}
        effects = {
            1: dict(effect_class=307, parameters=(42.0, 0), children=(5,)),
            2: dict(effect_class=315, parameters=(67.0, 0)),
            3: dict(effect_class=304, parameters=(11, 0)),
            4: dict(effect_class=5, children=(1,)),
            5: dict(effect_class=307, parameters=(99, 0.5)),
            6: dict(effect_class=304, parameters=(13, 0)),
        }
        seen = []

        def lookup(refs):
            seen.extend(refs)
            return (effects[i] for i in refs)

        found, linked, breeds, state_effects = records._collect(
            [(41, 10)],
            [1],
            profiles={
                str(ref): {"initial_state_triples": [ref - 30, 1, 0]}
                for ref in (41, 42)
            },
            state_rows=lambda refs: (dict(effect_ids=states[i]) for i in refs),
            effect_rows=lookup,
            area=lambda family, ref: [6] if (family, ref) == (315, 67) else [],
        )
        self.assertCountEqual(seen, effects)
        self.assertEqual(set(found), set(effects))
        self.assertEqual(set(linked), set(states))
        self.assertEqual(set(breeds), {42})
        self.assertEqual(set(state_effects), {2, 3, 4})

    def test_wide_spell_trees_do_not_expand_the_record_budget(self):
        found, _, _, state_effects = records._collect(
            [(12, 8)],
            [],
            profiles={"12": dict(initial_state_triples=[14, 1, 0])},
            state_rows=lambda refs: (dict(effect_ids=[1]) for _ in refs),
            effect_rows=lambda refs: (
                dict(effect_class=330, children=range(2, 100000)) for _ in refs
            ),
            area=lambda *_: (),
        )
        self.assertEqual(len(found), records._MAX_EFFECTS)
        self.assertEqual(set(state_effects), set(found))

    def test_summon_state_group_reaches_fixed_trigger_once_without_recursing(self):
        effects = {
            1: dict(children=[2]),
            2: dict(children=[3]),
            3: dict(effect_class=307, parameters=(100, 0)),
            4: dict(children=[5, 6, 7, 8]),
            5: dict(effect_class=426, parameters=(50.0, 0), children=[9]),
            6: dict(effect_class=426, parameters=(50, 0)),
            7: dict(effect_class=426, parameters=(51, 1)),
            8: dict(effect_class=426, parameters=(52, 0, 0)),
        }
        triggered = {}
        found, states, breeds, _ = records._collect(
            [],
            [1],
            profiles={},
            summons={"100": dict(initial_state_triples=[10, 1, 0])},
            state_rows=lambda refs: (dict(effect_ids=[4]) for _ in refs),
            effect_rows=lambda refs: (effects[i] for i in refs),
            area=lambda *_: (),
            triggered=triggered,
        )
        self.assertEqual(set(found), set(effects))
        self.assertEqual(set(states), {10})
        self.assertEqual(set(breeds), {100})
        self.assertEqual(tuple(triggered), (50,))

    def test_trigger_hints_require_fixed_roots_and_share_the_effect_budget(self):
        rows = [
            dict(levels=[[1, 2, [100]], [2, 3, [101]]]),
            dict(levels=[[1]]),
            dict(levels=[[1, 2, [102]]] * 257),
            dict(levels=[[1, 2, [1, 105, 106]], [2, 3, [1, 105, 106]]]),
        ]
        self.assertEqual(tuple(records._fixed_roots(rows, {1})), (105, 106))
        almost_full = set(range(records._MAX_EFFECTS - 1))
        self.assertEqual(tuple(records._fixed_roots(rows, almost_full)), (105,))

    def test_fixed_trigger_reaches_summon_state_with_shared_limits_and_cycles(self):
        effects = {
            1: dict(effect_class=426, parameters=(50, 0)),
            2: dict(effect_class=307, parameters=(100, 0)),
            3: {},
            4: dict(effect_class=349, children=[5, 6]),
            5: dict(effect_class=307, parameters=(110, 0)),
            6: dict(effect_class=307, parameters=(120, 0)),
            # Point back to both passes, then offer more children than fit.
            7: dict(effect_class=426, parameters=(51, 0), children=[1, 4, 8]),
            8: dict(children=range(9, 1000)),
            9: {},
            10: {},
        }
        seen, installed, triggered = [], [], {}

        def effect_rows(refs):
            seen.extend(refs)
            return (effects[ref] for ref in refs)

        def state_rows(refs):
            installed.extend(refs)
            return (dict(effect_ids=[{10: 3, 11: 7}[ref]]) for ref in refs)

        sources = dict(
            profiles={},
            effect_rows=effect_rows,
            state_rows=state_rows,
            area=lambda *_: (),
            summons={
                "100": dict(initial_state_triples=[10, 1, 0]),
                "110": dict(initial_state_triples=[11, 1, 0, 12, 1, 0]),
            },
        )
        with patch.multiple(records, _MAX_EFFECTS=10, _MAX_STATES=2, _MAX_BREEDS=2):
            prior = records._collect((), [1, 2], triggered=triggered, **sources)
            self.assertEqual(tuple(triggered), (50,))
            extra = records._fixed_roots(
                [dict(levels=[[1, 1, [4]], [2, 2, [4]]])], prior[0]
            )
            records._collect((), extra, prior=prior, **sources)
        found, states, breeds, state_effects = prior
        self.assertCountEqual(seen, effects)
        self.assertEqual(installed, [10, 11])
        self.assertEqual(set(found), set(effects))
        self.assertEqual(set(states), {10, 11})
        self.assertEqual(set(breeds), {100, 110})
        # Only new descendants of 7 share the state collection. The cycle
        # back to spell roots 1 and 4 must not reclassify either one.
        self.assertEqual(set(state_effects), {3, 7, 8, 9, 10})
        self.assertEqual(tuple(triggered), (50,))

    def test_missing_optional_trigger_table_keeps_the_original_effect_hints(self):
        def missing():
            yield dict(levels=[[1, 2, [12]]])
            raise ValueError("Published ordered collection lacks its record")

        original = {11: None}
        self.assertEqual(records._fixed_roots(missing(), original), {})
        self.assertEqual(original, {11: None})

    def test_missing_summon_profile_preserves_other_published_hints(self):
        found, linked, breeds, _ = records._collect(
            [(1, 8)],
            [1, 2],
            profiles={"1": {}},
            summons={"44": {"initial_state_triples": [7, 1, 0]}},
            state_rows=lambda refs: (dict(effect_ids=[8]) for _ in refs),
            effect_rows=lambda refs: (
                dict(effect_class=307, parameters=(42 + i, 0)) if i < 3 else {}
                for i in refs
            ),
            area=lambda *_: (),
        )
        self.assertEqual(set(found), {1, 2, 8})
        self.assertEqual(set(linked), {7})
        self.assertEqual(set(breeds), {43, 44})

    def test_expired_queue_entry_skips_catalog_imports(self):
        with patch("builtins.__import__", side_effect=AssertionError("expired read")):
            records._prepare(((1, 8),), -1)

    def test_walk_surfaces_have_independent_verified_map_keys_and_expiry(self):
        actor = SimpleNamespace(
            effective_level=6,
            controlled=False,
            physical_radius=0,
            max_mp=3,
        )
        source = "a" * 64
        provenance = dict(map_id=527, source_sha256=source)
        fight = SimpleNamespace(
            phase="placement",
            actors={1: actor},
            native_qi_surface_provenance=provenance,
        )
        monsters = {1: dict(id=1, ref=10)}
        static = Mock(return_value={"source_sha256": source})
        columns = Mock()
        prewarm_topology = Mock()
        providers = {
            "wakfu_server.combat_native_los_ray": SimpleNamespace(
                prewarm_topology=prewarm_topology,
            ),
            "wakfu_server.combat_qi_surface_catalog": SimpleNamespace(
                native_qi_surface_provenance=static,
            ),
            "wakfu_server.combat_sn_path": SimpleNamespace(NativeSnColumns=columns),
        }
        with patch.dict("sys.modules", providers), patch.object(
            records, "_prepare"
        ), patch.object(records._WORK, "submit") as submit:
            records.schedule(fight, monsters)
            key, first = submit.call_args.args
            provenance.update(map_id=123, source_sha256="b" * 64)
            records.schedule(fight, monsters)
            other_key, second = submit.call_args.args
            self.assertNotEqual(key, other_key)
            first()
            second()
            records._prepare_walking(((10, 6),), -1, 527, source)
            columns.from_published.assert_called_once_with(527)
            prewarm_topology.assert_called_once_with(527)
            with patch.object(records, "monotonic", side_effect=[1, 3]):
                records._prepare_walking(((10, 6),), 2, 527, source)
            prewarm_topology.assert_called_once_with(527)
            for actor.max_mp, actor.physical_radius in ((0, 0), (3, 1)):
                records.schedule(fight, monsters)
                self.assertEqual(submit.call_args.args[0], ((10, 6),))
