"""Publication (design §4.2 steps 6–7, §5): from a validated submission to a version in the registry.

    publish(source, ...) -> (concept id, version)

`source` is a submission package (a BagIt zip or folder, claimset spec §2.5) or a claimset file. Consent and the
registry pull request come in later steps; this is the part they all end in:

1. validate the submission with the `claimset` package (rules of every file, submission rules, rules 70 and 77);
2. the claimset is classified; then a new claimset gets the next `entrylib:` identifier (only once the classifier
   has answered, so an outage uses up no numbers), while a correction names an existing one (claimset spec §9);
3. packaged files are stored with the version (`/p/<key>/v<n>/files/<path>`) and their relative `uri` replaced with
   the permanent URL;
4. the platform's fields are added: identifier, version, date, status, classification, verifiability, and for a
   correction previous_version, changes and the status notice;
5. the result is validated as a published file; it must pass;
6. the version is written to the registry (claimset.json, lab.jsonl, validation.json), committed and tagged;
7. the version is indexed: database rows and static files.
"""

import datetime as dt
import json
import re
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

import claimset
from claimset.pages import FORMAT
from claimset.revision import raw_patch
from claimset.validate import (
    entry_of,
    is_relative_uri,
    local_targets,
    study_of,
    validate,
    validate_path,
    with_verifiability,
)

from . import cited, ids, indexnow, shape
from .indexer import index_version
from .registry import dump
from .screening import SCREENING_VERSION
from .storage import StorageError


class PublishError(Exception):
    """The submission cannot be published; `errors` holds the validator's errors (rule, where, message)."""

    def __init__(self, message, errors=()):
        super().__init__(message)
        self.errors = list(errors)


def _bag_root(path, tmp):
    """The folder holding bagit.txt and data/, unpacking a zip into tmp (rule 77 has already checked it)."""
    p = Path(path)
    if p.is_file() and zipfile.is_zipfile(p):
        with zipfile.ZipFile(p) as z:
            z.extractall(tmp)
        p = Path(tmp)
        inner = [d for d in p.iterdir() if d.is_dir()]
        if not (p / "bagit.txt").exists() and len(inner) == 1:
            p = inner[0]
    return p


def load_submission(source, tmp):
    """(document, payload folder or None) of a submission, after it has passed validation."""
    p = Path(source)
    if p.is_dir() or (p.is_file() and zipfile.is_zipfile(p)):
        root = _bag_root(p, tmp)
        files = sorted((root / "data").glob("*.claimset.json")) or sorted((root / "data").glob("*.json"))
        return json.loads(files[0].read_text(encoding="utf-8")), root / "data"
    return json.loads(p.read_text(encoding="utf-8")), None


def _errors(rep):
    return [{"rule": e["rule"], "where": e["where"], "message": e["message"]} for e in rep.errors]


@dataclass
class Prepared:
    """A version ready for the registry: its documents and where they go."""
    concept: str
    version: int
    folder: str
    files: dict                         # {file name: text} for <folder>/v<version>/

    @property
    def published_id(self):
        return f"{self.concept}@v{self.version}"

    @property
    def message(self):
        return f"Publish {self.published_id}"


