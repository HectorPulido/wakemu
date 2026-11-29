-- Original eVn.fKX/aZF export for level-one Ogrest Hourglass grant 6165.
INSERT INTO native_casting_root_supplements
 (catalog_revision,root_id,source_spell_references,source_jar_sha256,export_sha256,exporter_sha256,metadata)
VALUES
 ('42c92df22787c4dab5af8641708df41f6f7ef5c93a713541ce047776b87492d4',235524,ARRAY[6165],
  'e3eb8b9b6a1fa0d42d2f06f0af3e841ed783b2998f5c81d3cd8312294106d3cd',
  'ecefd353cad6db36dab277e4081312716a8988d37ac6c38d6905f448df5585f5',
  '2fcb3e699b9ba8efb29de4aab519f83550f6b5fe842d4b4f16bb9a088f75f448',
  '{"native_casting_collision_area":null,"native_selector_present":true,"native_target_selector":{"class":"fcE","mask":1266637395197957}}')
ON CONFLICT(catalog_revision,root_id) DO NOTHING;
