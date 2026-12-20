"""Coalesce adjacent area proofs only across a plain actor lookup."""

import unittest
from unittest.mock import patch

from wakfu_server import combat_ordinary_events as events
from wakfu_server import combat_summon_initialization as summons
from wakfu_server.combat_retained_collections import OwnedMap
from wakfu_server.combat_state import Fight


class AreaRecipientLookupTests(unittest.TestCase):
    def setUp(self):
        self.fight = object.__new__(Fight)
        self.fight.actors = {7: object(), -7: object()}

    def test_custom_lookup_and_construction_retain_the_second_check(self):
        plain = events._plain_actor_lookup
        self.assertTrue(plain(self.fight))
        for module, name in (
            (events, "native_actor"),
            (events, "_pure_area_recipient_read"),
            (summons, "detached_actor"),
        ):
            with self.subTest(name=name), patch.object(module, name) as callback:
                self.assertFalse(plain(self.fight))
                callback.assert_not_called()
        token = summons._construction.set((object(),))
        try:
            self.assertFalse(plain(self.fight))
        finally:
            summons._construction.reset(token)
        self.assertTrue(plain(self.fight))

    def test_opaque_actor_maps_and_instance_overrides_decline_reuse(self):
        class CustomActors(dict):
            def get(self, key):
                raise AssertionError("must not invoke an opaque actor provider")

        self.fight.actors = CustomActors(self.fight.actors)
        self.assertFalse(events._plain_actor_lookup(self.fight))
        self.fight.actors = {"7": object()}
        self.assertFalse(events._plain_actor_lookup(self.fight))
        self.fight.actors = OwnedMap(self.fight, "actors")
        self.assertTrue(events._plain_actor_lookup(self.fight))
        self.fight.actors.get = lambda key: None
        self.assertFalse(events._plain_actor_lookup(self.fight))
