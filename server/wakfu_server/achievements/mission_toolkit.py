"""Publish reviewed mission profiles and settle authenticated producer events.

This is not a client command API. The gameplay producer owns authentication,
its event identity, the character lock and the surrounding transaction. Native
metadata and immutable profiles are queried by their event index, never scanned
from a full catalogue at each operation.
"""

from collections import OrderedDict
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from threading import RLock

from psycopg.types.json import Jsonb

from . import mission_dependencies, mission_toolkit_contract as contract
from . import mission_toolkit_planner as planner, storage

# Keep the current 273 active profiles, including the 155 selected at login,
# with limited headroom for publications and no retained event or player data.
_CACHE_LIMIT = 320
_CACHE = OrderedDict()
_CACHE_LOCK = RLock()
RII_PROFILE = Path(__file__).with_name("mission_profiles") / "rii.json"


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _revision(db):
    row = db.execute(
        "SELECT revision FROM native_quest_metadata_releases ORDER BY imported_at DESC LIMIT 1"
    ).fetchone()
    if row is None:
        raise ValueError("Missing native quest metadata publication")
    return row["revision"]


def _identities(profile):
    ids = {row["quest_id"] for row in profile.get("bindings", ())}
    for row in profile.get("links", ()):
        ids.update((row["parent_quest_id"], row["child_quest_id"]))
    for row in profile.get("activations", ()):
        ids.add(row["quest_id"])
        ids.update(row.get("requires_completed", ()))
    if any(type(identity) is not int or identity <= 0 for identity in ids):
        raise ValueError("Invalid profile native quest identity")
    return ids


def _declared_ids(profile):
    try:
        return _identities(profile)
    except (KeyError, TypeError, AttributeError) as error:
        raise ValueError("Malformed mission profile declarations") from error


def definitions(db, profile, revision=None):
    """Read only this declaration's referenced, immutable native definitions."""
    identities = _declared_ids(profile)
    if not identities:
        return {}
    revision = _revision(db) if revision is None else revision
    return _native_definitions(db, identities, revision)


def _native_definitions(db, identities, revision):
    rows = db.execute(
        "SELECT definition_id,data FROM native_quest_metadata_definitions "
        "WHERE revision=%s AND definition_id=ANY(%s)",
        (revision, sorted(identities)),
    ).fetchall()
    result = {row["definition_id"]: row["data"]["native"] for row in rows}
    if set(result) != identities:
        raise ValueError("Profile references missing native mission definitions")
    return result


def _metadata(row):
    return dict(
        id=row["profile_id"],
        version=row["version"],
        sha256=row["sha256"],
        native_revision=row["native_revision"],
        active=bool(row.get("active", False)),
    )


def installed(db):
    """List publication metadata; bodies are available through get_profile."""
    return [
        _metadata(row)
        for row in db.execute(
            "SELECT p.*,a.version IS NOT NULL AS active FROM mission_toolkit_profiles p "
            "LEFT JOIN mission_toolkit_active a USING(profile_id,version) "
            "ORDER BY p.profile_id,p.version"
        ).fetchall()
    ]


def get_profile(db, profile_id, version=None):
    if version is not None and (type(version) is not int or version <= 0):
        raise ValueError("Invalid mission profile publication version")
    row = db.execute(
        "SELECT p.document FROM mission_toolkit_profiles p "
        "LEFT JOIN mission_toolkit_active a USING(profile_id,version) "
        "WHERE p.profile_id=%s AND (%s::integer IS NULL OR p.version=%s) "
        "ORDER BY a.version IS NOT NULL DESC,p.version DESC LIMIT 1",
        (profile_id, version, version),
    ).fetchone()
    if row is None:
        raise ValueError("Unknown mission profile publication")
    return deepcopy(row["document"])


