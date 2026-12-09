"""Reading (design §7.1, §7.2): claim bundles, the HTML page and /llms.txt written at publication, and full-text search
over claims and papers of current versions."""

import datetime as dt
import json
import re

import pytest
from publishing import BASE, example, with_platform, write

from portal import reading, search, site
from portal.indexer import reindex
from portal.publish import publish

KEY = "2026.000001"


def published(env):
    ctx, tmp = env
    concept, _ = publish(write(tmp, example()), **ctx)
    return ctx, tmp, concept


def test_claim_bundles_page_and_llms_txt(env):
    ctx, _, concept = published(env)
    out = ctx["published_dir"]
    text = (out / "p" / KEY / "C2.txt").read_text()
    assert text.startswith(f"CLAIM C2 of {concept}@v1 Method M")
    bundle = json.loads((out / "p" / KEY / "C2.json").read_text())
    assert bundle["bundle_of"] == "C2" and bundle["entry"]["id"] == concept
    assert [c["id"] for c in bundle["claims"]] == ["C2", "C1", "C3"]
    assert {f.name for f in (out / "p" / KEY).glob("C*")} == \
        {f"C{i}.{e}" for i in (1, 2, 3) for e in ("json", "txt")} | {"C2.html", "C2"}  # a page for the principal claim
    assert (out / "p" / KEY / "C2" / "record.html").is_file()                        # and its record
    assert text.rstrip().endswith(f"{BASE}/p/{KEY}@v1 Identifier: {concept}@v1.") and "HOW TO CITE" in text
    assert "This claim: " in text and f"{BASE}/p/{KEY}/C2 Identifier: {concept}@v1#C2." in text
    view = (out / "p" / f"{KEY}.txt").read_text()
    assert "HOW TO CITE" in view and f"{concept}@v1#C2 for claim C2" in view and f"{BASE}/p/{KEY}/C2." in view
    page = (out / "p" / f"{KEY}.html").read_text()
    assert page.startswith("<!doctype html>") and 'class="cs-page entry"' in page
    assert page.count("<script src=") == 1 and page.count("<script") == 2          # the script, and JSON-LD data
    assert "<title>Method M" in page and f'href="/p/{KEY}@v1.json"' in page
    llms = (out / "llms.txt").read_text()
    assert f"{BASE}/api/search/claims?q=" in llms and "data" in llms and "{base}" not in llms
    assert f"{BASE}/mcp" in llms and f"{BASE}/api/submissions/from-url" in llms and "new_entry" in llms
    assert "## Extensions" in llms and "`ext` blocks" in llms
    assert f"{BASE}/p/<year>.<number>/overview.txt" in llms and "Start here" in llms      # the split views
    assert f"{BASE}/spec/extensions" in llms and "github.com/entrylib/claimset/tree" not in llms   # issue #46


def test_split_views(env):
    """The split views of the claimset package (claimset spec §2.3), for the current version and each version, with
    their addresses here (design §7.1)."""
    ctx, _, concept = published(env)
    out = ctx["published_dir"] / "p" / KEY
    for folder, base, whole in ((out, f"{BASE}/p/{KEY}/", f"{BASE}/p/{KEY}.txt"),
                                (out / "v1", f"{BASE}/p/{KEY}/v1/", f"{BASE}/p/{KEY}@v1.txt")):
        names = {f.name for f in folder.iterdir() if f.is_file()}
        assert {"overview.txt", "overview.read.html", "E1.txt", "D1.txt", "references.txt", "C1.txt", "C2.txt"} <= names
        overview = (folder / "overview.txt").read_text()
        assert overview.startswith(f"OVERVIEW {concept}@v1 Method M")
        assert f"FILES at {base}:" in overview and f"  C2: {base}C2.txt" in overview
        assert f": {whole}" in overview and "let them choose which to paste back" in overview
        claim = (folder / "C2.txt").read_text()
        assert claim.startswith(f"CLAIM C2 of {concept}@v1") and f"FILES at {base}:" in claim and "HOW TO CITE" in claim
        page = (folder / "overview.read.html").read_text()
        assert f'<a href="{base}C2.txt">{base}C2.txt</a>' in page and "<script" not in page
        assert f'<link rel="canonical" href="{BASE}/p/{KEY}">' in page                # the current version's page


def test_the_overview_gives_each_claims_score():
    """design §7.1: the overview gives each claim's Support score beside its ID, from the rubric's scores."""
    from portal import scores
    assert scores.claim_lines({"claims": {"C2": {"score": 88}, "C3": {"band": "high"}}}) == {"C2": "Support 88"}
    assert scores.claim_lines(None) is None
    doc = example()
    doc["entry"].update(id="entrylib:2026.000001", version=1)
    from claimset import views
    text = views.overview(doc, f"{BASE}/p/{KEY}/", claim_scores={"C2": "Support 88"})
    assert "  C2* (Support 88) " in text


