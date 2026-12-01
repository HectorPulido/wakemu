import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, call, patch
from postgres_case import PostgresCase
from wakfu_server.application.session_protocol import ProtocolSessionMixin
from wakfu_server.position_buffer import PositionBaselineChanged, Positions


class WorldInteractionPositionTests(unittest.TestCase):
    def setUp(self):
        self.session = ProtocolSessionMixin()
        self.session.state = SimpleNamespace(
            account_id=311,
            generation="active",
            character=dict(
                id=385, map_id=1384, instance_id=0, x=-125, y=-158, z=0, direction=2
            ),
            position=dict(x=-125, y=-158, z=0),
        )
        self.positions = Mock()
        self.session.runtime = SimpleNamespace(POSITIONS=self.positions)

    def test_dialogue_and_travel_use_current_location_in_the_same_scene(self):
        self.positions.entry_state.return_value = {
            "current": dict(
                map_id=1384, instance_id=0, x=-108, y=-161, z=3, direction=5
            )
        }
        self.session.refresh_world_interaction_position()
        self.positions.entry_state.assert_called_once_with((311, "active", 385))
        self.assertEqual(self.session.state.position, dict(x=-108, y=-161, z=3))
        self.assertEqual(self.session.state.character["x"], -108)
        self.assertEqual(self.session.state.character["direction"], 5)

    def test_missing_or_different_scene_does_not_replace_worker_location(self):
        for current in (
            None,
            dict(current=dict(map_id=1393, instance_id=0, x=1, y=2, z=3, direction=1)),
            dict(current=dict(map_id=1384, instance_id=42, x=1, y=2, z=3, direction=1)),
        ):
            with self.subTest(entry=current):
                self.positions.entry_state.return_value = current
                self.session.refresh_world_interaction_position()
                self.assertEqual(self.session.state.position, dict(x=-125, y=-158, z=0))
                self.assertEqual(self.session.state.character["x"], -125)


