"""The rules of the LaTeX draft agreed on 8 December 2026 (design §4.6, *Rules of the draft*), one test each, on small
invented claimsets: references, citations written as author and year, earlier work, the order of definitions, a plan's
own words, results, tables, text and displays, reports, the supplement, and the checks every paper must pass."""

import csv
import io
import json
import re

from test_latex import BASE, files, published, theorems

from portal import latex

GEARY = {"title": "TESTING FOR NORMALITY &amp; THE CASE α", "authors": [{"family": "GEARY", "initials": "R. C."}],
         "year": "1947", "container": "BIOMETRIKA", "volume": "", "issue": "3", "page": "209-242"}


def with_references(doc, refs, notes):
    """`doc` with references `refs` and claim C2 relating to each with its note."""
    doc["references"] = refs
    c2 = next(c for c in doc["claims"] if c["id"] == "C2")
    c2["relations"] = [{"type": "extends", "id_type": "doi", "target": "10.1/x", "reference": r, "note": n}
                       for r, n in notes]
    return doc


def build(doc, **kw):
    return files(doc, **kw)[1]


# ---------- references ----------

def test_reference_keys_and_crossref_text():
    doc = with_references(published(), [{"id": "B1", "id_type": "doi", "target": "10.1/geary"}],
                          [("B1", "Geary (1947) tests normality by the ratio of two absolute moments of a sample.")])
    f = build(doc, references={"B1": GEARY})
    bib = f["references.bib"]
    entry = bib[bib.index("@article{geary1947,"):]
    entry = entry[:entry.index("\n}\n")]
    assert "author = {Geary, R. C.}" in entry                              # a name in capitals, in title case
    assert "title = {{Testing for Normality \\& the Case $\\alpha$}}" in entry   # entities decoded, α as maths
    assert "journal = {Biometrika}" in entry
    assert "number" not in entry                                           # a number without a volume is dropped
    rows = list(csv.DictReader(io.StringIO(f["traceability.csv"])))
    assert {"file": "references.bib", "object": "B1", "field": "key geary1947"}.items() <= next(
        r for r in rows if r["file"] == "references.bib").items()


def test_incomplete_references_are_listed_to_complete():
    doc = published()
    url = "https://example.org/data/rock.csv"
    doc["artefacts"].append({"id": "A9", "kind": "data", "uri": url,
                             "description": "The rock data set of a datasets package (48 samples). Exported as CSV."})
    doc = with_references(doc, [
        {"id": "B2", "id_type": "reference", "target": "Fishburn, P. C. (1977). Mean-risk analysis. A journal 67."},
        {"id": "B3", "id_type": "arxiv", "target": "1912.01607"},
        {"id": "B4", "id_type": "url", "target": url}], [])
    f = build(doc)
    bib = f["references.bib"]
    assert "@misc{fishburn1977," in bib and "author = {Fishburn}" in bib and "year = {1977}" in bib
    arxiv = bib[bib.index("@misc{arxiv1912.01607,"):]
    assert "title" not in arxiv[:arxiv.index("\n}\n")]                     # an identifier is never a title
    assert "title = {The rock data set of a datasets package}" in bib     # the claimset's own words
    gaps = f["GAPS.md"][f["GAPS.md"].index("## References to complete"):]
    for key in ("fishburn1977", "arxiv1912.01607", "rock"):
        assert f"`{key}`" in gaps, key


def test_an_author_and_year_in_a_text_is_cited():
    doc = published()
    doc["references"] = [{"id": "B1", "id_type": "doi", "target": "10.1/geary"},
                         {"id": "B2", "id_type": "doi", "target": "10.1/klar"}]
    klar = dict(GEARY, title="Skewness", authors=[{"family": "Eberl", "initials": "A."},
                                                    {"family": "Klar", "initials": "B."}], year="2020")
    c2 = next(c for c in doc["claims"] if c["id"] == "C2")
    c2["statement"] = ("As Geary (1947) and Eberl and Klar (2020) found, and (Geary 1947) and Geary's (1947) say, "
                       "unlike Smith (1947) or Klar and Eberl (2020), method M improves forecast skill.")
    tex = build(doc, references={"B1": GEARY, "B2": klar})["paper.tex"]
    assert "As \\citet{geary1947} and \\citet{eberl2020} found" in tex
    assert "and \\citep{geary1947} and \\citeauthor{geary1947}'s (\\citeyear{geary1947}) say" in tex
    assert "Smith (1947)" in tex and "Klar and Eberl (2020)" in tex      # no such reference, or not in its order


