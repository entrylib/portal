"""Scores of a claimset version, by EntryLib's rubric (github.com/entrylib/rubric; design §7.6).

    compute(conn, doc)    -> the scores of one version, or None without the rubric installed
    finder(conn, concept) -> find(statement) for rubric.assess: the candidates for the close-match check
    use_published(folder) -> score cited claims published on EntryLib by their scores in the published folder
    text(scores)          -> the scores in plain text, for the end of the reading view
    issues_text(...)      -> every issue, for the authors' agent (rubric.report)
    version()             -> the rubric version, or None
    current(held)         -> whether scores written earlier are by the rubric installed

The rubric decides every cost and every match (rubric.assess) and writes the report (rubric.report); the portal only
finds the candidates for the close-match check: claims of entries first published before this one (every entry, for
a claimset not yet submitted), by the full-text search of their statements; and, from rubric 0.5, the scores of
the entries' claims a claimset cites, from the score files the portal writes for each version
(`p/<key>@v<n>.score.json`), read by the claimset package (claimset.score.published_scores). A claimset is scored
before it is submitted by the same functions (`claimset score`, the MCP tool score; design §7.6).
"""

import contextlib
import functools
import inspect
import json
import re
import sys
from pathlib import Path

from claimset.validate import entry_of
from entrylib_pages.scoring import CHECK, LABELS, NAME, label  # noqa: F401 - shared with the pages

from .ids import url_key


def rubric_error(what, detail):
    """Report a failure of the rubric, named as such: the scores are left out ("–") and the rest of the portal goes on
    (publication, the registry, the index, the pages)."""
    print(f"portal: RUBRIC ERROR while {what}: {detail}. Scores show \"–\"; the rest of the portal is not affected.",
          file=sys.stderr)


try:
    import rubric
except ImportError:                                          # not installed: the page then shows "–"
    rubric = None
except Exception as exc:  # noqa: BLE001 - a broken rubric must not stop the portal
    rubric_error("importing it", f"{type(exc).__name__}: {exc}")
    rubric = None

#: What the portal calls in the rubric. A rubric without one of them (installed before it was added) counts as not
#: installed; the next start installs the current one.
NEEDED = ("VERSION", "RUBRIC", "assess", "report", "score", "stems")
if rubric is not None and not all(hasattr(rubric, n) for n in NEEDED):
    rubric_error("loading it", f"the installed rubric lacks {', '.join(n for n in NEEDED if not hasattr(rubric, n))}")
    rubric = None

NOTE = ("Scores are computed by rules from the claimset file (EntryLib rubric {v}): they check the record, not the "
        "science, and may change as the rubric and reviews develop.")


def version():
    return rubric.VERSION if rubric else None


def current(held):
    """Whether scores written earlier (a version's score file) are by the rubric installed. Scores that name the whole
    claimset's score `paper`, as the rubric did before 0.9.1, are scored again: the rubric names it `claimset` from
    then on."""
    return (isinstance(held, dict) and held.get("rubric") == version()
            and ("claimset" in held or not isinstance(held.get("claims"), dict)))


def _candidates(conn, concept, statement, limit=20):
    """Claims of entries first published before `concept`, closest first by full-text search."""
    if conn is None or rubric is None:
        return []
    words = sorted(rubric.stems(statement))
    words = [w for w in words if re.fullmatch(r"[a-z0-9]+", w)]
    if not words:
        return []
    query = " | ".join(f"{w}:*" for w in words[:40])
    rows = conn.execute(
        "SELECT c.concept_id, c.claim_id, c.statement FROM claims c"
        " JOIN entries p ON p.concept_id = c.concept_id AND p.current_version = c.version"
        " WHERE c.concept_id IS DISTINCT FROM %s AND NOT c.is_assumption"
        " AND p.first_published < (SELECT COALESCE(MIN(first_published), 'infinity'::date) FROM entries"
        "                          WHERE concept_id = %s)"
        " AND c.search @@ to_tsquery('english', %s)"
        " ORDER BY ts_rank(c.search, to_tsquery('english', %s)) DESC LIMIT %s",
        (concept, concept, query, query, limit)).fetchall()
    return [{"claim": f"{r[0]}#{r[1]}", "statement": r[2]} for r in rows]


def finder(conn, concept):
    """find(statement) for rubric.assess: the candidates of _candidates(), or None without a database."""
    if conn is None:
        return None
    return lambda statement: _candidates(conn, concept, statement)


def _warnings(doc):
    """The validator's warnings for a published file, which the rubric reads from 0.3 (warning 17: numbers no
    recorded result holds; warning 46: a limitation restating the declared competing interest). A file of a version
    before the format's baseline, v0.60, which the current validator no longer checks, has the warnings its last
    validator gave it (`claimset.legacy.warnings`), so that an entry's scores do not change with the package. None
    if it fails."""
    try:
        from claimset import legacy
        from claimset.validate import validate
        earlier = legacy.warnings(doc)
        return earlier if earlier is not None else validate(doc, published=True).warnings
    except Exception as exc:  # noqa: BLE001 - scored without the warnings, as before rubric 0.3
        rubric_error("validating for the scores", f"{type(exc).__name__}: {exc}")
        return None