def prepare(source, *, conn, registry, store, classifier, today=None, concept=None):
    """Steps 1-5: the version's documents, from a submission. A new claimset gets the next identifier, or `concept`
    when one was already given to this submission (a retried publication keeps its number). Raises PublishError if
    the submission cannot be published, ClassifierError while the classifier is unavailable."""
    today = today or dt.date.today()
    rep = validate_path(str(source))
    if rep is None:
        raise PublishError(f"cannot read {source}")
    if rep.errors:
        raise PublishError(f"the submission is not valid: {len(rep.errors)} error(s)", _errors(rep))
    with tempfile.TemporaryDirectory() as tmp:
        doc, payload = load_submission(source, tmp)
        if local_targets(doc):
            raise PublishError("references to unpublished claimsets of the author's repository (id_type "
                               "claimset_local) cannot be published yet; publish the cited claimset first and cite "
                               "its entry by its identifier")
        # 1b. the claims and definitions of entries it cites: published, and with their words (claimset §3.15),
        # checked again here, since a cited entry may have been removed since the submission was received
        refused = cited.problems(conn, doc)
        if refused:
            raise PublishError("the claims or definitions it cites from other entries are not what EntryLib "
                               f"publishes: {len(refused)} error(s)", refused)
        named = entry_of(doc).get("id")

        # 2. identifier and version
        previous = None
        if named is not None:
            concept = named
            row = conn.execute("SELECT folder, current_version FROM entries WHERE concept_id = %s",
                               (concept,)).fetchone()
            if row is None:
                raise PublishError(f"a correction names {concept}, which is not published here")
            folder, previous_n = row
            previous = registry.read(folder, previous_n)
            version = previous_n + 1
        else:
            version = 1

        # Classify before a new identifier is given out: the classifier is the step most likely to be unavailable,
        # and a number given out is never given again.
        cls = classifier(doc)
        if previous is None:
            concept = concept or ids.allocate(conn, today.year)
            folder = ids.folder(concept)

        # 3. packaged files; the words of the cited claims and definitions the submission left out (§4.2)
        published = cited.filled(conn, doc)
        lab_copy = None
        for a in published.get("artefacts") or []:
            if isinstance(a, dict) and is_relative_uri(a.get("uri")):
                f = payload / a["uri"]
                try:
                    digest, url = store.put(f, ids.url_key(concept), version, a["uri"])
                except StorageError as exc:
                    raise PublishError(f"artefact {a.get('id')}: {exc}") from None
                if a.get("kind") == "lab_record" and lab_copy is None:
                    lab_copy = f.read_text(encoding="utf-8")
                a["uri"] = url
                a["version"] = f"sha256:{digest}"

        # 4. platform fields
        published = with_verifiability(published, rep.computed)    # claimset spec §5
        s, p = shape.writable(published)                     # the study and the entry (paper before v0.47)
        p["id"] = concept
        p["version"] = version
        p["date"] = today.isoformat()
        proposed = proposed_subfield(doc)                   # claimset spec §3.1: the agent may propose it
        s["classification"] = {**(s.get("classification") or {}), "subfield": proposed or cls.subfield,
                               "topics": list(cls.topics)}
        if previous is None:
            p["status"] = "active"
        else:
            reason = p.get("correction_reason", "")
            from .submissions import guarantors
            who = guarantors(doc)                           # who confirmed the correction, by name and ORCID iD
            p["status"] = "corrected"
            p["previous_version"] = f"{concept}@v{version - 1}"
            p["status_notice"] = {"date": today.isoformat(), "reason_code": "correction", "statement": reason,
                                  "issued_by": (f"{who[0][1]} (ORCID {who[0][0]})" if who and who[0][1]
                                                else f"ORCID {who[0][0]}" if who
                                                else converter(doc) or "platform")}
            # without values from claimset v0.51 (§3.1): the two versions are both published, and a correction that
            # replaced a long table repeated it whole; an older package writes them as before
            ops = raw_patch(previous, published)
            recorded = getattr(claimset.revision, "recorded_changes", None)
            ops = recorded(ops, published) if callable(recorded) else [op for op, _ in ops]
            changes = [{**op, "reason": reason} for op in ops]
            if not changes:
                raise PublishError("the correction changes nothing in the claimset")
            p["changes"] = changes

        # 5. the published file must be valid
        check = validate(published, published=True)
        if check.errors:
            raise PublishError("the published file would not be valid; this is a fault of the portal",
                               _errors(check))

    validation = {"validator": f"claimset {claimset.__version__}", "spec": claimset.SPEC_VERSION,
                  "screening": SCREENING_VERSION,
                  "submission": {"errors": [], "warnings": [{"rule": w["rule"], "where": w["where"],
                                                             "message": w["message"]} for w in rep.warnings]},
                  "classifier": cls.classifier,
                  "subfield": {"chosen_by": "guarantor" if proposed else "classifier",
                               "classifier": cls.subfield}}
    files = {"claimset.json": dump(published), "validation.json": dump(validation)}
    if lab_copy is not None:
        files["lab.jsonl"] = lab_copy
    return Prepared(concept, version, folder, files)


def converter(doc):
    """The organisation that guarantees a conversion no author has taken over (design §4.8), which issues the notice
    of a new version it publishes; None for any other claimset."""
    for c in doc.get("contributors") or []:
        if isinstance(c, dict) and "conversion_guarantor" in (c.get("positions") or []) \
                and c.get("type") == "organisation" and isinstance(c.get("name"), str):
            return f"{c['name']}, the conversion guarantor"
    return None


def proposed_subfield(doc):
    """The OpenAlex subfield the submission proposes (`study.classification.subfield`, `paper.…` before claimset
    v0.47), normalised, if it is one; the guarantor saw it on the consent page and confirmed it. None otherwise: the
    classifier's is used."""
    cls = study_of(doc).get("classification")
    sub = cls.get("subfield") if isinstance(cls, dict) else None
    if not isinstance(sub, str):
        return None
    m = re.fullmatch(r"\s*(?:openalex:|https://openalex\.org/)?(?:subfields/)?(\d{4})\s*", sub)
    if not m:
        return None
    norm = f"openalex:subfields/{m.group(1)}"
    return norm if FORMAT.subfield_name(norm) else None


def publish(source, *, conn, registry, store, classifier, published_dir, base_url, today=None):
    """Publish a submission straight to a local registry (local mode, and `portal publish`): prepare, commit and
    tag, index. Returns (concept id, version). Raises PublishError if it cannot be published."""
    prep = prepare(source, conn=conn, registry=registry, store=store, classifier=classifier, today=today)
    registry.write_version(prep.folder, prep.version, prep.files, prep.message)
    index_version(conn, registry, prep.folder, prep.version, published_dir, base_url)
    indexnow.notify(indexnow.claimset_urls(prep.concept, prep.version, base_url), base_url)   # search engines
    return prep.concept, prep.version
