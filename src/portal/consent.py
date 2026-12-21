"""Consent (design §4.2 steps 4–6, PLT-15, PLT-16): the guarantor confirms with ORCID.

    page_context(conn, token, dir)  -> what the consent page shows, or None for an unknown link
    start(conn, token)              -> an OAuth state for ORCID sign-in
    complete(conn, state, orcid)    -> Outcome: confirmed, or why not

Without the link (the guarantor lost it): at /submissions (/confirm redirects there) the guarantor signs in with
ORCID and sees every pending submission that names their iD, each with a one-time ticket behind its Confirm and Cancel
buttons, and, besides, everything else they submitted and guarantee.

    start_listing(conn, kind)       -> an OAuth state for that sign-in ("confirm" or "submissions")
    listing_kind(state)             -> which page a sign-in was for, or None if it is not a listing's
    listing(conn, state, orcid)     -> the pending submissions naming `orcid`, each with a ticket; None if the state
                                       is unknown, expired or used
    complete_ticket(conn, ticket, orcid) -> Outcome, as complete()
    cancel_ticket(conn, ticket, submissions_dir) -> Outcome: cancelled, or why not
    history(conn, orcid)            -> the rest of what `orcid` submitted, and the entries they guarantee
    open_session(conn, orcid, name) -> a sign-in session's token: Your submissions opens without signing in again
    session(conn, token)            -> (orcid, name) of a live session, or None;  close_session(conn, token)
    listing_for(conn, orcid, dir)   -> the pending submissions naming `orcid`, as listing(), for a live session
    attach(conn, path, dir, token=|ticket=) -> Outcome: the package of a submission waiting for it (design §4.4)

A submission is confirmed when the person who signs in with ORCID is its guarantor, the submission is still
pending, and the guarantor is within the limits of design §8. Confirmed submissions are published by the worker.
"""

import copy
import datetime as dt
import json
import secrets
import shutil
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from claimset.pages import FORMAT
from claimset.render import render
from claimset.validate import entry_of, study_of, with_verifiability

from . import cited, latex, limits, previews
from .publish import load_submission
from .submissions import CANCELLED, _sha256, check, duplicate, packaged_files, token_hash

#: How long a sign-in started from a consent page may take.
SIGNIN_WINDOW = dt.timedelta(minutes=30)


@dataclass
class Outcome:
    result: str            # confirmed | cancelled | attached | needs_package | wrong_person | not_pending | limit |
    message: str           # duplicate | unknown | not_waiting | not_package | invalid | different
    submission: str | None = None
    errors: list = field(default_factory=list)


def _guarantor(conn, token):
    return conn.execute(
        "SELECT g.submission_id, g.orcid, g.name, g.confirmed, s.state, s.kind, s.target, s.expires, s.file_name,"
        " s.published_id, s.detail FROM submission_guarantors g JOIN submissions s ON s.id = g.submission_id"
        " WHERE g.token_hash = %s", (token_hash(token),)).fetchone()


def page_context(conn, token, submissions_dir):
    """What the consent page shows: the submission's state and, while pending, the claims the guarantor answers
    for, as the reading view (plain text, made mechanically from the file)."""
    return _context_by_hash(conn, token_hash(token), submissions_dir)


def context_for(conn, submission, orcid, submissions_dir, now=None):
    """What the consent page shows, for a guarantor signed in (a live session) whom `submission` names and who has not
    confirmed it: the preview Your submissions links to (design §4.2), with a one-time `ticket` for its Confirm
    button while it waits. None otherwise."""
    row = conn.execute("SELECT token_hash FROM submission_guarantors WHERE submission_id = %s AND orcid = %s"
                       " AND confirmed IS NULL", (submission, orcid)).fetchone()
    ctx = _context_by_hash(conn, row[0], submissions_dir) if row else None
    if ctx is not None and ctx["state"] == "pending":
        ctx["ticket"] = _new_ticket(conn, submission, orcid, now or dt.datetime.now(dt.UTC))
    return ctx


