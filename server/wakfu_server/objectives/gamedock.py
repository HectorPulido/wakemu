"""Operator-only GameDock bridge verifies native credentials without logging in."""

from . import player_auth


def launch(store, credentials):
    account = player_auth.verify_account(store, credentials)
    with store.connection() as db:
        identity = player_auth.resolve_account(db, {"account_id": account["id"]})
        token = player_auth.issue_embed(db, account["id"], identity["character_id"])
    return {"token": token, "valid_days": 30}