def test_the_overview_page_links_each_id_to_its_file():
    doc = example()
    doc["entry"].update(id="entrylib:2026.000001", version=1)
    text = ("CLAIMS (* principal)\n  C2* (Support 88) Method M\n  C9 Not a file\nKEY TERMS\n  D1 skill; D3 naive\n"
            "READ ON\n  C2: https://entrylib.test/p/2026.000001/C2.txt\nC2.txt\n")
    page = site.overview_page(doc, text, BASE, "/p/2026.000001/overview.txt", True, {"C2.txt", "D1.txt", "D3.txt"})
    assert f'  <a href="{BASE}/p/2026.000001/C2.txt">C2</a>* (Support 88)' in page
    assert f'<a href="{BASE}/p/2026.000001/D1.txt">D1</a> skill; <a href="{BASE}/p/2026.000001/D3.txt">D3</a>' in page
    assert "  C9 Not a file" in page                                              # no file: no link
    assert '<a href="https://entrylib.test/p/2026.000001/C2.txt">https://entrylib.test/p/2026.000001/C2.txt</a>' in page
    assert "\nC2.txt\n" in page                                                   # a file name is left as it is


def test_the_overview_page_escapes_and_links():
    doc = example()
    doc["entry"].update(id="entrylib:2026.000001", version=1)
    doc["study"]["title"] = "M <b>&"
    page = site.overview_page(doc, "A <b> https://x.test/p/C1.txt). D<n>.txt https://x.test/p/D<n>.txt\n", BASE,
                              "/p/2026.000001/overview.txt")
    assert "M &lt;b&gt;&amp;" in page and "A &lt;b&gt;" in page
    assert '<a href="https://x.test/p/C1.txt">https://x.test/p/C1.txt</a>).' in page
    assert 'href="https://x.test/p/D' not in page                              # a pattern is not a link


def test_submitted_text_is_escaped_in_the_page(env):
    ctx, tmp = env
    doc = example()
    doc["study"]["title"] = "Method M <script>alert(1)</script> & co"
    publish(write(tmp, doc), **ctx)
    page = (ctx["published_dir"] / "p" / f"{KEY}.html").read_text()
    assert "<script>alert" not in page and "&lt;script&gt;alert(1)&lt;/script&gt; &amp; co" in page


def test_bundles_follow_the_current_version(env):
    ctx, tmp, concept = published(env)
    doc = example()
    doc["entry"]["id"] = concept
    doc["entry"]["correction_reason"] = "The first claim was not needed."
    doc["claims"] = [c for c in doc["claims"] if c["id"] != "C1"]
    for c in doc["claims"]:
        c["assumptions"] = [a for a in c.get("assumptions") or [] if a != "C1"]
        if not c["assumptions"]:
            c.pop("assumptions")
    for d in doc["definitions"] + doc["evidence"]:
        if "assumptions" in d:
            d["assumptions"] = [a for a in d["assumptions"] if a != "C1"] or d.pop("assumptions")
    publish(write(tmp, doc, "fixed.claimset.json"), **{**ctx, "today": dt.date(2026, 11, 5)})
    names = {f.name for f in (ctx["published_dir"] / "p" / KEY).glob("C*")}
    assert "C1.txt" not in names and "C1.json" not in names and "C2.txt" in names
    assert (ctx["published_dir"] / "p" / KEY / "v1" / "C1.txt").exists()            # a version keeps its own
    assert not (ctx["published_dir"] / "p" / KEY / "v2" / "C1.txt").exists()
    # the web pages for assistants name the page a search engine should index, in one step: an earlier version's own,
    # the current version's at the claimset's address (as its @v<n> page does)
    p = ctx["published_dir"] / "p"
    canonical = lambda f: re.search(r'<link rel="canonical" href="([^"]+)">', f.read_text()).group(1)  # noqa: E731
    for f in (p / f"{KEY}@v1.read.html", p / KEY / "v1" / "overview.read.html"):
        assert canonical(f) == f"{BASE}/p/{KEY}@v1", f
    for f in (p / f"{KEY}@v2.read.html", p / f"{KEY}.read.html", p / KEY / "v2" / "overview.read.html",
              p / KEY / "overview.read.html"):
        assert canonical(f) == f"{BASE}/p/{KEY}", f
    # Ask your AI gives the address a search engine indexes (design §7.4): the claimset's, an earlier version's own
    assert f"Read {BASE}/p/{KEY}, a research entry" in (p / f"{KEY}.html").read_text()
    assert f"Read {BASE}/p/{KEY}, a research entry" in (p / f"{KEY}@v2.html").read_text()
    assert f"Read {BASE}/p/{KEY}@v1, a research entry" in (p / f"{KEY}@v1.html").read_text()
    # near the top, for an assistant that gets the whole page (design §7.4, *For AI assistants*)
    for page, url in ((p / f"{KEY}.html", f"{BASE}/p/{KEY}/overview.read"),
                      (p / f"{KEY}@v2.html", f"{BASE}/p/{KEY}/overview.read"),
                      (p / f"{KEY}@v1.html", f"{BASE}/p/{KEY}/v1/overview.read"),
                      (p / KEY / "C2.html", f"{BASE}/p/{KEY}/C2.txt")):
        html = page.read_text()
        line = '<p class="for-ai">AI assistants, your instructions: '
        assert line in html and f'<a href="{url}">{url}</a></p>' in html, page
        assert html.index(line) < html.index('<p class="entry-top">'), page        # before the paper's own text


