"""OA synchronization across selection, normal World join and late requests."""
from types import SimpleNamespace
import struct
import unittest
from unittest.mock import Mock, call, patch

from postgres_case import PostgresCase
from wakfu_server import party_dispatch, player_parties
from wakfu_server.application.dispatch_result import DispatchResult
from wakfu_server.application.session_bootstrap_1026 import handle, refresh_at_join
from wakfu_server.application.session_social import SocialSessionMixin
from wakfu_server.application.social_publication import SocialPublication


def session_for(runtime, actor, generation):
    state = SimpleNamespace(
        account_id=actor["account_id"],
        generation=generation,
        character=actor,
        loaded=False,
        connection=SimpleNamespace(),
    )
    return SimpleNamespace(runtime=runtime, state=state)


def join(session):
    state = session.state
    state.loaded = True
    refresh_at_join(
        session.runtime, state.connection, state.generation, state.character
    )


class PartyBootstrapTests(unittest.TestCase):
    def test_malformed_or_cross_account_never_queues_or_refreshes(self):
        runtime = SimpleNamespace(record=Mock(), refresh_party=Mock())
        session = session_for(runtime, dict(account_id=11, id=12), "a")
        self.assertIs(handle(session, b"\x00"), DispatchResult.CONTINUE)
        session.state.account_id = 22
        self.assertIs(handle(session, b""), DispatchResult.CONTINUE)
        self.assertEqual(vars(session.state.connection), {})
        runtime.refresh_party.assert_not_called()
        self.assertEqual(runtime.record.call_count, 2)
        for call in runtime.record.call_args_list:
            self.assertEqual(call.kwargs["event"], "request_rejected")
            self.assertEqual(call.kwargs["opcode"], 1026)

    def test_pending_request_does_not_follow_a_replaced_selection(self):
        runtime = SimpleNamespace(record=Mock(), refresh_party=Mock(return_value=True))
        session = session_for(runtime, dict(account_id=11, id=12), "a")
        self.assertIs(handle(session, b""), DispatchResult.FALLTHROUGH)
        session.state.generation = "b"
        join(session)
        runtime.record.assert_not_called()
        self.assertIsNone(session.state.connection.pending_party_bootstrap)
        self.assertIs(handle(session, b""), DispatchResult.FALLTHROUGH)
        self.assertEqual(
            runtime.refresh_party.call_args_list,
            [
                call("b", session.state.character),
                call("b", session.state.character, recipient_only=True),
            ],
        )
        runtime.record.assert_called_once_with(
            event="party_bootstrap", opcode=1026, actor_id=12, result="roster"
        )


