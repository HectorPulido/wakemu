"""Native authority for the exact ordinary PC/NPC creation path.

PC eHd kind0; NPC eHj kind1/master -1. eGj.d(eGH) loads fsp
breed properties. No summon/carrier/Qq relationships exist in these creation
blobs. This provider deliberately accepts neither summons nor wrapped actors.
"""

from wakfu_server import native_catalog as protocol_catalog
import json
from functools import lru_cache
from dataclasses import dataclass, replace
from wakfu_server.paths import DATA_ROOT
from .combat_runtime_adapter import NativeActorAuthority


def ordinary_cell_obstacle(preview, plan, effect, invocation):
    """Source-bound eOV first-slot query for the ordinary native producer."""
    if invocation.cell is None:
        return None
    from .combat_qi_fight import current_registry

    from .combat_pointer_qi_registry import registered_obstacle

    registry = current_registry(preview)
    order = registry.ordered_U(*invocation.cell[:2])
    return bool(order and registered_obstacle(registry, order[0]) is not None)


@dataclass(frozen=True)
class OrdinaryConditionCellQuery:
    """One owned QI read supplying distinct eII-target and eOV-slot facts."""

    obstacle_provider: object
    policies: tuple = ()  # Original factory capabilities, not query results.
    created_by: object = None

    def admitted(self, adapter):
        from .combat_summon import RegisteredSummonAuthority
        from .combat_runtime_adapter import NativeServerRuntimeAdapter

        authority = adapter.actor_authority
        return (
            type(adapter) is NativeServerRuntimeAdapter
            and self.obstacle_provider is ordinary_cell_obstacle
            and adapter.cast.cell_obstacle is self.obstacle_provider
            and (
                type(authority) is OrdinaryActorAuthority
                or (
                    type(authority) is RegisteredSummonAuthority
                    and type(authority.ordinary) is OrdinaryActorAuthority
                )
            )
        )

    def __call__(self, adapter, fight, invocation):
        from .combat_casting_context import resolve_criterion_cell_invocation

        return resolve_criterion_cell_invocation(
            adapter, fight, invocation, return_obstacle=True
        )


def visibility_property_side_effect(preview, affiliation, *, applying):
    """Apply eWt's QI callback to the owning fight after actor validation."""
    los = getattr(preview, "native_los_ignored_affiliations", None)
    walk = getattr(preview, "native_walk_ignored_affiliations", None)
    if not isinstance(los, frozenset) or not isinstance(walk, frozenset):
        raise ValueError("Missing native QI affiliation sets")
    if type(affiliation) is not int or not -128 <= affiliation <= 127:
        raise ValueError("Missing native QK.bcN affiliation")

    def update():
        if applying:
            preview.native_los_ignored_affiliations = los | {affiliation}  # QI.d
        else:
            preview.native_los_ignored_affiliations = los - {affiliation}  # QI.e
            preview.native_walk_ignored_affiliations = walk - {affiliation}  # QI.c

    return update


@lru_cache(maxsize=1)
def native_property_catalog():
    return protocol_catalog.load(DATA_ROOT / "native-actor-properties.json")


@lru_cache(maxsize=1)
def _immutable_property_catalog():
    from .combat_static_catalogs import ImmutableCatalog

    # Asset definitions are immutable services, not owned preview state.
    # Mutable actor/deck sources still follow the ordinary deepcopy boundary.
    return ImmutableCatalog(native_property_catalog())


def ordinary_native_sex(source, player):
    """Fresh ordinary eGj.aXz: actual owned PC sex or aWs NPC byte zero."""
    if type(player) is not bool or not isinstance(source, dict):
        raise ValueError("Missing native ordinary sex creation source")
    if not player:
        return 0
    value = source.get("sex")
    # Store.character returns the PostgreSQL boolean column; native aXz is
    # the corresponding byte. Preserve strict byte validation for fixtures.
    if type(value) is bool:
        return int(value)
    if value is not None and (type(value) is not int or value not in (0, 1)):
        raise ValueError("Invalid owned player sex byte")
    # Legacy pure fixtures without this source remain unknown, never male.
    return value