# ---------- earlier work ----------

def test_earlier_work_prints_each_distinct_note_once():
    long_ = "Smith (2001) defines the mean of every distribution with a finite first moment, and proves it linear."
    near = "Smith (2001) defines the mean of every distribution with a finite first moment, and shows it linear."
    doc = with_references(published(), [{"id": "B1", "id_type": "doi", "target": "10.1/x"}],
                          [("B1", long_), ("B1", near), ("B1", "Moments in closed form.")])
    f = build(doc)
    work = f["paper.tex"][f["paper.tex"].index("\\subsection{Earlier work}"):]
    work = work[:work.index("\\section{")]
    assert work.count("Smith (2001) defines the mean") == 1                  # the near duplicate left out
    assert "Moments in closed form" not in work                              # a short note: not a sentence
    gaps = f["GAPS.md"]
    assert "a note left out of the text: \"Moments in closed form.\"" in gaps and "shows it linear" in gaps


# ---------- definitions ----------

def test_definitions_come_after_what_they_use():
    doc = theorems()
    doc["definitions"] = [
        {"id": "D7", "term": "variance", "kind": "concept", "symbol": "$\\sigma^2$",
         "definition": "The expectation $\\sigma^2 = \\mathrm{E}[(y - \\mu)^2]$ about the mean.", "source": "B1"},
        {"id": "D8", "term": "measures", "kind": "variable", "members": ["D9", "D10"],
         "definition": "The measures compared."},
        {"id": "D9", "term": "skew", "kind": "variable", "definition": "One measure."},
        {"id": "D10", "term": "kurt", "kind": "variable", "definition": "Another measure."},
    ] + doc["definitions"]
    c4 = next(c for c in doc["claims"] if c["id"] == "C4")
    c4["statement"] = "For a [[D7:variance]] of [[D8:measures]], $\\mathrm{E}[a y] = a\\,\\mathrm{E}[y]$."
    tex = build(doc)["paper.tex"]
    assert tex.index("\\label{def:D6}") < tex.index("\\label{def:D7}")        # D7 writes $\mu$, the symbol of D6
    assert "\\begin{definition}[{variance, $\\sigma^2$; \\citealp{b1}}]" in tex    # its source in its title
    measures = tex.index("\\paragraph{Measures.}")
    assert measures < tex.index("\\paragraph{Skew.}") < tex.index("\\paragraph{Kurt.}")   # members after it
    assert not re.search(r"\\paragraph\{Measures\.\}\\label", tex)            # a paragraph is not labelled


# ---------- a plan's own words ----------

def test_a_plans_words_of_the_record_are_left_out():
    doc = theorems()
    c4 = next(c for c in doc["claims"] if c["id"] == "C4")
    c4["hypothesis"] = {"lab_event": "H17", "outcome": "supported"}
    e1 = doc["evidence"][0]
    e1["description"] = ("Lab runs RN1 under plan PL1. Design: A benchmark set beside the linearity of H17 (Q1), with "
                         "true values from the closed forms of Q2. Run: bench.py all.")
    f = build(doc)
    tex = f["paper.tex"]
    design = tex[tex.index("\\paragraph{Design of the study.}"):]
    design = design[:design.index("\n")]
    assert "beside the linearity of Theorem~\\ref{thm:C4}, with true values from the closed forms." in design
    assert "Run:" not in design and "bench.py" not in design and "Q1" not in design and "Q2" not in design
    assert "questions Q1, Q2, which the claimset does not hold" in f["GAPS.md"]
    assert "Run: bench.py all." in f["supplement.tex"]                      # kept in the record


