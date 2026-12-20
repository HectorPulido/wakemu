"""Lease-bound adapter between PostgreSQL participants and shared combat FSMs.

This module deliberately does not create actor serializers or interpret combat
actions. The network dispatcher supplies those native factories and routes each
accepted action through these ordered registry operations.
"""

from wakfu_server.combat_shared import Registry, Session
from wakfu_server.fight_store import join_participant
from copy import copy, deepcopy
from .combat_input_observation import observe_authority, observe_fact


class CombatSessionAdapter:
    def __init__(self, store, *, player_appearance=None):
        self.store = store
        self.player_appearance = player_appearance
        self.registry = Registry(
            self._lease_is_current,
            admitted_main_reconnect=self._admitted_main_reconnect,
        )

    def _admitted_main_reconnect(self, shared, previous, session):
        from .combat_admitted_main_reconnect import admitted_main_reconnect

        with self.store.connection() as db:
            return admitted_main_reconnect(
                db,
                self.store,
                session.account_id,
                session.generation,
                session.character_id,
                previous.character_id,
                fight_id=shared.fight.id,
                previous_generation=previous.generation,
            )

    def reconnect_owner_matches(self, shared, session):
        return self.registry.reconnect_owner_matches(shared, session)

    def _lease_is_current(self, session):
        return self.store.current_character_session(
            session.account_id, session.generation, session.character_id
        )

    def session(self, account_id, generation, character):
        """Create a registry identity only for the currently selected lease."""
        entry = Session(
            account_id,
            character["id"],
            generation,
            character["map_id"],
            character.get("instance_id", 0),
        )
        self.registry._live(entry)
        return entry

    def lookup_character(self, character_id):
        return self.registry.lookup_character(character_id)

    def register(
        self,
        session,
        fight,
        *,
        runtime=None,
        group_lease=None,
        join_context=None,
    ):
        """Register a placement FSM after its durable starter row exists."""
        if join_context is not None:
            if not isinstance(join_context, dict):
                raise ValueError("Native join context must be a mapping")
            join_context = dict(join_context)
            join_context.setdefault("actor_payload", self.actor_payload)
        with self.store.connection() as db:
            row = db.execute(
                "SELECT p.team,p.session_generation,f.status "
                "FROM combat_fights f JOIN combat_fight_participants p "
                "ON p.fight_id=f.id WHERE f.id=%s AND p.character_id=%s "
                "AND p.account_id=%s",
                (fight.id, session.character_id, session.account_id),
            ).fetchone()
        if (
            row is None
            or row["status"] != "placement"
            or row["session_generation"] != session.generation
            or row["team"] != fight.actors[session.character_id].team
        ):
            raise ValueError("Fight starter has no matching durable lease")
        return self.registry.register(
            fight,
            session,
            runtime=runtime,
            group_lease=group_lease,
            join_context=join_context,
        )

    def register_duel(
        self,
        fight,
        sessions,
        *,
        runtime=None,
        auto_locked=False,
        initial_packets,
        db=None,
        join_context=None,
    ):
        """Register a database-authorized duel after both owners are prepared."""
        from contextlib import nullcontext
        from psycopg.pq import TransactionStatus

        sessions = tuple(sessions)
        if not sessions or len({session.account_id for session in sessions}) != len(
            sessions
        ):
            raise ValueError("Duel transport sessions must be unique and live")
        if db is not None and db.info.transaction_status != TransactionStatus.INTRANS:
            raise ValueError(
                "Duel registration requires the active acceptance transaction"
            )
        with (
            nullcontext(db) if db is not None else self.store.connection()
        ) as connection:
            rows = tuple(
                connection.execute(
                    "SELECT p.character_id,p.account_id,p.team,p.session_generation,"
                    "f.status,f.fight_kind,s.character_id AS selected_character_id,"
                    "s.expires_at FROM combat_fights f "
                    "JOIN combat_fight_participants p ON p.fight_id=f.id "
                    "JOIN sessions s ON s.account_id=p.account_id "
                    "AND s.generation=p.session_generation "
                    "WHERE f.id=%s ORDER BY p.character_id FOR UPDATE OF s",
                    (fight.id,),
                )
            )
        owners = {session.account_id: session for session in sessions}
        expected = {
            (actor.owner_id, actor.id, owners[actor.owner_id].generation)
            for actor in fight.actors.values()
            if actor.controlled and actor.owner_id in owners
        }
        actual = {
            (row["account_id"], row["character_id"], row["session_generation"])
            for row in rows
        }
        if (
            len(rows) != len(expected)
            or actual != expected
            or any(
                row["selected_character_id"] != owners[row["account_id"]].character_id
                or row["expires_at"] <= self.store.now()
                for row in rows
            )
            or any(
                row["status"] != "placement" or row["fight_kind"] != "duel"
                for row in rows
            )
            or any(
                fight.actors[row["character_id"]].team != row["team"] for row in rows
            )
        ):
            raise ValueError("Duel runtime has no matching durable owner roster")
        return self.registry.register_duel(
            fight,
            sessions,
            runtime=runtime,
            auto_locked=auto_locked,
            initial_packets=initial_packets,
            # The rows above were joined under the acceptance transaction.
            # Rechecking through Store.current_character_session would open a
            # second connection and wait on the session locks held by `db`.
            leases_validated=True,
            join_context=join_context,
        )

    def player_actor(self, session, *, team):
        """Build and natively initialize a joining owner actor from Store state."""
        from wakfu_server.combat_state import Actor
        from wakfu_server.combat_orientation import INITIAL_PLAYER_DIRECTION
        from wakfu_server.combat_actor_snapshot import build_player_snapshot
        from wakfu_server.equipment_stats import combat_resources
        from wakfu_server.builds import effective_sheet_level

        character = self.store.character(session.account_id, session.character_id)
        from wakfu_server import territory_bonuses

        with self.store.connection() as db:
            character = territory_bonuses.reconcile_owned(
                self.store, session.account_id, session.generation, character, db=db
            )
            character = territory_bonuses.attach_character(db, character)
        resources = combat_resources(character)
        actor = Actor(
            character["id"],
            team,
            (character["x"], character["y"], character["z"]),
            character["hp"],
            resources["ap"],
            resources["mp"],
            resources["initiative"],
            effective_sheet_level(character, character.get("active_build_index", 0)),
            character["account_id"],
            True,
            max_hp=character["max_hp"],
            direction=INITIAL_PLAYER_DIRECTION,
        )
        snapshot = build_player_snapshot(
            character,
            actor,
            wp_current=resources["wp"],
            wp_maximum=resources["wp"],
            running_effects=(),
        )
        snapshot.install(actor)
        actor.native_resource_numeric_observers = {4: ()}
        return actor

    def player_sources(self, fight):
        """Return fresh owner character/deck snapshots for the entire roster."""
        from wakfu_server.spells import default_deck
        from .combat_terminal_metadata import registered_summon_actor_ids

        characters = {}
        decks = {}
        from .combat_companions import registered_companion_ids

        summon_ids = registered_summon_actor_ids(fight) | registered_companion_ids(
            fight
        )
        for actor in fight.actors.values():
            if (
                not actor.controlled
                or actor.id in summon_ids
                or getattr(actor, "pve_withdrawn", False)
            ):
                continue
            character = self.store.character(actor.owner_id, actor.id)
            if character.get("deleted_at") is not None:
                raise ValueError("Combat participant character is unavailable")
            index = character.get("active_build_index", 0)
            builds = character.get("builds", {})
            build = builds.get(index, builds.get(str(index), {}))
            deck_hex = build.get("deck") if isinstance(build, dict) else None
            deck = bytes.fromhex(deck_hex) if deck_hex else default_deck(character)
            characters[actor.id] = character
            decks[actor.id] = deck
        if not characters:
            raise ValueError("Shared fight requires an owned player roster")
        return observe_authority("combat.player_sources", (characters, decks))

    def ready_transition(
        self,
        session,
        fight,
        runtime,
        ready,
        monsters,
        *,
        previous_native_action_id=0,
        fight_start=True,
        area_callbacks=False,
        encounter_initializer=None,
    ):
        """Prepare one shared placement-ready transition for every owner.

        The caller commits the returned Transition through Registry.execute.
        Each participant gets its own current Store snapshot and active-build
        deck; no starter-owned character or deck is reused for another actor.
        """
        from wakfu_server.combat_actor import (
            actor_effects,
            actual_actor_stats,
            actual_monster_actor_stats,
        )
        from wakfu_server.combat_ready import prepare_ready, preview_readiness
        from wakfu_server.combat_server_spell import prepare_server_initialization
        from wakfu_server.performance_profiler import PROFILER

        # Withdrawn placement members remain in the historical checkpoint
        # roster, but cannot participate in native Ready initialization or its
        # initial_order. Filter a detached input, then restore the zero-HP
        # historical actors after the engine's ordinary Ready transition.
        withdrawn = {
            identity: actor
            for identity, actor in fight.actors.items()
            if getattr(actor, "pve_withdrawn", False)
        }
        if withdrawn:
            fight = deepcopy(fight)
            for identity in withdrawn:
                fight.actors.pop(identity)

        def transition(candidate, replacement, packets):
            if withdrawn:
                candidate.actors.update(deepcopy(withdrawn))
            if replacement is None and runtime is not None:
                # Bind existing counters to the private placement preview.
                replacement = copy(runtime)
                replacement.fight = candidate
            return self._transition(candidate, replacement or runtime, packets)

        if fight.phase == "placement" and (
            not ready
            or any(
                actor.controlled
                and actor.owner_id != session.account_id
                and actor.owner_id not in fight.ready_owners
                for actor in fight.actors.values()
            )
        ):
            preview, _ = preview_readiness(
                fight,
                session.account_id,
                ready,
                previous_native_action_id=previous_native_action_id,
            )
            return transition(preview, None, ())

        with PROFILER.span("combat.readiness.owner_sources"):
            characters, decks = self.player_sources(fight)
        actor_order = [
            actor_id
            for actor_id in fight.order
            if actor_id in characters and fight.actors[actor_id].controlled
        ]
        # A valid placement roster always contains its starter. Keep a stable
        # fallback for older FSMs whose order has not been populated yet.
        actor_order.extend(sorted(set(characters) - set(actor_order)))
        if not actor_order:
            raise ValueError("Placement has no initialized player owners")
        first_character = characters[actor_order[0]]
        first_deck = decks[actor_order[0]]

        def initialize(preview, action_id):
            packets = []
            if encounter_initializer is not None:
                preview, encounter_packets = encounter_initializer(
                    preview, action_id, characters, decks
                )
                packets.extend(encounter_packets)
            from wakfu_server.combat_attachment_authority import for_characters

            with PROFILER.span("combat.readiness.attachments"):
                attachments = for_characters(self.store, characters)
            for index, actor_id in enumerate(actor_order):
                actor = preview.actors[actor_id]
                source = characters[actor_id]
                # Deliver the fight-start subscriber once, after every owner
                # has installed its own innate states and passive roots.
                preview, owned_packets = prepare_server_initialization(
                    source,
                    monsters,
                    preview,
                    actor.owner_id,
                    decks[actor_id],
                    action_id=action_id,
                    player_characters=characters,
                    deck_blobs=decks,
                    attachment_authority=attachments,
                    fight_start=bool(fight_start and index == len(actor_order) - 1),
                    before_fight_start=(
                        (lambda initialized: initialized.finalize_initial_turn())
                        if index == len(actor_order) - 1
                        else None
                    ),
                )
                packets.extend(owned_packets)
            if getattr(preview, "rii_element_lesson_contract", None) is not None:
                from wakfu_server.achievements.rii_element_contract import initialize

                initialize(preview, packets, action_id=action_id)
            if getattr(preview, "rii_distance_lesson_contract", None) is not None:
                from wakfu_server.achievements.rii_distance_contract import initialize

                initialize(preview, packets, action_id=action_id)
            if getattr(preview, "rii_area_lesson_contract", None) is not None:
                from wakfu_server.achievements.rii_area_contract import initialize

                initialize(preview, packets, action_id=action_id)
            if getattr(preview, "rii_los_lesson_contract", None) is not None:
                from wakfu_server.achievements.rii_los_encounter import initialize

                initialize(preview, packets, action_id=action_id)
            if getattr(preview, "rii_movement_lesson_contract", None) is not None:
                from wakfu_server.achievements.rii_movement_contract import initialize

                initialize(preview, packets, action_id=action_id)
            if getattr(preview, "rii_states_lesson_contract", None) is not None:
                from wakfu_server.achievements.rii_states_contract import initialize

                initialize(preview, packets, action_id=action_id)
            return preview, tuple(packets)

        def stats_serializer(actor, state=None):
            current = fight if state is None else state
            if actor.id in getattr(current, "native_summon_registrations", {}):
                from .combat_summon_stats import registered_summon_stats

                observe_fact(
                    "ready_stats_serializer.summon_context",
                    dict(
                        actor_id=actor.id,
                        map_id=characters[session.character_id]["map_id"],
                    ),
                )
                stats = registered_summon_stats(
                    actor, current, characters[session.character_id]["map_id"]
                )
                return observe_fact("ready_stats_serializer.summon", stats)
            if str(actor.id) in getattr(current, "native_companion_sources", {}):
                from .combat_companions import fighter_stats

                return fighter_stats(current, actor)
            if actor.controlled:
                source = characters.get(actor.id)
                if source is None:
                    raise ValueError("Controlled combat actor has no owner snapshot")
                wp = (
                    actor.effect_stats.get(4)
                    if isinstance(actor.effect_stats, dict)
                    else None
                )
                maximum = (
                    actor.effect_maxima.get(4)
                    if isinstance(actor.effect_maxima, dict)
                    else None
                )
                if wp is None or maximum is None:
                    raise ValueError("Missing authoritative combat WP snapshot")
                observe_fact("ready_stats_serializer.player_source", source)
                stats = actual_actor_stats(
                    source,
                    actor,
                    fight.id,
                    fight=current,
                    wp_current=wp,
                    wp_maximum=maximum,
                )
                return observe_fact("ready_stats_serializer.player", stats)
            current_monsters = getattr(current, "rift_monsters", monsters)
            monster = current_monsters.get(actor.id)
            if monster is None:
                raise ValueError("Unowned combat actor has no monster snapshot")
            wp = (
                actor.effect_stats.get(4)
                if isinstance(actor.effect_stats, dict)
                else None
            )
            maximum = (
                actor.effect_maxima.get(4)
                if isinstance(actor.effect_maxima, dict)
                else None
            )
            if wp is None or maximum is None:
                raise ValueError("Missing authoritative combat WP snapshot")
            observe_fact("ready_stats_serializer.monster_source", monster)
            stats = actual_monster_actor_stats(
                monster,
                actor,
                fight.id,
                fight=current,
                wp_current=wp,
                wp_maximum=maximum,
            )
            return observe_fact("ready_stats_serializer.monster", stats)

        from .combat_expiration_provider import OwnedExpirationFactory

        expiration_factory = OwnedExpirationFactory(
            characters=characters,
            monsters=monsters,
            decks=decks,
            actor_id=first_character["id"],
            fight_start=fight_start,
            area_callbacks=area_callbacks,
        )

        with PROFILER.span("combat.readiness.native_start"):
            candidate, candidate_runtime, packets = prepare_ready(
                fight,
                session.account_id,
                ready,
                initialize=initialize,
                stats_serializer=stats_serializer,
                runtime_stats_serializer=stats_serializer,
                effects_serializer=actor_effects,
                expiration_runtime_factory=expiration_factory,
                turn_end_provider=expiration_factory.turn_end if fight_start else None,
                turn_start_provider=(
                    expiration_factory.turn_start
                    if fight_start or area_callbacks
                    else None
                ),
                previous_native_action_id=previous_native_action_id,
            )
        if candidate_runtime is not None:
            from .combat_retained_gc_authority import certify_ready_runtime

            certify_ready_runtime(
                self, candidate_runtime, stats_serializer, expiration_factory
            )
        return transition(candidate, candidate_runtime, packets)

    @staticmethod
    def _transition(fight, runtime, packets):
        from wakfu_server.combat_shared import Transition

        return Transition(fight, runtime, tuple(packets))

    def actor_payload(
        self, fight, actor, session, *, character=None, db=None, reconnect=False
    ):
        """Serialize the actor from its live native snapshot, never a capture."""
        from wakfu_server.combat_actor import (
            actor_effects,
            actual_actor_stats,
            actual_monster_actor_stats,
        )
        from wakfu_server.breed_resources import live_wp

        if actor.id in getattr(fight, "native_summon_registrations", {}):
            from wakfu_server.combat_summon_stats import registered_summon_stats

            shared = self.registry.lookup(fight.id)
            stats = registered_summon_stats(actor, fight, shared.map_id)
        elif str(actor.id) in getattr(fight, "native_companion_sources", {}):
            from .combat_companions import fighter_stats

            stats = fighter_stats(fight, actor)
        elif actor.controlled:
            if character is None:
                character = (
                    self.store.character(actor.owner_id, actor.id)
                    if db is None
                    else self.store.character(actor.owner_id, actor.id, db)
                )
            stats = actual_actor_stats(
                character,
                actor,
                fight.id,
                fight=fight,
                wp_current=live_wp(fight, actor.id)[0],
                wp_maximum=live_wp(fight, actor.id)[1],
            )
        else:
            shared = self.registry.lookup(fight.id)
            context = shared.join_context
            monsters = (
                None if not isinstance(context, dict) else context.get("monsters")
            )
            if getattr(fight, "rift_wave_state", None) is not None:
                monsters = getattr(fight, "rift_monsters", None)
            monster = None if monsters is None else monsters.get(actor.id)
            if monster is None:
                raise ValueError("Native monster bootstrap metadata is missing")
            current = live_wp(fight, actor.id)
            stats = actual_monster_actor_stats(
                monster,
                actor,
                fight.id,
                fight=fight,
                wp_current=current[0],
                wp_maximum=current[1],
            )
        import time

        now_milliseconds = time.time_ns() // 1000000
        if fight.phase == "active":
            from wakfu_server.combat_remote_effects import active_actor_effects
            from wakfu_server.consumable_combat_snapshot import online_snapshot_view

            effects = active_actor_effects(
                online_snapshot_view(
                    self.store,
                    fight,
                    actor.id,
                    now_ms=now_milliseconds,
                ),
                actor.id,
                now_milliseconds=now_milliseconds,
                as_records=reconnect,
            )
        else:
            from wakfu_server.combat_remote_effects import initial_npc_actor_effects

            effects = initial_npc_actor_effects(
                fight, actor.id, now_milliseconds=now_milliseconds
            )
        return stats, effects

    @staticmethod
    def placement_bootstrap(fight, shared, session, *, actor_payload=None):
        """Rebuild the exact owned placement bootstrap for a joining peer."""
        context = shared.join_context
        if not isinstance(context, dict):
            raise ValueError("Native placement bootstrap context is missing")
        required = {
            "arena",
            "terrain_effect_id",
            "terrain_instance_id",
            "leaders",
            "duration_ms",
        }
        if required - context.keys():
            raise ValueError("Native placement bootstrap context is incomplete")
        from wakfu_server.combat_bootstrap import placement_messages

        # The bound callback is supplied by the adapter at join time so every
        # actor is serialized from its fresh shared-FSM state.
        serializer = (
            context.get("actor_payload") if actor_payload is None else actor_payload
        )
        if not callable(serializer):
            raise ValueError("Native actor serializer is unavailable")
        payloads = {
            actor.id: serializer(fight, actor, session)
            for actor in fight.actors.values()
        }
        packets = placement_messages(
            fight,
            context["arena"],
            payloads,
            terrain_effect_id=context["terrain_effect_id"],
            terrain_instance_id=context["terrain_instance_id"],
            leaders=context["leaders"],
            kind=fight.native_fight_model,
            duration_ms=context["duration_ms"],
            viewer_id=session.character_id,
        )
        if getattr(fight, "rift_wave_state", None) is not None:
            from .rift_combat_adapter import world_snapshot

            return tuple(world_snapshot(fight)) + tuple(packets)
        return packets

    def join(
        self,
        session,
        body,
        actor,
        *,
        actor_payload=None,
        bootstrap_packets=None,
        expected_fight_id=None,
        native_publication=None,
    ):
        """Persist a same-team placement member before publishing its outbox.

        Registry validation and native packet construction run while the chosen
        cell is reserved under the shared fight lock. The persistence callback
        commits the durable membership before the in-memory roster is exposed.
        """
        from wakfu_server.combat_multiplayer_wire import decode_join

        request = decode_join(body)
        fight_id = self.registry.resolve_join_target(request["target_id"])
        if expected_fight_id is not None and fight_id != expected_fight_id:
            raise ValueError("Join target changed during admission")
        shared = self.registry.lookup(fight_id)
        if request["target_id"] not in shared.fight.actors:
            raise ValueError("Join target disappeared")

        pending = {}

        def prepare(candidate, joined, prior_shared, owner):
            from wakfu_server.combat_heroes import admit_owned_heroes

            context = self.store.connection()
            pending["context"] = context
            db = context.__enter__()
            pending["db"] = db
            db.execute(
                "SELECT id FROM accounts WHERE id=%s FOR UPDATE", (owner.account_id,)
            )
            before_health = db.execute(
                "SELECT id,account_id,hp,max_hp,hp_damage,health_dead FROM characters "
                "WHERE id=%s AND account_id=%s",
                (owner.character_id, owner.account_id),
            ).fetchone()
            join_participant(
                self.store,
                db,
                owner.account_id,
                owner.generation,
                owner.character_id,
                candidate.id,
                target_character_id=request["target_id"],
                team=candidate.actors[request["target_id"]].team,
            )
            metadata = prior_shared.join_context or {}
            admission = admit_owned_heroes(
                db,
                self.store,
                owner,
                candidate,
                frozen_members=metadata.get("frozen_company_members"),
            )
            from wakfu_server.achievements import misty_sanctuary_missions

            pending["sanctuary_packets"] = misty_sanctuary_missions.join(
                db,
                self.store,
                admission["leader"],
                candidate.id,
                (metadata.get("monsters") or {}).values(),
            )
            from wakfu_server.neo_regeneration import align_entry_actor

            joined = admission["fight"].actors[owner.character_id]
            align_entry_actor(joined, before_health, admission["leader"])
            from .combat_instance_publication import refresh_owned_encounter

            refresh_owned_encounter(admission["fight"], publication=native_publication)
            from .combat_companions import admit_owned_companions

            companion_admission = admit_owned_companions(
                db,
                self.store,
                owner,
                admission["fight"],
                owner_character=admission["leader"],
            )
            admission["fight"] = companion_admission["fight"]
            admission["actors"] = (*admission["actors"], *companion_admission["actors"])
            pending["companions"] = companion_admission
            from wakfu_server.health_store import timestamp

            now = timestamp(int(self.store.clock() * 1000))
            db.execute(
                "INSERT INTO character_regeneration "
                "(character_id,initial_hp,started_at,coefficient,last_at) VALUES(%s,%s,%s,0,%s) "
                "ON CONFLICT(character_id) DO UPDATE SET initial_hp=EXCLUDED.initial_hp,"
                "started_at=EXCLUDED.started_at,coefficient=0,last_at=EXCLUDED.last_at",
                (joined.id, joined.hp, now, now),
            )
            pending["admission"] = admission
            return admission["fight"]

        def persist(candidate, joined, prior_shared, owner):
            context = pending.pop("context")
            context.__exit__(None, None, None)

        def appearances(candidate, prior_shared, owner):
            from wakfu_server import health

            sources = pending["admission"]["characters"]
            serializer = (prior_shared.join_context or {}).get("hero_appearance")
            if sources and not callable(serializer):
                raise ValueError("Native hero appearance serializer is unavailable")
            return (
                tuple(serializer(source) for source in sources.values())
                + pending["companions"]["packets"]
                + tuple(
                    (12436, health.packet(actor.id, actor.hp, 0))
                    for actor in (
                        candidate.actors[owner.character_id],
                        *pending["admission"]["actors"],
                    )
                )
            )

        def transaction_actor_payload(candidate, actor, owner):
            return self.actor_payload(candidate, actor, owner, db=pending["db"])

        def owned_bootstrap(candidate, prior_shared, owner):
            serializer = (prior_shared.join_context or {}).get("hero_appearance")
            world_actors = ()
            if callable(serializer):
                world_actors = tuple(
                    serializer(
                        self.store.character(actor.owner_id, actor.id, pending["db"])
                    )
                    for actor in candidate.actors.values()
                    if actor.controlled
                    and str(actor.id)
                    not in getattr(candidate, "native_companion_sources", {})
                    and actor.owner_id is not None
                    and actor.id != owner.character_id
                    and not getattr(actor, "pve_withdrawn", False)
                )
            from .combat_companions import world_spawn

            world_actors += tuple(
                (
                    12608,
                    world_spawn(
                        dict(
                            source,
                            x=candidate.actors[source["id"]].position[0],
                            y=candidate.actors[source["id"]].position[1],
                            z=candidate.actors[source["id"]].position[2],
                        )
                    ),
                )
                for source in getattr(
                    candidate, "native_companion_sources", {}
                ).values()
            )
            from .combat_reconnect_world_actors import ordinary_npc_appearances

            # Claimed groups are absent from exploration snapshots. The native
            # fight constructor resolves existing world identities before it
            # reads fighter stats, so joining owners need the same appearances
            # as a reconnecting owner before receiving their 12847 bootstrap.
            world_actors += ordinary_npc_appearances(candidate, prior_shared)
            from wakfu_server import health

            regeneration = tuple(
                (12436, health.packet(actor.id, actor.hp, 0))
                for actor in (
                    candidate.actors[owner.character_id],
                    *pending["admission"]["actors"],
                )
            )
            if bootstrap_packets is not None:
                placement = bootstrap_packets(candidate, prior_shared, owner)
            else:
                context_payload = (prior_shared.join_context or {}).get("actor_payload")
                placement = self.placement_bootstrap(
                    candidate,
                    prior_shared,
                    owner,
                    actor_payload=(
                        transaction_actor_payload
                        if context_payload == self.actor_payload
                        else None
                    ),
                )
            return (
                world_actors
                + regeneration
                + tuple(pending["sanctuary_packets"])
                + tuple(placement)
            )

        try:
            return self.registry.join(
                session,
                body,
                actor,
                actor_payload=actor_payload or transaction_actor_payload,
                bootstrap_packets=owned_bootstrap,
                prepare_members=prepare,
                member_packets=appearances,
                persist_member=persist,
                expected_fight_id=fight_id,
            )
        except BaseException:
            import sys

            context = pending.pop("context", None)
            if context is not None:
                context.__exit__(*sys.exc_info())
            raise

    def ready(self, session, fight_id, ready, packets):
        return self.registry.ready(fight_id, session, ready, packets)

    def execute(
        self,
        session,
        fight_id,
        actor_id,
        operation,
        *,
        expected_sequence=None,
        require_turn=True,
        incident_request=None,
    ):
        return self.registry.execute(
            fight_id,
            session,
            actor_id,
            operation,
            expected_sequence=expected_sequence,
            require_turn=require_turn,
            incident_request=incident_request,
        )

    def acknowledge(self, session, fight_id, body, release_packets):
        return self.registry.acknowledge(fight_id, session, body, release_packets)

    def recover_timeline(self, session, fight_id, body, *, now_ms):
        """Route coX through the same shared transaction and ordered outboxes."""
        return self.registry.recover_timeline(fight_id, session, body, now_ms=now_ms)

    def expire_current_turn(self, fight_id, session, *, now_ms):
        """Poll a bounded shared deadline job without blocking this socket."""
        return self.registry.poll_expired_turn(fight_id, session, now_ms=now_ms)

    def publish(self, session, fight_id, packets):
        return self.registry.publish(fight_id, session, packets)

    def drain(self, session, fight_id):
        return self.registry.drain(fight_id, session)

    def dispatch_connected(self, fight_id, deliver, *, blocking=True):
        """Push ordered outbox batches to all currently connected owners."""
        return self.registry.dispatch_connected(fight_id, deliver, blocking=blocking)

    def disconnect(self, session):
        return self.registry.disconnect(session)

    def abandon_shared_pve(self, session, character, body, *, groups=None, shared=None):
        """Full no-reward abort, including retained KO owners' own native exits."""
        from .combat_shared_abandon import prepare

        return prepare(
            self.store,
            self.registry,
            session,
            character,
            body,
            groups=groups,
            shared=shared,
        )

    def withdraw_pve(self, session, character, body):
        """Prepare the private13952 continuation and preserve other owners."""
        if body != b"":
            raise ValueError("Invalid native abandon request")
        from .combat_pve_withdraw_store import persist

        from .combat_captured_roster_lifecycle import restore_departing_roster

        teardown = {}

        def owned_teardown(candidate):
            restore_departing_roster(candidate, character)
            teardown["fight"] = candidate

        def persist_owned(original):
            return persist(
                self.store,
                session,
                character,
                original,
                captured_departure_fight=teardown["fight"],
            )

        def placement_ready(shared, fight, runtime):
            remaining = next(
                participant
                for owner, participant in shared.participants.items()
                if owner != session.account_id
                and any(
                    actor.controlled
                    and actor.owner_id == owner
                    and not getattr(actor, "pve_withdrawn", False)
                    for actor in fight.actors.values()
                )
            )
            context = shared.join_context or {}
            return self.ready_transition(
                remaining,
                fight,
                runtime,
                True,
                context.get("monsters", {}),
                previous_native_action_id=runtime.native_action_id,
            )

        return self.registry.withdraw_pve(
            session,
            persist=persist_owned,
            owned_teardown=owned_teardown,
            placement_ready=placement_ready,
        )

    def return_withdrawn_pve(
        self, session, fight_id, character, body, *, wp, pending=None
    ):
        """Validate native12925, acknowledge durably, then release own indexes."""
        from copy import deepcopy
        from . import combat_abandon
        from .combat_pve_withdraw_store import acknowledge

        try:
            shared = self.registry.lookup(fight_id)
        except ValueError:
            shared = None
        if shared is None:
            receipt = pending
        else:
            with shared.lock:
                receipt = shared.withdrawals.get(session.account_id)
        if receipt is None or receipt["session"] != session:
            raise ValueError("No owned PvE withdrawal continuation")
        if getattr(shared, "full_abandon_owner", None) is not None:
            from .combat_pve_withdraw import _clone_runtime

            original = receipt["withdrawal"].private_runtime
            candidate = _clone_runtime(original, deepcopy(original.fight))
        else:
            candidate = deepcopy(receipt["withdrawal"].private_runtime)
        returned = combat_abandon.return_to_world(
            self.store,
            session.account_id,
            session.generation,
            character,
            candidate,
            body,
            wp=wp,
        )
        # Never hold the per-fight lock while acquiring the registry lock.
        if shared is None:
            saved = acknowledge(self.store, session, fight_id)
        else:
            try:
                saved = self.registry.return_withdrawn_pve(
                    fight_id,
                    session,
                    persist=lambda: acknowledge(self.store, session, fight_id),
                )
            except ValueError:
                # The last remaining owner's disconnect can retire the
                # encounter between this socket's validated private ACK and
                # index cleanup. It cannot cancel this durable private exit.
                with self.registry.lock:
                    if fight_id in self.registry.fights:
                        raise
                saved = acknowledge(self.store, session, fight_id)
        # The private abort callback prepared exploration HP before the
        # durable withdrawal ACK. Publish only the committed recovered values.
        if returned["packets"] and saved["hp"] != returned["character"]["hp"]:
            from .combat_lifecycle import outside_progression
            from . import health

            previous = returned["character"]
            old_progression = outside_progression(previous, wp=wp, ap=6, mp=3)
            old_health = (
                12436,
                health.packet(
                    previous["id"],
                    previous["hp"],
                    health.exploration_coefficient(previous["max_hp"], previous["hp"]),
                ),
            )
            progression = outside_progression(saved, wp=wp, ap=6, mp=3)
            current_health = (
                12436,
                health.packet(
                    saved["id"],
                    saved["hp"],
                    health.exploration_coefficient(saved["max_hp"], saved["hp"]),
                ),
            )
            # Format17/FOR_PHOENIX uses the same13046 opcode. Preserve every
            # actor teardown byte and replace only the exact prior main fmt3.
            returned["packets"] = [
                (
                    current_health
                    if packet == old_health
                    else progression if packet == old_progression else packet
                )
                for packet in returned["packets"]
            ]
        if (
            shared is not None
            and getattr(shared, "full_abandon_owner", None) is not None
        ):
            with shared.lock:
                shared.connected.discard(session.account_id)
                shared.outboxes[session.account_id].clear()
                if receipt.get("full_abort_requester", False):
                    shared.runtime.abandon_returned = True
        returned["character"] = saved
        return returned

    def recover_withdrawn_pve(self, session):
        """After selector/disconnection, finish the durable private exit only."""
        from .combat_pve_withdraw_store import recover, recover_pending

        saved = self.registry.recover_withdrawn_pve(
            session,
            persist=lambda fight_id, previous_generation: recover(
                self.store,
                session,
                fight_id,
                previous_generation,
            ),
        )
        return saved if saved is not None else recover_pending(self.store, session)

    def live_reconnect_available(self, session):
        """Distinguish durable live ownership from an aborted stale registry entry."""
        shared = self.lookup_character(session.character_id)
        if shared is None:
            return False
        with shared.lock:
            previous = shared.participants.get(session.account_id)
            if (
                previous is None
                or not self.reconnect_owner_matches(shared, session)
                or session.account_id in shared.returned
                or session.account_id in shared.withdrawals
                or shared.fight.phase not in ("placement", "active")
                or shared.settlement_ready
            ):
                return False
            with self.store.connection() as db:
                row = db.execute(
                    "SELECT f.status,p.session_generation FROM combat_fights f "
                    "JOIN combat_fight_participants p ON p.fight_id=f.id "
                    "WHERE f.id=%s AND p.character_id=%s AND p.account_id=%s",
                    (shared.fight.id, session.character_id, session.account_id),
                ).fetchone()
            if row is None:
                raise ValueError("Live combat has no durable participant authority")
            if row["status"] == "aborted":
                return False
            if row["status"] != shared.fight.phase:
                raise ValueError("Live combat phase differs from durable checkpoint")
            if row["session_generation"] not in (
                previous.generation,
                session.generation,
            ):
                raise ValueError("Live combat durable lease differs from owner")
            return True

    def owned_reconnect_bootstrap(self, fight, shared, session):
        from .combat_reconnect_snapshot import owned_snapshot
        from .combat_reconnect_world_actors import (
            ordinary_npc_appearances,
            ordinary_player_appearances,
            companion_appearances,
        )

        context = shared.join_context or {}
        if not isinstance(context, dict):
            raise ValueError("Reconnect lacks native appearance context")
        serializer = context.get("hero_appearance")
        if not callable(serializer):
            serializer = getattr(self, "player_appearance", None)
        appearances = ordinary_player_appearances(
            fight,
            shared,
            session,
            character_source=getattr(getattr(self, "store", None), "character", None),
            serializer=serializer,
        )
        appearances += companion_appearances(fight)
        from functools import partial

        packets = owned_snapshot(
            fight,
            shared,
            session,
            actor_payload=partial(self.actor_payload, reconnect=True),
        )
        # Placement delegates to placement_bootstrap, which owns its prefix.
        if (
            getattr(fight, "rift_wave_state", None) is not None
            and fight.phase != "placement"
        ):
            from .rift_combat_adapter import world_snapshot

            prefix = appearances + world_snapshot(fight)
        else:
            prefix = appearances + ordinary_npc_appearances(fight, shared)
        from .combat_reconnect_birth_stage import StagedReconnectPackets

        return (
            packets.prefixed(prefix)
            if isinstance(packets, StagedReconnectPackets)
            else prefix + tuple(packets)
        )

    def reconcile_disconnected_pve(self, session, *, groups=None):
        """Heal an orphaned old lease before initializing a reconnect's world HP."""
        from .combat_health import persist_aborted_shared_fight

        def persist(previous, shared):
            if shared.participants.get(session.account_id) != previous:
                raise ValueError("Disconnected PvE owner changed during recovery")
            return persist_aborted_shared_fight(
                self.store,
                shared,
                groups=groups,
                reconnecting_session=session,
            )

        return self.registry.reconcile_disconnected_pve(session, persist)

    def settle_finished(self, session, fight_id, prepare_packets):
        return self.registry.settle_finished(fight_id, session, prepare_packets)

    def mark_returned(self, session, fight_id):
        return self.registry.mark_returned(fight_id, session)

    def takeover_settled(self, session, fight_id):
        """Reattach a current selected owner and replay its private result batch."""
        from wakfu_server.fight_store import takeover_participant

        shared = self.registry.lookup(fight_id)
        previous = shared.participants.get(session.account_id)
        if (
            not shared.settlement_ready
            or previous is None
            or previous.character_id != session.character_id
            or session.account_id in shared.returned
        ):
            raise ValueError("Settled combat participant is unavailable")

        def acknowledged(previous_owner):
            with self.store.connection() as db:
                row = db.execute(
                    "SELECT 1 FROM fight_health_exits e "
                    "JOIN combat_fight_participants p USING(fight_id,character_id) "
                    "JOIN combat_fights f ON f.id=e.fight_id "
                    "JOIN sessions s ON s.account_id=p.account_id AND s.character_id=p.character_id "
                    "WHERE e.fight_id=%s AND e.character_id=%s AND p.account_id=%s "
                    "AND f.status='finished' AND f.fight_kind='duel' "
                    "AND e.reason='return' AND e.return_acknowledged_at IS NOT NULL "
                    "AND p.session_generation IN (%s,s.generation) "
                    "AND s.generation=%s AND s.expires_at>%s",
                    (
                        fight_id,
                        session.character_id,
                        session.account_id,
                        previous_owner.generation,
                        session.generation,
                        self.store.now(),
                    ),
                ).fetchone()
            return row is not None

        if getattr(
            shared, "is_duel", False
        ) and self.registry.recover_acknowledged_duel(fight_id, session, acknowledged):
            return None

        def persist(previous_owner):
            if previous_owner != previous:
                raise ValueError("Combat owner changed during takeover")
            takeover_participant(
                self.store,
                session.account_id,
                session.generation,
                session.character_id,
                fight_id,
                previous_generation=previous_owner.generation,
            )

        return self.registry.takeover(
            fight_id,
            session,
            lambda fight, shared, owner: (),
            persist_takeover=persist,
        )

    def recover_settled_world(
        self, session, character, *, wp, ap=6, mp=3, pending_world_recovery=None
    ):
        """Resolve a terminal PvE reconnect that has already loaded world state."""
        if (
            not isinstance(character, dict)
            or character.get("id") != session.character_id
            or character.get("account_id") != session.account_id
        ):
            raise ValueError("Settled world recovery character does not match lease")

        def persist(previous, shared):
            from .combat_lifecycle import recover_settled_world

            if shared.participants.get(session.account_id) != previous:
                raise ValueError("Settled fight changed during world recovery")
            return recover_settled_world(
                self.store,
                session.account_id,
                session.generation,
                character,
                shared.fight,
                previous_generation=previous.generation,
                wp=wp,
                ap=ap,
                mp=mp,
            )

        shared = self.registry.lookup_character(session.character_id)
        if shared is not None:
            if pending_world_recovery is not None:
                return self.registry.recover_settled_world(
                    session, persist, pending_world_recovery=pending_world_recovery
                )
            return self.registry.recover_settled_world(session, persist)
        if pending_world_recovery is not None:
            raise ValueError("Pending world recovery lost its shared fight")

        # After process restart the in-memory Registry is empty. A terminal
        # snapshot committed with settlement is sufficient to restore this
        # owner directly to the already-loaded world, without fight replay.
        from .fight_store import recoverable_finished_fight

        candidate = recoverable_finished_fight(
            self.store, session.account_id, session.character_id
        )
        if candidate is None:
            return None
        from .combat_lifecycle import recover_settled_world

        return recover_settled_world(
            self.store,
            session.account_id,
            session.generation,
            character,
            None,
            previous_generation=candidate["previous_generation"],
            fight_id=candidate["fight_id"],
            wp=wp,
            ap=ap,
            mp=mp,
        )