class OrdinaryActorAuthority:
    def __init__(
        self,
        *,
        characters,
        monsters,
        decks,
        excluded_decks,
        catalog=None,
        deck_caps=None,
        deck_blobs=None,
        npc_spellbook=None,
    ):
        if (
            set(characters) & set(monsters)
            or set(decks) != set(characters)
            or set(excluded_decks) != set(characters)
        ):
            raise ValueError("Exact owned player/NPC and deck sources required")
        self.characters, self.monsters = characters, monsters
        if npc_spellbook is not None and not callable(npc_spellbook):
            raise ValueError("Missing ordinary NPC spellbook provider")
        self.npc_spellbook = npc_spellbook
        self.decks, self.excluded_decks = decks, excluded_decks
        self.catalog = _immutable_property_catalog() if catalog is None else catalog
        self.deck_caps = (
            {identity: None for identity in characters}
            if deck_caps is None
            else dict(deck_caps)
        )
        if set(self.deck_caps) != set(characters):
            raise ValueError("Every owned player requires its native deck cap")
        if deck_blobs is not None and (
            set(deck_blobs) != set(characters)
            or any(not isinstance(blob, bytes) for blob in deck_blobs.values())
        ):
            raise ValueError("Every owned player requires its exact raw fzf deck bytes")
        self.deck_blobs = None if deck_blobs is None else dict(deck_blobs)

    def _monster_sources(self, preview):
        if getattr(preview, "rift_wave_state", None) is None:
            sources = self.monsters
        else:
            sources = getattr(preview, "rift_monsters", None)
            if not isinstance(sources, dict):
                raise ValueError("Missing checkpointed ordinary rift monster sources")
        companions = getattr(preview, "native_companion_sources", {})
        if not isinstance(companions, dict):
            raise ValueError("Malformed admitted native companion sources")
        result = dict(sources)
        for key, source in companions.items():
            if not isinstance(source, dict) or str(source.get("id")) != key:
                raise ValueError("Invalid admitted companion source identity")
            identity = source["id"]
            if identity in result and result[identity] != source:
                raise ValueError("Conflicting companion and NPC source")
            result[identity] = source
        return result

    def _creation_population(self, preview):
        """Validate the common ordinary roster without querying one actor."""
        from .combat_ordinary_events import _ordinary_phase_facts

        facts = (
            _ordinary_phase_facts(preview, authority=self)
            if pure_ordinary_callback(self, self)
            else None
        )
        key = (self, id(preview))
        if facts is not None and key in facts["populations"]:
            return facts["populations"][key]
        withdrawn = {
            identity
            for identity, candidate in preview.actors.items()
            if getattr(candidate, "pve_withdrawn", False)
        }
        monsters = self._monster_sources(preview)
        population = set(preview.actors)
        sources = set(self.characters) | set(monsters)
        missing_sources = population - sources
        if missing_sources and not sources - population:
            from .combat_pve_departure import retired_pve_actor_ids

            # Some providers retain every owned source; others omit actors
            # after an attested withdrawal. Preserve both identity layouts,
            # never treating an arbitrary withdrawal flag as source authority.
            missing_sources -= retired_pve_actor_ids(preview)
        if sources - population or missing_sources:
            raise ValueError(
                "Ordinary authority roster changed: summons/wrapped actors need native registration"
            )
        result = withdrawn, monsters
        if facts is not None:
            facts["populations"][key] = result
        return result

    def _creation_identity(self, preview, actor, *, _population=None):
        """Attest current ordinary constructor identity without dynamic life facts."""
        withdrawn, monsters = (
            self._creation_population(preview) if _population is None else _population
        )
        if preview.actors.get(actor.id) is not actor:
            raise ValueError("Ordinary actor must belong to current preview")
        if actor.id in withdrawn:
            raise ValueError("Withdrawn PvE actor has no active ordinary authority")
        player = actor.id in self.characters
        source = (self.characters if player else monsters)[actor.id]
        from .combat_companions import registered_source

        companion = registered_source(preview, actor, source) is not None
        if source["id"] != actor.id or actor.controlled != (player or companion):
            raise ValueError("Creation actor kind disagrees with owned source")
        profile = (
            self.catalog["player"]
            if player
            else self.catalog["npc"].get(str(source["ref"]))
        )
        if profile is None:
            raise ValueError("Missing native breed properties")
        # Carrying has a separate reciprocal/QI producer; master/controller
        # registrations remain outside this ordinary creation authority.
        if getattr(actor, "native_master_id", None) is not None:
            raise ValueError(
                "Ordinary authority cannot attest changed native relationships"
            )
        return player, source, profile

    def _creation_facts(self, preview, actor, *, _population=None):
        """Fresh full authority retains carry, properties, life and controller checks."""
        player, source, profile = self._creation_identity(
            preview, actor, _population=_population
        )
        from .combat_carrying import carrying_relations

        carrying = carrying_relations(preview, actor)
        properties = frozenset(profile["fight_properties"])
        live = getattr(actor, "native_fight_properties", None)
        if live is not None:
            properties = frozenset(live)
        # eGn.zm copies pW.Uj through eGj.M into eGz.bgW: obstacle byte.
        # fcb affiliation/eGj.bcM remains actor.team and is separate.
        if type(actor.team) is not int or not 0 <= actor.team < 128:
            raise ValueError("Missing native signed-byte fight affiliation")
        from .combat_ordinary_death import owned_fighter_guards

        life = owned_fighter_guards(preview, actor)
        if hasattr(preview, "native_controller_registry"):
            from .combat_controller_registry import current_native_controller

            current_native_controller(preview, actor.id)
        return player, source, carrying, properties, life

    def _recipient_creation_facts(self, preview, actor):
        """Validate one lifecycle recipient without rebuilding the whole roster.

        This is only used by the exact native event-recipient consumer. It
        resolves the recipient's source from the same current source tables as
        _monster_sources, then delegates every actor-specific check to the
        existing _creation_facts implementation.
        """
        if type(self) is not OrdinaryActorAuthority or type(actor.id) is not int:
            return None
        characters = self.characters
        if type(characters) is not dict:
            return None
        if actor.id in characters:
            player_source = characters[actor.id]
            if type(player_source) is not dict:
                return None
            companions = getattr(preview, "native_companion_sources", {})
            if type(companions) is not dict:
                return None
            companion = companions.get(str(actor.id))
            if companion is not None:
                if type(companion) is not dict or str(companion.get("id")) != str(
                    actor.id
                ):
                    raise ValueError("Invalid admitted companion source identity")
                if player_source != companion:
                    raise ValueError("Conflicting companion and NPC source")
            local_monsters = {}
        else:
            if getattr(preview, "rift_wave_state", None) is None:
                monsters = self.monsters
            else:
                monsters = getattr(preview, "rift_monsters", None)
            companions = getattr(preview, "native_companion_sources", {})
            if type(monsters) is not dict or type(companions) is not dict:
                return None
            source = monsters.get(actor.id)
            companion = companions.get(str(actor.id))
            if companion is not None:
                if type(companion) is not dict or str(companion.get("id")) != str(
                    actor.id
                ):
                    raise ValueError("Invalid admitted companion source identity")
                if source is not None and source != companion:
                    raise ValueError("Conflicting companion and NPC source")
                source = companion
            if source is None:
                return None
            if type(source) is not dict:
                return None
            local_monsters = {actor.id: source}
        return self._creation_facts(preview, actor, _population=(set(), local_monsters))

    def summon_count_flags(self, preview, actor, *, _population=None):
        """Project native eGj/dTE only; this grants no spell or item authority.

        GF does not inspect another ordinary fighter's spellbook, cosmetics or
        social components. Custom authority subclasses keep their full query.
        """
        if type(self) is not OrdinaryActorAuthority:
            targeting = self(preview, actor).targeting
            return targeting.get("is_eGj"), targeting.get("dTE")
        from .combat_native_actor_lookup import detached_authority

        construction = detached_authority(preview, actor)
        if construction is not None:
            return construction.targeting.get("is_eGj"), construction.targeting.get(
                "dTE"
            )
        # Original GF tests eGj/dTE before reading another fighter's life,
        # controller or properties. Only the native ordinary producer permits
        # this projection; supplied catalogs keep their full callback contract.
        identity_query = (
            self._creation_identity
            if (
                self.catalog is _immutable_property_catalog()
                and "_creation_facts" not in self.__dict__
                and "_creation_identity" not in self.__dict__
                and getattr(self._creation_facts, "__func__", None)
                is _ORDINARY_CREATION_FACTS
                and getattr(self._creation_identity, "__func__", None)
                is _ORDINARY_CREATION_IDENTITY
            )
            else self._creation_facts
        )
        identity_query(
            preview,
            actor,
            _population=None if _population is None else _population(),
        )
        # These are the same exact biB/bjo/bje constructor facts used below.
        return True, False

    def __call__(self, preview, actor):
        from .combat_native_actor_lookup import detached_authority

        construction = detached_authority(preview, actor)
        if construction is not None:
            return construction
        player, source, carrying, properties, life = self._creation_facts(
            preview, actor
        )
        in_play = life["baF"]
        from .combat_companions import registered_source

        companion = registered_source(preview, actor, source) is not None
        context = dict(
            bcN=actor.native_obstacle_id,
            is_amO=True,
            is_eGj=True,
            is_Qq=False,
            is_eHH=True,
            is_eHG=True,
            bEe=42 not in properties,
            UNTARGETTABLE_BY_OTHER=21 in properties,
            buX=carrying["is_carried"],
            dTE=False,
            # big.dnG/dnH -> eGj.b/c fall back to self with no registered
            # master/controller relation. Changed relations are rejected above.
            dpu_id=actor.id,
            dpr_id=actor.id,
            **life,
        )
        from .combat_spell_grant import granted_spells

        extra_spells = frozenset(granted_spells(preview, actor.id))
        spellbook = source.get("native_spellbook")
        if spellbook is None and not player and self.npc_spellbook is not None:
            spellbook = self.npc_spellbook(preview, actor, source)
            from .combat_spell_level import NativeSpellBook

            if (
                not isinstance(spellbook, NativeSpellBook)
                or spellbook.player_character is not False
            ):
                raise ValueError("Invalid ordinary NPC spellbook authority")
        if spellbook is None and player:
            from wakfu_server.spells import owned_spell_records
            from .combat_spell_level import NativeSpellBook, decoded_spell_levels
            from .combat_native_spell_casting import catalog as casting_catalog

            levels = _phase_base_spell_levels(
                self, preview, owned_spell_records(source), casting_catalog()
            )
            spellbook = NativeSpellBook(
                levels, True, dict(levels), self.deck_caps[actor.id]
            )

        if spellbook is not None:
            from .combat_morph_spellbook import active_morph_book
            from .combat_spell_grant_book import merged_grant_book

            spellbook = active_morph_book(preview, actor.id, spellbook)
            spellbook = merged_grant_book(preview, actor.id, spellbook)

        captured_roster = None
        if player:
            from wakfu_server.characters.captured_roster import (
                OwnedCapturedRoster,
                roster_from_character,
            )

            overlay = getattr(preview, "native_captured_rosters", {}).get(str(actor.id))
            if overlay is not None:
                captured_roster = OwnedCapturedRoster.from_record(
                    overlay, expected_owner_id=actor.id
                )
            elif source.get("captured_roster") is not None:
                captured_roster = roster_from_character(source)

        cosmetic_state = getattr(actor, "native_cosmetic_state", None)
        if cosmetic_state is not None:
            if (
                not isinstance(cosmetic_state, dict)
                or set(cosmetic_state) != {"selected_values", "active_cosmetics"}
                or not isinstance(cosmetic_state["selected_values"], dict)
                or not isinstance(cosmetic_state["active_cosmetics"], dict)
            ):
                raise ValueError("Malformed native cosmetic constructor snapshot")
            selected_cosmetics = dict(cosmetic_state["selected_values"])
            active_cosmetics = dict(cosmetic_state["active_cosmetics"])
        else:
            selected_cosmetics = active_cosmetics = None

        metadata = NativeActorAuthority(
            context,
            player,
            frozenset(self.decks[actor.id]) | extra_spells if player else frozenset(),
            frozenset(self.excluded_decks[actor.id]) if player else frozenset(),
            carrying["is_carried"],
            source["breed"] if player else source["ref"],
            0,
            {},
            True,
            # big.dpr -> dnH -> eGj.c returns self when fdt has no controlled
            # relation. Both ordinary PC/NPC creation have no such registration;
            # changed master/carrier relations are rejected above.
            native_controller_id=actor.id,
            native_in_play=in_play,
            native_controlled_by_ai=getattr(actor, "native_controlled_by_ai", None),
            # Actual serialized source classes: biB/bjo.dpR=false, bje.dpR=true.
            native_ai_control_baseline=False if player else True,
            is_summon=False,
            # Exact source classes: bjo PLAYER_CHARACTER, owned monster NPC;
            # companion/summon routes require their own creation authority.
            is_challenger=player or companion,
            # Fresh ordinary creation has null pGV. Carry registration requires
            # a separate authority; the guard above rejects changed relations.
            is_carrying=carrying["is_carrying"],
            summon_root_id=actor.id,
            # combat_actor POSITION writes this exact signed long into rE.Vp;
            # eGt.zm applies it through eGj.fE, which is read by eKB/arM.
            native_instance_id=(
                _native_world_identity(source)
                if player or "native_world_id" in source
                else _ordinary_npc_world_identity(preview, actor, source)
            ),
            native_real_level=source.get("level") if player else actor.effective_level,
            native_spellbook=spellbook,
            # Ordinary fresh actors have no eHD in their eGZ.pHM; dTC is false.
            native_summoned_from_symbiot=False,
            native_summon_counts_complete=True,
            # Owned client actor is biB, which explicitly implements eHP.
            # Its optional drI component is hydrated separately by Store.character.
            native_is_ehp=player,  # Exact ordinary biB implements eHP; bje does not.
            native_captured_roster=captured_roster,
            # eGj.aWs assigns dpV to asQ: bjo=0, bje=1.
            native_actor_type=0 if player else 5 if companion else 1,
            native_npc_prototype_ref=None if player else source["ref"],
            native_copied_equipment_operand=None if player else 0,
            # eGj constructor initializes ePn=0; ordinary NPC blobs do not
            # replace it. Owned PC sources preserve the real account/selected
            # primary; unavailable player primary remains unknown.
            native_account_id=source.get("account_id") if player or companion else 0,
            native_primary_character_id=(
                source.get("selected_character_id")
                if player
                else source["owner_character_id"]
                if companion
                else 0
            ),
            native_sex=ordinary_native_sex(source, player),
            native_selected_cosmetics=selected_cosmetics,
            native_active_cosmetics=active_cosmetics,
        )
        from dataclasses import replace
        from wakfu_server.characters.owned_social_context import (
            current as social_context,
        )

        if player:
            metadata = replace(
                metadata, native_social_context=social_context(preview, source)
            )
        from .combat_controller_registry import current_controller_authority

        return current_controller_authority(preview, actor, metadata)

    def has_equipment_type(self, preview, actor, references, inventory=False):
        self(preview, actor)
        if actor.id not in self.characters:
            # Ordinary world NPCs have no companion eSt/eSy equipment component;
            # bje.dsn returns null and inherited dqw/drv also return null.
            if actor.id not in self._monster_sources(preview):
                raise ValueError("Missing native equipment component authority")
            return False
        from .combat_equipment_type_condition import character_has_equipment_type

        return character_has_equipment_type(
            self.characters[actor.id], references, inventory
        )

    def has_weapon_type(self, preview, actor, references):
        self(preview, actor)
        if actor.id not in self.characters:
            if actor.id not in self._monster_sources(preview):
                raise ValueError("Missing native weapon component authority")
            return False
        from .combat_equipment_type_condition import character_has_weapon_type

        return character_has_weapon_type(self.characters[actor.id], references)

    def item_quantity(self, preview, actor, references):
        """eKE uses source actor inventory, not the current effect target."""
        self(preview, actor)
        if actor.id not in self.characters:
            return 0  # Ordinary NPC creation has native drK=null.
        from .combat_inventory_date_conditions import complete_owned_item_quantity

        return complete_owned_item_quantity(self.characters[actor.id], references)

    def property_counts(self, preview, actor):
        """eGj.d(eGH): reset each recognized fsp ID, then eHN.c once.

        Only the installed creation profile is a baseline. A live set without
        counters is not enough authority to reconstruct multiplicity.
        """
        self(preview, actor)
        counts = getattr(actor, "native_fight_property_counts", None)
        if counts is not None:
            from .combat_property_stack import property_present

            property_present(counts, 0)  # Complete signed-byte mapping validation.
            return counts
        if getattr(actor, "native_fight_properties", None) is not None:
            raise ValueError("Live native property set lacks counter population")
        row = (
            self.catalog["player"]
            if actor.id in self.characters
            else self.catalog["npc"][
                str(self._monster_sources(preview)[actor.id]["ref"])
            ]
        )
        from .combat_fight_property import property_registry

        return {
            identity: 1
            for identity in row["fight_properties"]
            if identity in property_registry()
        }

    def property_side_effect(self, preview, actor, identity, *, applying):
        self(preview, actor)
        if applying and identity in (10, 37):
            if getattr(preview, "native_timeline_policy", None) != "feq":
                raise ValueError("Missing native feq timeline policy")
            if identity == 10:
                return lambda: None  # SU.bhM -> Tc.bip -> feq.c is a no-op.
            if (
                preview.phase != "active"
                or not preview.order
                or not 0 <= preview.turn_index < len(preview.order)
            ):
                raise ValueError("Missing native current timeline cursor")
            if getattr(preview, "native_summon_registrations", {}):
                raise ValueError(
                    "Combined extra-turn/summon timeline remains unaudited"
                )
            slot = (1 + preview.turn_index) % (len(preview.order) + 1)
            base = (
                list(preview.order)
                if getattr(preview, "native_base_turn_order", None) is None
                else list(preview.native_base_turn_order)
            )

            def insert():
                if slot > preview.turn_index:
                    preview.native_base_turn_order = base
                    preview.order.insert(slot, actor.id)

            return insert
        if identity in (5, 18):
            return visibility_property_side_effect(
                preview, self(preview, actor).targeting["bcN"], applying=applying
            )
        if identity == 25 and applying:
            observers = getattr(actor, "native_resource_numeric_observers", None)
            if not isinstance(observers, dict) or 4 not in observers:
                raise ValueError("Missing native complete WP numeric observer snapshot")
            if observers[4] != ():
                raise ValueError(
                    "Native linked WP observer execution remains unaudited"
                )
            if not self(preview, actor).is_player:
                raise ValueError(
                    "Native NPC WP observer initialization remains unaudited"
                )

            def notify():
                # PA.aZk: UI listeners execute on client from packet447.
                # This diagnostic is not a Qf gameplay event or resource reset.
                preview._event(
                    "resource_observers_notified",
                    actor_id=actor.id,
                    stat_id=4,
                    numeric_observer_count=0,
                    reason="native_eWt_PA_aZk",
                )

            return notify
        raise ValueError("Native property resource-listener branch remains unaudited")

    def condition_projection(self, preview, actor):
        """Read one validated actor and its property sets without retaining state."""
        authority = self(preview, actor)
        from .combat_native_actor_lookup import detached_authority

        if detached_authority(preview, actor) is not None:
            # Keep the detached property getter's stricter source requirement.
            world = self.world_properties(preview, actor)
        else:
            world = self._condition_world_properties(preview, actor)
        return authority, world, self._condition_fight_properties(preview, actor)

    def properties(self, preview, actor):
        self(preview, actor)
        return self._condition_fight_properties(preview, actor)

    def _condition_fight_properties(self, preview, actor):
        live = getattr(actor, "native_fight_properties", None)
        if live is not None:
            return frozenset(live)
        row = (
            self.catalog["player"]
            if actor.id in self.characters
            else self.catalog["npc"][
                str(self._monster_sources(preview)[actor.id]["ref"])
            ]
        )
        return frozenset(row["fight_properties"])

    def world_property_counts(self, preview, actor):
        """Complete PB counters from live mutation or original fresh profile list."""
        from .combat_property_stack import add_property, property_present
        from .combat_native_actor_lookup import detached_authority

        live = getattr(actor, "native_world_property_counts", None)
        if live is not None:
            counts = dict(live)
            for identity in counts:
                property_present(counts, identity)  # Validate signed PB domain.
            return counts
        if (
            detached_authority(preview, actor) is not None
            or getattr(actor, "native_world_properties", None) is not None
        ):
            raise ValueError("Missing complete live native world-property counters")
        self(preview, actor)
        row = (
            self.catalog["player"]
            if actor.id in self.characters
            else self.catalog["npc"][
                str(self._monster_sources(preview)[actor.id]["ref"])
            ]
        )
        counts = {}
        # ExportActorProperties stores actual profile.fsq(), not a presence set.
        for identity in row["world_properties"]:
            add_property(counts, identity)
        return counts

    def world_properties(self, preview, actor):
        from .combat_native_actor_lookup import detached_authority

        if detached_authority(preview, actor) is not None:
            live = getattr(actor, "native_world_properties", None)
            if live is None:
                raise ValueError("Missing detached native world-property source")
            return frozenset(live)
        self(preview, actor)
        return self._condition_world_properties(preview, actor)

    def _condition_world_properties(self, preview, actor):
        live = getattr(actor, "native_world_properties", None)
        if live is not None:
            return frozenset(live)
        row = (
            self.catalog["player"]
            if actor.id in self.characters
            else self.catalog["npc"][
                str(self._monster_sources(preview)[actor.id]["ref"])
            ]
        )
        return frozenset(row["world_properties"])


