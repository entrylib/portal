"""Index the registry: database rows and static files, made from the registry alone.

Publication writes a version to the registry and then calls `index_version`; `reindex` rebuilds everything from
the registry, so the database and the static files are always derived from the record (design §2, principle 4).

Static files, under the published directory:

    p/<key>.json, p/<key>.txt              the current version: published file and reading view
    p/<key>@v<n>.json, p/<key>@v<n>.txt    every version
    p/<key>/versions.json                  versions, dates, status, notices, lab record links
    p/<key>/v<n>/lab.jsonl                 the registry's copy of a version's lab record
    p/<key>/v<n>/lab.txt, lab/<claim>.txt  the record's reading view and each claim's trail (labrecord, design §5.2)
    p/<key>/<claim>.json, .txt             the claim bundles of the current version (claimset spec §2.3)
    p/<key>.html, p/<key>@v<n>.html        the page for people (site.claimset_page), current and every version
    p/<key>.read.html, p/<key>@v<n>.read.html  the reading view as a plain web page, for AI assistants (/p/<key>.read)
    p/<key>.bib, .ris, p/<key>@v<n>.bib    citations
    img/<sha256>.<ext>                     packaged images shown on the pages (links to files/<sha256>)
    index.jsonl                            one entry card per entry, current versions
    llms.txt                               the entry point for agents (reading.llms_txt)
    index.html, all.html, feed.xml         the home page, all entries and the Atom feed
    lab.html, about.html, ..., spec/       the fixed pages, stylesheets, fonts and specifications (at start)

Each version's claims and entry get the weighted text full-text search runs on (design §7.2).
"""

import contextlib
import hashlib
import json
import logging
import os
import re
import shutil
import threading
import unicodedata
from pathlib import Path

from claimset import views
from claimset.claim import claim_bundle
from claimset.render import render
from claimset.revision import doc_hash
from claimset.validate import entry_of, study_of
from psycopg.types.json import Jsonb

from . import areas, chrome, cited, crossref, history, ids, labrecord, notices, reading, scores, site, source, specs

log = logging.getLogger(__name__)


def _write(path, text):
    """site._write: written only when it changes."""
    return site._write(path, text)


def _is_assumption(claim):
    return any(isinstance(s, dict) and s.get("kind") == "assumption" for s in claim.get("support") or [])


MARKED_TERM = re.compile(r"\[\[(D\d+):")
#: A term marker: a definition of the file (`[[D3:term]]`) or one an entry publishes, cited by its target without the
#: prefix (`[[2026.000013@v6#D5:weight]]`, claimset v0.48 §3.15).
TERM_MARKUP = re.compile(r"\[\[(?:\d{4}\.\d{6,}@v[1-9]\d*#)?D\d+:([^\]]*)\]\]")


def plain(statement):
    """A statement as words, without its term markup: '[[D3:seasonal naive method]]' becomes 'seasonal naive
    method', and a cited definition's '[[2026.000013@v6#D5:weight]]' 'weight', so search finds the words and not the
    IDs."""
    return TERM_MARKUP.sub(r"\1", statement or "")


def title_key(title):
    """A title reduced for the duplicate check (design §4.5): case-folded, with punctuation and spacing removed."""
    text = unicodedata.normalize("NFKC", title or "").casefold()
    return "".join(re.findall(r"[^\W_]+", text))


def named_ids(doc):
    """The ORCID iDs of the people a claimset names other than its guarantor (claimset spec §3.11: coauthors,
    supervisors, contributors): who may confirm or decline the entry on Your submissions (design §4.5, Taking over)."""
    return sorted({c["orcid"] for c in doc.get("contributors") or []
                   if isinstance(c, dict) and c.get("type") == "human" and isinstance(c.get("orcid"), str)
                   and "guarantor" not in (c.get("positions") or [])})


def guarantor_ids(doc):
    """The ORCID iDs of a claimset's guarantor (one person since claimset spec v0.36)."""
    return sorted({c["orcid"] for c in doc.get("contributors") or []
                   if isinstance(c, dict) and "guarantor" in (c.get("positions") or []) and c.get("orcid")})


def _strings(x):
    """Every string in a value, in order."""
    if isinstance(x, str):
        return [x]
    if isinstance(x, dict):
        return [s for v in x.values() for s in _strings(v)]
    if isinstance(x, list):
        return [s for v in x for s in _strings(v)]
    return []


def claim_text(claim, defs):
    """The text a claim is also found by (weight B): the terms of the definitions its statement and `about` cite,
    and its scope."""
    named = MARKED_TERM.findall(claim.get("statement") or "")
    named += [v for v in _strings(claim.get("about")) if v in defs]
    terms = [defs[d].get("term", "") for d in dict.fromkeys(named) if d in defs]
    # an item of the scope that is a definition's ID is found by the definition's term (claimset v0.60, §3.3.2)
    scope = [defs[s].get("term", "") if s in defs else s for s in _strings(claim.get("scope"))]
    return " ".join(terms + scope)


def entry_texts(doc):
    """The weighted texts an entry is found by: title (A); keywords and principal claims (B); every claim and
    definition (C). The claims and definitions it cites from other entries (claimset v0.48, `cited_claims` and
    `cited_definitions`) are those entries', and are not among them."""
    study = study_of(doc)
    claims = {c.get("id"): c for c in doc.get("claims") or [] if isinstance(c, dict)}
    keywords = (study.get("classification") or {}).get("keywords") or study.get("keywords") or []
    principal = [plain(claims[c].get("statement")) for c in study.get("contributions") or [] if c in claims]
    rest = [plain(c.get("statement")) for c in claims.values()]
    rest += [f"{d.get('term', '')} {d.get('definition', '')}"
             for d in doc.get("definitions") or [] if isinstance(d, dict)]
    return study.get("title", ""), " ".join(_strings(keywords) + principal), " ".join(rest)


