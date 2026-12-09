"""The claims and definitions of entries that a claimset cites (claimset spec v0.48 §3.15, `cited_claims` and
`cited_definitions`; design §4.2, *Cited claims and definitions*, and §7.4).

    problems(conn, doc)  -> the issues of a submission's cited items: a target EntryLib does not publish, or words
                            that differ from that version's ([] when there are none)
    filled(conn, doc)    -> a copy of `doc` in which each cited item has the words of the version it cites
    info(conn, targets)  -> {target: what the pages mark}: {"latest": n} when a later version of its entry is
                            published, {"status": "retracted" | "removed"}; for `entrylib_pages` (`cited=`)
    citing(conn, concept) -> the registry folders of the entries whose versions cite an entry

A cited item names a version of an entry by its versioned global ID (`entrylib:2026.000013@v6#C4`), with the words
copied from there: a claim's name and statement, a definition's term, definition, symbol and short label. The claimset
package checks their form; whether the version exists and what it says are read here, from the published files in
the database. A submission may leave the words out, and the published file then carries them, copied by the portal;
words given are compared character for character, and a difference is refused, since what the claimset rests on is
what that version says.
"""

import json

from claimset.validate import CITED_FIELDS, CITED_TARGET_RE, cited

from . import ids

#: The words a cited item copies from its version, for a claim (C) and a definition (D).
WORDS = {"C": CITED_FIELDS["cited_claims"][1:], "D": CITED_FIELDS["cited_definitions"][1:]}
#: The list of a claimset that holds the cited items of each kind, and the list of the cited file that holds the item.
LISTS = {"C": ("cited_claims", "claims"), "D": ("cited_definitions", "definitions")}
#: How much of a text an issue quotes on each side of the first character that differs.
AROUND = 40


def parse(target):
    """(concept, version, local ID, kind) of a versioned global ID of a claim or definition of an entry, or None. The
    claimset identifier is EntryLib's, `entrylib:<year>.<number>`; the DOI form some files of the specification
    write (`doi:10.…/claimset.<year>.<number>`) names the same entry, as `claimset search` reads it."""
    m = CITED_TARGET_RE.match(target) if isinstance(target, str) else None
    if not m:
        return None
    key, rest = m["label"].split("@v", 1)
    version, local = rest.split("#", 1)
    return f"{ids.PREFIX}{key}", int(version), local, m["kind"]


def _published(conn, concepts):
    """{concept: (current version, status, {version: file})} of the entries named, as the database holds them."""
    if not concepts:
        return {}
    out = {}
    rows = conn.execute("SELECT p.concept_id, p.current_version, p.status, v.version, v.file FROM entries p"
                        " JOIN versions v ON v.concept_id = p.concept_id WHERE p.concept_id = ANY(%s)",
                        (sorted(concepts),)).fetchall()
    for concept, current, status, version, file in rows:
        out.setdefault(concept, (current, status, {}))[2][version] = file
    return out


def _removed(conn, concepts):
    if not concepts:
        return set()
    return {r[0] for r in conn.execute("SELECT concept_id FROM removed WHERE concept_id = ANY(%s)",
                                       (sorted(concepts),)).fetchall()}


def _items(doc):
    """[(where, item, parsed target)] of a claimset's cited claims and definitions."""
    out = []
    for key, _ in LISTS.values():
        for i, x in enumerate(doc.get(key) or [] if isinstance(doc, dict) else []):
            if isinstance(x, dict):
                out.append((f"{key}[{i}]", x, parse(x.get("target"))))
    return out


def _source(found, parsed):
    """The cited claim or definition in its version's file, or (None, why) when there is none."""
    concept, version, local, kind = parsed
    if concept not in found:
        return None, f"{concept} is not an entry published on EntryLib"
    current, _, files = found[concept]
    if version not in files:
        return None, (f"{concept} has no version {version}: its versions are 1 to {current} (cite the version you "
                      f"read, as `claimset search` or the MCP tool search_claims gives it)")
    listed = files[version].get(LISTS[kind][1]) or []
    item = next((x for x in listed if isinstance(x, dict) and x.get("id") == local), None)
    if item is None:
        what = "claim" if kind == "C" else "definition"
        return None, f"version {version} of {concept} has no {what} {local}"
    return item, None


def _difference(given, published):
    """Where two texts first differ, with some of each around it."""
    pairs = enumerate(zip(given, published, strict=False))
    at = next((i for i, (a, b) in pairs if a != b), min(len(given), len(published)))
    start = max(0, at - AROUND)

    def cut(s):
        part = s[start:at + AROUND]
        return ("…" if start else "") + part + ("…" if at + AROUND < len(s) else "")
    return f"at character {at + 1}: given {json.dumps(cut(given), ensure_ascii=False)}, published " \
           f"{json.dumps(cut(published), ensure_ascii=False)}"