def install(db, profile, *, activate=False):
    """Validate and publish a new immutable version; never enable by inference.

    JSON version1 is the format version. The returned database version advances
    independently when a reviewed document or native metadata release changes.
    """
    if type(activate) is not bool:
        raise ValueError("Invalid mission profile activation flag")
    revision = _revision(db)
    native = definitions(db, profile, revision)
    profile = contract.validate(profile, native)
    if any("count_threshold" in row for row in profile["bindings"]):
        migrated = db.execute(
            "SELECT 1 FROM schema_migrations WHERE version=%s", (376,)
        ).fetchone()
        if migrated is None:
            raise ValueError(
                "Apply server objective count migration 376 before publication"
            )
    digest = sha256(_canonical(profile).encode()).hexdigest()
    identity = profile["id"]
    db.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
        ("mission-toolkit-publish:" + identity,),
    )
    row = db.execute(
        "SELECT p.*,EXISTS(SELECT 1 FROM mission_toolkit_active a "
        "WHERE a.profile_id=p.profile_id AND a.version=p.version) AS active "
        "FROM mission_toolkit_profiles p WHERE profile_id=%s AND native_revision=%s AND sha256=%s",
        (identity, revision, digest),
    ).fetchone()
    if row is None:
        version = db.execute(
            "SELECT coalesce(max(version),0)+1 AS next FROM mission_toolkit_profiles WHERE profile_id=%s",
            (identity,),
        ).fetchone()["next"]
        row = db.execute(
            "INSERT INTO mission_toolkit_profiles(profile_id,version,native_revision,sha256,document) "
            "VALUES(%s,%s,%s,%s,%s) RETURNING *,false AS active",
            (identity, version, revision, digest, Jsonb(profile)),
        ).fetchone()
        events = {
            (entry["event"]["kind"], entry["event"].get("reference"))
            for entry in profile["bindings"] + profile["activations"]
        }
        events.update(
            ("quest_completed", row["child_quest_id"]) for row in profile["links"]
        )
        for kind, reference in sorted(events, key=lambda item: (item[0], item[1] or 0)):
            db.execute(
                "INSERT INTO mission_toolkit_event_index(profile_id,version,kind,reference) VALUES(%s,%s,%s,%s)",
                (identity, version, kind, reference),
            )
    if activate:
        return _activate_profile(db, identity, row["version"])
    return _metadata(row)


def _overlap(first, second):
    return contract.overlapping(first, second)


def _activate_profile(db, profile_id, version):
    if type(version) is not int or version <= 0:
        raise ValueError("Invalid mission profile publication version")
    db.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
        ("mission-toolkit-activation",),
    )
    row = db.execute(
        "SELECT * FROM mission_toolkit_profiles WHERE profile_id=%s AND version=%s",
        (profile_id, version),
    ).fetchone()
    if row is None or row["native_revision"] != _revision(db):
        raise ValueError(
            "Profile publication is missing or belongs to an older native release"
        )
    current = row["document"]
    others = db.execute(
        "SELECT p.document FROM mission_toolkit_profiles p JOIN mission_toolkit_active a USING(profile_id,version) "
        "WHERE p.profile_id<>%s AND p.native_revision=%s",
        (profile_id, row["native_revision"]),
    ).fetchall()
    for other in others:
        edges = {
            (link["parent_quest_id"], link["objective_id"]): link["child_quest_id"]
            for link in other["document"]["links"]
        }
        for link in current["links"]:
            previous = edges.get((link["parent_quest_id"], link["objective_id"]))
            if previous is not None and previous != link["child_quest_id"]:
                raise ValueError(
                    "Active profiles disagree on a native child quest dependency"
                )
        for left in current["bindings"]:
            for right in other["document"]["bindings"]:
                same_objective = (left["quest_id"], left["objective_id"]) == (
                    right["quest_id"],
                    right["objective_id"],
                )
                same_variable = "variable_id" in left and left.get(
                    "variable_id"
                ) == right.get("variable_id")
                if same_objective and left.get("count_threshold", 1) != right.get(
                    "count_threshold", 1
                ):
                    raise ValueError(
                        "Active mission profiles disagree on a server objective threshold"
                    )
                if (same_objective or same_variable) and _overlap(left, right):
                    raise ValueError(
                        "Active mission profiles contain overlapping event counters/objectives"
                    )
    db.execute(
        "INSERT INTO mission_toolkit_active(profile_id,version) VALUES(%s,%s) "
        "ON CONFLICT(profile_id) DO UPDATE SET version=EXCLUDED.version",
        (profile_id, version),
    )
    return _metadata(dict(row, active=True))


