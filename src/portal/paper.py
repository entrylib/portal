"""The paper view of a claimset (design §7.4, *Paper view*): the same file as the record page, set out as a paper.

The record page lists a claimset's objects by kind: definitions, claims, evidence. A reader who wants the argument
reads the paper view: the claims in the paper's order (a proved claim after the claims its proof uses), each with the
terms it is the first to use, its name, its plain summary, its statement, and under the statement what supports it
(the proof in steps, or the figures and the rows it cites); beside
a claim, the other claims of the paper that bear on it, with the observations their relation names. What the record
holds of a claim besides (its plan, its checks, its score) is one click away, and everything else is on the record
page, which the view links to.

    render(doc, record, file_url=None, ref_text=None, number=None, scores=None, claim_url=None)
        -> {"sections": [(id, title, count, html)], "extra": html}

Nothing here decides what a field means: the view reads the fields the claimset format defines (`name`, `summary`,
`symbol`, a relation's `results`, a figure's `shows`), and a file without them is shown without them. Everything
taken from the file is escaped.
"""

import re

from claimset.render import DIGITS

from . import page as pageview
from . import score_html
from . import text as textview
from .page import esc

#: A formula, a term mark or code: claim IDs inside them are left alone.
SEGMENT = re.compile(r"\$\$.+?\$\$|\$[^$\s][^$]*?\$|\\\(.+?\\\)|\[\[[^\]]+\]\]|`[^`]+`", re.S)
CLAIM_REF = re.compile(r"\bC\d+\b")
#: The mark of a statement's part, (a), (b), … (claimset §8 rule 11).
PART = re.compile(r"(?:(?<=[\s:;.])|^)\(([a-h])\)\s")
#: How a claim's support is named in its heading, the first of its kinds that is listed here.
SUPPORT_WORDS = (("formal_proof", "proved"), ("empirical_quant", "evidence"), ("empirical_qual", "evidence"),
                 ("empirical_obs", "evidence"), ("simulation", "simulation"), ("demonstration", "demonstration"),
                 ("argument", "argued"), ("cited", "from earlier work"), ("consensus", "established knowledge"),
                 ("expert_judgement", "judgement"))
#: The heading of the claims that a paper with sections places in none of them.
OTHER_CLAIMS = "Other claims"

#: What the paper view calls a claim that exists to check the paper's other claims by computation: one with
#: computed support, not a principal claim, whose relations to claims of the paper are all `supports` (design §7.4).
NUMERICAL_CHECK = "Numerical check"
COMPUTED = {"simulation", "empirical_quant"}

#: A relation to another claim of the paper, read from that claim's side.
INCOMING = {"supports": "Supported by", "qualifies": "Qualified by", "explains": "Explained by",
            "contradicts": "Contradicted by", "refines": "Refined by",
            "disputes_evidence": "Its evidence is disputed by"}
RELATION = {"supports": "Supports", "contradicts": "Contradicts", "extends": "Extends", "refines": "Refines",
            "replicates": "Repeats", "fails_to_replicate": "Does not repeat", "supersedes": "Supersedes",
            "addresses": "Answers", "explains": "Explains", "qualifies": "Qualifies",
            "disputes_evidence": "Disputes the evidence of"}
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December")
#: The most figures shown under a claim; the rest open in the viewer.
SHOWN_FIGURES = 4


def _dicts(x):
    return [y for y in x if isinstance(y, dict)] if isinstance(x, list) else []


def _strs(x):
    return [y for y in x if isinstance(y, str)] if isinstance(x, list) else []


def _number_of(cid):
    m = re.search(r"\d+", cid)
    return int(m.group(0)) if m else 0


def _day(ts):
    try:
        y, m, d = str(ts)[:10].split("-")
        return f"{int(d)} {MONTHS[int(m) - 1]} {y}"
    except (ValueError, IndexError):
        return esc(str(ts))


#: The mark of a claim or a term the authors chose as one of the paper's highlights (spec §3.1).
KEY_CLAIM, KEY_TERM = "key claim", "key term"


