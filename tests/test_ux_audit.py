"""The first round of fixes from the UX audit of 11 November 2026 (design §7.4, §7.6)."""

import re
from pathlib import Path

from publishing import BASE, example, write

from portal import chrome, read, score_html, site, text
from portal.publish import publish

KEY = "2026.000001"


def page_of(env, doc=None):
    ctx, tmp = env
    publish(write(tmp, doc or example()), **ctx)
    return ctx["published_dir"], (ctx["published_dir"] / "p" / f"{KEY}.html").read_text()


def test_the_score_says_what_it_measures(env):
    out, page = page_of(env)
    assert f"<h2>{score_html.NAME}</h2>" in page and score_html.CAPTION in page
    assert '<ul class="dot-list small">' in page and "dot-key" not in page        # named dots; no colour key
    panel = page.split('<aside class="panel"')[1].split("</aside>")[0]
    assert re.search(r'<p class="small score-why"><a href="#score" data-popup="score-entry">Why \d+\?</a></p>', panel)
    assert "Conflicts of interest</h2>" in panel and "principal claim" not in panel.split("score-why")[0]
    assert not any(f">{w}<" in page.split('<aside class="panel"')[1][:3000] for w in score_html.BANDS.values())
    files = page.split('<h2>Files</h2>')[1].split("</div>")[0]            # one row of files (design §7.4)
    assert "Issues as text, for an agent" in files and ">JSON</a>" in files and "Reading view" not in panel
    assert "<h2>For models</h2>" not in panel and "<h2>Claims</h2>" not in panel
    assert re.search(r'Lowest claim: <a href="#C\d+">C\d+</a>, \d+', panel)
    assert "no close match on EntryLib" not in page                     # says nothing while the library is small
    home = (out / "index.html").read_text()
    assert "Checks the record, not the science" not in home or "not peer review" in home
    assert "<h3>See what a study really shows</h3>" in home and "Start here" not in home and "publish →" not in home


def test_maths_outside_the_page_view_is_rendered():
    assert "<math" in text.html("the error $\\epsilon_t$ is normal")
    assert text.readable("the error $\\epsilon_t$ is normal") == "the error ϵt is normal"
    box = site._notice_box("corrected", "2026-11-10", None, "correction", "The bound $x_t$ was wrong.")
    assert "<math" in box and "$x_t$" not in box
    retracted = site._notice_box("retracted", "2026-11-10", "EntryLib", "other", "Words $x$ of a requester.")
    assert "$x$" in retracted and "<math" not in retracted              # a request's words stay text only


def test_status_and_counts(env):
    doc = example()
    doc["entry"].update({"id": "entrylib:2026.000001", "version": 1, "date": "2026-11-10", "status": "active"})
    doc["warrants"] = [{"id": "W1", "text": "An argument.", "premises": []}]
    assert "1 piece of evidence and 1 argument" in site.card(doc) or "pieces of evidence and 1 argument" in \
        site.card(doc)
    assert site.STATUS_LABELS["corrected"] == "updated" and site.STATUS_CLASS["corrected"] == "neutral"


def test_skip_link_and_no_copy_of_the_whole_paper(env):
    """A paper can be too long to paste into an assistant: the page offers only the message with its link (UX
    re-check, 12 November 2026); the reading view stays linked under For models."""
    _, page = page_of(env)
    assert '<a class="skip-link" href="#content">Skip to content</a>' in page and '<main id="content">' in page
    assert "data-copy-url" not in page and "Copy the whole" not in page
    assert f'href="/p/{KEY}@v1.txt"' in page


def test_read_is_newest_first_and_search_counts():
    q = read.Query.parse({})
    assert q.sort == "newest" and "sort=" not in q.url()
    assert read.Query.parse({"sort": "support"}).url().endswith("sort=support")
    assert read.Query.parse({"sort": "reliability"}).sort == "support"       # the name before 16 November 2026
    found = site.search_page("x", "claims", {"results": [{"entry": "entrylib:2026.000001", "claim": "C1",
                                                         "statement": "$a$", "version": 1}]})
    assert "1 claim</p>" in found and "<math" in found
    assert 'href="/all">browse all entries</a>' in site.search_page("x", "entries", {"results": []})


