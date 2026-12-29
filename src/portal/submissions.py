"""Receiving submissions (design §4.2 steps 1–3, 8).

    check(path)                     -> Check: the synchronous checks, nothing kept
    receive(conn, upload, ...)      -> the stored pending submission, with a consent link per guarantor
    duplicate(conn, key, orcids)    -> a claimset the same guarantor already has, or is publishing, with this title
    status(conn, id)                -> what an agent may know about its submission
    expire(conn, ...)               -> delete submissions whose guarantors did not all confirm in time

The checks are those of the `claimset` package (rules of every file, submission rules, rules 70 and 77) and the
deterministic screening (screening.py). A submission that fails them is refused and nothing is kept.
"""

import datetime as dt
import hashlib
import json
import secrets
import shutil
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from claimset.pages import FORMAT
from claimset.validate import SCHEMA_VERSION_RE, entry_of, is_relative_uri, standalone_problems, study_of, validate_path

from . import MIN_SUBMISSION_VERSION, cited, limits, source
from .indexer import title_key
from .publish import load_submission, proposed_subfield
from .screening import SCREENING_VERSION, screen

CONSENT_WINDOW = dt.timedelta(hours=48)
#: Pending submissions one address may hold at once (design §8).
MAX_PENDING_PER_IP = 5
#: The largest upload accepted: the package limit (claimset rule 77, 200 MB of payload) and room for the bag.
MAX_UPLOAD_BYTES = 210 * 1024 * 1024
#: How long the record of a closed submission (expired, refused) is kept for status queries.
KEEP_CLOSED = dt.timedelta(days=14)
#: Why a submission its guarantor cancelled is refused (consent.cancel_ticket).
CANCELLED = "cancelled by its guarantor"


class SubmissionError(Exception):
    def __init__(self, message, status=422, errors=(), warnings=()):
        super().__init__(message)
        self.status = status
        self.errors = list(errors)
        self.warnings = list(warnings)


@dataclass
class Check:
    errors: list
    warnings: list
    computed: dict = field(default_factory=dict)
    doc: dict | None = None

    @property
    def ok(self):
        return not self.errors

    def as_json(self):
        out = {"valid": self.ok, "errors": self.errors, "warnings": self.warnings,
               "verifiability": self.computed, "screening": SCREENING_VERSION}
        sub = proposed_subfield(self.doc) if self.doc else None
        if sub:                 # by name, for the agent to say to the guarantor before submitting (design §7.4)
            out["subfield"] = {"id": sub, "name": FORMAT.subfield_name(sub),
                               "note": SUBFIELD_NOTE}
        return out


#: Said with the subfield a submission proposes, and on the consent page.
SUBFIELD_NOTE = ("The field the entry is listed under. Tell the guarantor its name before submitting; they see it "
                 "again on the consent page and approve it by confirming.")


def subfield_problems(doc):
    """A submission proposes the study's subfield (claimset spec §3.1; design §7.4, *Subfield*): the guarantor sees
    it by name and approves it by confirming, and no classifier chooses it unseen. One that proposes none, or
    something that is not an OpenAlex subfield, is refused."""
    if proposed_subfield(doc):
        return []
    cls = study_of(doc).get("classification")
    given = cls.get("subfield") if isinstance(cls, dict) else None
    what = (f"{given!r} is not the ID of an OpenAlex subfield" if given not in (None, "")
            else "the submission proposes no subfield")
    where = "paper" if isinstance(doc.get("paper"), dict) else "study"
    return [{"rule": "subfield", "where": f"{where}.classification.subfield",
             "message": f"{what}. Choose the field the entry is listed under from the list at /subfields.json of "
                        f"this site (`claimset subfields <words>` prints it too), tell the guarantor its name, and "
                        f"give its ID, such as \"openalex:subfields/2613\" (Statistics and Probability). The "
                        f"guarantor sees it on the consent page and approves it by confirming"}]