# Bind source methods once; GF must preserve custom instance/class delegates.
_ORDINARY_CREATION_FACTS = OrdinaryActorAuthority._creation_facts
_ORDINARY_CREATION_IDENTITY = OrdinaryActorAuthority._creation_identity


def native_probability(probability, *, draw_percent, random_fraction=None):
    """eZR.bbH uses UK.pT(100) <= UP.bt(eVn.eg(level)).

    Probability100 always accepts; probability0 always rejects on this path.
    Container eVt.fLN bypass is separate from these numeric values.
    UP.bt stochastically rounds float32 probability, never Python round.
    """
    import math
    from .combat_parameters import _float32

    if type(probability) not in (int, float) or not math.isfinite(probability):
        raise ValueError("Unknown native probability")
    if probability in (0, 100):
        return probability == 100
    draw = draw_percent(100)
    if type(draw) is not int or not 1 <= draw <= 100:
        raise ValueError("Invalid native UK.pT probability draw")
    value = _float32(probability)
    threshold = math.floor(value)
    fraction = value - threshold
    if fraction:
        if not callable(random_fraction):
            raise ValueError("Native fractional probability requires UP.bt RNG")
        random = random_fraction()
        if type(random) not in (int, float) or not 0 <= random < 1:
            raise ValueError("Invalid native stochastic probability draw")
        threshold += random < fraction
    return draw <= threshold


