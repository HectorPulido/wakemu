"""Loopback contract for the combined web process without a runtime database."""

from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from importlib import import_module
import json
import os
from pathlib import Path
import signal
import sys
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import MagicMock, patch


class CombinedWebServiceTests(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.token = directory / "objectives-token"
        self.token.write_text("x" * 40)
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "WAKFU_DATABASE_URL": "isolated-test",
                    "WAKFU_OBJECTIVES_TOKEN_FILE": str(self.token),
                    "WAKFU_REDIS_URL": "",
                    "WAKFU_WORLD_URL": "http://world:18081",
                },
            )
        )
        # The objectives repository loads the native level curve during import.
        self.enterContext(patch.dict(sys.modules))
        curve = {"xp_by_level": {str(i): i - 1 for i in range(1, 251)}}
        with patch("wakfu_server.native_catalog.load", return_value=curve):
            self.web = import_module("web_service")
        self.store = MagicMock()
        self.store.authenticate.return_value = {"id": 7}
        self.store.issue_token.side_effect = lambda account, kind, **kwargs: kind
        db = self.store.connection.return_value.__enter__.return_value
        db.execute.return_value.fetchone.return_value = {"revision": 1}
        db.execute.return_value.fetchall.return_value = []
        pooled = self.store.database.pool.connection.return_value.__enter__.return_value
        pooled.execute.return_value.fetchone.return_value = {
            "pending": 0,
            "quarantined": 0,
        }
        pooled.execute.return_value.fetchall.return_value = []
        self.factory = self.enterContext(
            patch.object(self.web, "Store", return_value=self.store)
        )
        self.handlers = {}
        self.enterContext(
            patch.object(self.web.signal, "signal", self.handlers.__setitem__)
        )
        self.servers = {}
        bind = ThreadingHTTPServer.__init__

        def loopback(server, address, handler):
            bind(server, ("127.0.0.1", 0), handler)
            self.servers[address[1]] = server

        self.enterContext(patch.object(ThreadingHTTPServer, "__init__", loopback))

    def request(self, listener, path, expected, *, body=None, headers=None):
        conn = HTTPConnection(
            "127.0.0.1", self.servers[listener].server_port, timeout=3
        )
        try:
            data = json.dumps(body).encode() if body is not None else None
            conn.request("GET" if data is None else "POST", path, data, headers or {})
            with conn.getresponse() as response:
                self.assertEqual(response.status, expected, (listener, path))
                raw = response.read()
                return (
                    json.loads(raw)
                    if response.headers.get_content_type() == "application/json"
                    else raw
                )
        finally:
            conn.close()

    def test_adventures_login_is_bounded_and_rejects_client_supplied_identity(self):
        server = self.enterContext(
            self.web.objectives.make_server("127.0.0.1", 8094, store=self.store)
        )
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        headers = {"Content-Type": "application/json"}
        path = "/player-api/login"
        credentials = {"username": "player", "password": "wrong-password"}
        self.request(
            8094,
            path,
            403,
            headers=dict(headers, Origin="https://invalid.example"),
            body=credentials,
        )
        self.request(
            8094, path, 400, headers=headers, body=dict(credentials, character_id=1)
        )
        self.store.authenticate.assert_not_called()
        self.store.authenticate.side_effect = ValueError(
            "Private account access detail"
        )
        for _ in range(7):
            result = self.request(8094, path, 401, headers=headers, body=credentials)
            self.assertEqual(result, {"error": "Incorrect username or password."})
        self.request(8094, path, 429, headers=headers, body=credentials)
        self.assertEqual(self.store.authenticate.call_count, 7)
        self.store.begin_session.assert_not_called()
        self.store.issue_token.assert_not_called()
        self.request(8094, "/player-api/logout", 401, headers=headers, body={})

    def test_public_routes_and_signal_shutdown_share_one_store(self):
        started = threading.Event()
        stopped = threading.Event()

        def worker(*, stop, connection):
            started.set()
            stop.wait(10)
            stopped.set()

        controller = self.enterContext(
            patch.object(self.web.objectives, "worker", side_effect=worker)
        )
        gateway = self.enterContext(
            patch("wakfu_server.api._world_request", return_value=(200, {"ok": True}))
        )
        self.enterContext(
            patch.object(self.web.shop, "validate_fulfillment", return_value="catalog")
        )
        with ThreadPoolExecutor(max_workers=1) as executor:
            service = executor.submit(self.web.main)
            try:
                if not started.wait(3):
                    service.result(timeout=1)
                    self.fail("Web worker did not start")
                self.assertEqual(set(self.servers), {18081, 18083, 8094})
                self.assertTrue(self.request(18081, "/health", 200)["ok"])
                gateway.assert_called_once()
                with patch(
                    "wakfu_server.objectives.player_auth.launcher_login",
                    return_value="t" * 43,
                ) as launch:
                    credentials = {"username": "player", "password": "example-password"}
                    for listener, port in ((18081, 18081), (8094, 18086)):
                        host = f"127.0.0.1:{port}"
                        headers = {"Host": host, "Content-Type": "application/json"}
                        path = "/launcher/login"
                        self.request(
                            listener,
                            path,
                            403,
                            body=credentials,
                            headers=dict(headers, Host="other.example"),
                        )
                        result = self.request(
                            listener, path, 200, body=credentials, headers=headers
                        )
                        self.assertEqual(
                            result["url"], f"http://{host}/player/#token=" + "t" * 43
                        )
                        self.assertIn(
                            b"adventures.js",
                            self.request(listener, "/player/", 200, headers=headers),
                        )
                    self.assertEqual(launch.call_count, 2)
                    launch.assert_called_with(self.store, credentials)
                    self.request(18081, "/admin/", 401)
                    self.request(
                        18081,
                        "/player-api/config",
                        403,
                        headers={
                            "Host": "127.0.0.1:18081",
                            "Origin": "http://127.0.0.1:18086",
                        },
                    )
                account = self.request(
                    18081,
                    "/login",
                    200,
                    body={"username": "first", "password": "sample"},
                )
                self.assertEqual(account["account"], {"id": 7})
                self.assertEqual(account["game_token"], "game")
                self.request(18081, "/internal/ecology/snapshot", 404)

                self.assertEqual(
                    self.request(18083, "/health", 200)["catalog_generation"], "catalog"
                )
                categories = self.request(
                    18083, "/v1/shops/WAKFU_INGAME/categories", 200
                )
                self.assertEqual(categories, {"count": 0, "values": []})

                self.assertEqual(
                    self.request(8094, "/admin/health", 200)["service"], "admin"
                )
                self.assertIn(b"/static/admin.css", self.request(8094, "/admin/", 200))
                self.request(8094, "/admin/api/session", 401)
                self.request(8094, "/admin/api/login", 404, body={})
                self.request(
                    8094,
                    "/admin/api/dashboard",
                    401,
                    headers={"Cookie": "wakemu_admin=legacy"},
                )
                bearer = {"Authorization": "Bearer " + "x" * 43}
                with patch(
                    "wakfu_server.admin_sessions.portal_session", return_value=None
                ):
                    self.request(8094, "/admin/api/dashboard", 403, headers=bearer)
                operator = dict(
                    username="operator", csrf_token="test-csrf", has_character=True
                )
                with patch(
                    "wakfu_server.admin_sessions.portal_session", return_value=operator
                ):
                    session = self.request(
                        8094, "/admin/api/session", 200, headers=bearer
                    )
                    self.assertEqual(session, operator)
                    access = self.request(
                        8094, "/player-api/access", 200, headers=bearer
                    )
                    self.assertEqual(access, {"is_admin": True, "has_character": True})
                    self.request(
                        8094, "/admin/api/logout", 403, headers=bearer, body={}
                    )
                    csrf = {**bearer, "X-CSRF-Token": "test-csrf"}
                    with patch("wakfu_server.objectives.player_auth.logout") as revoke:
                        self.request(
                            8094, "/admin/api/logout", 200, headers=csrf, body={}
                        )
                        revoke.assert_called_once_with(
                            self.store.connection.return_value.__enter__.return_value,
                            "x" * 43,
                        )

                self.assertIn(b"adventures.js", self.request(8094, "/player/", 200))
                self.assertIn(
                    "embed_origins", self.request(8094, "/player-api/config", 200)
                )
                self.request(8094, "/player-api/adventures", 401)
                self.request(8094, "/health", 401)
                health = self.request(
                    8094,
                    "/health",
                    200,
                    headers={"Authorization": "Bearer " + self.token.read_text()},
                )
                self.assertEqual(health["status"], "ok")
                self.assertIs(self.servers[8094].store, self.store)
                self.assertIs(
                    controller.call_args.kwargs["connection"],
                    self.store.database.pool.connection,
                )
                self.store.close.assert_not_called()
            finally:
                if signal.SIGTERM in self.handlers:
                    self.handlers[signal.SIGTERM](signal.SIGTERM, None)
                service.result(timeout=5)
        self.assertTrue(stopped.is_set())
        self.factory.assert_called_once_with("isolated-test")
        self.store.close.assert_called_once_with()
        for server in self.servers.values():
            self.assertEqual(server.fileno(), -1)

    def test_invalid_portal_closes_store_before_binding_native_listeners(self):
        self.token.write_text("too-short")
        with self.assertRaisesRegex(ValueError, "Objective service token"):
            self.web.main()
        self.assertFalse(self.servers)
        self.store.close.assert_called_once_with()

    def test_native_bind_failure_releases_portal_and_store(self):
        with patch.object(
            self.web.shop, "make_ready_server", side_effect=OSError("bind")
        ):
            with self.assertRaisesRegex(OSError, "bind"):
                self.web.main()
        self.assertEqual(set(self.servers), {8094, 18081})
        for server in self.servers.values():
            self.assertEqual(server.fileno(), -1)
        self.store.close.assert_called_once_with()