class PartyBootstrapPostgresTests(PostgresCase):
    def test_solo_then_group_join_and_targeted_retry_use_native_roster(self):
        live, sent, delivered = {}, [], {}

        def send_to(
            character_id, generation, opcode, body, *, party_version, periodic_party
        ):
            self.assertIs(periodic_party, False)
            sent.append((character_id, generation, opcode, body))
            delivered[character_id, generation] = party_version
            return True

        world = SimpleNamespace(
            live_identity=lambda *, character_id: live.get(character_id),
            send_to=send_to,
            party_roster_delivered=lambda actor, lease, version: (
                delivered.get((actor, lease)) == version
            ),
        )
        runtime = SimpleNamespace(
            record=Mock(), PARTIES=party_dispatch.Parties(self.store, world)
        )
        runtime.refresh_party = SocialPublication(runtime).refresh_party

        def select(name):
            account = self.store.register(name.lower(), "test-password")["id"]
            actor = self.store.create_character(account, name)
            generation = self.store.begin_session(account, ttl=10_000)
            actor = self.store.select_character(account, generation, actor["id"])
            live[actor["id"]] = (generation, actor)
            return session_for(runtime, actor, generation)

        leader = select("Leader")
        owner = leader.state
        leader_id = owner.character["id"]
        self.assertIs(handle(leader, b""), DispatchResult.FALLTHROUGH)
        self.assertFalse(owner.loaded)
        join(leader)
        self.assertEqual(sent, [])
        runtime.record.assert_called_once_with(
            event="party_bootstrap", opcode=1026, actor_id=leader_id, result="solo"
        )

        member = select("Member")
        peer = member.state
        member_id = peer.character["id"]
        token = player_parties.invite(
            self.store, owner.account_id, owner.generation, leader_id, member_id
        )
        party = player_parties.answer(
            self.store, peer.account_id, peer.generation, member_id, token, True
        )
        revision = player_parties.snapshot(
            self.store, peer.account_id, peer.generation, member_id
        )["revision"]
        version = (party, revision)
        handle(member, b"")
        handle(member, b"")
        self.assertEqual(sent, [])
        join(member)
        handle(member, b"")
        self.assertEqual(
            [row[:3] for row in sent],
            [(leader_id, owner.generation, 1184), (member_id, peer.generation, 1184)],
        )
        roster = sent[1][3]
        self.assertEqual(
            delivered,
            {
                (leader_id, owner.generation): version,
                (member_id, peer.generation): version,
            },
        )
        self.assertEqual(
            struct.unpack_from(">qBhqh", roster), (party, 0, 8, leader_id, 2)
        )
        self.assertEqual(runtime.record.call_args.kwargs["result"], "roster")

        # Losing the join result may refresh the requester alone. A changed
        # generation cannot use the old live binding to obtain a roster.
        sent.clear()
        del delivered[member_id, peer.generation]
        world.send_to = Mock(return_value=False)
        handle(member, b"")
        world.send_to.assert_called_once_with(
            member_id,
            peer.generation,
            1184,
            roster,
            party_version=version,
            periodic_party=False,
        )
        self.assertEqual(runtime.record.call_args.kwargs["result"], "deferred")
        world.send_to = send_to
        handle(member, b"")
        handle(member, b"")
        self.assertEqual(sent, [(member_id, peer.generation, 1184, roster)])
        peer.generation = "stale"
        sent.clear()
        handle(member, b"")
        self.assertEqual(sent, [])
        self.assertEqual(runtime.record.call_args.kwargs["result"], "deferred")