#: score_of(global claim ID) for the cited claims published on EntryLib (use_published), or None.
_cited = None
#: The portal's published folder (use_published), where each version's scores are written; None until it is given.
_folder = None


def use_published(folder):
    """Score the cited claims published on EntryLib by their scores in `folder`, the portal's published folder
    (rubric 0.5), and read a published version's scores there (entry_score). Without a claimset package that reads
    cited scores (before 0.42.7), they cost as any cited work."""
    global _cited, _folder
    _folder = Path(folder)
    try:
        from claimset.score import published_scores
    except ImportError:
        _cited = None
        return
    _cited = published_scores(folder=folder)


def cited_scores(doc):
    """{global claim ID: score} of the published claims `doc` cites, as the rubric is given them, or None."""
    return _cited_scores(doc)


def _cited_scores(doc):
    """{global claim ID: score} of the published claims `doc` cites, or None."""
    if _cited is None:
        return None
    try:
        from claimset.score import cited_claims
        return {t: v for t in cited_claims(doc) for v in [_cited(t)] if v is not None}
    except Exception as exc:  # noqa: BLE001 - scored as before rubric 0.5
        rubric_error("reading the scores of cited claims", f"{type(exc).__name__}: {exc}")
        return None


def _with_warnings(fn, doc, *args):
    """fn(doc, *args), given the validator's warnings when the installed rubric reads them, and the scores of the
    cited published claims when it reads those (rubric 0.5)."""
    params = inspect.signature(fn).parameters
    kw = {}
    if "warnings" in params:
        kw["warnings"] = _warnings(doc)
    if "cited" in params:
        cited = _cited_scores(doc)
        if cited:
            kw["cited"] = cited
    return fn(doc, *args, **kw)


def compute(conn, doc):
    """The scores of one claimset version: rubric.assess() with the portal's candidates, and the note. None without
    the rubric."""
    if rubric is None:
        return None
    entry = entry_of(doc)
    try:
        # a savepoint: a failed query of the close-match check must not abort the caller's transaction
        with conn.transaction() if conn is not None else contextlib.nullcontext():
            result = _with_warnings(rubric.assess, doc, finder(conn, entry.get("id")))
        result["note"] = NOTE.format(v=result["rubric"])
    except Exception as exc:  # noqa: BLE001 - the rubric's failure leaves the scores out, nothing else
        rubric_error(f"scoring {entry.get('id') or 'a claimset'}@v{entry.get('version', '?')} (rubric {version()})",
                     f"{type(exc).__name__}: {exc}")
        return None
    return result


@functools.lru_cache(maxsize=4096)
def _stored_whole(path, mtime_ns, rubric_version):
    """The whole claimset's score in a version's score file, while it is by the rubric installed; else None."""
    try:
        held = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return held["claimset"] if isinstance(held, dict) and current(held) else None


#: {(entry ID, version, rubric version): score} computed for cards: a version's file never changes.
_computed = {}


def entry_score(doc):
    """The entry's Support score for a list card, or None without the rubric or when it fails. A published version's
    is the one written with its files (the indexer's, which its page shows), read once; one without that file is
    computed once per process. Computing it on every visit validated each file shown, which took seconds for a large
    one and made Read and search slow."""
    if rubric is None:
        return None
    entry = entry_of(doc)
    key = (entry.get("id"), entry.get("version"), version())
    if isinstance(key[0], str) and isinstance(key[1], int):
        if _folder is not None:
            path = _folder / "p" / f"{url_key(key[0])}@v{key[1]}.score.json"
            try:
                held = _stored_whole(str(path), path.stat().st_mtime_ns, key[2])
            except OSError:
                held = None
            if held is not None:
                return held
        if key in _computed:
            return _computed[key]
    whole = _entry_score(doc)
    if isinstance(key[0], str) and isinstance(key[1], int) and whole is not None:
        if len(_computed) > 4096:
            _computed.clear()
        _computed[key] = whole
    return whole


def _entry_score(doc):
    """The entry's Support score, computed by the rubric."""
    try:
        return _with_warnings(rubric.score, doc)["claimset"]
    except Exception as exc:  # noqa: BLE001 - the rubric's failure leaves the score out, nothing else
        rubric_error(f"scoring {entry_of(doc).get('id')} for a list (rubric {version()})",
                     f"{type(exc).__name__}: {exc}")
        return None


