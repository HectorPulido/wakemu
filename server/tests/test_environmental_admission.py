"""Owned regional events wait for a playable population before enrollment."""

import unittest
from unittest.mock import Mock, patch

from wakfu_server.objectives import environmental_admission as admission
from wakfu_server.objectives import environmental_group_population as groups
from wakfu_server.objectives import environmental_resource_population as resources
from wakfu_server.objectives import environmental_storage as storage


class EnvironmentalAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(admission._retry.cache_clear)
        self.event = dict(
            instance_id=42,
            started_at_ms=700,
            map_id=1,
            region_id=2,
            profile_key="owned",
            version=1,
            state="active",
        )
        self.profile = dict(
            family="resource_collect", minimum_contribution=5, native_scenario_id=-123
        )
        self.db = Mock()
        self.row = dict(managed=True, born=False, available=False)
        self.db.execute.return_value.fetchone.return_value = self.row

    def prepare(self, now_ms, *, scheduled=True):
        return admission.prepare(
            self.db,
            self.event,
            self.profile,
            groups=object(),
            scheduled=scheduled,
            now_ms=now_ms,
        )

    def test_failed_placement_is_rate_limited_then_yields_empty_slot(self):
        with patch.object(
            resources, "populate", return_value=()
        ) as place, patch.object(storage, "cancel") as cancel:
            for now in [700, 700, 2500, 2700, 6400, 6700, 12699]:
                self.assertIs(self.prepare(now), admission.Admission.WAITING)
            self.assertEqual(place.call_count, 3)
            cancel.assert_not_called()
            self.assertIs(self.prepare(12700), admission.Admission.WAITING)
            cancel.assert_called_once_with(
                self.db, 42, reason="initial_population_unavailable", now_ms=12700
            )

    def test_committed_and_depleted_rosters_override_retry_without_refill(self):
        self.profile["family"] = "monster_destroy"
        with patch.object(groups, "populate", return_value=()) as place, patch.object(
            storage, "cancel"
        ) as cancel:
            self.assertIs(self.prepare(700), admission.Admission.WAITING)
            self.row.update(born=True, available=True)
            self.assertIs(self.prepare(701), admission.Admission.READY)
            self.row.update(available=False)
            self.assertIs(self.prepare(12000), admission.Admission.DEPLETED)
            place.assert_called_once()
            cancel.assert_not_called()

    def test_proposals_and_external_producers_do_not_require_owned_cells(self):
        with patch.object(resources, "populate") as place:
            self.event["state"] = "proposed"
            self.assertIs(self.prepare(600), admission.Admission.READY)
            self.row["managed"] = False
            self.event["state"] = "active"
            self.assertIs(self.prepare(700), admission.Admission.READY)
            place.assert_not_called()