def activate(db, profile_id, version):
    """Select an installed immutable publication without changing progress."""
    return _activate_profile(db, profile_id, version)


def install_rii(db, *, activate=False):
    """Explicit compatibility publication of already implemented Rii bindings."""
    return install(db, json.loads(RII_PROFILE.read_text()), activate=activate)


def _compile_profile(document, native):
    profile = contract.validate(document, native)

    def index(entries):
        result = {}
        for entry in entries:
            event = entry["event"]
            result.setdefault((event["kind"], event.get("reference")), []).append(entry)
        return result

    children, parents = {}, {}
    for link in profile["links"]:
        children.setdefault(link["child_quest_id"], []).append(link)
        parents.setdefault(link["parent_quest_id"], []).append(link)
    return dict(
        profile=profile,
        native=native,
        bindings=index(profile["bindings"]),
        activations=index(profile["activations"]),
        children=children,
        parents=parents,
    )


def _load_profiles(db, rows):
    """Batch immutable misses from one event lookup, retaining its exact order."""
    if not rows:
        return []
    info = db.info
    context = tuple(
        getattr(info, name, None) for name in ("host", "port", "dbname", "options")
    )
    keys = [
        (
            context,
            row["profile_id"],
            row["version"],
            row["native_revision"],
            row["sha256"],
        )
        for row in rows
    ]
    loaded = {}
    with _CACHE_LOCK:
        for key in keys:
            if key in _CACHE:
                loaded[key] = _CACHE[key]
                _CACHE.move_to_end(key)
    missing = [(key, row) for key, row in zip(keys, rows) if key not in loaded]
    if missing:
        # Activation can change between statements. Read the exact immutable
        # versions selected above, without following the active pointer again.
        documents = {}
        if any(row.get("document") is None for _, row in missing):
            documents = {
                (item["profile_id"], item["version"]): item["document"]
                for item in db.execute(
                    "SELECT p.profile_id,p.version,p.document FROM mission_toolkit_profiles p "
                    "JOIN unnest(%s::text[],%s::integer[]) AS ids(profile_id,version) "
                    "USING(profile_id,version)",
                    (
                        [row["profile_id"] for _, row in missing],
                        [row["version"] for _, row in missing],
                    ),
                ).fetchall()
            }
        revision = rows[0]["native_revision"]
        requested = {}
        for key, row in missing:
            document = row.get("document")
            if document is None:
                document = documents.get((row["profile_id"], row["version"]))
            if document is None or row["native_revision"] != revision:
                raise ValueError("Missing or inconsistent mission profile publication")
            requested[key] = (document, _declared_ids(document))
        identities = set().union(*(ids for _, ids in requested.values()))
        native = _native_definitions(db, identities, revision) if identities else {}
        # Compile outside the shared lock. Publish only fully validated batches.
        for key, (document, ids) in requested.items():
            loaded[key] = _compile_profile(document, {i: native[i] for i in ids})
        with _CACHE_LOCK:
            for key in requested:
                loaded[key] = _CACHE.setdefault(key, loaded[key])
                _CACHE.move_to_end(key)
                if len(_CACHE) > _CACHE_LIMIT:
                    _CACHE.popitem(last=False)
    return [loaded[key] for key in keys]


def _load(db, row):
    return _load_profiles(db, [row])[0]


def _selected(index, event, character):
    entries = list(index.get((event["kind"], event.get("reference")), ()))
    if event.get("reference") is not None:
        entries.extend(index.get((event["kind"], None), ()))
    return [entry for entry in entries if contract.matches(entry, event, character)]


