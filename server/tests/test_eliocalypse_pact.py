"""Eliocalypse pledge guards and ordinary owned victory evidence."""

from types import SimpleNamespace
import struct
import unittest
from unittest.mock import Mock, patch

from wakfu_server.achievements import eliocalypse_pact as pact
from wakfu_server.achievements import source_quest_encounters as source
from wakfu_server.application import source_quest_encounter_dispatch as dispatch


class EliocalypsePactTests(unittest.TestCase):
    def setUp(self):
        self.row = next(
            row for row in source._all_bindings() if row["id"] == pact.BINDING
        )
        self.document = source._document_for(self.row)
        self.digest = source.digest(self.document)
        self.character = dict(
            id=7, account_id=2, level=215, map_id=pact.MAP, instance_id=0
        )
        self.pledge = pact.evidence(self.character, self.digest)
        self.state = dict(
            objectives=[10288],
            running=[pact.QUEST],
            active=[pact.QUEST],
            completed=[4830],
            active_periods={},
            active_unknown=[],
        )
        self.db = Mock()
        self.store = Mock()

    def test_exact_statue_request_and_native_eligibility_plus_durable_pledge(self):
        self.assertTrue(
            source.recognizes(pact.MAP, struct.pack(">qHH", pact.STATUE, 0, 0))
        )
        self.assertFalse(
            source.recognizes(pact.MAP, struct.pack(">qHH", pact.STATUE, 0, 1))
        )
        self.assertFalse(
            source.recognizes(1297, struct.pack(">qHH", pact.STATUE, 0, 0))
        )
        self.db.execute.side_effect = lambda sql, params: Mock(
            fetchone=lambda: (
                {"data": {"native": self.document["definitions"][0]}}
                if "native_quest_metadata_definitions" in sql
                else None
            )
        )
        pledge_stage = dict(self.row, objective_id=pact.PLEDGE_OBJECTIVE)
        with patch.object(source.storage, "load_locked", return_value=self.state):
            self.assertIsNotNone(
                source._eligible(self.db, self.store, self.character, pledge_stage)
            )
            self.assertIsNone(
                source._eligible(
                    self.db, self.store, dict(self.character, level=214), pledge_stage
                )
            )
            self.state["objectives"].clear()
            self.assertIsNone(
                source._eligible(self.db, self.store, self.character, pledge_stage)
            )
            self.state["objectives"] = [10288, pact.PLEDGE_OBJECTIVE]
            self.assertIsNone(
                source._eligible(self.db, self.store, self.character, self.row)
            )
            with patch.object(pact, "active", return_value=True):
                self.assertIsNotNone(
                    source._eligible(self.db, self.store, self.character, self.row)
                )

    def test_actual_click_records_the_pledge_and_presents_manual_attack(self):
        target = dict(id=-100, x=-32, y=-46, z=2)
        offer = dict(
            character=self.character, target=target, scene_packet=(12608, b"group")
        )
        with (
            patch.object(pact, "active", return_value=False),
            patch.object(source, "_eligible", side_effect=[None, True]),
            patch.object(
                source, "_advance", return_value=[(12962, b"progress")]
            ) as advance,
            patch.object(source, "_finish_action", return_value=offer),
        ):
            result = pact.interact(
                self.db, self.store, Mock(), self.character, self.row
            )
        self.assertEqual(
            advance.call_args.args[3]["objective_id"], pact.PLEDGE_OBJECTIVE
        )
        self.assertEqual(
            advance.call_args.kwargs, dict(event_key=pact.RECEIPT, evidence=self.pledge)
        )
        self.assertTrue(result["manual_attack"])
        self.assertEqual(
            result["packets"][:2],
            [
                (12088, struct.pack(">BhqI", 3, 33, self.character["id"], 0)),
                (12962, b"progress"),
            ],
        )
        session = Mock()
        session.state = SimpleNamespace(connection=object(), service=object())
        dispatch._apply(session, result)
        self.assertFalse(hasattr(session.state, "pending_guardian_attack"))
        session.runtime.send.assert_called_once_with(
            session.state.connection, session.state.service, 12608, b"group"
        )

    def test_existing_objective_enrolls_at_statue_without_granting_it_again(self):
        target = dict(id=-100, x=-32, y=-46, z=2)
        offer = dict(character=self.character, target=target)
        with (
            patch.object(pact, "active", return_value=False),
            patch.object(source, "_eligible", return_value=True),
            patch.object(source, "_advance") as advance,
            patch.object(pact.storage, "record_event", return_value=True) as receipt,
            patch.object(source, "_finish_action", return_value=offer),
        ):
            pact.interact(self.db, self.store, Mock(), self.character, self.row)
        receipt.assert_called_once_with(self.db, 7, pact.RECEIPT, self.pledge)
        advance.assert_not_called()

    def test_private_fight_marker_uses_exact_owned_group_receipt(self):
        group_key = (pact.MAP, 0, 800)
        members = [{"id": -100, "ref": self.row["roster"][0]["reference"]}]
        self.db.execute.return_value.fetchone.return_value = dict(
            payload=dict(
                schema=source.SCHEMA,
                owner=7,
                binding=pact.BINDING,
                group_key=list(group_key),
                members=members,
            )
        )
        self.assertTrue(pact.owns_group(self.db, self.character, members, group_key))
        self.assertFalse(
            pact.owns_group(self.db, dict(self.character, id=8), members, group_key)
        )
        self.assertFalse(
            pact.owns_group(self.db, self.character, members, (pact.MAP, 0, 801))
        )

    def test_settlement_checks_real_deaths_winner_receipt_and_current_pledge(self):
        enemy = SimpleNamespace(controlled=False, team=1, hp=0)
        owner = SimpleNamespace(
            controlled=True, team=0, owner_id=2, pve_withdrawn=False
        )
        originals = [dict(id=-100, ref=self.row["roster"][0]["reference"])]
        fight = SimpleNamespace(
            id=444,
            phase="finished",
            winner=0,
            actors={7: owner, -100: enemy},
            events=[dict(kind="death", actor_id=-100)],
        )
        admission = dict(
            schema=source.SCHEMA,
            owner=7,
            binding=pact.BINDING,
            source_sha256=self.digest,
            members=originals,
            fight_id=fight.id,
            group_key=[pact.MAP, 0, 800],
        )

        def lookup(sql, params):
            if "combat_groups" in sql:
                payload = dict(status="defeated", members=originals)
            elif "combat_fight_participants" in sql:
                payload = dict(status="finished", team=0)
            else:
                payload = dict(
                    payload=(
                        admission
                        if params[1].startswith("quest-source-fight:")
                        else self.pledge
                    )
                )
            return Mock(fetchone=lambda: payload)

        self.db.execute.side_effect = lookup
        with (
            patch(
                "wakfu_server.combat_test_commands.administrative_victory",
                return_value=True,
            ) as administrative,
            patch.object(source, "_advance", return_value=[(1, b"victory")]) as advance,
        ):
            self.assertEqual(
                source.settle(self.db, self.store, self.character, fight, originals), []
            )
            administrative.return_value = False
            owner.pve_withdrawn = True
            self.assertEqual(
                source.settle(self.db, self.store, self.character, fight, originals), []
            )
            owner.pve_withdrawn = False
            fight.events.clear()
            with self.assertRaisesRegex(ValueError, "real original enemy deaths"):
                source.settle(self.db, self.store, self.character, fight, originals)
            fight.events.append(dict(kind="death", actor_id=-100))
            real_pledge = self.pledge
            self.pledge = dict(self.pledge, owner=88)
            with self.assertRaisesRegex(ValueError, "active owned pledge"):
                source.settle(self.db, self.store, self.character, fight, originals)
            self.pledge = real_pledge
            self.assertEqual(
                source.settle(self.db, self.store, self.character, fight, originals),
                [(1, b"victory")],
            )
        advance.assert_called_once()
        self.assertEqual(
            advance.call_args.args[3]["objective_id"], pact.VICTORY_OBJECTIVE
        )
        self.assertEqual(advance.call_args.kwargs["evidence"]["fight_id"], fight.id)
