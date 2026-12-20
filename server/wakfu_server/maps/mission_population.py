"""Maintain small renewable wild populations in occupied quest habitats.

The normal Rust population planner still owns first settlement, maturation and
reproduction. This World poll only supplies missing regular wild forms. It
never reuses a defeated group, a prior actor ID, or a quest encounter roster.
"""

from collections import Counter, defaultdict
from time import monotonic

from wakfu_server.performance_profiler import PROFILER

POLL_SECONDS = 30
REFRESH_SECONDS = 60
CLEAR_GRACE_SECONDS = 300
MINIMUM = 3
BATCH = 4
# Retain just the public item references for one reviewed publication. Recheck
# the physical settings row in the same statement that reads a changed value.
_turnin_cache = (None, {})
_encounter_cache = (None, None, frozenset(), frozenset())


def _ordinary(family, blocked):
    from .monster_minigame_policy import exclusion_reason

    if not family.get("resource_references"):
        return set()
    return {
        row["reference"]
        for tier in family["tiers"]
        for row in tier["candidates"]
        if row["boss_classification"] == "regular"
        and not row["world_properties"]
        and row["reference"] not in blocked
        and not exclusion_reason(row["reference"])
    }


def _public_turnins(document):
    """Join reviewed payments to their exact public speaker placement."""
    from .achievements.conversation import placement_signature

    def choice(row):
        return tuple(
            row[k] for k in ("reference_id", "action_id", "node_id", "choice_id")
        )

    speakers = {
        placement_signature(row): row["map_id"]
        for placement in document["placements"]
        if (row := placement["row"])["instance_id"] == 0 and row["enabled"]
    }
    payments = {
        choice(row): {item["item_reference"] for item in row.get("items", [row])}
        for row in document.get("turnins", ())
    }
    items = defaultdict(set)
    for field in ("bindings", "alternative_bindings"):
        for edge in document.get(field, ()):
            mid = speakers.get(edge["placement_sha256"])
            if mid is not None and choice(edge) in payments:
                items[mid].update(payments[choice(edge)])
    return {mid: frozenset(refs) for mid, refs in items.items()}


def _published_turnins(db):
    from . import quest_npc
    from .achievements import conversation

    global _turnin_cache
    revision, items = _turnin_cache
    row = db.execute(
        """SELECT revision, CASE WHEN revision = %s::text THEN NULL ELSE value END AS value
           FROM (SELECT ROW(current_database(), pg_postmaster_start_time(),
                            tableoid, xmin, ctid)::text AS revision, value
                 FROM settings WHERE name=%s) published""",
        (revision, quest_npc.SETTING),
    ).fetchone()
    if row is None:
        return {}
    if row["revision"] != revision:
        document = row["value"]
        items = (
            _public_turnins(document)
            if conversation._digest(document) == quest_npc.source_contract_digest()
            else {}
        )
        _turnin_cache = (row["revision"], items)
    return items


def _delivery_forms(ordinary, items, drops, *, activations=()):
    """Payments need unconditional loot. Public starts also prove non-dungeon scope."""
    from .combat_drops import _row_is_eligible

    return {
        ref
        for ref in ordinary
        if any(
            (
                row["reference_id"] in activations
                or (row["reference_id"] in items and row["conditions"] == [])
            )
            and row["probability"] > 0
            and _row_is_eligible(
                row, fight_context={"in_dungeon": False}, effective_prospection=0
            )
            for row in drops.get(ref, ())
        )
    }


def _wild_loot_sources(db, bindings):
    """Require a published loot counter and its matching plain public group."""
    from . import native_quest_complex_loot as loot
    from .combat_drops import native_drop_catalog

    for row in loot.contracts():
        gate = row.get("public_group", {})
        if (
            set(gate) != {"required_objectives", "loot_objective_id"}
            or "dungeon_final" in row
        ):
            continue
        key = (
            row["map_id"],
            row["quest_id"],
            gate["loot_objective_id"],
            row["item_reference"],
        )
        # A counter may delegate its entire location scope to this contract.
        # Only a validated plain public group can supply the missing map.
        if key not in bindings and (None, *key[1:]) not in bindings:
            continue
        ref = row["monster_reference"]
        drops = native_drop_catalog()["monsters"].get(ref, ())
        try:
            loot.validate_native(row, drops, db=db)
        except ValueError:
            # Missing consumer or a stale loot row cannot authorize a habitat.
            continue
        yield row["map_id"], ref