def _items(rows):
    return [{"rule": e["rule"], "where": e["where"], "message": e["message"]} for e in rows]


#: How EntryLib takes a package (design §4.4), told with rule 70: the claimset says only that it needs one.
ROUTES = ("EntryLib takes the package as the request body (POST /api/submissions, or `claimset submit`), from a URL "
          "(package_url), or through MCP: an upload_url address, or package_with_consent for the guarantor to attach "
          "it on the consent page")


def version_problem(path):
    """Why a submission must be refused for the version of the Claimset specification it is written in, or None:
    EntryLib takes submissions, first versions and corrections alike, in version MIN_SUBMISSION_VERSION or later
    (design §4.2: the format's baseline). Published entries stay valid in theirs."""
    try:
        with tempfile.TemporaryDirectory() as tmp:
            doc, _ = load_submission(path, tmp)
    except (OSError, ValueError, IndexError, zipfile.BadZipFile):
        return None                                     # unreadable: the validator says so
    version = doc.get("schema_version") if isinstance(doc, dict) else None
    if not isinstance(version, str) or not SCHEMA_VERSION_RE.match(version):
        return None                                     # none, or not a version: the validator says so
    if _parts(version) >= _parts(MIN_SUBMISSION_VERSION):
        return None
    return {"rule": "version", "where": "schema_version",
            "message": f"this claimset is written in version {version} of the Claimset specification; EntryLib takes "
                       f"submissions and corrections in version {MIN_SUBMISSION_VERSION} or later (published entries "
                       f"stay valid in theirs). Upgrade claimset (pip install -U claimset), run `claimset migrate "
                       f"<file>`, do what it lists, then validate and submit again"}


def _parts(version):
    return tuple(int(x) for x in version.split("."))


def check(path, alone=True, conn=None, current=True):
    """The synchronous checks of a submission at `path` (a package zip or folder, or a claimset file). `alone=False`
    leaves out rule 70 for a claimset file sent without its package, whose package comes with the guarantor's consent
    (design §4.4). With `conn`, the claims and definitions of entries it cites are checked against what EntryLib
    publishes (cited.problems; design §4.2). `current=False` leaves out the version check (version_problem), for the
    package of a submission already taken."""
    try:
        rep = validate_path(str(path))
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        return Check([{"rule": "read", "where": "", "message": f"cannot read the submission: {exc}"}], [])
    if rep is None:
        return Check([{"rule": "read", "where": "", "message": "cannot read the submission: not a claimset file "
                                                               "(JSON) or a package (BagIt zip)"}], [])
    errors, warnings = _items(rep.errors), _items(rep.warnings)
    old = version_problem(path) if current else None
    if old:
        errors.insert(0, old)
    if alone and Path(path).is_file() and not zipfile.is_zipfile(path):   # alone, it carries no files (rule 70)
        try:
            errors += [dict(e, message=f"{e['message']}. {ROUTES}")
                       for e in _items(standalone_problems(json.loads(Path(path).read_text(encoding="utf-8"))))]
        except (OSError, ValueError):
            pass
    doc = None
    if not errors:
        with tempfile.TemporaryDirectory() as tmp:
            doc, _ = load_submission(path, tmp)
        errors += screen(doc)
        errors += subfield_problems(doc)
        if conn is not None:
            errors += cited.problems(conn, doc)
    return Check(errors, warnings, dict(rep.computed or {}), doc)


def guarantors(doc):
    """[(orcid, name)] of the person who must confirm: the guarantor, the main author, who submits (claimset spec
    v0.36). The validator has checked that it is one person with an ORCID iD (rules 14, 16)."""
    return sorted({(c["orcid"], c.get("name")) for c in doc.get("contributors") or []
                   if isinstance(c, dict) and "guarantor" in (c.get("positions") or [])})