def native_block(effect, target, *, draw_integer):
    """eXt.fOI/fOH: positive BLOCK87 and UK.pT(100) <= current.

    Flag2 disables block. UK.pT draws integer1..100 inclusive; unlike a
    Python percentage comparison the native boundary is inclusive.
    """
    flags = effect["native_effect_flags"]
    if 2 in flags:
        return False
    value = target.effect_stats.get(87)
    if type(value) is not int:
        raise ValueError("Missing native BLOCK87 snapshot")
    if value <= 0:
        return False
    draw = draw_integer(100)
    if type(draw) is not int or not 1 <= draw <= 100:
        raise ValueError("Invalid native UK.pT draw")
    return draw <= value


def native_facing(source, target):
    """Sl.o: native float32 normalization and FRONT/BACK/SIDE thresholds.

    Target owns the locator; source supplies the other PV coordinates.
    Sl ignores z after its sameXYZ check. Direction must be authoritative.
    """
    import math
    from .combat_parameters import _float32 as f
    from .combat_effect_area_targets import NativeAreaTarget

    if isinstance(target, NativeAreaTarget):
        # Qq.baB returns null: eXt.fOF has no Sl.o/back event for this PV.
        return "FRONT"

    direction = getattr(target, "direction", None)
    vectors = ((1, -1), (1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1))
    if type(direction) is not int or not 0 <= direction < 8:
        raise ValueError("Missing authoritative native actor direction")
    if source.position == target.position:
        return "FRONT"
    # Java subtracts signed ints before converting to float, and normalizes
    # by multiplying with a float32 reciprocal (not two direct divisions).
    dx = f(
        ((target.position[0] - source.position[0] + (1 << 31)) % (1 << 32)) - (1 << 31)
    )
    dy = f(
        ((target.position[1] - source.position[1] + (1 << 31)) % (1 << 32)) - (1 << 31)
    )
    length = f(math.sqrt(f(f(dx * dx) + f(dy * dy))))
    if length != 0:
        reciprocal = f(1 / length)
        dx, dy = f(reciprocal * dx), f(reciprocal * dy)
    vx, vy = vectors[direction]
    dot = f(f(dx * vx) + f(dy * vy))
    return "FRONT" if dot <= -0.7 else "BACK" if dot >= 0.72 else "SIDE"


