"""Loopback integration between the public account service and internal World."""

from http.client import HTTPConnection
import json
import os
from threading import Thread
import unittest
from unittest.mock import MagicMock, patch

from wakfu_server.api import make_api_server
from wakfu_server.combat_admin_recovery import CombatRecoveryRejected
from wakfu_server.live_console import LiveConsole


class ExternalWebTests(unittest.TestCase):
    def start(self, store, **options):
        server = make_api_server(store, "127.0.0.1", 0, **options)
        thread = Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 1)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def setUp(self):
        self.store = MagicMock()
        self.store.token.side_effect = self.lookup
        db = self.store.connection.return_value.__enter__.return_value
        db.execute.return_value.fetchone.return_value = {
            "is_admin": True,
            "account_id": 1,
        }
        self.console = LiveConsole(wait_timeout=0)
        self.console.register(91, "active", account_id=1)
        self.console.register(92, "other", account_id=2)
        self.tasks = MagicMock()
        self.tasks.names.return_value = ["positions_flush"]
        self.tasks.run.return_value = {"status": "done"}
        self.recovery = MagicMock()
        self.recovery.execute.side_effect = CombatRecoveryRejected("No such combat")
        self.ecology = MagicMock()
        self.ecology.snapshot.return_value = {"sample": 1}
        with patch.dict(os.environ, WAKFU_WEB_EXTERNAL="1"):
            self.world = self.start(
                self.store,
                live_console=self.console,
                global_tasks=self.tasks,
                combat_recovery=self.recovery,
                ecology_bridge=self.ecology,
            )
        self.web = self.start(
            self.store, world_url=f"http://127.0.0.1:{self.world.server_port}"
        )

    @staticmethod
    def lookup(token, kind):
        if (token, kind) in (
            ("admin", "api"),
            ("scheduler", "scheduler"),
            ("saved", "remember"),
        ):
            return dict(kind=kind, account_id=1, username="first")
        raise ValueError("Expired token")

    def request(self, path, body=None, token=None, *, server=None):
        raw = (
            body
            if isinstance(body, bytes)
            else json.dumps(body).encode() if body is not None else None
        )
        headers = {"Authorization": "Bearer " + token} if token else {}
        peer = HTTPConnection("127.0.0.1", (server or self.web).server_port, timeout=2)
        try:
            peer.request("GET" if body is None else "POST", path, raw, headers)
            with peer.getresponse() as response:
                return response.status, json.load(response)
        finally:
            peer.close()

    def test_account_endpoints_only_on_public_listener(self):
        credentials = {"username": "first", "password": "sample"}
        self.store.register.return_value = self.store.authenticate.return_value = {
            "id": 1
        }
        self.store.issue_token.side_effect = lambda owner, kind, **opts: kind
        self.store.create_character.return_value = {
            "id": 3,
            "achievement_section": b"\xab",
        }
        self.store.characters.return_value = [self.store.create_character.return_value]
        for path, data, status in (
            ("/register", credentials, 201),
            ("/login", credentials, 200),
            ("/remember", {"remember_token": "saved"}, 200),
            ("/game-token", {}, 200),
            ("/characters", {"name": "Hero"}, 201),
            ("/characters", None, 200),
            ("/logout", {}, 200),
        ):
            with self.subTest(path=path, status=status):
                self.assertEqual(
                    self.request(path, data, "admin", server=self.world)[0], 404
                )
                code, result = self.request(path, data, "admin")
                self.assertEqual(code, status)
                if path == "/characters" and data is None:
                    self.assertEqual(result, [{"id": 3, "achievement_section": "ab"}])
        self.store.register.assert_called_once()
        self.store.create_character.assert_called_once()
        self.store.revoke_token.assert_called_once_with("admin")

    def test_test_routes_keep_authority_and_receipts_on_world(self):
        self.assertEqual(self.request("/test/tasks")[0], 401)
        self.assertEqual(self.request("/test/tasks", token="expired")[0], 401)
        self.assertEqual(
            self.request("/test/admin-sessions", token="scheduler")[0], 403
        )
        self.assertEqual(
            self.request("/test/tasks", token="scheduler")[1],
            [{"name": "positions_flush", "scope": "global"}],
        )
        self.assertEqual(
            self.request(
                "/test/tasks/positions_flush",
                {"request_id": "positions_flush:1"},
                "scheduler",
            )[0],
            200,
        )
        self.tasks.run.assert_called_once_with("positions_flush", "positions_flush:1")
        self.assertEqual(len(self.request("/test/sessions", token="admin")[1]), 1)
        self.assertEqual(len(self.request("/test/admin-sessions", token="admin")[1]), 2)
        code, receipt = self.request(
            "/test/command", {"character_id": 91, "command": "!pos"}, "admin"
        )
        self.assertEqual(code, 202)
        handle = receipt["handle"]
        self.assertEqual(
            self.request("/test/command/" + handle, token="admin"), (200, receipt)
        )
        self.assertEqual(
            self.request("/test/admin/combat-recovery", {}, "admin")[0], 409
        )
        self.assertEqual(
            self.request("/test/admin/combat-recovery", {}, "scheduler")[0], 403
        )
        self.recovery.execute.assert_called_once_with(1, {})

    def test_reject_internal_unknown_and_oversized_requests_locally(self):
        self.assertEqual(
            self.request("/internal/ecology/snapshot", server=self.world),
            (200, {"sample": 1}),
        )
        with patch("wakfu_server.api._world_request") as relay:
            for route, data in (
                ("/internal/ecology/snapshot", None),
                ("/internal/bots/command", {}),
                ("/test/other", None),
                ("/test/tasks/unknown/positions_flush", {}),
                ("/test/command/handle?extra", None),
                ("/test/admin-command", None),
            ):
                self.assertEqual(self.request(route, data, "admin")[0], 404)
            for raw in (b"{", b"[]", b" " * 8193):
                self.assertEqual(self.request("/test/command", raw, "admin")[0], 400)
            relay.assert_not_called()

    def test_health_requires_world_and_postgres(self):
        self.assertEqual(self.request("/health")[0], 200)
        with patch(
            "wakfu_server.api._world_request", return_value=(200, {"ok": False})
        ):
            self.assertEqual(
                self.request("/health"), (503, {"ok": False, "world": False})
            )
        with patch("wakfu_server.api._world_request", side_effect=TimeoutError):
            self.assertEqual(self.request("/health")[0], 503)
            self.assertEqual(self.request("/test/sessions", token="admin")[0], 503)
        self.store.connection.side_effect = RuntimeError("unavailable")
        self.assertEqual(
            self.request("/health"), (503, {"ok": False, "storage": "postgresql"})
        )

    def test_relay_bounds_world_response_without_retry(self):
        self.tasks.run.return_value = {"large": "x" * (1024 * 1024)}
        code, _ = self.request(
            "/test/tasks/positions_flush", {"request_id": "x"}, "scheduler"
        )
        self.assertEqual(code, 503)
        self.tasks.run.assert_called_once()
