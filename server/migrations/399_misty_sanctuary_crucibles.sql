CREATE TABLE misty_sanctuary_crucibles (
    object_id integer PRIMARY KEY CHECK (object_id BETWEEN 35125 AND 35129),
    opening_id bigint NOT NULL DEFAULT 0 CHECK (opening_id >= 0),
    opened_at timestamptz,
    contributions jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(contributions) = 'object'),
    CHECK (opened_at IS NULL OR opening_id > 0)
);

INSERT INTO misty_sanctuary_crucibles(object_id)
VALUES (35125), (35126), (35127), (35128), (35129);
