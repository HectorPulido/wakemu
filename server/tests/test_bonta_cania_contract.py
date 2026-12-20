"""Cania Plains contract sources and owned storeroom read receipts."""

from contextlib import nullcontext
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wakfu_server import brakmar_sidimote_sources as sources
from wakfu_server.achievements import scoped_combat_missions, source_quest_encounters


class CaniaContractTests(unittest.TestCase):
    def test_native_hunt_and_inspection_are_scoped_to_the_child(self):
        rule = next(
            s
            for s in scoped_combat_missions.declarations()["scopes"]
            if s["quest_id"] == 4693
        )
        self.assertEqual((9708, 715), (rule["objective_id"], rule["variable_id"]))
        roster = [
            dict(id=1, ref=4760, x=-35, y=115),
            dict(id=2, ref=4760, x=94, y=21),
            dict(id=3, ref=4888, x=-34, y=115),
        ]
        from wakfu_server import monsters, territory_cells

        for instance, expected in ((0, ((1, 4760),)), (11, ())):
            self.assertEqual(
                expected,
                scoped_combat_missions.qualifying_kills(
                    rule,
                    roster,
                    [(m["id"], m["ref"]) for m in roster],
                    dict(map_id=1136, instance_id=instance),
                    region_at=territory_cells.region_at,
                    family_of=lambda ref: monsters.reference(ref)["family_id"],
                ),
            )
        source = next(
            row
            for doc in source_quest_encounters.registered_documents()
            for row in doc["bindings"]
            if row["source"]["id"] == 32165
        )
        self.assertEqual(
            (4693, 9709, 4000, "gather"),
            tuple(
                source[k]
                for k in ("quest_id", "objective_id", "native_occupation_ms", "mode")
            ),
        )

    def test_read_requires_original_actor_scene_door_and_prior_step(self):
        for map_id, instance, source, point, quest, prior in (
            (1211, 0, 32166, (8468, 8470, 0), 4693, 9709),
            (911, 19, 32152, (-60, -100, 0), 4692, 9703),
        ):
            actor = dict(
                id=21,
                account_id=15,
                map_id=map_id,
                instance_id=instance,
                **dict(zip("xyz", point)),
            )
            state = SimpleNamespace(
                character=actor,
                generation=7,
                account_id=15,
                loaded=True,
                environment_ticket=None,
                body=struct.pack(">qHH", source, 0, 0),
            )
            session = Mock(state=state)
            session.environment_blocked.return_value = False
            runtime = session.runtime
            runtime.POSITIONS.account_barrier.return_value = nullcontext()
            db = Mock()
            runtime.STORE.connection.return_value = nullcontext(db)
            runtime.STORE.character.return_value = actor
            progress = {"running": [quest], "objectives": []}
            self.assertIsNone(sources.read_request(map_id, state.body[:-1]))
            self.assertIsNone(
                sources.read_request(map_id, struct.pack(">qHH", source, 1, 0))
            )
            with (
                patch.object(sources.storage, "load_locked", return_value=progress),
                patch.object(sources, "_idle"),
                patch.object(
                    sources.mission_toolkit, "settle", return_value=[(13832, b"")]
                ) as settle,
            ):
                db.execute.return_value.fetchone.return_value = {"ok": 1}
                sources.handle_read(session)
                progress["objectives"].append(prior)
                runtime.STORE.character.return_value = dict(actor, z=point[2] + 1)
                sources.handle_read(session)
                runtime.STORE.character.return_value = dict(actor, instance_id=23)
                sources.handle_read(session)
                runtime.STORE.character.return_value = actor
                if instance:
                    db.execute.return_value.fetchone.return_value = None
                    sources.handle_read(session)
                    self.assertEqual((19, 21), db.execute.call_args.args[1])
                    db.execute.return_value.fetchone.return_value = {"ok": 1}
                settle.assert_not_called()
                self.assertTrue(sources.handle_read(session))
                settle.assert_called_once()
                self.assertEqual(source, settle.call_args.kwargs["reference"])
                self.assertEqual(
                    "generic_action_completed", settle.call_args.kwargs["kind"]
                )
                session.publish_settled_quest_packets.assert_called_once_with(
                    [(13832, b"")]
                )
