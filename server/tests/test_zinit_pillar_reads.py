"""Independent ordered and unordered board reads on the selected public map."""

from contextlib import nullcontext
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wakfu_server import brakmar_sidimote_sources as sources


class ZinitPillarTests(unittest.TestCase):
    def test_independent_pillars_require_real_source_and_committed_approach(self):
        actor = dict(id=7, account_id=4, map_id=1122, instance_id=0)
        state = SimpleNamespace(
            character=actor,
            loaded=True,
            account_id=4,
            generation=2,
            environment_ticket=None,
        )
        session = Mock(state=state)
        session.environment_blocked.return_value = False
        session.runtime.POSITIONS.account_barrier.return_value = nullcontext()
        store = session.runtime.STORE
        store.connection.return_value = nullcontext(Mock())
        progress = {"running": [], "objectives": []}
        with (
            patch.object(sources.storage, "load_locked", return_value=progress),
            patch.object(sources, "_idle"),
            patch.object(
                sources.mission_toolkit, "settle", return_value=[(13832, b"")]
            ) as settle,
        ):
            for map_id, quest, ref, step, x, y in (
                (1122, 3575, 27969, 7450, 12, -70),
                (1122, 3575, 27966, 7447, 11, 9),
                (1122, 3575, 27968, 7449, -4, -39),
                (1122, 3575, 27967, 7448, 31, -37),
                (504, 3727, 18214, 7740, 23, -25),
            ):
                state.body = struct.pack(">qHH", ref, 0, 0)
                self.assertIsNone(sources.read_request(map_id, state.body[:-1]))
                self.assertIsNone(
                    sources.read_request(map_id, struct.pack(">qHH", ref, 0, 1))
                )
                self.assertIsNone(sources.read_request(1137, state.body))
                self.assertEqual(sources.read_request(map_id, state.body)[4], step)
                actor.update(map_id=map_id, x=x, y=y, z=0, instance_id=11)
                self.assertFalse(sources.handle_read(session))
                actor["instance_id"] = 0
                store.character.return_value = actor
                progress["running"] = []
                self.assertTrue(sources.handle_read(session))
                progress["running"] = [quest]
                store.character.return_value = dict(actor, z=3)
                sources.handle_read(session)
                store.character.return_value = dict(actor, x=x + 5)
                sources.handle_read(session)
                settle.assert_not_called()
                store.character.return_value = actor
                self.assertTrue(sources.handle_read(session))
                progress["objectives"].append(step)
                sources.handle_read(session)
                settle.assert_called_once()
                self.assertEqual(settle.call_args.kwargs["reference"], ref)
                self.assertEqual(
                    settle.call_args.kwargs["kind"], "generic_action_completed"
                )
                settle.reset_mock()
        self.assertEqual(session.publish_settled_quest_packets.call_count, 5)
