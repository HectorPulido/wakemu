"""Lifecycle broker contracts with fake Docker; these tests never invoke Docker."""

import json
import os
from pathlib import Path
import threading
import tempfile
import unittest
import urllib.error
import urllib.request
from unittest.mock import MagicMock, patch

from wakfu_server.admin_control import DockerControl, OperationManager, make_server
from wakfu_server.admin_operations import AdminOperations
from wakfu_server import admin_objectives


class AdminControlTests(unittest.TestCase):
    def test_operation_requests_are_idempotent_and_recover_after_broker_restart(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            manager = OperationManager(None, root, start_worker=False)
            first = manager.submit({"service": "world", "request_id": "request_123456"})
            duplicate = manager.submit(
                {"service": "world", "request_id": "request_123456"}
            )
            self.assertEqual(first["handle"], duplicate["handle"])
            with self.assertRaises(ValueError):
                manager.submit({"service": "web", "request_id": "request_123456"})

            interrupted = dict(
                handle="a" * 32,
                request_id="request_interrupted",
                request_hash="b" * 64,
                service="shop",
                status="running",
                phase="build",
                error=None,
            )
            (root / "operations" / (interrupted["handle"] + ".json")).write_text(
                json.dumps(interrupted)
            )
            recovered = OperationManager(None, root, start_worker=False)
            self.assertEqual(recovered.get(first["handle"])["status"], "queued")
            restored = recovered.get(interrupted["handle"])
            self.assertEqual(restored["status"], "failed")
            self.assertEqual(restored["phase"], "interrupted")
            self.assertIn("inspect service state", restored["error"])

    def test_restart_reports_replaced_or_failed_container(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "compose.yaml").write_text("services: {}\n")
            control = DockerControl(root, "wakfu-local", root / "data")
            for status, identity in (("running", "new"), ("exited", "original")):
                with (
                    self.subTest(status=status),
                    patch.object(control, "container") as inspect,
                ):
                    inspect.return_value = {
                        "id": identity,
                        "state": {"Status": status, "Health": {"Status": "healthy"}},
                    }
                    with self.assertRaises(RuntimeError):
                        control.wait_healthy("web", "original")

    def test_compose_project_and_service_allowlist_are_strict(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "server").mkdir()
            (root / "compose.yaml").write_text("services: {}\n")
            with self.assertRaises(ValueError):
                DockerControl(root, "../wakfu", root / "data")
            control = DockerControl(
                root, "wakfu-local", root / "data", runner=lambda *_a, **_k: None
            )
            with self.assertRaises(ValueError):
                control.container("postgres")
            self.assertEqual(control.project, "wakfu-local")

    def test_panel_and_broker_accept_only_current_services_and_audit_restarts(self):
        with tempfile.TemporaryDirectory() as temporary:
            manager = OperationManager(None, temporary, start_worker=False)
            panel = AdminOperations()
            panel.store = MagicMock()
            panel._audit = MagicMock()
            panel._control = MagicMock(
                side_effect=lambda path, data: manager.submit(data)
            )
            for name in ("world", "ecology", "web", "wakia", "profiler"):
                request = {"service": name, "request_id": "restart_" + name}
                receipt = panel.restart_service(request, "admin")
                self.assertEqual(receipt["service"], name)
                self.assertEqual(receipt["status"], "queued")
                self.assertEqual(panel._audit.call_args.args[3], name)
            for name in (
                "admin",
                "admin-control",
                "shop",
                "objectives",
                "ai",
                "postgres",
            ):
                request = {"service": name, "request_id": "restart_" + name}
                with self.assertRaises(ValueError):
                    panel.restart_service(request, "admin")
                with self.assertRaises(ValueError):
                    manager.submit(request)
            self.assertEqual(panel._control.call_count, 5)
            self.assertEqual(panel._audit.call_count, 5)

    def test_restart_keeps_existing_image_and_only_touches_selected_service(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "compose.yaml").write_text("services: {}\n")
            runner = MagicMock()
            runner.return_value.returncode = 0
            control = DockerControl(root, "wakfu-local", root / "data", runner=runner)
            for name, key in (
                ("world", "WAKFU_WORLD_IMAGE"),
                ("web", "WAKFU_WEB_IMAGE"),
                ("wakia", "WAKIA_IMAGE"),
            ):
                with (
                    self.subTest(service=name),
                    patch.object(control, "container") as inspect,
                ):
                    runner.reset_mock()
                    inspect.return_value = {
                        "id": "existing-container",
                        "image": "installed-" + name + ":release",
                        "state": {"Status": "running", "Health": {"Status": "healthy"}},
                    }
                    phases = []
                    control.restart(name, phases.append)
                    runner.assert_called_once()
                    self.assertEqual(
                        runner.call_args.args[0],
                        control.compose
                        + ["restart", "--no-deps", "--timeout", "60", name],
                    )
                    self.assertEqual(
                        runner.call_args.kwargs["env"][key],
                        inspect.return_value["image"],
                    )
                    self.assertEqual(
                        [c.args for c in inspect.call_args_list], [(name,), (name,)]
                    )
                    self.assertEqual(
                        phases, ["restart_" + name, "checking_health", "healthy"]
                    )

    def test_panel_uses_separate_broker_and_local_objectives_routes(self):
        with tempfile.TemporaryDirectory() as temporary:
            token = Path(temporary) / "test-token"
            token.write_text("test-only-secret")
            config = {
                "WAKFU_ADMIN_CONTROL_TOKEN_FILE": str(token),
                "WAKFU_OBJECTIVES_TOKEN_FILE": str(token),
            }
            with (
                patch.dict(os.environ, config, clear=True),
                patch("wakfu_server.admin_operations.urlopen") as control,
                patch("wakfu_server.admin_objectives.urlopen") as objectives,
            ):
                control.return_value.__enter__.return_value.read.return_value = (
                    b'{"items":[]}'
                )
                body = objectives.return_value
                body.read.return_value = b'{"status":"ok"}'
                body.status = 200
                self.assertEqual(AdminOperations().operation_services(), {"items": []})
                self.assertEqual(
                    admin_objectives.request("GET", "/health"), (200, {"status": "ok"})
                )
                for mock, url in (
                    (control, "http://admin-control:18085/services"),
                    (objectives, "http://127.0.0.1:8094/health"),
                ):
                    req = mock.call_args.args[0]
                    self.assertEqual(req.full_url, url)
                    self.assertEqual(
                        req.get_header("Authorization"), "Bearer test-only-secret"
                    )

    def test_control_http_requires_bearer_and_broker_allowlist(self):
        class FakeControl:
            @staticmethod
            def services():
                return [
                    {
                        "name": "world",
                        "status": "healthy",
                        "ok": True,
                        "restartable": True,
                    }
                ]

        with tempfile.TemporaryDirectory() as temporary:
            manager = OperationManager(FakeControl(), temporary, start_worker=False)
            server = make_server(
                manager, "token-with-at-least-32-characters-long", "127.0.0.1", 0
            )
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
            base = "http://127.0.0.1:%s" % server.server_port

            def request(method, path, *, token=None, body=None):
                headers = {}
                payload = None
                if token is not None:
                    headers["Authorization"] = "Bearer " + token
                if body is not None:
                    headers["Content-Type"] = "application/json"
                    payload = json.dumps(body).encode()
                req = urllib.request.Request(
                    base + path, data=payload, headers=headers, method=method
                )
                try:
                    response = urllib.request.urlopen(req, timeout=5)
                except urllib.error.HTTPError as error:
                    return error.code, json.loads(error.read())
                with response:
                    return response.code, json.loads(response.read())

            status, _ = request("GET", "/services", token="wrong-token")
            self.assertEqual(status, 401)
            status, services = request(
                "GET", "/services", token="token-with-at-least-32-characters-long"
            )
            self.assertEqual(status, 200)
            self.assertEqual("world", services["items"][0]["name"])
            status, _ = request(
                "POST",
                "/restart",
                token="token-with-at-least-32-characters-long",
                body={"service": "postgres", "request_id": "request_123456"},
            )
            self.assertEqual(status, 400)
            status, receipt = request(
                "POST",
                "/restart",
                token="token-with-at-least-32-characters-long",
                body={"service": "world", "request_id": "request_123456"},
            )
            self.assertEqual(status, 200)
            self.assertEqual("queued", receipt["status"])


if __name__ == "__main__":
    unittest.main()
