"""Owner-only Kwismas outings and native garment hand-ins."""

from functools import lru_cache

from psycopg import Error as DatabaseError
from psycopg_pool import PoolTimeout

from wakfu_server import kwismas_opening, npc_dialogue
from wakfu_server.achievements import storage

BINDING = "kwismas-garment-hunt"
SOURCE_TYPE = "LocalKwismasGarmentHunt"
MAP = 472
POSITION = (8, -5, -80)
QUEST = 836
ROOT = 1971
EXIT = 4320
FORMATION = ((2200, 1), (2201, 2), (2224, 2))
PAYMENTS = {
    4334: (15138, 1678),
    4336: (15139, 1679),
    4338: (15136, 1680),
    4342: (15137, 1710),
}
CRITERION = "IsAchievementRunning(836) and not IsHero()"
CONSUMER = "local_kwismas_native_dialogue_payment"
LOOT_SCOPE = {"kind": "owner_kwismas_outing"}
DIRECTIONS = (
    "Use !localhunt kwismas beside Father Kwismas at (8, -5) inside the attraction. "
    "Defeat the gift and deer group, then return the garments you find."
)


@lru_cache(maxsize=1)
def native_node():
    node = npc_dialogue.catalog()["node_index"][ROOT]
    expected = {
        choice: (
            7,
            f"GetItemQuantity({item}) >= 1 and not IsAchievementObjectiveComplete({goal})",
        )
        for choice, (item, goal) in PAYMENTS.items()
    }
    expected[EXIT] = (10, "")
    if (
        node["criteria"] != "IsAchievementComplete(835) and IsAchievementRunning(836)"
        or {
            choice["id"]: (choice["type"], choice["criteria"])
            for choice in node["choices"]
        }
        != expected
    ):
        raise ValueError("The installed Father Kwismas garment dialogue changed")
    return node


def validate_binding(row, definition):
    if (
        row["id"] != BINDING
        or (row["quest_id"], row["objective_id"]) != (QUEST, 1678)
        or row["source"] != dict(id=QUEST, map_id=MAP, type=SOURCE_TYPE, auto=False)
        or row["mode"] != "encounter"
        or row["scenario"] is not None
        or row["native_occupation_ms"] != 0
        or row["approaches"] != [list(POSITION)]
        or row["roster"]
        != [{"reference": reference, "count": count} for reference, count in FORMATION]
        or row["action"] != {"criterion": CRITERION, "effects": []}
        or {obj["d"] for obj in definition["cjJ"]}
        != {goal for _, goal in PAYMENTS.values()}
    ):
        raise ValueError("The Kwismas outing differs from its reviewed source")


def validate_terrain():
    from wakfu_server.achievements.source_quest_encounters import (
        ordinary_source_formation,
    )
    from wakfu_server.combat_actor_snapshot import native_actor_catalog
    from wakfu_server.combat_geometry import published_geometry
    from wakfu_server.combat_sn_path import NativeSnColumns

    ordinary_source_formation(
        published_geometry(MAP),
        POSITION,
        [reference for reference, count in FORMATION for _ in range(count)],
        native_actor_catalog(),
        set(),
        NativeSnColumns.from_published(MAP),
    )


def qualifies_loot_contract(row):
    consumer = row["consumer"]
    choice = consumer.get("choice_id")
    item, goal = PAYMENTS.get(choice, (None, None))
    return (
        row["quest_id"] == QUEST
        and row["map_id"] == MAP
        and row["monster_reference"] in {breed for breed, _ in FORMATION}
        and row["item_reference"] == item
        and consumer == {"kind": CONSUMER, "choice_id": choice, "objective_id": goal}
        and row.get("public_group")
        == {
            "required_objectives": [],
            "loot_objective_id": goal,
            "source_scope": LOOT_SCOPE,
        }
        and "dungeon_final" not in row
    )


