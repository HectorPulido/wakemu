"""Real same-account hero characters, without synthetic accounts or sessions."""
NATIVE_HERO_CAP = 2


class CompanySelectionRejected(ValueError):
    """A valid owned selection would change a currently frozen company."""


def preflight_main_selection(
    db, account_id, main_character_id=None, *, store=None, generation=None
):
    """Fence a prospective company change before creation/selection mutates.

    The caller already owns the account row. Lock its session before company
    characters, matching dungeon admission's session/character boundary. A
    reconnect to the same leader or an already active hero preserves the frozen
    company. A different owned character still changes its membership.
    """
    from psycopg.pq import TransactionStatus

    if db.info.transaction_status != TransactionStatus.INTRANS:
        raise ValueError("Company selection requires an active transaction")
    db.execute(
        "SELECT account_id FROM sessions WHERE account_id=%s FOR UPDATE", (account_id,)
    )
    from wakfu_server.company_context_recovery import (
        reconcile_public_dungeon_memberships,
    )

    reconcile_public_dungeon_memberships(db, account_id)
    row = db.execute(
        "SELECT leader_id FROM account_hero_rosters WHERE account_id=%s FOR UPDATE",
        (account_id,),
    ).fetchone()
    if row is None or row["leader_id"] == main_character_id:
        return
    slots = db.execute(
        "SELECT character_id FROM account_hero_slots WHERE account_id=%s ORDER BY slot FOR UPDATE",
        (account_id,),
    ).fetchall()
    identities = sorted(
        {row["leader_id"], *(entry["character_id"] for entry in slots)}
        | ({main_character_id} if main_character_id is not None else set())
    )
    owned = db.execute(
        "SELECT id FROM characters WHERE account_id=%s AND id=ANY(%s) "
        "AND deleted_at IS NULL ORDER BY id FOR UPDATE",
        (account_id, identities),
    ).fetchall()
    if [entry["id"] for entry in owned] != identities:
        raise ValueError("Company selection contains an unavailable owned character")
    try:
        if any(entry["character_id"] == main_character_id for entry in slots):
            from wakfu_server.combat_admitted_main_reconnect import (
                admitted_main_reconnect,
            )

            reconnect = store is not None and admitted_main_reconnect(
                db,
                store,
                account_id,
                generation,
                main_character_id,
                row["leader_id"],
                selected=False,
            )
            if not reconnect:
                _outside_combat(db, identities)
            _switch_instance_authority(
                db, row["leader_id"], main_character_id, update_owner=False
            )
        else:
            _idle(db, identities)
    except ValueError as error:
        raise CompanySelectionRejected(str(error)) from error


def session_authorized(db, row):
    """An inactive owned hero uses its selected main's real account lease."""
    if row["selected_character_id"] == row["id"]:
        return True
    return (
        db.execute(
            "SELECT 1 FROM account_hero_slots h JOIN account_hero_rosters r USING(account_id) "
            "WHERE h.account_id=%s AND h.character_id=%s AND r.leader_id=%s",
            (row["account_id"], row["id"], row["selected_character_id"]),
        ).fetchone()
        is not None
    )


def expand_session_rows(db, store, rows):
    """Freeze owned heroes beside their fenced mains without extra sessions."""
    result = []
    for main in rows:
        result.append(dict(main))
        roster = load_roster(db, store, main["account_id"], main["id"])
        for hero in roster["heroes"]:
            store.lock_character(
                db, main["account_id"], main["generation"], hero["id"], selected=False
            )
            row = dict(
                hero,
                generation=main["generation"],
                expires_at=main["expires_at"],
                selected_character_id=main["id"],
                hero_main_id=main["id"],
            )
            for key in ("map_id", "instance_id", "x", "y", "z"):
                row[key] = main[key]
            db.execute(
                "UPDATE characters SET map_id=%s,instance_id=%s,x=%s,y=%s,z=%s WHERE id=%s",
                tuple(row[key] for key in ("map_id", "instance_id", "x", "y", "z"))
                + (row["id"],),
            )
            result.append(row)
    if len(result) > 6 or len({row["id"] for row in result}) != len(result):
        raise ValueError("Native party including heroes exceeds six unique characters")
    return sorted(result, key=lambda row: row["id"])