def native_facing_front(source, target):
    return native_facing(source, target) == "FRONT"


def native_damage_target(preview, identity):
    """Resolve eXt's actual registered or currently constructing PV."""
    from .combat_native_actor_lookup import native_actor

    actor = native_actor(preview, identity)
    if actor is not None:
        return actor
    row = getattr(preview, "native_effect_areas", {}).get(identity)
    if not isinstance(row, dict):
        return None
    from .combat_effect_area_targets import area_target

    return area_target(preview, identity)


def ordinary_cast_authority(*, actors, timing, rng, critical):
    """Immediate spell-container11 authority for the owned ordinary PVE path.

    ``critical`` is the already authoritative cast branch, not a per-target
    random draw. Client exposes FEROCITY9 as CRITICAL_CHANCE but the server
    roll consumer is absent from the client JAR; no roll is invented here.
    ``timing`` is NativeEffectTimingProvider bound to the same native timeline.
    ``rng`` owns randint(1,100)/random, and must be transaction-private.
    """
    from .combat_runtime_adapter import NativeCastAuthority
    from .combat_effect_resolver import EffectResolutionContext
    from .combat_damage_handler import DamageExecutionContext
    from .combat_healing_handler import HealingExecutionContext

    if type(critical) is not bool:
        raise ValueError("Missing authoritative cast critical branch")
    if not callable(getattr(rng, "randint", None)) or not callable(
        getattr(rng, "random", None)
    ):
        raise ValueError("Missing transaction-owned native RNG")

    def draw(n):
        return rng.randint(1, n)

    def damage(p, plan, e, i):
        from .combat_native_actor_lookup import native_actor

        from .combat_damage_source import native_damage_source, plain_area_source

        source = native_damage_source(p, i.caster_id)
        if not plain_area_source(source):
            from .combat_retained_departure_source import retained_departure_source

            if retained_departure_source(p, source, i) is None:
                actors(p, source)
        target = native_damage_target(p, i.target_id)
        if target is None:
            raise ValueError("Native damage requires an actor or typed fbd PV target")
        if native_actor(p, i.target_id) is target:
            actors(p, target)
        location = native_facing(source, target)
        return DamageExecutionContext(
            critical,
            location == "FRONT",
            None,  # eXt.fOC samples block after native arithmetic.
            True,
            ordinary_container_type(p, plan, i),
            False,
            location,
        )

    def healing(p, plan, e, i):
        from .combat_native_actor_lookup import native_actor

        target = native_actor(p, i.target_id)
        authority = actors(p, target)
        properties = actors.properties(p, target)
        # eGj.PO: actor_kind0/5; NPC1 without eHQ.pUr does not accumulate
        # heal resistance. Ordinary PVE fcb mode is the registration contract.
        return HealingExecutionContext(
            critical,
            True,
            20 in properties,
            33 in e["native_effect_flags"],
            0,
            0,
            authority.native_actor_type in (0, 5)
            or 122 in actors.world_properties(p, target),
            target.effect_minima[32],
            target.effect_maxima[32],
            True,
            target_ko=authority.targeting["baK"],
        )

    def stat(p, plan, e, i):
        # Timing provider audits retention/clocks and source eligibility. An
        # ordinary NPC immune to MP loss cannot be falsely attested executable.
        from dataclasses import replace

        context = timing.stat(p, plan, e, i)
        from .combat_native_actor_lookup import native_actor

        target = native_actor(p, i.target_id)
        from .combat_static_catalogs import characteristic_registry

        registry = characteristic_registry()["effects"]
        row = registry.get(str(e["effect_class"]))
        if (
            row
            and row["runner"] == "eWR"
            and row.get("fixed_stat_id") == 3
            and target is not None
            and 4 in actors.properties(p, target)
        ):
            return replace(context, executable=False)
        return context

    obstacle = ordinary_cell_obstacle

    def group_cells(p, plan, e, i):
        from .combat_group_cells import group_cells as native_group_cells

        if e["effect_class"] == 349:
            from .combat_cell_group import native_cell_group_population
            from .combat_definitions import effect_profile

            return native_cell_group_population(p, e, effect_profile(e, i.level), i)

        center = i.cell
        if e["effect_class"] == 352:
            from .combat_definitions import effect_profile
            from .combat_symmetry_group import symmetry_center

            caster = p.actors.get(i.caster_id)
            center = symmetry_center(
                p,
                effect_profile(e, i.level)["parameters"],
                None if caster is None else caster.position,
                i.cell,
            )
            if center is None:
                return ()
        return native_group_cells(p, e, center, caster_id=i.caster_id)

    def resolution(p, plan, e, i):
        from .combat_delivery_owners import native_owner_flags

        actor_mode, cell_mode = native_owner_flags(e)
        selection = "cell" if cell_mode and not actor_mode else "actors"
        # A fresh Qe.a performs neither path for bbA=false/bbB=false.
        # Native state children are already bound by eVE/Qe.d, and native
        # subscriptions retain that binding before calculation is deferred.
        eligible = actor_mode or cell_mode or i.state_uid is not None
        variant_mode = "CRITICALS_ONLY" if critical else "EFFECTS_ONLY"
        if i.state_uid is not None:
            from .combat_state_variants import state_child_variant_mode
            from .combat_state_critical_source import causing_state_critical

            variant_mode = state_child_variant_mode(
                p,
                i.state_uid,
                effect_reference=i.reference,
                effect_definitions=timing.catalog["effects"],
                causing_critical=causing_state_critical(i, current_critical=critical),
            )
        elif i.native_replayed_spell_variant is not None:
            if i.native_replayed_spell_variant not in (0, 1):
                raise ValueError("Unknown retained spell listener variant")
            variant_mode = (
                "CRITICALS_ONLY" if i.native_replayed_spell_variant else "EFFECTS_ONLY"
            )
        elif critical:
            from .combat_neutral_faw_hp import REMOVAL_SCHEMA

            container = i.native_retained_container or {}
            retired = getattr(p, "native_retired_area_managers", {}).get(i.caster_id)
            if (
                retired is not None
                and retired.get("removing") is True
                and retired.get("native_qq_bhi") is True
                and container.get("present") is True
                and container.get("type") == 3
                and container.get("native_kind") == "effect_area"
                and container.get("id") == i.caster_id
                and any(
                    source.get("uid") == i.caster_id
                    and source.get("neutral_faw_constructor", {}).get("schema")
                    == REMOVAL_SCHEMA
                    for source in getattr(
                        p, "native_environment_glyph_constructors", ()
                    )
                )
            ):
                # The retired area's own root does not belong to the spell's
                # critical effect list, even when critical damage retired it.
                variant_mode = "EFFECTS_ONLY"
        return EffectResolutionContext(
            variant_mode,
            "immediate",
            selection,
            eligible,
        )

    def cell_eligible(p, plan, e, i):
        from .combat_delivery_owners import native_owner_flags

        actor_mode, cell_mode = native_owner_flags(e)
        # Native Qe.a supplies the cell once before any actor target selection.
        # Runner-specific geometry and effect criteria remain their own guards.
        return cell_mode and not actor_mode

    def damage_block(p, plan, effect, invocation):
        from .combat_native_actor_lookup import native_actor

        target = native_damage_target(p, invocation.target_id)
        if target is None:
            raise ValueError("Missing native eXt block target")
        if native_actor(p, invocation.target_id) is target:
            return native_block(effect, target, draw_integer=draw)
        from .combat_effect_area import native_effect_areas
        from .combat_wall_area import wall_damage_snapshot

        row = p.native_effect_areas[invocation.target_id]
        definition = native_effect_areas().get(str(row.get("reference")))
        if row.get("native_area_contract") == "faW":
            from .combat_fake_fighter_resources import fake_fighter_damage_snapshot

            snapshot = fake_fighter_damage_snapshot(row, definition)
        else:
            snapshot = wall_damage_snapshot(row, definition)
        # Consult the actual concrete PA population. fbd.rMK and HP-only
        # faW have no BLOCK; PV.b(shG) returns null without a random roll.
        if 87 not in snapshot["stats"]:
            return False
        from types import SimpleNamespace

        return native_block(
            effect,
            SimpleNamespace(effect_stats=snapshot["stats"]),
            draw_integer=draw,
        )

    cast = NativeCastAuthority(
        resolution,
        cell_eligible,
        group_cells,
        damage,
        healing,
        stat,
        timing.state,
        obstacle,
        lambda p, plan, probability, i: native_probability(
            probability, draw_percent=draw, random_fraction=rng.random
        ),
        lambda p, plan: rng.random(),
        random_number=lambda p, plan, limit, exclusions: native_random_number(
            limit, exclusions, draw_index=lambda size: rng.randint(0, size - 1)
        ),
        damage_block=damage_block,
        condition_cell_query=OrdinaryConditionCellQuery(obstacle),
    )
    return replace(
        cast,
        condition_cell_query=OrdinaryConditionCellQuery(
            obstacle,
            tuple(
                (name, value)
                for name, value in vars(cast).items()
                if name != "condition_cell_query"
            ),
            ordinary_cast_authority,
        ),
    )