def _text(value):
    """A text field as the index holds it: the string, or None."""
    return value if isinstance(value, str) else None


def _validation(registry, folder, n):
    try:
        return registry.read(folder, n, "validation.json")
    except FileNotFoundError:
        return {}


def index_version(conn, registry, folder, n, published_dir, base_url, static=True):
    """Index version n of the claimset in `folder`: database rows and static files. Idempotent. `static=False` leaves
    the files to the caller, which writes them once for the folder (`write_static`) after its last version: the
    files of a claimset are those of all its versions, so writing them at each version repeats the work. With the
    files, the pages of the entries that cite claims or definitions of this one are drawn again (redraw_citing)."""
    raw = registry.read(folder, n)
    doc = notices.overlay(raw, registry.notices(folder))   # retracted: as readers see it (notices.py)
    study, entry = study_of(doc), entry_of(doc)
    concept = entry["id"]
    key = ids.url_key(concept)
    validation = _validation(registry, folder, n)
    classifier = validation.get("classifier")
    warnings = (validation.get("submission") or {}).get("warnings") or []
    defs = {d.get("id"): d for d in doc.get("definitions") or [] if isinstance(d, dict)}
    title, keyword_text, rest_text = entry_texts(doc)
    entry_c = f"{title} {keyword_text}"
    with conn.transaction():
        conn.execute(
            "INSERT INTO entries (concept_id, url_key, folder, current_version, title, status, first_published,"
            " updated)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s)"
            " ON CONFLICT (concept_id) DO UPDATE SET current_version = GREATEST(entries.current_version,"
            " EXCLUDED.current_version), title = CASE WHEN EXCLUDED.current_version >= entries.current_version"
            " THEN EXCLUDED.title ELSE entries.title END, status = CASE WHEN EXCLUDED.current_version >="
            " entries.current_version THEN EXCLUDED.status ELSE entries.status END,"
            " first_published = LEAST(entries.first_published, EXCLUDED.first_published),"
            " updated = GREATEST(entries.updated, EXCLUDED.updated)",
            (concept, key, folder, n, study["title"], entry["status"], entry["date"], entry["date"]))
        conn.execute("DELETE FROM versions WHERE concept_id = %s AND version = %s", (concept, n))
        conn.execute("INSERT INTO versions (concept_id, version, published, status, hash, file, classifier, warnings)"
                     " VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                     (concept, n, entry["date"], entry["status"], doc_hash(raw), Jsonb(doc), classifier,
                      Jsonb(warnings)))
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO claims (concept_id, version, claim_id, role, type, novelty, is_assumption, statement,"
                " planning, support_kinds, position, search) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,"
                " setweight(to_tsvector('english', %s), 'A') || setweight(to_tsvector('english', %s), 'B')"
                " || setweight(to_tsvector('english', %s), 'C'))",
                [(concept, n, c["id"], c.get("role"), c.get("type"), c.get("novelty"), _is_assumption(c),
                  c.get("statement", ""), c.get("planning"),
                  sorted({s.get("kind") for s in c.get("support") or [] if isinstance(s, dict) and s.get("kind")}),
                  i, plain(c.get("statement")), claim_text(c, defs), entry_c)
                 for i, c in enumerate(doc.get("claims") or []) if isinstance(c, dict)])
            # its own definitions, for definition search (design §7.2); those it cites are other entries'
            cur.executemany(
                "INSERT INTO definitions (concept_id, version, definition_id, term, symbol, short, definition,"
                " position, search) VALUES (%s, %s, %s, %s, %s, %s, %s, %s,"
                " setweight(to_tsvector('english', %s), 'A') || setweight(to_tsvector('english', %s), 'B')"
                " || setweight(to_tsvector('english', %s), 'C'))",
                [(concept, n, d["id"], d.get("term") or "", _text(d.get("symbol")), _text(d.get("short")),
                  _text(d.get("definition")) or "", i, d.get("term") or "",
                  " ".join(x for x in (_text(d.get("short")), _text(d.get("symbol"))) if x),
                  plain(_text(d.get("definition"))))
                 for i, d in enumerate(doc.get("definitions") or [])
                 if isinstance(d, dict) and isinstance(d.get("id"), str) and isinstance(d.get("term"), str)])
        domain, fld, sub = areas.area_of(doc)
        conn.execute("UPDATE entries SET domain = %s, field = %s, subfield = %s WHERE concept_id = %s"
                     " AND current_version = %s", (domain, fld, sub, concept, n))      # Read: 0018
        _store_scores(conn, concept, n, _stored_score(published_dir, key, n))
        conn.execute("UPDATE claims SET is_current = (version = (SELECT current_version FROM entries"
                     " WHERE concept_id = %s)) WHERE concept_id = %s", (concept, concept))   # search: 0016
        conn.execute("UPDATE definitions SET is_current = (version = (SELECT current_version FROM entries"
                     " WHERE concept_id = %s)) WHERE concept_id = %s", (concept, concept))   # search: 0020
        conn.execute("UPDATE entries SET source_doi = %s WHERE concept_id = %s AND current_version = %s",
                     (source.key(doc), concept, n))
        conn.execute("UPDATE entries SET licence = %s, guarantors = %s, named = %s, title_key = %s,"
                     " search = setweight(to_tsvector('english', %s), 'A')"
                     " || setweight(to_tsvector('english', %s), 'B') || setweight(to_tsvector('english', %s), 'C')"
                     " WHERE concept_id = %s AND current_version = %s",
                     (study.get("licence"), guarantor_ids(doc), named_ids(doc), title_key(title), title,
                      keyword_text, rest_text,
                      concept, n))
    if static:
        write_static(conn, registry, folder, published_dir, base_url)
        redraw_citing(conn, registry, concept, published_dir, base_url)     # they mark the newer version