def _outside_combat(db, identities):
    if db.execute(
        "SELECT 1 FROM combat_fight_participants p JOIN combat_fights f ON f.id=p.fight_id "
        "WHERE p.character_id=ANY(%s) AND f.status IN ('placement','active') "
        "AND NOT EXISTS(SELECT 1 FROM combat_pve_withdrawals w "
        "WHERE w.fight_id=p.fight_id AND w.character_id=p.character_id "
        "AND w.account_id=p.account_id AND w.returned_at IS NOT NULL "
        "AND w.health_returned_at IS NOT NULL) LIMIT 1",
        (list(identities),),
    ).fetchone():
        raise ValueError("Hero roster cannot change during combat")


def _idle(db, identities):
    _outside_combat(db, identities)
    # Historical reward membership survives surrender. Release only a fully
    # returned owner; exterior position alone also occurs during admission.
    if db.execute(
        "SELECT 1 FROM rift_instances r JOIN characters c "
        "ON r.members @> jsonb_build_array(c.id) "
        "WHERE r.status IN ('entered','running') AND c.id=ANY(%s) "
        "AND NOT(c.instance_id<>r.instance_id AND EXISTS("
        "SELECT 1 FROM combat_pve_withdrawals w WHERE w.fight_id=r.fight_id "
        "AND w.character_id=c.id AND w.account_id=c.account_id "
        "AND w.returned_at IS NOT NULL AND w.health_returned_at IS NOT NULL)) LIMIT 1",
        (list(identities),),
    ).fetchone():
        raise ValueError("Hero roster is frozen by an active rift")
    if db.execute(
        "SELECT 1 FROM dungeon_instance_members WHERE character_id=ANY(%s) "
        "AND status='active' LIMIT 1",
        (list(identities),),
    ).fetchone():
        raise ValueError("Hero roster is frozen by an active dungeon")


def _fence(db, store, account_id, generation, main_character_id):
    db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
    store.lock_character(db, account_id, generation, main_character_id)
    row = db.execute(
        "SELECT * FROM account_hero_rosters WHERE account_id=%s FOR UPDATE",
        (account_id,),
    ).fetchone()
    if row is None:
        row = db.execute(
            "INSERT INTO account_hero_rosters(account_id,leader_id) VALUES(%s,%s) RETURNING *",
            (account_id, main_character_id),
        ).fetchone()
    if row["leader_id"] != main_character_id:
        raise ValueError("Selected character does not own the active hero roster")
    return row


def load_roster(db, store, account_id, main_character_id, *, include_leader=True):
    """Load owned character snapshots; caller fences the main selected session."""
    row = db.execute(
        "SELECT * FROM account_hero_rosters WHERE account_id=%s", (account_id,)
    ).fetchone()
    if row is None:
        return {
            "leader": (
                store.character(account_id, main_character_id, db)
                if include_leader
                else None
            ),
            "heroes": (),
            "revision": 0,
        }
    if row["leader_id"] != main_character_id:
        raise ValueError("Hero roster leader differs from selected character")
    slots = db.execute(
        "SELECT slot,character_id FROM account_hero_slots WHERE account_id=%s ORDER BY slot",
        (account_id,),
    ).fetchall()
    ids = [r["character_id"] for r in slots]
    if (
        len(ids) > NATIVE_HERO_CAP
        or len(set(ids)) != len(ids)
        or main_character_id in ids
    ):
        raise ValueError("Invalid native hero roster")
    return {
        "leader": (
            store.character(account_id, main_character_id, db)
            if include_leader
            else None
        ),
        "heroes": tuple(store.character(account_id, i, db) for i in ids),
        "slots": tuple(r["slot"] for r in slots),
        "revision": row["revision"],
    }


