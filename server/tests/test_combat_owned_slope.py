"""Native cpa12161 point-player slopes, including the paid 1005 callback."""

from copy import deepcopy
import struct
import unittest
from unittest.mock import patch

from wakfu_server import combat_ground_support, combat_qi_surface_catalog
from wakfu_server.combat_external_movement_recipient import (
    POLICY,
    validate_movement_boundary_context,
)
from wakfu_server.combat_movement_runtime import apply_client, decode_request
from wakfu_server.combat_qi_fight import (
    install_fresh_actor_slots,
    prepare_fresh_actor_slots,
)
from wakfu_server.combat_runtime_messages import RuntimeMessages
from wakfu_server.combat_sn_path import NativeSnColumns
from wakfu_server.combat_state import Actor, Fight

ORIGIN = (-74, -4, -51)
UP = (-73, -4, -48)
DOWN = (-72, -4, -52)
ENEMY = (-70, -4, -52)
# fct(QI) + Sn.bgn + cpa.aWH on map 1358, from ORIGIN to UP.
FRAME = bytes.fromhex("00000019032f81000000000000071affffffb7fffffffcffd0")


class OwnedSlopeTests(unittest.TestCase):
    def setUp(self):
        provenance = dict(map_id=1358, source_sha256="a" * 64)
        self.provenance = provenance
        self.enterContext(
            patch.object(
                combat_qi_surface_catalog,
                "native_qi_surface_provenance",
                return_value=provenance,
            )
        )
        self.ground = self.enterContext(
            patch.object(combat_ground_support, "fight_supported", return_value=True)
        )
        self.catalog = self.enterContext(
            patch.object(NativeSnColumns, "from_published")
        )

    def fixture(self, *, landing=UP, mask=0, occupied=False, extra=(), flags=0, ble=0):
        player = Actor(
            1818,
            0,
            ORIGIN,
            100,
            6,
            4,
            10,
            1,
            7,
            True,
            physical_radius=0,
            native_los_height=6,
            native_jump_height=4,
            native_physical_position=ORIGIN,
        )
        player.native_death_status = {"actor_kind": "bjo"}
        enemy = Actor(
            -7, 1, landing if occupied else ENEMY, 10, 6, 3, 1, 1, physical_radius=0
        )
        cells = {ORIGIN, landing, DOWN, ENEMY}
        rows = []
        for x, y, z in sorted(cells):
            surfaces = [[z, 0, 0, 0, 0, False]]
            if (x, y, z) == landing:
                surfaces = [[z, 0, ble, flags, 0, False], *extra]
            rows.append([x, y, surfaces])
        data = dict(
            schema="native-Sn-Vy-columns-v1",
            **self.provenance,
            chunks=[
                dict(x=-90, y=-18, width=18, height=18, columns=rows[:2]),
                dict(x=-72, y=-18, width=18, height=18, columns=rows[2:]),
            ],
        )
        self.catalog.return_value = NativeSnColumns(data, **self.provenance)
        fight = Fight(3048, [player, enemy], cells, {0: cells, 1: cells}, set())
        fight.native_qi_surface_provenance = self.provenance.copy()
        fight.native_qi_snapshot = dict(
            x=-74, y=-4, width=5, height=1, cell_masks=[0, mask, 0, 512, 0]
        )
        slots = prepare_fresh_actor_slots(fight, physical_radii={1818: 0, -7: 0})
        install_fresh_actor_slots(fight, slots)
        fight.phase, fight.order, fight.turn_index = "active", [1818, -7], 0
        return RuntimeMessages(fight), player

    def test_native_12161_reaches_the_selected_floor_without_changing_shared_edges(
        self,
    ):
        runtime, player = self.fixture()
        self.assertEqual(struct.unpack_from(">IBH", FRAME), (len(FRAME), 3, 12161))
        self.assertEqual(decode_request(FRAME[7:]), (1818, [UP]))
        packets, event = apply_client(
            runtime, 7, FRAME[7:], lambda a: struct.pack(">i", a.mp)
        )
        self.assertEqual((player.position, player.mp, player.direction), (UP, 3, 1))
        self.assertEqual(event["cost"], 1)
        self.assertEqual(packets[0][0], 13624)
        self.assertEqual(
            list(struct.iter_unpack(">iih", packets[0][1][22:])), [ORIGIN, UP]
        )
        self.assertFalse(runtime.fight.edges)

    def test_sequential_callback_attests_only_the_just_paid_step(self):
        runtime, player = self.fixture()
        contexts = []

        def provider(fight, *, actor_id, action_id, path, origin):
            preview = deepcopy(fight)
            context = dict(
                policy=POLICY,
                actor_id=actor_id,
                action_id=action_id,
                event_id=1005,
                turn_id=fight.turn_id,
                from_cell=origin,
                to_cell=path[0],
            )
            validate_movement_boundary_context(context, fight=preview)
            contexts.append(context)
            return preview, []

        body = FRAME[7:] + struct.pack(">iih", *DOWN)
        _, event = apply_client(
            runtime, 7, body, lambda a: struct.pack(">i", a.mp), area_provider=provider
        )
        self.assertEqual((player.position, player.mp, event["cost"]), (DOWN, 2, 2))
        self.assertEqual([c["to_cell"] for c in contexts], [UP, DOWN])
        with self.assertRaisesRegex(ValueError, "lacks native terrain edge"):
            validate_movement_boundary_context(contexts[-1], fight=runtime.fight)
        self.assertFalse(runtime.fight.edges)

    def test_missing_edge_rejects_blockers_and_unsupported_steps_before_payment(self):
        for options in (
            dict(occupied=True),
            dict(mask=256),
            dict(mask=512),
            dict(mask=1),
            dict(landing=(-73, -4, -49)),
            dict(landing=(-73, -4, -46)),
            dict(extra=[[-45, 0, 0, 0, 1, False]]),
            dict(ble=16),
            dict(flags=8),
            dict(flags=512),
        ):
            with self.subTest(options=options):
                runtime, player = self.fixture(**options)
                with self.assertRaises(ValueError):
                    runtime.fight.move(7, player.id, [options.get("landing", UP)])
                self.assertEqual((player.position, player.mp), (ORIGIN, 4))
                self.assertFalse(runtime.fight.events)

    def test_requires_owned_physics_terrain_and_payment(self):
        for case in ("internal", "kind", "jump", "map", "ground", "budget", "late"):
            with self.subTest(case=case):
                runtime, player = self.fixture()
                fight = runtime.fight
                self.ground.return_value = case != "ground"
                if case == "kind":
                    player.native_death_status = {"actor_kind": "bje"}
                if case == "jump":
                    player.native_jump_height = None
                if case == "map":
                    fight.native_qi_surface_provenance["source_sha256"] = "b" * 64
                if case == "budget":
                    player.mp = 0
                before = player.mp
                with self.assertRaises(ValueError):
                    if case == "internal":
                        fight._move_actor(player, [UP])
                    else:
                        fight.move(
                            7, player.id, [UP, ENEMY] if case == "late" else [UP]
                        )
                self.assertEqual((player.position, player.mp), (ORIGIN, before))
                self.assertFalse(fight.events)