def _project(loaded, event, character):
    """Select only the event's indexed bindings and reachable dependency graph."""
    base = loaded["profile"]
    selected = _selected(loaded["bindings"], event, character)
    activations = {
        row["id"]: row for row in _selected(loaded["activations"], event, character)
    }
    child = event.get("reference") if event["kind"] == "quest_completed" else None
    if not selected and not activations and child not in loaded["children"]:
        return None
    touched = {row["quest_id"] for row in selected} | {
        row["quest_id"] for row in activations.values()
    }
    if child in loaded["children"]:
        touched.add(child)
    pending = list(touched)
    links = {}
    while pending:
        identity = pending.pop()
        for link in loaded["children"].get(identity, ()):
            links[
                (link["parent_quest_id"], link["objective_id"], link["child_quest_id"])
            ] = link
            parent = link["parent_quest_id"]
            if parent not in touched:
                touched.add(parent)
                pending.append(parent)
        # An objective on this parent can unlock a child already completed
        # earlier. Include siblings for reconciliation without traversing them.
        for link in loaded["parents"].get(identity, ()):
            links[
                (link["parent_quest_id"], link["objective_id"], link["child_quest_id"])
            ] = link
        completion = dict(kind="quest_completed", reference=identity, quantity=1)
        for row in _selected(loaded["activations"], completion, character):
            activations[row["id"]] = row
            if row["quest_id"] not in touched:
                touched.add(row["quest_id"])
                pending.append(row["quest_id"])
    profile = dict(
        base,
        bindings=selected,
        links=list(links.values()),
        activations=list(activations.values()),
    )
    native = {identity: loaded["native"][identity] for identity in _identities(profile)}
    return profile, native


def _legacy(profile, event, token, character):
    """One explicit conversion adapter; ordinary profiles have no legacy IDs."""
    if profile["id"] != "rii":
        return []
    kind, reference = event["kind"], event.get("reference")
    if kind in ("monster_harvest", "resource_harvest", "planting"):
        candidates = [
            row
            for row in profile["bindings"]
            if contract.matches(row, event, character)
        ]
        if len(candidates) == 1 and "variable_id" in candidates[0]:
            return [
                (
                    "rii-ecosystem:" + kind + ":" + sha256(token.encode()).hexdigest(),
                    dict(
                        kind=kind, item=reference, variable=candidates[0]["variable_id"]
                    ),
                )
            ]
    if kind == "craft_completed" and reference == 9445:
        return [
            (
                "rii-craft:" + token,
                dict(
                    kind="reconstructed_rii_craft",
                    recipe_id=9445,
                    station_id=34659,
                    item_id=31159,
                ),
            )
        ]
    return []


def effective_character(db, store, character):
    """Refresh earned stats while retaining the producer's private scene pose."""
    current = store.character(character["account_id"], character["id"], db)
    if current is None or (current.get("id"), current.get("account_id")) != (
        character["id"],
        character["account_id"],
    ):
        raise ValueError("Mission toolkit character ownership changed")
    current = dict(character, **current)
    for key in ("map_id", "instance_id", "x", "y", "z"):
        if key in character:
            current[key] = character[key]
    return current


def _event_profiles(db, event, character, excluded):
    """Read active declarations through the producer index, including follow-ups."""
    # Keep the single-profile cold path at two queries. Larger events only
    # transfer documents for cache misses, never all documents on every login.
    rows = db.execute(
        "SELECT DISTINCT ON (p.profile_id) p.profile_id,p.version,p.native_revision,p.sha256,"
        "CASE WHEN count(*) OVER ()=1 THEN p.document END AS document "
        "FROM mission_toolkit_event_index i "
        "JOIN mission_toolkit_active a USING(profile_id,version) "
        "JOIN mission_toolkit_profiles p USING(profile_id,version) "
        "WHERE i.kind=%s AND (i.reference=%s OR i.reference IS NULL) "
        "AND p.native_revision=(SELECT revision FROM native_quest_metadata_releases ORDER BY imported_at DESC LIMIT 1) "
        "ORDER BY p.profile_id",
        (event["kind"], event.get("reference")),
    ).fetchall()
    rows = [row for row in rows if row["profile_id"] not in excluded]
    profiles = [_load(db, rows[0])] if len(rows) == 1 else _load_profiles(db, rows)
    return [
        projected
        for profile in profiles
        if (projected := _project(profile, event, character)) is not None
    ]