def ordinary_container_type(preview, plan, invocation):
    """eZR's actual eVo owner container, independent of the caster turn."""
    if invocation.state_uid is not None:
        from .combat_native_container import resolve_state_container

        resolve_state_container(preview, invocation.state_uid)
        return 1
    explicit = plan.get("native_retained_container")
    if explicit is not None:
        if explicit.get("present") is False:
            return None
        kind = explicit.get("type", explicit.get("container_type"))
        if explicit.get("present") is not True or type(kind) is not int:
            raise ValueError("Native damage container declaration is unknown")
        return kind
    if type(plan.get("spell_id")) is int:
        return 11
    raise ValueError("Native damage requires its actual owner container")


def native_random_number(limit, exclusions=(), *, draw_index):
    """eLb: uniform index over ascending [0,limit) after exclusion filtering."""
    if type(limit) is not int or not -(1 << 63) <= limit < (1 << 63):
        raise ValueError("Limit not an integer")
    if not isinstance(exclusions, (tuple, list)) or any(
        type(v) is not int or not -(1 << 63) <= v < (1 << 63) for v in exclusions
    ):
        raise ValueError("Invalid native random exclusion list")
    if limit < 0:
        raise ValueError("Invalid native closed-open random range")
    removed = sorted({v for v in exclusions if 0 <= v < limit})
    size = limit - len(removed)
    if not size:
        raise ValueError("No number to roll")
    index = draw_index(size)
    if type(index) is not int or not 0 <= index < size:
        raise ValueError("Invalid authoritative native random index")
    # Same ascending candidate order without materializing up to Long.MAX_VALUE.
    value = index
    for excluded in removed:
        if excluded > value:
            break
        value += 1
    return value