def duplicate(conn, key, orcids, exclude=None):
    """What a new claimset may duplicate (design §4.5): a published claimset, or a confirmed submission on its way to
    publication, with the same guarantor and the same title key (indexer.title_key). A submission still waiting for
    consent does not count: a fixed file may be submitted again before confirming, and the first one expires. Returns
    a sentence naming it, or None."""
    if not key or not orcids:
        return None
    row = conn.execute("SELECT concept_id FROM entries WHERE title_key = %s AND guarantors && %s::text[]"
                       " ORDER BY concept_id LIMIT 1", (key, list(orcids))).fetchone()
    if row:
        return (f"{row[0]} has the same title and guarantor. To publish a new version of it, set entry.id to "
                f"\"{row[0]}\" and give entry.correction_reason (paper.id and paper.correction_reason in a claimset "
                f"of version 0.46 or earlier)")
    row = conn.execute("SELECT s.id, s.target FROM submissions s JOIN submission_guarantors g ON g.submission_id = s.id"
                       " WHERE s.title_key = %s AND g.orcid = ANY(%s) AND s.state IN ('confirmed', 'publishing')"
                       " AND s.id IS DISTINCT FROM %s ORDER BY s.received LIMIT 1",
                       (key, list(orcids), exclude)).fetchone()
    if row:
        return (f"submission {row[0]}, with the same title and guarantor, is confirmed and being published; once "
                f"it is, a new version of it sets entry.id to its identifier (GET /api/submissions/{row[0]})")
    return None


def source_checks(conn, doc, people, kind, target):
    """A claimset its authors prepared from their published paper (design §4.5): the paper is claimed once, and by
    one of its authors. Returns (its DOI or None, what was checked, for the report). Raises SubmissionError when
    another claimset already restates the paper, or when the paper's registry lists ORCID iDs and the guarantor is
    neither among them nor named, or when the contributors list the paper's authors in an order other than its
    byline's (claimset spec §3.11). When Crossref and DataCite cannot be reached, the authorship check is skipped and
    the report says so."""
    doi = source.doi(doc)
    if not doi:
        return None, None
    row = conn.execute("SELECT concept_id FROM entries WHERE source_doi = %s AND concept_id IS DISTINCT FROM %s"
                       " ORDER BY concept_id LIMIT 1", (doi, target)).fetchone()
    if row:
        raise SubmissionError(f"{row[0]} already restates the paper doi:{doi} on EntryLib. A paper is published "
                              f"once: to change it, any of the paper's authors submits a new version of it, with "
                              f"entry.id \"{row[0]}\" and entry.based_on naming its current version (`claimset "
                              f"correct` writes both), naming themselves as guarantor (design §4.5, Taking over)",
                              status=409)
    row = conn.execute("SELECT id FROM submissions WHERE source_doi = %s AND state IN ('confirmed', 'publishing')"
                       " AND target IS NOT DISTINCT FROM %s AND %s = 'new' LIMIT 1", (doi, target, kind)).fetchone()
    if row:
        raise SubmissionError(f"submission {row[0]}, restating the paper doi:{doi}, is confirmed and being "
                              "published", status=409)
    try:
        record = source.lookup(doi)
    except source.Unavailable:
        return doi, {"doi": doi, "authorship": "not checked: Crossref and DataCite could not be reached"}
    if record is None:
        return doi, {"doi": doi, "authorship": "not checked: the DOI is not registered with Crossref or DataCite"}
    found = source.authorship(record, people)
    if found == "absent" and any(a.get("orcid") for a in record["authors"]):
        names = ", ".join(a["name"] for a in record["authors"][:8] if a.get("name"))
        raise SubmissionError(f"the guarantor ({people[0][1]}, {people[0][0]}) is not among the authors of "
                              f"doi:{doi} as {record['registry']} lists them ({names}). Only a paper's authors "
                              "publish it as a claimset; if you are one, add your ORCID iD to the paper's record, "
                              "or write to mail@entrylib.org", status=403)
    order = source.author_order(record, doc)
    if order and not order["follows"]:
        raise SubmissionError(f"the contributors list the authors of doi:{doi} in a different order from the paper's "
                              f"byline as {record['registry']} gives it ({', '.join(order['expected'])}); they are "
                              f"listed as {', '.join(order['given'])}. List the paper's authors first, in the "
                              "byline's order, then anyone else, agents last (claimset spec §3.11)", status=422)
    words = {"orcid": "confirmed: the guarantor's ORCID iD is on the paper",
             "name": "the guarantor's name is on the paper (no ORCID iD to compare)",
             "absent": "not confirmed: the guarantor is not named on the paper",
             "unknown": "not checked: the registry lists no authors"}
    out = {"doi": doi, "title": record.get("title"), "registry": record["registry"], "authorship": words[found]}
    if order:
        out["author_order"] = ("follows the byline" if not order["unmatched"] else
                               "follows the byline for the authors found among the contributors; not found: "
                               + ", ".join(order["unmatched"]))
    missing = [a for a in record["authors"] if a.get("orcid") and a["orcid"] not in _orcids(doc)]
    if missing:
        out["coauthor_orcids"] = [f"{a['name']}: {a['orcid']}" for a in missing]
    return doi, out