def follow_main(db, store, account_id, generation, main_character_id, *, arrivals=None):
    """Move the active owned companions with their fenced main, atomically."""
    db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
    store.lock_character(db, account_id, generation, main_character_id)
    db.execute(
        "SELECT account_id FROM account_hero_rosters WHERE account_id=%s FOR UPDATE",
        (account_id,),
    )
    roster = load_roster(db, store, account_id, main_character_id)
    keys = ("map_id", "instance_id", "x", "y", "z")
    companions = []
    for hero in roster["heroes"]:
        identity = hero["id"]
        store.lock_character(db, account_id, generation, identity, selected=False)
        if db.execute(
            "SELECT 1 FROM combat_fight_participants p JOIN combat_fights f ON f.id=p.fight_id "
            "WHERE p.character_id=%s AND f.status IN ('placement','active') "
            "AND NOT EXISTS(SELECT 1 FROM combat_pve_withdrawals w WHERE w.fight_id=p.fight_id "
            "AND w.character_id=p.character_id) LIMIT 1",
            (identity,),
        ).fetchone():
            raise ValueError("Hero already has durable combat membership")
        db.execute(
            "UPDATE characters SET map_id=%s,instance_id=%s,x=%s,y=%s,z=%s "
            "WHERE id=%s AND account_id=%s",
            tuple(roster["leader"][key] for key in keys) + (identity, account_id),
        )
        from wakfu_server.guild_haven_world import project_character

        companion = project_character(
            db, dict(hero, **{key: roster["leader"][key] for key in keys})
        )
        companions.append(companion)
        if arrivals is not None:
            arrivals.append((hero, companion))
    from wakfu_server.haven_world_travel import follow_company_visit

    follow_company_visit(db, main_character_id, [hero["id"] for hero in companions])
    return dict(roster, heroes=tuple(companions))


def add(store, account_id, generation, main_character_id, hero_id):
    if type(hero_id) is not int or hero_id <= 0 or hero_id == main_character_id:
        raise ValueError("Invalid hero identity")
    with store.connection() as db:
        _fence(db, store, account_id, generation, main_character_id)
        hero = db.execute(
            "SELECT * FROM characters WHERE account_id=%s AND id=%s "
            "AND deleted_at IS NULL FOR UPDATE",
            (account_id, hero_id),
        ).fetchone()
        if hero is None:
            raise ValueError("Hero character unavailable or foreign")
        if hero["hp"] <= 0:
            raise ValueError("Dead characters cannot join as heroes")
        from wakfu_server.characters.starter_decks import initialize as initialize_decks

        initialize_decks(db, store.character(account_id, hero_id, db))
        roster = load_roster(db, store, account_id, main_character_id)
        identities = [main_character_id, hero_id] + [r["id"] for r in roster["heroes"]]
        _outside_combat(db, identities)
        if any(r["id"] == hero_id for r in roster["heroes"]):
            return dict(roster, applied=False)
        sidekick_count = db.execute(
            "SELECT count(*) AS n FROM account_companion_slots WHERE account_id=%s",
            (account_id,),
        ).fetchone()["n"]
        if len(roster["heroes"]) + sidekick_count >= NATIVE_HERO_CAP:
            raise ValueError("Native company slots are full")
        if db.execute(
            "SELECT 1 FROM player_party_members WHERE character_id=%s", (hero_id,)
        ).fetchone():
            raise ValueError("Hero already belongs to an ordinary player party")
        from wakfu_server.characters.hero_instance_membership import reconcile

        reconcile(
            db, store, account_id, generation, roster["leader"], hero, joining=True
        )
        slot = next(
            i for i in range(NATIVE_HERO_CAP) if i not in roster.get("slots", ())
        )
        db.execute(
            "INSERT INTO account_hero_slots(account_id,slot,character_id) VALUES(%s,%s,%s)",
            (account_id, slot, hero_id),
        )
        leader = roster["leader"]
        db.execute(
            "UPDATE characters SET map_id=%s,instance_id=%s,x=%s,y=%s,z=%s WHERE id=%s",
            tuple(leader[k] for k in ("map_id", "instance_id", "x", "y", "z"))
            + (hero_id,),
        )
        db.execute(
            "UPDATE account_hero_rosters SET revision=revision+1 WHERE account_id=%s",
            (account_id,),
        )
        party = _ensure_party(db, main_character_id)
        party_rows = db.execute(
            "SELECT c.* FROM player_party_members m JOIN characters c ON c.id=m.character_id "
            "WHERE m.party_id=%s",
            (party["id"],),
        ).fetchall()
        human_rows = augment_party(db, store, party_rows)
        from wakfu_server.companions import controlled_count

        if (
            len(human_rows) + controlled_count(db, [row["id"] for row in party_rows])
            > 6
        ):
            raise ValueError("Native party including companions exceeds six members")
        from wakfu_server.consumable_world_lifecycle import company_membership

        company_membership(store, db, account_id, generation, (), (hero_id,))
        return dict(load_roster(db, store, account_id, main_character_id), applied=True)


