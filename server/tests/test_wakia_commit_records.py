"""Actor-local, selected-cast publication warming only."""
from contextlib import ExitStack
from functools import lru_cache
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from wakfu_server.combat_published_catalogs import PublishedStaticMapping, _SEAL
from wakfu_server.wakia_bridge.wakfu_ai.bridge import jondo_commit_records as records


class CommitRecordTests(unittest.TestCase):
    def setUp(self):
        self.batches = []
        self.revision = uuid4().hex
        self.action = dict(type="cast", spellId=51, level=5)
        self.spell = dict(id=51, grade=5)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)

    def source(self, name, rows=None, *, frozen=False):
        def batch(keys):
            self.batches.append((name, tuple(keys)))
            return {
                key: json.dumps(rows[key]).encode()
                for key in keys
                if key in (rows or {})
            }

        reader = SimpleNamespace(
            representation="frozen_effect" if frozen else "native_json",
            backend=SimpleNamespace(batch_size=32),
            record_bytes=lambda key: json.dumps(rows[key]).encode(),
            get_many_bytes=batch,
        )
        return PublishedStaticMapping(
            dict(revision=self.revision, collection=name, count=len(rows or {})),
            reader,
            _seal=_SEAL,
        )

    def bind(self, path, result):
        return self.stack.enter_context(
            patch("wakfu_server." + path, return_value=result)
        )

    def test_only_owned_level_and_sufficient_budget_can_start_optional_reads(self):
        with patch.object(records, "_prime") as read:
            records.prime_cast_records(
                self.action, [dict(self.spell, grade=4)], float("inf")
            )
            records.prime_cast_records(
                self.action, [dict(self.spell, id=52)], float("inf")
            )
            records.prime_cast_records(self.action, [self.spell], 0)
            read.assert_not_called()
            read.side_effect = ValueError("unavailable sibling")
            records.prime_cast_records(self.action, [self.spell], float("inf"))
            read.assert_called_once()
            read.side_effect = TimeoutError
            with self.assertRaises(TimeoutError):
                records.prime_cast_records(self.action, [self.spell], float("inf"))

    def test_batches_direct_and_installed_state_effects_without_recursive_descent(self):
        effects = {"1": {"children": [3]}, "2": {}, "3": {"children": [4]}}
        states = self.source(
            "states", {"11": {"effect_ids": [5, 6]}, "12": {"effect_ids": [7]}}
        )
        compiled = SimpleNamespace(
            effects=self.source("npc", effects, frozen=True),
            source_states={"states": states},
        )
        self.bind("combat_npc_attack.npc_runtime_catalog", compiled)
        self.bind(
            "combat_native_spell_casting.selected_casting_projection",
            SimpleNamespace(roots=(1, 2)),
        )
        self.bind(
            "combat_casting_context.casting_root_catalog",
            {"roots": self.source("casting")},
        )
        self.bind(
            "combat_direct_target.native_direct_target_policies", self.source("direct")
        )
        self.bind(
            "combat_trigger_identifiers.zone_trigger_policies", self.source("trigger")
        )
        self.bind(
            "combat_retained_runtime.native_retained_metadata",
            {
                "states": self.source("retained_states"),
                "effects": self.source("retained"),
            },
        )
        selected = self.bind("combat_ai_capability_projection.selected_state_roots", ())
        selected.side_effect = [(5, 6), (7,)]
        profiles = lru_cache(maxsize=1)(
            lambda: {"10": {"initial_state_triples": [12, -1, 0]}}
        )
        self.stack.enter_context(
            patch(
                "wakfu_server.combat_summon_initial_states.native_initial_states",
                profiles,
            )
        )
        support = dict(
            effects=[
                dict(kind="add_state", stateId=11, stateLevel=2),
                dict(kind="add_state", stateId=13, stateLevel=1, triggered=True),
                dict(kind="remove_state", stateId=14),
            ],
            summons=[dict(reference=10, level=6)],
        )
        self.assertEqual(list(records._state_hints(support)), [(11, 2)])
        self.assertEqual(profiles.cache_info().currsize, 0)
        profiles()
        self.assertEqual(list(records._state_hints(support)), [(11, 2), (12, 6)])
        self.spell["nativeSupport"] = support
        records._prime(self.spell, float("inf"))
        seen = dict(self.batches)
        self.assertEqual(seen["casting"], ("1", "2"))
        self.assertEqual(seen["direct"], ("1", "2", "3"))
        self.assertEqual(seen["states"], ("11", "12"))
        self.assertEqual(seen["retained_states"], seen["states"])
        self.assertEqual(set(seen["npc"]), {"5", "6", "7"})
        self.assertEqual(seen["trigger"], ("1", "2", "3", "5", "6", "7"))
        self.assertEqual(seen["retained"], seen["trigger"])
        self.batches.clear()
        records._prime(self.spell, float("inf"))
        self.assertFalse(self.batches)
        self.assertEqual(selected.call_count, 2)
        # A newly published generation can warm the same spell again.
        self.revision = uuid4().hex
        compiled.effects = self.source("npc", effects, frozen=True)
        records._prime(dict(id=51, grade=5), float("inf"))
        self.assertEqual(dict(self.batches)["direct"], ("1", "2", "3"))

    def test_private_sources_are_not_warmed(self):
        self.bind("combat_npc_attack.npc_runtime_catalog", SimpleNamespace(effects={}))
        selected = self.bind(
            "combat_native_spell_casting.selected_casting_projection", None
        )
        records._prime(self.spell, float("inf"))
        selected.assert_not_called()
