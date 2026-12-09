"""Full-text search over the entries (design §7.2): claims, definitions and entries of current versions, best match
first.

The query is read as a web search would be (`websearch_to_tsquery`): words are reduced to their stems, quoted phrases
match as phrases, `-word` excludes, `or` gives alternatives. Ranking weighs where the words are found (the indexer
writes the weights: indexer.claim_text, indexer.entry_texts). Filters run on the closed vocabularies of the claimset
specification, which the claimset package defines; a value outside them is refused rather than matching nothing.
"""

from claimset.validate import ENUM, ORCID_RE, entry_of

from . import ids

MAX_LIMIT = 50
MAX_QUERY = 500

#: Filters on claims: query parameter -> (column, the claimset vocabulary it takes values from).
CLAIM_FILTERS = {"type": ("type", "claim_type"), "role": ("role", "role"), "novelty": ("novelty", "novelty"),
                 "planning": ("planning", "planning")}


class SearchError(ValueError):
    """A request the search cannot answer: says what to change."""


def _page(limit, offset):
    try:
        limit, offset = int(limit), int(offset)
    except (TypeError, ValueError):
        raise SearchError("limit and offset are whole numbers") from None
    if not 1 <= limit <= MAX_LIMIT or offset < 0:
        raise SearchError(f"limit is 1 to {MAX_LIMIT}, offset 0 or more")
    return limit, offset


def _query(q):
    q = (q or "").strip()
    if not q:
        raise SearchError("q: the words to search for")
    if len(q) > MAX_QUERY:
        raise SearchError(f"q: at most {MAX_QUERY} characters")
    return q


def _vocabulary(name, value, enum):
    if value not in ENUM[enum]:
        raise SearchError(f"{name}: one of {', '.join(sorted(ENUM[enum]))}")
    return value


def _guarantor(value):
    value = str(value).strip().removeprefix("https://orcid.org/")
    if not ORCID_RE.match(value):
        raise SearchError("guarantor: an ORCID iD like 0000-0002-1825-0097")
    return value


def _version_fields(concept, version, status, file, warnings, base_url):
    entry = entry_of(file)
    key = ids.url_key(concept)
    out = {"entry": concept, "version": version, "status": status,
           "url": f"{base_url}/p/{key}@v{version}.json", "reading_view": f"{base_url}/p/{key}@v{version}.txt",
           "warnings": warnings or []}
    if entry.get("status_notice"):
        out["status_notice"] = entry["status_notice"]
    return out


def search_claims(conn, base_url, q, limit=10, offset=0, **filters):
    """Claims of current versions matching q, best first, with the filters given (None means no filter)."""
    q = _query(q)
    limit, offset = _page(limit, offset)
    where, args = [], [q]
    for name, (column, enum) in CLAIM_FILTERS.items():
        if filters.get(name) is not None:
            where.append(f"c.{column} = %s")
            args.append(_vocabulary(name, filters[name], enum))
    if filters.get("support") is not None:
        where.append("%s = ANY(c.support_kinds)")
        args.append(_vocabulary("support", filters["support"], "support_kind"))
    if filters.get("assumption") is not None:
        a = str(filters["assumption"]).lower()
        if a not in ("true", "false"):
            raise SearchError("assumption: true or false")
        where.append("c.is_assumption = %s")
        args.append(a == "true")
    if filters.get("licence") is not None:
        where.append("p.licence = %s")
        args.append(filters["licence"])
    if filters.get("guarantor") is not None:
        where.append("%s = ANY(p.guarantors)")
        args.append(_guarantor(filters["guarantor"]))
    extra = "".join(f" AND {w}" for w in where)
    entries = " JOIN entries p ON p.concept_id = c.concept_id" if "p." in extra else ""
    # Rank only the matching current claims (their own index, migration 0016), by the statement's short vector
    # (`tsv`; `search` adds the definitions and the entry, ten times longer), keep the page, then fetch its rows.
    # Enough memory keeps the index's bitmap exact for words that match many claims.
    with conn.transaction():
        conn.execute("SET LOCAL work_mem = '32MB'")
        rows = conn.execute(
            "WITH query AS (SELECT websearch_to_tsquery('english', %s) AS tsq),"
            " top AS (SELECT c.concept_id, c.version, c.claim_id, ts_rank_cd(c.tsv, query.tsq) AS rank"
            f" FROM claims c{entries}, query WHERE c.is_current AND c.search @@ query.tsq{extra}"
            " ORDER BY rank DESC, c.concept_id, c.claim_id LIMIT %s OFFSET %s)"
            " SELECT c.concept_id, c.version, c.claim_id, c.statement, c.type, c.role, c.novelty, c.planning,"
            " c.support_kinds, c.is_assumption, p.title, p.licence, v.status, v.file, v.warnings, top.rank"
            " FROM top JOIN claims c USING (concept_id, version, claim_id)"
            " JOIN entries p ON p.concept_id = c.concept_id"
            " JOIN versions v ON v.concept_id = c.concept_id AND v.version = c.version"
            " ORDER BY top.rank DESC, c.concept_id, c.claim_id",
            args + [limit, offset]).fetchall()
    results = []
    for (concept, version, cid, statement, typ, role, novelty, planning, support, assumption, title, licence, status,
         file, warnings, rank) in rows:
        key = ids.url_key(concept)
        r = {"id": f"{concept}@v{version}#{cid}", "claim": cid, "statement": statement, "type": typ, "role": role,
             "novelty": novelty, "planning": planning, "support": list(support), "assumption": assumption,
             "entry_title": title, "licence": licence, "rank": round(float(rank), 6),
             "bundle": f"{base_url}/p/{key}/{cid}.txt", "bundle_json": f"{base_url}/p/{key}/{cid}.json"}
        r.update(_version_fields(concept, version, status, file, warnings, base_url))
        r["warnings"] = claim_warnings(warnings, cid)          # its own, not its entry's (repeated for each claim)
        r["entry_warnings"] = len(warnings or [])
        results.append(r)
    return {"query": q, "limit": limit, "offset": offset, "results": results}