def _orcids(doc):
    return {c.get("orcid") for c in doc.get("contributors") or [] if isinstance(c, dict) and c.get("orcid")}


def new_id():
    return "sub_" + secrets.token_urlsafe(16)


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def receive(conn, upload, *, submissions_dir, base_url, client_ip=None, now=None, new_entry=False,
            package_with_consent=False):
    """Check an uploaded file and keep it as a pending submission. Returns the submission's description, with the
    consent links (each shown once: only their hashes are stored). Raises SubmissionError if it is refused.

    A new claimset that looks like an entry its guarantor already has (duplicate) is refused unless `new_entry` says
    it is a different one with the same title. With `package_with_consent`, a claimset file whose artefacts name files
    by relative path is kept waiting for its package, which the guarantor attaches on the consent page (design §4.4);
    without it, such a file is refused (rule 70)."""
    now = now or dt.datetime.now(dt.UTC)
    upload = Path(upload)
    if client_ip is not None:
        n = conn.execute("SELECT count(*) FROM submissions WHERE client_ip = %s AND state = 'pending'",
                         (client_ip,)).fetchone()[0]
        if n >= MAX_PENDING_PER_IP:
            raise SubmissionError(f"this address already has {n} submissions waiting for consent; wait until they "
                                  f"are confirmed or expire", status=429)
    alone = Path(upload).is_file() and not zipfile.is_zipfile(upload)
    result = check(upload, alone=not (package_with_consent and alone), conn=conn)
    if not result.ok:
        raise SubmissionError(f"the submission is not valid: {len(result.errors)} error(s)", errors=result.errors,
                              warnings=result.warnings)
    doc = result.doc
    study, entry = study_of(doc), entry_of(doc)
    # converted: `origin` says so up to claimset v0.47; from v0.48 the platform assigns it, and a claimset is converted
    # exactly when it gives converted_from (claimset spec §3.1), which files of every version give when converted
    if study.get("origin") == "converted" or study.get("converted_from") is not None:
        raise SubmissionError("converted claimsets are published by EntryLib's conversion service, which answers for "
                              "them as conversion guarantor; this API takes native claimsets, submitted by their "
                              "guarantor")
    people = guarantors(doc)
    kind, target, removed, taken_over = "new", None, [], None
    if "id" in entry:
        kind, target = "correction", entry["id"]
        row = conn.execute("SELECT v.file, p.current_version FROM entries p JOIN versions v ON v.concept_id ="
                           " p.concept_id AND v.version = p.current_version WHERE p.concept_id = %s",
                           (target,)).fetchone()
        if row is None:
            raise SubmissionError(f"the correction names {target}, which is not published on EntryLib")
        stale = stale_base(entry, target, row[1])
        if stale:
            raise SubmissionError(stale, status=409, warnings=result.warnings)
        removed = removals(row[0], doc)
        current = guarantors(row[0])
        if [o for o, _ in people] != [o for o, _ in current]:
            taken_over = takeover(row[0], doc, people, current, target)
    for orcid in ([o for o, _ in people] if kind == "new" else [None]):       # the publication limits (design §8)
        over = limits.reached(conn, kind, orcid, target, now)
        if over:
            why, from_, later = over
            raise SubmissionError(f"Not accepted: the limit is reached. {why} You can submit again from "
                                  f"{limits.when(from_, now)}{later}.", status=429)
    if kind == "new" and not new_entry:
        same = duplicate(conn, title_key(study.get("title")), [o for o, _ in people])
        if same:
            raise SubmissionError(f"this looks like an entry already on EntryLib: {same}. If it is a different "
                                  f"claimset with the same title, submit it again with new_entry=true", status=409,
                                  warnings=result.warnings)

    src, checked = source_checks(conn, doc, people, kind, target)
    if taken_over:
        checked = {**(checked or {}), "takeover": taken_over}
    waiting = bool(package_with_consent and alone and standalone_problems(doc))
    sub_id = new_id()
    suffix = ".zip" if zipfile.is_zipfile(upload) else ".json"
    stored = Path(submissions_dir) / f"{sub_id}{suffix}"
    stored.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(upload, stored)
    expires = now + CONSENT_WINDOW
    links = []
    with conn.transaction():
        conn.execute(
            "INSERT INTO submissions (id, received, expires, state, kind, target, title, title_key, new_entry,"
            " file_name, sha256, size, report, client_ip, waiting_package, source_doi)"
            " VALUES (%s, %s, %s, 'pending', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (sub_id, now, expires, kind, target, study.get("title"), title_key(study.get("title")),
             bool(new_entry), stored.name, _sha256(stored), stored.stat().st_size,
             json.dumps({**result.as_json(), **({"source": checked} if checked else {}),
                         **({"removals": removed} if removed else {})}), client_ip, waiting, src))
        for orcid, name in people:
            token = secrets.token_urlsafe(24)
            conn.execute("INSERT INTO submission_guarantors (submission_id, orcid, name, token_hash)"
                         " VALUES (%s, %s, %s, %s)", (sub_id, orcid, name, token_hash(token)))
            links.append({"orcid": orcid, "name": name, "consent_url": f"{base_url}/consent/{token}"})
    out = {**status(conn, sub_id, base_url), "consent": links, "report": result.as_json()}
    if checked:
        out["source"] = checked
    if removed:
        out["removals"] = removed
        out["removals_note"] = removals_note(removed, entry, target)
    if waiting:
        out["package"] = ("The guarantor attaches the package (the zip `claimset package` builds, holding "
                          f"{', '.join(packaged_files(doc))}) on the consent page, then confirms: give them the zip "
                          "with the consent link.")
    return out