def _native_world_identity(source):
    from wakfu_server.guild_haven_world import world_identity

    return world_identity(source)


def _ordinary_npc_world_identity(fight, actor, source):
    from .combat_haven_world_context import position_identity

    return position_identity(
        source,
        context=getattr(fight, "native_haven_world_combat_context", None),
        world_actor=actor,
        fight=fight,
    )


# Capture known read-only implementations, not arbitrary similarly named hooks.
_PURE_ORDINARY_CALLBACKS = tuple(
    OrdinaryActorAuthority.__dict__[name]
    for name in (
        "__call__",
        "_condition_world_properties",
        "_condition_fight_properties",
        "world_property_counts",
        "property_counts",
        "has_equipment_type",
        "has_weapon_type",
        "item_quantity",
        "summon_count_flags",
    )
)
_PURE_POPULATION_METHODS = {
    name: OrdinaryActorAuthority.__dict__[name]
    for name in (
        "__call__",
        "_creation_population",
        "_creation_identity",
        "_creation_facts",
        "_monster_sources",
    )
}


def pure_ordinary_callback(authority, callback):
    if type(authority) is not OrdinaryActorAuthority:
        return False
    if any(
        name in vars(authority)
        or OrdinaryActorAuthority.__dict__.get(name) is not implementation
        for name, implementation in _PURE_POPULATION_METHODS.items()
    ):
        return False
    if callback is authority:
        callback = authority.__call__
    return (
        getattr(callback, "__self__", None) is authority
        and getattr(callback, "__func__", None) in _PURE_ORDINARY_CALLBACKS
    )