# ---------- results ----------

def test_a_result_names_its_tables_and_figures_once_and_ends_with_its_scope(tmp_path):
    doc = published()
    rows = [{"id": f"r{i}", "label": [f"series {i}"], "values": [0.1 * i]} for i in range(1, 4)]
    doc["evidence"][0]["tables"] = [{"id": "T1", "description": "skill per series", "row_labels": ["series"],
                                     "columns": ["D1"], "rows": rows},
                                    {"id": "T2", "description": "skill again", "row_labels": ["series"],
                                     "columns": ["D1"], "rows": rows}]
    png = tmp_path / "f.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 20)
    doc["artefacts"].append({"id": "A3", "kind": "figure", "function": "data_plot", "uri": f"{BASE}/f.png",
                             "description": "Skill", "shows": ["E1.T1"]})
    c2 = next(c for c in doc["claims"] if c["id"] == "C2")
    c2["support"] = [{"kind": "empirical_quant", "evidence": "E1", "results": ["E1.T1.r1"], "artefacts": ["A3"]},
                     {"kind": "empirical_quant", "evidence": "E1", "results": ["E1.T2.r2"]}]
    tex = files(doc, figure_file=lambda a: png if a["id"] == "A3" else None)[1]["paper.tex"]
    see = [x for x in tex.split("\n") if x.startswith("See ")]
    assert see == ["See Tables~\\ref{tab:E1.T1} and~\\ref{tab:E1.T2} and Figure~\\ref{fig:A3}."]
    after = tex[tex.index(see[0]):]
    # a condition named by its definition is written as the definition's term (claimset v0.60, §3.3.2)
    terms = {d["id"]: d["term"] for d in doc["definitions"]}
    conditions = [terms.get(x, x) for x in c2["scope"]["conditions"]]
    assert any(x in terms for x in c2["scope"]["conditions"]) and len(conditions) > 1
    assert after.split("\n")[1] == "This holds for " + "; ".join(conditions) + "."


# ---------- tables ----------

def test_a_table_says_what_its_columns_share_once():
    doc = published()
    cols = [{"variable": "D1", "conditions": {"data": d, "k": k, "summary": "median"}}
            for d in ("rock", "returns") for k in (1, 2, 3)]
    rows = [{"id": "r1", "label": ["M"], "values": [0.1221, -0.279, 1.5, 0.34, 0.3416, 22.6]}]
    doc["evidence"][0]["tables"] = [{"id": "T1", "description": "medians", "row_labels": ["method"],
                                     "columns": cols, "rows": rows}]
    next(c for c in doc["claims"] if c["id"] == "C2")["support"][0]["results"] = ["E1.T1.r1"]
    tex = build(doc)["paper.tex"]
    table = tex[tex.index("\\caption{Medians"):tex.index("\\end{tabular}")]
    top = "\\multicolumn{3}{c}{rock} & \\multicolumn{3}{c}{returns} \\\\"
    assert top + "\\cmidrule(lr){2-4}\\cmidrule(lr){5-7}" in table
    assert "\\multicolumn{1}{c}{$k = 1$}" in table
    assert not re.search(r"\{[a-z ]+: [^}]+\}", table) and "Each column" not in tex   # no `name: value`
    assert "values: forecast skill, median" in table                        # what all share, in the caption
    assert "{l" + "d" * 6 + "}" in table and "-0.279" in table               # aligned on the point, a minus sign


def test_a_wide_table_is_turned():
    doc = published()
    cols = [{"variable": "D1", "conditions": {"series": f"series number {i}"}} for i in range(1, 10)]
    doc["evidence"][0]["tables"] = [{"id": "T1", "description": "wide", "row_labels": ["method"], "columns": cols,
                                     "rows": [{"id": "r1", "label": ["M"], "values": list(range(9))}]}]
    next(c for c in doc["claims"] if c["id"] == "C2")["support"][0]["results"] = ["E1.T1.r1"]
    tex = build(doc)["paper.tex"]
    assert "\\begin{sidewaystable}[htbp]" in tex and "\\usepackage{dcolumn,rotating}" in tex