#: The organisation whose conversions come by the conversion route (design §4.8).
CONVERTER = "EntryLib"


def conversion_problem(doc):
    """Why a claimset is not one EntryLib's conversion route takes (design §4.8), or None: a converted claimset
    whose conversion guarantor is the organisation EntryLib and which names no guarantor. A new entry or a new
    version of one (`entry.id`): `conversion_target` says whether the entry is still EntryLib's to republish."""
    study = study_of(doc)
    if not isinstance(study.get("converted_from"), dict):
        return "this route takes EntryLib's conversions of published papers: the claimset gives no converted_from"
    people = [c for c in doc.get("contributors") or [] if isinstance(c, dict)]
    by = [c for c in people if "conversion_guarantor" in (c.get("positions") or [])]
    if len(by) != 1 or by[0].get("type") != "organisation" or by[0].get("name") != CONVERTER:
        return f"the conversion guarantor of a conversion this route takes is the organisation {CONVERTER}"
    if any("guarantor" in (c.get("positions") or []) for c in people):
        return ("a conversion its source's author guarantees is theirs to submit, with their consent, through "
                "POST /api/submissions")
    return None


def conversion_target(conn, target):
    """The current version of the entry a conversion is a new version of (design §4.8, *New versions*), as (claimset,
    version number): the entry is published, and its current version is EntryLib's conversion, which no author has
    taken over. Raises SubmissionError otherwise: 409, naming the guarantor, once an author guarantees the entry."""
    row = conn.execute("SELECT v.file, p.current_version FROM entries p JOIN versions v ON v.concept_id ="
                       " p.concept_id AND v.version = p.current_version WHERE p.concept_id = %s",
                       (target,)).fetchone()
    if row is None:
        raise SubmissionError(f"the new version names {target}, which is not published on EntryLib")
    current, version = row
    author = guarantors(current)
    if author:
        orcid, name = author[0]
        raise SubmissionError(f"{target} has been taken over by an author of the paper: its guarantor is "
                              f"{name + ' (ORCID ' + orcid + ')' if name else 'ORCID ' + orcid}. A new version is "
                              "theirs to submit, through POST /api/submissions (design §4.5, Taking over)",
                              status=409)
    why = conversion_problem(current)
    if why:
        raise SubmissionError(f"{target} is not a conversion EntryLib guarantees ({why}); this route republishes "
                              "EntryLib's own conversions only", status=409)
    return current, version


