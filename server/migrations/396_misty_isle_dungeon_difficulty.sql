-- Installed aKU table 119: D197-D201 each have aWb=231, cng=1,
-- cnh=true, cni=false and the same existing normal Stasis bonus profile.
-- Installed eQS.dK falls back to eEL.PLAYER_LEVEL_CAP (245) above 230.
ALTER TABLE dungeon_difficulty_selections
    DROP CONSTRAINT dungeon_difficulty_selections_competitive_max_level_check,
    ADD CONSTRAINT dungeon_difficulty_selections_competitive_max_level_check
        CHECK (competitive_max_level BETWEEN 0 AND 245);

DO $$
DECLARE
    catalog jsonb;
    native_profile text := 'stasis.dungeon.tooltip.bonus.type.2.rarity.2.3.4.5.7';
    native_definition jsonb := jsonb_build_object(
        'native_level', 231,
        'minimum_stasis', 1,
        'difficulty_available', true,
        'forced_competitive', false,
        'profile_key', native_profile
    );
    dungeon_id text;
BEGIN
    SELECT value INTO STRICT catalog
        FROM settings WHERE name = 'dungeon_difficulty_catalog' FOR UPDATE;
    IF catalog->>'schema_version' IS DISTINCT FROM '1'
        OR jsonb_typeof(catalog->'definitions') IS DISTINCT FROM 'object'
        OR jsonb_typeof(catalog->'profiles'->native_profile) IS DISTINCT FROM 'object' THEN
        RAISE EXCEPTION 'Missing verified Misty Isle Stasis profile';
    END IF;

    FOREACH dungeon_id IN ARRAY ARRAY['197', '198', '199', '200', '201'] LOOP
        IF catalog->'definitions' ? dungeon_id
            AND catalog->'definitions'->dungeon_id IS DISTINCT FROM native_definition THEN
            RAISE EXCEPTION 'Conflicting native difficulty definition for dungeon %', dungeon_id;
        END IF;
        catalog := jsonb_set(catalog, ARRAY['definitions', dungeon_id], native_definition);
    END LOOP;

    UPDATE settings SET value = catalog WHERE name = 'dungeon_difficulty_catalog';
END $$;