# ---------- text and displays ----------

def test_minus_signs_and_displays():
    d = latex._Draft()
    assert d.text("between -0.927 and -0.175 in 1991-1998") == \
        "between \\ensuremath{-}0.927 and \\ensuremath{-}0.175 in 1991-1998"
    assert d.text("so $$x = 1$$, and") == "so $x = 1$, and"                 # a short display, in the sentence
    long_ = "a_1 + a_2 + a_3 + a_4 + a_5 + a_6 + a_7 + a_8 + a_9"
    assert d.text(f"so $${long_}$$, and") == f"so \\[{long_},\\] and"         # its punctuation inside it


def test_a_long_justification_follows_its_display():
    doc = theorems()
    e = next(x for x in doc["evidence"] if x["id"] == "E2")
    e["steps"][0]["by"] = ["D6", "C5"]
    tex = build(doc)["paper.tex"]
    assert "\\noindent\\hfill by Definition~\\ref{def:D6} and Proposition~\\ref{thm:C5}\\par" in tex


# ---------- reported, not changed ----------

def test_a_lone_kind_among_theorems_is_reported():
    doc = theorems()
    for i in range(7, 11):
        doc["claims"].append({"id": f"C{i}", "statement": f"Fact {i} holds.", "type": "formal", "role": "secondary",
                              "name": f"Fact {i}", "support": [{"kind": "formal_proof", "evidence": "E2"}]})
    doc["study"]["sections"][0]["claims"] += [f"C{i}" for i in range(7, 11)]
    f = build(doc)
    assert "In the section 'Theory', The mean is linear (in [0, 1] too) (C4) is set as theorem and the others as " \
           "propositions" in f["GAPS.md"]


def test_deviations_are_pointed_to():
    doc = published()
    doc["limitations"].append({"id": "L2", "category": "deviation", "statement": "The run departed from its plan.",
                               "affects": ["C2"], "impact": "reduces_precision", "mitigation": "none"})
    tex = build(doc)["paper.tex"]
    lims = tex[tex.index("\\subsection{Limitations}"):]
    assert "The run departed from its plan" not in lims[:lims.index("\\section")]
    assert "Where the work departed from its plans is listed in the supplement." in lims


# ---------- the supplement ----------

def test_the_supplement_reads_as_a_record():
    doc = theorems()
    e4 = next(x for x in doc["evidence"] if x["id"] == "E4")
    e5 = json.loads(json.dumps(e4))
    e5["id"], e5["description"] = "E5", e4["description"].replace("run RN6", "run RN7")
    e5["results"] = [{"id": "R1", "variable": "largest relative error", "value": 0}]
    doc["evidence"].append(e5)
    next(c for c in doc["claims"] if c["id"] == "C5")["support"].append(
        {"kind": "simulation", "evidence": "E5", "results": ["E5.R1"]})
    sup = build(doc)["supplement.tex"]
    assert "\\paragraph{Evidence E4 and E5.}" in sup                         # one method, said once
    assert "E4 (proofs.md, run RN6); E5 (proofs.md, run RN7)" in sup
    assert "largest relative error = $3.0\\times10^{-41}$" in sup and "largest relative error = 0" in sup
    assert "(by \\hyperref[def:D6]{D6})" in sup and "\\phantomsection\\label{def:D6}" in sup
    assert "\\begin{quote}\\itshape" in sup and "The record's IDs: C, a claim" in sup
    assert "Assumption~C1} (Assumption~1 in the paper)" in sup


# ---------- every paper ----------

RECORD_ID = re.compile(r"\b(?:H|Q|PL|RN|E|A|L|B|C|D)\d+\b")