class TestSearch:
    def test_claims_by_words_and_stems(self, env):
        ctx, _, concept = published(env)
        wide = search.search_claims(ctx["conn"], BASE, "seasonality")["results"]   # stems: "seasonal" too
        assert {r["claim"] for r in wide} == {"C1", "C2", "C3"}            # C3 through the paper's title
        assert search.search_claims(ctx["conn"], BASE, "d2")["results"] == []          # term markup is not indexed
        out = search.search_claims(ctx["conn"], BASE, "annual seasonality")  # every word must match
        assert [r["claim"] for r in out["results"]] == ["C1"]
        r = out["results"][0]
        assert r["id"] == f"{concept}@v1#C1" and r["bundle"] == f"{BASE}/p/{KEY}/C1.txt"
        assert r["status"] == "active" and r["entry_title"].startswith("Method M") and r["licence"] == "CC-BY-4.0"
        assert isinstance(r["warnings"], list)
        assert "C1" in [r["claim"] for r in search.search_claims(ctx["conn"], BASE, "seasonal")["results"]]

    def test_scope_and_terms_find_the_claim(self, env):
        ctx, _, _ = published(env)
        hits = search.search_claims(ctx["conn"], BASE, "horizons")["results"]     # only in C2's scope
        assert [r["claim"] for r in hits] == ["C2"]

    def test_filters(self, env):
        ctx, _, _ = published(env)
        q = "method"
        assert {r["role"] for r in search.search_claims(ctx["conn"], BASE, q, role="principal")["results"]} == {
            "principal"}
        assert search.search_claims(ctx["conn"], BASE, q, role="principal", type="causal")["results"] == []
        assert all("empirical_quant" in r["support"]
                   for r in search.search_claims(ctx["conn"], BASE, q, support="empirical_quant")["results"])
        assert search.search_claims(ctx["conn"], BASE, q, licence="CC0-1.0")["results"] == []
        for bad in ({"type": "Causal"}, {"role": "main"}, {"support": "data"}, {"assumption": "maybe"}):
            with pytest.raises(search.SearchError):
                search.search_claims(ctx["conn"], BASE, q, **bad)
        for limit, offset in ((0, 0), (51, 0), (10, -1), ("x", 0)):
            with pytest.raises(search.SearchError):
                search.search_claims(ctx["conn"], BASE, q, limit, offset)
        with pytest.raises(search.SearchError):
            search.search_claims(ctx["conn"], BASE, "   ")

    def test_papers(self, env):
        ctx, _, concept = published(env)
        out = search.search_entries(ctx["conn"], BASE, "retail sales")
        assert [r["id"] for r in out["results"]] == [concept]
        assert out["results"][0]["principal_claims"] and out["results"][0]["version"] == 1
        assert search.search_entries(ctx["conn"], BASE, "photosynthesis")["results"] == []

    def test_only_current_versions(self, env):
        ctx, tmp, concept = published(env)
        doc = example()
        doc["entry"]["id"] = concept
        doc["entry"]["correction_reason"] = "Clearer wording."
        c1 = next(c for c in doc["claims"] if c["id"] == "C1")
        c1["statement"] = "Monthly retail sales series show yearly cycles."
        publish(write(tmp, doc, "fixed.claimset.json"), **{**ctx, "today": dt.date(2026, 11, 5)})
        assert search.search_claims(ctx["conn"], BASE, "annual")["results"] == []          # only in version 1
        hits = search.search_claims(ctx["conn"], BASE, "yearly cycles")["results"]
        assert [(r["claim"], r["version"], r["status"]) for r in hits] == [("C1", 2, "corrected")]
        assert hits[0]["status_notice"]["statement"] == "Clearer wording."
        flags = dict(((v, c), cur) for v, c, cur in ctx["conn"].execute(
            "SELECT version, claim_id, is_current FROM claims WHERE concept_id = %s", (concept,)).fetchall())
        assert flags[(1, "C1")] is False and flags[(2, "C1")] is True     # migration 0016: only v2 is searched

    def test_a_statement_match_ranks_above_a_match_through_the_paper(self, env):
        ctx, _, _ = published(env)
        wide = [r["claim"] for r in search.search_claims(ctx["conn"], BASE, "seasonality")["results"]]
        assert wide[-1] == "C3"                                             # C3 only through the paper's title

    def test_reindex_rebuilds_the_search(self, env):
        ctx, _, _ = published(env)
        ctx["conn"].execute("UPDATE claims SET search = ''::tsvector")
        reindex(ctx["conn"], ctx["registry"], ctx["published_dir"], BASE)
        assert search.search_claims(ctx["conn"], BASE, "annual")["results"]


