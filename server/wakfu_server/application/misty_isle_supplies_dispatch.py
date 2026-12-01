"""Route Misty Isle supply commands through the normal player session."""

from psycopg import Error as DatabaseError
from psycopg_pool import PoolTimeout

from wakfu_server import misty_isle_supplies
from wakfu_server.ecology_feedback import information
from wakfu_server.position_buffer import PositionOwnerBusy


def handle(app, text):
    state, runtime = app.state, app.runtime
    try:
        with runtime.POSITIONS.account_barrier(state.account_id):
            runtime.flush_positions(
                account_id=state.account_id,
                generation=state.generation,
                character_id=state.character["id"],
            )
            receiver = misty_isle_supplies
            if text.lower().split()[:2] == ["!supplies", "astrub"]:
                from wakfu_server.objectives import local_supply_orders

                if app.environment_actor_is_hero():
                    raise ValueError(
                        "Use the supply station as the selected character."
                    )
                receiver = local_supply_orders
            elif text.lower().split()[:2] == ["!supplies", "desolation"]:
                from wakfu_server import misty_isle_desolation

                receiver = misty_isle_desolation
            elif text.lower().split()[:2] == ["!supplies", "expedition"]:
                from wakfu_server import misty_isle_archive_campaign

                receiver = misty_isle_archive_campaign
            elif text.lower().split()[:2] == ["!supplies", "cavern"]:
                from wakfu_server import misty_isle_canyon_wakfu

                receiver = misty_isle_canyon_wakfu
            elif text.lower().split()[:3] == ["!supplies", "savanna", "research"]:
                from wakfu_server import misty_isle_savanna_research

                receiver = misty_isle_savanna_research
            elif text.lower().split()[:2] == ["!supplies", "savanna"]:
                from wakfu_server import misty_isle_savanna

                receiver = misty_isle_savanna
            elif text.lower().split()[:2] == ["!supplies", "archive"]:
                from wakfu_server import misty_isle_archive_audit

                if app.environment_actor_is_hero():
                    raise ValueError("The archive requires the expedition leader.")
                receiver = misty_isle_archive_audit
            elif text.lower().split()[:2] == ["!supplies", "swamp"]:
                from wakfu_server import misty_isle_swamp_finale

                receiver = misty_isle_swamp_finale
            elif text.lower().split()[:2] == ["!supplies", "resonance"]:
                from wakfu_server import misty_isle_resonance_report

                receiver = misty_isle_resonance_report
            elif text.lower().split()[:2] == ["!supplies", "crimson"]:
                from wakfu_server import crimson_cave

                if app.environment_actor_is_hero():
                    raise ValueError(
                        "The cave mechanism requires the expedition leader."
                    )
                receiver = crimson_cave
            elif text.lower().split()[:2] == ["!supplies", "secret"]:
                from wakfu_server import misty_isle_secret

                receiver = misty_isle_secret
            elif text.lower().split() == ["!supplies", "ebony", "survey"]:
                from wakfu_server import misty_isle_ebony

                receiver = misty_isle_ebony
            elif text.lower().split()[:2] == ["!supplies", "portrait"]:
                from wakfu_server import crimson_portrait

                if app.environment_actor_is_hero():
                    raise ValueError(
                        "Miranda needs to speak with the expedition leader."
                    )
                receiver = crimson_portrait
            elif state.character["map_id"] == 1436:
                from wakfu_server import misty_isle_egg_cavern

                receiver = misty_isle_egg_cavern
            elif state.character["map_id"] == 1431:
                from wakfu_server import misty_isle_swamp_hut

                receiver = misty_isle_swamp_hut
            elif state.character["map_id"] in (1401, 1421):
                from wakfu_server import misty_isle_canyon

                receiver = misty_isle_canyon
            result = receiver.receive(
                runtime.STORE,
                state.account_id,
                state.generation,
                {**state.character, **state.position},
                text,
                loaded=state.loaded,
                blocked=app.environment_blocked()
                or state.environment_ticket is not None,
            )
            packets, messages, *travel = result
            if travel:
                ((saved, direction),) = travel
                app.publish_public_transport(
                    {"direction": direction},
                    saved,
                    generic_route=True,
                    before_bootstrap=lambda: app.publish_settled_quest_packets(packets),
                )
            else:
                app.publish_settled_quest_packets(packets)
    except (DatabaseError, PoolTimeout, PositionOwnerBusy):
        messages = ["The supplies desk is temporarily unavailable."]
    except ValueError as error:
        messages = [str(error)]
    for message in messages:
        runtime.send(state.connection, state.service, *information(message))