def pending_file(conn, submission, orcid, submissions_dir):
    """The stored file of `submission` while it is pending and names `orcid`, not yet confirmed: what its preview's
    figures are served from (design §4.2). None otherwise. Unlike context_for, it makes no ticket."""
    row = conn.execute(
        "SELECT s.file_name FROM submission_guarantors g JOIN submissions s ON s.id = g.submission_id"
        " WHERE g.submission_id = %s AND g.orcid = %s AND g.confirmed IS NULL AND s.state = 'pending'",
        (submission, orcid)).fetchone()
    return str(Path(submissions_dir) / row[0]) if row and row[0] else None


def _new_ticket(conn, submission, orcid, now):
    """A one-time ticket for the Confirm and Cancel buttons of `submission`, bound to the iD signed in."""
    ticket = secrets.token_urlsafe(24)
    conn.execute("INSERT INTO confirm_tickets (ticket_hash, submission_id, orcid, expires) VALUES (%s, %s, %s, %s)",
                 (token_hash(ticket), submission, orcid, now + TICKET_WINDOW))
    return ticket


def _context_by_hash(conn, hash_, submissions_dir):
    row = conn.execute(
        "SELECT g.submission_id, g.orcid, g.name, g.confirmed, s.state, s.kind, s.target, s.expires, s.file_name,"
        " s.published_id, s.detail, s.waiting_package, s.report -> 'source', s.report -> 'removals', s.sha256"
        " FROM submission_guarantors g"
        " JOIN submissions s ON s.id = g.submission_id WHERE g.token_hash = %s", (hash_,)).fetchone()
    if row is None:
        return None
    (sid, orcid, name, confirmed, state, kind, target, expires, file_name, published, detail, waiting, src, rem,
     sha) = row
    ctx = {"submission": sid, "orcid": orcid, "name": name, "confirmed": confirmed is not None, "state": state,
           "kind": kind, "target": target, "expires": expires, "published": published, "detail": detail,
           "waiting_package": bool(waiting), "source": src if isinstance(src, dict) else None,
           "removals": [str(x) for x in rem] if isinstance(rem, list) else [], "sha256": sha}
    if state == "pending" and file_name:
        ctx["file"] = str(Path(submissions_dir) / file_name)       # the stored file: its package holds the figures
        # made once per file (previews.py): the platform's verifiability takes a full validation
        ctx.update(previews.kept(submissions_dir, sha, "page",
                                 lambda: _page_parts(Path(submissions_dir) / file_name, conn)))
    return ctx


def _page_parts(path, conn=None):
    """What the consent page and Your submissions show of a pending submission's file: as it will be published, the
    words of the claims and definitions it cites from other entries copied (cited.filled) when `conn` is given."""
    with tempfile.TemporaryDirectory() as tmp:
        doc, _ = load_submission(path, tmp)
    if conn is not None:
        doc = cited.filled(conn, doc)
    study, entry = study_of(doc), entry_of(doc)
    claims = {c.get("id"): c for c in doc.get("claims") or [] if isinstance(c, dict)}
    return dict(title=study.get("title", ""), licence=study.get("licence", ""),
                principal=[claims[c].get("statement", "") for c in study.get("contributions") or [] if c in claims],
                n_claims=len(claims), reading_view=render(doc), subfield=_subfield_line(doc),
                correction_reason=entry.get("correction_reason"), based_on=entry.get("based_on"),
                package_files=packaged_files(doc),
                doc=with_verifiability(doc))               # as it will be published, for the preview


def start(conn, token):
    """An OAuth state for a sign-in from this consent link, or None if the link is unknown or not pending."""
    row = _guarantor(conn, token)
    if row is None or row[4] != "pending":
        return None
    state = "c_" + secrets.token_urlsafe(24)     # a prefix of its own: an unprefixed random state could begin
    # with n_, l_ or m_ (1 in 1365) and the shared ORCID callback would take it for another kind of sign-in
    conn.execute("INSERT INTO consent_signins (state, token_hash) VALUES (%s, %s)", (state, token_hash(token)))
    return state