#: Under the published directory: each claimset's digest of what its files were made from (design §7.1).
DIGESTS = ".rendered"


def inputs_digest(conn, registry, folder, docs):
    """A hash of everything a claimset's files are made from (design §7.1): its registry files and publication times,
    the claimset package's and the site's fingerprints (with the rubric's version), and what its pages show of other
    claimsets: the titles of those it cites, and what is marked of those it cites claims and definitions from (a
    newer version, a retraction: cited.info). Scores are kept apart (_score)."""
    h = hashlib.sha256(f"claimset {site.claimset_fingerprint()} site {site.fingerprint()}".encode())
    root = registry.path / folder
    for f in sorted(p for p in root.rglob("*") if p.is_file()):
        h.update(f.relative_to(root).as_posix().encode() + b"\0" + f.read_bytes())
    for n in docs:
        h.update(f"v{n} {registry.published_at(folder, n)}".encode())
    targets = sorted({b.get("target") for d in docs.values() for b in d.get("references") or []
                      if isinstance(b, dict) and b.get("id_type") == "claimset" and isinstance(b.get("target"), str)})
    if targets:
        h.update(json.dumps(claimset_texts(conn, targets), sort_keys=True).encode())
    named = sorted({t for d in docs.values() for t in cited.targets(d)})
    if named:                       # what the pages mark of the entries it cites from: a newer version, a retraction
        h.update(json.dumps(cited.info(conn, named), sort_keys=True).encode())
    said = _said(conn, docs)
    if said:                        # what the people it names said of it (design §4.5, People named)
        h.update(json.dumps(said, sort_keys=True).encode())
    return h.hexdigest()


def _said(conn, docs):
    """What the people the current version names said of the entry (consent.said_of), which its pages mark."""
    from .consent import said_of
    return said_of(conn, entry_of(docs[max(docs)])["id"])


def _record(path):
    """A claimset's record of what its files were made from: {content, chrome}; {} when there is none, or one written
    before 20 November 2026 (a bare digest), which is then written again."""
    try:
        held = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return held if isinstance(held, dict) else {}


def _pages_kept(published_dir, key):
    """The kept parts of a claimset's pages (site.PARTS): [(parts file, page)]."""
    root = Path(published_dir) / site.PARTS / "p"
    found = list(root.glob(f"{key}.html.json")) + list(root.glob(f"{key}@v*.html.json"))
    if (root / key).is_dir():
        found += sorted((root / key).rglob("*.html.json"))
    base = Path(published_dir) / site.PARTS
    return [(f, Path(published_dir) / f.relative_to(base).with_suffix("")) for f in found]


