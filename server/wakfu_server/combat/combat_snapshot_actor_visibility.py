"""Read-only roster projection from registered native fighter lifecycle."""


def hidden_snapshot_actor_ids(fight):
    return snapshot_actor_visibility(fight)[0]


def snapshot_actor_visibility(fight):
    """Return hidden IDs and visible OFF_PLAY IDs from one lifecycle view."""
    from .combat_pve_departure import retired_pve_actor_ids
    from .combat_summon_retirement import retired_summon_ids
    from .combat_ordinary_qi_retirement import retired_ordinary_qi_ids
    from .combat_forced_retirement import retired_forced_fighter_ids

    from .combat_global_pv_read_view import NativeGlobalPVReadView

    view = NativeGlobalPVReadView(fight)
    hidden = set(
        retired_pve_actor_ids(fight, pv_view=view)
        | retired_summon_ids(fight, pv_view=view)
    )
    off_play = set()
    if not hasattr(fight, "native_global_pv_collections"):
        return hidden, off_play

    # Irreversible presentation removal must be backed by its actual native
    # lifecycle receipt. A naked OUT_OF_PLAY flag cannot hide a live/corpse
    # actor or release signed-byte roster capacity.
    completed = (
        hidden
        | retired_ordinary_qi_ids(fight, pv_view=view)
        | retired_forced_fighter_ids(fight, pv_view=view)
    )

    for identity in fight.actors:
        # A withdrawn registration and irreversible OUT_OF_PLAY are absent
        # from presentation. Reversible OFF_PLAY corpses remain reconnectable.
        if not view.registered(fight, identity):
            hidden.add(identity)
            continue
        guards = view.guards(fight, identity)
        if guards["baK"]:
            if identity not in completed:
                raise ValueError("Unverified native snapshot fighter retirement")
            hidden.add(identity)
        elif guards["baG"] and identity not in hidden:
            # cvb.myC uses fdx status (2 for OFF_PLAY), independent of HP
            # and distinct from the live 12727 death transition byte.
            off_play.add(identity)
    return hidden, off_play