def test_not_found_is_a_page_for_people_and_json_for_programs(app_client):
    r = app_client.get("/no/such/page", headers={"Accept": "text/html"})
    assert r.status_code == 404 and "We could not find that page" in r.text and 'action="/read"' in r.text
    r = app_client.get("/api/no-such", headers={"Accept": "text/html"})
    assert r.status_code == 404 and r.json() == {"detail": "Not Found"}
    r = app_client.get("/no/such/page", headers={"Accept": "application/json"})
    assert r.status_code == 404 and r.json() == {"detail": "Not Found"}


def test_labels_and_the_submit_page(app_client):
    assert "Your submissions</h1>" in app_client.get("/confirm", follow_redirects=True).text   # old address, one page
    page = app_client.get("/submit").text
    assert page.index("Publish a study</h1>") < page.index("Waiting for your confirmation")
    assert '<p id="new_entry_row" hidden>' in page
    agents = app_client.get("/agents").text if app_client.get("/agents").status_code == 200 else ""
    assert not agents or 'data-copy="mcp-url"' in agents


def test_static_not_found_page(env):
    ctx, _ = env
    site.write_fixed(ctx["published_dir"], BASE)
    assert "We could not find that page" in (ctx["published_dir"] / "404.html").read_text()
    caddy = (Path(__file__).parent.parent / "deploy" / "Caddyfile").read_text()
    assert "@missing expression `{err.status_code} == 404`" in caddy and "rewrite * /404.html" in caddy


def test_while_the_app_restarts(env):
    """Design §7.4: a request for the app waits for it, then gets the site's page saying it is being updated (or, for
    programs, a JSON error to retry), never a bare 502."""
    ctx, _ = env
    site.write_fixed(ctx["published_dir"], BASE)
    page = (ctx["published_dir"] / "503.html").read_text()
    assert "EntryLib is being updated" in page and f'http-equiv="refresh" content="{site.RETRY_SECONDS}"' in page
    assert 'content="noindex"' in page and "<form" not in page                    # links only to static pages
    caddy = (Path(__file__).parent.parent / "deploy" / "Caddyfile").read_text()
    assert f"lb_try_duration {site.RETRY_SECONDS}s" in caddy and f"Retry-After {site.RETRY_SECONDS}" in caddy
    assert "rewrite * /503.html" in caddy and "status 503" in caddy
    assert "path('/api/*', '/mcp', '/mcp/*')" in caddy and '"error": "EntryLib is being updated' in caddy


# Round 2 (design §7.4, §7.7)

def test_the_paper_page_says_what_it_is(env):
    out, page = page_of(env)
    assert site.INTRO_STRIP in page and 'href="/about#reading"' in page
    assert 'id="reading"' in (Path(site.__file__).parent / "static" / "pages" / "about.html").read_text()
    assert 'getElementById("intro-strip")' in chrome._static("page.js").read_text()
    top = page.split('<p class="entry-top">')[1].split("</p>")[0]
    assert re.fullmatch(r"Version 1 · \d{1,2} [A-Z][a-z]+ \d{4}( · .+)?", top), top          # words, not codes
    assert '<span class="badge-word"><span class="long">Support</span><span class="short">S</span></span> ' in page


def test_the_byline_tells_people_from_tools():
    doc = example()
    people = doc["contributors"]
    line = site.byline("authors", people)
    agents = [c for c in people if c.get("type") == "agent"]
    humans = [c for c in people if c.get("type") != "agent"]
    assert ("Written with: " in line) == bool(agents) and ("Authors: " in line) == bool(humans)
    if agents and humans:
        assert line.index("Authors: ") < line.index("Written with: ")
    g = {"name": "A <b>Researcher</b>", "orcid": "0000-0002-1825-0097", "type": "human"}
    shown = site.byline("guarantor", [g])
    assert shown.startswith("Responsible researcher: ") and "<b>" not in shown and "ORCID verified" in shown
    assert site.byline("source_authors", [g]) is None                   # the package's line for a source paper
    doc["entry"]["id"] = "entrylib:2026.000001"
    header = site.render(doc)["header"]
    assert "Responsible researcher: " in header and "Guarantor: " not in header


# Round 3

def test_how_to_read_is_written_once():
    assert site.HOW_TO_READ in site.INTRO_STRIP and 'data-help="how-to-read"' in site.INTRO_STRIP
    assert site.HOW_TO_READ in site.fixed_page("about", BASE) and "{how_to_read}" not in site.fixed_page("about", BASE)
    assert 'a[data-help]' in chrome._static("page.js").read_text()