def complete(conn, state, orcid, now=None):
    """Finish a sign-in: confirm the submission if `orcid` is its guarantor's. Each state is used once."""
    now = now or dt.datetime.now(dt.UTC)
    with conn.transaction():
        row = conn.execute(
            "UPDATE consent_signins SET used = %s WHERE state = %s AND used IS NULL AND started > %s"
            " RETURNING token_hash", (now, state, now - SIGNIN_WINDOW)).fetchone()
        if row is None:
            return Outcome("unknown", "this sign-in has expired or was already used; open the consent link again")
        return _confirm(conn, row[0], orcid, now)


def _confirm(conn, token_hash_, orcid, now):
    """Confirm for the guarantor whose consent token has this hash, if `orcid` is theirs; inside a transaction."""
    g = conn.execute(
        "SELECT g.submission_id, g.orcid, s.state, s.kind, s.target, s.title_key, s.new_entry, s.expires,"
        " s.waiting_package FROM submission_guarantors g JOIN submissions s ON s.id = g.submission_id"
        " WHERE g.token_hash = %s FOR UPDATE OF s", (token_hash_,)).fetchone()
    sid, expected, sub_state, kind, target, key, new_entry, expires, waiting = g
    if orcid != expected:
        return Outcome("wrong_person", f"you signed in as {orcid}, but this claimset names {expected} as its "
                                       f"guarantor; only the guarantor can confirm it", sid)
    if sub_state != "pending":
        return Outcome("not_pending", f"this submission is {sub_state}", sid)
    if waiting:                                         # design §4.4: the package comes with the consent
        return Outcome("needs_package", "this submission waits for its package: attach the zip on the consent "
                                        "page first, then confirm", sid)
    over = limits.reached(conn, kind, orcid, target, now, exclude=sid)
    if over:                                            # the publication limits (design §8)
        why, from_, later = over
        if from_ <= expires:
            then = (f"You can confirm it from {limits.when(from_, now)}{later}, while its link is still valid "
                    f"(until {limits.when(expires, now)}).")
        else:
            then = (f"Its link expires before then, on {limits.when(expires, now)}: submit it again from "
                    f"{limits.when(from_, now)}{later}.")
        return Outcome("limit", f"This claimset can't be confirmed yet: the limit is reached.\n\n{why}\n\n{then}",
                       sid)
    same = None if kind != "new" or new_entry else duplicate(conn, key, [orcid], exclude=sid)
    if same:                                            # confirmed twice in one window (design §4.5)
        return Outcome("duplicate", f"this looks like an entry already on EntryLib or already confirmed: {same}", sid)
    conn.execute("UPDATE submission_guarantors SET confirmed = %s WHERE token_hash = %s", (now, token_hash_))
    remaining = conn.execute("SELECT count(*) FROM submission_guarantors WHERE submission_id = %s"
                             " AND confirmed IS NULL", (sid,)).fetchone()[0]
    if remaining == 0:
        conn.execute("UPDATE submissions SET state = 'confirmed' WHERE id = %s", (sid,))
    return Outcome("confirmed", "confirmed", sid)


#: How long the Confirm buttons of Your submissions stay valid.
TICKET_WINDOW = dt.timedelta(minutes=30)


#: The pages a listing sign-in is for, by the prefix of its OAuth state.
LISTINGS = {"l_": "confirm", "m_": "submissions"}


def start_listing(conn, now=None, kind="confirm"):
    """An OAuth state for a sign-in at /confirm or /submissions. Its prefix tells the shared ORCID callback whose
    it is."""
    prefix = next(p for p, k in LISTINGS.items() if k == kind)
    state = prefix + secrets.token_urlsafe(24)
    conn.execute("INSERT INTO confirm_signins (state, started) VALUES (%s, %s)",
                 (state, now or dt.datetime.now(dt.UTC)))
    return state


def listing_kind(state):
    return LISTINGS.get(state[:2]) if isinstance(state, str) else None