def remove(store, account_id, generation, main_character_id, hero_id):
    if type(hero_id) is not int or hero_id <= 0 or hero_id == main_character_id:
        raise ValueError("Invalid hero removal identity")
    with store.connection() as db:
        _fence(db, store, account_id, generation, main_character_id)
        if (
            db.execute(
                "SELECT 1 FROM characters WHERE account_id=%s AND id=%s AND deleted_at IS NULL",
                (account_id, hero_id),
            ).fetchone()
            is None
        ):
            raise ValueError("Hero removal character unavailable or foreign")
        roster = load_roster(db, store, account_id, main_character_id)
        _outside_combat(db, [main_character_id] + [r["id"] for r in roster["heroes"]])
        companion = next(
            (row for row in roster["heroes"] if row["id"] == hero_id), None
        )
        if companion is not None:
            from wakfu_server.characters.hero_instance_membership import reconcile

            reconcile(
                db,
                store,
                account_id,
                generation,
                roster["leader"],
                companion,
                joining=False,
            )
        removed = db.execute(
            "DELETE FROM account_hero_slots WHERE account_id=%s AND character_id=%s RETURNING slot",
            (account_id, hero_id),
        ).fetchone()
        if removed:
            from wakfu_server.consumable_world_lifecycle import company_membership

            company_membership(store, db, account_id, generation, (hero_id,), ())
            db.execute(
                "UPDATE account_hero_rosters SET revision=revision+1 WHERE account_id=%s",
                (account_id,),
            )
        return dict(
            load_roster(db, store, account_id, main_character_id),
            applied=removed is not None,
        )