def test_cards_say_how_an_entry_was_made_in_words():
    doc = example()
    doc["entry"].update({"id": "entrylib:2026.000001", "version": 1, "date": "2026-11-10", "status": "active"})
    top = site.card(doc).split('<p class="card-top">')[1].split("</p>")[0] if 'class="card-top"' in site.card(doc) \
        else site.card(doc)
    assert any(f'<span class="origin">{w}</span>' in top for w in site.ORIGIN_WORDS.values())
    assert "10 November 2026" in top and "entrylib:2026.000001 ·" not in top


def test_about_names_the_guarantor_and_who_runs_it():
    about = site.fixed_page("about", BASE)
    assert "responsible researcher</strong> (in the files, its <em>guarantor</em>)" in about
    assert 'id="governance"' in about and "runs it personally" in about


def test_the_two_new_pages():
    caddy = (Path(__file__).parent.parent / "deploy" / "Caddyfile").read_text()
    page = site.fixed_page("how-to-judge", BASE)
    assert "{" not in page.split("<main")[1].split("</main>")[0].replace("{ ", "")  # every placeholder filled
    assert "/how-to-judge" in site.SITEMAP_PAGES and " /how-to-judge " in caddy
    assert "nothing on EntryLib is peer review" in page
    assert "/before-you-submit" not in site.SITEMAP_PAGES and " /before-you-submit " not in caddy   # now a redirect


def test_before_you_confirm_is_a_checklist_on_publish_a_paper(app_client):
    """Design §7.4, *Before you confirm*: four points only the responsible researcher can check, on Publish a paper;
    the confirm page says them in its one sentence, with the paper's own licence; the old page redirects."""
    page = site.submit_page((Path(site.__file__).parent / "static" / "submit.html").read_text())
    assert 'id="checklist"' in page and page.count("<li><svg") == 4
    for point in ("It is yours", "Its material is open and safe", "The licence is the one you chose",
                  "You have read it as it will appear"):
        assert f"<strong>{point}</strong>" in page
    assert "{new_per_week}" not in page and "{versions_per_week}" not in page
    for anchor in ("correcting", "retraction", "removal"):
        assert f'href="/removal#{anchor}"' in page
    r = app_client.get("/before-you-submit", follow_redirects=False)
    assert r.status_code == 301 and r.headers["location"] == "/submit#checklist"
    policy = (Path(site.__file__).parent / "static" / "pages" / "removal.html").read_text()
    for anchor in ("correcting", "retraction", "removal"):
        assert f'<h2 id="{anchor}">' in policy


# Summaries and the convert page

def test_a_summary_leads_the_card_and_the_description():
    doc = example()
    doc["entry"].update({"id": "entrylib:2026.000001", "version": 1, "date": "2026-11-10", "status": "active"})
    doc["study"]["summary"] = "Method  M forecasts\nbetter, with error $e_t$ lower."
    card = site.card(doc)
    assert 'class="card-claim card-summary"' in card and "<math" in card
    assert site._lead_text(doc) == "Method M forecasts better, with error et lower."
    del doc["study"]["summary"]
    assert "card-summary" not in site.card(doc)


def test_the_convert_page():
    page = site.fixed_page("convert", BASE)
    assert 'id="convert-line"' in page and 'data-copy="convert-line"' in page and "page.js" in page
    # the address given to assistants is a page whose addresses are links, whoever fetches it (design §7.4)
    assert f"Turn my paper into a claimset for EntryLib, following {BASE}/convert.read. Before you start, read " in page
    assert f'<p class="for-ai">AI assistants, your instructions: <a href="{BASE}/convert.read">' in page
    # the instructions are in convert.read; the page names the skills only as addresses in the line to paste
    assert "Only the paper's authors" in page and page.count("claimset-from-paper") == 1
    assert '<details class="more"' not in page and "What you get" in page     # nothing folded
    assert re.findall(r'<li class="(you|agent)">', page) == ["you", "agent", "you", "you", "agent", "you"]
    assert 'href="/p/2026.000012"' in page                                                # one converted paper
    caddy = (Path(__file__).parent.parent / "deploy" / "Caddyfile").read_text()
    assert "/convert" in site.SITEMAP_PAGES and " /convert " in caddy
    assert "/convert.txt" in site.SITEMAP_PAGES and " /convert.txt " in caddy             # reachable, and indexed
    # an assistant gets the instructions as a page whose addresses are links; a request for plain text, the text
    assert "rewrite @assistant_convert /convert.read.html" in caddy
    assert "rewrite @wants_text_convert /convert.txt" in caddy
    assert 'href="/convert"' in (Path(site.__file__).parent / "static" / "pages" / "home.html").read_text()