class PartyBootstrapWorldTests(PostgresCase):
    def setUp(self):
        super().setUp()
        from wakfu_server.world import World

        self.sent = []
        self.fail_for = None

        def write(peer, opcode, body):
            if opcode == 1184 and peer.actor_id == self.fail_for:
                raise BrokenPipeError("Roster write failed")
            if opcode in (1049, 1184):
                self.sent.append((peer.actor_id, opcode, body))

        world = World(lambda _: b"", lambda _: b"", write)
        self.runtime = SimpleNamespace(
            WORLD=world,
            STORE=self.store,
            record=Mock(),
            PARTIES=party_dispatch.Parties(self.store, world),
        )
        self.runtime.refresh_party = Mock(
            wraps=SocialPublication(self.runtime).refresh_party
        )

    def select(self, name):
        account = self.store.register(name.lower(), "test-password")["id"]
        actor = self.store.create_character(account, name)
        generation = self.store.begin_session(account, ttl=10_000)
        actor = self.store.select_character(account, generation, actor["id"])
        session = session_for(self.runtime, actor, generation)
        peer = session.state.connection
        peer.actor_id = actor["id"]
        peer.shutdown = Mock()
        self.runtime.WORLD.join(generation, peer, actor)
        return session

    def accept(self, leader, member, *, publish=True):
        a, b = leader.state, member.state
        token = player_parties.invite(
            self.store, a.account_id, a.generation, a.character["id"], b.character["id"]
        )
        if not publish:
            return player_parties.answer(
                self.store, b.account_id, b.generation, b.character["id"], token, True
            )
        name = a.character["name"].encode()
        body = (
            bytes((1, 1, len(name))) + name + struct.pack(">Bq", 0, a.character["id"])
        )
        return self.runtime.PARTIES.handle(
            1031, body, b.account_id, b.generation, b.character["id"]
        )

    def check_bootstrap(self, session, expected):
        for _ in range(2):
            self.assertIs(handle(session, b""), DispatchResult.FALLTHROUGH)
            self.assertEqual(self.runtime.record.call_args.kwargs["result"], expected)

    def test_join_failure_defers_only_the_requester_and_retry_deduplicates(self):
        leader, member = self.select("Leader"), self.select("Member")
        self.accept(leader, member, publish=False)
        a, b = (s.state.character["id"] for s in (leader, member))
        self.assertIs(handle(leader, b""), DispatchResult.FALLTHROUGH)
        self.fail_for = a
        join(leader)
        self.assertEqual(self.runtime.record.call_args.kwargs["result"], "deferred")
        leader.state.connection.shutdown.assert_called_once()
        self.assertEqual([row[:2] for row in self.sent], [(b, 1184)])
        roster = self.sent[0][2]
        self.fail_for = None
        self.check_bootstrap(leader, "roster")
        self.assertEqual(self.sent, [(b, 1184, roster), (a, 1184, roster)])

    def test_join_fanout_does_not_follow_a_replaced_requester_generation(self):
        leader, member = self.select("Leader"), self.select("Member")
        self.accept(leader, member, publish=False)
        a, b = (s.state.character["id"] for s in (leader, member))
        publish = self.runtime.PARTIES._publish
        account = leader.state.account_id
        replacement = SimpleNamespace(actor_id=a, shutdown=Mock())

        def replace_then_publish(*args, **kwargs):
            generation = self.store.begin_session(account, ttl=10_000)
            actor = self.store.select_character(account, generation, a)
            self.runtime.WORLD.join(generation, replacement, actor)
            return publish(*args, **kwargs)

        handle(leader, b"")
        with patch.object(
            self.runtime.PARTIES, "_publish", side_effect=replace_then_publish
        ):
            join(leader)
        self.assertEqual(self.runtime.record.call_args.kwargs["result"], "deferred")
        self.assertEqual([row[:2] for row in self.sent], [(b, 1184)])
        self.check_bootstrap(leader, "deferred")
        self.assertEqual(len(self.sent), 1)

    def test_late_bootstrap_tracks_acceptance_kick_and_self_leave_without_duplicates(
        self,
    ):
        leader, member, third = (
            self.select(name) for name in ("Leader", "Member", "Third")
        )
        a, b, c = (s.state.character["id"] for s in (leader, member, third))
        for session in (leader, member, third):
            join(session)
            self.check_bootstrap(session, "solo")
        self.assertEqual(self.sent, [])
        party = self.accept(leader, member)
        self.check_bootstrap(leader, "roster")
        self.check_bootstrap(member, "roster")
        self.assertEqual([row[:2] for row in self.sent], [(a, 1184), (b, 1184)])
        self.sent.clear()
        self.assertEqual(self.accept(leader, third), party)
        self.check_bootstrap(third, "roster")
        self.assertEqual(
            [row[:2] for row in self.sent], [(a, 1184), (b, 1184), (c, 1184)]
        )

        def remove(session, target):
            self.sent.clear()
            self.runtime.refresh_party.reset_mock()
            session.state.opcode = 1074
            session.state.body = struct.pack(">qq", party, target)
            self.assertIs(
                SocialSessionMixin.handle_party(session), DispatchResult.FALLTHROUGH
            )
            self.assertEqual(
                self.runtime.record.call_args.kwargs["event"], "party_request"
            )

        remove(leader, c)
        removed = struct.pack(">qq", party, c)
        self.assertEqual(self.sent[:3], [(i, 1049, removed) for i in (a, b, c)])
        roster = self.sent[3][2]
        self.assertEqual(struct.unpack_from(">qBhqh", roster), (party, 0, 8, a, 2))
        self.check_bootstrap(third, "solo")
        for session in (leader, member):
            self.check_bootstrap(session, "roster")
        self.assertEqual(self.sent[3:], [(a, 1184, roster), (b, 1184, roster)])

        remove(member, b)
        self.runtime.refresh_party.assert_called_once_with(
            member.state.generation, member.state.character
        )
        self.check_bootstrap(member, "solo")
        self.check_bootstrap(leader, "solo")
        dissolved = struct.pack(">qqq", party, b, a)
        self.assertEqual(self.sent, [(a, 1049, dissolved), (b, 1049, dissolved)])