def qualifies_loot_origin(db, group, roster, *, fight, owner):
    from wakfu_server.achievements import source_quest_encounters as sources
    from wakfu_server.combat_test_commands import winning_team_administrative_victory

    if fight is None or winning_team_administrative_victory(fight):
        return False
    saved = db.execute(
        "SELECT e.payload FROM character_achievement_events e "
        "JOIN character_recurring_mission_cycles c ON c.character_id=e.character_id "
        "WHERE e.character_id=%s AND e.event_key=%s AND c.definition_id=%s "
        "AND c.completed_at_ms IS NULL AND c.cycle_index=(e.payload->>'kwismas_cycle')::int "
        "AND transaction_timestamp()>to_timestamp(%s) AND transaction_timestamp()<to_timestamp(%s) "
        "AND c.cycle_index=floor((extract(epoch FROM transaction_timestamp())-%s)/%s)",
        (
            owner,
            f"quest-source-fight:{fight.id}",
            QUEST,
            kwismas_opening.ANCHOR // 1000,
            kwismas_opening.CLOSE_MS // 1000,
            kwismas_opening.ANCHOR // 1000,
            kwismas_opening.PERIOD,
        ),
    ).fetchone()
    if saved is None:
        return False
    witness = saved["payload"]
    row = next((r for r in sources._all_bindings() if r["id"] == BINDING), None)
    return (
        witness.get("schema") == sources.SCHEMA
        and witness.get("binding") == BINDING
        and witness.get("owner") == owner
        and witness.get("fight_id") == fight.id
        and witness.get("group_key") == [MAP, 0, group["group_id"]]
        and {member["id"]: member["ref"] for member in witness.get("members", ())}
        == roster
        and row is not None
        and sources._publication(db, row) is not None
        and witness.get("source_sha256") == sources._source_digest(row)
    )


def current_hunt_cycle(db, store, character, state):
    now_ms = int(store.now().timestamp() * 1000)
    definition = kwismas_opening.current_cycle_quest(
        db, store, character, state, now_ms, QUEST
    )
    if definition is None:
        return None
    from wakfu_server.achievements.recurring_missions import cycle_index

    return cycle_index(definition, now_ms, policy=kwismas_opening.POLICY)


