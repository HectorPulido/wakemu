"""Explicit local Neo activity access limited to named character owners."""

import re
from dataclasses import dataclass

from . import neo_raid_contracts as neo

SETTING = "local_neo_raid_v1"


@dataclass(frozen=True)
class Scope:
    revision: str
    unlocked: int
    routes: tuple[tuple[int, str, int], ...]

    def route_pins(self):
        return {dungeon: (key, version) for dungeon, key, version in self.routes}


def for_owner(db, character):
    """Read the authored local scope without modifying the realm Neo flag."""
    if character is None:
        return None
    row = db.execute("SELECT value FROM settings WHERE name=%s", (SETTING,)).fetchone()
    if row is None:
        return None
    value = row["value"]
    if (
        not isinstance(value, dict)
        or set(value) != {"version", "revision", "unlocked", "owners", "routes"}
        or type(value["version"]) is not int
        or value["version"] != 1
        or not isinstance(value["revision"], str)
        or re.fullmatch(r"[0-9a-f]{64}", value["revision"]) is None
        or type(value["unlocked"]) is not int
        or not 0 <= value["unlocked"] <= 11
        or not isinstance(value["owners"], list)
        or not isinstance(value["routes"], list)
    ):
        raise ValueError("Invalid isolated Neo raid publication")
    owners, routes = set(), {}
    for owner in value["owners"]:
        if (
            not isinstance(owner, list)
            or len(owner) != 2
            or any(type(part) is not int or part <= 0 for part in owner)
            or tuple(owner) in owners
        ):
            raise ValueError("Invalid isolated Neo raid owner identity")
        owners.add(tuple(owner))
    for row in value["routes"]:
        if (
            not isinstance(row, list)
            or len(row) != 3
            or type(row[0]) is not int
            or row[0] not in neo.BY_DUNGEON
            or row[0] in routes
            or not isinstance(row[1], str)
            or re.fullmatch(r"native_neo_raid_[0-9]+", row[1]) is None
            or row[1] != f"native_neo_raid_{row[0]}"
            or type(row[2]) is not int
            or row[2] <= 0
        ):
            raise ValueError("Invalid isolated Neo raid route pin")
        routes[row[0]] = tuple(row)
    if (character.get("account_id"), character.get("id")) not in owners:
        return None
    return Scope(value["revision"], value["unlocked"], tuple(routes.values()))
