"""Account login, operator scope and revocation in an isolated portal schema."""

from contextlib import closing
from datetime import timedelta
from http.client import HTTPConnection
import json
import os
from tempfile import NamedTemporaryFile
from threading import Thread
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from postgres_case import PostgresCase
from wakfu_server import admin_sessions
from wakfu_server.admin_domain import AdminService
from wakfu_server.command_permissions import set_admin
from wakfu_server.objectives import player_auth
from wakfu_server.objectives.repository import ConflictError


class UnifiedPortalPostgresTests(PostgresCase):
    def setUp(self):
        super().setUp()
        self.admin = AdminService(self.store)
        self.operator = "portal-tests"
        self.credentials = dict(username="portal-admin", password="fixture-pass-123")
        self.account = self.store.register(**self.credentials)["id"]
        self.admin.update_account(self.account, {"is_admin": True}, self.operator)

    def character(self, account, name):
        # Only native ownership is relevant. No gameplay catalog or World is needed.
        with self.store.connection() as db:
            return db.execute(
                "INSERT INTO characters(account_id,name,name_key,breed,sex,face,hair,colors,"
                "appearance,hp,max_hp) VALUES(%s,%s,%s,1,false,0,0,'[]','{}',60,60) RETURNING id",
                (account, name, name.casefold()),
            ).fetchone()["id"]

    def operator_session(self, token):
        with self.store.connection() as db:
            return admin_sessions.portal_session(db, token)

    def login(self, credentials, *, admin, character):
        result = player_auth.login(self.store, credentials)
        self.assertIs(result["is_admin"], admin)
        self.assertIs(result["has_character"], character is not None)
        token = result["token"]
        session = self.operator_session(token)
        if admin:
            self.assertEqual(session["username"], credentials["username"])
            self.assertIs(session["has_character"], character is not None)
            self.assertTrue(session["csrf_token"])
            self.assertNotEqual(session["csrf_token"], token)
        else:
            self.assertIsNone(session)
        if character is not None:
            with self.store.connection() as db:
                identity = player_auth.authenticate(db, token)
                self.assertEqual(identity["character_id"], character)
        return token

    def assert_revoked(self, token):
        with self.store.connection() as db:
            self.assertIsNone(admin_sessions.portal_session(db, token))
            with self.assertRaises(player_auth.Unauthorized):
                player_auth.authenticate(db, token)

    def test_launcher_login_is_single_use_offline_and_never_grants_admin(self):
        with self.assertRaises(ConflictError):
            player_auth.launcher_login(self.store, self.credentials)
        actor = self.character(self.account, "Operator")
        with patch.object(
            admin_sessions, "portal_operator", wraps=admin_sessions.portal_operator
        ) as lookup:
            limited = player_auth.login(self.store, self.credentials, allow_admin=False)
            launch = player_auth.launcher_login(self.store, self.credentials)
            lookup.assert_not_called()
        self.assertIs(limited["is_admin"], False)
        self.assertIs(limited["has_character"], True)
        self.assertIsNone(self.operator_session(limited["token"]))
        with self.store.connection() as db:
            row = db.execute(
                "SELECT kind,generation,expires_at-created_at AS ttl FROM objectives_player_tokens "
                "WHERE digest=%s",
                (player_auth.digest(launch),),
            ).fetchone()
            self.assertEqual((row["kind"], row["generation"]), ("launch", ""))
            self.assertAlmostEqual(
                row["ttl"], timedelta(minutes=2), delta=timedelta(seconds=5)
            )
            self.assertIsNone(admin_sessions.portal_session(db, launch))
            with self.assertRaises(player_auth.Unauthorized):
                player_auth.authenticate(db, launch)
            session = player_auth.exchange_launch(db, launch)
            self.assertAlmostEqual(
                session["expires_at"] - self.store.now(),
                timedelta(hours=8),
                delta=timedelta(seconds=5),
            )
            for token in (limited["token"], session["token"]):
                self.assertIsNone(admin_sessions.portal_session(db, token))
                identity = player_auth.authenticate(db, token)
                self.assertEqual(identity["character_id"], actor)
                self.assertIsNone(identity["generation"])
            self.assertIsNone(db.execute("SELECT 1 FROM sessions").fetchone())
            self.assertIsNone(db.execute("SELECT 1 FROM tokens").fetchone())
        with self.store.connection() as db:
            with self.assertRaises(player_auth.Unauthorized):
                player_auth.exchange_launch(db, launch)

    def test_http_portal_shares_direct_login_and_logout_but_not_embed_privileges(self):
        from web_service import objectives, portal_handler

        with NamedTemporaryFile() as secret:
            secret.write(b"x" * 40)
            secret.flush()
            with patch.dict(os.environ, {"WAKFU_OBJECTIVES_TOKEN_FILE": secret.name}):
                server = self.enterContext(
                    objectives.make_server(
                        "127.0.0.1",
                        0,
                        store=self.store,
                        handler=portal_handler(self.store),
                    )
                )
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 3)
        self.addCleanup(server.shutdown)

        def request(path, token=None, *, body=None, csrf=None, status=200):
            headers = {"Content-Type": "application/json"}
            if token:
                headers["Authorization"] = "Bearer " + token
            if csrf:
                headers["X-CSRF-Token"] = csrf
            data = json.dumps(body).encode() if body is not None else None
            with closing(HTTPConnection(*server.server_address, timeout=5)) as conn:
                conn.request("POST" if data else "GET", path, data, headers)
                with conn.getresponse() as response:
                    self.assertEqual(response.status, status, path)
                    return json.load(response)

        for has_character in (False, True):
            actor = self.character(self.account, "Operator") if has_character else None
            login = request("/player-api/login", body=self.credentials)
            token = login["token"]
            self.assertEqual(login["character_id"], actor)
            self.assertIs(login["is_admin"], True)
            self.assertIs(login["has_character"], has_character)
            self.assertEqual(
                request("/player-api/access", token),
                dict(is_admin=True, has_character=has_character),
            )
            session = request("/admin/api/session", token)
            self.assertEqual(session["username"], self.credentials["username"])
            self.assertIs(session["has_character"], has_character)
            csrf = session["csrf_token"]
            accounts = request("/admin/api/accounts?limit=5", token)
            self.assertEqual([row["id"] for row in accounts["items"]], [self.account])
            if has_character:
                link = request(
                    "/admin/api/objectives/player-launch",
                    token,
                    body={"character_id": actor},
                    csrf=csrf,
                )
                launch = parse_qs(urlsplit(link["url"]).fragment)["token"][0]
                embed = request("/player-api/session", body={"token": launch})["token"]
                self.assertEqual(
                    request("/player-api/access", embed),
                    dict(is_admin=False, has_character=True),
                )
                request("/admin/api/session", embed, status=403)
            request("/admin/api/logout", token, body={}, status=403)
            logout = request("/admin/api/logout", token, body={}, csrf=csrf)
            self.assertTrue(logout["ok"])
            request("/admin/api/session", token, status=403)
            request("/player-api/access", token, status=401)

    def test_login_with_and_without_character_and_player_only_embed(self):
        player = dict(username="portal-player", password="fixture-pass-456")
        player_id = self.store.register(**player)["id"]
        avatar = self.character(player_id, "Player")
        normal = self.login(player, admin=False, character=avatar)
        operator = self.login(self.credentials, admin=True, character=None)
        actor = self.character(self.account, "Operator")
        token = self.login(self.credentials, admin=True, character=actor)
        # The original operator-only login has no player session for this new character.
        self.assertIs(self.operator_session(operator)["has_character"], False)
        with self.store.connection() as db:
            with self.assertRaises(player_auth.Unauthorized):
                player_auth.authenticate(db, operator)
            player_auth.logout(db, operator)
        self.assertIsNone(self.operator_session(operator))
        self.assertIs(self.operator_session(token)["has_character"], True)

        with self.store.connection() as db:
            launch = player_auth.issue_embed(db, self.account, actor)
            embed = player_auth.exchange_launch(db, launch)["token"]
            self.assertEqual(player_auth.authenticate(db, embed)["character_id"], actor)
            self.assertIsNone(admin_sessions.portal_session(db, launch))
            self.assertIsNone(admin_sessions.portal_session(db, embed))
            player_auth.logout(db, token)
        self.assert_revoked(token)
        with self.store.connection() as db:
            self.assertEqual(
                player_auth.authenticate(db, normal)["account_id"], player_id
            )
            self.assertEqual(
                player_auth.authenticate(db, embed)["account_id"], self.account
            )
            self.assertIsNone(db.execute("SELECT 1 FROM sessions").fetchone())
            self.assertIsNone(db.execute("SELECT 1 FROM tokens").fetchone())

    def test_restoring_game_role_does_not_restore_revoked_operator_access(self):
        actor = self.character(self.account, "Operator")
        token = self.login(self.credentials, admin=True, character=actor)
        self.admin.update_account(self.account, {"is_admin": False}, self.operator)
        self.assertIsNone(self.operator_session(token))
        with self.store.connection() as db:
            self.assertEqual(player_auth.authenticate(db, token)["character_id"], actor)
        normal = self.login(self.credentials, admin=False, character=actor)
        self.admin.update_account(self.account, {"is_admin": True}, self.operator)
        self.assertIsNone(self.operator_session(token))
        self.assertIsNone(self.operator_session(normal))
        restored = self.login(self.credentials, admin=True, character=actor)
        for enabled in (False, True):
            set_admin(
                self.store,
                self.account,
                enabled,
                operator=self.operator,
                reason="CLI role transition",
            )
            self.assertIsNone(self.operator_session(restored))
        with self.store.connection() as db:
            self.assertEqual(
                player_auth.authenticate(db, restored)["character_id"], actor
            )
        self.login(self.credentials, admin=True, character=actor)

    def test_password_change_and_ban_revoke_existing_access(self):
        actor = self.character(self.account, "Operator")
        token = self.login(self.credentials, admin=True, character=actor)
        replacement = dict(self.credentials, password="updated-fixture-pass")
        self.admin.update_account(
            self.account, {"password": replacement["password"]}, self.operator
        )
        self.assert_revoked(token)
        with self.assertRaises(player_auth.Unauthorized):
            player_auth.login(self.store, self.credentials)

        token = self.login(replacement, admin=True, character=actor)
        self.admin.ban_account(
            self.account, {"reason": "Portal fixture"}, self.operator
        )
        self.assert_revoked(token)
        with self.assertRaises(player_auth.Unauthorized):
            player_auth.login(self.store, replacement)
        self.admin.unban_account(
            self.account, {"reason": "Release fixture"}, self.operator
        )
        self.assert_revoked(token)
        self.login(replacement, admin=True, character=actor)