def _encounter_roles(db, providers):
    """Do not infer wild loot sources from actors unique to optional encounters."""
    global _encounter_cache
    previous, revision, bosses, optional_only = _encounter_cache
    providers = frozenset(providers)
    if providers != previous:
        revision = None
    # One statement keeps the revision and its plans on the same snapshot.
    # On a hit PostgreSQL skips expanding the room JSON entirely. Archmonster
    # sources change independently and are always read from the current snapshot.
    published = db.execute(
        """WITH active AS MATERIALIZED (
               SELECT a.route_key, q.configuration,
                      ROW(a.route_key, a.policy_version, a.tableoid, a.xmin, a.ctid,
                          q.tableoid, q.xmin, q.ctid)::text AS identity
               FROM dungeon_runtime_active_configurations a
               JOIN dungeon_runtime_configurations q USING(route_key, policy_version)
           ), published AS (
               SELECT ROW(current_database(), pg_postmaster_start_time(),
                          md5(string_agg(identity, ',' ORDER BY route_key)))::text AS revision
               FROM active
           )
           SELECT revision, ARRAY(SELECT monster_reference FROM archmonster_spawn_sources) AS archmonsters,
                  CASE WHEN revision IS DISTINCT FROM %s::text THEN (
                      SELECT coalesce(json_agg(roles), '[]') FROM (
                          SELECT (m->>'ref_id')::int breed, m->>'role'='boss' boss,
                                 room->'order' AS room_order,
                                 CASE WHEN m->>'role'<>'boss'
                                      THEN configuration#>'{topology,optional_room_policy}' END AS policy
                          FROM active, jsonb_array_elements(configuration->'compiled_plan'->'rooms') room,
                               jsonb_array_elements(room->'monsters') m
                          WHERE m->>'role'='boss' OR (m->>'ref_id')::int=ANY(%s)
                      ) roles
                  ) END AS roles
           FROM published""",
        (revision, sorted(providers)),
    ).fetchone()
    if published["revision"] != revision:
        bosses, optional_only = _classify_roles(published["roles"])
        _encounter_cache = providers, published["revision"], bosses, optional_only
    return bosses.union(published["archmonsters"]), optional_only


def _classify_roles(rows):
    from .dungeon_optional_rooms import POLICY

    blocked, optional, required = set(), set(), set()
    for row in rows:
        ref = row["breed"]
        if row["boss"]:
            blocked.add(ref)
            continue
        policy = row["policy"] or {}
        if policy.get("policy") == POLICY and any(
            room["order"] == row["room_order"] for room in policy["optional_rooms"]
        ):
            optional.add(ref)
        else:
            required.add(ref)
    return frozenset(blocked), frozenset(optional - required)