def select_main(store, account_id, generation, main_character_id, *, db=None):
    """Align a newly selected real main with the saved roster, preserving hero slots."""
    from contextlib import nullcontext
    from psycopg.pq import TransactionStatus

    if db is not None and db.info.transaction_status != TransactionStatus.INTRANS:
        raise ValueError("Company selection requires an active transaction")
    with nullcontext(db) if db is not None else store.connection() as db:
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
        store.lock_character(db, account_id, generation, main_character_id)
        row = db.execute(
            "SELECT * FROM account_hero_rosters WHERE account_id=%s FOR UPDATE",
            (account_id,),
        ).fetchone()
        previous_members = set()
        if row is not None:
            previous_members.add(row["leader_id"])
            previous_members.update(
                entry["character_id"]
                for entry in db.execute(
                    "SELECT character_id FROM account_hero_slots WHERE account_id=%s ORDER BY slot",
                    (account_id,),
                ).fetchall()
            )
        if row is None:
            _fence(db, store, account_id, generation, main_character_id)
        elif row["leader_id"] != main_character_id:
            slots = db.execute(
                "SELECT * FROM account_hero_slots WHERE account_id=%s ORDER BY slot",
                (account_id,),
            ).fetchall()
            selected = next(
                (r for r in slots if r["character_id"] == main_character_id), None
            )
            identities = [row["leader_id"], main_character_id] + [
                entry["character_id"] for entry in slots
            ]
            if selected:
                from wakfu_server.combat_admitted_main_reconnect import (
                    admitted_main_reconnect,
                )

                if not admitted_main_reconnect(
                    db,
                    store,
                    account_id,
                    generation,
                    main_character_id,
                    row["leader_id"],
                ):
                    _outside_combat(db, identities)
                _switch_instance_authority(db, row["leader_id"], main_character_id)
            else:
                _idle(db, identities)
            if selected:
                db.execute(
                    "UPDATE account_hero_slots SET character_id=%s WHERE account_id=%s AND slot=%s",
                    (row["leader_id"], account_id, selected["slot"]),
                )
            db.execute(
                "UPDATE account_hero_rosters SET leader_id=%s,revision=revision+1 WHERE account_id=%s",
                (main_character_id, account_id),
            )
            membership = db.execute(
                "SELECT party_id FROM player_party_members WHERE character_id=%s FOR UPDATE",
                (row["leader_id"],),
            ).fetchone()
            if membership is not None:
                db.execute(
                    "UPDATE player_party_members SET character_id=%s WHERE character_id=%s",
                    (main_character_id, row["leader_id"]),
                )
                db.execute(
                    "UPDATE player_parties SET leader_id=CASE WHEN leader_id=%s THEN %s ELSE leader_id END,"
                    "revision=revision+1 WHERE id=%s",
                    (row["leader_id"], main_character_id, membership["party_id"]),
                )
        from wakfu_server.consumable_world_lifecycle import company_membership

        current_members = {main_character_id}
        current_members.update(
            entry["character_id"]
            for entry in db.execute(
                "SELECT character_id FROM account_hero_slots WHERE account_id=%s ORDER BY slot",
                (account_id,),
            ).fetchall()
        )
        company_membership(
            store, db, account_id, generation, previous_members, current_members
        )
        return load_roster(db, store, account_id, main_character_id)


def _switch_instance_authority(db, main_character_id, hero_id, *, update_owner=True):
    """Preserve frozen participants while changing their account's input owner."""
    identities = [main_character_id, hero_id]
    memberships = db.execute(
        "SELECT instance_id,character_id FROM dungeon_instance_members "
        "WHERE character_id=ANY(%s) AND status='active' FOR UPDATE",
        (identities,),
    ).fetchall()
    if memberships and (
        len(memberships) != 2 or len({row["instance_id"] for row in memberships}) != 1
    ):
        raise ValueError("Selected hero does not share the active dungeon membership")
    runs = db.execute(
        "SELECT r.instance_id,r.owner_character_id,r.members FROM rift_instances r "
        "WHERE r.status IN ('entered','running') AND EXISTS("
        "SELECT 1 FROM characters c WHERE c.id=ANY(%s) "
        "AND r.members @> jsonb_build_array(c.id) "
        "AND NOT(c.instance_id<>r.instance_id AND EXISTS("
        "SELECT 1 FROM combat_pve_withdrawals w WHERE w.fight_id=r.fight_id "
        "AND w.character_id=c.id AND w.account_id=c.account_id "
        "AND w.returned_at IS NOT NULL AND w.health_returned_at IS NOT NULL))) "
        "ORDER BY r.instance_id FOR UPDATE",
        (identities,),
    ).fetchall()
    for run in runs:
        if not set(identities).issubset(run["members"]):
            raise ValueError("Selected hero does not share the frozen rift membership")
        if update_owner and run["owner_character_id"] == main_character_id:
            db.execute(
                "UPDATE rift_instances SET owner_character_id=%s,revision=revision+1 "
                "WHERE instance_id=%s",
                (hero_id, run["instance_id"]),
            )