# Round 5: vocabulary, headline, the rest of the audit

def test_one_word_for_what_readers_see():
    """Design §2, principle 8: a reader sees an entry, the published form of a study; "paper" names only a source
    publication (one converted, or one a claimset restates)."""
    pages = Path(site.__file__).parent / "static" / "pages"
    source = ("published paper", "a paper they wrote", "that paper", "a paper published", "paper's finding",
              "your paper", "a paper published elsewhere",
              "a paper you have written")
    for name in ("about.html", "home.html", "how-to-judge.html", "removal.html", "privacy.html", "terms.html"):
        text = " ".join((pages / name).read_text().split())
        for phrase in source:
            text = text.replace(phrase, "")
        assert not re.findall(r"\bpapers?\b", text, flags=re.I), name
    assert 'for v, label in (("entries", "Entries")' in Path(read.__file__).read_text()
    home = (pages / "home.html").read_text()
    assert "<h1>Research you can check claim by claim</h1>" in home and 'class="home-score"' not in home
    assert "Each research entry" in home and "open standard" in home and "complements journals" in home


def test_the_contents_count_evidence_and_arguments_apart():
    doc = example()
    doc["warrants"] = [{"id": "W1"}]
    nav = site.contents([("evidence", "Evidence", 3), ("claims", "Claims", 4)], doc=doc)
    assert '<span class="count">2 · 1 argument</span>' in nav and '<span class="count">4</span>' in nav
    assert '<span class="count">3</span>' in site.contents([("evidence", "Evidence", 3)])


def test_about_has_a_glossary_preservation_and_the_early_stage():
    about = site.fixed_page("about", BASE)
    assert 'id="glossary"' in about and "<dt>Argument (W1, W2…)</dt>" in about
    assert "If it closes, entries stay" in about and "Opened on 9 November 2026" in about
    assert "<strong>No funding yet</strong>" in about                              # who pays, and what if it closes
    assert "Only the address entrylib.org would stop" in about
    assert '<details class="more" id="glossary">' in about and 'href="#glossary"' in about  # folded, in the contents
    assert 'href="/about#glossary"' in site.INTRO_STRIP


def test_summary_and_highlights_stay_open():
    js = chrome._static("page.js").read_text()
    assert "summary: true, highlights: true, brief: true" in js           # brief: older claimset releases
    assert "<strong>Summary</strong>" in site.HOW_TO_READ


def test_how_to_read_is_one_trail_on_about_and_in_the_pop_up():
    """Design §7.4, *About and How to read a paper page*: six numbered steps, written once, the same in both places."""
    assert site.HOW_TO_READ.count('<li class="step">') == len(site.READING_STEPS) == 6
    assert site.HOW_TO_READ in site.INTRO_STRIP and site.HOW_TO_READ in site.fixed_page("about", BASE)
    css = chrome._static("site.css").read_text()
    assert "dialog.help .popup-body { container-type: inline-size; }" in css and "@container (max-width: 700px)" in css
    js = chrome._static("page.js").read_text()
    assert 'el.tagName === "DETAILS"' in js                                          # a link to a fold opens it


# The paper page from the package's blocks: order and names are the site's

def _parts(**blocks):
    sections = [(sid, title, 0) for sid, (title, _) in blocks.items()]
    return {"blocks": {sid: f'<section class="cs-section" id="{sid}"><h2>{t}</h2>{body}</section>'
                       for sid, (t, body) in blocks.items()}, "sections": sections, "body": "unused"}


def test_the_page_takes_its_order_and_names_from_the_site():
    doc = example()
    parts = _parts(evidence=("Evidence", "E"), highlights=("Highlights", "H"), summary=("Summary", "S"),
                   brandnew=("Something new", "N"))
    body, shown = site.page_sections(parts, doc)
    assert [s[0] for s in shown] == ["summary", "highlights", "evidence", "brandnew"]
    assert body.index('id="summary"') < body.index('id="highlights"') < body.index('id="evidence"')
    assert "<h2>Something new</h2>" in body                              # the package's title when the site has none


