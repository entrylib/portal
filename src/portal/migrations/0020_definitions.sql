-- Definition search (design §7.2): the definitions of every published version, as the claims table holds the claims,
-- with the current versions' own index. Definitions a claimset cites from other entries (`cited_definitions`,
-- claimset v0.48) are not its own and are not held here. The indexer fills the table (indexer.index_version); a new
-- migration changes the index's fingerprint, so the index is rebuilt from the registry when the app next starts.
CREATE TABLE definitions (
    concept_id text NOT NULL,
    version integer NOT NULL,
    definition_id text NOT NULL,
    term text NOT NULL,
    symbol text,
    short text,
    definition text NOT NULL,
    position integer NOT NULL,
    is_current boolean NOT NULL DEFAULT false,
    search tsvector NOT NULL DEFAULT ''::tsvector,  -- term (A), short label and symbol (B), definition (C)
    PRIMARY KEY (concept_id, version, definition_id),
    FOREIGN KEY (concept_id, version) REFERENCES versions ON DELETE CASCADE
);

CREATE INDEX definitions_search_current ON definitions USING gin (search) WHERE is_current;
