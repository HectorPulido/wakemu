"""Configured native quest object interaction: qualification and settlement."""

import copy
import json
import struct
import sys
import types
import unittest
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import wakfu_server
from wakfu_server.achievements import (
    interactive_missions,
    mission_toolkit,
    service,
    wire,
)


class FakeDB:
    def __init__(self, row=None):
        self.row = row
        self.queries = []
        self.matched_row = row

    def execute(self, sql, params=()):
        self.queries.append((sql, params))
        if "quest_interactive_bindings" in sql and self.row is not None:
            self.matched_row = (
                self.row
                if tuple(params)
                == tuple(
                    self.row[k]
                    for k in ("map_id", "object_id", "action_id", "parameter")
                )
                else None
            )
        return self

    def fetchone(self):
        return self.matched_row


class FakeStore:
    def __init__(self, row=None, state=None):
        self.db = FakeDB(row)
        self.state = state
        self.position = {"map_id": 12, "instance_id": 0, "x": 5, "y": 8, "z": -1}

    @contextmanager
    def connection(self):
        yield self.db

    def character(self, account_id, character_id, db):
        return {"id": character_id, "account_id": account_id, **self.position}

    def now(self):
        return datetime.fromtimestamp(10, timezone.utc)


class InteractiveMissionAdapterTests(unittest.TestCase):
    def setUp(self):
        self.definition = {
            "d": 91,
            "native_class": "aJM",
            "aqb": False,
            "cjI": "true",
            "cjJ": [{"d": 901, "ckc": "true", "cke": "true"}],
            "cjK": [{"d": 77, "aeV": 5, "ckl": [100, 1]}],
        }
        self.row = {
            "map_id": 12,
            "object_id": 345,
            "action_id": 9,
            "parameter": 2,
            "x": 4,
            "y": 8,
            "z": -1,
            "object_type": "bBH",
            "max_distance": 2,
            "quest_id": 91,
            "objective_id": 901,
            "revision": "native-r1",
            "required_item": 88,
            "required_quantity": 1,
            "data": {"native": self.definition},
        }
        self.location = {
            "id": 5,
            "map_id": 12,
            "instance_id": 0,
            "x": 5,
            "y": 8,
            "z": -1,
        }
        self.body = struct.pack(">qHH", 345, 9, 2)
        self.state = {
            "variables": {},
            "objectives": [],
            "running": [91],
            "completed": [],
            "tracking": [91],
            "recent": [],
            "completion_dates": {},
        }

    def invoke(
        self,
        *,
        row=None,
        state=None,
        location=None,
        body=None,
        loaded=True,
        blocked=False,
        real_wire=False,
        criterion_result=True,
        criterion_evaluator=None,
        interaction=None,
        crossed=(),
    ):
        store = FakeStore(
            self.row if row is None else row, self.state if state is None else state
        )
        store.position = {
            key: (location or self.location).get(key, 0)
            for key in ("map_id", "instance_id", "x", "y", "z")
        }
        if interaction is None:
            interaction = {"type": "bBH", "x": 4, "y": 8, "z": -1}
        wire_changes = wire.changes

        def settle(
            db, store, character, before, planned, definitions, links, *, now_ms
        ):
            after, intents, objectives, completed = planned
            from wakfu_server.achievements import storage

            for identity, reward in intents:
                storage.claim_reward(
                    db, character["id"], identity, "once", reward["d"], reward
                )
            storage.store(db, character["id"], after)
            packets = wire.changes(
                character["id"],
                before,
                after,
                objectives,
                completed,
                now_ms,
                definitions=definitions,
            )
            packets.extend(service.drain_rewards(db, store, character))
            if completed:
                packets.extend(
                    mission_toolkit.settle_completions(db, store, character, completed)
                )
            return dict(
                state=after,
                packets=packets,
                completed=completed,
                new_objectives=objectives,
            )

        with patch("wakfu_server.paid_containers._leased_owner"), patch(
            "wakfu_server.environment_interactions._guard"
        ), patch.object(
            wakfu_server,
            "world_static",
            types.SimpleNamespace(interaction=lambda *args: interaction),
            create=True,
        ), patch(
            "wakfu_server.achievements.interactive_missions._owner"
        ), patch(
            "wakfu_server.achievements.service._owner"
        ), patch(
            "wakfu_server.native_generic_rewards._payment",
            return_value=(
                {
                    "id": 5,
                    "account_id": 6,
                    "map_id": 12,
                    "instance_id": 0,
                    "x": 5,
                    "y": 8,
                    "z": -1,
                },
                [b"paid"],
                [],
            ),
        ) as payment, patch(
            "wakfu_server.achievements.storage.load_locked", return_value=store.state
        ), patch(
            "wakfu_server.achievements.storage.record_event", return_value=True
        ) as record, patch(
            "wakfu_server.achievements.storage.store"
        ) as persist, patch(
            "wakfu_server.achievements.storage.claim_reward"
        ) as claim, patch(
            "wakfu_server.achievements.wire.changes",
            side_effect=wire_changes if real_wire else None,
            return_value=[b"progress"],
        ) as changes, patch(
            "wakfu_server.achievements.service.drain_rewards",
            return_value=[b"reward"],
        ) as drain, patch(
            "wakfu_server.dungeon_criteria.evaluate",
            return_value=criterion_result,
            side_effect=criterion_evaluator,
        ) as criterion_evaluate, patch(
            "wakfu_server.achievements.mission_toolkit.settle_completions",
            return_value=[],
        ), patch(
            "wakfu_server.achievements.mission_dependencies.settle",
            side_effect=settle,
        ) as settlement:
            result = interactive_missions.interact(
                store,
                6,
                "generation",
                location or self.location,
                self.body if body is None else body,
                loaded=loaded,
                blocked=blocked,
                crossed=crossed,
            )
        self.last_settlement = settlement
        self.last_criterion_evaluate = criterion_evaluate
        return result, store, record, persist, claim, changes, drain, payment

    def test_nap_passage_releases_only_the_sleeping_dreggon_on_credit_and_replay(self):
        from wakfu_server import native_generic_reward_stages as stages, world_static

        source = Path(interactive_missions.__file__).with_name("quest_interactions")
        rule = json.loads((source / "zinit-summit-succession.json").read_text())[
            "bindings"
        ][0]
        self.definition.update(
            d=3692, cjJ=[dict(d=i, ckc="", cke="") for i in (7651, 7652, 7653)]
        )
        self.state.update(running=[3692], tracking=[3692], objectives=[7651])
        owner = dict(self.location, map_id=1146, x=2, y=-12, z=1)

        def use_potion():
            return self.invoke(
                row=dict(self.row, **rule),
                location=owner,
                interaction=dict(type=rule["object_type"], x=2, y=-13, z=0),
                body=struct.pack(">qHH", 28509, 0, 0),
                real_wire=True,
            )

        awake = [
            dict(id=i, payload_hex=world_static.dynamic_state(1146, i).hex())
            for i in (28508, 28490, 28509, 28489)
        ]
        store = FakeStore()
        rows = copy.deepcopy(awake)
        stages.project_snapshot_rows(store, owner, rows)
        self.assertEqual(rows, awake)
        self.assertEqual(store.db.queries[-1][1], (owner["id"],))
        result, store, *_, payment = use_potion()
        payment.assert_called_once()
        self.assertIn(
            (13832, struct.pack(">qi", owner["id"], 7652)), result["packets"][:-1]
        )
        neutral = bytes.fromhex("01020000000602000000000000000000000000")
        self.assertEqual(
            result["packets"][-1], (12344, struct.pack(">qH", 28508, 19) + neutral)
        )
        self.state["objectives"].append(7652)
        self.assertEqual(use_potion()[0]["packets"], [])
        stages.project_snapshot_rows(store, dict(owner, instance_id=7), rows)
        self.assertEqual(rows, awake)
        stages.project_snapshot_rows(store, owner, rows)
        self.assertEqual(rows[0]["payload_hex"], neutral.hex())
        self.assertEqual(rows[1:], awake[1:])

    def test_schnek_discovery_gives_cliff_directions_once_after_credit(self):
        source = Path(interactive_missions.__file__).with_name("quest_interactions")
        bindings = json.loads((source / "zinit-wild-shell-and-schnek.json").read_text())
        self.definition.update(
            d=3228, cjJ=[dict(d=i, ckc="", cke="") for i in (6750, 6751, 6752)]
        )
        self.state.update(running=[3228], tracking=[3228])

        def visit(object_id, x, y):
            rule = next(r for r in bindings["bindings"] if r["object_id"] == object_id)
            return self.invoke(
                row=dict(self.row, **rule),
                location=dict(self.location, map_id=1118, x=x, y=y, z=0),
                interaction=dict(
                    type=rule["object_type"], x=rule["x"], y=rule["y"], z=0
                ),
                body=struct.pack(">qHH", object_id, rule["action_id"], 0),
                real_wire=True,
            )[0]

        result = visit(27549, 5, -155)
        self.assertIn((13832, struct.pack(">qi", 5, 6750)), result["packets"][:-1])
        opcode, body = result["packets"][-1]
        self.assertEqual(opcode, 349)
        self.assertEqual(struct.unpack_from(">hh", body), (4, len(body) - 4))
        for clue in (
            "(9, -160)",
            "Wild Beach",
            "above and to the right",
            "eye",
            "Rikiki Wand",
        ):
            self.assertIn(clue, body[4:].decode())
        self.state["objectives"] = [6750]
        self.assertEqual(visit(27549, 5, -155)["packets"], [])
        inspection = visit(27550, 9, -160)
        self.assertIn((13832, struct.pack(">qi", 5, 6751)), inspection["packets"])
        self.assertFalse(any(packet[0] == 349 for packet in inspection["packets"]))

    def test_intermediate_fresco_refreshes_the_tracked_quest(self):
        self.definition["cjJ"].append({"d": 902, "ckc": "", "cke": ""})
        result, _, _, persist, _, _, _, _ = self.invoke(real_wire=True)
        opcodes = [
            packet[0] for packet in result["packets"] if isinstance(packet, tuple)
        ]
        self.assertEqual([13832, 13371, 13371], opcodes)
        self.assertEqual([91], persist.call_args.args[2]["tracking"])
        self.assertEqual([901], persist.call_args.args[2]["objectives"])

    def test_qualified_interaction_advances_once_and_claims_completion_reward(self):
        result, store, record, persist, claim, changes, drain, payment = self.invoke()
        self.assertTrue(result["applied"])
        self.assertEqual([b"paid", b"progress", b"reward"], result["packets"])
        payment.assert_called_once()
        self.assertEqual([91], result["completed"])
        self.assertEqual([901], persist.call_args.args[2]["objectives"])
        recorded = record.call_args.args[3]
        self.assertEqual(
            {
                "kind": "configured_quest_interactive_v1",
                "map_id": 12,
                "object_id": 345,
                "action_id": 9,
                "parameter": 2,
                "quest_id": 91,
                "objective_id": 901,
                "revision": "native-r1",
            },
            recorded,
        )
        self.assertEqual("quest-interactive:91:901", record.call_args.args[2])
        self.assertEqual(91, claim.call_args.args[2])
        self.assertEqual(("once", 77), claim.call_args.args[3:5])
        self.last_settlement.assert_called_once()
        persist.assert_called_once()
        changes.assert_called_once()
        drain.assert_called_once()
        self.assertEqual((12, 345, 9, 2), store.db.queries[0][1])

    def test_action_range_instance_and_malformed_requests_reject_before_progress(self):
        cases = [
            (dict(body=b"short"), "unavailable"),
            (dict(loaded=False), "unavailable"),
            (dict(blocked=True), "unavailable"),
            (dict(body=struct.pack(">qHH", 345, 9, 3)), "Unknown quest"),
            (
                dict(location={**self.location, "instance_id": 7}),
                "configured map instance",
            ),
            (dict(location={**self.location, "x": 30}), "out of range"),
        ]
        for kwargs, message in cases:
            with self.subTest(message=message), self.assertRaisesRegex(
                ValueError, message
            ):
                self.invoke(**kwargs)

    def test_interaction_target_type_and_vertical_position_are_checked(self):
        for interaction in (
            {"type": "other", "x": 4, "y": 8, "z": -1},
            {"type": "bBH", "x": 4, "y": 8, "z": 0},
        ):
            with self.subTest(interaction=interaction), patch(
                "wakfu_server.paid_containers._leased_owner"
            ), patch("wakfu_server.achievements.interactive_missions._owner"), patch(
                "wakfu_server.environment_interactions._guard"
            ), patch.dict(
                sys.modules,
                {
                    "wakfu_server.world_static": types.SimpleNamespace(
                        interaction=lambda *args: interaction
                    )
                },
            ), self.assertRaisesRegex(
                ValueError, "unavailable or out of range"
            ):
                interactive_missions.interact(
                    FakeStore(self.row, self.state),
                    6,
                    "generation",
                    self.location,
                    self.body,
                    loaded=True,
                    blocked=False,
                )

    def test_configured_native_approach_accepts_floor_and_rejects_other_cells(self):
        approach = {**self.location, "z": -5}
        row = {**self.row, "approach_cells": [5, 8, -5]}
        result, *_ = self.invoke(row=row, location=approach)
        self.assertTrue(result["applied"])
        for invalid in ({**approach, "x": 6}, {**approach, "z": -4}):
            with self.subTest(position=invalid), self.assertRaisesRegex(
                ValueError, "out of range"
            ):
                self.invoke(row=row, location=invalid)
        with self.assertRaisesRegex(ValueError, "out of range"):
            self.invoke(location=approach)

    def test_schnek_pool_requires_the_egg_exchange_and_exact_shore_floor(self):
        from tools.install_quest_interactions import validate_manifest
        from wakfu_server import dungeon_criteria

        source = Path(interactive_missions.__file__).with_name("quest_interactions")
        document = json.loads((source / "zinit-schnek-cave-pool.json").read_text())
        (rule,) = validate_manifest(document, "a" * 64)
        self.definition.update(
            d=3093, cjJ=[dict(d=i, ckc="", cke="") for i in (6923, 6924)], cjK=[]
        )
        self.state.update(running=[3093], tracking=[3093])

        def observe(x, y, z, objectives=(6923,)):
            return self.invoke(
                row=dict(self.row, **rule),
                state=dict(self.state, objectives=list(objectives)),
                location=dict(self.location, map_id=1119, x=x, y=y, z=z),
                interaction=dict(
                    type="GenericActivableInteractiveElement", x=-74, y=3, z=3
                ),
                body=struct.pack(">qHH", 27579, 0, 0),
                criterion_evaluator=dungeon_criteria.evaluate,
                real_wire=True,
            )

        for cell in ((-74, 2, 3), (-73, 3, 4)):
            with self.subTest(cell=cell):
                result, _, record, *_ = observe(*cell)
                self.assertTrue(result["applied"])
                self.assertIn((13832, struct.pack(">qi", 5, 6924)), result["packets"])
                record.assert_called_once()
                denied, _, record, persist, *_ = observe(*cell, objectives=())
                self.assertFalse(denied["applied"])
                self.assertEqual([], denied["packets"])
                record.assert_not_called()
                persist.assert_not_called()
        for cell in ((-72, 3, 4), (-74, 2, 4), (-73, 3, 3), (-75, 3, 3)):
            with self.subTest(cell=cell), self.assertRaisesRegex(
                ValueError, "out of range"
            ):
                observe(*cell)

    def test_schnek_bank_walkon_uses_only_the_current_committed_crossing(self):
        from wakfu_server.application import quest_interaction_dispatch as dispatch
        from wakfu_server.movement import Movement

        source = Path(interactive_missions.__file__).with_name("quest_interactions")
        (rule,) = json.loads((source / "zinit-schnek-cave-bank.json").read_text())[
            "bindings"
        ]
        self.definition.update(d=3094, cjJ=[dict(d=6929, ckc="", cke="")], cjK=[])
        self.state.update(running=[3094], tracking=[3094])
        start, stripe, end = (-95, -3, 4), (-96, -3, 4), (-97, -3, 4)
        route = Movement(start)
        route.commit(
            route.validate(
                dict(
                    start_position=start,
                    end_position=end,
                    steps=[dict(dx=-1, dy=0, dz=0)] * 2,
                )
            )
        )
        walk = (100.0, route, "generation", 5, 1119, start, end)
        actor = dict(self.location, map_id=1119, x=-97, y=-3, z=4)
        body = struct.pack(">qHH", 27581, 5, 0)

        def crossed(**changes):
            state = types.SimpleNamespace(
                quest_trigger_walk=walk,
                character=actor,
                body=body,
                generation="generation",
                movement_state=route,
            )
            vars(state).update(changes)
            with patch.object(dispatch.time, "monotonic", return_value=105.0):
                return dispatch.crossed_cells(state)

        def visit(cells, position=end, action=5, kind="PositionTrigger"):
            return self.invoke(
                row=dict(
                    self.row, **{**rule, "action_id": action, "object_type": kind}
                ),
                interaction=dict(type=kind, x=-96, y=-1, z=4),
                body=struct.pack(">qHH", 27581, action, 0),
                location=dict(actor, **dict(zip("xyz", position))),
                crossed=cells,
                real_wire=True,
            )

        cells = crossed()
        self.assertEqual(cells, {stripe, end})
        for position, evidence in ((end, cells), (stripe, ())):
            result, _, record, *_ = visit(evidence, position)
            self.assertTrue(result["applied"])
            self.assertIn((13832, struct.pack(">qi", 5, 6929)), result["packets"])
            record.assert_called_once()

        for changes in (
            dict(quest_trigger_walk=None),
            dict(quest_trigger_walk=(84.0, *walk[1:])),
            dict(generation="reconnected"),
            dict(character=dict(actor, id=6)),
            dict(character=dict(actor, map_id=1118)),
            dict(character=dict(actor, instance_id=9)),
            dict(character=dict(actor, z=5)),
            dict(movement_state=Movement(end)),
            dict(body=struct.pack(">qHH", 27581, 0, 0)),
        ):
            with self.subTest(changes=changes):
                self.assertFalse(crossed(**changes))
        for evidence, action, kind in (
            ((), 5, "PositionTrigger"),
            ({stripe}, 5, "PositionTrigger"),
            ({(-96, -3, 5), end}, 5, "PositionTrigger"),
            (cells, 0, "PositionTrigger"),
            (cells, 5, "GenericActivableInteractiveElement"),
        ):
            with self.subTest(
                evidence=evidence, action=action, kind=kind
            ), self.assertRaisesRegex(ValueError, "out of range"):
                visit(evidence, action=action, kind=kind)

    def test_inactive_and_replayed_objective_are_noop_without_receipt_or_reward(self):
        inactive = copy.deepcopy(self.state)
        inactive["running"] = []
        result, _, record, persist, claim, _, drain, payment = self.invoke(
            state=inactive
        )
        self.assertFalse(result["applied"])
        self.assertEqual([], result["packets"])
        record.assert_not_called()
        persist.assert_not_called()
        claim.assert_not_called()
        drain.assert_not_called()
        payment.assert_not_called()
        replay = copy.deepcopy(self.state)
        replay["objectives"] = [901]
        result, _, record, persist, claim, _, drain, payment = self.invoke(state=replay)
        self.assertFalse(result["applied"])
        record.assert_not_called()
        persist.assert_not_called()
        claim.assert_not_called()
        drain.assert_not_called()
        payment.assert_not_called()

    def test_reviewed_visual_remains_available_after_quest_completion(self):
        row = {**self.row, "script_id": 467}
        state = copy.deepcopy(self.state)
        state["running"] = []
        state["completed"] = [91]
        result, _, record, persist, claim, _, drain, payment = self.invoke(
            row=row, state=state
        )
        self.assertFalse(result["applied"])
        self.assertTrue(result["handled"])
        opcode, body = result["packets"][0]
        self.assertEqual(13270, opcode)
        self.assertEqual((5, 467, 1, 2), struct.unpack_from(">qiBi", body))
        for call in (record, persist, claim, drain, payment):
            call.assert_not_called()

    def test_locked_objective_still_opens_visual_without_progress(self):
        with patch(
            "wakfu_server.achievements.mission_progress.advance_objective",
            side_effect=ValueError("Native quest objective prerequisite is not met"),
        ):
            result, _, record, persist, claim, _, drain, payment = self.invoke(
                row={**self.row, "script_id": 470}
            )
        self.assertFalse(result["applied"])
        self.assertTrue(result["handled"])
        self.assertEqual(
            (5, 470, 1, 2), struct.unpack_from(">qiBi", result["packets"][0][1])
        )
        for call in (record, persist, claim, drain, payment):
            call.assert_not_called()

    def test_missing_payment_fails_before_receipt_or_progress(self):
        store = FakeStore(self.row, self.state)
        with patch("wakfu_server.paid_containers._leased_owner"), patch(
            "wakfu_server.environment_interactions._guard"
        ), patch.dict(
            sys.modules,
            {
                "wakfu_server.world_static": types.SimpleNamespace(
                    interaction=lambda *args: {"type": "bBH", "x": 4, "y": 8, "z": -1}
                )
            },
        ), patch(
            "wakfu_server.achievements.interactive_missions._owner"
        ), patch(
            "wakfu_server.achievements.storage.load_locked", return_value=self.state
        ), patch(
            "wakfu_server.dungeon_criteria.evaluate", return_value=True
        ), patch(
            "wakfu_server.native_generic_rewards._payment",
            side_effect=ValueError("Required item unavailable"),
        ) as payment, patch(
            "wakfu_server.achievements.storage.record_event"
        ) as record, patch(
            "wakfu_server.achievements.storage.store"
        ) as persist, self.assertRaisesRegex(
            ValueError, "Required item unavailable"
        ):
            interactive_missions.interact(
                store,
                6,
                "generation",
                self.location,
                self.body,
                loaded=True,
                blocked=False,
            )
        payment.assert_called_once()
        record.assert_not_called()
        persist.assert_not_called()

    def test_failed_native_criteria_does_not_write_receipt_or_progress(self):
        store = FakeStore(self.row, self.state)
        with patch("wakfu_server.paid_containers._leased_owner"), patch(
            "wakfu_server.environment_interactions._guard"
        ), patch.dict(
            sys.modules,
            {
                "wakfu_server.world_static": types.SimpleNamespace(
                    interaction=lambda *args: {"type": "bBH", "x": 4, "y": 8, "z": -1}
                )
            },
        ), patch(
            "wakfu_server.achievements.interactive_missions._owner"
        ), patch(
            "wakfu_server.native_generic_rewards._payment",
            return_value=(
                {
                    "id": 5,
                    "account_id": 6,
                    "map_id": 12,
                    "instance_id": 0,
                    "x": 5,
                    "y": 8,
                    "z": -1,
                },
                [b"paid"],
                [],
            ),
        ) as payment, patch(
            "wakfu_server.achievements.storage.load_locked", return_value=self.state
        ), patch(
            "wakfu_server.achievements.storage.record_event"
        ) as record, patch(
            "wakfu_server.achievements.storage.store"
        ) as persist, patch(
            "wakfu_server.dungeon_criteria.evaluate", return_value=False
        ), self.assertRaisesRegex(
            ValueError, "prerequisite"
        ):
            interactive_missions.interact(
                store,
                6,
                "generation",
                self.location,
                self.body,
                loaded=True,
                blocked=False,
            )
        record.assert_not_called()
        persist.assert_not_called()


if __name__ == "__main__":
    unittest.main()