def activate_earned_successor(db, store, character, state, quest, objective, now_ms):
    """Apply a published admission to the producer's fresh, receipted plan.

    These two prerequisites precede their source quest's final objective.
    Reuse only the successor's public recovery rule, without replaying login
    or settling other profiles. The producer saves and publishes both changes.
    """
    route = {
        (4670, 9649): ("pandalucia-forest-handoffs", 4671),
        (4673, 9667): ("pandalucia-tomb-and-regional-summary", 4674),
    }.get((quest, objective))
    if route is None or objective not in state["objectives"]:
        return {}
    profile_id, successor = route
    if successor in state["running"] or successor in state["completed"]:
        return {}
    row = db.execute(
        "SELECT p.profile_id,p.version,p.native_revision,p.sha256,p.document "
        "FROM mission_toolkit_active a JOIN mission_toolkit_profiles p USING(profile_id,version) "
        "WHERE a.profile_id=%s AND p.native_revision=(SELECT revision FROM "
        "native_quest_metadata_releases ORDER BY imported_at DESC LIMIT 1)",
        (profile_id,),
    ).fetchone()
    if row is None:
        return {}
    profile = _load(db, row)
    rules = profile["activations"].get(("character_ready", 0), ())
    admissions = [rule for rule in rules if rule["quest_id"] == successor]
    activated = planner._activate(
        state,
        profile["native"],
        admissions,
        [rule["event"] for rule in admissions],
        character=character,
        store=store,
        now_ms=now_ms,
    )
    return {successor: profile["native"][successor]} if activated else {}


def pending_parent_links(db, state, *, parent=None):
    """Find published links whose child was earned before the parent was ready.

    Only consider dated completions and currently running parents. Looking up
    links directly avoids replaying child rewards, bindings or activations.
    """
    running = set(state["running"])
    if parent is not None:
        running.intersection_update((parent,))
    completed = [
        child for child in state["completed"] if str(child) in state["completion_dates"]
    ]
    if not running or not completed:
        return {}, ()
    rows = db.execute(
        "SELECT DISTINCT p.native_revision, (link->>'parent_quest_id')::int AS parent, "
        "(link->>'objective_id')::int AS objective, i.reference AS child "
        "FROM mission_toolkit_event_index i "
        "JOIN mission_toolkit_active a USING(profile_id,version) "
        "JOIN mission_toolkit_profiles p USING(profile_id,version) "
        "CROSS JOIN LATERAL jsonb_array_elements(p.document->'links') link "
        "WHERE i.kind='quest_completed' AND i.reference=ANY(%s) "
        "AND i.reference=(link->>'child_quest_id')::int "
        "AND (link->>'parent_quest_id')::int=ANY(%s) "
        "AND (link->>'objective_id')::int<>ALL(%s) "
        "AND p.native_revision=(SELECT revision FROM native_quest_metadata_releases "
        "ORDER BY imported_at DESC LIMIT 1) ORDER BY parent,objective,child",
        (completed, sorted(running), state["objectives"]),
    ).fetchall()
    if not rows:
        return {}, ()
    ids = {row[key] for row in rows for key in ("parent", "child")}
    native = _native_definitions(db, ids, rows[0]["native_revision"])
    # Timed and recurring missions require their own cycle and reward custody.
    links = tuple(
        (row["parent"], row["objective"], row["child"])
        for row in rows
        if all(
            native[row[key]].get(field, 0) == 0
            for key in ("parent", "child")
            for field in ("cjU", "cjL", "getDuration")
        )
    )
    return native, links