class PositionBufferTests(PostgresCase):
    def setUp(self):
        super().setUp()
        self.now = 1000
        self.store.clock = lambda: self.now
        self.live = set()
        self.buffer = Positions(
            self.store, lease_active=lambda a, g, c: (a, g, c) in self.live
        )

    def attach(self, name):
        account = self.store.register(name, "local-password")["id"]
        generation = self.store.begin_session(account)
        char = self.store.create_character(account, name)
        char = self.store.select_character(account, generation, char["id"])
        self.live.add((account, generation, char["id"]))
        self.buffer.attach(account, generation, char)
        return account, generation, char

    def test_foreground_attach_uses_owned_position_and_rebind_keeps_short_budget(self):
        account, generation, character = self.attach("AttachBudget")
        character_id = character["id"]
        original_connection = self.store.connection
        transactions = []

        @contextmanager
        def track_connection(**options):
            with original_connection(**options) as db:
                tracked = Mock(wraps=db, info=db.info)
                transactions.append(tracked)
                yield tracked

        with (
            patch.object(
                self.store, "connection", side_effect=track_connection
            ) as connect,
            patch.object(self.store, "character", wraps=self.store.character) as load,
        ):
            attached = self.buffer.attach(account, generation, character)
            self.assertEqual(attached["name"], character["name"])
            connect.assert_called_once_with()
            load.assert_not_called()
            statements = [
                item.args[0] for item in transactions[0].execute.call_args_list
            ]
            self.assertEqual(len(statements), 2)
            self.assertTrue(statements[0].endswith("FOR UPDATE"))
            self.assertTrue(
                statements[1].startswith(
                    "SELECT c.map_id,c.instance_id,c.x,c.y,c.z,c.direction "
                )
            )

            rebound = self.buffer.rebind_selected(account, generation, character_id)
            for field in (
                "id",
                "name",
                "map_id",
                "instance_id",
                "x",
                "y",
                "z",
                "direction",
            ):
                self.assertEqual(rebound[field], attached[field])
            self.assertEqual(connect.call_args, call(timeout=0.25))
            load.assert_called_once_with(account, character_id, transactions[1])
            self.assertEqual(
                transactions[1].execute.call_args_list[:2],
                [
                    call("SET LOCAL lock_timeout = '250ms'"),
                    call("SET LOCAL statement_timeout = '1000ms'"),
                ],
            )

            with self.assertRaises(PositionBaselineChanged):
                self.buffer.attach(
                    account, generation, dict(character, x=character["x"] + 1)
                )
            with original_connection() as db:
                db.execute(
                    "UPDATE characters SET deleted_at=now() WHERE id=%s",
                    (character_id,),
                )
            with self.assertRaisesRegex(ValueError, "Personaje no encontrado"):
                self.buffer.attach(account, generation, character)
            self.assertEqual(load.call_count, 1)

    def test_many_moves_one_batch_and_exact_final_position(self):
        a, g, c = self.attach("One")
        original = dict(c)
        for i in range(100):
            end = {k: c[k] for k in ("x", "y", "z")}
            end["x"] += 1
            c = self.buffer.move(a, g, c["id"], c, end)
        self.assertEqual(self.store.character(a, c["id"])["x"], original["x"])
        self.assertEqual(self.buffer.flush(), 1)
        self.assertEqual(self.store.character(a, c["id"])["x"], c["x"])
        self.assertEqual(self.buffer.flush(), 0)
        self.buffer.release(a, g, c["id"])

    def test_direction_is_buffered_with_walk_and_flushed_once(self):
        a, g, char = self.attach("Direction")
        current = char
        with patch.object(
            self.store,
            "connection",
            side_effect=AssertionError(
                "movement direction must stay in the position buffer"
            ),
        ):
            for direction in range(8):
                current = self.buffer.move(
                    a,
                    g,
                    char["id"],
                    current,
                    {
                        **{k: current[k] for k in ("x", "y", "z")},
                        "direction": direction,
                    },
                )
        self.assertEqual(7, current["direction"])
        self.assertEqual(3, self.store.character(a, char["id"])["direction"])
        self.assertEqual(
            1, self.buffer.flush(account_id=a, generation=g, character_id=char["id"])
        )
        reopened = self.reopen()
        self.assertEqual(7, reopened.character(a, char["id"])["direction"])

    def test_invalid_buffered_direction_does_not_change_dirty_entry(self):
        a, g, char = self.attach("BadDirection")
        current = self.buffer.move(
            a,
            g,
            char["id"],
            char,
            {**{k: char[k] for k in ("x", "y", "z")}, "direction": 6},
        )
        entry = self.buffer.entries[(a, g, char["id"])]
        before = dict(entry["current"])
        for direction in (True, -1, 8):
            with self.subTest(direction=direction), self.assertRaisesRegex(
                ValueError, "direction"
            ):
                self.buffer.move(
                    a,
                    g,
                    char["id"],
                    current,
                    {
                        **{k: current[k] for k in ("x", "y", "z")},
                        "direction": direction,
                    },
                )
            self.assertEqual(before, self.buffer.entries[(a, g, char["id"])]["current"])

    def test_manual_orientation_write_conflicts_with_unflushed_walk_direction_cas(self):
        from wakfu_server.world_orientation import save

        a, g, char = self.attach("DirectionCas")
        current = self.buffer.move(
            a,
            g,
            char["id"],
            char,
            {
                **{k: char[k] for k in ("x", "y", "z")},
                "x": char["x"] + 1,
                "direction": 6,
            },
        )
        save(self.store, a, g, char["id"], 4)
        with self.assertRaisesRegex(ValueError, "CAS conflict"):
            self.buffer.flush(account_id=a, generation=g, character_id=char["id"])
        self.assertTrue(self.buffer.entries[(a, g, char["id"])]["dirty"])
        saved = self.store.character(a, char["id"])
        self.assertEqual((char["x"], 4), (saved["x"], saved["direction"]))
        self.assertEqual((char["x"] + 1, 6), (current["x"], current["direction"]))

    def test_stale_generation_cannot_write_or_erase_replacement(self):
        a, g, c = self.attach("One")
        end = {k: c[k] for k in ("x", "y", "z")}
        end["x"] += 1
        self.buffer.move(a, g, c["id"], c, end)
        self.store.begin_session(a)
        self.assertEqual(self.buffer.flush(), 0)
        self.assertEqual(self.buffer.evictions, [(a, g, c["id"])])
        self.assertEqual(self.store.character(a, c["id"])["x"], c["x"])
        self.live.remove((a, g, c["id"]))
        self.buffer.release(a, g, c["id"], discard_stale=True)

    def test_account_conflict_keeps_pending_without_rolling_back_healthy_account(self):
        a, g, c = self.attach("One")
        b, h, d = self.attach("Two")
        for account, gen, char in ((a, g, c), (b, h, d)):
            self.buffer.move(
                account,
                gen,
                char["id"],
                char,
                {**{k: char[k] for k in ("x", "y", "z")}, "x": char["x"] + 1},
            )
        self.store.move(
            b, h, d["id"], d, {**{k: d[k] for k in ("x", "y", "z")}, "y": d["y"] + 1}
        )
        with self.assertRaisesRegex(ValueError, "CAS conflict"):
            self.buffer.flush()
        self.assertEqual(self.store.character(a, c["id"])["x"], c["x"] + 1)
        self.assertFalse(self.buffer.entries[(a, g, c["id"])]["dirty"])
        self.assertTrue(self.buffer.entries[(b, h, d["id"])]["dirty"])
        self.assertEqual(self.buffer.flush(account_id=a, generation=g), 0)

    def test_transition_barrier_and_health_merge_preserve_authoritative_position(self):
        a, g, c = self.attach("One")
        end = {k: c[k] for k in ("x", "y", "z")}
        end["x"] += 1
        current = self.buffer.move(a, g, c["id"], c, end)
        refreshed = {**c, "hp": 1}
        current = self.buffer.merge(a, g, refreshed)
        self.assertEqual(current["x"], end["x"])
        self.assertEqual(current["hp"], 1)
        destination = {k: current[k] for k in ("map_id", "instance_id", "x", "y", "z")}
        destination["map_id"] = 527
        with self.assertRaises(ValueError):
            self.store.transition_map(a, g, c["id"], current, destination)
        self.buffer.flush(account_id=a, generation=g, character_id=c["id"])
        moved = self.store.transition_map(a, g, c["id"], current, destination)
        self.buffer.release(a, g, c["id"])
        self.buffer.attach(a, g, moved)
        self.assertEqual(moved["map_id"], 527)

    def test_stale_account_does_not_poison_other_accounts_batch(self):
        a, g, c = self.attach("One")
        b, h, d = self.attach("Two")
        for account, gen, char in ((a, g, c), (b, h, d)):
            self.buffer.move(
                account,
                gen,
                char["id"],
                char,
                {**{k: char[k] for k in ("x", "y", "z")}, "x": char["x"] + 1},
            )
        self.store.begin_session(a)
        self.assertEqual(self.buffer.flush(), 1)
        self.assertEqual(self.store.character(b, d["id"])["x"], d["x"] + 1)
        self.assertEqual(self.store.character(a, c["id"])["x"], c["x"])
        self.assertEqual(self.buffer.evictions, [(a, g, c["id"])])

    def test_own_bag_session_keeps_outside_position_durable(self):
        from wakfu_server.haven_bag import HavenBagSession

        a, g, c = self.attach("One")
        current = self.buffer.move(
            a, g, c["id"], c, {**{k: c[k] for k in ("x", "y", "z")}, "x": c["x"] + 1}
        )
        self.buffer.flush(account_id=a, generation=g, character_id=c["id"])
        bag = HavenBagSession(current)
        inside = dict(bag.inside)
        self.assertEqual(inside["map_id"], 9)
        self.assertEqual(self.store.character(a, c["id"])["x"], current["x"])
        self.assertEqual(bag.leave(inside)["x"], current["x"])

    def test_health_transaction_and_buffered_move_do_not_restore_old_hp(self):
        from wakfu_server import health_store

        a, g, c = self.attach("One")
        c = health_store.initialize(self.store, a, g, c["id"], coefficient=0)
        self.buffer.merge(a, g, c)
        current = self.buffer.move(
            a, g, c["id"], c, {**{k: c[k] for k in ("x", "y", "z")}, "x": c["x"] + 1}
        )
        refreshed = health_store.sync(
            self.store, a, g, c["id"], c["hp"], c["hp"] - 5, coefficient=0
        )
        current.update(hp=refreshed["hp"], max_hp=refreshed["max_hp"])
        self.buffer.merge(a, g, current)
        latest = self.buffer.move(
            a,
            g,
            c["id"],
            current,
            {**{k: current[k] for k in ("x", "y", "z")}, "x": current["x"] + 1},
        )
        self.assertEqual(latest["hp"], c["hp"] - 5)
        self.buffer.flush()
        saved = self.store.character(a, c["id"])
        self.assertEqual(saved["hp"], latest["hp"])
        self.assertEqual(saved["x"], latest["x"])