def is_listing_state(state):
    return listing_kind(state) is not None


def listing(conn, state, orcid, submissions_dir, now=None):
    """The pending submissions that name `orcid` as a guarantor not yet confirmed, newest first, each with what the
    consent page shows and a one-time `ticket` for its Confirm button. None if the sign-in is unknown or used."""
    now = now or dt.datetime.now(dt.UTC)
    if conn.execute("UPDATE confirm_signins SET used = %s WHERE state = %s AND used IS NULL AND started > %s"
                    " RETURNING state", (now, state, now - SIGNIN_WINDOW)).fetchone() is None:
        return None
    return listing_for(conn, orcid, submissions_dir, now)


def listing_for(conn, orcid, submissions_dir, now=None):
    """listing() for an iD already signed in (a live session): new tickets each time."""
    now = now or dt.datetime.now(dt.UTC)
    rows = conn.execute("SELECT g.submission_id FROM submission_guarantors g JOIN submissions s ON s.id ="
                        " g.submission_id WHERE g.orcid = %s AND g.confirmed IS NULL AND s.state = 'pending'"
                        " AND s.expires > %s ORDER BY s.received DESC", (orcid, now)).fetchall()
    out = []
    for (sid,) in rows:
        token_row = conn.execute("SELECT token_hash FROM submission_guarantors WHERE submission_id = %s"
                                 " AND orcid = %s", (sid, orcid)).fetchone()
        ctx = _context_by_hash(conn, token_row[0], submissions_dir)
        if ctx is None or ctx["state"] != "pending":
            continue
        out.append({**ctx, "ticket": _new_ticket(conn, sid, orcid, now)})
    return out


def complete_ticket(conn, ticket, orcid=None, now=None):
    """Confirm the submission behind a ticket from Your submissions: the ticket is bound to the iD that signed in."""
    now = now or dt.datetime.now(dt.UTC)
    with conn.transaction():
        row = _ticket(conn, ticket, now)
        if row is None:
            return Outcome("unknown", "this confirmation has expired or was already used; sign in again at "
                           "/submissions")
        sid, signed_in = row
        g = conn.execute("SELECT token_hash FROM submission_guarantors WHERE submission_id = %s AND orcid = %s",
                         (sid, signed_in)).fetchone()
        if g is None:
            return Outcome("wrong_person", "this submission does not name you as its guarantor", sid)
        return _confirm(conn, g[0], signed_in, now)


def _ticket(conn, ticket, now):
    """Use a ticket of Your submissions: (submission, the iD that signed in), or None if it is unknown, expired or
    used."""
    return conn.execute("UPDATE confirm_tickets SET used = %s WHERE ticket_hash = %s AND used IS NULL AND"
                        " expires > %s RETURNING submission_id, orcid", (now, token_hash(ticket or ""), now)
                        ).fetchone()


def cancel_ticket(conn, ticket, submissions_dir, now=None):
    """Cancel the submission behind a ticket (design §4.2 step 5): its guarantor no longer wants it. It is refused at
    once, its content deleted as on expiry; it then stops counting against the limits."""
    now = now or dt.datetime.now(dt.UTC)
    with conn.transaction():
        row = _ticket(conn, ticket, now)
        if row is None:
            return Outcome("unknown", "this button has expired or was already used; sign in again at /submissions")
        sid, signed_in = row
        if conn.execute("SELECT 1 FROM submission_guarantors WHERE submission_id = %s AND orcid = %s",
                        (sid, signed_in)).fetchone() is None:
            return Outcome("wrong_person", "this submission does not name you as its guarantor", sid)
        done = conn.execute("UPDATE submissions SET state = 'refused', file_name = NULL, title = NULL,"
                            " client_ip = NULL, title_key = NULL, detail = %s"
                            " WHERE id = %s AND state = 'pending' RETURNING id", (CANCELLED, sid)).fetchone()
        if done is None:
            state = conn.execute("SELECT state FROM submissions WHERE id = %s", (sid,)).fetchone()
            return Outcome("not_pending", f"this submission is {state[0] if state else 'gone'}", sid)
    for f in Path(submissions_dir).glob(f"{sid}.*"):
        f.unlink(missing_ok=True)
    return Outcome("cancelled", "cancelled", sid)