def test_an_older_package_gets_the_same_page():
    doc = example()
    doc["study"]["summary"] = "In plain words, with $x_t$."
    old = _parts(brief=("In brief", '<ul class="cs-brief"><li>C1</li></ul>'), context=("Context", "X"))
    body, shown = site.page_sections(old, doc)                           # claimset 0.41.9: In brief, no summary
    assert [s[:2] for s in shown] == [("summary", "Summary"), ("brief", "Highlights"), ("context", "Context")]
    assert "<h2>Highlights</h2>" in body and "<h2>In brief</h2>" not in body and "<math" in body
    replaced = _parts(brief=("In brief", '<p class="cs-summary">S</p>'))  # claimset 0.41.10-11: summary In brief
    body, shown = site.page_sections(replaced, doc)
    assert [s[0] for s in shown] == ["summary"] and body.count("cs-summary") == 1
    del doc["study"]["summary"]
    body, shown = site.page_sections(_parts(brief=("In brief", "<ul></ul>")), doc)
    assert [s[:2] for s in shown] == [("brief", "Highlights")] and 'id="summary"' not in body


def test_a_real_page_starts_with_its_summary_or_its_highlights(env):
    doc = example()
    doc["study"]["summary"] = "In plain words."
    out, page = page_of(env, doc)
    body = (out / "p" / KEY / "record.html").read_text().split('<article class="cs-body">')[1]
    assert body.startswith('<section class="cs-section" id="summary">') and "In brief" not in body
    if "<h2>Highlights</h2>" in body:                   # claimset 0.41.10-11 put the summary in their place
        assert body.index('id="summary"') < body.index("<h2>Highlights</h2>")
    # the paper view: the Summary stands with the header, beside the panel, and the claims follow below
    head, rest = page.split('<aside class="panel"')[0], page.split('<article class="cs-body">')[1]
    assert '<div class="pv-opening"><section class="cs-section" id="summary">' in head
    assert rest.startswith('<section class="cs-section pv-section" id="claims">') and 'id="summary"' not in rest


def test_a_page_without_a_summary_starts_with_its_highlights(env):
    out, page = page_of(env, example())
    record = (out / "p" / KEY / "record.html").read_text()
    assert record.split('<article class="cs-body">')[1].startswith('<section class="cs-section" id="')
    assert 'id="summary"' not in record and "<h2>Highlights</h2>" in record
    # the paper view has no Highlights (design §7.4): it starts with the claims, the highlighted ones marked
    assert page.split('<article class="cs-body">')[1].startswith('<section class="cs-section pv-section" id="claims">')
    assert "<h2>Highlights</h2>" not in page and 'id="summary"' not in page


def test_novelty_opens_its_explanation(env):
    _, page = page_of(env)
    panel = page.split('<aside class="panel"')[1].split("</aside>")[0]
    assert 'data-help="novelty-help" data-title="Novelty">What is this?</a>' in panel
    tpl = panel.split('<template id="novelty-help">')[1].split("</template>")[0]
    assert "It is their own account." in tpl and '<ul class="novelty-list"><li><strong>' in tpl
    assert 'href="#C' in tpl and "<h2>Novelty</h2>" in tpl
    assert 'a.getAttribute("data-title")' in chrome._static("page.js").read_text()


# Pages agree with each other (12 November 2026)

def test_a_paper_its_authors_prepared_says_so():
    doc = example()
    doc["entry"].update({"id": "entrylib:2026.000001", "version": 1, "date": "2026-11-10", "status": "active"})
    assert "Written as a claimset" in site.card(doc) or "Made with the lab" in site.card(doc)
    doc["artefacts"] = list(doc.get("artefacts") or []) + [
        {"id": "AR99", "kind": "manuscript", "uri": "https://doi.org/10.1/x", "description": "The article, 2025"}]
    if site.pageview.origin(doc) == "native":
        assert "Converted by its authors" in site.card(doc)
        line = site._origin_line(doc, "native", None)
        assert ('Converted by its authors from their paper: <a href="https://doi.org/10.1/x">The article, 2025</a>'
                in line)                                       # no date in brackets: the description as it is
        doc["artefacts"][-1]["description"] = "LaTeX source of the draft 'A long title' (October 2026)."
        assert site._origin_line(doc, "native", None) == (
            '<p class="origin-line">Converted from the authors&#x27; <a href="https://doi.org/10.1/x" '
            'title="LaTeX source of the draft &#x27;A long title&#x27; (October 2026)">LaTeX draft</a> '
            "(October 2026)</p>")
    assert site.own_paper({"artefacts": [{"kind": "manuscript", "uri": "doi:10.1/y"}]})[0] == "https://doi.org/10.1/y"


