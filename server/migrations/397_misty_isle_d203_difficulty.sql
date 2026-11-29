-- Installed aKU table 119: D203 has aWb=231, cng=1, cnh=true, cni=false,
-- and the existing type-1 normal/competitive Stasis bonus profile.
-- eQS.dK falls back to eEL.PLAYER_LEVEL_CAP (245) above 230; migration
-- 396 already permits that cap in dungeon_difficulty_selections.
DO $$
DECLARE
    catalog jsonb;
    native_profile text := 'stasis.dungeon.tooltip.bonus.type.1.rarity.2.3.4.5.7';
    native_definition jsonb := jsonb_build_object(
        'native_level', 231,
        'minimum_stasis', 1,
        'difficulty_available', true,
        'forced_competitive', false,
        'profile_key', native_profile
    );
BEGIN
    SELECT value INTO STRICT catalog
        FROM settings WHERE name = 'dungeon_difficulty_catalog' FOR UPDATE;
    IF catalog->>'schema_version' IS DISTINCT FROM '1'
        OR jsonb_typeof(catalog->'definitions') IS DISTINCT FROM 'object'
        OR jsonb_typeof(catalog->'profiles'->native_profile) IS DISTINCT FROM 'object' THEN
        RAISE EXCEPTION 'Missing verified native D203 Stasis profile';
    END IF;
    IF catalog->'definitions' ? '203'
        AND catalog->'definitions'->'203' IS DISTINCT FROM native_definition THEN
        RAISE EXCEPTION 'Conflicting native difficulty definition for D203';
    END IF;
    IF catalog->'definitions'->'203' IS DISTINCT FROM native_definition THEN
        UPDATE settings
        SET value = jsonb_set(catalog, ARRAY['definitions', '203'], native_definition)
        WHERE name = 'dungeon_difficulty_catalog';
    END IF;
END $$;
