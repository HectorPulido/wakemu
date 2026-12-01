import struct
import unittest
from contextlib import nullcontext
from threading import Event, Thread
from types import SimpleNamespace
from unittest.mock import Mock

from wakfu_server.application.transport import Connection, MAX_PENDING_MOVEMENTS


def frame(opcode, body):
    return struct.pack(">IH", 6 + len(body), opcode) + body


class MovementTransportBatchTests(unittest.TestCase):
    def setUp(self):
        self.scheduled = []
        self.events = []
        self.socket = Mock()
        self.socket.sendall.side_effect = lambda data: self.events.append(
            ("write", data)
        )
        runtime = SimpleNamespace(
            PROFILER=SimpleNamespace(span=lambda _name: nullcontext()),
            record=Mock(),
        )
        self.connection = Connection(self.socket, runtime=runtime)
        self.first = frame(13852, b"first move")
        self.second = frame(13852, b"second move")

    def queue(self, data, name):
        return self.connection.queue_movement(
            data, self.scheduled.append, lambda: self.events.append(("sent", name))
        )

    def run_scheduled(self):
        while self.scheduled:
            self.scheduled.pop(0)()

    def test_scheduled_drain_writes_moves_together_and_confirms_after_write(self):
        self.queue(self.first, "first")
        self.queue(self.second, "second")

        self.assertEqual(len(self.scheduled), 1)
        self.assertEqual(self.events, [])
        self.run_scheduled()
        self.assertEqual(
            self.events,
            [
                ("write", self.first + self.second),
                ("sent", "first"),
                ("sent", "second"),
            ],
        )

    def test_committed_fanout_can_enqueue_while_the_socket_writer_is_busy(self):
        enqueued = Event()

        def queue_from_world():
            if self.connection.try_queue_movement(
                self.first, self.scheduled.append, lambda: None
            ):
                enqueued.set()

        thread = Thread(target=queue_from_world)
        try:
            with self.connection.write_lock:
                thread.start()
                self.assertTrue(enqueued.wait(1))
                self.socket.sendall.assert_not_called()
        finally:
            thread.join()
        self.run_scheduled()
        self.socket.sendall.assert_called_once_with(self.first)

    def test_combat_send_flushes_prior_moves_before_publishing_native_fight(self):
        combat = frame(12847, struct.pack(">i", 501))
        self.queue(self.first, "first")
        self.queue(self.second, "second")

        self.connection.sendall(combat)
        self.run_scheduled()

        self.assertEqual(
            b"".join(call.args[0] for call in self.socket.sendall.call_args_list),
            self.first + self.second + combat,
        )
        self.assertEqual(
            [value for event, value in self.events if event == "sent"],
            ["first", "second"],
        )
        self.assertEqual(self.connection.native_fight_id, 501)

    def test_failed_socket_write_never_confirms_queued_moves(self):
        self.queue(self.first, "first")
        self.queue(self.second, "second")
        self.socket.sendall.side_effect = BrokenPipeError("closed peer")

        self.run_scheduled()

        self.socket.sendall.assert_called_once_with(self.first + self.second)
        self.socket.shutdown.assert_called_once()
        self.assertEqual(self.events, [])

    def test_queue_cap_flushes_in_order_with_one_scheduled_drain(self):
        for index in range(MAX_PENDING_MOVEMENTS):
            self.queue(self.first, index)
        self.socket.sendall.assert_not_called()
        self.assertEqual(len(self.scheduled), 1)

        self.queue(self.second, "overflow")

        self.socket.sendall.assert_called_once_with(self.first * MAX_PENDING_MOVEMENTS)
        self.assertEqual(len(self.scheduled), 1)
        self.run_scheduled()
        self.assertEqual(
            self.events,
            [
                ("write", self.first * MAX_PENDING_MOVEMENTS),
                *(("sent", index) for index in range(MAX_PENDING_MOVEMENTS)),
                ("write", self.second),
                ("sent", "overflow"),
            ],
        )

    def test_existing_schedule_can_flush_moves_ordered_after_a_normal_frame(self):
        ordinary = frame(13848, b"ordinary packet")
        self.queue(self.first, "first")
        self.connection.sendall(ordinary)
        self.queue(self.second, "second")

        self.assertEqual(len(self.scheduled), 1)
        self.run_scheduled()
        self.assertEqual(
            b"".join(call.args[0] for call in self.socket.sendall.call_args_list),
            self.first + ordinary + self.second,
        )
        self.assertEqual(
            [value for event, value in self.events if event == "sent"],
            ["first", "second"],
        )

    def test_scheduler_shutdown_flushes_synchronously_and_can_schedule_again(self):
        stopped_scheduler = Mock(side_effect=RuntimeError("executor stopped"))
        self.connection.queue_movement(
            self.first, stopped_scheduler, lambda: self.events.append(("sent", "first"))
        )
        self.assertEqual(self.events, [("write", self.first), ("sent", "first")])

        self.queue(self.second, "second")
        self.assertEqual(len(self.scheduled), 1)
        self.run_scheduled()
        self.assertEqual(self.events[-2:], [("write", self.second), ("sent", "second")])


if __name__ == "__main__":
    unittest.main()