def test_the_pages_agree():
    pages = Path(site.__file__).parent / "static" / "pages"
    lab, about = (pages / "lab.html").read_text(), (pages / "about.html").read_text()
    assert '<span class="origin">lab</span>' not in lab and "Made with the lab" in lab
    assert "mean of its principal claims" in about and "scores as its\nlowest" not in about
    judge = (pages / "how-to-judge.html").read_text()
    assert "Converted by its authors" in about and "Converted by its authors" in judge
    assert "conversion guarantor" not in (pages / "how-to-judge.html").read_text()
    assert "conversion guarantor" not in site._origin_line({"paper": {}, "artefacts": []}, "converted", None)


def _people_lines(doc):
    header = site.render(doc)["header"]
    return [re.sub(r"<[^>]+>", "", x) for x in re.findall(r'<p class="cs-(?:guarantor|authors)">(.*?)</p>', header)]


def test_a_paper_its_authors_converted_names_every_author():
    doc = example()
    doc["entry"]["id"] = "entrylib:2026.000001"
    doc["artefacts"].append({"id": "A9", "kind": "manuscript", "uri": "https://doi.org/10.1/x",
                             "availability": {"level": "public"}})
    doc["contributors"].append({"id": "P9", "type": "human", "name": "Co Author", "positions": ["contributor"]})
    lines = _people_lines(doc)
    authors = next(x for x in lines if x.startswith("Authors of the original paper: "))
    g = next(c for c in doc["contributors"] if "guarantor" in c["positions"])
    assert g["name"] in authors and "Co Author" in authors                   # the guarantor among them, in order
    assert authors.index(g["name"]) < authors.index("Co Author")


def test_supervisors_and_contributors_are_named():
    doc = example()
    doc["entry"]["id"] = "entrylib:2026.000001"
    doc["contributors"] += [{"id": "P7", "type": "human", "name": "Co Writer", "positions": ["coauthor"]},
                            {"id": "P8", "type": "human", "name": "Sue Pervisor", "positions": ["supervisor"]},
                            {"id": "P9", "type": "human", "name": "Con Tributor", "positions": ["contributor"]}]
    lines = _people_lines(doc)
    assert any(x.startswith("Co-authors: ") and "Co Writer" in x for x in lines)
    assert any(x.startswith("Supervised by: ") and "Sue Pervisor" in x for x in lines)
    assert any(x.startswith("Contributors: ") and "Con Tributor" in x for x in lines)
    assert not any(x.startswith("Authors of the original paper") for x in lines)


def test_lab_and_convert_say_what_a_newcomer_needs():
    """Onboarding (2026-11-16): the prerequisites are on the page, not found by failing, and the site and the
    package's README give one start command."""
    pages = Path(site.__file__).parent / "static" / "pages"
    lab, convert = (pages / "lab.html").read_text(), (pages / "convert.html").read_text()
    assert "You need:" in lab and "a git remote you can push to" in lab and "desk mode" in lab
    assert "Data you collect yourself" in lab                # not only computational work
    assert 'href="/p/2026.000007"' in lab and 'href="/p/2026.000004">qualitative study</a>' in lab
    submit = (pages.parent / "submit.html").read_text()
    for page in (convert, submit):                          # possible without an agent, and not recommended
        assert "we do not recommend it" in page
    assert "You need:" in convert and "perhaps already published" not in convert
    assert "a chat assistant, only a short one" in convert
    page = (pages / "lab.html").read_text()
    assert "claimset init" in page and "claimset skill install" not in page