def history(conn, orcid, now=None, published_dir=None):
    """What /submissions shows besides the pending submissions waiting for `orcid`: {"others": submissions that wait
    for another guarantor or are being published, "closed": those closed in the last 14 days (with the reason),
    "published": the current version of every entry `orcid` guarantees, with its dates, its claims (all, and
    principal; assumptions aside), its score from the score file written with it (`published_dir`) and
    why it has no LaTeX draft (`no_draft`, latex.refusal; None when it has one)},
    each newest first."""
    now = now or dt.datetime.now(dt.UTC)
    rows = conn.execute(
        "SELECT s.id, s.state, s.kind, s.target, s.title, s.received, s.detail, s.published_id, g.confirmed"
        " FROM submissions s JOIN submission_guarantors g ON g.submission_id = s.id WHERE g.orcid = %s"
        " ORDER BY s.received DESC", (orcid,)).fetchall()
    keys = ("submission", "state", "kind", "target", "title", "received", "detail", "published_id", "confirmed")
    subs = [dict(zip(keys, r, strict=True)) for r in rows]
    published = conn.execute(
        "SELECT p.concept_id, p.current_version, p.title, p.status, p.updated, p.first_published, p.url_key,"
        " (SELECT count(*) FROM claims c WHERE c.concept_id = p.concept_id AND c.version = p.current_version"
        "  AND NOT c.is_assumption),"
        " (SELECT count(*) FROM claims c WHERE c.concept_id = p.concept_id AND c.version = p.current_version"
        "  AND NOT c.is_assumption AND c.role = 'principal'),"
        " (SELECT jsonb_strip_nulls(jsonb_build_object('schema_version', v.file->'schema_version',"
        "  'paper', v.file->'paper', 'study', v.file->'study', 'entry', v.file->'entry',"
        "  'artefacts', v.file->'artefacts')) FROM versions v"
        "  WHERE v.concept_id = p.concept_id AND v.version = p.current_version)"
        " FROM entries p WHERE %s = ANY(p.guarantors) ORDER BY p.updated DESC, p.concept_id DESC", (orcid,)).fetchall()
    return {"others": [x for x in subs if x["state"] in ("pending", "confirmed", "publishing") and
                       not (x["state"] == "pending" and x["confirmed"] is None)],
            "closed": [x for x in subs if x["state"] in ("refused", "expired")],
            "published": [dict(zip(("id", "version", "title", "status", "date", "first", "key", "claims",
                                    "principal"), r[:9], strict=True), score=_entry_score(published_dir, r[6], r[1]),
                               no_draft=latex.refusal(r[9] or {}))
                          for r in published],
            "named": named_in(conn, orcid)}