def handle_hunt(app, command):
    from wakfu_server.achievements import source_quest_encounters as sources
    from wakfu_server.application import source_quest_encounter_dispatch
    from wakfu_server.ecology_feedback import information
    from wakfu_server.paid_containers import _leased_owner
    from wakfu_server.position_buffer import PositionOwnerBusy
    from wakfu_server.simple_item_actions import _idle

    state, runtime = app.state, app.runtime
    try:
        if (
            command.lower().split() != ["!localhunt", "kwismas"]
            or not state.loaded
            or app.environment_blocked()
            or state.environment_ticket is not None
        ):
            raise ValueError(DIRECTIONS)
        store, groups = runtime.STORE, runtime.COMBAT_GROUPS
        with runtime.POSITIONS.account_barrier(state.account_id):
            runtime.flush_positions(
                account_id=state.account_id,
                generation=state.generation,
                character_id=state.character["id"],
            )
            with groups.lock, store.connection() as db:
                _leased_owner(
                    store, db, state.account_id, state.generation, state.character
                )
                character = store.character(state.account_id, state.character["id"], db)
                if (character["map_id"], character["instance_id"]) != (MAP, 0) or tuple(
                    character[axis] for axis in "xyz"
                ) != POSITION:
                    raise ValueError(DIRECTIONS)
                _idle(db, character["id"], store.now())
                row = next(
                    (r for r in sources._all_bindings() if r["id"] == BINDING), None
                )
                if row is None or sources._publication(db, row) is None:
                    raise ValueError("The Kwismas outing is temporarily unavailable.")
                eligible = sources._eligible(db, store, character, row)
                if eligible is None:
                    raise ValueError(DIRECTIONS)
                cycle = current_hunt_cycle(db, store, character, eligible[0])
                prefix = f"{sources._spawn_key(row)}:{cycle}:"
                existing = db.execute(
                    "SELECT e.payload,g.members,g.status "
                    "FROM character_achievement_events e JOIN combat_groups g "
                    "ON (g.map_id,g.instance_id,g.group_id)=((e.payload->'group_key'->>0)::int,"
                    "(e.payload->'group_key'->>1)::bigint,(e.payload->'group_key'->>2)::bigint) "
                    "WHERE e.character_id=%s AND starts_with(e.event_key,%s) "
                    "AND g.status IN ('available','fighting')",
                    (character["id"], prefix),
                ).fetchall()
                if existing:
                    witness = existing[0]["payload"]
                    if (
                        len(existing) != 1
                        or existing[0]["status"] != "available"
                        or witness["owner"] != character["id"]
                        or witness["binding"] != BINDING
                        or witness["source_sha256"] != sources._source_digest(row)
                        or witness["members"] != existing[0]["members"]
                        or witness["kwismas_cycle"] != cycle
                    ):
                        raise ValueError(
                            "Your previous Kwismas group cannot be started now."
                        )
                else:
                    index = db.execute(
                        "SELECT count(*) AS n FROM character_achievement_events "
                        "WHERE character_id=%s AND starts_with(event_key,%s)",
                        (character["id"], prefix),
                    ).fetchone()["n"]
                    witness = sources._spawn(
                        db,
                        store,
                        groups,
                        character,
                        row,
                        spawn_key=f"{prefix}{index}",
                        kwismas_cycle=cycle,
                    )
                result = sources._encounter_result(
                    character, row, witness, witness["members"]
                )
            source_quest_encounter_dispatch._apply(
                app, dict(result, manual_attack=True)
            )
    except (DatabaseError, PoolTimeout, PositionOwnerBusy):
        runtime.send(
            state.connection,
            state.service,
            *information("The Kwismas outing is temporarily unavailable."),
        )
    except ValueError as error:
        runtime.send(state.connection, state.service, *information(str(error)))


def _owned_deliveries(db, owner, cycle, start_ms):
    """A real owned drop may be in the bag or still awaiting normal pickup."""
    return {
        row["item_reference"]
        for row in db.execute(
            """SELECT DISTINCT d.item_reference
            FROM fight_drop_delivery_receipts d
            JOIN character_achievement_events e ON e.character_id=d.character_id
              AND e.event_key='quest-source-fight:'||d.fight_id
            JOIN combat_fights f ON f.id=d.fight_id
            WHERE d.character_id=%s AND e.payload->>'binding'=%s
              AND e.payload->>'kwismas_cycle'=%s
              AND d.awarded_quantity>0 AND f.status='finished'
              AND f.created_at>=to_timestamp(%s::double precision / 1000)""",
            (owner, BINDING, str(cycle), start_ms),
        ).fetchall()
    }


def available_choices(db, character, state):
    from wakfu_server.combat_inventory_date_conditions import (
        complete_owned_item_quantity,
    )

    accepted = db.execute(
        "SELECT accepted_at_ms,cycle_index FROM character_recurring_mission_cycles WHERE "
        "character_id=%s AND definition_id=%s AND completed_at_ms IS NULL "
        "ORDER BY cycle_index DESC LIMIT 1",
        (character["id"], QUEST),
    ).fetchone()
    if accepted is None:
        return {EXIT}
    earned = _owned_deliveries(
        db, character["id"], accepted["cycle_index"], accepted["accepted_at_ms"]
    )
    return {
        choice
        for choice, (item, goal) in PAYMENTS.items()
        if goal not in state["objectives"]
        and item in earned
        and complete_owned_item_quantity(character, (item,)) >= 1
    } | {EXIT}