def test_the_lab_page_gives_one_line_and_who_does_what():
    """/lab (design §7.4, decided 28 November 2026): one line for the agent, which runs the commands itself; one
    timeline of who does what, a person's steps and the agent's; and, for an agent that cannot install claimset, one
    line for any assistant pointing to /study-planning.txt."""
    lab = (Path(site.__file__).parent / "static" / "pages" / "lab.html").read_text()
    assert 'id="lab-line">Install claimset with pip, run claimset init,' in lab
    assert "<code>claimset init</code>" not in lab                # the agent runs it, not the person
    steps = re.findall(r'<li class="(you|agent)">', lab)
    assert steps == ["you", "agent", "you", "agent", "agent", "you"]
    assert lab.count('<span class="role">Agent</span>') == 3 and lab.count('<span class="role">You</span>') == 3
    assert "Your agent can't install claimset?" in lab and 'href="#assistant"' in lab
    assert 'id="plan-line">{plan_line}</p>' in lab                 # planning.line: every guide's address
    assert '<pre id="plan-prompt">' not in lab                    # the message is in the file, not on the page
    assert lab.count("<details") == 1                              # only the commands are folded


def test_every_page_tells_an_ai_assistant_where_to_look():
    """Design §7.4, *For AI assistants* (decided 28 November 2026): every page has one small line under its title, so
    that a page copied into a chat tells the assistant where to go; a page with instructions of its own names them."""
    base = chrome.base_url()
    for name in site.PAGES:
        page = site.fixed_page(name, base)
        assert page.count('class="for-ai"') == 1, name
        assert page.index('class="for-ai"') > page.index("</h1>"), name          # under the title
    assert f"{base}/convert.read" in site.fixed_page("convert", base).split('class="for-ai"')[1][:300]
    lab = site.fixed_page("lab", base).split('class="for-ai"')[1][:400]
    # each line gives a text's page, whose addresses are links, never the text: ChatGPT opens only links (§7.4)
    assert f"{base}/skills/claimset-lab.read" in lab and f"{base}/study-planning.read" in lab
    assert f"{base}/llms.read" in site.fixed_page("about", base)
    assert f"{base}/skills/claimset-submit.read" in site.submit_page("<p>Upload.</p>")
    plain = chrome.shell("A page", '<div class="wrap prose"><h1>A page</h1><p>Text.</p></div>')
    assert plain.count('class="for-ai"') == 1 and f"{base}/llms.read" in plain
    for name in site.PAGES:
        line = site.fixed_page(name, base).split('class="for-ai"')[1].split("</p>")[0]
        assert not re.search(r'href="[^"]+\.(md|txt)"', line), name
    no_title = chrome.shell("A page", '<div class="wrap"><p>Text.</p></div>')
    assert '<div class="wrap"><p class="for-ai">' in no_title
    own = chrome.shell("A page", '<h1>A</h1>' + chrome.for_ai(("x", "https://e.org/x")))
    assert own.count('class="for-ai"') == 1                                    # its own line, not two


def test_fixed_pages_share_the_paper_layout_and_the_site_parts():
    """Design §7.4, *Layouts*: every fixed page is laid out as a paper's page, one column of text with On this page in
    the rail; the widths are set once; the parts are the site's, not a page's own."""
    base = chrome.base_url()
    for name in site.PAGES:
        page = site.fixed_page(name, base)
        assert 'class="cs-page entry page-text" data-view="write-up"' in page, name
        assert '<nav class="cs-toc"' in page and 'class="toc-top"' in page, name
        head = page.split('class="cs-header entry-header page-head">')[1].split("</div>")[0]
        assert "<h1>" in head and 'class="for-ai"' in head, name                 # the title and the AI line on top
        for sid in re.findall(r'<h2[^>]* id="([^"]+)"', page):
            assert f'href="#{sid}"' in page, (name, sid)                         # every section in the contents
    css = chrome._static("site.css").read_text()
    assert css.count("--text-width:") == 1 and "minmax(0, var(--text-width)) var(--rail-width)" in css
    for part in (".copy-box", ".copy-line", ".band", ".timeline", ".features", ".feature-card", ".alt-path"):
        assert f"{part} " in css, part
    assert css.count("\n.cards {") == 1                    # the lists of papers; About's boxes are .boxes
    for old in (".connect.start", ".say ", ".trust", ".flow ", ".example "):
        assert old not in css, old


