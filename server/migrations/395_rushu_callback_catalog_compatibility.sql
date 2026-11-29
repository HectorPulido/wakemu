-- Rushu's 17 original callback paths were revalidated against the newer source.
-- The native constructor, effect nodes, closure digests and AI rules are unchanged.
-- Store an additional exact release binding so either catalog can activate before
-- or after a schema bootstrap without rewriting the original declaration.
CREATE TABLE rushu_callback_catalog_bindings (
    policy TEXT NOT NULL,
    spell_reference INTEGER NOT NULL,
    declaration_revision TEXT NOT NULL CHECK (declaration_revision ~ '^[0-9a-f]{64}$'),
    catalog_revision TEXT NOT NULL CHECK (catalog_revision ~ '^[0-9a-f]{64}$'),
    source_closure_sha256 TEXT NOT NULL CHECK (source_closure_sha256 ~ '^[0-9a-f]{64}$'),
    PRIMARY KEY (policy, spell_reference, catalog_revision),
    FOREIGN KEY (policy, spell_reference) REFERENCES encounter_scripted_phase_spells(policy, spell_reference),
    CHECK (declaration_revision <> catalog_revision)
);

INSERT INTO rushu_callback_catalog_bindings
    (policy, spell_reference, declaration_revision, catalog_revision, source_closure_sha256)
SELECT policy, spell_reference,
    '0793e23d94afe346c4ae25532417355f3dd5e290da1b0588189523b31ae5cbde',
    '42c92df22787c4dab5af8641708df41f6f7ef5c93a713541ce047776b87492d4',
    source_closure_sha256
FROM (VALUES
    ('wakemu-rushu-original-scripted-pacts-v1', 7292, 'e37dcba4acfb019b27ee1f0a507e21de0e140a69ad5f93b213867524e931c77c'),
    ('wakemu-rushu-original-scripted-pacts-v1', 7293, '0b06c0946d470d3411e8f88cd03efe85b103a6c7a464d04f1a066df87fc6bd21'),
    ('wakemu-rushu-original-scripted-pacts-v1', 7294, '4da1ba650a7164791d7ed873e312de863b3fdf273c5c78a65f4ee3e06c1ee441'),
    ('wakemu-rushu-original-scripted-pacts-v1', 7295, 'e215331596f13bc2324d218804da6020e7ddf3c9898156f6c18e74443106162b'),
    ('wakemu-rushu-native-vestige-callbacks-v1', 7272, '7ff6d9fff6f930588eeedc899620d04cbd7e56e3066b19e0c96bf9cc6cfa0ad2'),
    ('wakemu-rushu-native-vestige-callbacks-v1', 7274, '99fd1a6d04cf6b1aba1a2f8c0ed7499671ded85d280a3ca301b2d7882e11f861'),
    ('wakemu-rushu-native-vestige-callbacks-v1', 7277, '73b95d264a64fb10678d60b9a19b699cb3798e6d82c6bb1f70f8ac130002d608'),
    ('wakemu-rushu-native-vestige-callbacks-v1', 7278, 'e5840b71e16cd145bb19500b24c0400150f2c26c306fb9c44447295da43c9bcc'),
    ('wakemu-rushu-native-vestige-callbacks-v1', 7279, 'fed6efbdceea1cf4c3f9c9b99ce0c63e4d2a390a1f55cc7f215235fa0e1a20b9'),
    ('wakemu-rushu-native-vestige-callbacks-v1', 7284, '0d111c98b2c52514f03a70173ff1169bf800b43292cbd31a67b36d6e62605407'),
    ('wakemu-rushu-native-vestige-callbacks-v2', 7275, '0d1155d74d5dddbff0ec2f5ceff1efb1fc510f1434e2f6a774b41b33c15186ac'),
    ('wakemu-rushu-native-vestige-callbacks-v2', 7276, '85d13b642a78e619764e3c6ec0686a9cda6abef0c85dce7f60604c30d28d5b47'),
    ('wakemu-rushu-native-vestige-callbacks-v2', 7280, 'f3a2bd79e4d8cb9890598857cd8f85b1bd79287fa275af5d067667b604c7d456'),
    ('wakemu-rushu-native-vestige-callbacks-v2', 7281, '3e25a84159b1f19a4d804e6ebe771e8d3c36d06bb06f06d8da21b7ae347c3a53'),
    ('wakemu-rushu-native-vestige-callbacks-v2', 7282, '1390de4844ea2f34e06a7f369b63fc8a5a56c11d51f9bb2e7843fab2f095a002'),
    ('wakemu-rushu-native-vestige-callbacks-v2', 7287, 'bf1c7fe58b716f205eacfdc3b1d31e2122ce4461ee3e1be3595dcb91ab62a82f'),
    ('wakemu-rushu-native-vestige-callbacks-v2', 7288, 'b1e95e43af02b337429d1a96568cfd60ee0c4e0d38b35b4ba91d11689fac6c75')
) AS confirmed(policy, spell_reference, source_closure_sha256);

DO $$
BEGIN
    IF (
        SELECT count(*) FROM rushu_callback_catalog_bindings b
        JOIN encounter_scripted_phase_spells p USING (policy, spell_reference)
        WHERE p.map_id = 1332 AND p.actor_reference = 5306 AND p.initial_state = 7000
            AND p.native_revision = b.declaration_revision
            AND p.source_closure_sha256 = b.source_closure_sha256
    ) <> 17 THEN
        RAISE EXCEPTION 'Rushu callback compatibility differs from the verified source declarations';
    END IF;
END $$;
