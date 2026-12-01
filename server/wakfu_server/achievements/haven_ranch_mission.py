"""Journal and starter rewards for the owned Emerald Haven Place introduction."""

from . import mission_toolkit

PROFILE = "haven-ranch-introduction"


def settle_emerald_entry(store, account_id, generation, character, ranch):
    """Use a server-admitted private arrival without overwriting the public save."""
    if (
        (ranch.biome_id, character.get("map_id")) != (1, 1440)
        or character.get("account_id") != account_id
        or not ranch.parent.is_owner
        or not ranch.owns(character)
    ):
        return []
    ranch.validate_lease(generation)
    with store.connection() as db:
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
        store.lock_character(db, account_id, generation, character["id"], selected=True)
        current = store.character(account_id, character["id"], db)
        private = dict(current, map_id=1440, instance_id=ranch.inside["instance_id"])
        return mission_toolkit.settle(
            db,
            store,
            private,
            "owned-emerald-haven-ranch-entry",
            "haven_ranch_entered",
            1,
            only_profile=PROFILE,
        )
