"""Account-scoped player sessions follow the active character selected in World."""

import hashlib
import re
import secrets
from datetime import datetime, timedelta, timezone

SESSION_TTL = timedelta(hours=8)


class Unauthorized(ValueError):
    pass


def verify_account(store, credentials):
    if type(credentials) is not dict or set(credentials) != {"username", "password"}:
        raise ValueError("Expected native account credentials")
    username, password = credentials["username"], credentials["password"]
    if (
        type(username) is not str
        or not re.fullmatch(r"[A-Za-z0-9_-]{3,32}", username)
        or type(password) is not str
        or not 8 <= len(password) <= 256
    ):
        raise ValueError("Invalid native account credentials")
    # Store.authenticate checks the password and access policy only. In particular,
    # it never calls begin_session, issues game tokens or replaces a World lease.
    try:
        account = store.authenticate(username, password)
    except ValueError:
        raise Unauthorized("Native account verification failed") from None
    return account


def login(store, credentials, *, allow_admin=True):
    """Grant web access in one transaction. World owns the game login."""
    return _login(store, credentials, allow_admin=allow_admin, launcher=False)


def launcher_login(store, credentials):
    """Give the desktop client a short-lived, single-use player link."""
    return _login(store, credentials, allow_admin=False, launcher=True)["token"]


def _login(store, credentials, *, allow_admin, launcher):
    from wakfu_server.admin_sessions import grant_portal_session, portal_operator
    from wakfu_server.account_bans import require_access
    from .repository import ConflictError

    account = verify_account(store, credentials)
    with store.connection() as db:
        try:
            require_access(db, account["id"], store.now())
        except ValueError:
            raise Unauthorized("Native account verification failed") from None
        operator = portal_operator(db, account["id"]) if allow_admin else None
        expires = store.now() + (timedelta(minutes=2) if launcher else SESSION_TTL)
        try:
            identity = resolve_account(db, {"account_id": account["id"]})
        except Unauthorized:
            if not operator:
                raise ConflictError(
                    "Create a character in Wakemu, then sign in again."
                ) from None
            result = dict(
                token=secrets.token_urlsafe(32), character_id=None, expires_at=expires
            )
        else:
            db.execute(
                "DELETE FROM objectives_player_tokens WHERE expires_at<CURRENT_TIMESTAMP"
            )
            if launcher:
                return _issue_token(db, identity, "", expires, kind="launch")
            result = _issue_token(db, identity, "", expires, kind="session")
        if operator:
            grant_portal_session(db, store, operator, result["token"])
        result.update(
            is_admin=bool(operator), has_character=result["character_id"] is not None
        )
        return result


def logout(db, bearer):
    token_hash = digest(bearer)
    db.execute("DELETE FROM admin_panel_sessions WHERE token_sha256=%s", (token_hash,))
    db.execute(
        "DELETE FROM objectives_player_tokens WHERE digest=%s AND kind='session'",
        (token_hash,),
    )


def digest(token):
    if type(token) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        raise Unauthorized("Invalid player credential")
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def validate_owner(db, identity):
    row = db.execute(
        "SELECT account_id,id AS character_id FROM characters WHERE account_id=%s AND id=%s AND deleted_at IS NULL",
        (identity["account_id"], identity["character_id"]),
    ).fetchone()
    if row is None:
        raise Unauthorized("Character unavailable or foreign")
    return dict(row)


def lock_account_reference(db, identity):
    """Fence an owned FK reference before an insert locks its selected lease."""
    account_id, character_id = identity.get("account_id"), identity.get("character_id")
    if any(
        type(value) is not int or not 0 < value < 2**63
        for value in (account_id, character_id)
    ):
        raise Unauthorized("Invalid player account or character")
    if (
        db.execute(
            "SELECT a.id FROM accounts a JOIN characters c ON c.account_id=a.id "
            "WHERE a.id=%s AND c.id=%s AND c.deleted_at IS NULL FOR KEY SHARE OF a",
            (account_id, character_id),
        ).fetchone()
        is None
    ):
        raise Unauthorized("Character unavailable or foreign")


def live_identity(db, identity, *, lock=False):
    """Resolve the current selected lease, without trusting an old link generation."""
    return db.execute(
        "SELECT s.account_id,s.character_id,s.generation,s.expires_at "
        "FROM sessions s JOIN characters c ON c.id=s.character_id AND c.account_id=s.account_id "
        "WHERE s.account_id=%s "
        "AND s.expires_at>CURRENT_TIMESTAMP AND c.deleted_at IS NULL"
        + (" FOR UPDATE OF s" if lock else ""),
        (identity["account_id"],),
    ).fetchone()


