"""Read current control from the installed embedding engine, without identity edits."""


def effective_server_controlled(fight, actor):
    from wakfu_server.combat_effective_control import (
        effective_server_controlled as query,
    )

    return query(fight, actor)


def effective_affiliation(fight, actor):
    from wakfu_server.combat_effective_control import effective_affiliation as query

    return query(fight, actor)


def trap_hidden_from(fight, observer, row):
    """Apply the verified fbc constructor's visibility to the observer's team."""
    if not row["native_trap_constructor"]["fqx"]:
        return False
    owner = fight.actors.get(row["owner_id"])
    return owner is None or effective_affiliation(
        fight, owner
    ) != effective_affiliation(fight, observer)


def effective_input_owner(fight, actor):
    from wakfu_server.combat_effective_control import effective_input_owner as query

    return query(fight, actor)
