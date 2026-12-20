"""Bounded operator sessions that survive administration service restarts."""

import hashlib
import hmac
import secrets
import threading
import time

SESSION_SECONDS = 8 * 3600
SESSION_LIMIT = 100


class SessionCapacity(ValueError):
    """The operator already has the maximum number of active sessions."""


class MemoryAdminSessions:
    """Isolated HTTP test services have no backing database."""

    def __init__(self):
        self.sessions = {}
        self.lock = threading.Lock()

    def create(self, token, username, csrf_token):
        with self.lock:
            now = time.time()
            self.sessions = {
                key: value
                for key, value in self.sessions.items()
                if value["expires"] > now
            }
            if len(self.sessions) >= SESSION_LIMIT:
                raise SessionCapacity("Too many administrator sessions")
            session = dict(
                username=username, csrf_token=csrf_token, expires=now + SESSION_SECONDS
            )
            self.sessions[token] = session
            return dict(session)

    def get(self, token):
        with self.lock:
            session = self.sessions.get(token)
            if session is None or session["expires"] <= time.time():
                self.sessions.pop(token, None)
                return None
            return dict(session)

    def revoke(self, token):
        with self.lock:
            self.sessions.pop(token, None)


class PostgresAdminSessions:
    def __init__(self, store, credential_revision):
        self.store = store
        self.credential_revision = credential_revision

    @staticmethod
    def token_hash(token):
        return hashlib.sha256(token.encode()).hexdigest()

    def create(self, token, username, csrf_token):
        with self.store.connection() as db:
            self.insert(db, token, username, csrf_token)
        return dict(username=username, csrf_token=csrf_token)

    def insert(self, db, token, username, csrf_token):
        db.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
            ("admin_sessions:" + username,),
        )
        db.execute(
            "DELETE FROM admin_panel_sessions WHERE expires_at <= CURRENT_TIMESTAMP "
            "OR (username=%s AND credential_revision<>%s)",
            (username, self.credential_revision),
        )
        count = db.execute(
            "SELECT count(*) AS n FROM admin_panel_sessions WHERE username=%s",
            (username,),
        ).fetchone()["n"]
        if count >= SESSION_LIMIT:
            raise SessionCapacity("Too many administrator sessions")
        db.execute(
            "INSERT INTO admin_panel_sessions(token_sha256,username,csrf_token,credential_revision,expires_at) "
            "VALUES(%s,%s,%s,%s,CURRENT_TIMESTAMP + interval '8 hours')",
            (
                self.token_hash(token),
                username,
                csrf_token,
                self.credential_revision,
            ),
        )

    def get(self, token):
        if not isinstance(token, str) or not 1 <= len(token) <= 128:
            return None
        with self.store.connection() as db:
            row = db.execute(
                "SELECT username,csrf_token FROM admin_panel_sessions "
                "WHERE token_sha256=%s AND credential_revision=%s AND expires_at>CURRENT_TIMESTAMP",
                (self.token_hash(token), self.credential_revision),
            ).fetchone()
        return None if row is None else dict(row)

    def revoke(self, token):
        with self.store.connection() as db:
            db.execute(
                "DELETE FROM admin_panel_sessions WHERE token_sha256=%s",
                (self.token_hash(token),),
            )


def _revision(account):
    # Separate password-authenticated portal sessions from standalone cookies.
    return hashlib.sha256(
        b"wakemu-portal-v1:"
        + str(account["id"]).encode()
        + b":"
        + bytes(account["password_hash"])
    ).hexdigest()


def portal_operator(db, account_id):
    account = db.execute(
        "SELECT id,username,is_admin,password_hash FROM accounts WHERE id=%s",
        (account_id,),
    ).fetchone()
    return account if account and account["is_admin"] else None


def grant_portal_session(db, store, account, token):
    """Called only inside a verified native password login, never on embed exchange."""
    PostgresAdminSessions(store, _revision(account)).insert(
        db, token, account["username"], secrets.token_urlsafe(32)
    )


def portal_session(db, token):
    """Require a direct sign-in and current account permissions on every request."""
    if not isinstance(token, str) or len(token) != 43:
        return None
    account = db.execute(
        "SELECT a.id,a.username,a.is_admin,a.password_hash,s.csrf_token,s.credential_revision,"
        "EXISTS(SELECT 1 FROM objectives_player_tokens t JOIN characters c ON c.account_id=t.account_id "
        "WHERE t.digest=s.token_sha256 AND t.account_id=a.id AND t.kind='session' "
        "AND t.expires_at>CURRENT_TIMESTAMP AND c.deleted_at IS NULL) AS has_character "
        "FROM admin_panel_sessions s JOIN accounts a ON a.username_key=lower(s.username) "
        "WHERE s.token_sha256=%s AND s.expires_at>CURRENT_TIMESTAMP "
        "AND NOT EXISTS (SELECT 1 FROM account_bans b WHERE b.account_id=a.id "
        "AND (b.expires_at IS NULL OR b.expires_at>CURRENT_TIMESTAMP))",
        (PostgresAdminSessions.token_hash(token),),
    ).fetchone()
    if not account or not account["is_admin"]:
        return None
    if not hmac.compare_digest(account["credential_revision"], _revision(account)):
        return None
    return {key: account[key] for key in ("username", "csrf_token", "has_character")}


def revoke_account_web_sessions(db, account_id, *, include_player=True):
    """Run under the account lock before a rename, password reset or suspension."""
    db.execute(
        "DELETE FROM admin_panel_sessions WHERE username=(SELECT username FROM accounts WHERE id=%s)",
        (account_id,),
    )
    if include_player:
        db.execute(
            "DELETE FROM objectives_player_tokens WHERE account_id=%s", (account_id,)
        )