from .combat_spell_level import decoded_spell_levels as _BASE_LEVEL_DECODER


def _phase_base_spell_levels(authority, preview, records, definitions):
    """Reuse immutable definition decoding only inside a certified read pass."""
    from . import combat_spell_level
    from .combat_ordinary_events import _ordinary_phase_facts
    from .combat_published_catalogs import static_catalog_descriptor

    decoder = combat_spell_level.decoded_spell_levels
    if (
        decoder is not _BASE_LEVEL_DECODER
        or not pure_ordinary_callback(authority, authority)
        or static_catalog_descriptor(definitions) is None
        or type(records) is not tuple
        or any(
            type(row) is not tuple
            or len(row) != 3
            or any(type(value) is not int for value in row)
            for row in records
        )
    ):
        return decoder(records, definitions)
    facts = _ordinary_phase_facts(preview, authority=authority)
    if facts is None:
        return decoder(records, definitions)
    cache = facts.setdefault("base_spell_levels", {})
    key = (id(definitions), records)
    saved = cache.get(key)
    if saved is None or saved[0] is not definitions:
        levels = decoder(records, definitions)
        cache[key] = (definitions, tuple(levels.items()))
        return levels
    # NativeSpellBook carries dictionaries. Never let a returned book mutate
    # the operation-local decoded definitions shared by the next recipient.
    return dict(saved[1])