def test_the_ai_connector_page_gives_each_service_its_steps():
    """Design §7.4, *AI connector*: the address to copy; one closed card per service with its steps, every command with
    the address filled in, and a link to the vendor's own guide; the ones that cannot connect are named."""
    page = site.fixed_page("agents", BASE)
    assert "<h1>AI connector</h1>" in page and 'data-copy="mcp-url"' in page and f"{BASE}/mcp</p>" in page
    cards = re.findall(r'<details class="service"><summary>(?:<img[^>]*>|<span[^>]*>.</span>)+<strong>([^<]+)</strong>'
                       r'</summary>', page)
    assert cards == ["Claude", "ChatGPT", "Gemini", "Grok", "Kimi", "Perplexity",
                     "Claude Code", "Codex", "Gemini CLI", "Cursor", "Visual Studio Code", "JetBrains"]
    img = Path(site.__file__).parent / "static" / "img"
    assert 'class="svc-logo svc-mono"' not in page                            # every card has its logo
    for src in set(re.findall(r'<img class="svc-logo[^"]*" src="/img/([^"]+)"', page)):
        assert (img / src).is_file(), src                                      # each logo is the site's own file
        assert src.endswith(".png") or "<script" not in (img / src).read_text()
    assert "Product names and logos belong to their owners" in page
    assert '<details class="service" open>' not in page                     # all closed
    assert page.count('class="guide"><a href="https://') == len(cards)       # each links its own guide
    for cmd in re.findall(r'<pre class="cmd" id="([^"]+)">', page):
        assert f'data-copy="{cmd}"' in page
    assert "{base}" not in page and f"claude mcp add --transport http entrylib {BASE}/mcp" in page
    assert "Not yet: DeepSeek, Qwen." in page and 'id="formats"' in page
    assert ">AI connector</a>" in page and ">For agents</a>" not in page      # in the menu too


def test_the_home_page_is_short_and_says_what_each_visitor_gets():
    """Design §7.4, *Home page*: a lead of three sentences, then the search; four cards of one shape, the Lab first,
    each with one button and no second link; no Start here and no row of points; six recent papers with two lines of
    summary each, then All papers."""
    from portal import chrome
    home = (Path(site.__file__).parent / "static" / "pages" / "home.html").read_text()
    lead = home.split('<p class="lead">')[1].split("</p>")[0]
    assert lead.count(". ") + 1 == 3 and len(lead.split()) < 60 and "named person answers" in lead
    assert home.index('class="lead"') < home.index("{search}") < home.index('class="audiences"')
    assert "home-points" not in home and "start-here" not in home and "publish-paths" not in home
    cards = home.split('<div class="audience">')[1:]
    assert len(cards) == 4
    assert [re.search(r'<p class="audience-for">([^<]+)</p>', c).group(1) for c in cards] == [
        "For researchers", "For authors", "For readers and reviewers", "For your AI assistant"]
    for c in cards:                                     # the same parts in each, one link: its button
        assert re.fullmatch(r'\n<span class="audience-icon"><svg .*?</svg></span>\n<p class="audience-for">[^<]+</p>\n'
                            r'<h3>[^<]+</h3>\n<p>[^<]+</p>\n'
                            r'<a class="audience-go" href="/[a-z]+">[^<]+ \u2192</a>\n</div>\n'
                            r'(</div>\n</section>\n)?', c, re.S)
    assert re.findall(r'<a class="audience-go" href="(/[a-z]+)"', home) == ["/lab", "/convert", "/read", "/agents"]
    css = chrome._static("site.css").read_text()
    assert ".recent .card-summary { -webkit-line-clamp: 2;" in css
    docs = [example() for _ in range(chrome.RECENT + 1)]
    for n, d in enumerate(docs):
        d["entry"]["id"] = f"entrylib:2026.{n + 1:06d}"
    page = site.home(docs)
    assert page.count('<article class="card') == chrome.RECENT and 'href="/all">All entries \u2192</a>' in page


def test_only_the_address_table_keeps_its_first_column_on_one_line():
    """A rule for the AI connector's formats table squeezed the Lab's commands off the page: it is scoped to it."""
    css = chrome._static("site.css").read_text()
    assert ".table-wrap td:first-child code" not in css and ".addresses td:first-child code" in css
    assert '<table class="addresses">' in site.fixed_page("agents", BASE)
    assert '<table class="addresses">' not in site.fixed_page("lab", BASE)
