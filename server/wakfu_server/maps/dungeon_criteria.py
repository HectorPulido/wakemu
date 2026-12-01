"""Restricted native dungeon access predicates with explicit server authority."""
from __future__ import annotations


SETTING = "dungeon_server_mode"
VERSION = 1


def is_neo_server(store):
    with store.connection() as db:
        row = db.execute(
            "SELECT value FROM settings WHERE name=%s", (SETTING,)
        ).fetchone()
    if row is None:
        raise ValueError("Dungeon server mode is not configured")
    value = row["value"]
    if (
        not isinstance(value, dict)
        or type(value.get("version")) is not int
        or value["version"] != VERSION
        or type(value.get("is_neo_server")) is not bool
        or set(value) != {"version", "is_neo_server"}
    ):
        raise ValueError("Dungeon server mode configuration is invalid")
    return value["is_neo_server"]


def evaluate(
    store,
    criterion,
    *,
    character=None,
    queries=None,
    now_ms=None,
    bypass_mission_prerequisites=False,
    bypass_state_prerequisites=False,
    bypass_minimum_level=False,
    bypass_calendar_prerequisites=False,
    scoped_neo_intro=False,
):
    """Evaluate restricted native predicates against explicit server authority.

    Missing state/achievement snapshots are unknown, never false. The caller
    may supply trusted query producers; client-controlled fields are not used.
    Explicit entrance-only bypasses use a three-valued result: required false
    non-mission predicates still deny entry. Internal callers leave them off.
    """
    import ast
    import re
    import operator
    from types import SimpleNamespace
    from wakfu_server.combat_local_criteria import parse_local_criterion
    from wakfu_server.combat_inventory_date_conditions import (
        calendar_milliseconds,
        owned_item_quantity,
    )
    from wakfu_server.combat_system_conditions import (
        boolean_system_configuration,
        fresh_system_configuration,
    )

    if any(
        type(value) is not bool
        for value in (
            bypass_mission_prerequisites,
            bypass_state_prerequisites,
            bypass_minimum_level,
            bypass_calendar_prerequisites,
            scoped_neo_intro,
        )
    ):
        raise ValueError("Invalid dungeon prerequisite bypass flags")
    if not isinstance(criterion, str) or len(criterion) > 32768:
        raise ValueError("Malformed dungeon criterion")
    if not criterion.strip():
        return True
    # Native localized annotations change error metadata, not their predicate.
    annotated = re.sub(
        r'@\("[^"\n]+"\)\s*([^@]+)@', lambda match: "(" + match[1] + ")", criterion
    )
    if "@" in annotated:
        raise ValueError("Malformed dungeon criterion annotation")
    # Native SHARP wraps predicate metadata without rebinding its arguments.
    # Normalize this dungeon annotation before the unchanged combat parser.
    annotated = re.sub(r"#([^#]+)#", lambda match: "(" + match[1] + ")", annotated)
    if "#" in annotated:
        raise ValueError("Malformed dungeon criterion SHARP annotation")
    tree = parse_local_criterion(annotated)
    queries = {} if queries is None else queries
    if not isinstance(queries, dict):
        raise ValueError("Invalid dungeon criterion query authority")
    names = {
        "IsNeoServer",
        "GetBooleanSystemConfiguration",
        "GetRealLevel",
        "IsNewPlayer",
        "GetLevel",
        "GetNationId",
        "GetInstanceId",
        "GetX",
        "GetY",
        "GetZ",
        "GetItemQuantity",
        "HasState",
        "IsHero",
        "IsInFight",
        "IsAfter",
        "IsBefore",
        "GetDate",
        "IsAchievementActive",
        "IsAchievementRunning",
        "IsAchievementObjectiveComplete",
        "IsAchievementComplete",
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and (
            not isinstance(node.func, ast.Name) or node.func.id not in names
        ):
            raise ValueError("Unsupported dungeon criterion")
    comparisons = {
        ast.Gt: operator.gt,
        ast.GtE: operator.ge,
        ast.Lt: operator.lt,
        ast.LtE: operator.le,
        ast.Eq: operator.eq,
        ast.NotEq: operator.ne,
    }

    waived = object()

    def boolean(value):
        if value is waived:
            return value
        if type(value) is not bool:
            raise ValueError("Dungeon predicate lacks boolean authority")
        return value

    def is_real_level(node):
        return (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "GetRealLevel"
            and not node.args
            and not node.keywords
        )

    def is_minimum(left, op, right, negated):
        literal = (
            lambda item: isinstance(item, ast.Constant) and type(item.value) is int
        )
        if is_real_level(left) and literal(right):
            return isinstance(op, (ast.Lt, ast.LtE) if negated else (ast.Gt, ast.GtE))
        if literal(left) and is_real_level(right):
            return isinstance(op, (ast.Gt, ast.GtE) if negated else (ast.Lt, ast.LtE))
        return False

    def visit(node, negated=False):
        if isinstance(node, ast.Constant) and type(node.value) in (int, str, bool):
            return node.value
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            value = visit(node.operand, negated)
            if type(value) is not int:
                raise ValueError("Native criterion sign requires integer authority")
            value = -value if isinstance(node.op, ast.USub) else value
            if not -(2**63) <= value < 2**63:
                raise ValueError("Native criterion sign exceeds integral bounds")
            return value
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left, right = visit(node.left, negated), visit(node.right, negated)
            if type(left) is not int or type(right) is not int:
                raise ValueError("Native criterion addition requires integer authority")
            result = left + right
            if not -(2**63) <= result < 2**63:
                raise ValueError("Native criterion addition exceeds integral bounds")
            return result
        if isinstance(node, ast.BoolOp):
            values = [boolean(visit(value, negated)) for value in node.values]
            if isinstance(node.op, ast.And):
                return (
                    False if False in values else waived if waived in values else True
                )
            if isinstance(node.op, ast.Or):
                return True if True in values else waived if waived in values else False
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            value = boolean(visit(node.operand, not negated))
            return waived if value is waived else not value
        if isinstance(node, ast.Compare):
            left_node = node.left
            left = visit(left_node, negated)
            results = []
            for op, right_node in zip(node.ops, node.comparators):
                right = visit(right_node, negated)
                if (
                    type(left) is not int
                    or type(right) is not int
                    or type(op) not in comparisons
                ):
                    raise ValueError("Unsupported dungeon comparison")
                # Waive only a literal lower-bound predicate in its actual
                # boolean polarity. Upper bounds/equality retain real values.
                # Chained comparisons still check every non-level relation.
                calendar_operand = any(
                    isinstance(item, ast.Call)
                    and isinstance(item.func, ast.Name)
                    and item.func.id == "GetDate"
                    for item in (left_node, right_node)
                )
                results.append(
                    waived
                    if bypass_calendar_prerequisites and calendar_operand
                    else waived
                    if bypass_minimum_level
                    and is_minimum(left_node, op, right_node, negated)
                    else comparisons[type(op)](left, right)
                )
                left_node, left = right_node, right
            return False if False in results else waived if waived in results else True
        if isinstance(node, ast.Call):
            name, args = node.func.id, tuple(visit(arg) for arg in node.args)
            if name in ("IsHero", "IsInFight") and not args and not node.keywords:
                query = queries.get(name)
                if not callable(query):
                    raise ValueError("Missing dungeon predicate authority: " + name)
                return boolean(query())
            if name == "IsNeoServer" and not args:
                try:
                    if is_neo_server(store):
                        return True
                except ValueError:
                    if not scoped_neo_intro:
                        raise
                if (
                    not scoped_neo_intro
                    or " ".join(criterion.split())
                    != "IsNeoServer() and GetRealLevel() >= 12"
                    or not isinstance(character, dict)
                ):
                    return False
                from wakfu_server.achievements import neo_raid_scope

                with store.connection() as db:
                    scope = neo_raid_scope.for_owner(db, character)
                    current = db.execute(
                        "SELECT revision FROM native_quest_metadata_releases "
                        "ORDER BY imported_at DESC LIMIT 1"
                    ).fetchone()
                return (
                    scope is not None
                    and current is not None
                    and scope.revision == current["revision"]
                )
            if name == "GetBooleanSystemConfiguration" and len(args) == 1:
                return boolean_system_configuration(
                    SimpleNamespace(
                        native_system_configuration=fresh_system_configuration()
                    ),
                    args[0],
                )
            if name == "GetNationId" and not args and not node.keywords:
                from wakfu_server.nation_state import NATION_IDS

                nation = None if character is None else character.get("nation_id")
                if type(nation) is not int or nation not in NATION_IDS:
                    raise ValueError("Missing owned character nation authority")
                return nation
            if name == "GetInstanceId" and not args and not node.keywords:
                # Native exploration uses its world/map identity here, not the
                # server's separate private-instance membership identifier.
                world = None if character is None else character.get("map_id")
                if type(world) is not int or not 0 <= world < 2**31:
                    raise ValueError("Missing native exploration world authority")
                return world
            if name in ("GetX", "GetY", "GetZ") and not args and not node.keywords:
                if (
                    not isinstance(character, dict)
                    or any(
                        type(character.get(key)) is not int or character[key] <= 0
                        for key in ("id", "account_id", "map_id")
                    )
                    or type(character.get("instance_id")) is not int
                    or character["instance_id"] < 0
                ):
                    raise ValueError("Missing owned character coordinate authority")
                axis = {"GetX": "x", "GetY": "y", "GetZ": "z"}[name]
                value = character.get(axis)
                bound = 2**15 if axis == "z" else 2**31
                if type(value) is not int or not -bound <= value < bound:
                    raise ValueError("Missing native character coordinate authority")
                return value
            if name == "GetLevel" and not args and not node.keywords:
                # Store.character hydrates the selected owned build; combat
                # producers may supply their authoritative modulated projection.
                level = None if character is None else character.get("effective_level")
                if type(level) is not int or level < 1:
                    raise ValueError("Missing effective character level authority")
                return level
            if name == "GetRealLevel" and not args:
                level = None if character is None else character.get("level")
                if type(level) is not int or level < 1:
                    raise ValueError("Missing real character level authority")
                return level
            if name == "IsNewPlayer" and not args and not node.keywords:
                if (
                    not isinstance(character, dict)
                    or type(character.get("_native_is_new_player")) is not bool
                ):
                    raise ValueError(
                        "Missing locally qualified native new-player authority"
                    )
                return character["_native_is_new_player"]
            if name == "GetItemQuantity" and args:
                from wakfu_server.characters.exploration_secrets import account_quantity

                quantity = owned_item_quantity(
                    None if character is None else character.get("inventory_items"),
                    args,
                )
                from wakfu_server.items.quest_inventory import (
                    quantity as quest_quantity,
                )

                quantity += quest_quantity(character, args)
                # Native eKE counts bag/character quest inventory first and
                # then flX account quest quantities, preserving int32 overflow.
                return (
                    (quantity + account_quantity(character, args) + 2**31) % 2**32
                ) - 2**31
            if name == "GetDate":
                if node.keywords:
                    raise ValueError("Invalid dungeon date predicate arguments")
                if args:
                    return calendar_milliseconds(args)
                current = now_ms if now_ms is not None else int(store.clock() * 1000)
                if type(current) is not int:
                    raise ValueError("Missing current UTC date authority")
                return current
            if name in ("IsAfter", "IsBefore"):
                date = calendar_milliseconds(args)
                if bypass_calendar_prerequisites:
                    return waived
                current = now_ms
                if current is None:
                    current = int(store.clock() * 1000)
                if type(current) is not int:
                    raise ValueError("Missing current UTC date authority")
                return current > date if name == "IsAfter" else current < date
            if name in (
                "HasState",
                "IsAchievementActive",
                "IsAchievementRunning",
                "IsAchievementObjectiveComplete",
                "IsAchievementComplete",
            ):
                if len(args) != 1 or type(args[0]) is not int or args[0] <= 0:
                    raise ValueError("Invalid dungeon state or achievement predicate")
                if (
                    name == "HasState"
                    and bypass_state_prerequisites
                    or name != "HasState"
                    and bypass_mission_prerequisites
                ):
                    return waived
                query = queries.get(name)
                if not callable(query):
                    raise ValueError("Missing dungeon predicate authority: " + name)
                return boolean(query(args[0]))
            raise ValueError("Unsupported dungeon criterion arguments")
        raise ValueError("Unsupported dungeon criterion syntax")

    result = boolean(visit(tree))
    return True if result is waived else result
