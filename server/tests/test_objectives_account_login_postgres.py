"""Direct web login follows World selection without owning a native lease."""

from unittest.mock import patch

from postgres_case import PostgresCase
from wakfu_server.objectives import player_actions, player_auth
from wakfu_server.objectives.repository import ConflictError


class ObjectivesAccountLoginPostgresTests(PostgresCase):
    def setUp(self):
        super().setUp()
        self.credentials = dict(username="web-owner", password="fixture-web-pass")
        self.account = self.store.register(**self.credentials)["id"]
        with self.assertRaises(ConflictError):
            player_auth.login(self.store, self.credentials)
        self.main = self.store.create_character(self.account, "Web Main")["id"]
        self.alt = self.store.create_character(self.account, "Web Other")["id"]

    def native_state(self):
        with self.store.connection() as db:
            sessions = db.execute(
                "SELECT generation,character_id,expires_at FROM sessions WHERE account_id=%s",
                (self.account,),
            ).fetchall()
            tokens = db.execute(
                "SELECT digest,kind,expires_at FROM tokens WHERE account_id=%s ORDER BY digest",
                (self.account,),
            ).fetchall()
        return sessions, tokens

    def test_web_identity_follows_selection_and_rejects_stale_actions(self):
        with self.assertRaises(player_auth.Unauthorized):
            player_auth.login(
                self.store, dict(self.credentials, password="invalid-password")
            )
        with self.assertRaises(ValueError):
            player_auth.login(self.store, dict(self.credentials, character_id=self.alt))
        with self.store.connection() as db:
            self.assertIsNone(
                db.execute("SELECT 1 FROM objectives_player_tokens").fetchone()
            )

        web = player_auth.login(self.store, self.credentials)
        self.assertEqual(
            set(web),
            {"token", "expires_at", "character_id", "is_admin", "has_character"},
        )
        self.assertIs(web["is_admin"], False)
        self.assertIs(web["has_character"], True)
        token = web["token"]
        self.assertEqual(self.native_state(), ([], []))
        with self.store.connection() as db:
            self.assertEqual(
                db.execute(
                    "SELECT kind,digest,expires_at FROM objectives_player_tokens"
                ).fetchall(),
                [
                    dict(
                        kind="session",
                        digest=player_auth.digest(token),
                        expires_at=web["expires_at"],
                    )
                ],
            )
            offline = player_auth.authenticate(db, token)
            self.assertEqual(offline["account_id"], self.account)
            self.assertEqual(offline["character_id"], web["character_id"])
            self.assertIn(offline["character_id"], (self.main, self.alt))
            self.assertIsNone(offline["generation"])
            with self.assertRaises(ConflictError):
                player_actions.enqueue(
                    db,
                    offline,
                    "travel.fixture",
                    "offline",
                    expected_character_id=offline["character_id"],
                )

        generation = self.store.begin_session(self.account)
        self.store.select_character(self.account, generation, self.main)
        with self.store.connection() as db:
            original = player_auth.authenticate(db, token)
            self.assertEqual(original["character_id"], self.main)
            self.assertEqual(original["generation"], generation)
        self.store.clear_character(self.account, generation)
        self.store.select_character(self.account, generation, self.alt)
        # A native API credential predating web logout must remain valid.
        native = self.store.issue_token(self.account, "api", generation=generation)
        before = self.native_state()
        second = player_auth.login(self.store, self.credentials)
        self.assertEqual(second["character_id"], self.alt)
        self.assertNotEqual(second["token"], token)
        self.assertEqual(self.native_state(), before)

        action = dict(key="travel.fixture", enabled=True, target=dict(kind="travel"))
        with self.store.connection() as db, patch.object(
            player_actions, "allowed_actions", return_value=[action]
        ):
            current = player_auth.authenticate(db, token)
            self.assertEqual(current["character_id"], self.alt)
            self.assertEqual(current["generation"], generation)
            # Both an already authenticated request and a stale browser tab
            # must be checked against the selected row under its database lock.
            for identity in (original, current):
                with self.assertRaises(ConflictError):
                    player_actions.enqueue(
                        db,
                        identity,
                        action["key"],
                        "web-switch",
                        expected_character_id=self.main,
                    )
            self.assertIsNone(
                db.execute("SELECT 1 FROM objectives_player_actions").fetchone()
            )
            receipt = player_actions.enqueue(
                db, current, action["key"], "web-switch", expected_character_id=self.alt
            )
            self.assertEqual(receipt["status"], "pending")
            self.assertEqual(
                db.execute(
                    "SELECT character_id,generation FROM objectives_player_actions"
                ).fetchall(),
                [dict(character_id=self.alt, generation=generation)],
            )
            player_auth.logout(db, token)

        with self.store.connection() as db:
            with self.assertRaises(player_auth.Unauthorized):
                player_auth.authenticate(db, token)
            other_session = player_auth.authenticate(db, second["token"])
            self.assertEqual(other_session["character_id"], self.alt)
        self.assertEqual(self.native_state(), before)
        self.assertEqual(self.store.token(native, "api")["generation"], generation)
