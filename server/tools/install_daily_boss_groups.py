"""Add reviewed native final-room group objectives to future daily selections."""

import argparse
import json
import os

from wakfu_server.dungeon_runtime_config import canonical_hash
from wakfu_server.maps import daily_hunter_npc as daily, weekly_hunter_npc as weekly
from wakfu_server.objectives import environmental_daily_selection as selection
from wakfu_server.objectives import environmental_recurring_storage as recurring
from wakfu_server.postgres import Database

GROUPS = {
    5272: recurring.DAILY_GROUP_POLICY,
    5273: recurring.DAILY_GROUP_POLICY,
    5400: recurring.environmental_daily_boss_groups.HENCHMEN_POLICY,
}


def install(db, *, apply=False, contracts=None):
    contracts = GROUPS if contracts is None else contracts
    lock = " FOR UPDATE OF a" if apply else ""
    active = db.execute(
        "SELECT a.pool_version,p.interpretation_policy,p.sealed "
        "FROM recurring_hunter_daily_active a JOIN recurring_hunter_daily_pools p USING(pool_version) "
        "WHERE a.singleton" + lock
    ).fetchone()
    if (
        not active
        or not active["sealed"]
        or active["interpretation_policy"] != selection.POLICY
    ):
        raise ValueError("Missing sealed daily hunter selection pool")
    old_pool = active["pool_version"]
    old_members = db.execute(
        "SELECT category_id,definition_id,version FROM recurring_hunter_daily_members "
        "WHERE pool_version=%s ORDER BY category_id,definition_id,version",
        (old_pool,),
    ).fetchall()
    members = old_members.copy()
    for identity, expected_policy in contracts.items():
        source, _, _ = recurring._load(db, identity, 1)
        if source["interpretation_policy"] != expected_policy:
            raise ValueError("Invalid review scope for daily boss groups")
        authority = source["daily_target_authority"]
        route = db.execute(
            "SELECT policy_version FROM dungeon_runtime_active_configurations WHERE route_key=%s",
            (authority["route_key"],),
        ).fetchone()
        if (
            route is None
            or route["policy_version"] != authority["route_policy_version"]
        ):
            raise ValueError(
                "Daily boss group route is not its attested active version"
            )
        member = dict(
            category_id=authority["category_id"], definition_id=identity, version=1
        )
        if member not in members:
            members.append(member)
        if apply:
            db.execute(
                "INSERT INTO recurring_hunter_acceptance_sources VALUES(%s,1,'npc_dialogue',%s,%s,%s) "
                "ON CONFLICT DO NOTHING",
                (identity, weekly.REFERENCE, weekly.ACTION, daily.POLICY),
            )
    added = len(members) - len(old_members)
    if not added:
        return dict(
            pool_version=old_pool,
            added=0,
            previous_members=len(old_members),
            applied=apply,
        )
    members.sort(
        key=lambda member: (
            member["category_id"],
            member["definition_id"],
            member["version"],
        )
    )
    digest = canonical_hash(members)
    pool = "wakemu.daily-boss-groups-" + digest[:16]
    if apply:
        db.execute(
            "INSERT INTO recurring_hunter_daily_pools VALUES(%s,%s,%s,false)",
            (pool, selection.POLICY, digest),
        )
        for member in members:
            db.execute(
                "INSERT INTO recurring_hunter_daily_members VALUES(%s,%s,%s,%s)",
                (
                    pool,
                    member["category_id"],
                    member["definition_id"],
                    member["version"],
                ),
            )
        db.execute(
            "UPDATE recurring_hunter_daily_pools SET sealed=true WHERE pool_version=%s",
            (pool,),
        )
        db.execute(
            "UPDATE recurring_hunter_daily_active SET pool_version=%s WHERE singleton",
            (pool,),
        )
    return dict(
        pool_version=pool, added=added, previous_members=len(old_members), applied=apply
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    database = Database(
        os.environ["WAKFU_DATABASE_URL"],
        password_file=os.environ.get("WAKFU_DATABASE_PASSWORD_FILE"),
    )
    with database.connection() as db:
        print(json.dumps(install(db, apply=args.apply), sort_keys=True))


if __name__ == "__main__":
    main()
