"""Native public loot witnesses for the two Lower Slope inhibitor sources."""

from collections import defaultdict

from wakfu_server.combat_test_commands import winning_team_administrative_victory

KIND = "native_loot_objective"
PROFILE = "zinit-lower-slope-mercenary-relic-fire"

SCOPES = {
    4269: (22121, 7108, "archmonster", -1045, 80601),
    4292: (22122, 7109, "invasion", -1052, 79401),
    4293: (22122, 7109, "invasion", -1052, 79401),
    4296: (22122, 7109, "invasion", -1053, 80601),
    4297: (22122, 7109, "invasion", -1053, 80601),
}


def source_scope(monster):
    item, objective, kind, scenario, region = SCOPES[monster]
    del item, objective
    return dict(kind=kind, scenario_id=scenario, region_id=region)


def validates(row):
    scope = SCOPES.get(row["monster_reference"])
    if scope is None:
        return False
    item, objective, *_ = scope
    return (
        row["map_id"] == 1120
        and row["quest_id"] == 3375
        and row["item_reference"] == item
        and row["consumer"] == {"kind": KIND, "objective_id": objective}
        and row.get("public_group")
        == {
            "required_objectives": [],
            "loot_objective_id": objective,
            "source_scope": source_scope(row["monster_reference"]),
        }
    )


def validate_active_consumer(db, row):
    if db is None or not validates(row):
        raise ValueError("Invalid scoped native loot objective")
    selected = db.execute(
        "SELECT p.document FROM mission_toolkit_active a "
        "JOIN mission_toolkit_profiles p USING(profile_id,version) WHERE a.profile_id=%s",
        (PROFILE,),
    ).fetchone()
    if selected is None:
        raise ValueError("Scoped native loot objective has no active toolkit")
    expected = dict(
        quest_id=row["quest_id"],
        objective_id=row["consumer"]["objective_id"],
        maps=[row["map_id"]],
        instances=[0],
        count="operation",
        event=dict(kind="combat_loot", reference=row["item_reference"]),
    )
    matches = [
        binding
        for binding in selected["document"]["bindings"]
        if all(binding.get(key) == value for key, value in expected.items())
    ]
    if len(matches) != 1:
        raise ValueError(
            "Scoped native loot objective lost its exact delivered-item binding"
        )


def qualifies(db, row, group, roster, *, fight):
    """Check original membership, using the settlement transaction's fixed clock."""
    if fight is None or (
        any(e.get("kind") == "administrative_outcome" for e in fight.events)
        and not winning_team_administrative_victory(fight)
    ):
        return False
    scope = row["public_group"]["source_scope"]
    kind, scenario, region = (scope[k] for k in ("kind", "scenario_id", "region_id"))
    if kind == "archmonster":
        # A genuine birth is a single dedicated original group.
        if len(roster) != 1:
            return False
        identity, reference = next(iter(roster.items()))
        return (
            db.execute(
                "SELECT 1 FROM archmonster_spawn_births b JOIN archmonster_spawn_publications p USING(spawn_id) "
                "WHERE b.map_id=%s AND b.world_instance_id=0 AND b.group_id=%s "
                "AND b.scenario_id=%s AND b.region_id=%s AND b.monster_id=%s AND b.monster_reference=%s",
                (
                    group["map_id"],
                    group["group_id"],
                    scenario,
                    region,
                    identity,
                    reference,
                ),
            ).fetchone()
            is not None
        )

    # Combat rewards run before group settlement (still 'fighting'). Movement
    # can advance the world revision after birth without changing the owned
    # group or its original roster. The claim advances it once more.
    event_records = db.execute(
        """WITH clock AS (
          SELECT floor(extract(epoch FROM transaction_timestamp())*1000)::bigint AS ms
        )
        SELECT e.instance_id,m.monster_id,m.monster_reference
        FROM environmental_event_instances e
        JOIN environmental_runtime_profiles p USING(profile_key,version)
        JOIN environmental_event_groups g USING(instance_id)
        JOIN environmental_event_group_members m
          ON m.instance_id=e.instance_id AND m.group_id=g.group_id
        JOIN environmental_owned_groups owned
          ON owned.instance_id=e.instance_id AND owned.map_id=e.map_id
          AND owned.world_instance_id=e.world_instance_id AND owned.group_id=g.group_id
        JOIN environmental_event_memberships member
          ON member.instance_id=e.instance_id AND member.entity_id=g.group_id
          AND member.entity_kind='group' AND member.spawn_owned
        CROSS JOIN clock
        WHERE e.map_id=%s AND e.world_instance_id=0 AND g.group_id=%s
          AND g.admitted_revision<=%s AND p.native_scenario_id=%s AND e.region_id=%s
          AND e.profile_key=%s AND p.family='monster_defeat'
          AND e.started_at_ms<=clock.ms AND clock.ms<e.deadline_ms
          AND (owned.retired_at_ms IS NULL OR owned.retired_at_ms>clock.ms)
          AND (e.state='active' OR e.terminal_at_ms>clock.ms)""",
        (
            group["map_id"],
            group["group_id"],
            group["revision"] - 1,
            scenario,
            region,
            f"group-native-{-scenario}-{group['map_id']}-{region}",
        ),
    ).fetchall()
    grouped = defaultdict(set)
    for member in event_records:
        grouped[member["instance_id"]].add(
            (member["monster_id"], member["monster_reference"])
        )
    return sum(members == set(roster.items()) for members in grouped.values()) == 1