def open_dialogue(
    db, store, character, state, now_ms, account_id, generation, *, character_provider
):
    from wakfu_server.ecology_feedback import information
    from wakfu_server.npc_world import nearby

    if not kwismas_opening.current_cycle_quest(
        db, store, character, state, now_ms, QUEST
    ):
        return None, []
    allowed = available_choices(db, character, state)
    if allowed == {EXIT}:
        return None, [information(DIRECTIONS)]

    owner = (account_id, character["id"], generation)
    session = npc_dialogue.DialogueSession(
        {ROOT: native_node()},
        {(ROOT, choice): 0 for choice in allowed},
        authorize_node=lambda node: node["id"] == ROOT,
        authorize_choice=lambda choice: choice["id"] in allowed,
    )
    session.kwismas_owner = owner

    def speaker(actor, node):
        current = character_provider()
        return (
            actor == kwismas_opening.FATHER_ACTOR
            and node == ROOT
            and (current["account_id"], current["id"]) == owner[:2]
            and nearby(current, kwismas_opening._FATHER)
        )

    return session, [session.open(ROOT, kwismas_opening.FATHER_ACTOR, speaker)]


def deliver(store, account_id, generation, snapshot, session, body, *, blocked):
    from wakfu_server.combat_monster_world import remove_message
    from wakfu_server.ecology_feedback import information
    from wakfu_server.native_generic_rewards import _payment
    from wakfu_server.npc_world import nearby
    from wakfu_server.paid_containers import _leased_owner
    from wakfu_server.simple_item_actions import _idle

    request = npc_dialogue.decode_request(npc_dialogue.CHOICE_REQUEST, body)
    choice = request["choice_id"]
    node = request["node_id"]
    if (
        blocked
        or session.kwismas_owner != (account_id, snapshot["id"], generation)
        or (node, choice) not in session.graph
        or session.node_id != node
        or not session.authorize_speaker(kwismas_opening.FATHER_ACTOR, node)
    ):
        raise ValueError("The Father Kwismas delivery is unavailable")
    if choice == EXIT:
        return [session.choose(node, choice)]
    item, goal = PAYMENTS[choice]
    with store.connection() as db:
        _leased_owner(store, db, account_id, generation, snapshot)
        character = store.character(account_id, snapshot["id"], db)
        if not nearby(character, kwismas_opening._FATHER):
            raise ValueError("This delivery requires Father Kwismas nearby")
        now = store.now()
        _idle(db, character["id"], now)
        now_ms = int(now.timestamp() * 1000)
        state = storage.load_locked(db, character["id"])
        definition = kwismas_opening.current_cycle_quest(
            db, store, character, state, now_ms, QUEST
        )
        if definition is None or choice not in available_choices(db, character, state):
            raise ValueError("Bring the garment you found before choosing this reply")
        after, packets, debits = _payment(
            db, store, character, {"group_cod": item, "group_coe": 1}
        )
        source = dict(
            source_kind="local_npc_conversation",
            map_id=MAP,
            actor_id=kwismas_opening.FATHER_ACTOR,
            npc_reference=4885,
            action_id=kwismas_opening.FATHER_ACTION,
            node_id=ROOT,
            choice_id=choice,
            item_reference=item,
            item_debits=debits,
        )
        packets.extend(
            kwismas_opening._advance(
                db, store, after, definition, now_ms, source=source, objective=goal
            )
        )
        if QUEST in storage.load_locked(db, character["id"])["completed"]:
            packets.extend(
                kwismas_opening._advance(
                    db,
                    store,
                    after,
                    kwismas_opening._definitions(db, 837)[837],
                    now_ms,
                    source=source,
                )
            )
            packets.extend(
                [
                    information(
                        "Father Kwismas says: Thank you. Please check my workshop for anything else the gifts took."
                    ),
                    remove_message((kwismas_opening.FATHER_ACTOR,)),
                ]
            )
    return [session.choose(node, choice), *packets]