def receive_conversion(conn, upload, *, submissions_dir, base_url, now=None):
    """EntryLib's conversion of a published paper (design §4.8): checked as every submission is, refused when the
    paper is already restated by another entry or a submission being published, and confirmed at once, for the
    publication worker. With `entry.id` it is a new version of a conversion EntryLib still guarantees, a correction
    like any new version (§4.3, *New versions*). Raises SubmissionError."""
    now = now or dt.datetime.now(dt.UTC)
    result = check(upload, conn=conn)
    if not result.ok:
        raise SubmissionError(f"the conversion is not valid: {len(result.errors)} error(s)", errors=result.errors,
                              warnings=result.warnings)
    doc = result.doc
    why = conversion_problem(doc)
    if why:
        raise SubmissionError(why, warnings=result.warnings)
    entry = entry_of(doc)
    kind, target, removed, current = "new", None, [], None
    if entry.get("id"):
        kind, target = "correction", entry["id"]
        current, version = conversion_target(conn, target)
        stale = stale_base(entry, target, version)
        if stale:
            raise SubmissionError(stale, status=409, warnings=result.warnings)
    paper = source.key(doc)
    if paper:
        row = conn.execute("SELECT concept_id FROM entries WHERE source_doi = %s AND concept_id IS DISTINCT FROM %s"
                           " ORDER BY concept_id LIMIT 1", (paper, target)).fetchone()
        if row:
            raise SubmissionError(f"{row[0]} already restates the paper doi:{paper}", status=409)
        row = conn.execute("SELECT id FROM submissions WHERE source_doi = %s AND state IN ('confirmed', 'publishing')"
                           " LIMIT 1", (paper,)).fetchone()
        if row:
            raise SubmissionError(f"submission {row[0]}, restating the paper doi:{paper}, is being published",
                                  status=409)
    if current is not None:
        restated = source.key(current)
        if paper != restated:
            raise SubmissionError(f"{target} restates the paper doi:{restated}; a new version of it restates the same "
                                  f"paper, and this one restates {'doi:' + paper if paper else 'none'}")
        removed = removals(current, doc)
    study = study_of(doc)
    sub_id = new_id()
    suffix = ".zip" if zipfile.is_zipfile(upload) else ".json"
    stored = Path(submissions_dir) / f"{sub_id}{suffix}"
    stored.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(upload, stored)
    with conn.transaction():
        conn.execute(
            "INSERT INTO submissions (id, received, expires, state, kind, target, title, title_key, new_entry,"
            " file_name, sha256, size, report, client_ip, waiting_package, source_doi)"
            " VALUES (%s, %s, %s, 'confirmed', %s, %s, %s, %s, false, %s, %s, %s, %s, NULL, false, %s)",
            (sub_id, now, now + CONSENT_WINDOW, kind, target, study.get("title"), title_key(study.get("title")),
             stored.name, _sha256(stored), stored.stat().st_size,
             json.dumps({**result.as_json(), "conversion": {"guarantor": CONVERTER, "paper": paper},
                         **({"removals": removed} if removed else {})}), paper))
    out = {**status(conn, sub_id, base_url), "report": result.as_json()}
    if removed:
        out["removals"] = removed
        out["removals_note"] = removals_note(removed, entry, target)
    return out