def _entry_score(published_dir, key, version):
    """{score, band} of a version of an entry, from its score file (indexer), or None."""
    if not published_dir:
        return None
    try:
        held = json.loads((Path(published_dir) / "p" / f"{key}@v{version}.score.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    whole = held.get("claimset") if isinstance(held, dict) else None
    return whole if isinstance(whole, dict) and whole.get("score") is not None else None


def _comparable(doc):
    """A claimset as the package must hold it: the artefacts' `version` of packaged files aside, which `claimset
    package` writes."""
    doc = copy.deepcopy(doc)
    for a in doc.get("artefacts") or []:
        if isinstance(a, dict) and a.get("uri") in packaged_files(doc):
            a.pop("version", None)
    return json.dumps(doc, sort_keys=True, ensure_ascii=False)


def attach(conn, upload, submissions_dir, *, token=None, ticket=None, now=None):
    """Attach the package of a submission waiting for it (design §4.4), by its consent link (`token`) or by a ticket
    of Your submissions (not used up: its Confirm button still works). The package is checked as an upload, and
    must hold the claimset submitted; it then replaces the claimset file."""
    now = now or dt.datetime.now(dt.UTC)
    with conn.transaction():
        if token is not None:
            row = conn.execute("SELECT submission_id FROM submission_guarantors WHERE token_hash = %s",
                               (token_hash(token),)).fetchone()
        else:
            row = conn.execute("SELECT submission_id FROM confirm_tickets WHERE ticket_hash = %s AND used IS NULL"
                               " AND expires > %s", (token_hash(ticket or ""), now)).fetchone()
        if row is None:
            return Outcome("unknown", "this link has expired or is not valid")
        sid = row[0]
        sub = conn.execute("SELECT state, waiting_package, file_name FROM submissions WHERE id = %s FOR UPDATE",
                           (sid,)).fetchone()
        if sub[0] != "pending":
            return Outcome("not_pending", f"this submission is {sub[0]}", sid)
        if not sub[1]:
            return Outcome("not_waiting", "this submission already has its package", sid)
        if not zipfile.is_zipfile(upload):
            return Outcome("not_package", "attach the package: the zip that `claimset package` builds, holding the "
                                          "claimset and the files its artefacts name", sid)
        result = check(upload, conn=conn, current=False)       # taken already, perhaps under an older version
        if not result.ok:
            return Outcome("invalid", f"the package is not valid: {len(result.errors)} error(s)", sid,
                           result.errors)
        stored = Path(submissions_dir) / sub[2]
        if _comparable(json.loads(stored.read_text(encoding="utf-8"))) != _comparable(result.doc):
            return Outcome("different", "the package holds another claimset than the one submitted: attach the "
                                        "package built from the claimset that was submitted", sid)
        target = Path(submissions_dir) / f"{sid}.zip"
        shutil.copyfile(upload, target)
        conn.execute("UPDATE submissions SET file_name = %s, sha256 = %s, size = %s, report = %s,"
                     " waiting_package = false WHERE id = %s",
                     (target.name, _sha256(target), target.stat().st_size, json.dumps(result.as_json()), sid))
    if stored != target:
        stored.unlink(missing_ok=True)
    return Outcome("attached", "the package is attached; you can now confirm", sid)


def forget_old(conn, now=None):
    """Delete /confirm sign-ins and tickets older than a day, and sign-in sessions once they end."""
    now = now or dt.datetime.now(dt.UTC)
    cutoff = now - dt.timedelta(days=1)
    conn.execute("DELETE FROM confirm_signins WHERE started < %s", (cutoff,))
    conn.execute("DELETE FROM confirm_tickets WHERE expires < %s", (cutoff,))
    conn.execute("DELETE FROM signin_sessions WHERE expires < %s", (now,))


#: How long a sign-in lasts for Your submissions: a working day.
SESSION_LENGTH = dt.timedelta(hours=8)


def open_session(conn, orcid, name=None, now=None):
    """A session for the iD that just signed in with ORCID: the token for its cookie (only its hash is kept)."""
    now = now or dt.datetime.now(dt.UTC)
    token = secrets.token_urlsafe(32)
    conn.execute("INSERT INTO signin_sessions (token_hash, orcid, name, started, expires) VALUES (%s, %s, %s, %s, %s)",
                 (token_hash(token), orcid, name, now, now + SESSION_LENGTH))
    return token


def session(conn, token, now=None):
    """(orcid, name) of the live session with this token, or None."""
    if not token:
        return None
    row = conn.execute("SELECT orcid, name FROM signin_sessions WHERE token_hash = %s AND expires > %s",
                       (token_hash(token), now or dt.datetime.now(dt.UTC))).fetchone()
    return (row[0], row[1]) if row else None


def close_session(conn, token):
    if token:
        conn.execute("DELETE FROM signin_sessions WHERE token_hash = %s", (token_hash(token),))


def _subfield_line(doc):
    """What the guarantor is told about the subfield: the one the submission proposes, or that it is assigned."""
    from .publish import proposed_subfield
    sub = proposed_subfield(doc)
    if sub:
        return (f"{FORMAT.subfield_name(sub)} (proposed by the submission; "
                f"by confirming you approve it. To change it, submit again with another subfield)")
    return ("assigned at publication by EntryLib's classifier; to choose it, propose study.classification.subfield "
            "(paper.classification.subfield in a claimset of version 0.46 or earlier; an OpenAlex subfield) and "
            "submit again")


#: The longest note a named person may add to what they say of an entry (plain text, shown escaped).
NOTE_LENGTH = 300


def named_in(conn, orcid):
    """The entries whose current version names `orcid` (not as guarantor; design §4.5, Taking over), newest first:
    [{"id", "title", "key", "version", "positions", "credit_roles", "said"}]: how the file lists them, and what they
    said of it ({"state", "credit_roles", "note", "recorded"}, or None)."""
    rows = conn.execute(
        "SELECT p.concept_id, p.title, p.url_key, p.current_version, v.file->'contributors', c.state, c.credit_roles,"
        " c.note, c.recorded FROM entries p JOIN versions v ON v.concept_id = p.concept_id"
        " AND v.version = p.current_version"
        " LEFT JOIN named_confirmations c ON c.concept_id = p.concept_id AND c.orcid = %s"
        " WHERE %s = ANY(p.named) ORDER BY p.updated DESC, p.concept_id DESC", (orcid, orcid)).fetchall()
    out = []
    for concept, title, key, version, people, state, roles, note, recorded in rows:
        me = next((c for c in people or [] if isinstance(c, dict) and c.get("orcid") == orcid), {})
        out.append({"id": concept, "title": title, "key": key, "version": version,
                    "positions": [p for p in me.get("positions") or [] if isinstance(p, str)],
                    "credit_roles": [r for r in me.get("credit_roles") or [] if isinstance(r, str)],
                    "said": ({"state": state, "credit_roles": list(roles or []), "note": note, "recorded": recorded}
                             if state else None)})
    return out


def say(conn, orcid, concept, state, credit_roles=(), note=None, now=None):
    """Record what a named person says of an entry that names them in its current version: `confirmed` (with the
    CRediT roles they give, among latex.CREDIT's, and a note of at most NOTE_LENGTH characters), `declined` (they did
    not take part), or None (withdraw what they said). Returns False when the entry does not name them."""
    from .latex import CREDIT
    named = conn.execute("SELECT 1 FROM entries WHERE concept_id = %s AND %s = ANY(named)",
                         (concept, orcid)).fetchone()
    if not named:
        return False
    if state is None:
        conn.execute("DELETE FROM named_confirmations WHERE concept_id = %s AND orcid = %s", (concept, orcid))
        return True
    roles = [r for r in dict.fromkeys(credit_roles) if r in CREDIT] if state == "confirmed" else []
    note = " ".join(str(note or "").split())[:NOTE_LENGTH] or None
    conn.execute("INSERT INTO named_confirmations (concept_id, orcid, state, credit_roles, note, recorded)"
                 " VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (concept_id, orcid) DO UPDATE SET state ="
                 " EXCLUDED.state, credit_roles = EXCLUDED.credit_roles, note = EXCLUDED.note,"
                 " recorded = EXCLUDED.recorded",
                 (concept, orcid, state, roles, note, now or dt.datetime.now(dt.UTC)))
    return True


def said_of(conn, concept):
    """{orcid: {"state", "credit_roles", "note"}} for the people who said something of the entry and are still named
    by its current version: what its page shows beside their names."""
    rows = conn.execute("SELECT c.orcid, c.state, c.credit_roles, c.note FROM named_confirmations c"
                        " JOIN entries p ON p.concept_id = c.concept_id AND c.orcid = ANY(p.named)"
                        " WHERE c.concept_id = %s", (concept,)).fetchall()
    return {r[0]: {"state": r[1], "credit_roles": list(r[2] or []), "note": r[3]} for r in rows}
