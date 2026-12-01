"""Owner-scoped Neo headquarters interactions for offers and Jonk's claims."""

from copy import copy
from functools import lru_cache
from hashlib import sha256
import struct

from wakfu_server import npc_dialogue, npc_world
from wakfu_server.achievements import neo_raid_claims, neo_raid_hunts, neo_raid_scope
from wakfu_server.achievements import neo_raid_contracts as neo

TABLE = 35367
TABLE_SHA256 = "04cea378c7bc464bc6458cf8d2649c3429dcc4e734294e4291e6db0692828794"
TABLE_APPROACH = (3, 6, 0)
TABLE_ACTION = struct.pack(">qHH", TABLE, 0, 0)


def placement(row):
    return row == neo_raid_claims.PLACEMENT


def for_owner(db, character):
    if (
        character is None
        or (character["map_id"], character["instance_id"])
        != (
            neo_raid_claims.MAP,
            0,
        )
        or neo_raid_scope.for_owner(db, character) is None
    ):
        return None
    journal = db.execute(
        "SELECT snapshot FROM character_achievement_authority WHERE character_id=%s",
        (character["id"],),
    ).fetchone()
    if journal is not None and neo.INTRODUCTION in journal["snapshot"]["completed"]:
        return dict(neo_raid_claims.PLACEMENT)
    return None


def introduction_completed(character, packets):
    """Recognize the newly committed intro completion on this exact HQ scene."""
    if (character["map_id"], character["instance_id"]) != (neo_raid_claims.MAP, 0):
        return False
    return any(
        opcode == 13422
        and len(body) == 20
        and struct.unpack_from(">qi", body) == (character["id"], neo.INTRODUCTION)
        for opcode, body in packets
    )


@lru_cache(maxsize=1)
def _native_table():
    from wakfu_server import world_static

    source = next(
        (r for r in world_static.objects(neo_raid_claims.MAP) if r["id"] == TABLE),
        None,
    )
    if (
        source is None
        or source["type"] != "GenericActivableInteractiveElement"
        or (sha256(bytes.fromhex(source["payload_hex"])).hexdigest() != TABLE_SHA256)
    ):
        raise ValueError("The installed Neo progress table changed")
    return source


def recognizes_table(character, body):
    return character is not None and (
        character["map_id"],
        character["instance_id"],
        body,
    ) == (neo_raid_claims.MAP, 0, TABLE_ACTION)


def _owned_hq(app, db, *, required=True):
    from wakfu_server.simple_item_actions import _idle

    state, store = app.state, app.runtime.STORE
    if (
        not state.loaded
        or state.character is None
        or state.fight is not None
        or state.spectator_session is not None
        or state.bag_session is not None
        or state.environment_ticket is not None
        or app.environment_blocked()
    ):
        raise ValueError("Finish your current action before using the Neo headquarters")
    owner = state.character["id"]
    db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (state.account_id,))
    store.lock_character(db, state.account_id, state.generation, owner, selected=True)
    current = store.character(state.account_id, owner, db)
    scope = neo_raid_scope.for_owner(db, current)
    if scope is None and not required:
        return current, None
    if scope is None or current["hp"] <= 0 or for_owner(db, current) is None:
        raise ValueError(
            "Neo headquarters requires an enrolled owner with a completed introduction"
        )
    _idle(db, owner, store.now())
    return current, scope


def _scoped(db, current):
    return neo_raid_scope.for_owner(db, current) is not None


def _actors(state):
    if state.character is None or (
        state.character["map_id"],
        state.character["instance_id"],
    ) != (neo_raid_claims.MAP, 0):
        return None
    if state.opcode == npc_world.INTERACTION_REQUEST and len(state.body) == 16:
        return (
            True
            if npc_world.decode_interaction(state.body)
            == (
                neo_raid_claims.ACTOR,
                neo.JONK_ACTION,
            )
            else None
        )
    if state.opcode == npc_dialogue.OPEN_REQUEST and len(state.body) == 13:
        request = npc_dialogue.decode_request(state.opcode, state.body)
        return (
            True
            if request
            == dict(
                speaker_type=npc_dialogue.NPC_SPEAKER,
                speaker_id=neo_raid_claims.ACTOR,
                node_id=neo.JONK_ROOT,
            )
            else None
        )
    if (
        state.opcode == npc_dialogue.CHOICE_REQUEST
        and getattr(state.npc_dialogue_session, "neo_jonk", None) is not None
    ):
        return False
    return None


