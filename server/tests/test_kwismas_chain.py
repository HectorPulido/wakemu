"""Focused Kwismas chain source and retained-route checks."""

import os
import unittest
from unittest.mock import patch

from wakfu_server.maps import kwismas_chain


class KwismasChainTests(unittest.TestCase):
    def test_native_sources_and_reward_contract_are_pinned(self):
        kwismas_chain.validate_native_sources()
        for identity, expected in kwismas_chain._EXPECTED_REWARDS.items():
            row = {
                "d": identity,
                "cjK": [
                    {
                        "d": reward_id,
                        "aeV": kind,
                        "ckk": special,
                        "ckl": list(parameters),
                        "native_class": native_class,
                    }
                    for reward_id, kind, special, parameters, native_class in expected
                ],
            }
            with patch.object(
                kwismas_chain.kwismas_opening,
                "_definitions",
                return_value={identity: row},
            ):
                self.assertIs(kwismas_chain._definitions(object(), identity), row)

    @unittest.skipUnless(os.getenv("WAKFU_DATABASE_URL"), "installed route DB required")
    def test_native_workshop_resolves_through_the_installed_retained_route(self):
        from wakfu_server import dungeon_instances, dungeon_transport
        from wakfu_server.storage.store import Store

        store = Store(
            os.environ["WAKFU_DATABASE_URL"],
            password_file=os.environ.get("WAKFU_DATABASE_PASSWORD_FILE"),
        )
        previous = dungeon_instances._ROUTES
        self.addCleanup(setattr, dungeon_instances, "_ROUTES", previous)
        self.addCleanup(store.close)
        dungeon_instances.load_runtime_routes(store)
        resolved = dungeon_transport.resolve_route(472, 27425, 977)
        self.assertIsNotNone(resolved)
        route = resolved["route"]
        self.assertEqual("legacy-map-474-27425-977", route.key)
        self.assertEqual(122, route.native_template_id)
        self.assertEqual(474, resolved["native_destination"]["map_id"])
        from wakfu_server import dungeon_runtime_config

        with store.connection() as db:
            active = db.execute(
                "SELECT policy_version FROM dungeon_runtime_active_configurations "
                "WHERE route_key=%s",
                (route.key,),
            ).fetchone()
            self.assertEqual(4, active["policy_version"])
            config = dungeon_runtime_config.pinned_configuration(
                db, route.key, active["policy_version"]
            )
        self.assertEqual("local_accessible_anchor_policy", config["topology"]["policy"])
        from wakfu_server import dungeon_runtime

        with (
            store.connection() as db,
            patch.object(
                dungeon_runtime,
                "configuration_for_instance",
                return_value=({"context_route_key": route.key}, config),
            ),
        ):
            entry = dungeon_runtime.entry_destination(
                db,
                {"instance_id": 1},
                resolved["destination"],
            )
        self.assertEqual(
            {"map_id": 474, "x": -19, "y": -2, "z": 0},
            {key: entry[key] for key in ("map_id", "x", "y", "z")},
        )

    def test_storeroom_binding_never_intercepts_native_public_transport(self):
        from wakfu_server import generic_transports

        source = generic_transports.source(474, 17342)
        destination = next(
            row for row in source["destinations"] if row["destination_id"] == 981
        )
        self.assertEqual((-34, -110, 8), tuple(destination[k] for k in ("x", "y", "z")))
        self.assertEqual(
            49, kwismas_chain._descriptor(kwismas_chain._object(474, 17340))
        )
        self.assertFalse(hasattr(kwismas_chain, "on_native_transition"))

    def test_storeroom_examination_requires_active_room_three_custody(self):
        character = {"id": 2, "map_id": 474, "instance_id": 75}
        path = [{"x": -34, "y": -110, "z": 8}]
        run = {
            "context_route_key": "legacy-map-474-27425-977",
            "context_policy_version": 4,
            "entry_map_id": 472,
            "entry_object_id": 27425,
            "entry_destination_id": 977,
            "definition_id": 1000474,
            "start_map_id": 474,
        }
        config = {
            "route": {
                "key": "legacy-map-474-27425-977",
                "entry_object_id": 27425,
                "destination_id": 977,
            },
            "version": 4,
            "topology": {
                "asset_map_id": 474,
                "rooms": [
                    {"order": order, "cells": [[order, 0, 0]]} for order in (1, 2)
                ]
                + [{"order": 3, "cells": [[-34, -110, 8]]}],
            },
        }
        progress = {"current_room": 3, "status": "active"}
        member = {"status": "active"}
        self.assertTrue(
            kwismas_chain._room3_visit_matches(
                character, path, run, config, progress, member
            )
        )
        denied_cases = (
            (path, dict(run, context_policy_version=3), config, progress, member),
            (path, run, config, {"current_room": 2, "status": "active"}, member),
            (path, run, config, {"current_room": 3, "status": "completed"}, member),
            (path, run, config, progress, None),
            ([{"x": -33, "y": -110, "z": 8}], run, config, progress, member),
            (path, run, dict(config, version=3), progress, member),
        )
        for denied_path, *denied in denied_cases:
            self.assertFalse(
                kwismas_chain._room3_visit_matches(character, denied_path, *denied)
            )


if __name__ == "__main__":
    unittest.main()
