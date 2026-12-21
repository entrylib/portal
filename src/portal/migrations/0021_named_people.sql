-- People an entry names (design §4.5, Taking over): the ORCID iDs of every person its current version names other
-- than the guarantor (coauthors, supervisors, contributors), filled by the indexer as `guarantors` is, and what each
-- says of it, recorded on the portal as a guarantor's consent is, never in the file: they confirm taking part (with
-- the CRediT roles they give, and a short note) or say they did not. It holds for the entry, not one version, so it
-- is kept apart from the index, which is rebuilt from the registry (no foreign key to `entries`); withdrawing what
-- they said deletes the row.
ALTER TABLE entries ADD COLUMN named text[] NOT NULL DEFAULT '{}';
CREATE INDEX entries_named ON entries USING gin (named);

CREATE TABLE named_confirmations (
    concept_id text NOT NULL,
    orcid text NOT NULL,
    state text NOT NULL CHECK (state IN ('confirmed', 'declined')),
    credit_roles text[] NOT NULL DEFAULT '{}',
    note text,
    recorded timestamptz NOT NULL,
    PRIMARY KEY (concept_id, orcid)
);
