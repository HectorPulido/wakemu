"""Sufokia cellar authority, public transit and timed quest pickup regressions."""

from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import MagicMock, patch
import struct

from wakfu_server import native_generic_rewards as rewards
from wakfu_server.achievements import sufokia_cellar as cellar, storage


class CellarTests(TestCase):
    def setUp(self):
        self.store = MagicMock()
        self.store.now.return_value = datetime.now(timezone.utc)
        self.db = self.store.connection.return_value.__enter__.return_value
        self.journal = dict(
            running=[4285, 4295],
            active=[4285, 4295],
            completed=[],
            objectives=[8943, 8944],
        )
        self.owner = dict(
            id=12,
            account_id=7,
            map_id=1135,
            instance_id=0,
            x=-49,
            y=25,
            z=-63,
            quest_items=[dict(character_id=12, reference=26368, quantity=1)],
        )
        self.enterContext(
            patch.object(storage, "load_locked", return_value=self.journal)
        )

    def select(self, source, **changes):
        profile = cellar.EXTERIOR if source == cellar.ENTRANCE else cellar.CELLAR
        return cellar._select(
            self.db, self.store, {**self.owner, **changes}, source, profile
        )

    def test_entrance_requires_public_floor_key_and_journal(self):
        for kwargs in [
            dict(quest_items=[]),
            dict(instance_id=12),
            dict(z=-48),
            dict(x=-50),
        ]:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.select(cellar.ENTRANCE, **kwargs)
        self.assertEqual(
            self.select(cellar.ENTRANCE),
            dict(
                direction=5,
                destination=dict(map_id=1154, instance_id=0, x=7571, y=7568, z=0),
            ),
        )
        self.journal["objectives"].remove(8944)
        with self.assertRaises(ValueError):
            self.select(cellar.ENTRANCE)

    def test_door_requires_anvil_and_allows_exact_active_completed_return(self):
        self.owner.update(map_id=1154, x=7570, y=7568, z=0)
        self.assertIsNone(self.select(cellar.ANVIL))
        with self.assertRaises(ValueError):
            self.select(cellar.DOOR, x=7561)
        self.journal["objectives"].append(9427)
        with self.assertRaises(ValueError):
            self.select(cellar.ANVIL)
        self.assertEqual(self.select(cellar.DOOR, x=7561)["destination"]["x"], 7559)
        self.journal.update(running=[4285], completed=[4295])
        self.journal["objectives"].append(8945)
        self.assertEqual(self.select(cellar.DOOR, x=7559)["destination"]["x"], 7561)
        for x in (7560, 7561):
            with self.assertRaises(ValueError):
                self.select(cellar.DOOR, x=x)
        self.journal["active"].remove(4295)
        with self.assertRaises(ValueError):
            self.select(cellar.DOOR, x=7559)

    def test_transport_publication_and_stale_session_guard(self):
        app = MagicMock()
        app.state.body = struct.pack(">qHH", cellar.ENTRANCE, 0, 0)
        app.state.environment_ticket = None
        app.state.character = self.owner
        app.state.account_id = 7
        app.state.generation = 9
        app.environment_blocked.return_value = False
        app.runtime.STORE = self.store
        self.store.character.return_value = dict(self.owner, z=-48)
        destination = dict(map_id=1154, instance_id=0, x=7571, y=7568, z=0)
        with patch("wakfu_server.simple_item_actions._idle"), patch.object(
            cellar.mission_transport,
            "public_transition_locked",
            return_value=(destination, [123]),
        ) as transition:
            with self.assertRaises(ValueError):
                cellar.handle(app)
            transition.assert_not_called()
            self.store.character.return_value = self.owner
            self.assertTrue(cellar.handle(app))
            transition.assert_called_once_with(
                self.db, self.store, 7, 9, self.owner, destination
            )
            publish = app.publish_public_transport
            publish.assert_called_once()
            publish.call_args.kwargs["before_bootstrap"]()
            app.publish_settled_quest_packets.assert_called_once_with([123])
            app.state.body += b"\0"
            self.assertFalse(cellar.handle(app))

    def test_timed_source_guards_and_dungeon_final_win(self):
        for reference, item, effects in [
            (31365, 26368, [(3166, 1, []), (3167, 12, ["26368", "1"])]),
            (31688, 26369, [(3173, 12, ["26369", "1"])]),
            (31479, 26583, [(3171, 12, ["26583", "1"])]),
        ]:
            scene = 1250 if reference == 31479 else 1154
            self.assertTrue(rewards.timed_fixed_source(scene, reference, 1000, effects))
            self.assertFalse(rewards.timed_fixed_source(scene, reference, 999, effects))
            self.assertFalse(
                rewards.timed_fixed_source(scene, reference, 1000, effects[:-1])
            )
            term = f"GetItemQuantity({item}) == 0"
            self.assertTrue(
                rewards._positive_inventory_guard(
                    f"not IsAchievementObjectiveComplete(8945) and {term}", item
                )
            )
            self.assertFalse(
                rewards._positive_inventory_guard(
                    f"not IsAchievementObjectiveComplete(8945) or {term}", item
                )
            )
        self.owner.update(map_id=1154)
        rewards._timed_stage_ready(self.db, self.owner, 31365, 9)
        with self.assertRaises(ValueError):
            rewards._timed_stage_ready(self.db, self.owner, 31688, 9)
        self.journal["objectives"].append(9427)
        rewards._timed_stage_ready(self.db, self.owner, 31688, 9)
        self.owner.update(map_id=1250, instance_id=5)
        self.journal.update(running=[4285, 4509], objectives=[11681])
        self.db.execute.return_value.fetchone.return_value = None
        with self.assertRaises(ValueError):
            rewards._timed_stage_ready(self.db, self.owner, 31479, 9)
        self.db.execute.return_value.fetchone.return_value = {"won": True}
        rewards._timed_stage_ready(self.db, self.owner, 31479, 9)
        self.assertEqual(
            self.db.execute.call_args.args[1],
            (5, 12, 7, 9, "native_dungeon_144", 144, 147, 1250, 1208, 31685, 4021),
        )
        self.journal["objectives"].append(9255)
        with self.assertRaises(ValueError):
            rewards._timed_stage_ready(self.db, self.owner, 31479, 9)