def rewrap(published_dir, key):
    """Wrap a claimset's pages again in the chrome that runs, from their kept parts (design §7.1): no entry is drawn.
    False when a page has no parts kept (written before they were), so that the caller draws it."""
    kept = _pages_kept(published_dir, key)
    if not kept:
        return False
    for parts, page in kept:
        try:
            args = json.loads(parts.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        _write(page, chrome.shell(**args))
    return True


def _stored_score(published_dir, key, n):
    """Version n's score file, when it is by the rubric installed; else None."""
    try:
        held = json.loads((Path(published_dir) / "p" / f"{key}@v{n}.score.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return held if scores.current(held) else None


def _store_scores(conn, concept, n, sc):
    """Version n's scores in the index, for Read (design §7.7): the entry's score and band on its row while n is its
    current version, and each claim's, with whether Read lists it (the rubric scores every claim but assumptions;
    without a score every claim is listed)."""
    whole = sc.get("claimset") if isinstance(sc, dict) else None
    whole = whole if isinstance(whole, dict) else {}
    conn.execute("UPDATE entries SET score = %s, band = %s WHERE concept_id = %s AND current_version = %s",
                 (whole.get("score"), whole.get("band"), concept, n))
    claims = sc.get("claims") if isinstance(sc, dict) and isinstance(sc.get("claims"), dict) else None
    if claims is None:
        conn.execute("UPDATE claims SET listed = true, score = NULL, band = NULL WHERE concept_id = %s"
                     " AND version = %s", (concept, n))
        return
    rows = conn.execute("SELECT claim_id FROM claims WHERE concept_id = %s AND version = %s", (concept, n)).fetchall()
    with conn.cursor() as cur:
        cur.executemany("UPDATE claims SET listed = %s, score = %s, band = %s WHERE concept_id = %s AND version = %s"
                        " AND claim_id = %s",
                        [(cid in claims, (claims.get(cid) or {}).get("score"), (claims.get(cid) or {}).get("band"),
                          concept, n, cid) for (cid,) in rows])


def _score(conn, doc, published_dir, key, n):
    """Version n's score (design §7.1): the one written when it was published, while it is by the rubric installed;
    computed (scores.compute) only when there is none or the rubric has changed. A version's file never changes (a
    re-upload is a new version), so nothing else rescores it: not a newer claimset package, not a cited entry's new
    score, not a notice. A score computed here records the claimset version it was computed with."""
    path = Path(published_dir) / "p" / f"{key}@v{n}.score.json"
    try:
        held = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        held = None
    if scores.current(held):
        return held
    result = scores.compute(conn, doc)
    if isinstance(result, dict):
        result["computed_with"] = {"claimset": labrecord.package_version()}
    return result


def write_static(conn, registry, folder, published_dir, base_url, index=True, force=True):
    """The static files of one claimset, from its registry folder, and the index (`index=False`: the caller writes
    the index once, after the last claimset). With `force=False` (a rebuild), a claimset whose files were made from
    what they would be made from now is left as it is (inputs_digest). Returns whether the files were written."""
    published_dir = Path(published_dir)
    scores.use_published(published_dir)                  # cited claims, by their scores here (rubric 0.5)
    versions = registry.versions(folder)
    notes = registry.notices(folder)
    raws = {n: registry.read(folder, n) for n in versions}
    docs = {n: notices.overlay(raw, notes) for n, raw in raws.items()}
    current = docs[versions[-1]]
    key = ids.url_key(entry_of(current)["id"])
    digest_file = published_dir / DIGESTS / key
    digest = inputs_digest(conn, registry, folder, docs)
    main = [f"{key}{v}.{ext}" for v in ["", *(f"@v{n}" for n in versions)] for ext in ("json", "txt", "html")]
    if not force and all((published_dir / "p" / name).exists() for name in main):
        held = _record(digest_file)
        if held.get("content") == digest:
            if held.get("chrome") == chrome.fingerprint():
                return False                             # nothing it is made from has changed
            if rewrap(published_dir, key):              # only the chrome: the same content, wrapped again
                _write(digest_file, json.dumps({"content": digest, "chrome": chrome.fingerprint()}) + "\n")
                return "rewrapped"
    p = published_dir / "p"
    listing, labs, scored = [], {}, {}
    for n, doc in docs.items():
        text = (registry.version_dir(folder, n) / "claimset.json").read_text(encoding="utf-8")
        if docs[n] is not raws[n]:                       # retracted: the file with the status the platform assigned
            text = json.dumps(docs[n], indent=1, ensure_ascii=False) + "\n"
        scored[n] = _score(conn, doc, published_dir, key, n)
        _store_scores(conn, entry_of(doc)["id"], n, scored[n])    # by the rubric (design §7.6); None without it
        view = render(doc) + scores.text(scored[n]) + site.citation_note(doc, base_url)
        if scored[n] is not None:
            score_json = json.dumps(scored[n], indent=1, ensure_ascii=False) + "\n"
            issues = scores.issues_text(scored[n], entry_of(doc)["id"], n, base_url)
            _write(p / f"{key}@v{n}.score.json", score_json)
            if issues:                                    # empty when the rubric failed to write the report
                _write(p / f"{key}@v{n}.issues.txt", issues)
            if n == versions[-1]:
                _write(p / f"{key}.score.json", score_json)
                if issues:
                    _write(p / f"{key}.issues.txt", issues)
        _write(p / f"{key}@v{n}.json", text)
        _write(p / f"{key}@v{n}.txt", view)
        latest = n == versions[-1]
        reading = site.reading_page(doc, view, base_url, latest)    # the same text as a web page, for assistants
        _write(p / f"{key}@v{n}.read.html", reading)
        score_line, claim_scores = scores.line(scored[n]), scores.claim_lines(scored[n])
        write_views(p / key / f"v{n}", doc, base_url, f"/p/{key}/v{n}/", f"/p/{key}@v{n}.txt", score_line, latest,
                    claim_scores)
        if latest:
            _write(p / f"{key}.json", text)
            _write(p / f"{key}.txt", view)
            _write(p / f"{key}.read.html", reading)
            write_bundles(p / key, doc)
            write_views(p / key, doc, base_url, f"/p/{key}/", f"/p/{key}.txt", score_line, latest, claim_scores)
        lab_copy = registry.version_dir(folder, n) / "lab.jsonl"
        lab, record = {}, None
        if lab_copy.exists():
            record = lab_copy.read_text(encoding="utf-8")
            _write(p / key / f"v{n}" / "lab.jsonl", record)
            lab["copy"] = f"{base_url}/p/{key}/v{n}/lab.jsonl"
            labs[n] = {"copy": f"/p/{key}/v{n}/lab.jsonl", "summary": _lab_summary(record), "verified": True}
        lab_artefacts = [a.get("uri") for a in doc.get("artefacts") or []
                         if isinstance(a, dict) and a.get("kind") == "lab_record" and a.get("uri")]
        if lab_artefacts:
            lab["artefact"] = lab_artefacts[0]
            if n not in labs and str(lab_artefacts[0]).startswith("https://"):
                labs[n] = {"copy": lab_artefacts[0], "summary": None}
        if n in labs:
            made = write_lab_views(p / key / f"v{n}", f"/p/{key}/v{n}", doc, record, lab.get("artefact"))
            if made:
                labs[n].update(made)
                lab["view"] = f"{base_url}{made['view']}"
                if made.get("trails"):
                    lab["trails"] = {c: f"{base_url}{u}" for c, u in made["trails"].items()}
        pp = entry_of(doc)
        entry = {"id": f"{pp['id']}@v{n}", "version": n, "date": pp["date"], "status": pp["status"],
                 "hash": doc_hash(raws[n]), "json": f"{base_url}/p/{key}@v{n}.json",
                 "reading_view": f"{base_url}/p/{key}@v{n}.txt",
                 "classifier": _validation(registry, folder, n).get("classifier")}
        published = registry.published_at(folder, n)              # the time, for notices and the versions list
        if published:
            entry["published_at"] = published
        for f in ("status_notice", "previous_version"):
            if pp.get(f):
                entry[f] = pp[f]
        if lab:
            entry["lab_record"] = lab
        listing.append(entry)
    head = {"id": entry_of(current)["id"], "current_version": versions[-1]}
    if notes:
        head["notices"] = notes["notices"]
    _write(p / key / "versions.json", json.dumps({**head, "versions": listing}, indent=1, ensure_ascii=False) + "\n")
    dois = [b.get("target") for d in docs.values() for b in d.get("references") or []
            if isinstance(b, dict) and b.get("id_type") == "doi"]
    written = crossref.texts(conn, dois)                 # asks Crossref about DOIs not seen before
    titles = claimset_texts(conn, [b.get("target") for d in docs.values() for b in d.get("references") or []
                                   if isinstance(b, dict) and b.get("id_type") == "claimset"])
    legacy = move_legacy_files(conn, docs, key, published_dir, base_url)
    marks = cited.info(conn, sorted({t for d in docs.values() for t in cited.targets(d)}))
    site.write_claimset(published_dir, base_url, key, docs, listing, labs,
                        ref_text=lambda b: (titles.get(b.get("target")) if b.get("id_type") == "claimset"
                                            else written.get(crossref.normalise(b.get("target")))), legacy=legacy,
                        scores=scored, cited=marks, named=_said(conn, docs))
    _write(digest_file, json.dumps({"content": digest, "chrome": chrome.fingerprint()}) + "\n")
    if index:
        write_index(conn, published_dir, base_url)
    return True


def claimset_texts(conn, targets):
    """{target: written reference} for the entries here that a claimset cites (`entrylib:2026.000008`,
    `…@v2`, `…@v2#C33`): its guarantor as the author, the year of the cited version (the current one when none is
    named) and its title, "Svetunkov, I., 2026. Title. EntryLib.", so that the page labels it "Svetunkov (2026)"
    as it labels any reference. A claimset not published here is left out."""
    out = {}
    for t in {t for t in targets if isinstance(t, str)}:
        m = site.pageview.GLOBAL_ID.fullmatch(t)
        if not m:
            continue
        concept, version = f"entrylib:{m.group(1)}", int(m.group(2)[2:]) if m.group(2) else None
        row = conn.execute(
            "SELECT COALESCE(file->'study', file->'paper')->>'title', COALESCE(file->'entry', file->'paper')->>'date',"
            " file->'contributors' FROM versions"
            " WHERE concept_id = %s AND (%s::int IS NULL OR version = %s) ORDER BY version DESC LIMIT 1",
            (concept, version, version)).fetchone()
        if not row or not row[0]:
            continue
        title, date, people = row
        names = [c.get("name") for c in people or [] if isinstance(c, dict) and c.get("type") != "agent"
                 and "guarantor" in (c.get("positions") or []) and isinstance(c.get("name"), str) and c["name"].split()]
        if not names or not re.fullmatch(r"\d{4}-.*", str(date)):
            continue
        who = [_surname_first(n) for n in names]
        out[t] = f"{', '.join(who)}, {date[:4]}. {title.rstrip('.')}. EntryLib."
    return out


def _surname_first(name):
    """"Svetunkov, I." from "Ivan Svetunkov": the last word as the surname, the others as initials."""
    words = name.split()
    initials = " ".join(f"{w[0]}." for w in words[:-1])
    return f"{words[-1]}, {initials}".rstrip(", ")


def apply_notices(conn, registry, folder, published_dir, base_url):
    """After a claimset's notices changed in the registry: a retracted claimset is indexed again with its notice; a
    removed one is taken out of the index and the site, its addresses answering with the notice."""
    if registry.versions(folder):
        for n in registry.versions(folder):
            index_version(conn, registry, folder, n, published_dir, base_url, static=False)
        write_static(conn, registry, folder, published_dir, base_url)
        concept = entry_of(registry.read(folder, registry.versions(folder)[0]))["id"]
    else:
        concept = (registry.notices(folder) or {}).get("id")
        write_removed(conn, registry.notices(folder), published_dir, base_url)
    if concept:
        redraw_citing(conn, registry, concept, published_dir, base_url)


def redraw_citing(conn, registry, concept, published_dir, base_url):
    """Draw again the pages of the entries that cite claims or definitions of `concept`, after a new version of it was
    published, or it was retracted or removed: they mark it (design §7.4, *Newer versions and retractions*). An
    entry whose pages show nothing new is left as it is (write_static, force=False)."""
    for folder in cited.citing(conn, concept):
        if registry.versions(folder):
            write_static(conn, registry, folder, published_dir, base_url, index=False, force=False)


def write_removed(conn, notes, published_dir, base_url):
    """Take a removed claimset out of the index, the site and the file store, and write its notice at its
    addresses."""
    concept = notes["id"]
    notice = notices.latest(notes)
    key = ids.url_key(concept)
    published_dir = Path(published_dir)
    rows = conn.execute("SELECT version, file FROM versions WHERE concept_id = %s", (concept,)).fetchall()
    versions = sorted({r[0] for r in rows} | set(notice.get("versions") or []))
    digests = {d for _, f in rows for d in _stored_digests(f, base_url)}
    with conn.transaction():
        conn.execute("DELETE FROM entries WHERE concept_id = %s", (concept,))
        conn.execute("INSERT INTO removed (concept_id, url_key, notice) VALUES (%s, %s, %s) ON CONFLICT (concept_id)"
                     " DO UPDATE SET notice = EXCLUDED.notice", (concept, key, Jsonb(notice)))
    conn.execute("DELETE FROM legacy_files WHERE path LIKE %s", (f"/p/{key}/%",))   # its files go with its folder
    for digest in digests:                                  # old checksum-named files no other claimset uses
        if not conn.execute("SELECT 1 FROM versions WHERE strpos(file::text, %s) > 0 LIMIT 1",
                            (digest,)).fetchone():
            (published_dir / "files" / digest).unlink(missing_ok=True)
            for img in (published_dir / "img").glob(f"{digest}.*"):
                img.unlink()
    p = published_dir / "p"
    for f in list(p.glob(f"{key}.*")) + list(p.glob(f"{key}@v*.*")):
        f.unlink()
    if (p / key).is_dir():
        shutil.rmtree(p / key)
    gone = {"id": concept, "status": "removed", "notice": notices.status_notice(notice)}
    page = site.removed_page(concept, notice)
    text = site.removed_text(concept, notice)
    for name in [key] + [f"{key}@v{n}" for n in versions]:
        _write(p / f"{name}.html", page)
        _write(p / f"{name}.json", json.dumps(gone, indent=1, ensure_ascii=False) + "\n")
        _write(p / f"{name}.txt", text)
    _write(p / key / "versions.json", json.dumps({**gone, "notices": notes["notices"]}, indent=1,
                                                 ensure_ascii=False) + "\n")
    write_index(conn, published_dir, base_url)


def _stored_digests(doc, base_url):
    prefix = f"{base_url.rstrip('/')}/files/"
    for a in doc.get("artefacts") or []:
        uri = a.get("uri") if isinstance(a, dict) else None
        if isinstance(uri, str) and uri.startswith(prefix) and re.fullmatch(r"[0-9a-f]{64}", uri[len(prefix):]):
            yield uri[len(prefix):]


LEGACY = re.compile(r"/files/([0-9a-f]{64})$")


def move_legacy_files(conn, docs, key, published_dir, base_url):
    """Files stored by checksum before November 2026 (<base>/files/<sha256>, still the uri in the published files of
    that time): each is put in its claimset's folder, /p/<key>/v<n>/files/<artefact id><extension>, and the old
    address is recorded to redirect there (legacy_files; app: /files/<sha256>). Returns {sha256: path}."""
    published_dir = Path(published_dir)
    base = base_url.rstrip("/")
    out = {}
    for n, doc in sorted(docs.items()):
        for a in doc.get("artefacts") or []:
            uri = a.get("uri") if isinstance(a, dict) else None
            m = LEGACY.search(uri) if isinstance(uri, str) and uri.startswith(base + "/files/") else None
            if not m or not re.fullmatch(r"A\d+", str(a.get("id"))):
                continue
            sha = m.group(1)
            known = conn.execute("SELECT path FROM legacy_files WHERE sha256 = %s", (sha,)).fetchone()
            if known and (published_dir / known[0].lstrip("/")).exists():
                out[sha] = known[0]
                continue
            old = published_dir / "files" / sha
            if not old.exists():
                continue
            ext = site.image_type(old)
            path = f"/p/{key}/v{n}/files/{a['id']}" + (f".{ext}" if ext else "")
            dest = published_dir / path.lstrip("/")
            dest.parent.mkdir(parents=True, exist_ok=True)
            if not dest.exists():
                try:
                    os.link(old, dest)
                except OSError:
                    shutil.copyfile(old, dest)
            conn.execute("INSERT INTO legacy_files (sha256, path) VALUES (%s, %s) ON CONFLICT (sha256) DO NOTHING",
                         (sha, path))
            out[sha] = conn.execute("SELECT path FROM legacy_files WHERE sha256 = %s", (sha,)).fetchone()[0]
    return out


def tidy_legacy_files(conn, published_dir):
    """Once every claimset has been indexed: delete the checksum-named copies that have moved (files/<sha256>) and
    the image links of the old layout (img/<sha256>.<ext>)."""
    published_dir = Path(published_dir)
    moved = {r[0]: r[1] for r in conn.execute("SELECT sha256, path FROM legacy_files").fetchall()}
    for sha, path in moved.items():
        if (published_dir / path.lstrip("/")).exists():
            (published_dir / "files" / sha).unlink(missing_ok=True)
    for f in (published_dir / "img").glob("*.*") if (published_dir / "img").is_dir() else []:
        if re.fullmatch(r"[0-9a-f]{64}\.\w+", f.name):
            f.unlink()
    with contextlib.suppress(OSError):
        (published_dir / "files").rmdir()                  # only when empty


def write_lab_views(directory, url, doc, record, artefact):
    """The reading view of a version's lab record and the trail of each claim exported from it (design §5.2), at
    `directory`/lab.txt and lab/<claim>.txt; their URLs under `url`, or None when there is none. Made from the
    registry's copy (`record`), else from the commit-pinned log `artefact`, fetched once: a marker beside them names
    the claimset package and source they were made with, and they are made again only when either changes."""
    directory = Path(directory)
    marker = directory / "lab.views.json"
    source = "registry" if record is not None else artefact
    stamp = {"claimset": labrecord.package_version(), "source": source}
    try:
        old = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        old = None
    if old != stamp:                                     # tried once per package version and source
        if record is None:
            record = labrecord.fetch(artefact)
        made = labrecord.views(record, doc) if record is not None else None
        if made is not None:
            reading, trails = made
            _write(directory / "lab.txt", reading)
            folder = directory / "lab"
            for f in folder.glob("C*.txt") if folder.exists() else []:
                if f.stem not in trails:
                    f.unlink()
            for cid, text in trails.items():
                _write(folder / f"{cid}.txt", text)
        _write(marker, json.dumps(stamp) + "\n")      # a failure keeps any views made before, and is not retried
    if not (directory / "lab.txt").exists():
        return None
    folder = directory / "lab"
    trails = sorted(f.stem for f in folder.glob("C*.txt")) if folder.exists() else []
    return {"view": f"{url}/lab.txt", "trails": {c: f"{url}/lab/{c}.txt" for c in trails}}


def _lab_summary(record):
    try:
        events = [json.loads(line) for line in record.splitlines() if line.strip()]
    except ValueError:
        return None
    return site.lab_summary(events)


def write_bundles(directory, doc):
    """The claim bundles (JSON) of the current version, replacing those of the version before (whose claims may
    differ)."""
    directory = Path(directory)
    for old in directory.glob("C*.json") if directory.exists() else []:
        if re.fullmatch(r"C\d+\.json", old.name):
            old.unlink()
    for c in doc.get("claims") or []:
        cid = c.get("id") if isinstance(c, dict) else None
        if isinstance(cid, str) and re.fullmatch(r"C\d+", cid):
            _write(directory / f"{cid}.json", json.dumps(claim_bundle(doc, cid), indent=1, ensure_ascii=False) + "\n")


#: The files of the split views (claimset spec §2.3): the overview, a claim's, an evidence object's, a definition's, the
#: references, and the overview as a web page for assistants.
SPLIT = re.compile(r"(overview\.txt|overview\.read\.html|references\.txt|[CED]\d+\.txt)")


def write_views(directory, doc, base_url, folder, whole, score_line=None, current=False, claim_scores=None):
    """The split views of one version (claimset spec §2.3; design §7.1), in `directory`, served at `folder`, beside the
    whole reading view at `whole`, replacing those of a version before; the overview gives the entry's score and each
    claim's, a claim's file ends with how to cite it, and the overview is also written as a web page for assistants
    (overview.read.html), each ID in it a link to its file."""
    directory = Path(directory)
    for old in directory.iterdir() if directory.exists() else []:
        if old.is_file() and SPLIT.fullmatch(old.name):
            old.unlink()
    written = views.files(doc, f"{base_url}{folder}", f"{base_url}{whole}", score=score_line,
                          claim_scores=claim_scores)
    for name, text in written.items():
        if re.fullmatch(r"C\d+\.txt", name):
            text += site.citation_note(doc, base_url, name[:-4])
        _write(directory / name, text)
    _write(directory / "overview.read.html",
           site.overview_page(doc, written["overview.txt"], base_url, f"{folder}overview.txt", current, set(written)))


def entry_card(doc, base_url):
    """A search result card, made mechanically from the file (PLT-79)."""
    study, entry = study_of(doc), entry_of(doc)
    claims = {c.get("id"): c for c in doc.get("claims") or [] if isinstance(c, dict)}
    cls = study.get("classification") or {}
    key = ids.url_key(entry["id"])
    return {"id": entry["id"], "version": entry["version"], "status": entry["status"], "date": entry["date"],
            "title": study["title"], "url": f"{base_url}/p/{key}.json", "reading_view": f"{base_url}/p/{key}.txt",
            "principal_claims": [{"id": cid, "statement": claims[cid].get("statement", "")}
                                 for cid in study.get("contributions") or [] if cid in claims],
            "keywords": cls.get("keywords") or [], "subfield": cls.get("subfield"), "topics": cls.get("topics") or []}


def write_index(conn, published_dir, base_url):
    rows = conn.execute("SELECT v.file FROM entries p JOIN versions v"
                        " ON v.concept_id = p.concept_id AND v.version = p.current_version"
                        " ORDER BY p.first_published, p.concept_id").fetchall()
    lines = [json.dumps(entry_card(r[0], base_url), ensure_ascii=False) for r in rows]
    _write(Path(published_dir) / "index.jsonl", "".join(line + "\n" for line in lines))
    _write(Path(published_dir) / "llms.txt", reading.llms_txt(base_url))
    # and as a page with its addresses as links, the address every page's line for AI assistants gives (design §7.4)
    _write(Path(published_dir) / "llms.read.html",
           specs.text_page("EntryLib for AI agents", reading.llms_txt(base_url), f"{base_url}/llms.read",
                           f"{base_url}/llms.txt", base=base_url))
    site.write_listings(published_dir, base_url, [r[0] for r in reversed(rows)], history.corrected_concepts(conn))


def reindex_rows(conn, registry, published_dir, base_url):
    """Rebuild the database index and the identifier counters from the registry alone, in one transaction: a rebuild
    that fails leaves the index as it was. No file is written."""
    with conn.transaction():
        conn.execute("DELETE FROM entries")
        conn.execute("DELETE FROM removed")
        counters = {}
        for folder in registry.folders():
            concept = entry_of(registry.read(folder, registry.versions(folder)[0]))["id"]
            if concept.startswith(ids.PREFIX):
                year, number = ids.year_number(concept)
                counters[year] = max(counters.get(year, 0), number)
        for folder in registry.removed_folders():            # a removed claimset's number is never given again
            concept = (registry.notices(folder) or {}).get("id", "")
            if concept.startswith(ids.PREFIX):
                year, number = ids.year_number(concept)
                counters[year] = max(counters.get(year, 0), number)
        for year, last in counters.items():
            conn.execute("INSERT INTO id_counters (year, last) VALUES (%s, %s) ON CONFLICT (year)"
                         " DO UPDATE SET last = GREATEST(id_counters.last, EXCLUDED.last)", (year, last))
        for folder in registry.folders():
            for n in registry.versions(folder):
                index_version(conn, registry, folder, n, published_dir, base_url, static=False)
        for folder in registry.removed_folders():
            write_removed(conn, registry.notices(folder), published_dir, base_url)


def write_all(conn, registry, published_dir, base_url, lock=None, progress=None):
    """Each claimset's files, newest first, as write_static(force=False) decides: left as they are, wrapped again in
    a new chrome, or drawn again (design §7.1); then the lists once. `lock()`: held for each claimset alone, so that
    the publisher runs between them. Returns {kept, rewrapped, drawn}."""
    lock = lock or contextlib.nullcontext
    counts = {"kept": 0, "rewrapped": 0, "drawn": 0}
    folders = list(reversed(registry.folders()))
    for i, folder in enumerate(folders):
        with lock():
            done = write_static(conn, registry, folder, published_dir, base_url, index=False, force=False)
        counts["drawn" if done is True else "rewrapped" if done == "rewrapped" else "kept"] += 1
        if progress is not None:
            progress(i + 1, len(folders))
    with lock():
        write_index(conn, published_dir, base_url)
        tidy_legacy_files(conn, published_dir)
    return counts


def reindex(conn, registry, published_dir, base_url):
    """Rebuild the database index from the registry, then write each claimset's files that need it (write_all):
    `portal reindex`, and the start of an app that finds no record of what wrote its files."""
    reindex_rows(conn, registry, published_dir, base_url)
    write_all(conn, registry, published_dir, base_url)
    return registry.folders()


#: In the published directory: which claimset rendered the static files.
RENDERED_BY = ".rendered-by"

#: One publisher at a time across the app's threads and processes (a PostgreSQL advisory lock): a round of the
#: publisher (worker.py), and a rebuild of the index, which reads the registry the publisher writes.
PUBLISH_LOCK = 4_242_001

#: Set while the app rebuilds the index and the pages behind its back (design §10); /healthz says so.
REBUILDING = threading.Event()
#: How far the update of the pages has gone: {done, total} claimsets (/healthz).
PROGRESS = {}


@contextlib.contextmanager
def publishing(conn):
    """Hold the publisher's lock on `conn`, waiting for a round of the publisher that is running to end. A round
    that starts meanwhile publishes nothing and leaves it to the next one (worker.publish_confirmed)."""
    conn.execute("SELECT pg_advisory_lock(%s)", (PUBLISH_LOCK,))
    try:
        yield
    finally:
        conn.execute("SELECT pg_advisory_unlock(%s)", (PUBLISH_LOCK,))


#: What fills the database index (index_version and what it calls): when it changes, the index is rebuilt.
INDEXED_BY = ("index_version", "entry_texts", "claim_text", "plain", "title_key", "guarantor_ids", "named_ids",
              "_is_assumption", "_store_scores", "_stored_score", "_text")


def index_fingerprint():
    """A hash of the code that fills the database index and of the migrations: the index is rebuilt only when it
    changes (design §7.1), not at every update of the pages."""
    import inspect
    h = hashlib.sha256()
    for name in INDEXED_BY:
        h.update(inspect.getsource(globals()[name]).encode())
    folder = Path(__file__).parent / "migrations"
    for f in sorted(folder.glob("*.sql")):
        h.update(f.name.encode())
    return h.hexdigest()[:16]


def _fingerprints():
    return {"claimset": site.claimset_fingerprint(), "site": site.fingerprint(), "chrome": chrome.fingerprint(),
            "index": index_fingerprint()}


def _rendered_by(version):
    """The marker: the claimset release, for people, then what decides a rebuild (rebuild_due)."""
    return f"{version} " + " ".join(f"{k} {v}" for k, v in _fingerprints().items())


def _marker(published_dir):
    """{part: fingerprint} of the marker written last, or None without one."""
    try:
        words = (Path(published_dir) / RENDERED_BY).read_text(encoding="utf-8").split()
    except FileNotFoundError:
        return None
    return dict(zip(words[1::2], words[2::2], strict=False))


def rebuild_due(published_dir, version):
    """Whether something that makes the files or the index has changed since the marker was written (design §7.1):
    the claimset package's rendering, the site's drawing of entries, the chrome, or the index's code; or there is no
    marker. A claimset release that changes nothing a page shows is not a reason: `version` is not compared."""
    return _marker(published_dir) != _fingerprints()


def write_site(conn, published_dir, base_url):
    """The files that do not wait for a rebuild: the fixed pages (with the stylesheets and the script of the code
    that runs), /llms.txt and /index.jsonl, which exist before anything is published."""
    site.write_fixed(published_dir, base_url)
    write_index(conn, published_dir, base_url)


def refresh_if_claimset_changed(conn, registry, published_dir, base_url, version, lock=None, progress=None):
    """After an update: write the fixed pages, /llms.txt and /index.jsonl; then, when something that makes the files
    or the index has changed (rebuild_due), rebuild the database index only if its own code changed (or there is no
    marker), and bring each claimset's files up to date one at a time, holding `lock()` for each (write_all), so
    that the app answers and the publisher runs throughout (design §7.1). Returns True if anything was due."""
    write_site(conn, published_dir, base_url)
    if not rebuild_due(published_dir, version):
        return False
    held = _marker(published_dir)
    if registry is not None:
        lock = lock or contextlib.nullcontext
        if held is None or held.get("index") != index_fingerprint():
            with lock():
                reindex_rows(conn, registry, published_dir, base_url)
        counts = write_all(conn, registry, published_dir, base_url, lock=lock, progress=progress)
        log.info("pages after the update: %s", counts)
    _write(Path(published_dir) / RENDERED_BY, _rendered_by(version) + "\n")
    return True