def targets(db):
    """Intersect published public objectives with native regional habitats."""
    from .monster_initial_population import REGIONS
    from .monster_family_stages import FAMILIES
    from . import percedal_training_dialogue as dialogue
    from .achievements import percedal_training, scoped_combat_missions

    from .combat_drops import native_drop_catalog

    turnins = _published_turnins(db)
    ordinary = {fid: _ordinary(family, ()) for fid, family in FAMILIES.items()}
    deliveries = defaultdict(set)
    activations = defaultdict(set)
    declared = {
        row["reference"]: row for row in scoped_combat_missions.declarations()["scopes"]
    }
    exact = defaultdict(set)
    scoped = defaultdict(set)
    loot_bindings = set()
    for row in db.execute(
        """SELECT b, activation FROM mission_toolkit_profiles JOIN mission_toolkit_active
           USING(profile_id,version) CROSS JOIN LATERAL (
               SELECT b, false AS activation FROM jsonb_array_elements(document->'bindings') b
               WHERE b->'event'->>'kind' IN ('monster_defeat','scoped_monster_defeat','combat_loot')
               UNION ALL
               SELECT b, true FROM jsonb_array_elements(document->'activations') b
               WHERE b->'event'->>'kind'='combat_loot'
           ) events"""
    ):
        b = row["b"]
        if b.get("owned_route"):
            continue
        event = b["event"]
        if (
            event["kind"] == "combat_loot"
            and not row["activation"]
            and "maps" not in b
            and "instances" not in b
        ):
            loot_bindings.add(
                (None, b["quest_id"], b["objective_id"], event["reference"])
            )
            continue
        if b.get("instances") != [0]:
            continue
        for m in b.get("maps", ()):
            if row["activation"]:
                activations[m].add(event["reference"])
                continue
            if event["kind"] == "combat_loot":
                loot_bindings.add(
                    (m, b["quest_id"], b["objective_id"], event["reference"])
                )
                continue
            if event["kind"] == "monster_defeat":
                exact[m].add(event["reference"])
                continue
            scope = declared.get(event["reference"])
            if (
                not scope
                or m not in scope["maps"]
                or (scope["quest_id"], scope["objective_id"])
                != (b["quest_id"], b["objective_id"])
            ):
                continue
            for region in scope["regions"]:
                for fid in scope["families"]:
                    forms = ordinary.get(fid, set())
                    scoped[m, region].update(
                        forms.intersection(scope.get("breeds", forms))
                    )
    drops = native_drop_catalog()["monsters"] if turnins or activations else {}
    for (mid, _), region in REGIONS.items():
        if (mid in turnins or mid in activations) and region.get(
            "monster_capacity", 0
        ) > 0:
            for family in region["monster_families"]:
                local = ordinary.get(family["family_id"], ())
                deliveries[mid].update(
                    _delivery_forms(
                        local,
                        turnins.get(mid, ()),
                        drops,
                        activations=activations.get(mid, ()),
                    )
                )
    if loot_bindings:
        for mid, ref in _wild_loot_sources(db, loot_bindings):
            deliveries[mid].add(ref)
    blocked, optional = _encounter_roles(db, set().union(*deliveries.values()))
    for forms in ordinary.values():
        forms.difference_update(blocked)
    for forms in deliveries.values():
        forms.difference_update(optional)
    if dialogue._enabled(db):
        for quest in dialogue._scope(db):
            assignment = percedal_training.ASSIGNMENTS[quest]
            for m in assignment.habitats:
                exact[m].add(assignment.breed)
    adventures = set()
    for row in db.execute(
        "SELECT o->'filters' filters FROM objectives_definitions, "
        "jsonb_array_elements(definition->'objectives') o "
        "WHERE definition->'enabled'='true'::jsonb AND o->>'event'='original_monster_killed' "
        "AND definition->>'kind' IN ('daily','recurring','weekly','onboarding','task')"
    ):
        filters = row["filters"]
        if set(filters) == {"references"}:
            adventures.update(filters["references"])
    result = {}
    for key, region in REGIONS.items():
        if region.get("monster_capacity", 0) <= 0:
            continue
        wanted = exact[key[0]] | scoped[key] | adventures | deliveries[key[0]]
        matches = {}
        for family in region["monster_families"]:
            fid = family["family_id"]
            forms = wanted.intersection(ordinary.get(fid, ()))
            if forms:
                matches[fid] = frozenset(forms)
        if matches:
            result[key] = matches
    return result


def _region(map_id, actor):
    from .territory_cells import region_at

    try:
        return region_at(map_id, actor["x"], actor["y"])
    except ValueError:
        return None


def _deficits(map_id, region_id, wanted, groups):
    living = Counter(
        member["ref"]
        for group in groups
        for member in group["members"]
        if _region(map_id, member) == region_id
    )
    return living, {
        ref: MINIMUM - living[ref]
        for forms in wanted.values()
        for ref in forms
        if living[ref] < MINIMUM
    }