def reconcile_parent_links(db, store, character):
    """Recover missing parent objectives under the selected owner's lease."""
    before = storage.load_locked(db, character["id"])
    native, links = pending_parent_links(db, before)
    if not links:
        return []
    now_ms = int(store.now().timestamp() * 1000)
    planned = mission_dependencies.reconcile(
        before, native, links, character=character, store=store, now_ms=now_ms
    )
    if not planned[2]:
        return []
    return mission_dependencies.settle(
        db, store, character, before, planned, native, (), now_ms=now_ms
    )["packets"]


def _settle(
    db,
    store,
    character,
    token,
    kind,
    reference,
    quantity=1,
    *,
    excluded=(),
    applied=None,
    only_profile=None,
    reward_cycles=None,
):
    """Settle a trusted committed gameplay operation in its producer transaction.

    The producer authenticates and locks its account BEFORE its character;
    the shared settlement/reward pipeline retains that order. Receipts commit or
    roll back together. Calls from client-supplied generic event messages are
    deliberately unsupported.
    """
    if not isinstance(token, str) or not token or len(token) > 4096:
        raise ValueError("Invalid authenticated mission event token")
    event = dict(kind=kind, quantity=quantity)
    if reference is not None:
        event["reference"] = reference
    contract.validate_event(event)
    legacy_survey = "wabbit-legacy-royal-passage"
    if only_profile != legacy_survey:
        excluded = (*excluded, legacy_survey)
    loaded = _event_profiles(db, event, character, excluded)
    if only_profile is not None:
        loaded = [
            (profile, native)
            for profile, native in loaded
            if profile["id"] == only_profile
        ]
    if not loaded:
        return []
    before = storage.load_locked(db, character["id"])
    receipt = (
        "mission-toolkit:"
        + kind
        + ":"
        + str(reference)
        + ":"
        + sha256(token.encode()).hexdigest()
    )
    facts = dict(event, map_id=character["map_id"])
    aliases = [
        alias
        for profile, _ in loaded
        for alias in _legacy(profile, event, token, character)
    ]
    expected = dict([(receipt, facts), *aliases])
    prior = db.execute(
        "SELECT event_key,payload FROM character_achievement_events WHERE character_id=%s AND event_key=ANY(%s)",
        (character["id"], list(expected)),
    ).fetchall()
    if prior:
        for row in prior:
            if row["payload"] != expected[row["event_key"]]:
                raise ValueError(
                    "Mission producer event identity conflicts with stored facts"
                )
        return []
    character = effective_character(db, store, character)
    now_ms = int(store.now().timestamp() * 1000)
    after = before
    count_before, count_after = {}, {}
    intents, objectives, completed, native, links = [], [], [], {}, []
    # A completion can unlock a parent or follow-up published in another
    # profile. Process those native events in the same transaction and receipt;
    # never replay the original quantity against a newly activated mission.
    from collections import deque

    pending = deque((profile, native, event) for profile, native in loaded)
    delivered = set()
    emitted = set()
    while pending:
        profile, definitions_by_id, selected_event = pending.popleft()
        delivery = (
            profile["id"],
            selected_event["kind"],
            selected_event.get("reference"),
        )
        if delivery in delivered:
            continue
        delivered.add(delivery)
        planning_character = character
        if profile["id"] == legacy_survey:
            from wakfu_server import wabbit_royal_survey

            planning_character = wabbit_royal_survey.attest(
                db, character, selected_event
            )
        prior_state = after
        threshold_ids = {
            row["objective_id"]
            for row in profile["bindings"]
            if "count_threshold" in row
        }
        previous_counts = dict(count_after)
        if threshold_ids:
            from . import mission_objective_counts

            missing = threshold_ids - set(count_after)
            if missing:
                loaded_counts = mission_objective_counts.load(
                    db, character["id"], missing
                )
                count_before.update(loaded_counts)
                count_after.update(loaded_counts)
            previous_counts = dict(count_after)
            (
                after,
                extra_intents,
                extra_objectives,
                extra_completed,
                count_after,
            ) = planner.plan_counted(
                after,
                definitions_by_id,
                profile,
                selected_event,
                character=planning_character,
                store=store,
                now_ms=now_ms,
                objective_counts=count_after,
            )
        else:
            after, extra_intents, extra_objectives, extra_completed = planner.plan(
                after,
                definitions_by_id,
                profile,
                selected_event,
                character=planning_character,
                store=store,
                now_ms=now_ms,
            )
        if applied is not None and (
            after != prior_state
            or extra_intents
            or extra_objectives
            or extra_completed
            or count_after != previous_counts
        ):
            applied.add(profile["id"])
        intents.extend(extra_intents)
        objectives.extend(extra_objectives)
        completed.extend(extra_completed)
        native.update(definitions_by_id)
        for row in profile["links"]:
            link = row["parent_quest_id"], row["objective_id"], row["child_quest_id"]
            if link not in links:
                links.append(link)
        for identity in extra_completed:
            if identity in emitted:
                continue
            emitted.add(identity)
            completion = dict(kind="quest_completed", reference=identity, quantity=1)
            for following, following_native in _event_profiles(
                db, completion, character, excluded
            ):
                pending.append((following, following_native, completion))
    if (
        after == before
        and not intents
        and not objectives
        and not completed
        and count_after == count_before
    ):
        return []
    for key, payload in expected.items():
        if not storage.record_event(db, character["id"], key, payload):
            return []
    if count_after != count_before:
        from . import mission_objective_counts

        mission_objective_counts.store(db, character["id"], count_before, count_after)
    outcome = mission_dependencies.settle(
        db,
        store,
        character,
        before,
        (after, intents, objectives, completed),
        native,
        links,
        now_ms=now_ms,
        publish_completions=False,
        reward_cycles=reward_cycles,
    )
    from . import misty_context_hints

    outcome["packets"].extend(
        settle_completions(db, store, character, outcome["completed"])
    )
    outcome["packets"].extend(
        misty_context_hints.packets(event, character, before, outcome)
    )
    return outcome["packets"]