def resolve_account(db, identity, *, lock=False):
    """The token names an account; the live lease names its current game actor."""
    current = live_identity(db, identity, lock=lock)
    if current:
        return dict(
            account_id=identity["account_id"],
            character_id=current["character_id"],
            generation=current["generation"],
            expires_at=identity.get("expires_at"),
        )
    fallback = db.execute(
        "SELECT id FROM characters WHERE account_id=%s AND deleted_at IS NULL "
        "ORDER BY (id=%s) DESC,id LIMIT 1",
        (identity["account_id"], identity.get("character_id")),
    ).fetchone()
    if fallback is None:
        raise Unauthorized("No character is available on this account")
    return dict(
        account_id=identity["account_id"],
        character_id=fallback["id"],
        generation=None,
        expires_at=identity.get("expires_at"),
    )


def validate_identity(db, identity, *, lock=False):
    row = live_identity(db, identity, lock=lock)
    if (
        row is None
        or row["generation"] != identity.get("generation")
        or row["character_id"] != identity.get("character_id")
    ):
        raise Unauthorized("Connect this character in World to use game actions")
    return dict(row)


def issue_embed(db, account_id, character_id):
    validate_owner(db, dict(account_id=account_id, character_id=character_id))
    token = secrets.token_urlsafe(32)
    db.execute(
        "DELETE FROM objectives_player_tokens WHERE expires_at<CURRENT_TIMESTAMP"
    )
    db.execute(
        "INSERT INTO objectives_player_tokens(digest,kind,account_id,character_id,generation,expires_at) VALUES(%s,'embed',%s,%s,'',CURRENT_TIMESTAMP+INTERVAL '30 days')",
        (digest(token), account_id, character_id),
    )
    return token


def issue_launch(db, account_id, character_id, generation):
    # Token insertion needs its account FK before the selected-session lock.
    lock_account_reference(db, dict(account_id=account_id, character_id=character_id))
    # In-game issuance still comes from the actual connected selected character.
    validate_identity(
        db,
        dict(account_id=account_id, character_id=character_id, generation=generation),
        lock=True,
    )
    return issue_embed(db, account_id, character_id)


def exchange_launch(db, token):
    token_digest = digest(token)
    candidate = db.execute(
        "SELECT * FROM objectives_player_tokens WHERE digest=%s AND kind IN ('launch','embed') AND expires_at>CURRENT_TIMESTAMP",
        (token_digest,),
    ).fetchone()
    if candidate is None:
        raise Unauthorized("Player link is invalid or expired")
    identity = resolve_account(db, candidate)
    if candidate["kind"] == "launch":
        lock_account_reference(db, candidate)
        generation = candidate["generation"]
        # Only legacy links are tied to a selected World lease.
        if generation:
            validate_identity(db, candidate, lock=True)
        consumed = db.execute(
            "UPDATE objectives_player_tokens SET consumed_at=CURRENT_TIMESTAMP WHERE digest=%s AND kind='launch' AND consumed_at IS NULL AND expires_at>CURRENT_TIMESTAMP RETURNING digest",
            (token_digest,),
        ).fetchone()
        if consumed is None:
            raise Unauthorized("Launch link is invalid, expired or already used")
        ttl = timedelta(minutes=30) if generation else SESSION_TTL
        expires = datetime.now(timezone.utc) + ttl
    else:
        expires = candidate["expires_at"]
        generation = ""
    # Offline embeds retain the character originally selected by the issuer.
    session = _issue_token(db, candidate, generation, expires, kind="session")
    session["character_id"] = identity["character_id"]
    return session


def _issue_token(db, identity, generation, expires, *, kind):
    bearer = secrets.token_urlsafe(32)
    db.execute(
        "INSERT INTO objectives_player_tokens(digest,kind,account_id,character_id,generation,expires_at) VALUES(%s,%s,%s,%s,%s,%s)",
        (
            digest(bearer),
            kind,
            identity["account_id"],
            identity["character_id"],
            generation,
            expires,
        ),
    )
    return dict(token=bearer, expires_at=expires, character_id=identity["character_id"])


def authenticate(db, bearer):
    row = db.execute(
        "SELECT account_id,character_id,generation,expires_at FROM objectives_player_tokens t "
        "WHERE digest=%s AND kind='session' AND expires_at>CURRENT_TIMESTAMP "
        "AND NOT EXISTS (SELECT 1 FROM account_bans b WHERE b.account_id=t.account_id "
        "AND (b.expires_at IS NULL OR b.expires_at>CURRENT_TIMESTAMP))",
        (digest(bearer),),
    ).fetchone()
    if row is None:
        raise Unauthorized("Player session expired")
    if row["generation"]:
        # Existing legacy sessions keep their original narrow lease semantics.
        validate_identity(db, row)
        return dict(row)
    return resolve_account(db, row)