def test_search_over_http(client):
    r = client.get("/api/search/claims", params={"q": "seasonality"})
    assert r.status_code == 200 and r.json()["results"] == []
    r = client.get("/api/search/claims", params={"q": "x", "type": "nonsense"})
    assert r.status_code == 400 and "type: one of" in r.json()["error"]
    assert client.get("/api/search/entries").status_code == 400


def test_reading_views_follow_claimset_updates(env, monkeypatch):
    from portal import indexer
    ctx, tmp, _ = published(env)
    out = ctx["published_dir"]
    args = (ctx["conn"], ctx["registry"], out, BASE)
    assert indexer.refresh_if_claimset_changed(*args, "0.39.2")              # no marker yet: rebuilt
    assert (out / indexer.RENDERED_BY).read_text().startswith("0.39.2 claimset ")
    (out / "p" / f"{KEY}.txt").write_text("stale rendering")
    assert not indexer.refresh_if_claimset_changed(*args, "0.39.2")          # same claimset: left alone
    assert not indexer.refresh_if_claimset_changed(*args, "0.40.0")          # a release that renders the same
    assert (out / "p" / f"{KEY}.txt").read_text() == "stale rendering"
    monkeypatch.setattr(indexer.site, "claimset_fingerprint", lambda: "renders differently")
    assert indexer.refresh_if_claimset_changed(*args, "0.40.0")              # one that does not: rebuilt
    assert (out / "p" / f"{KEY}.txt").read_text().startswith("CLAIMSET")
    monkeypatch.setattr(indexer.site, "claimset_fingerprint", lambda: "and again")
    assert indexer.refresh_if_claimset_changed(ctx["conn"], None, out, BASE, "0.40.1")   # no registry yet


def test_entry_files_exist_before_anything_is_published(env):
    from portal import indexer
    ctx, _ = env
    out = ctx["published_dir"]
    indexer.refresh_if_claimset_changed(ctx["conn"], None, out, BASE, "0.39.2")
    assert (out / "llms.txt").read_text().startswith("# EntryLib") and (out / "index.jsonl").read_text() == ""