def switch_main(store, account_id, generation, main_character_id, hero_id):
    """Atomically change the selected main and swap its real hero slot."""
    if type(hero_id) is not int or hero_id <= 0:
        raise ValueError("Invalid hero switch identity")
    with store.connection() as db:
        _fence(db, store, account_id, generation, main_character_id)
        roster = load_roster(db, store, account_id, main_character_id)
        if hero_id == main_character_id:
            return dict(roster, applied=False)
        slot = next(
            (
                slot
                for slot, hero in zip(roster["slots"], roster["heroes"])
                if hero["id"] == hero_id
            ),
            None,
        )
        if slot is None:
            raise ValueError("Only an active owned hero can become main")
        _outside_combat(
            db, [main_character_id] + [hero["id"] for hero in roster["heroes"]]
        )
        _switch_instance_authority(db, main_character_id, hero_id)
        leader = roster["leader"]
        db.execute(
            "UPDATE characters SET map_id=%s,instance_id=%s,x=%s,y=%s,z=%s WHERE id=%s",
            tuple(leader[k] for k in ("map_id", "instance_id", "x", "y", "z"))
            + (hero_id,),
        )
        db.execute(
            "UPDATE account_hero_slots SET character_id=%s WHERE account_id=%s AND slot=%s",
            (main_character_id, account_id, slot),
        )
        db.execute(
            "UPDATE account_hero_rosters SET leader_id=%s,revision=revision+1 WHERE account_id=%s",
            (hero_id, account_id),
        )
        membership = db.execute(
            "SELECT party_id FROM player_party_members WHERE character_id=%s FOR UPDATE",
            (main_character_id,),
        ).fetchone()
        if membership is not None:
            db.execute(
                "UPDATE player_party_members SET character_id=%s WHERE character_id=%s",
                (hero_id, main_character_id),
            )
            db.execute(
                "UPDATE player_parties SET leader_id=CASE WHEN leader_id=%s THEN %s ELSE leader_id END,"
                "revision=revision+1 WHERE id=%s",
                (main_character_id, hero_id, membership["party_id"]),
            )
        from wakfu_server.characters.guild_character import record_presence

        record_presence(db, account_id, generation)
        db.execute(
            "UPDATE sessions SET character_id=%s WHERE account_id=%s AND generation=%s",
            (hero_id, account_id, generation),
        )
        from wakfu_server import health_store

        # Switching the selected actor starts its idle health lifecycle, even
        # when this hero has never been selected through the login screen.
        health_store.initialize(
            store, account_id, generation, hero_id, exploration=True, db=db
        )
        return dict(load_roster(db, store, account_id, hero_id), applied=True)


def augment_party(db, store, members):
    """Virtual native hero rows share their main's account association."""
    result = []
    for member in members:
        result.append(dict(member))
        roster = db.execute(
            "SELECT leader_id FROM account_hero_rosters WHERE account_id=%s",
            (member["account_id"],),
        ).fetchone()
        if roster is not None and roster["leader_id"] == member["id"]:
            for row in db.execute(
                "SELECT character_id FROM account_hero_slots WHERE account_id=%s ORDER BY slot",
                (member["account_id"],),
            ).fetchall():
                hero = store.character(member["account_id"], row["character_id"], db)
                hero["hero_main_id"] = member["id"]
                result.append(hero)
    if len(result) > 6 or len({member["id"] for member in result}) != len(result):
        raise ValueError("Native party including heroes exceeds six unique characters")
    return result


def _ensure_party(db, main_character_id):
    from wakfu_server import player_parties

    party = player_parties._party(db, main_character_id)
    if party is None:
        party = db.execute(
            "INSERT INTO player_parties(leader_id) VALUES(%s) RETURNING *",
            (main_character_id,),
        ).fetchone()
        db.execute(
            "INSERT INTO player_party_members(character_id,party_id) VALUES(%s,%s)",
            (main_character_id, party["id"]),
        )
    return party


def ensure_company_party(
    store, account_id, generation, main_character_id, *, include_leader=True
):
    """Restore a real private party for a saved company under its main lease."""
    with store.connection() as db:
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
        store.lock_character(db, account_id, generation, main_character_id)
        db.execute(
            "SELECT account_id FROM account_hero_rosters WHERE account_id=%s FOR UPDATE",
            (account_id,),
        ).fetchone()
        roster = load_roster(
            db, store, account_id, main_character_id, include_leader=include_leader
        )
        from wakfu_server.companions import controlled_count

        if roster["heroes"] or controlled_count(db, [main_character_id]):
            _ensure_party(db, main_character_id)
        return roster
