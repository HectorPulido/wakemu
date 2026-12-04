"""Character creation for an authenticated world connection."""
from protocol_codec import decode_body


def select_created(store, account_id, generation, character_id):
    """Prepare creation's automatic selection for the same world join as login."""
    from wakfu_server import heroes

    character = store.select_character(
        account_id, generation, character_id, just_created=True
    )
    heroes.select_main(store, account_id, generation, character_id)
    return character


def create(store, account_id, generation, body):
    if not store.current_session(account_id, generation):
        raise ValueError("Authentication required")
    request = decode_body("out", 22296, body)
    if request["character_id"] != -1:
        from wakfu_server.character_recustomization import complete

        try:
            return 0, complete(store, account_id, generation, request)
        except ValueError:
            return 101, None
    try:
        character = store.create_character(
            account_id,
            request["character_name"],
            breed=request["breed_id"],
            appearance=request["appearance"],
            selection_generation=generation,
            tutorial=request["creation_flag"],
        )
    except ValueError as error:
        status = {
            "Ese nombre ya existe o la cuenta es inválida.": 102,
            "Nombre: 3–24 letras, espacios o guiones.": 103,
            "Máximo cinco personajes por cuenta.": 104,
        }.get(str(error), 101)
        if str(error).startswith("Máximo ") and str(error).endswith(
            " personajes por cuenta."
        ):
            status = 104
        return status, None
    return 0, character
