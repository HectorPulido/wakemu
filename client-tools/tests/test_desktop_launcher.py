"""Protect account isolation and explicit server selection in the native entrypoint."""

import importlib.util
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock
import zipfile

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "desktop_entry", ROOT / "client-tools/desktop-launcher.py"
)
desktop = importlib.util.module_from_spec(spec)
spec.loader.exec_module(desktop)


class DesktopLauncherStateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.package = Path(self.tmp.name) / "launcher"
        self.state_file = self.package / "profile/launcher-state.json"

    def test_first_repository_launch_selects_local_client_and_retains_internet_preset(
        self,
    ):
        desktop.seed_state(self.package)
        state = json.loads(self.state_file.read_text())
        self.assertEqual(state["selected_id"], "local")
        self.assertEqual([s["id"] for s in state["servers"]], ["local", "internet"])
        local = state["servers"][0]
        self.assertEqual(local["server_host"], "127.0.0.1")
        self.assertEqual(local["api_url"], "http://127.0.0.1:18081")
        self.assertEqual(local["install_root"], str(ROOT / "client"))
        self.assertEqual(state["accounts"], {})
        self.assertEqual(self.state_file.stat().st_mode & 0o777, 0o600)

    def test_reopening_does_not_rewrite_saved_selection_or_credentials(self):
        self.state_file.parent.mkdir(parents=True)
        original = b'{"private-existing-state": "preserve exactly"}\n'
        self.state_file.write_bytes(original)
        desktop.seed_state(self.package)
        self.assertEqual(self.state_file.read_bytes(), original)

    def test_explicit_server_config_preserves_accounts_and_is_idempotent(self):
        desktop.seed_state(self.package)
        state = json.loads(self.state_file.read_text())
        state["accounts"] = {
            "fixture": {"username": "retained", "protected": "opaque-fixture"}
        }
        self.state_file.write_text(json.dumps(state))
        config = Path(self.tmp.name) / "server.json"
        config.write_text(
            json.dumps(
                dict(
                    server_host="192.0.2.20",
                    api_url="https://192.0.2.20:8443",
                    http_url="https://192.0.2.20:8443",
                    shop_url="https://192.0.2.20:8443",
                    achievements_url="https://192.0.2.20:8443",
                    dispatch_port=25558,
                    game_ports=[25556],
                    chat_port=26337,
                    install_root="/fixture/client",
                )
            )
        )
        desktop.seed_state(self.package, config)
        desktop.seed_state(self.package, config)
        updated = json.loads(self.state_file.read_text())
        self.assertEqual(updated["accounts"], state["accounts"])
        self.assertEqual(len(updated["servers"]), 3)
        configured = updated["servers"][0]
        self.assertEqual(updated["selected_id"], configured["id"])
        self.assertEqual(configured["dispatch_port"], 25558)
        self.assertEqual(configured["game_ports"], [25556])
        self.assertEqual(configured["api_url"], "https://192.0.2.20:8443")
        self.assertEqual(configured["install_root"], "/fixture/client")

    def test_config_relative_client_and_certificate_paths_follow_config_directory(self):
        folder = Path(self.tmp.name) / "settings"
        folder.mkdir()
        (folder / "server.pem").write_text("fixture certificate")
        config = folder / "server.json"
        config.write_text(
            json.dumps(
                dict(
                    server_host="127.0.0.1",
                    install_root="../my-client",
                    certificate="server.pem",
                )
            )
        )
        desktop.seed_state(self.package, config)
        server = json.loads(self.state_file.read_text())["servers"][0]
        self.assertEqual(
            server["install_root"], str((folder / "../my-client").resolve())
        )
        self.assertEqual(server["certificate"], str((folder / "server.pem").resolve()))


class DesktopLauncherPrepareTests(unittest.TestCase):
    def test_repository_client_jar_does_not_enable_dungeon_policy(self):
        with tempfile.TemporaryDirectory() as tmp:
            fixture_root = Path(tmp) / "repository"
            source = fixture_root / "client-tools/mini-launcher-desktop"
            for folder in ("mini-launcher-desktop", "packaging", "java", "dropin"):
                shutil.copytree(
                    ROOT / "client-tools" / folder,
                    fixture_root / "client-tools" / folder,
                )
            client_jar = fixture_root / "client/lib/wakfu-client.jar"
            client_jar.parent.mkdir(parents=True)
            client_jar.write_bytes(b"fixture client jar")
            package = Path(tmp) / "launcher"

            def build(archive, *, include_dungeon_policy):
                with zipfile.ZipFile(archive, "w") as bundle:
                    for name in (
                        "network-guard.jar",
                        "desktop-fix.jar",
                        "open-planting.jar",
                    ):
                        bundle.writestr(
                            "mini-launcher/agents/" + name, b"fixture agent"
                        )

            builder = mock.Mock()
            builder.build.side_effect = build
            with (
                mock.patch.object(desktop, "ROOT", fixture_root),
                mock.patch.object(desktop, "SOURCE", source),
                mock.patch.object(desktop, "load_module", return_value=builder),
                mock.patch.object(desktop.subprocess, "run"),
            ):
                desktop.prepare(package, repository_state=False)
                desktop.prepare(package, repository_state=False)
            builder.build.assert_called_once_with(
                mock.ANY, include_dungeon_policy=False
            )
            self.assertEqual(client_jar.read_bytes(), b"fixture client jar")


if __name__ == "__main__":
    unittest.main()