def test_the_paper_names_no_record_id_and_defines_before_use():
    """No ID of the record in the paper's prose (outside labels, references, citations, URLs and mathematics), and
    every definition referred to after its own label."""
    for doc in (published(), theorems()):
        tex = build(doc)["paper.tex"]
        body = tex[tex.index("\\begin{document}"):tex.index("\\section*{Data, materials")]
        prose = re.sub(r"\\(?:label|ref|hyperref|cite\w*|url|includegraphics)(?:\[[^]]*\])?\{[^}]*\}", "", body)
        prose = re.sub(r"\$[^$]*\$|\\\[.*?\\\]|% GAP:.*", "", prose, flags=re.S)
        assert not RECORD_ID.findall(prose), RECORD_ID.findall(prose)
        for m in re.finditer(r"\\ref\{(def:[^}]+)\}", tex):
            assert tex.index(f"\\label{{{m.group(1)}}}") < m.start(), m.group(1)


def test_gaps_are_anchored():
    f = build(theorems())
    lines = f["paper.tex"].split("\n")
    rows = [r for r in f["GAPS.md"].split("\n") if re.match(r"\| \d+ \| `", r)]
    assert rows
    for row in rows:
        n, anchor = re.match(r"\| (\d+) \| `([^`]+)` \|", row).groups()
        assert lines[int(n) - 1].endswith(f"% GAP: {anchor}") or f"% GAP: {anchor}" in lines[int(n) - 1]
    assert "% GAP: earlier-work" in f["paper.tex"]


@__import__("pytest").mark.skipif(not __import__("shutil").which("pdflatex"), reason="no TeX installed")
def test_a_draft_with_every_rule_compiles(tmp_path):
    """Two-level and turned tables, references to complete, citations by author and year, theorems with long
    justifications, a supplement with grouped evidence: both documents compile, with no error or undefined label."""
    import subprocess
    import zipfile
    doc = theorems()
    doc["references"] = [{"id": "B1", "id_type": "doi", "target": "10.1/geary"},
                         {"id": "B2", "id_type": "reference", "target": "Fishburn, P. C. (1977). Mean-risk analysis."},
                         {"id": "B3", "id_type": "arxiv", "target": "1912.01607"}]
    c2 = next(c for c in doc["claims"] if c["id"] == "C2")
    c2["statement"] = "As Geary (1947) and Fishburn's (1977) found, method M improves forecast skill by -0.5."
    cols = [{"variable": "D1", "conditions": {"data": d, "k": k}} for d in ("rock", "returns") for k in (1, 2, 3, 4, 5)]
    doc["evidence"][0]["tables"] = [{"id": "T1", "description": "medians", "row_labels": ["method"], "columns": cols,
                                     "rows": [{"id": "r1", "label": ["M"], "values": [0.1, -0.2, 3.5e-7, 4, 22.6,
                                                                                      0.0, 1.25, -3, 0.5, 9]}]}]
    c2["support"][0]["results"] = ["E1.T1.r1"]
    next(x for x in doc["evidence"] if x["id"] == "E2")["steps"][0]["by"] = ["D6", "C5"]
    _, data = latex.build(doc, BASE, references={"B1": GEARY})
    zipfile.ZipFile(io.BytesIO(data)).extractall(tmp_path)
    work = next(tmp_path.iterdir())
    for name in ("paper", "supplement"):
        for cmd in (["pdflatex", "-no-shell-escape", "-interaction=nonstopmode", "-halt-on-error", name],
                    ["bibtex", name],
                    ["pdflatex", "-no-shell-escape", "-interaction=nonstopmode", "-halt-on-error", name],
                    ["pdflatex", "-no-shell-escape", "-interaction=nonstopmode", "-halt-on-error", name]):
            r = subprocess.run(cmd, cwd=work, capture_output=True, text=True, timeout=120)
            assert r.returncode == 0 or cmd[0] == "bibtex", r.stdout[-2000:]
        log = (work / f"{name}.log").read_text(errors="replace")
        assert "undefined" not in log.lower(), name
