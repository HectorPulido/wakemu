CREATE TABLE paid_public_transport_admissions (
    account_id bigint NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    source_map_id integer NOT NULL,
    source_id bigint NOT NULL,
    destination_id integer NOT NULL,
    destination_map_id integer NOT NULL,
    item_reference integer NOT NULL,
    created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (account_id, source_map_id, source_id, destination_id, destination_map_id, item_reference)
);
