-- Original eVn.fKX/aZF export for level-one Ogrest Ocarina grant 6161.
-- The supplement reader requires this revision or unchanged native casting
-- and granted-spell documents, and only admits the declared spell reference.
INSERT INTO native_casting_root_supplements
 (catalog_revision,root_id,source_spell_references,source_jar_sha256,export_sha256,exporter_sha256,metadata)
VALUES
 ('42c92df22787c4dab5af8641708df41f6f7ef5c93a713541ce047776b87492d4',235504,ARRAY[6161],
  'e3eb8b9b6a1fa0d42d2f06f0af3e841ed783b2998f5c81d3cd8312294106d3cd',
  '6660a5a7a3a2e90f20a48c6bc73aab27fa1522aa88237dd02f044b6c4f111008',
  '2fcb3e699b9ba8efb29de4aab519f83550f6b5fe842d4b4f16bb9a088f75f448',
  '{"native_casting_collision_area":null,"native_selector_present":true,"native_target_selector":{"class":"fcE","mask":1266637395197957}}')
ON CONFLICT(catalog_revision,root_id) DO NOTHING;