def score_basis(whole):
    """How the whole claimset's score was made, in words: the mean of its principal claims (rubric 0.3), or, under an
    earlier rubric, its lowest principal claim's."""
    if "lowest_score" in whole:
        n = len(whole.get("principal") or [])
        return (f"the mean of its {n} principal claim{'s' if n != 1 else ''}; the lowest is {whole['lowest']} at "
                f"{whole['lowest_score']}")
    return f"the score of its lowest principal claim, {whole['lowest']}"


def report(scores, top=0):
    """The rubric's report, with the score under the site's name when the installed rubric can take one."""
    try:
        return rubric.report(scores, top, name=NAME)
    except TypeError:                                   # a rubric older than its `name`
        return rubric.report(scores, top)


def text(scores):
    """The scores in plain text, for the end of the reading view."""
    if not scores:
        return ""
    out = ["", "SCORES", scores["note"]]
    whole = scores.get("claimset")
    if whole:
        out.append(f"{NAME} of the entry: {whole['score']} ({whole['band']}), {score_basis(whole)}.")
    for cid, c in scores["claims"].items():
        n = label(scores["novelty"].get(cid))
        out.append(f"{cid}: {NAME} {c['score']} ({c['band']})" + (f"; novelty: {n}" if n else ""))
    problems = whole["problems"] if whole else []
    if problems:
        out.append("Open problems in the principal claims and what they rest on:")
        for pid in problems:
            p = scores["problems"][pid]
            words = p["text"] if p["text"].rstrip().endswith((".", "!", "?")) else p["text"] + "."
            out.append(f"{pid} [{p['group']}; up to -{p['cost']}; {', '.join(p['claims'])}] {words} "
                       f"To remove it: {p['fix']}")
    return "\n".join(out) + "\n"


def line(scores):
    """The entry's score in a few words, for the first line of its overview (claimset spec §2.3, split views)."""
    whole = (scores or {}).get("claimset")
    return f"{NAME} {whole['score']}/100 ({whole['band']})" if whole else None


def claim_lines(scores):
    """Each claim's score in a few words, beside its ID in the overview (claimset spec §2.3, split views): {claim ID:
    "Support 88"}; None without scores."""
    if not scores or not isinstance(scores.get("claims"), dict):
        return None
    return {cid: f"{NAME} {c['score']}" for cid, c in scores["claims"].items() if isinstance(c, dict) and "score" in c}


def issues_text(scores, concept, n, base_url):
    """Every issue that lowers a Support score, as plain text for the authors' agent to work through in the next
    version (/p/<key>@v<n>.issues.txt)."""
    if not scores:
        return ""
    key = concept.split(":", 1)[-1]
    out = [f"EntryLib: the issues that lower the {NAME} scores of {concept}@v{n}, by the EntryLib rubric "
           f"{scores['rubric']}.",
           "For the authors and their agent: each issue lowers the scores of the claims it names, by the points "
           "given. Address what you can in a correction (a new version of the claimset) and submit it; the scores are "
           "computed again when it is published. Before submitting it, `claimset score` (or the MCP tool score) "
           "shows the scores it would have.",
           NOTE.format(v=scores["rubric"]),
           "Rubric: https://github.com/entrylib/rubric/blob/main/RUBRIC.md",
           f"Page: {base_url}/p/{key}@v{n}#score · Scores as JSON: {base_url}/p/{key}@v{n}.score.json", ""]
    try:
        text_ = report(scores)
    except Exception as exc:  # noqa: BLE001 - the rubric's failure leaves the issues out, nothing else
        rubric_error(f"writing the issues of {concept}@v{n} (rubric {version()})", f"{type(exc).__name__}: {exc}")
        return ""
    return "\n".join(out) + "\n" + text_


class ScoreError(Exception):
    """A file the rubric cannot score (not a claimset, the rubric missing): the message says why."""


def score_file(conn, path, published_dir):
    """The scores the claimset at `path` (a JSON file or a package) would have as an entry (design §7.6): the
    rubric's assessment with the close-match check against the claims of the entries here, the claims it cites that
    are entries' claims here scored by their scores here, and `report`, plain text for the author's human. A file
    with errors is not scored (`valid` false, `errors`). Nothing is kept. Shared by the MCP tool score and
    POST /api/score."""
    from claimset import score as claimset_score
    try:
        find = finder(conn, None)
        if hasattr(claimset_score, "published_scores"):     # cited claims, by their scores here (rubric 0.5)
            out = claimset_score.score(path, find, claimset_score.published_scores(folder=published_dir))
        else:                                               # a claimset older than 0.42.7
            out = claimset_score.score(path, find)
        by = "by EntryLib, on the file sent to it; nothing was kept"
        try:
            out["report"] = claimset_score.describe(out, by=by, name=NAME)
        except TypeError:                                   # a claimset older than describe's `name`
            out["report"] = claimset_score.describe(out, by=by)
    except claimset_score.ScoreError as exc:
        raise ScoreError(str(exc)) from None
    return out

