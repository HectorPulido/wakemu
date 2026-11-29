import json
from pathlib import Path
from struct import pack
from unittest import TestCase
from unittest.mock import MagicMock, patch

from wakfu_server import dungeon_criteria, generic_transports, native_catalog
from wakfu_server import misty_isle_puzzle, misty_isle_resonance_report as report
from wakfu_server.achievements import mission_toolkit_contract, mission_toolkit_planner
from wakfu_server.combat_geometry import published_geometry, reachable
from wakfu_server.dungeon_achievement_authority import queries_from_state


class MistyIsleResonanceReportTest(TestCase):
    @classmethod
    def setUpClass(cls):
        paths = (
            Path(__file__).resolve().parents[1]
            / "wakfu_server/achievements/mission_profiles"
        )
        with native_catalog._database().connection() as db:
            db.execute("SET TRANSACTION READ ONLY")
            rows = db.execute(
                "SELECT definition_id,data FROM native_quest_metadata_definitions "
                "WHERE definition_id IN (5333,5334) AND revision=(SELECT revision "
                "FROM native_quest_metadata_releases ORDER BY imported_at DESC LIMIT 1)"
            ).fetchall()
        cls.definitions = {row["definition_id"]: row["data"]["native"] for row in rows}
        cls.finish = mission_toolkit_contract.validate(
            json.loads((paths / "misty-isle-resonance-report-5333.json").read_text()),
            cls.definitions,
        )
        cls.arrival = mission_toolkit_contract.validate(
            json.loads((paths / "misty-isle-5334-arrival.json").read_text()),
            cls.definitions,
        )

    def test_report_connects_existing_puzzle_and_original_passage_on_signed_floor(self):
        native = next(row for row in self.definitions[5333]["cjJ"] if row["d"] == 11208)
        (marker,) = native["ckd"]
        self.assertEqual(
            (marker["ckj"], marker["ckg"], marker["ckh"], marker["cki"]),
            (1401, *report.POSITION),
        )
        floor = published_geometry(1401)
        from_board = reachable(misty_isle_puzzle.START, floor.cells, floor.outgoing)
        self.assertIn(report.POSITION, from_board)
        passage = generic_transports.source(1401, 35166)
        center = tuple(int(passage[key]) for key in "xyz")
        self.assertIn(center, reachable(report.POSITION, floor.cells, floor.outgoing))

    def test_explicit_report_earns_5333_then_native_arrival_earns_5334(self):
        owner = dict(
            id=7,
            account_id=9,
            map_id=1401,
            instance_id=0,
            level=230,
            x=-38,
            y=-157,
            z=0,
        )
        state = dict(
            running=[5333],
            completed=[5332],
            objectives=[],
            tracking=[],
            variables={},
            recent=[],
            completion_dates={},
        )
        store = MagicMock()
        store.character.return_value = owner

        def settle(_db, _store, character, _token, kind, goal):
            after, _, added, _ = mission_toolkit_planner.plan(
                state,
                self.definitions,
                self.finish,
                dict(kind=kind, reference=goal, quantity=1),
                character=character,
                store=None,
                now_ms=1,
            )
            state.update(after)
            return added

        def receive(suffix=" report", **location):
            return report.receive(
                store,
                9,
                "lease",
                dict(owner, **location),
                report.COMMAND + suffix,
                loaded=True,
                blocked=False,
            )

        def enter(situation):
            return generic_transports.resolve(
                dict(owner, x=-39, y=-153, z=3),
                pack(">qiBi", 35166, 4728, 0, 2),
                source_allowed=lambda *_: True,
                criterion_evaluator=lambda criterion, character, _: dungeon_criteria.evaluate(
                    None,
                    criterion,
                    character=character,
                    queries=queries_from_state(situation),
                ),
            )

        with (
            patch.object(report, "_idle"),
            patch.object(report.storage, "load_locked", return_value=state),
            patch.object(report.storage, "record_event", return_value=True) as receipt,
            patch.object(report.mission_toolkit, "settle", side_effect=settle),
        ):
            with self.assertRaisesRegex(ValueError, "criterion"):
                enter(state)
            for missing in report.PREREQUISITES:
                state["objectives"] = sorted(report.PREREQUISITES - {missing})
                with self.assertRaisesRegex(ValueError, "five resonances"):
                    receive()
            state["objectives"] = sorted(report.PREREQUISITES)
            with self.assertRaisesRegex(ValueError, "Return to the mechanism"):
                receive(x=-39)
            with self.assertRaisesRegex(ValueError, "Return to the mechanism"):
                receive(instance_id=3)
            self.assertFalse(receive("")[0])
            receipt.assert_not_called()
            self.assertEqual(receive()[0], [11208])
            self.assertIn(5333, state["completed"])
            self.assertNotIn(5334, state["running"])
            self.assertFalse(receive()[0])
            receipt.assert_called_once()

            route = enter(state)
            self.assertEqual(
                route["destination"], dict(map_id=1407, instance_id=0, x=4, y=9, z=0)
            )
            after, _, earned, _ = mission_toolkit_planner.plan(
                state,
                self.definitions,
                self.arrival,
                dict(
                    kind="transport_entered",
                    reference=route["destination_id"],
                    quantity=1,
                ),
                character=dict(owner, **route["destination"]),
                store=None,
                now_ms=2,
            )
            self.assertIn(5334, after["running"])
            self.assertEqual(earned, [11209])
            self.assertNotIn(11210, after["objectives"])