class _View:
    def __init__(self, doc, record, P, scores, claim_url=None):
        self.doc, self.record, self.P, self.claim_url = doc, record, P, claim_url
        self.claims = {c["id"]: c for c in P.claims}
        self.evidence = {e["id"]: e for e in P.evidence}
        self.defs = {d["id"]: d for d in P.defs}
        self.arts = {a["id"]: a for a in P.artefacts}
        self.refs = {b["id"]: b for b in P.refs}
        self.warrants = {w["id"]: w for w in P.warrants}
        self.people = {c["id"]: c for c in _dicts(doc.get("contributors")) if isinstance(c.get("id"), str)}
        self.all_scores = scores
        self.scores = (scores or {}).get("claims") if isinstance(scores, dict) else None
        self.shown = [cid for cid in self.order() if not P.is_assumption(self.claims[cid])]
        # the sections the paper is read in (claimset §3.1): theirs is then the order, and what they leave out
        # follows under a heading of its own
        self.parts = self.sections()
        if self.parts:
            self.shown = [cid for _t, cids in self.parts for cid in cids]
        self.assumed = [c["id"] for c in P.claims if P.is_assumption(c)]
        self.galleries, self.panels, self.tables_shown = {}, [], set()
        # what the authors chose as the paper's highlights (spec §3.1): marked where it stands, not listed apart
        self.key = set(_strs((doc.get("paper") or {}).get("highlights")))
        self.introduced = []                                # the definitions shown so far, each before its first use
        # what bears on a claim from the paper's other claims: {target: [(claim, relation)]}
        self.incoming = {}
        for c in P.claims:
            for r in _dicts(c.get("relations")):
                if r.get("id_type") == "local" and r.get("target") in self.claims and r["target"] != c["id"]:
                    self.incoming.setdefault(r["target"], []).append((c, r))

    # ---------- order ----------
    def proof(self, c):
        """The evidence that holds a claim's proof in steps, or None."""
        for sp in _dicts(c.get("support")):
            e = self.evidence.get(sp.get("evidence")) if isinstance(sp.get("evidence"), str) else None
            if sp.get("kind") == "formal_proof" and e is not None and _dicts(e.get("steps")):
                return e
        return None

    def needs(self, c):
        """The claims a proved claim comes after: those it depends on and those its proof uses. A claim without a
        proof keeps its place: a finding stands before the checks it rests on, as its authors numbered them."""
        e = self.proof(c)
        if e is None:
            return []
        out = _strs(c.get("depends_on"))
        for st in _dicts(e.get("steps")):
            out += [b for b in _strs(st.get("by")) if b in self.claims]
        return sorted({x for x in out if x in self.claims and x != c["id"]}, key=_number_of)

    def order(self):
        """Reading order: the paper's own, by ID, except that a proved claim comes after the claims its proof
        needs."""
        done, seen = [], set()

        def visit(cid):
            if cid in seen:
                return
            seen.add(cid)
            for n in self.needs(self.claims[cid]):
                visit(n)
            done.append(cid)
        for cid in sorted(self.claims, key=_number_of):
            visit(cid)
        return done

    def sections(self):
        """[(title, [claim IDs])] from `paper.sections`: the claims of each that the page shows (a claim once, no
        assumption), then the claims no section holds, under OTHER_CLAIMS. [] for a paper without sections."""
        given = (self.doc.get("paper") or {}).get("sections")
        out, placed = [], set()
        for sec in given if isinstance(given, list) else []:
            if not isinstance(sec, dict) or not isinstance(sec.get("title"), str) or not sec["title"].strip():
                continue
            cids = [c for c in _strs(sec.get("claims")) if c in self.shown and c not in placed]
            cids = list(dict.fromkeys(cids))
            if cids:
                placed.update(cids)
                out.append((" ".join(sec["title"].split()), cids))
        left = [c for c in self.shown if c not in placed]
        if out and left:
            out.append((OTHER_CLAIMS, left))
        return out

    # ---------- text ----------
    def name(self, cid):
        n = self.claims.get(cid, {}).get("name")
        return " ".join(n.split()) if isinstance(n, str) and n.strip() else ""

    def xref(self, cid, cap=True, bare=False):
        shown = cid if bare else ("Claim " if cap else "claim ") + cid
        title = f' title="{esc(textview.readable(self.name(cid)))}"' if self.name(cid) else ""
        return f'<a class="pv-xref" href="#{esc(cid)}"{title}>{esc(shown)}</a>'

    def step(self, s):
        """A proof step's statement: a formula written without $…$ as a formula (page.bare_formula), else as text."""
        return self.P.step(s) if pageview.bare_formula(s) else self.text(s)

    def text(self, s, foreign=None, this=None):
        """A text of the file as the record page writes it (terms, formulae, code), with each ID of a claim of this
        paper as a link that names it: "claim C3". `foreign`: the ID, in this text, of a cited paper's claim;
        `this`: the claim the text stands under, written "this claim"."""
        if not isinstance(s, str):
            return esc(s)
        spans = [(m.start(), m.end()) for m in SEGMENT.finditer(s)]
        out, last = [], 0
        for m in CLAIM_REF.finditer(s):
            cid = m.group(0)
            if cid == foreign or cid not in self.claims or any(a <= m.start() < b for a, b in spans):
                continue
            before = s[:m.start()].rstrip()
            cap = not before or before[-1] in ".∎"
            if cid == this:
                out.append(s[last:m.start()] + ("This claim" if cap else "this claim"))
            else:
                out.append(s[last:m.start()] + f"\x00{cid}{'U' if cap else 'l'}\x00")
            last = m.end()
        out.append(s[last:])
        html = self.P.text("".join(out))
        return re.sub("\x00(C\\d+)([Ul])\x00", lambda m: self.xref(m.group(1), cap=m.group(2) == "U"), html)

    def statement(self, s):
        """A statement; its parts (a), (b), … as a list (claimset §8 rule 11)."""
        if not isinstance(s, str):
            return ""
        spans = [(m.start(), m.end()) for m in SEGMENT.finditer(s)]
        marks, want = [], "a"
        for m in PART.finditer(s):
            if m.group(1) == want and not any(a <= m.start() < b for a, b in spans):
                marks.append(m)
                want = chr(ord(want) + 1)
        if len(marks) < 2:
            return f'<p class="pv-statement">{self.text(s)}</p>'
        items = []
        for i, m in enumerate(marks):
            end = marks[i + 1].start() if i + 1 < len(marks) else len(s)
            part = s[m.end():end].strip().rstrip(";")
            items.append(f'<li><span class="pv-mark">({m.group(1)})</span>'
                         f'<span class="pv-part">{self.text(part[:1].upper() + part[1:])}</span></li>')
        lead = s[:marks[0].start()].strip()
        return ((f'<p class="pv-statement">{self.text(lead)}</p>' if lead else "")
                + f'<ol class="pv-parts">{"".join(items)}</ol>')

    # ---------- figures and tables ----------
    def figures(self, e, named=None):
        """The figures of an evidence object that can be shown; with `named` (references to its observations), those
        whose `shows` names one of them or its table."""
        figs = [a for a in self.P.figures_of(e) if self.P.image_src(a)]
        if named:
            wanted = set(named) | {".".join(x.split(".")[:2]) for x in named if x.count(".") == 2}
            figs = [a for a in figs if wanted & set(_strs(a.get("shows")))]
        return figs

    def caption(self, a):
        return (f'<span class="cs-id">{esc(a["id"])}</span> '
                f'{self.text(a.get("description") or a.get("uri") or a["id"])}')

    def gallery(self, gid, figs):
        """The figures a viewer steps through, written once in the page; the id of the set."""
        if gid not in self.galleries:
            self.galleries[gid] = ('<ol class="pv-gallery" id="' + esc(gid) + '" hidden>' + "".join(
                f'<li data-src="{esc(self.P.image_src(a))}">{self.caption(a)}</li>' for a in figs) + "</ol>")
        return gid

    def figure(self, a, gid, i):
        src = self.P.image_src(a)
        return (f'<figure class="cs-figure"><a href="{esc(src)}" data-gallery="{esc(gid)}" data-i="{i}">'
                f'<img src="{esc(src)}" alt="{esc(pageview._first_sentence(a.get("description") or ""))}" '
                f'loading="lazy"></a><figcaption>{self.caption(a)}</figcaption></figure>')

    def rows(self, e, t, only):
        """A table with the rows named in `only` alone, without IDs of its own (it may stand twice in a page)."""
        P, eid = self.P, e["id"]
        head = [P.term(x) for x in t.get("row_labels") or []] + [P.column(c) for c in t.get("columns") or []]
        body = []
        for r in _dicts(t.get("rows")):
            if f"{eid}.{t.get('id')}.{r.get('id')}" in only:
                body.append("<tr>" + "".join(f'<th scope="row">{P.term(x)}</th>' for x in r.get("label") or [])
                            + "".join(pageview._cell(P, v) for v in r.get("values") or []) + "</tr>")
        return (f'<div class="cs-table"><table><caption>{esc(eid)}.{esc(t.get("id"))} · '
                f'{self.text(t.get("description", ""))}</caption><thead><tr>'
                + "".join(f'<th scope="col">{h}</th>' for h in head) + "</tr></thead><tbody>"
                + "".join(body) + "</tbody></table></div>")

    def named_rows(self, e, named, cited):
        """The rows a list of references names: a row itself; of a whole table, the rows `cited` holds of it, or all."""
        rows = set()
        for ref in named:
            parts = ref.split(".")
            if len(parts) == 3:
                rows.add(ref)
            elif len(parts) == 2:
                t = next((t for t in _dicts(e.get("tables")) if t.get("id") == parts[1]), None)
                if t is not None:
                    own = [x for x in cited if x.startswith(ref + ".")]
                    rows |= set(own or [f"{ref}.{r.get('id')}" for r in _dicts(t.get("rows"))])
        return rows

    # ---------- what supports a claim ----------
    def proof_block(self, e):
        steps = _dicts(e.get("steps"))
        end = ""
        if steps[-1].get("rule") == "conclusion" and len(steps) > 1:
            end = (f'<p class="pv-qed">{self.step(steps[-1].get("statement", ""))} '
                   f'<span class="pv-end" aria-label="end of proof">∎</span></p>')
            steps = steps[:-1]
        items = []
        for st in steps:
            s = st.get("statement", "")
            by = [b for b in _strs(st.get("by")) if b in self.claims and not re.search(rf"\b{b}\b", str(s))]
            tail = f' <span class="pv-by">(by {", ".join(self.xref(b, cap=False) for b in by)})</span>' if by else ""
            items.append(f"<li>{self.step(s)}{tail}</li>")
        if not end:
            items[-1] = items[-1][:-5] + ' <span class="pv-end" aria-label="end of proof">∎</span></li>'
        n = len(_dicts(e.get("steps")))
        return (f'<details class="pv-proof"><summary><span class="pv-proof-word">Proof</span> '
                f'<span class="pv-count">{n} step{"s" if n != 1 else ""}</span></summary>'
                f'<ol class="pv-steps">{"".join(items)}</ol>{end}</details>')

    def evidence_block(self, c, sp, e):
        """The observations a support entry cites, with the figures that show them; the whole of the evidence is on
        the record page."""
        P, eid, out = self.P, e["id"], []
        cited = _strs(sp.get("results"))
        figs = self.figures(e, cited) or self.figures(e)
        every = self.figures(e)
        if figs:
            gid = self.gallery(f"gal-{eid}", every)
            shown = figs[:SHOWN_FIGURES]
            many = " cs-figures-many" if len(shown) > 1 else ""
            out.append(f'<div class="cs-figures{many}">'
                       + "".join(self.figure(a, gid, every.index(a)) for a in shown) + "</div>")
            if len(every) > len(shown):
                out.append(f'<p class="pv-more"><a href="{esc(self.record)}#{esc(eid)}" data-gallery="{esc(gid)}" '
                           f'data-i="0">View all {len(every)} figures</a></p>')
        if e.get("estimate") is not None and not cited:
            out.append(f'<p>{esc(e.get("estimand", ""))} = {esc(pageview._num(e["estimate"]))} '
                       f'{esc(pageview._uncertainty(e.get("uncertainty")))} '
                       f'{esc(pageview._interval(e.get("interval")))}</p>')
        wanted = {x.split(".")[1] for x in cited if x.startswith(eid + ".") and x.count(".") >= 1}
        results = [r for r in _dicts(e.get("results")) if r.get("id") in wanted]
        if results:
            out.append('<ul class="cs-results">' + "".join(pageview._result(P, e, r, ids=False) for r in results)
                       + "</ul>")
        for t in _dicts(e.get("tables")):
            if t.get("id") in wanted:
                key = f"{eid}.{t.get('id')}"
                if key in self.tables_shown:
                    out.append(f'<p class="pv-more">Table {esc(key)}: <a href="#{esc(key)}">shown above</a>.</p>')
                else:
                    self.tables_shown.add(key)
                    # open only when small and of the claim's main evidence (design §7.4, *Tables*)
                    out.append(pageview._table(P, eid, t, main=pageview.main_evidence(c) == eid))
        out.append(f'<p class="pv-more">Everything recorded for this evidence: '
                   f'<a href="{esc(self.record)}#{esc(eid)}">{esc(eid)} in the record</a>.</p>')
        return '<div class="pv-evidence"><p class="pv-label">Evidence</p>' + "".join(out) + "</div>"

    def support(self, c):
        """Under a statement: its proof, its evidence, its argument, the work it rests on."""
        out, proof = [], self.proof(c)
        if proof is not None:
            out.append(self.proof_block(proof))
        checked = []
        for sp in _dicts(c.get("support")):
            kind = sp.get("kind")
            e = self.evidence.get(sp.get("evidence")) if isinstance(sp.get("evidence"), str) else None
            if e is not None and e is not proof:
                if proof is not None:                       # beside a proof, other evidence is a check of it
                    checked.append(f'<a href="{esc(self.record)}#{esc(e["id"])}">{esc(e["id"])}</a>')
                else:
                    out.append(self.evidence_block(c, sp, e))
            elif kind == "cited":
                rid = sp.get("reference")
                where = (self.P.ref(rid, sp.get("locator")) if rid in self.refs
                         else esc(pageview._s(sp.get("target") or "")))
                out.append(f'<p class="pv-rests"><span class="pv-label">Rests on</span> {where}</p>')
            elif kind == "argument":
                w = self.warrants.get(sp.get("warrant") or c.get("warrant"))
                if w is not None:
                    out.append(f'<details class="pv-proof"><summary><span class="pv-proof-word">Argument</span>'
                               f'</summary><p>{self.text(w.get("text", ""))}</p></details>')
        if checked:
            out.append(f'<p class="pv-more">Its formulae were also checked on numbers: {", ".join(checked)} in the '
                       f'record.</p>')
        return "".join(out)

    def beside(self, c):
        """The paper's other claims that bear on this one: with the observations their relation names, a box with
        the figures that show them and the rows or results; otherwise a line."""
        boxes, lines = [], []
        for by, r in self.incoming.get(c["id"], []):
            word = INCOMING.get(r.get("type"), pageview._s(r.get("type")).replace("_", " "))
            note = self.text(r.get("note") or "", this=c["id"])
            named = _strs(r.get("results"))
            # the evidence the named observations are of: the claim's own, by the first one's ID (claimset rule 104)
            first = named[0].split(".")[0] if named else None
            sp = next((x for x in _dicts(by.get("support")) if first and x.get("evidence") == first), None) or next(
                (x for x in _dicts(by.get("support")) if x.get("evidence") in self.evidence), None)
            e = self.evidence.get(sp["evidence"]) if sp else None
            figs = self.figures(e, named) if e is not None and named else []
            rows = self.named_rows(e, named, _strs(sp.get("results"))) if e is not None and named else set()
            found = [x for x in _dicts(e.get("results")) if f"{e['id']}.{x.get('id')}" in named] if (
                e is not None and named) else []                       # results recorded one by one, not in a table
            if not figs and not rows and not found:
                lines.append(f'<li><span class="pv-rel">{esc(word)} {self.xref(by["id"], cap=False)}.</span> '
                             f'{note}</li>')
                continue
            links = []
            thumb = ""
            if figs:
                gid = self.gallery(f"gal-{c['id']}-{by['id']}", figs)
                src = self.P.image_src(figs[0])
                thumb = (f'<a class="pv-thumb" href="{esc(src)}" data-gallery="{esc(gid)}" data-i="0" '
                         f'aria-label="Open the figures"><img src="{esc(src)}" alt="" loading="lazy"></a>')
                links.append(f'<a href="{esc(src)}" data-gallery="{esc(gid)}" data-i="0">{len(figs)} '
                             f'figure{"s" if len(figs) != 1 else ""}</a>')
            if rows or found:
                pid = f"rows-{c['id']}-{by['id']}"
                tables = [t for t in _dicts(e.get("tables"))
                          if any(f"{e['id']}.{t.get('id')}.{x.get('id')}" in rows for x in _dicts(t.get("rows")))]
                listed = ('<ul class="cs-results">' + "".join(
                    pageview._result(self.P, e, x, ids=False) for x in found) + "</ul>") if found else ""
                self.panels.append(f'<template id="{esc(pid)}">'
                                   + "".join(self.rows(e, t, rows) for t in tables) + listed
                                   + f'<p><a href="#{esc(by["id"])}">{"The tables" if tables else "The results"} in '
                                     f'full, under claim {esc(by["id"])}</a></p></template>')
                n = len(rows) + len(found)
                what = "result" if found else "table row"
                links.append(f'<a href="#{esc(by["id"])}" data-rows="{esc(pid)}">{n} {what}'
                             f'{"s" if n != 1 else ""}</a>')
            links.append(self.xref(by["id"]))
            boxes.append(f'<div class="pv-beside{"" if thumb else " pv-beside-plain"}">{thumb}<div>'
                         f'<p class="pv-label">{esc(word)} {esc(self.called(by).lower() + " " + by["id"])}</p>'
                         f'<p>{note}</p>'
                         f'<p class="pv-links">{" · ".join(links)}</p></div></div>')
        more = (f'<div class="pv-remarks"><p class="pv-label">Elsewhere in this paper</p><ul>{"".join(lines)}</ul>'
                f'</div>') if lines else ""
        return "".join(boxes) + more

    def remarks(self, c):
        """What the claim's relations say of earlier work and of the paper's other claims."""
        items = []
        for r in _dicts(c.get("relations")):
            word = RELATION.get(r.get("type"), pageview._s(r.get("type")).replace("_", " ").capitalize())
            note = r.get("note") or ""
            if r.get("id_type") == "local" and r.get("target") in self.claims:
                items.append(f'<li><span class="pv-rel">{esc(word)} {self.xref(r["target"], cap=False)}.</span> '
                             f'{self.text(note)}</li>')
                continue
            rid = r.get("reference")
            b = self.refs.get(rid) if isinstance(rid, str) else None
            if b is not None:
                target = b.get("target") if isinstance(b.get("target"), str) else ""
                foreign = target.split("#")[1] if b.get("id_type") == "claimset" and "#" in target else None
                where = self.P.ref(rid, r.get("locator"))
                items.append(f'<li><span class="pv-rel">{esc(word)} {where}.</span> {self.text(note, foreign)}</li>')
            else:
                shown = esc(pageview._s(r.get("target") or ""))
                items.append(f'<li><span class="pv-rel">{esc(word)} {shown}.</span> {self.text(note)}</li>')
        if not items:
            return ""
        return (f'<div class="pv-remarks"><p class="pv-label">Earlier work and other claims</p>'
                f'<ul>{"".join(items)}</ul></div>')

    # ---------- the record of a claim ----------
    def who(self, pid):
        p = self.people.get(pid, {})
        if p.get("type") == "agent":
            named = pageview.model_names(p, self.doc.get("models"))
            return " and ".join(named) if named else (
                "an AI agent" + (f" ({p['label']})" if isinstance(p.get("label"), str) else ""))
        return pageview._s(p.get("name") or pid)

    def record_fold(self, c):
        cid, line, rows = c["id"], [], []
        kinds = [sp.get("kind") for sp in _dicts(c.get("support"))]
        if self.proof(c) is not None:
            line.append("Proved")
            last = {}
            for ch in _dicts(c.get("checks")):
                if isinstance(ch.get("by"), str):
                    last[ch["by"]] = ch
            for pid, ch in last.items():
                if ch.get("outcome") == "confirmed":
                    agent = self.people.get(pid, {}).get("type") == "agent"
                    named = pageview.model_names(self.people[pid], self.doc.get("models")) if agent else []
                    line.append(f"checked independently by {esc(' and '.join(named))}" if named
                                else "checked independently by an AI agent" if agent
                                else f"confirmed by {esc(self.who(pid))}")
        plan = c.get("test") if isinstance(c.get("test"), dict) else c.get("estimate") if isinstance(
            c.get("estimate"), dict) else None
        if c.get("planning") in ("confirmatory", "confirmatory_with_deviations"):
            line.append("tested as planned" if c["planning"] == "confirmatory"
                        else "tested, with deviations from its plan")
        elif c.get("planning") == "planned_estimate":
            line.append("estimated as planned")
        elif c.get("planning") == "exploratory":
            line.append("exploratory")
        strengths = [f"{a.get('strength')} support, by its {a.get('by')}" for a in _dicts(c.get("assessments"))
                     if a.get("strength")]
        line += [esc(s) for s in strengths]
        if plan and plan.get("lab_plan"):
            what = "Test" if isinstance(c.get("test"), dict) else "Estimate"
            when = f", recorded {_day(c['planned_at'])}" if c.get("planned_at") else ""
            rows.append(("Plan", f"{what} planned in lab plan {esc(plan['lab_plan'])}{when}"))
        ev = [f'<a href="{esc(self.record)}#{esc(sp["evidence"])}">Evidence {esc(sp["evidence"])}</a>'
              for sp in _dicts(c.get("support")) if isinstance(sp.get("evidence"), str)]
        if not ev and kinds:
            rows.append(("Support", esc(", ".join(pageview._s(k).replace("_", " ") for k in kinds if k))))
        for ch in _dicts(c.get("checks")):
            res = f" <i>{self.text(ch['resolution'])}</i>" if isinstance(ch.get("resolution"), str) else ""
            rows.append((f"Check: {esc(pageview._s(ch.get('outcome')))}",
                         f"By {esc(self.who(ch.get('by')))}"
                         + (f", {esc(ch['extent'])}" if isinstance(ch.get("extent"), str) else "")
                         + f". {self.text(pageview._s(ch.get('notes') or ''))}{res}"))     # its formulae as formulae
        if isinstance(c.get("scope"), dict) and c["scope"]:
            rows.append(("Scope", self.text(pageview._scope(c["scope"]))))        # its formulae as formulae
        lims = [x for x in _strs(c.get("limitations")) if x in self.P.by_id]
        if lims:
            rows.append(("Limitations", ", ".join(f'<a href="#{esc(x)}">{esc(x)}</a>' for x in lims)))
        sc = self.scores.get(cid) if isinstance(self.scores, dict) else None
        if isinstance(sc, dict) and sc.get("score") is not None:
            # the number opens the claim's breakdown (the Score section's, as a pop-up)
            rows.append(("Support score", f"{score_html.badge(self.all_scores, cid, small=True)} of 100"))
        # one line of links (design §7.4, *A leaner paper page*): the claim's ID, type and role are its heading's
        # and tags', and the score's caption is the panel's
        links = [f'<a href="{esc(self.record)}#{esc(cid)}">On the record page</a>'] + ev
        own = self.claim_url(cid) if callable(self.claim_url) else None
        if isinstance(own, str) and own:
            links.append(f'<a class="cs-claim-page" href="{esc(own)}">The page of this claim</a>')
        rows.append(("Links", " · ".join(links)))
        dl = "".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in rows)
        shown = " · ".join(line) if line else "What the record holds of this claim"
        return (f'<details class="pv-record"><summary><span class="pv-record-line">{shown}</span>'
                f'<span class="pv-record-word">Record</span></summary><dl>{dl}</dl></details>')

    def called(self, c):
        """"Claim", or "Numerical check" for a claim that checks other claims of the paper by computation."""
        own = [r for r in _dicts(c.get("relations")) if r.get("id_type") == "local" and r.get("target") in self.claims]
        kinds = {sp.get("kind") for sp in _dicts(c.get("support"))}
        if (own and all(r.get("type") == "supports" for r in own) and kinds and kinds <= COMPUTED
                and c.get("role") != "principal"):
            return NUMERICAL_CHECK
        return "Claim"

    # ---------- a claim ----------
    def claim(self, c):
        cid = c["id"]
        kinds = {sp.get("kind") for sp in _dicts(c.get("support"))}
        how = next((word for kind, word in SUPPORT_WORDS if kind in kinds), "")
        name = self.name(cid)
        tags = [f'<span class="pv-how pv-key">{KEY_CLAIM}</span>'] if cid in self.key else []
        tags += [f'<span class="pv-how">{esc(how)}</span>'] if how else []
        # one line: "Claim C1." (a link to the claim's own page, where it has one) and the name, the tags at the
        # right (design §7.4, *A leaner paper page*)
        # "Claim C1." in the colour of the claim's Support band, the score and band in its title; the whole heading,
        # label and name, links to the claim's own page where it has one (design §7.4, *A leaner paper page*)
        sc = self.scores.get(cid) if isinstance(self.scores, dict) else None
        band = sc.get("band") if isinstance(sc, dict) and sc.get("band") in score_html.BANDS else None
        hint = (f' title="{esc(score_html.NAME)} {esc(sc.get("score"))}, '
                f'{esc(score_html.BANDS[band].lower())}"') if band else ""
        called = (f'<span class="pv-claim-id{" band-" + band if band else ""}"{hint}>'
                  f"{self.called(c)} {esc(cid)}{'.' if name else ''}</span>")
        shown = re.sub(r"</?a\b[^>]*>", "", textview.html(name)) if name else ""      # no link inside the link
        text = called + (f' <span class="pv-name">{shown}</span>' if name else "")
        own = self.claim_url(cid) if callable(self.claim_url) else None
        if isinstance(own, str) and own:
            text = f'<a class="pv-claim-link" href="{esc(own)}" title="The page of this claim">{text}</a>'
        head = (f'<h3><span class="pv-head-text">{text}</span>'
                + (f'<span class="pv-tags">{"".join(tags)}</span>' if tags else "") + "</h3>")
        summary = c.get("summary")
        plain = (f'<p class="pv-summary">{self.text(summary)}</p>'
                 if isinstance(summary, str) and summary.strip() else "")
        # in order (design §7.4, *A leaner paper page*): the heading, the terms it uses, the assumptions it rests on,
        # the claim itself, its proof or evidence, earlier work, the record
        return (f'<article class="pv-claim" id="{esc(cid)}">{head}{self.terms_block(c)}{self.assumes_line(c)}'
                f'{plain}{self.statement(c.get("statement"))}{pageview._corrected(self.P, cid)}'
                f'{self.support(c)}{self.beside(c)}{self.remarks(c)}'
                # the earlier wordings and merged hypotheses that went into it, folded (design §7.6, *Not claimed*)
                f'{pageview.earlier_block(self.P.not_claimed, cid, self.P.text, self.P.lab_record, self.P.hypotheses)}'
                f'{self.record_fold(c)}</article>')

    def assumes(self, c):
        """The assumptions a claim rests on: those it depends on or its proof uses, and theirs, through the claims
        between (as the score counts them), in their order."""
        seen, out, todo = {c["id"]}, [], [c]
        while todo:
            x = todo.pop()
            e = self.proof(x)
            deps = _strs(x.get("depends_on")) + [
                b for st in _dicts((e or {}).get("steps")) for b in _strs(st.get("by"))]
            for d in deps:
                if d in seen or d not in self.claims:
                    continue
                seen.add(d)
                if d in self.assumed:
                    out.append(d)
                else:
                    todo.append(self.claims[d])
        return sorted(out, key=_number_of)

    def assumes_line(self, c):
        """The assumptions a claim rests on, as their IDs, each opening the assumption in a pop-up (page.js)."""
        ids_ = self.assumes(c)
        if not ids_:
            return ""
        links = " · ".join(self.xref(a, bare=True) for a in ids_)
        word = "Assumptions" if len(ids_) != 1 else "Assumption"
        return f'<p class="pv-assumes"><span class="pv-label">{word}</span> {links}</p>'

    # ---------- terms ----------
    def named(self, text):
        return [m.group(1) for m in pageview.TERM.finditer(text or "") if m.group(1) in self.defs]

    def new_terms(self, c):
        """The definitions a claim is the first to use, in the order it names them (in its statement, in `about`,
        in the steps of its proof), each after the definitions its own text names."""
        named = self.named(c.get("statement") if isinstance(c.get("statement"), str) else "")
        about = c.get("about") if isinstance(c.get("about"), dict) else {}
        for key in ("subject", "object", "comparator", "conditions"):
            v = about.get(key)
            named += [x for x in _strs(v if isinstance(v, list) else [v]) if x in self.defs]
        e = self.proof(c)
        for st in _dicts((e or {}).get("steps")):
            named += self.named(st.get("statement") if isinstance(st.get("statement"), str) else "")
        out = []

        def add(did, depth=0):
            if did in self.introduced or did in out or depth > 20:
                return
            out.append(did)                                 # held first, so that two terms naming each other end
            mine = self.defs[did].get("definition")
            for inner in self.named(mine if isinstance(mine, str) else ""):
                add(inner, depth + 1)
            out.remove(did)
            out.append(did)
        for did in named:
            add(did)
        self.introduced += out
        return out

    def term(self, did):
        d = self.defs[did]
        sym = d.get("symbol")
        symbol = f' <span class="pv-symbol">{self.text(sym)}</span>' if isinstance(sym, str) and sym.strip() else ""
        symbol += f' <span class="pv-how pv-key">{KEY_TERM}</span>' if did in self.key else ""
        return (f'<div class="pv-term" id="{esc(did)}"><dt>{esc(pageview._s(d.get("term")))}{symbol}</dt>'
                f'<dd>{self.text(d.get("definition", ""))}{pageview._def_tables(self.text, d)}</dd></div>')

    def terms_block(self, c):
        new = self.new_terms(c)
        if not new:
            return ""
        return (f'<div class="pv-defs"><p class="pv-label">Term{"s" if len(new) != 1 else ""} this claim uses</p>'
                f'<dl class="pv-terms">{"".join(self.term(d) for d in new)}</dl></div>')