def settle(
    db,
    store,
    character,
    token,
    kind,
    reference,
    quantity=1,
    *,
    only_profile=None,
    reward_cycles=None,
):
    """Settle a trusted event; caller owns account-first authentication/locks.

    ``reward_cycles`` is only for accepted recurring definitions whose exact
    persisted cycle is owned by the trusted adapter; otherwise rewards stay
    lifetime-once.
    """
    return _settle(
        db,
        store,
        character,
        token,
        kind,
        reference,
        quantity,
        only_profile=only_profile,
        reward_cycles=reward_cycles,
    )


def settle_completions(db, store, character, completed):
    """Observe freshly committed server completions from other quest adapters.

    This is an internal producer hook, not a client progress command. The
    caller owns the player lock and transaction; every identity must already
    have a durable completion and date before any follow-up can be considered.
    """
    identities = list(completed)
    if any(type(identity) is not int or identity <= 0 for identity in identities):
        raise ValueError("Invalid committed mission completion")
    if not identities:
        return []
    state = storage.load_locked(db, character["id"])
    for identity in sorted(set(identities)):
        date = state.get("completion_dates", {}).get(str(identity))
        if identity not in state["completed"] or type(date) is not int or date < 0:
            raise ValueError("Missing durable mission completion authority")
    from . import completed_achievement_sets

    packets = completed_achievement_sets.settle(
        db, store, character, completed=identities
    )
    if packets:
        after = storage.load_locked(db, character["id"])
        identities.extend(set(after["completed"]) - set(state["completed"]))
        state = after
    for identity in sorted(set(identities)):
        date = state.get("completion_dates", {}).get(str(identity))
        packets.extend(
            _settle(
                db,
                store,
                character,
                f"completion:{identity}:{date}",
                "quest_completed",
                identity,
            )
        )
    return packets


