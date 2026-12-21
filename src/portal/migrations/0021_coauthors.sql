-- Coauthors (design §4.5, Taking over): the ORCID iDs of an entry's coauthors in its current version, filled by the
-- indexer as `guarantors` is, and each coauthor's confirmation, recorded on the portal as a guarantor's consent is,
-- never in the file. A confirmation holds for the entry, not one version, so it is kept apart from the index, which
-- is rebuilt from the registry (no foreign key to `entries`); withdrawing it deletes the row.
ALTER TABLE entries ADD COLUMN coauthors text[] NOT NULL DEFAULT '{}';
CREATE INDEX entries_coauthors ON entries USING gin (coauthors);

CREATE TABLE coauthor_confirmations (
    concept_id text NOT NULL,
    orcid text NOT NULL,
    confirmed timestamptz NOT NULL,
    PRIMARY KEY (concept_id, orcid)
);
