"""The Misty Isle story entrance reuses one native dungeon landing."""

from contextlib import nullcontext
from unittest import TestCase
from unittest.mock import Mock, patch

from wakfu_server import generic_transports, misty_isle_archive_campaign as campaign


class MistyIsleArchiveCampaignTests(TestCase):
    def test_temple_story_entrance_reuses_template_189_landing(self):
        native = generic_transports.source(1401, 34978)
        target = next(
            row for row in native["destinations"] if row["destination_id"] == 4682
        )
        self.assertEqual(target["cyZ"], 189)
        owner = dict(id=7, account_id=2, map_id=1401, instance_id=0, x=-72, y=-205, z=0)
        db, store = Mock(), Mock()
        db.execute.return_value.fetchone.return_value = None

        with patch.object(campaign.storage, "record_event") as receipt:
            self.assertEqual(
                campaign._temple_route(db, store, owner, "temple"),
                dict(
                    map_id=1416,
                    instance_id=0,
                    x=12,
                    y=12,
                    z=-80,
                    direction=target["direction"],
                ),
            )
            receipt.assert_called_once_with(
                db, 7, campaign.TEMPLE_RECEIPT, dict(source=34978, destination=4682)
            )
        self.assertEqual(generic_transports.source(1401, 34978), native)

        for wrong_context in (-1, 190):
            amended = dict(
                native,
                destinations=[
                    dict(row, cyZ=wrong_context)
                    if row["destination_id"] == 4682
                    else row
                    for row in native["destinations"]
                ],
            )
            with (
                self.subTest(cyZ=wrong_context),
                patch.object(generic_transports, "source", return_value=amended),
                patch.object(campaign.storage, "record_event") as receipt,
            ):
                with self.assertRaisesRegex(
                    ValueError, "temple destination is unavailable"
                ):
                    campaign._temple_route(db, store, owner, "temple")
                receipt.assert_not_called()

    def test_completed_expedition_can_revisit_temple_and_lift_with_its_proof(self):
        journal = dict(running=[], completed=[5335], objectives=[11280])
        db, store = Mock(), Mock()
        store.connection.return_value = nullcontext(db)
        db.execute.return_value.fetchone.return_value = {"exists": True}

        for command, site, landing in (
            ("temple", campaign.TEMPLE_GATE, (1416, 12, 12, -80)),
            ("lift", campaign.LIFT, (1416, -10, -19, -8)),
        ):
            owner = dict(
                id=7,
                account_id=2,
                instance_id=0,
                **dict(zip(("map_id", "x", "y", "z"), site)),
            )
            store.character.return_value = owner
            with (
                self.subTest(command=command),
                patch.object(campaign, "_idle"),
                patch.object(campaign.storage, "load_locked", return_value=journal),
                patch.object(campaign.storage, "record_event") as record,
                patch.object(
                    campaign.mission_transport,
                    "public_transition_locked",
                    return_value=(owner, []),
                ) as step,
            ):
                campaign.receive(
                    store,
                    2,
                    "lease",
                    owner,
                    f"!supplies expedition {command}",
                    loaded=True,
                    blocked=False,
                )
                step.assert_called_once()
                destination = step.call_args.args[-1]
                self.assertEqual(
                    tuple(destination[key] for key in ("map_id", "x", "y", "z")),
                    landing,
                )
                self.assertEqual(destination["instance_id"], 0)
                self.assertEqual(
                    db.execute.call_args.args[-1], (7, campaign.TEMPLE_RECEIPT)
                )
                record.assert_not_called()

        with (
            patch.object(campaign, "_idle"),
            patch.object(
                campaign.mission_transport, "public_transition_locked"
            ) as step,
            patch.object(campaign.storage, "load_locked", return_value=journal) as load,
        ):
            db.execute.return_value.fetchone.return_value = None
            with self.assertRaisesRegex(ValueError, "marked temple entrance"):
                campaign.receive(
                    store,
                    2,
                    "lease",
                    owner,
                    "!supplies expedition lift",
                    loaded=True,
                    blocked=False,
                )
            load.return_value = dict(journal, objectives=[])
            with self.assertRaisesRegex(ValueError, "preceding expedition work"):
                campaign.receive(
                    store,
                    2,
                    "lease",
                    owner,
                    "!supplies expedition lift",
                    loaded=True,
                    blocked=False,
                )
            step.assert_not_called()