def settle_combat(db, store, character, *, fight_id, breeds):
    """Publish actual defeated original breeds, retaining old Rii battle receipts.

    This adapter accepts only an authenticated settled victory supplied by the
    combat producer. Summons and client-authored target lists do not qualify.
    A legacy aggregate receipt skips only Rii; other profiles still receive each
    actual breed. New Rii conversion writes its aggregate once after the batch.
    """
    from collections import Counter

    if (
        type(fight_id) is not int
        or fight_id <= 0
        or not isinstance(breeds, list)
        or any(type(breed) is not int or breed <= 0 for breed in breeds)
    ):
        raise ValueError("Invalid authenticated mission combat event")
    legacy_key = "rii-wodent-victory:" + str(fight_id)
    amount = sum(breed in (5455, 5456, 5525) for breed in breeds)
    legacy = db.execute(
        "SELECT payload FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
        (character["id"], legacy_key),
    ).fetchone()
    legacy_facts = dict(kind="rii_wodent_victory", fight_id=fight_id, count=amount)
    if legacy is not None and legacy["payload"] != legacy_facts:
        raise ValueError(
            "Legacy Rii combat identity conflicts with original defeated breeds"
        )
    owned = None
    if breeds and character.get("instance_id", 0) > 0:
        owned = db.execute(
            "SELECT i.context_route_key FROM dungeon_room_encounters e "
            "JOIN dungeon_instances i USING (instance_id) "
            "JOIN dungeon_instance_members m USING (instance_id) "
            "WHERE e.fight_id=%s AND e.instance_id=%s AND m.character_id=%s "
            "AND m.party_id=i.party_id AND m.status='active' "
            "AND e.encounter_scope='main' AND e.status='victory' "
            "AND e.result->>'victory'='true' "
            "AND e.result->>'qualified' IS DISTINCT FROM 'false'",
            (fight_id, character["instance_id"], character["id"]),
        ).fetchone()
    character = dict(
        character,
        mission_combat_owned_route=(
            None if owned is None else owned["context_route_key"]
        ),
    )
    packets, applied = [], set()
    for breed, quantity in sorted(Counter(breeds).items()):
        packets.extend(
            _settle(
                db,
                store,
                character,
                str(fight_id) + ":" + str(breed),
                "monster_defeat",
                breed,
                quantity,
                excluded=("rii",) if legacy is not None else (),
                applied=applied,
            )
        )
        if (
            breed == 2392
            and character.get("map_id") == 524
            and character.get("instance_id", 0) > 0
            and character.get("mission_combat_owned_route")
            == "quest-generic-524-18090-266"
        ):
            # The installed Porous Slimsis record has no loot row although
            # native objective 2313 names it as the source of key 15861.
            # Reconstruct only that personal QUEST reward; native drops remain
            # owned by the normal combat loot pipeline.
            from wakfu_server.maps.frigost_nileza_vault import (
                settle_porous_slimsis_key,
            )

            progress = storage.load_locked(db, character["id"])
            if 1190 in progress["running"] and 2313 not in progress["objectives"]:
                packets.extend(settle_porous_slimsis_key(db, character, progress))
                owned_key = db.execute(
                    "SELECT quantity FROM character_quest_items WHERE character_id=%s "
                    "AND reference=15861 AND quantity>0",
                    (character["id"],),
                ).fetchone()
                if owned_key is None:
                    raise ValueError(
                        "Porous Slimsis key objective lacks its personal QUEST item"
                    )
                packets.extend(
                    _settle(
                        db,
                        store,
                        character,
                        f"fight:{fight_id}:porous-slimsis-key",
                        "combat_loot",
                        15861,
                        applied=applied,
                    )
                )
    if "rii" in applied and amount:
        storage.record_event(db, character["id"], legacy_key, legacy_facts)
    return packets
