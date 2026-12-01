-- Original fKX/aZF casting roots for Magmog’s temporary cooling spell.
INSERT INTO native_casting_root_supplements
 (catalog_revision,root_id,source_spell_references,source_jar_sha256,export_sha256,exporter_sha256,metadata)
SELECT
 '42c92df22787c4dab5af8641708df41f6f7ef5c93a713541ce047776b87492d4',
 root_id,
 ARRAY[7522],
 'e3eb8b9b6a1fa0d42d2f06f0af3e841ed783b2998f5c81d3cd8312294106d3cd',
 'f46b6b7b825a01d26e87c4c808b031f6798b1c66ab59876cea93cc0e2c163a3e',
 '2fcb3e699b9ba8efb29de4aab519f83550f6b5fe842d4b4f16bb9a088f75f448',
 jsonb_build_object(
   'native_casting_collision_area', NULL,
   'native_selector_present', true,
   'native_target_selector', jsonb_build_object('class', 'fcE', 'mask', mask)
 )
FROM (VALUES
 (333294,2251799813685313::bigint),
 (333299,1::bigint)
) AS original_roots(root_id,mask)
ON CONFLICT(catalog_revision,root_id) DO NOTHING;