def takeover(current_doc, doc, people, current, target):
    """Whether a new version may name a guarantor other than the current version's (design §4.5, Taking over; portal
    issue #35): only when the entry restates a published paper, the new version restates the same paper, and the
    paper's registry record lists the new guarantor's ORCID iD among its authors. The guarantor belongs to each
    version, so any author of the paper may publish the next one. Returns what the report says of the handover;
    raises SubmissionError otherwise. An author found by family name alone is refused for now: publishing their
    version needs an ORCID match (or, later, a confirmed author's endorsement, which is not built)."""
    before = f"the guarantor of the current version ({current[0][0]})" if current else \
        "EntryLib's conversion guarantor"
    doi = source.key(current_doc)
    if not doi:
        raise SubmissionError(f"a new version of {target} is submitted by the guarantor of the current version "
                              f"({current[0][0] if current else 'none'}); this one names {people[0][0]}", status=403)
    if source.doi(doc) != doi:
        raise SubmissionError(f"{target} restates the paper doi:{doi}; a new version by another of its authors "
                              f"restates the same paper (study.published_as, doi {doi})", status=422)
    try:
        record = source.lookup(doi)
    except source.Unavailable:
        raise SubmissionError(f"the authors of doi:{doi} cannot be checked now (Crossref and DataCite could not be "
                              f"reached); a new version naming a guarantor other than {before} needs that check. "
                              "Try again later", status=503) from None
    found = source.authorship(record, people) if record else "unknown"
    if found == "orcid":
        return f"{people[0][0]}, an author of doi:{doi}, takes over from {before}"
    if found == "name":
        raise SubmissionError(f"{people[0][1]} is named on doi:{doi}, but the paper's record gives no ORCID iD to "
                              f"confirm it is them. Taking over {target} from {before} needs the ORCID iD "
                              f"{people[0][0]} on the paper's record (Crossref or DataCite); otherwise write to "
                              "mail@entrylib.org", status=403)
    raise SubmissionError(f"a new version of {target} is submitted by {before} or by an author of the paper it "
                          f"restates (doi:{doi}) whose ORCID iD is on the paper's record; {people[0][0]} is "
                          "not", status=403)


def stale_base(entry, target, current):
    """Why a new version must be refused because it was made from an older version than the current one (claimset
    spec §9, `entry.based_on`, `paper.based_on` before v0.47, from v0.44 as amended on 2026-11-21; design §4.3, *New
    versions*), or None."""
    based_on = entry.get("based_on")
    if not isinstance(based_on, str) or based_on == f"{target}@v{current}":
        return None
    return (f"this new version was made from {based_on}, but the current version of {target} is v{current}: "
            f"published, it would undo what the versions after {based_on} changed. Start again from the current "
            f"version ({target}@v{current}; `claimset correct` writes entry.based_on) and make the changes there")