def search_definitions(conn, base_url, q, limit=10, offset=0):
    """Definitions of current versions matching q, best first (design §7.2): each by its versioned global ID, the
    `target` a claimset cites it by in `cited_definitions` (claimset spec v0.48 §3.15), with its words as published
    (term, symbol, short, definition) and its entry. The definitions an entry cites from other entries are those
    entries', and are found there only."""
    q = _query(q)
    limit, offset = _page(limit, offset)
    with conn.transaction():
        conn.execute("SET LOCAL work_mem = '32MB'")
        rows = conn.execute(
            "WITH query AS (SELECT websearch_to_tsquery('english', %s) AS tsq),"
            " top AS (SELECT d.concept_id, d.version, d.definition_id, ts_rank_cd(d.search, query.tsq) AS rank"
            " FROM definitions d, query WHERE d.is_current AND d.search @@ query.tsq"
            " ORDER BY rank DESC, d.concept_id, d.position LIMIT %s OFFSET %s)"
            " SELECT d.concept_id, d.version, d.definition_id, d.term, d.symbol, d.short, d.definition, p.title,"
            " p.licence, v.status, v.file, top.rank"
            " FROM top JOIN definitions d USING (concept_id, version, definition_id)"
            " JOIN entries p ON p.concept_id = d.concept_id"
            " JOIN versions v ON v.concept_id = d.concept_id AND v.version = d.version"
            " ORDER BY top.rank DESC, d.concept_id, d.position",
            [q, limit, offset]).fetchall()
    results = []
    for concept, version, did, term, symbol, short, definition, title, licence, status, file, rank in rows:
        key = ids.url_key(concept)
        r = {"id": f"{concept}@v{version}#{did}", "definition_id": did, "term": term}
        r.update({k: v for k, v in (("symbol", symbol), ("short", short)) if v is not None})
        r.update({"definition": definition, "entry_title": title, "licence": licence, "rank": round(float(rank), 6),
                  "page": f"{base_url}/p/{key}@v{version}#{did}"})
        r.update(_version_fields(concept, version, status, file, None, base_url))
        r.pop("warnings")
        results.append(r)
    return {"query": q, "limit": limit, "offset": offset, "results": results}


def claim_warnings(warnings, cid):
    """The validator warnings about one claim: those whose place is the claim or a part of it (`claims:C2`,
    `claims:C2.statement`, `claims:C2.checks[0]`, not `claims:C20`)."""
    here = f"claims:{cid}"
    return [w for w in warnings or [] if isinstance(w, dict) and isinstance(w.get("where"), str)
            and (w["where"] == here or w["where"].startswith((here + ".", here + "[")))]


def search_entries(conn, base_url, q, limit=10, offset=0, licence=None, guarantor=None):
    """Entries whose current versions match q, best first, as entry cards. With a guarantor and no q: that
    guarantor's entries, most recently updated first (an author finding the entry to correct, design §4.5)."""
    from .indexer import entry_card
    if guarantor is not None and not (q or "").strip():
        q = None
    else:
        q = _query(q)
    limit, offset = _page(limit, offset)
    where, args = [], []
    if licence is not None:
        where.append("p.licence = %s")
        args.append(licence)
    if guarantor is not None:
        where.append("%s = ANY(p.guarantors)")
        args.append(_guarantor(guarantor))
    if q is None:
        rows = conn.execute(
            "SELECT p.concept_id, p.current_version, v.status, v.file, v.warnings, NULL"
            " FROM entries p JOIN versions v ON v.concept_id = p.concept_id AND v.version = p.current_version"
            f" WHERE {' AND '.join(where)} ORDER BY p.updated DESC, p.concept_id DESC LIMIT %s OFFSET %s",
            args + [limit, offset]).fetchall()
    else:
        rows = conn.execute(
            "WITH query AS (SELECT websearch_to_tsquery('english', %s) AS tsq)"
            " SELECT p.concept_id, p.current_version, v.status, v.file, v.warnings, ts_rank_cd(p.search, query.tsq)"
            " FROM entries p JOIN versions v ON v.concept_id = p.concept_id AND v.version = p.current_version, query"
            f" WHERE p.search @@ query.tsq{''.join(f' AND {w}' for w in where)}"
            " ORDER BY 6 DESC, p.concept_id LIMIT %s OFFSET %s",
            [q] + args + [limit, offset]).fetchall()
    results = []
    for concept, version, status, file, warnings, rank in rows:
        card = entry_card(file, base_url)
        card.update(_version_fields(concept, version, status, file, warnings, base_url))
        del card["warnings"]                                # dozens per entry: a count, and validate(url) lists them
        card["entry_warnings"] = len(warnings or [])
        if rank is not None:
            card["rank"] = round(float(rank), 6)
        results.append(card)
    return {"query": q, "limit": limit, "offset": offset, "results": results}