def render(doc, record, file_url=None, ref_text=None, number=None, scores=None, claim_url=None):
    """The section of the paper view that is its own, [(id, title, count, html)]: *Claims*, in reading order, each
    with the terms it is the first to use before it; `extra`, what the page holds besides (the sets of figures the
    viewer steps through, the rows a pop-up shows); and `parts`, the paper's sections the claims stand under,
    [(the heading's id, title, [claim IDs in the section's order])], [] without sections. `record`: the address of
    the record page of the same version; `number`: how numbers are written, as the record page writes them
    (`render_parts`); `claim_url(id)`: the address of a claim's own page, or None."""
    token = DIGITS.set(number if callable(number) else None)
    try:
        P = pageview._Paper(doc, file_url=file_url, ref_text=ref_text)
        V = _View(doc, record, P, scores, claim_url)
        if V.parts:                                     # under the paper's own headings
            claims = "".join(f'<h2 class="pv-sec" id="sec-{i}">{esc(title)}</h2>'
                             + "".join(V.claim(V.claims[cid]) for cid in cids)
                             for i, (title, cids) in enumerate(V.parts, 1))
        else:
            claims = "".join(V.claim(V.claims[cid]) for cid in V.shown)
        rest = len(P.defs) - len(V.introduced)
        other = (f'<p class="pv-more">{rest} more definition{"s" if rest != 1 else ""} that no claim names (designs, '
                 f'data, cases) {"are" if rest != 1 else "is"} on <a href="{esc(record)}#definitions">the record '
                 f'page</a>.</p>' if rest > 0 else "")
        sections = [("claims", "Claims", len(V.shown),
                     '<section class="cs-section pv-section" id="claims"><h2>Claims</h2>'
                     # what a reader needs to know of the layout; not the order of the claims (removed on
                     # 18 November 2026: design §7.4, *Paper view*)
                     # the button alone: the layout explains itself (design §7.4, *A leaner paper page*)
                     '<p class="pv-lead"><button type="button" class="button-quiet pv-open-all" hidden '
                     'data-open="Open all proofs" data-close="Close all proofs">Open all proofs</button></p>'
                     f'{claims}{other}</section>')]
        return {"sections": sections, "extra": "".join(V.galleries.values()) + "".join(V.panels),
                "parts": [(f"sec-{i}", title, list(cids)) for i, (title, cids) in enumerate(V.parts, 1)]}
    finally:
        DIGITS.reset(token)


def claim_block(doc, cid, record, file_url=None, ref_text=None, number=None, scores=None, claim_url=None):
    """One claim as the paper view shows it, for the claim's own page (design §7.4, *A leaner paper page*): the same
    block, made by the same code, with every term it uses before it (on its own page no term has been met yet).
    (html, extra, users): `extra` is what the block's pop-ups and viewer need, which the page appends; `users`, the
    claims of the paper that depend on it or use it in a proof."""
    token = DIGITS.set(number if callable(number) else None)
    try:
        P = pageview._Paper(doc, file_url=file_url, ref_text=ref_text)
        V = _View(doc, record, P, scores, claim_url)
        block = V.claim(V.claims[cid])
        users = sorted((x for x, c in V.claims.items()
                        if x != cid and (cid in _strs(c.get("depends_on")) or cid in V.needs(c))), key=_number_of)
        return block, "".join(V.galleries.values()) + "".join(V.panels), users
    finally:
        DIGITS.reset(token)