def _enabled(db, map_id, region_id):
    # Initial population is a one-time Rust proposal. Leave its marker and
    # pending publication alone. A recent local or global clear takes priority.
    return (
        db.execute(
            "SELECT 1 FROM monster_initial_population i "
            "JOIN settings s ON s.name='monster_initial_population' "
            "WHERE i.map_id=%s AND i.instance_id=0 AND i.region_id=%s "
            "AND s.value->'enabled'='true'::jsonb "
            "AND NOT EXISTS (SELECT 1 FROM ecology_admin_operations "
            "WHERE command IN ('!nuke','!nuke-all') "
            "AND created_at >= CURRENT_TIMESTAMP - %s * INTERVAL '1 second' "
            "AND (outcome->'scopes' @> jsonb_build_array(jsonb_build_array(%s::int,0,%s::int)) "
            "OR outcome->'scopes' @> jsonb_build_array(jsonb_build_array(%s::int,0,null))))",
            (map_id, region_id, CLEAR_GRACE_SECONDS, map_id, region_id, map_id),
        ).fetchone()
        is not None
    )


def _position(row):
    return row["x"], row["y"], row["z"]


def plan(db, map_id, region_id, wanted, *, players=(), prepared=None):
    """Read-only proposal. The caller rechecks occupancy before registration."""
    from . import (
        ecology_admin_planner as planner,
        monster_population_capacity as capacity,
    )
    from .monster_reproduction import validate_policy
    from .combat_actor_snapshot import native_actor_catalog

    if not wanted or not _enabled(db, map_id, region_id):
        return []
    state = capacity.snapshot(db, map_id, 0)
    living, missing = _deficits(
        map_id, region_id, wanted, state["groups"] + state["reservations"]
    )
    if not missing:
        return []
    config = validate_policy(
        db.execute(
            "SELECT value FROM settings WHERE name='monster_reproduction'"
        ).fetchone()["value"]
    )
    if state["group_count"] >= config["max_zone_groups"]:
        return []
    native = (
        prepared
        if prepared is not None
        else planner.prepare(map_id, region_id, point_npcs=True)
    )
    if native["point_npcs"] is not True:
        raise ValueError("Mission population requires point NPC placement authority")
    room = min(
        BATCH,
        config["max_members"],
        config["max_zone_members"] - state["members"],
        native["capacity"] - sum(living.values()),
    )
    if room <= 0:
        return []
    profiles = native_actor_catalog()["npc_profiles"]
    candidates = {
        fid: [
            row
            for row in native["all_candidates"].get(fid, ())
            if row["reference"] in refs
            and row["reference"] in missing
            and profiles[str(row["reference"])]["physical_radius"] == 0
        ]
        for fid, refs in wanted.items()
    }
    candidates = {fid: rows for fid, rows in candidates.items() if rows}
    if not candidates:
        return []
    # Prefer an extinct form over one that still has a viable parent.
    family = max(
        candidates,
        key=lambda fid: max(missing[r["reference"]] for r in candidates[fid]),
    )
    unique = {r["reference"]: r for r in candidates[family]}
    rows = sorted(unique.values(), key=lambda r: -missing[r["reference"]])
    forms = [r for n in range(MINIMUM) for r in rows if missing[r["reference"]] > n][
        :room
    ]
    blocked = set(capacity.physical_cells(db, map_id, 0))
    blocked.update(_position(m) for g in state["reservations"] for m in g["members"])
    blocked.update(
        _position(r)
        for r in db.execute(
            "SELECT x,y,z FROM planted_resources WHERE map_id=%s AND instance_id=0",
            (map_id,),
        )
    )
    blocked.update(_position(r) for r in players)
    # Reuse genesis' connected-cell planner with a single eligible family.
    # Each candidate appears exactly as many times as its remaining deficit.
    groups = planner.plan_groups(
        map_id,
        region_id,
        {},
        blocked,
        group_counts={},
        capacity=room,
        max_groups=1,
        member_budget=room,
        member_target=len(forms),
        max_members=BATCH,
        prepared=dict(native, all_candidates={family: forms}),
    )
    if not groups or any(_region(map_id, row) != region_id for row in groups[0]):
        return []
    if Counter(row["reference"] for row in groups[0]) - Counter(missing):
        raise ValueError("Mission population proposal exceeds the current shortage")
    return groups[0]


