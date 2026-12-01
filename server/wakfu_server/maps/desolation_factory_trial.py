"""Source authority for the private, explicitly selected factory trial."""

REGISTRATION = "local_desolation_factory_offer"
ROUTE = "quest-offer-1418-34980-4688"
PUBLIC_ROUTE = "native_dungeon_201"
SOURCE = (1401, 34980, 4688)
TEMPLATE = 193
INTERIOR = 1418
CRITERION = (
    "IsAchievementRunning(5348) and IsAchievementObjectiveComplete(11291) "
    "and not IsAchievementObjectiveComplete(11293)"
)


def validate_destination(destination):
    if (
        destination is None
        or (destination["destination_id"], destination["map_id"], destination["cyZ"])
        != (SOURCE[2], INTERIOR, TEMPLATE)
        or tuple(destination[key] for key in "xyz") != (0, 0, 0)
        or destination["criterion"]
        or any(destination[field] for field in ("item_reference", "cyW", "cyX"))
        or destination["native_altitude_walkable"] is not True
    ):
        raise ValueError("Factory trial lost its actual public dungeon entrance")


def validate_route(raw, destination):
    validate_destination(destination)
    if (
        raw["key"] != ROUTE
        or tuple(
            raw[key] for key in ("entry_map_id", "entry_object_id", "destination_id")
        )
        != SOURCE
        or raw["start_map_id"] != INTERIOR
        or raw["criterion"] != CRITERION
        or raw["template_id"] != 1_000_000 + INTERIOR
        or raw["definition_id"] != raw["template_id"]
        or raw["native_definition_id"] is not None
        or raw["native_template_id"] != TEMPLATE
        or raw["native_localization_key"] != "content.77.1418"
    ):
        raise ValueError(
            "Factory trial route differs from its reviewed local declaration"
        )


def source_destination(source):
    if (
        source is None
        or (source["map_id"], source["id"]) != SOURCE[:2]
        or not source["approach_positions"]
    ):
        raise ValueError("Missing original physical factory entrance")
    destination = next(
        (row for row in source["destinations"] if row["destination_id"] == SOURCE[2]),
        None,
    )
    validate_destination(destination)
    return destination


def resolve_offer(route, source, *, key=ROUTE, criterion=CRITERION):
    if not route.offer_only or route.key != key or route.criterion != criterion:
        raise ValueError("Factory trial needs its explicit confirmed private offer")
    target = source_destination(source)
    return dict(
        route=route,
        source=source,
        native_destination=target,
        difficulty_selection=None,
        destination={
            key: target[key] for key in ("map_id", "x", "y", "z", "direction")
        },
    )
