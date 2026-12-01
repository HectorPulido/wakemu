from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from psycopg.pq import TransactionStatus

from wakfu_server import dungeon_entry_paths
from wakfu_server.dungeon_runtime_config import canonical_hash
from wakfu_server.objectives import environmental_modulox_contracts as native


def _monster(reference, *, role="boss", count=1):
    return {
        "name": str(reference),
        "ref_id": reference,
        "count": count,
        "role": role,
        "native_min_level": 111,
        "native_max_level": 125,
        "guide_min_level": 111,
        "guide_max_level": 125,
    }


class RecurringDailyRouteDriftTests(TestCase):
    def setUp(self):
        self.route = "native_dungeon_83"
        self.authority = {
            "route_key": self.route,
            "route_policy_version": 2,
            "dungeon_definition_id": 83,
            "boss_reference": 2972,
            "final_room_order": 2,
        }
        self.original_occurrences = ((4, "monster", 1), (5, "monster", 1))
        self.event = {
            "fight_id": 2288,
            "completed_dungeon_id": 83,
            "original_monsters": [[-102, 2972], [-103, 2969]],
        }
        self.fight = SimpleNamespace(id=2288)
        plan = {
            "slug": "ponktius",
            "source_url": "",
            "source_sha256": "a" * 64,
            "document_sha256": "b" * 64,
            "definition_id": 83,
            "template_id": 83,
            "asset_map_id": 798,
            "diagnostics": [],
            "rooms": [
                {
                    "order": 1,
                    "monsters": [_monster(2969, role="monster")],
                    "diagnostics": [],
                },
                {
                    "order": 2,
                    "monsters": [_monster(2969, role="monster"), _monster(2972)],
                    "diagnostics": [],
                },
            ],
        }
        self.config = {
            "route": {"key": self.route},
            "version": 4,
            "topology": {"rooms": [{"order": 1}, {"order": 2}]},
            "compiled_plan": plan,
        }
        self.config["evidence_hashes"] = {
            name: canonical_hash(self.config[key])
            for name, key in (
                ("plan", "compiled_plan"),
                ("topology", "topology"),
                ("route", "route"),
            )
        }
        self.run = {
            "definition_id": 83,
            "context_route_key": self.route,
            "context_policy_version": 4,
            "catalog_hash": plan["document_sha256"],
            "room_order": 2,
            "rooms": [
                {
                    "order": room["order"],
                    "monsters": [
                        {
                            **{
                                key: monster[key] for key in ("ref_id", "role", "count")
                            },
                            "min_level": monster["native_min_level"],
                            "max_level": monster["native_max_level"],
                        }
                        for monster in room["monsters"]
                    ],
                }
                for room in plan["rooms"]
            ],
        }
        self.db = SimpleNamespace(
            info=SimpleNamespace(transaction_status=TransactionStatus.INTRANS),
            execute=self._execute,
        )

    def _execute(self, sql, args):
        self.assertIn("dungeon_runtime_configurations", sql)
        self.assertEqual(args, (self.route, 4))
        return SimpleNamespace(fetchone=lambda: {"value": self.config})

    def targets(self, *, run=None, event=None, kind="daily"):
        run = self.run if run is None else run
        room = next(r for r in run["rooms"] if r["order"] == run["room_order"])
        with (
            patch.object(
                native, "_native_boss_authority", return_value=self.original_occurrences
            ),
            patch.object(native, "attest_authority", return_value=True),
        ):
            return native.native_boss_targets(
                self.db,
                self.fight,
                self.event if event is None else event,
                self.authority,
                room,
                room_order=run["room_order"],
                kind=kind,
                daily_run=run,
            )

    def test_daily_contract_accepts_same_native_boss_in_reverified_newer_run(self):
        self.assertEqual(self.targets(), {2972})
        self.assertEqual(self.targets(kind="modulox"), set())

    def test_reverification_denies_different_route_intermediate_room_or_count(self):
        for run in (
            self.run | {"context_route_key": "foreign_dungeon"},
            self.run | {"definition_id": 84},
            self.run | {"room_order": 1},
            self.run | {"catalog_hash": "c" * 64},
        ):
            with self.subTest(run=run):
                self.assertEqual(self.targets(run=run), set())
        for defeated in ([], [[-99, 2969]], [[-101, 2972], [-102, 2972]]):
            with self.subTest(defeated=defeated):
                self.assertEqual(
                    self.targets(event=self.event | {"original_monsters": defeated}),
                    set(),
                )

    def test_reverification_requires_exact_frozen_roster_and_plan_hash(self):
        tampered = deepcopy(self.run)
        tampered["rooms"][0]["monsters"][0]["count"] += 1
        self.assertEqual(self.targets(run=tampered), set())
        self.config["compiled_plan"]["rooms"][-1]["monsters"].reverse()
        self.assertEqual(self.targets(), set())

    def test_committed_entry_projection_requires_its_full_roster_and_final(self):
        projection = deepcopy(self.config)
        base_plan = self.config["compiled_plan"]
        base_plan["document_sha256"] = "d" * 64
        base_plan["rooms"].append({"order": 3, "monsters": [], "diagnostics": []})
        self.config["topology"]["rooms"].append({"order": 3})
        self.config["evidence_hashes"].update(
            plan=canonical_hash(base_plan),
            topology=canonical_hash(self.config["topology"]),
        )
        branch = self.run | {"branch_key": "outside"}
        tampered = deepcopy(branch)
        tampered["rooms"][0]["monsters"][0]["count"] += 1

        def project(source, key):
            self.assertEqual(source, self.config)
            if key != "outside":
                raise ValueError("Unknown dungeon entry path")
            return projection

        with patch.object(dungeon_entry_paths, "project_configuration", project):
            self.assertEqual(self.targets(run=branch), {2972})
            for invalid in (
                branch | {"room_order": 1},
                branch | {"catalog_hash": "c" * 64},
                branch | {"branch_key": "inside"},
                branch | {"branch_key": f"{dungeon_entry_paths.HINT_PREFIX}outside"},
                tampered,
            ):
                with self.subTest(invalid=invalid):
                    self.assertEqual(self.targets(run=invalid), set())

    def test_authenticated_newer_plan_must_still_name_the_native_boss(self):
        self.config["compiled_plan"]["rooms"][-1]["monsters"][-1]["ref_id"] = 2999
        self.config["evidence_hashes"]["plan"] = canonical_hash(
            self.config["compiled_plan"]
        )
        self.run["rooms"][-1]["monsters"][-1]["ref_id"] = 2999
        self.assertEqual(self.targets(), set())

    def test_exact_original_terminal_formation_keeps_existing_proof_after_version_change(
        self,
    ):
        branch = deepcopy(self.run)
        # A newer owner's first room differs from the published main projection,
        # but final room and exact legacy target occurrences have not changed.
        branch["rooms"][0]["monsters"][0]["count"] += 1
        other = branch["rooms"][0]["monsters"][0]
        target = other | {"ref_id": 2972, "count": 1}
        branch["rooms"][1]["monsters"] = [other] * 4 + [target, target]
        event = self.event | {"original_monsters": [[-101, 2972], [-102, 2972]]}
        with patch.object(
            native,
            "_daily_route_final",
            side_effect=AssertionError("Legacy path replaced"),
        ):
            self.assertEqual(self.targets(run=branch, event=event), {2972})