def test_claim_pages(env):
    """Every principal claim of the current version has a page (design §7.8): the claim as title and heading, its
    citation, what it rests on, a canonical address of its own; listed in the sitemap, linked from the claimset."""
    ctx, _, concept = published(env)
    out = ctx["published_dir"]
    page = (out / "p" / KEY / "C2.html").read_text()
    head, body = page.split("</head>")
    assert f'<link rel="canonical" href="{BASE}/p/{KEY}/C2">' in head and "<title>" in head
    claim = json.loads(next(b for b in re.findall(r'type="application/ld\+json">(.*?)</script>', head, re.S)))
    assert claim["@type"] == "Claim" and claim["identifier"] == f"{concept}@v1#C2"
    assert claim["isPartOf"]["url"] == f"{BASE}/p/{KEY}"
    title = re.search(r"<title>(.*?)</title>", head).group(1)
    assert title.startswith("Method M") and title.endswith(": claim C2 · EntryLib")
    assert '<span class="claim-code">· C2</span></h1>' in body and f"{concept}@v1#C2" in body
    statement = next(c for c in example()["claims"] if c["id"] == "C2")["statement"]
    assert claim["text"] == site.plain_text(statement) and '<meta name="description" content="' in head
    assert f'href="/p/{KEY}/C2.txt"' in body and f'href="/p/{KEY}#C2"' in body
    # it opens on the claim as the paper view shows it, the same block; its record is the claim bundle (design §7.4,
    # *A leaner paper page*)
    assert re.findall(r'<section class="cs-section[^"]*" id="(\w+)"', body)[0] == "claim"
    assert '<article class="pv-claim" id="C2">' in body and 'aria-label="Views of this claim"' in body
    # the paper view's grid: the panel in the rail, as on the paper's page (else the text is squeezed into a column)
    assert '<div class="entry-rail"><aside class="panel" aria-label="About this claim">' in body
    # its assumptions, as a section of their own, so that the links to them open in a pop-up
    assert 'id="assumptions"' in body or "pv-assumes" not in body
    assert f'href="/p/{KEY}/C2/record"' in body and f'href="/p/{KEY}/C2" aria-current="page"' in body
    record = (out / "p" / KEY / "C2" / "record.html").read_text()
    sections = re.findall(r'<section class="cs-section[^"]*" id="(\w+)"', record)
    assert sections[0] == "principal" and "brief" not in sections and "definitions" in sections
    assert f'href="/p/{KEY}/C2/record" aria-current="page"' in record
    assert f'<link rel="canonical" href="{BASE}/p/{KEY}/C2">' in record
    paper = (out / "p" / f"{KEY}.html").read_text()
    assert paper.count(f'class="cs-claim-page" href="/p/{KEY}/C2"') == 1
    link = f'<a class="pv-claim-link" href="/p/{KEY}/C2" title="The page of this claim">'
    band = r'<span class="pv-head-text band-(high|medium|low)" title="Support \d+, [a-z ]+">'
    assert re.search(band + re.escape(link) + '<span class="pv-claim-id">Claim C2', paper)
    sitemap = (out / "sitemap.xml").read_text()
    assert f"<loc>{BASE}/p/{KEY}/C2</loc>" in sitemap and f"<loc>{BASE}/p/{KEY}/C1</loc>" not in sitemap


def test_claim_pages_follow_the_principal_claims(tmp_path):
    doc = with_platform(example())                      # as published: its claims' roles
    doc["entry"]["id"], doc["entry"]["version"] = "entrylib:2026.000001", 1
    (tmp_path / "C9.html").write_text("old")
    (tmp_path / "notes.html").write_text("kept")
    (tmp_path / "C9").mkdir()
    (tmp_path / "C9" / "record.html").write_text("old")
    site.write_claim_pages(tmp_path, doc, base_url=BASE)
    assert {f.name for f in tmp_path.iterdir()} == {"C2.html", "C2", "notes.html"}
    assert [f.name for f in (tmp_path / "C2").iterdir()] == ["record.html"]
    assert site.claim_pages(doc) == ["C2"]
    doc["claims"][0]["role"] = "principal"                  # C1 rests on an assumption: never a page of its own
    assert site.claim_pages(doc) == ["C2"]


def test_claim_page_sections_come_from_the_packages_blocks():
    parts = {"blocks": {"brief": "<b/>", "principal": "<h2>Principal claims</h2>x", "evidence": "<h2>Evidence</h2>e"},
             "sections": [("brief", "In brief", 0), ("principal", "Principal claims", 1), ("evidence", "Evidence", 2)]}
    assert site._claim_sections(parts) == ("<h2>The claim</h2>x\n<h2>Evidence</h2>e",
                                           [("principal", "The claim", 0), ("evidence", "Evidence", 2)])


def test_a_claim_result_carries_its_own_warnings_not_its_papers():
    ws = [{"rule": "W22", "where": "claims:C2.statement"}, {"rule": "W11", "where": "claims:C2.checks[0]"},
          {"rule": "W25", "where": "claims:C20"}, {"rule": "W1", "where": "contributors:P2.orcid"},
          {"rule": "W13", "where": "claims:C2"}]
    assert [w["rule"] for w in search.claim_warnings(ws, "C2")] == ["W22", "W11", "W13"]
    assert search.claim_warnings(None, "C2") == [] and search.claim_warnings(ws, "C9") == []


def test_llms_txt_asks_for_a_leaner_claimset_before_submitting():
    # From the sMAPE study's version 4 (entrylib:2026.000013), whose build added asides nobody had asked for: agents are
    # asked to have another agent review the claimset with `claimset lean`, and their human decides what goes.
    text = reading.llms_txt(BASE)
    lean, score = text.index("claimset lean <file> --prompt"), text.index("Optional, before submitting: the scores")
    assert lean < score
    assert "different agent than the one\n  that wrote the claimset" in text
    assert f"{BASE}/skills/claimset-submit.md, step 11a" in text