def handle(app):
    """Receive only the published native Jonk actor and currently offered reply."""
    state, runtime = app.state, app.runtime
    opening = _actors(state)
    if opening is None:
        return False
    prior = state.npc_dialogue_session
    with runtime.POSITIONS.account_barrier(state.account_id):
        runtime.flush_positions(account_id=state.account_id)
        with runtime.STORE.connection() as db:
            current, scope = _owned_hq(app, db)
            owner = current["id"]
            if opening:
                session, packet = neo_raid_claims.begin(
                    db,
                    runtime.STORE,
                    state.account_id,
                    state.generation,
                    owner,
                    neo_raid_claims.PLACEMENT,
                    revision=scope.revision,
                    scoped_access=_scoped,
                    character_provider=lambda: state.character,
                )
                packets = [packet]
            else:
                if prior.neo_jonk != (
                    owner,
                    state.account_id,
                    state.generation,
                    scope.revision,
                ):
                    raise ValueError("Neo Jonk dialogue is no longer owned")
                request = npc_dialogue.decode_request(state.opcode, state.body)
                session = copy(prior)
                packet = session.choose(**request)
                packets = []
                if (request["node_id"], request["choice_id"]) in {
                    (gift.node, gift.terminal) for gift in neo.CLAIMS
                }:
                    packets = neo_raid_claims.claim(
                        db,
                        runtime.STORE,
                        state.account_id,
                        state.generation,
                        owner,
                        prior,
                        request,
                        revision=scope.revision,
                        scoped_access=_scoped,
                    )
                if packet is not None:
                    packets.append(packet)
        if opening and prior is not None:
            prior.close()
        state.npc_dialogue_session = session if session.node_id is not None else None
        app.publish_settled_quest_packets(packets)
    return True


def _offer(app, quest, *, optional=False):
    """Show or accept a hunt through an explicit local selection at the table."""
    from wakfu_server.ecology_feedback import information

    state, runtime = app.state, app.runtime
    with runtime.POSITIONS.account_barrier(state.account_id):
        runtime.flush_positions(account_id=state.account_id)
        with runtime.STORE.connection() as db:
            current, scope = _owned_hq(app, db, required=not optional)
            if scope is None:
                return False
            _native_table()
            if tuple(current[axis] for axis in "xyz") != TABLE_APPROACH:
                raise ValueError("Approach the east side of the Neo progress table")
            available = [
                q
                for q in (*neo.BY_DAILY, neo.WEEKLY)
                if neo_raid_hunts._offered(q, scope)
            ]
            if quest is None:
                if available:
                    values = ", ".join(map(str, available))
                    packets = [
                        information(
                            f"Available Neo hunts: {values}. Use !neo hunt <quest ID> to accept one here."
                        )
                    ]
                else:
                    packets = [information("No Neo hunts are open in this scope.")]
            elif quest not in available:
                raise ValueError("That Neo hunt is unavailable")
            else:
                packets = neo_raid_hunts.accept(
                    db,
                    runtime.STORE,
                    current,
                    quest,
                    source=dict(
                        kind="local_neo_progress_table_choice_v1",
                        map_id=neo_raid_claims.MAP,
                        object_id=TABLE,
                        native_action=2076,
                        native_effect=3582,
                        choice=quest,
                    ),
                )
                if not packets:
                    packets = [
                        information(
                            "You already accepted this Neo hunt in the current cycle."
                        )
                    ]
        app.publish_settled_quest_packets(packets)
    return True


def visit_table(app):
    """Expose choices only on the actual scoped native table activation."""
    if not recognizes_table(app.state.character, app.state.body):
        return False
    with app.runtime.STORE.connection() as db:
        if for_owner(db, app.state.character) is None:
            return False
    return _offer(app, None, optional=True)


def command(app, text):
    from psycopg import Error as DatabaseError
    from psycopg_pool import PoolTimeout
    from wakfu_server.ecology_feedback import information

    try:
        args = text.lower().split()
        if args == ["!neo", "feca"]:
            from wakfu_server.achievements import neo_feca_outing

            return neo_feca_outing.handle(app)
        if args in (["!neo"], ["!neo", "hunt"]):
            return _offer(app, None)
        if (
            len(args) == 3
            and args[:2] == ["!neo", "hunt"]
            and args[2].isascii()
            and args[2].isdigit()
            and len(args[2]) == 4
        ):
            return _offer(app, int(args[2]))
        raise ValueError(
            "Use !neo hunt or !neo hunt <quest ID> at the Neo progress table"
        )
    except (ValueError, DatabaseError, PoolTimeout) as error:
        app.runtime.send(
            app.state.connection, app.state.service, *information(str(error))
        )
        return False