def removals(current, doc):
    """What a new version removes from the current one, from the patch the claimset package computes: one line per
    kind of field, with the objects it is removed from ('summary: C1, C2, …'; 'study.sections'), so that the
    guarantor sees it before confirming (design §4.3, *New versions*)."""
    from claimset.revision import raw_patch
    groups = {}
    for op, where in raw_patch(current, doc):
        if op.get("op") != "remove":
            continue
        path = op.get("path", "")
        where, depth = str(where), path.count("/")
        if path.startswith(("/paper/", "/study/", "/entry/")):
            obj, field = "", path[1:].replace("/", ".")
        elif depth == 2:
            obj, field = where, "whole objects"                     # a claim, definition, … removed
        elif "." in where and not where.startswith(("paper.", "study.", "entry.")):
            obj, field = where.split(".", 1)
        else:
            obj, field = "", where
        groups.setdefault(field, []).append(obj)
    out = []
    for field, objs in groups.items():
        named = [o for o in objs if o]
        out.append(f"{field}: {', '.join(named)}" if named else field)
    return out


def removals_note(removed, entry, target):
    """What the submitter and the guarantor are told about the removals of a new version."""
    head = f"This new version removes from the current version of {target}: " + "; ".join(removed) + "."
    if entry.get("based_on"):
        return head
    return (head + " It does not say which version it was made from (entry.based_on): if it was made from an older "
            "version, these removals undo the versions after it, and it should be made again from the current one.")


def packaged_files(doc):
    """The files a claimset's artefacts name by relative path: what its package holds besides it."""
    return [a["uri"] for a in doc.get("artefacts") or [] if isinstance(a, dict) and is_relative_uri(a.get("uri"))]


def status(conn, sub_id, base_url, registry_repo=None):
    """What may be told about a submission to whoever holds its ID: its state, never its content. While it is
    `publishing`, the registry pull request where its checks run (public)."""
    row = conn.execute("SELECT id, received, expires, state, kind, target, published_id, detail, registry_pr,"
                       " waiting_package FROM submissions WHERE id = %s", (sub_id,)).fetchone()
    if row is None:
        return None
    sid, received, expires, state, kind, target, published, detail, pr, waiting = row
    people = conn.execute("SELECT orcid, confirmed IS NOT NULL FROM submission_guarantors WHERE submission_id = %s"
                          " ORDER BY orcid", (sid,)).fetchall()
    out = {"id": sid, "state": state, "kind": kind, "received": received.isoformat(), "expires": expires.isoformat(),
           "status_url": f"{base_url}/api/submissions/{sid}",
           "guarantors": [{"orcid": o, "confirmed": c} for o, c in people]}
    if state == "pending":                                  # the guarantor can confirm without the consent link
        out["confirm_url"] = f"{base_url}/submissions"
        if waiting:                                         # design §4.4: attached with the guarantor's consent
            out["waiting_for"] = "package"
    if target:
        out["corrects"] = target
    if published:
        out["published"] = published
    if detail:
        out["detail"] = detail
    if pr and registry_repo:
        out["registry_pull_request"] = f"https://github.com/{registry_repo}/pull/{pr}"
    return out


def expire(conn, submissions_dir, now=None):
    """Delete the content of pending submissions past their window, and forget closed ones after KEEP_CLOSED.
    Returns the IDs expired."""
    now = now or dt.datetime.now(dt.UTC)
    rows = conn.execute("UPDATE submissions SET state = 'expired', file_name = NULL, title = NULL, client_ip = NULL,"
                        " title_key = NULL,"
                        " detail = 'not every guarantor confirmed within 48 hours'"
                        " WHERE state = 'pending' AND expires <= %s RETURNING id", (now,)).fetchall()
    expired = [r[0] for r in rows]
    for sid in expired:
        for f in Path(submissions_dir).glob(f"{sid}.*"):
            f.unlink(missing_ok=True)
    conn.execute("DELETE FROM submissions WHERE state IN ('expired', 'refused') AND expires <= %s",
                 (now - KEEP_CLOSED,))
    from . import previews  # here: previews imports site, which imports this lazily
    previews.prune(submissions_dir)
    return expired
