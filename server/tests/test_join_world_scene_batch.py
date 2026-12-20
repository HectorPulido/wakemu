"""Initial world delivery leaves monster claims available during peer attachment."""

from contextlib import contextmanager, nullcontext
from threading import Lock
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import wakfu_server
from wakfu_server.application.session_protocol import _initial_public_scene
from wakfu_server.application.session_world import WorldSessionMixin
from wakfu_server.application.world_publication import WorldPublication
from wakfu_server.heroes import ensure_company_party
from wakfu_server.world import World


class WorldJoinSceneBatchTests(unittest.TestCase):
    def test_first_action_replay_only_reuses_same_public_scene(self):
        state = SimpleNamespace(
            character={"id": 27, "map_id": 527, "instance_id": 0},
            generation="lease",
            fight=None,
            combat_session=None,
        )
        for opcode in (14689, 13331, 12449, 12366):
            with self.subTest(opcode=opcode):
                state.opcode = opcode
                joined = _initial_public_scene(state)
                self.assertEqual(joined, (27, "lease", 527, 0))
                with patch.dict(state.character, map_id=528):
                    self.assertNotEqual(_initial_public_scene(state), joined)
                with patch.object(state, "generation", "replaced"):
                    self.assertNotEqual(_initial_public_scene(state), joined)
                with patch.dict(state.character, instance_id=41):
                    self.assertIsNone(_initial_public_scene(state))
                with patch.dict(state.character, map_id=9):
                    self.assertIsNone(_initial_public_scene(state))
                with patch.object(state, "combat_session", object()):
                    self.assertIsNone(_initial_public_scene(state))
        for opcode in (13130, 12995, 13222, 12058):
            state.opcode = opcode
            self.assertIsNone(_initial_public_scene(state))

    def test_player_attachment_does_not_lock_monsters_and_scene_order_is_preserved(
        self,
    ):
        sent = []
        npc_packets = tuple((12608, bytes((i,))) for i in range(32))
        lock = Lock()
        active_connections = 0

        @contextmanager
        def store_connection():
            nonlocal active_connections
            active_connections += 1
            try:
                yield object()
            finally:
                active_connections -= 1

        def join(*_args, reuse_actor_spawns):
            self.assertFalse(lock.locked())
            self.assertFalse(reuse_actor_spawns)

        def send_batch(_peer, _service, packets):
            self.assertEqual(active_connections, 0)
            batch = tuple(packets)
            if batch and batch[0][0] == 12304:
                self.assertTrue(lock.locked())
            sent.append(batch)

        empty = lambda *_args, **_kwargs: ()
        modules = {
            "wakfu_server.profession_store": SimpleNamespace(
                ensure_all_learned=lambda *_: {"packets": ()}
            ),
            "wakfu_server.consumable_world_lifecycle": SimpleNamespace(
                synchronize=lambda *_args, **_kwargs: {}
            ),
            "wakfu_server.achievements.intro_profession_bootstrap": SimpleNamespace(
                packets=empty
            ),
            "wakfu_server.npc_world": SimpleNamespace(
                load_scene=lambda *_args, **_kwargs: npc_packets,
                spawn=lambda row: row,
            ),
            "wakfu_server.npc_placements": SimpleNamespace(load_scene=empty),
            "wakfu_server.summit_wool_harvest": SimpleNamespace(MAP=1361),
            "wakfu_server.owned_physical_offers": SimpleNamespace(spawn_packets=empty),
            "wakfu_server.heroes": SimpleNamespace(
                ensure_company_party=Mock(return_value={"heroes": ()})
            ),
            "wakfu_server.hero_wire": SimpleNamespace(
                company=lambda *_args, **_kwargs: (12000, b"company")
            ),
            "wakfu_server.ecology_admin": SimpleNamespace(
                admin_removed_packets=lambda *_: ((12304, b"admin"),)
            ),
            "wakfu_server.achievements.rii_lesson_visibility": SimpleNamespace(
                scene_cleanup=lambda *_: ((12304, b"lesson"),)
            ),
        }
        runtime = SimpleNamespace(
            COMBAT_TEST=True,
            COMBAT_GROUPS=SimpleNamespace(lock=lock),
            WORLD=SimpleNamespace(join=join),
            STORE=SimpleNamespace(connection=store_connection),
            HAVEN_BAG_EXTERIORS=SimpleNamespace(snapshots=empty),
            HARVESTS=SimpleNamespace(availability_snapshot=empty),
            EXTERNAL_FIGHT_MARKERS=SimpleNamespace(world_snapshots=empty),
            monster_corpse_snapshot=lambda *_args, **_kwargs: ((12608, b"corpse"),),
            send_planting_context=empty,
            refresh_party=empty,
            refresh_guild=empty,
            send=empty,
            send_batch=send_batch,
        )
        peer = SimpleNamespace(
            write_lock=nullcontext(),
            marker_publications=SimpleNamespace(reset=empty),
            native_instance_scope=lambda: (527, 0),
        )
        character = dict(
            account_id=1,
            id=2,
            map_id=527,
            instance_id=0,
            equipment_criterion_context={"company_snapshot": {}},
        )
        namespace = {
            name.removeprefix("wakfu_server."): module
            for name, module in modules.items()
            if name.count(".") == 1
        }
        with patch.dict("sys.modules", modules), patch.multiple(
            wakfu_server, create=True, **namespace
        ):
            WorldPublication(runtime).join_world(
                "lease", peer, character, defer_scene_snapshot=True
            )
        self.assertEqual(
            [batch for batch in sent if batch],
            [
                npc_packets,
                ((12304, b"lesson"), (12304, b"admin"), (12608, b"corpse")),
            ],
        )
        modules["wakfu_server.heroes"].ensure_company_party.assert_called_once_with(
            runtime.STORE, 1, "lease", 2, include_leader=False
        )

    def test_company_without_leader_render_keeps_owner_fences_and_hero_party(self):
        queries = []

        def execute(query, _parameters):
            queries.append(query)
            if "FROM account_hero_slots" in query:
                return SimpleNamespace(
                    fetchall=lambda: [{"slot": 0, "character_id": 6}]
                )
            if query.startswith("SELECT * FROM account_hero_rosters"):
                return SimpleNamespace(fetchone=lambda: {"leader_id": 5, "revision": 2})
            return SimpleNamespace(fetchone=lambda: None)

        db = SimpleNamespace(execute=execute)
        store = SimpleNamespace(
            connection=lambda: nullcontext(db),
            lock_character=Mock(),
            character=Mock(return_value={"id": 6}),
        )
        with patch("wakfu_server.heroes._ensure_party") as ensure_party:
            roster = ensure_company_party(store, 1, "lease", 5, include_leader=False)
        store.lock_character.assert_called_once_with(db, 1, "lease", 5)
        store.character.assert_called_once_with(1, 6, db)
        ensure_party.assert_called_once_with(db, 5)
        self.assertEqual(
            roster,
            {"leader": None, "heroes": ({"id": 6},), "slots": (0,), "revision": 2},
        )
        self.assertIn("FROM accounts", queries[0])
        self.assertIn("FROM account_hero_rosters", queries[1])
        self.assertIn("FOR UPDATE", queries[0])
        self.assertIn("FOR UPDATE", queries[1])

    def test_fresh_ready_reuses_roster_only_in_the_same_request(self):
        for force, request, expected in (
            (True, "initial-14689", False),
            (True, "another-14689", True),
            (True, None, True),
            (False, "initial-14689", True),
        ):
            with self.subTest(force=force, request=request):
                subject = SimpleNamespace(
                    state=SimpleNamespace(
                        world_snapshot_pending=True,
                        loaded=True,
                        character={"id": 27, "map_id": 527, "instance_id": 0},
                        fight=None,
                        combat_session=None,
                        generation="lease",
                        world_snapshot_identity=(27, "lease", 527, 0),
                        world_snapshot_due=0,
                        world_snapshot_roster_request="initial-14689",
                    ),
                    send_loaded_world_snapshot=Mock(),
                    runtime=SimpleNamespace(record=Mock()),
                )
                active = None if request is None else SimpleNamespace(id=request)
                with patch(
                    "wakfu_server.request_diagnostics.current_request",
                    return_value=active,
                ):
                    self.assertTrue(
                        WorldSessionMixin.sync_loaded_world_snapshot(
                            subject, force=force
                        )
                    )
                subject.send_loaded_world_snapshot.assert_called_once_with(
                    replay_players=expected
                )
                self.assertFalse(subject.state.world_snapshot_pending)
                self.assertIsNone(subject.state.world_snapshot_roster_request)

    def test_retained_peer_replay_skips_roster_but_validates_the_same_world_owner(self):
        subject = SimpleNamespace(
            lock=nullcontext(),
            native=SimpleNamespace(call=Mock(return_value=True)),
            own_state_packets=lambda _: ((12500, b"owner"),),
            _send_batch=Mock(return_value=True),
        )
        character = {"id": 99, "map_id": 527, "instance_id": 0}
        peer = object()
        self.assertTrue(
            World.resynchronize(
                subject, "lease", peer, character, include_other_players=False
            )
        )
        subject.native.call.assert_called_once_with(
            "world.matches",
            id=99,
            generation="lease",
            peer_id=id(peer),
            position={"map_id": 527, "instance_id": 0},
        )
        subject._send_batch.assert_called_once_with(peer, [(12500, b"owner")])

    def test_bootstrap_spawn_cache_reuses_only_exact_live_actor_projections(self):
        spawn = Mock(side_effect=lambda actor: bytes((actor["appearance"]["color"],)))
        world = World(spawn, None, None, native=object())
        row = {"binding_id": 42}
        world._bind_peer(row, object())
        actor = {"appearance": {"color": 1}, "hp": 42}

        for _ in range(100):
            self.assertEqual(world._bootstrap_spawn(42, actor), b"\x01")
        self.assertEqual(spawn.call_count, 1)

        actor["appearance"]["color"] = 2
        self.assertEqual(world._bootstrap_spawn(42, actor), b"\x02")
        self.assertEqual(spawn.call_count, 2)
        self.assertEqual(spawn.call_args.args[0], actor)

        actor["consumable_states"] = [{"duration_ms": 100}]
        for _ in range(2):
            self.assertEqual(world._bootstrap_spawn(42, actor), b"\x02")
        self.assertEqual(spawn.call_count, 4)
        world._unbind_peer(row)
        self.assertNotIn(42, world._bootstrap_spawns)

    def test_committed_broadcast_uses_peer_write_gate_without_world_lock(self):
        writes = []
        gate = Lock()

        def deliver(_peer, opcode, body):
            self.assertTrue(gate.locked())
            writes.append((opcode, body))

        world = World(None, None, deliver, native=object())
        world.lock = Mock(side_effect=AssertionError("Process-wide lock used"))
        peer = SimpleNamespace(write_lock=gate)
        self.assertTrue(world._send(peer, 13852, b"native path"))
        self.assertEqual(writes, [(13852, b"native path")])