def problems(conn, doc):
    """The issues of a submission's cited claims and definitions ({rule, where, message}, rule "cited"): a target that
    names no version, claim or definition EntryLib publishes (a removed entry included), and a word that differs from
    what that version publishes, with where the two first differ and the words to copy. [] when there are none, and
    for a claimset that cites nothing. The form of the items is the validator's (rules 122 and 123)."""
    items = [(w, x, p) for w, x, p in _items(doc) if p is not None]
    if not items:
        return []
    concepts = {p[0] for _, _, p in items}
    found, removed = _published(conn, concepts), _removed(conn, concepts)
    out = []
    for where, x, parsed in items:
        target = x["target"]
        if parsed[0] in removed:
            out.append({"rule": "cited", "where": f"{where}.target",
                        "message": f"{target}: {parsed[0]} was removed from EntryLib; cite only what it publishes"})
            continue
        item, why = _source(found, parsed)
        if item is None:
            out.append({"rule": "cited", "where": f"{where}.target", "message": f"{target}: {why}"})
            continue
        for f in WORDS[parsed[3]]:
            if f not in x:
                continue
            mine = item.get(f) if isinstance(item.get(f), str) else None
            if mine is None:
                out.append({"rule": "cited", "where": f"{where}.{f}",
                            "message": f"{target} has no {f} in that version: remove it (the words are copied from "
                                       f"the version cited, claimset spec §3.15)"})
            elif x[f] != mine:
                out.append({"rule": "cited", "where": f"{where}.{f}",
                            "message": f"differs from the {f} of {target} as EntryLib publishes it, "
                                       f"{_difference(str(x[f]), mine)}. Copy it exactly, or leave it out and EntryLib "
                                       f"copies it: {json.dumps(mine, ensure_ascii=False)}"})
    return out


def filled(conn, doc):
    """A copy of `doc` in which each cited claim and definition has the words of the version it cites: those it leaves
    out are copied from there (a claim's name only when it has one), those it gives are kept. What `problems` refuses
    is left as it is."""
    out = json.loads(json.dumps(doc))
    items = [(w, x, p) for w, x, p in _items(out) if p is not None]
    if not items:
        return out
    found = _published(conn, {p[0] for _, _, p in items})
    for _, x, parsed in items:
        item, _ = _source(found, parsed)
        if item is None:
            continue
        words = {f: item[f] for f in WORDS[parsed[3]] if isinstance(item.get(f), str) and f not in x}
        if words:
            # the words after the target, in the order the specification lists them (§3.15)
            order = ("target",) + WORDS[parsed[3]]
            merged = {**x, **words}
            x.clear()
            x.update({k: merged[k] for k in order if k in merged})
            x.update({k: v for k, v in merged.items() if k not in order})
    return out


def targets(doc):
    """The targets of a claimset's cited claims and definitions."""
    return sorted(set(cited(doc)) | set(cited(doc, "cited_definitions")))


def info(conn, named):
    """What the pages mark of each entry cited from (design §7.4, *Newer versions and retractions*), for the targets
    `named` (targets(doc) of each version drawn), by target: {"latest": n} when a later version than the one cited is
    published, {"status": "retracted"} when the entry is retracted, {"status": "removed"} when it was removed; a target
    of which there is nothing to say is left out. For `entrylib_pages`' `cited=`."""
    named = {t: parse(t) for t in named}
    named = {t: p for t, p in named.items() if p is not None}
    if not named:
        return {}
    concepts = {p[0] for p in named.values()}
    rows = {r[0]: (r[1], r[2]) for r in conn.execute(
        "SELECT concept_id, current_version, status FROM entries WHERE concept_id = ANY(%s)",
        (sorted(concepts),)).fetchall()}
    removed = _removed(conn, concepts)
    out = {}
    for t, (concept, version, _, _) in named.items():
        mark = {}
        if concept in removed:
            mark["status"] = "removed"
        elif concept in rows:
            current, status = rows[concept]
            if current > version:
                mark["latest"] = current
            if status == "retracted":
                mark["status"] = "retracted"
        if mark:
            out[t] = mark
    return out


def citing(conn, concept):
    """The registry folders of the entries any of whose versions cite a claim or definition of `concept`, other than
    itself: their pages mark a newer version or a retraction of it, so they are drawn again when it changes."""
    rows = conn.execute(
        "SELECT DISTINCT p.folder FROM entries p JOIN versions v ON v.concept_id = p.concept_id"
        " WHERE p.concept_id <> %s AND EXISTS (SELECT 1 FROM jsonb_array_elements("
        " CASE WHEN jsonb_typeof(v.file->'cited_claims') = 'array' THEN v.file->'cited_claims' ELSE '[]' END"
        " || CASE WHEN jsonb_typeof(v.file->'cited_definitions') = 'array' THEN v.file->'cited_definitions'"
        " ELSE '[]' END) x WHERE jsonb_typeof(x) = 'object' AND (x->>'target' LIKE %s OR x->>'target' LIKE %s))"
        " ORDER BY p.folder",
        (concept, f"{concept}@v%", f"doi:%/claimset.{ids.url_key(concept)}@v%")).fetchall()
    return [r[0] for r in rows]