def _register(db, groups, map_id, region_id, rows):
    from .npc_actor_identity import allocate_block
    from .monsters import owned_instance
    from .combat_monster_world import spawn_group

    first = allocate_block(db, len(rows))
    members = [
        owned_instance(
            row["reference"],
            row["level"],
            -(first + i),
            map_id=map_id,
            x=row["x"],
            y=row["y"],
            z=row["z"],
        )
        for i, row in enumerate(rows)
    ]
    key = groups.register_transaction(db, map_id, 0, first, members)
    db.execute(
        "INSERT INTO monster_group_birth_homes(map_id,instance_id,group_id,region_id,source_kind,source_key) "
        "VALUES(%s,0,%s,%s,'genesis_scope',%s)",
        (map_id, key[2], region_id, f"mission:{key[2]}"),
    )
    return (12608, spawn_group(members, group_id=key[2]))


def replenish(store, world, groups, map_id, region_id, wanted):
    """Warm the habitat outside gameplay locks and yield to combat claims."""
    from . import (
        ecology_admin_planner as planner,
        monster_population_capacity as capacity,
    )

    with store.connection() as db:
        if not _enabled(db, map_id, region_id):
            return 0
        state = capacity.snapshot(db, map_id, 0)
        if not _deficits(
            map_id, region_id, wanted, state["groups"] + state["reservations"]
        )[1]:
            return 0
    with PROFILER.span("mission_population.prepare"):
        native = planner.prepare(map_id, region_id, point_npcs=True)
    claimed = False
    try:
        # The store owns the outer transaction. Commit before releasing the
        # roster fence and before publishing any spawn packets to World.
        with store.connection() as db:
            claimed = groups.lock.acquire(blocking=False)
            if not claimed:
                PROFILER.observe("mission_population.roster_busy", 0)
                return 0
            acquired = monotonic()
            if not db.execute(
                "SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0)) AS locked",
                (f"monster-population:{map_id}:0",),
            ).fetchone()["locked"]:
                PROFILER.observe("mission_population.population_busy", 0)
                return 0
            db.execute("SET LOCAL lock_timeout='50ms'")
            players = world.ecology_snapshot(map_id, 0)
            if not any(_region(map_id, p) == region_id for p in players):
                return 0
            with PROFILER.span("mission_population.plan"):
                rows = plan(
                    db, map_id, region_id, wanted, players=players, prepared=native
                )
            if not rows:
                return 0
            with PROFILER.span("mission_population.register"):
                packet = _register(db, groups, map_id, region_id, rows)
            committing = monotonic()
        PROFILER.observe("mission_population.commit", monotonic() - committing)
    finally:
        if claimed:
            groups.lock.release()
            PROFILER.observe("mission_population.roster_hold", monotonic() - acquired)
    world.emit_location_batch(map_id, 0, (packet,))
    return len(rows)


class MissionPopulation:
    """One due occupied public region per poll. Keep no per-character state."""

    def __init__(self):
        self.next_refresh = 0
        self.due = {}
        self.habitats = {}

    def poll(self, store, world, groups):
        occupied = {
            (p["map_id"], region)
            for p in world.ecology_snapshot()
            if p["instance_id"] == 0 and (region := _region(p["map_id"], p)) is not None
        }
        if not occupied:
            return
        now = monotonic()
        if now >= self.next_refresh:
            self.next_refresh = now + REFRESH_SECONDS
            with PROFILER.span(
                "mission_population.refresh_targets"
            ), store.connection() as db:
                self.habitats = targets(db)
        ready = [
            key
            for key in occupied & self.habitats.keys()
            if self.due.get(key, 0) <= now
        ]
        if not ready:
            return
        key = min(ready, key=lambda k: (self.due.get(k, 0), k))
        self.due[key] = now + POLL_SECONDS
        return replenish(store, world, groups, *key, self.habitats[key])
