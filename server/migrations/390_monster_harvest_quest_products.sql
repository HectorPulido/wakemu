-- Personal quest products are recorded in item_grants without a stack UID.
ALTER TABLE monster_harvest_receipts ALTER COLUMN item_uid DROP NOT NULL;
