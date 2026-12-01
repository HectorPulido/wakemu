from copy import deepcopy
import struct
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from psycopg.pq import TransactionStatus
from protocol_codec import decode_body

from wakfu_server import desolation_factory_trial as story
from wakfu_server import dungeon_entry_paths, dungeon_instances, dungeon_runtime_config
from wakfu_server import (
    dungeon_doors,
    dungeon_native_flow,
    dungeon_object_states,
    generic_transports,
)
from wakfu_server import owned_physical_offers, protozetime_daily_trial as trial
from wakfu_server.actor_approach import approach_path, movement_request
from wakfu_server.combat_geometry import prepare_geometry
from wakfu_server.objectives import environmental_modulox_contracts as recurring


class ProtozetimeDailyTrialTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.configuration = trial.configuration_candidate()

    def test_daily_and_story_attendants_share_source_but_not_identity_or_position(self):
        daily = owned_physical_offers._row(self.configuration)
        declarations = {
            row["route_key"]: row for row in owned_physical_offers.policy()["offers"]
        }
        old = declarations[story.ROUTE]
        self.assertTrue(owned_physical_offers.placement(daily))
        self.assertEqual(daily["_physical_offer"]["source_id"], old["source_id"])
        self.assertEqual(tuple(daily[axis] for axis in "xyz"), trial.OFFER_POSITION)
        self.assertNotEqual(
            daily["actor_id"],
            owned_physical_offers.actor_id(
                story.ROUTE, old["configuration_sha256"], old["native_source_sha256"]
            ),
        )
        route = dungeon_instances._load_routes([trial.route_document()])[trial.ROUTE]
        self.assertTrue(route.offer_only)
        self.assertEqual(route.definition_id, trial.DEFINITION)

    def test_entry_fails_without_matching_acceptance_or_for_a_party(self):
        db = Mock()
        own = {"definition_id": trial.DEFINITION, "members": (9,)}
        now_ms = 20788 * trial.PERIOD_MS - 5_000
        db.execute.return_value.fetchone.side_effect = [
            {"now_ms": now_ms},
            None,
            None,
            {"now_ms": now_ms},
            {"value": 20788},
            {"qualified": 1},
        ]
        with self.assertRaisesRegex(ValueError, "current solo hunter acceptance"):
            trial.require_entry(db, own, account_id=8, character_id=9)
        trial.require_entry(db, own, account_id=8, character_id=9)
        _sql, params = db.execute.call_args.args
        self.assertEqual(params[1:5], (20788 * trial.PERIOD_MS, 9, 8, trial.QUEST))
        self.assertIn(now_ms, params)
        with self.assertRaisesRegex(ValueError, "current solo hunter acceptance"):
            trial.require_entry(
                db, own | {"members": (9, 10)}, account_id=8, character_id=9
            )
        self.assertEqual(db.execute.call_count, 6)

    def test_existing_daily_room_publishes_only_its_own_exterior_exit(self):
        topology = self.configuration["topology"]
        sources = [
            generic_transports.source(1418, identity) for identity in (34986, 35007)
        ]
        original = deepcopy(topology)
        self.assertEqual(
            dungeon_native_flow.disabled_source_ids(topology, sources), {34986}
        )
        for completed in (False, True):
            packets = dungeon_object_states.packets(
                topology,
                sources,
                map_id=1418,
                instance_id=77,
                unlocked_room=1,
                completed=completed,
            )
            expected = [
                dungeon_object_states.state_packet(
                    source,
                    map_id=1418,
                    instance_id=77,
                    visible=opened,
                    usable=opened,
                )
                for source, opened in zip(sources, (False, True))
            ]
            self.assertCountEqual(packets, expected)
        self.assertEqual(topology, original)
        with self.assertRaisesRegex(ValueError, "explicitly excluded"):
            dungeon_doors.resolve(
                {"map_id": 1418, "instance_id": 77},
                struct.pack(">qiBi", 34986, 4696, 0, 2),
                source_allowed=lambda *_: True,
                room_for_position=lambda *_: 1,
                criterion_allowed=lambda *_: True,
                topology=topology,
            )
        unscoped = {
            key: value for key, value in topology.items() if key != trial.MARKER
        }
        self.assertFalse(dungeon_native_flow.disabled_source_ids(unscoped, sources))

    def test_original_entrance_can_walk_to_the_boss_and_return(self):
        topology = self.configuration["topology"]
        geometry = prepare_geometry(topology["exploration_geometry"])
        arrival, approach = (0, 0, 0), (-30, 3, 0)
        self.assertNotIn(list(arrival), topology["rooms"][0]["cells"])
        for start, end, completed in (
            (arrival, approach, False),
            (approach, trial.EXIT_POSITION, True),
        ):
            path = approach_path(geometry, start, lambda cell: cell == end)
            request = decode_body("out", 13331, movement_request(path))
            destination = dungeon_native_flow.validate_movement(
                topology, request, unlocked_room=1, completed=completed
            )
            self.assertEqual(destination, end)
            if not completed:
                unscoped = dict(topology)
                del unscoped[trial.MARKER]
                with self.assertRaisesRegex(ValueError, "crosses a locked room"):
                    dungeon_native_flow.validate_movement(
                        unscoped, request, unlocked_room=1
                    )
                tampered = dict(
                    topology,
                    exploration_geometry=dict(
                        topology["exploration_geometry"], edges=[]
                    ),
                )
                with self.assertRaisesRegex(
                    ValueError, "Invalid Protozetime daily exploration floor"
                ):
                    dungeon_native_flow.validate_movement(
                        tampered, request, unlocked_room=1
                    )

    def test_only_the_immutable_daily_final_counts(self):
        cfg = self.configuration
        rooms = dungeon_entry_paths.frozen_rooms(cfg)
        run = dict(
            definition_id=trial.DEFINITION,
            context_route_key=trial.ROUTE,
            context_policy_version=trial.VERSION,
            catalog_hash=cfg["compiled_plan"]["document_sha256"],
            room_order=1,
            rooms=rooms,
        )
        authority = dict(
            definition_id=trial.QUEST,
            dungeon_definition_id=trial.DEFINITION,
            route_key=trial.ROUTE,
            route_policy_version=trial.VERSION,
            boss_reference=trial.BOSS,
            final_room_order=1,
        )
        event = dict(
            fight_id=903,
            completed_dungeon_id=trial.DEFINITION,
            original_monsters=[(-90, trial.BOSS)],
        )
        db = SimpleNamespace(
            info=SimpleNamespace(transaction_status=TransactionStatus.INTRANS)
        )

        def targets(proof, victory=event):
            return recurring.native_boss_targets(
                db,
                SimpleNamespace(id=903),
                victory,
                authority,
                rooms[0],
                room_order=1,
                kind="daily",
                daily_run=proof,
            )

        with (
            patch.object(
                recurring, "_native_boss_authority", return_value=((0, "boss", 1),)
            ),
            patch.object(recurring, "attest_authority"),
            patch.object(
                dungeon_runtime_config, "pinned_configuration", return_value=cfg
            ),
        ):
            self.assertEqual(targets(run), {trial.BOSS})
            self.assertFalse(targets(None))
            self.assertFalse(targets(run | {"context_route_key": story.ROUTE}))
            self.assertFalse(
                targets(run | {"context_policy_version": trial.VERSION + 1})
            )
            self.assertFalse(targets(run | {"branch_key": "other"}))
            self.assertFalse(targets(run | {"catalog_hash": "0" * 64}))
            forged_rooms = deepcopy(rooms)
            forged_rooms[0]["monsters"][0]["count"] = 2
            self.assertFalse(targets(run | {"rooms": forged_rooms}))
            self.assertFalse(targets(run, event | {"completed_dungeon_id": 1001418}))
            self.assertFalse(targets(run, event | {"completed_dungeon_id": 201}))
            self.assertFalse(targets(run, event | {"original_monsters": []}))
