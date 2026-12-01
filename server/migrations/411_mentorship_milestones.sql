CREATE TABLE mentorship_newcomers (
 account_id bigint PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
 character_id bigint NOT NULL UNIQUE,
 status text NOT NULL CHECK (status IN ('active','graduated')),
 qualified_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
 graduated_at timestamptz,
 CHECK ((status='active' AND graduated_at IS NULL) OR
        (status='graduated' AND graduated_at IS NOT NULL)),
 FOREIGN KEY(account_id,character_id)
   REFERENCES characters(account_id,id) ON DELETE RESTRICT
);

CREATE TABLE mentorship_links (
 learner_account_id bigint PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
 learner_character_id bigint NOT NULL UNIQUE,
 mentor_account_id bigint NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
 mentor_character_id bigint NOT NULL,
 status text NOT NULL CHECK (status IN ('pending','active','revoked')),
 offered_level smallint NOT NULL CHECK (offered_level BETWEEN 1 AND 51),
 accepted_level smallint CHECK (accepted_level BETWEEN 1 AND 51),
 offered_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
 accepted_at timestamptz,
 CHECK (learner_account_id <> mentor_account_id),
 FOREIGN KEY(learner_account_id,learner_character_id)
   REFERENCES characters(account_id,id) ON DELETE RESTRICT,
 FOREIGN KEY(mentor_account_id,mentor_character_id)
   REFERENCES characters(account_id,id) ON DELETE RESTRICT,
 CHECK ((status='active' AND accepted_level IS NOT NULL AND accepted_at IS NOT NULL)
     OR status<>'active')
);
CREATE INDEX mentorship_by_mentor
 ON mentorship_links(mentor_character_id,status);

CREATE TABLE mentorship_milestone_outbox (
 learner_account_id bigint NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
 milestone_level smallint NOT NULL CHECK (milestone_level IN (30,52)),
 mentor_account_id bigint NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
 mentor_character_id bigint NOT NULL,
 recorded_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
 delivered_at timestamptz,
 PRIMARY KEY (learner_account_id,milestone_level),
 FOREIGN KEY(mentor_account_id,mentor_character_id)
   REFERENCES characters(account_id,id) ON DELETE RESTRICT
);
CREATE INDEX mentorship_pending_delivery
 ON mentorship_milestone_outbox(mentor_character_id,recorded_at)
 WHERE delivered_at IS NULL;
