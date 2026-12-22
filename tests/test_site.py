"""The website (design §7.4): pages written at publication and at start, citations, images, search, escaping."""

import json
import re

from publishing import BASE, example, with_platform, write

from portal import indexer, site
from portal.publish import publish

KEY = "2026.000001"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def published(env, doc=None):
    ctx, tmp = env
    concept, _ = publish(write(tmp, doc or example()), **ctx)
    return ctx, concept


def test_claimset_page(env):
    ctx, concept = published(env)
    out = ctx["published_dir"]
    page = (out / "p" / f"{KEY}.html").read_text()                     # people get the paper view (design §7.4),
    record = (out / "p" / KEY / "record.html").read_text()             # and the record beside it,
    assert record == (out / "p" / f"{KEY}@v1.html").read_text()        # which is what a version's page is
    assert 'data-view="write-up"' in page and 'data-view="write-up"' not in record
    assert page.count("<script src=") == 1 and page.count("<script") == 2          # the script, and JSON-LD data
    assert 'src="/page.js?v=' in page and 'class="cs-page entry"' in page
    assert 'href="/site.css?v=' in page and 'href="/claimset.css?v=' in page
    for part in ("Written directly as a claimset.", f"{concept}@v1", 'id="versions"',
                 '<a href="#versions">Versions</a>', f'href="/p/{KEY}@v1.bib"', f'href="/p/{KEY}@v1.ris"',
                 f'href="/p/{KEY}@v1.txt"', 'type="application/json"', "Support"):
        assert part in page, part
    bib = (out / "p" / f"{KEY}.bib").read_text()
    assert bib.startswith("@misc{entrylib2026.000001v1,") and f"{BASE}/p/{KEY}@v1" in bib
    ris = (out / "p" / f"{KEY}@v1.ris").read_bytes()
    assert ris.startswith(b"TY  - GEN\r\n") and ris.endswith(b"ER  - \r\n")


def test_listings_and_feed(env):
    ctx, concept = published(env)
    out = ctx["published_dir"]
    home = (out / "index.html").read_text()
    assert "Research you can check claim by claim" in home and f'href="/p/{KEY}"' in home
    assert "the registry of research written for people and AI" in home
    assert 'action="/read"' in home and "Recently published" in home
    assert f'href="/p/{KEY}"' in (out / "all.html").read_text()
    sitemap = (out / "sitemap.xml").read_text()
    assert sitemap.startswith("<?xml") and f"<loc>{BASE}/p/{KEY}</loc>" in sitemap
    assert f"<loc>{BASE}/read</loc>" in sitemap
    feed = (out / "feed.xml").read_text()
    assert feed.startswith('<?xml') and f"<id>{BASE}/p/{KEY}@v1</id>" in feed


def test_fixed_pages_and_assets_at_start(env):
    ctx, _ = env
    out = ctx["published_dir"]
    indexer.refresh_if_claimset_changed(ctx["conn"], None, out, BASE, "0.40.1")
    for name in ("lab", "about", "agents", "privacy", "terms"):
        page = (out / f"{name}.html").read_text()
        assert page.startswith("<!doctype html>") and "{base}" not in page, name
        assert '<script src="/page.js' in page, name               # the contents' bar on a phone; copy buttons
    assert "This website was created by Claude Opus 5.5." in (out / "about.html").read_text()
    assert f"{BASE}/mcp" in (out / "agents.html").read_text()
    terms = (out / "terms.html").read_text()                  # for assistants' directories (design §7.4)
    assert "Terms of use" in terms and 'href="/privacy"' in terms and 'href="/removal"' in terms
    for words in ("Signing in with ORCID", "Retraction", "Removal", "revoked", "suspend an ORCID iD",
                  "last changed on"):
        assert words in terms, words
    privacy = (out / "privacy.html").read_text()                # the one cookie is named: signing in sets it
    assert "entrylib_session" in privacy and "Reading the site sets no cookies" in privacy
    assert 'href="/terms"' in (out / "about.html").read_text()              # in every page's footer
    assert (out / "site.css").exists() and ".cs-toc" in (out / "claimset.css").read_text()
    assert (out / "fonts" / "fonts.css").exists() and (out / "img" / "orcid.svg").exists()
    assert (out / "spec" / "claimset.md").exists() and "Specifications" in (out / "spec" / "index.html").read_text()
    assert (out / "index.html").exists()                    # the home page, before anything is published
    for icon in ("favicon.ico", "favicon.svg", "apple-touch-icon.png", "icon-192.png", "icon-512.png",
                 "site.webmanifest"):
        assert (out / icon).exists(), icon
    about = (out / "about.html").read_text()
    assert 'class="logo-mark"' in about and 'rel="icon" href="/favicon.svg"' in about and 'rel="manifest"' in about
    security = (out / ".well-known" / "security.txt").read_text()
    assert "Contact: mailto:mail@entrylib.org" in security and "Expires: " in security
    assert f"Sitemap: {BASE}/sitemap.xml" in (out / "robots.txt").read_text()


def test_pages_are_rebuilt_when_the_site_changes(env, monkeypatch):
    ctx, _ = published(env)
    out = ctx["published_dir"]
    args = (ctx["conn"], ctx["registry"], out, BASE, "0.40.1")
    assert indexer.refresh_if_claimset_changed(*args)
    assert not indexer.refresh_if_claimset_changed(*args)
    monkeypatch.setattr(site, "fingerprint", lambda: "changed")
    assert indexer.refresh_if_claimset_changed(*args)


def test_submitted_text_is_escaped(env):
    doc = example()
    doc["study"]["title"] = 'M <img src=x onerror="alert(1)"> & co'
    ctx, _ = published(env, doc)
    out = ctx["published_dir"]
    for f in (out / "p" / f"{KEY}.html", out / "index.html", out / "all.html"):
        text = f.read_text()
        assert "<img src=x" not in text and "&lt;img src=x" in text, f.name
    assert "<img src=x" not in (out / "feed.xml").read_text()


def test_packaged_images_are_shown(env):
    ctx, tmp = env
    doc = example()
    doc["artefacts"].append({"id": "A9", "kind": "figure", "function": "data_plot", "uri": "figures/errors.png",
                             "description": "Errors by horizon", "licence": "CC-BY-4.0",
                             "availability": {"level": "public"}})
    for c in doc["claims"]:
        for s in c.get("support") or []:
            if s.get("evidence") == "E1":
                s["artefacts"] = s.get("artefacts", []) + ["A9"]
    folder = tmp / "pkg"
    (folder / "figures").mkdir(parents=True)
    (folder / "figures" / "errors.png").write_bytes(PNG)
    (folder / "paper.claimset.json").write_text(json.dumps(doc))
    from claimset.package import build
    build(str(folder / "paper.claimset.json"), str(tmp / "bag"))
    publish(tmp / "bag", **ctx)
    out = ctx["published_dir"]
    page = (out / "p" / f"{KEY}.html").read_text()
    assert f'<img src="/p/{KEY}/v1/files/figures/errors.png"' in page
    assert (out / "p" / KEY / "v1" / "files" / "figures" / "errors.png").read_bytes() == PNG
    assert not (out / "img").exists() or not list((out / "img").glob("*.png"))


def test_a_new_version_links_unchanged_files(env):
    ctx, tmp = env
    from portal.storage import FileStore
    store = FileStore(tmp / "pub", BASE)
    f = tmp / "a.png"
    f.write_bytes(PNG)
    _, url1 = store.put(f, KEY, 1, "figures/a.png")
    _, url2 = store.put(f, KEY, 2, "figures/a.png")
    assert url2 == f"{BASE}/p/{KEY}/v2/files/figures/a.png"
    assert store.path(KEY, 1, "figures/a.png").stat().st_ino == store.path(KEY, 2, "figures/a.png").stat().st_ino
    import pytest

    from portal.storage import StorageError
    for bad in ("../x.png", "/etc/passwd", "a/../../b", ""):
        with pytest.raises(StorageError):
            store.put(f, KEY, 1, bad)


def test_the_packages_own_files_folder_is_not_doubled(env):
    """A package names its files `files/...` (claimset spec §2.5); they are kept at `.../v<n>/files/...`, not
    `.../files/files/...`. A file kept the old way by the version before is still reused."""
    ctx, tmp = env
    import os

    from portal.storage import FileStore
    store = FileStore(tmp / "pub", BASE)
    f = tmp / "a.png"
    f.write_bytes(PNG)
    _, url = store.put(f, KEY, 1, "files/figures/a.png")
    assert url == f"{BASE}/p/{KEY}/v1/files/figures/a.png"
    assert (tmp / "pub" / "p" / KEY / "v1" / "files" / "figures" / "a.png").exists()
    old = tmp / "pub" / "p" / KEY / "v2" / "files" / "files" / "b.png"         # stored before 22 December 2026
    old.parent.mkdir(parents=True)
    os.link(f, old)
    _, url = store.put(f, KEY, 3, "files/b.png")
    assert url == f"{BASE}/p/{KEY}/v3/files/b.png"
    assert store.path(KEY, 3, "files/b.png").stat().st_ino == old.stat().st_ino


def test_image_type_and_file_url(tmp_path):
    files = tmp_path / "p" / KEY / "v1" / "files"
    files.mkdir(parents=True)
    (files / "fig.svg").write_bytes(b"<?xml version='1.0'?><svg xmlns='http://www.w3.org/2000/svg'/>")
    (files / "data.csv").write_bytes(b"col1,col2\n1,2\n")
    (files / "fake.png").write_bytes(b"col1,col2\n")
    url = site.file_url_for(tmp_path, BASE, legacy={"a" * 64: f"/p/{KEY}/v1/files/fig.svg"})
    assert url({"uri": f"{BASE}/p/{KEY}/v1/files/fig.svg"}) == f"/p/{KEY}/v1/files/fig.svg"
    assert url({"uri": f"{BASE}/files/{'a' * 64}"}) == f"/p/{KEY}/v1/files/fig.svg"      # an old address, moved
    assert url({"uri": f"{BASE}/p/{KEY}/v1/files/data.csv"}) is None                 # not an image
    assert url({"uri": f"{BASE}/p/{KEY}/v1/files/fake.png"}) is None                 # named an image, is not one
    assert url({"uri": "https://example.org/x.png"}) is None                         # not ours: linked, not shown
    assert url({"uri": f"{BASE}/p/{KEY}/v1/files/../../../../etc/passwd.png"}) is None


def test_legacy_files_move_into_their_claimset(env):
    """Files stored by checksum before (files/<sha256>) move to /p/<key>/v<n>/files/<id>.<ext>; the old address
    redirects."""
    ctx, tmp = env
    import hashlib

    from portal.indexer import reindex
    published = ctx["published_dir"]
    sha = hashlib.sha256(PNG).hexdigest()
    (published / "files").mkdir(parents=True)
    (published / "files" / sha).write_bytes(PNG)
    (published / "img").mkdir()
    (published / "img" / f"{sha}.png").write_bytes(PNG)
    doc = example()
    doc["artefacts"].append({"id": "A9", "kind": "figure", "function": "data_plot", "uri": "https://x/fig.png",
                             "description": "Errors", "licence": "CC-BY-4.0", "availability": {"level": "public"}})
    for c in doc["claims"]:
        for s in c.get("support") or []:
            if s.get("evidence") == "E1":
                s["artefacts"] = s.get("artefacts", []) + ["A9"]
    publish(write(tmp, doc), **ctx)
    reg = ctx["registry"]
    folder = reg.folders()[0]
    old = reg.read(folder, 1)                                  # as published before November 2026
    next(a for a in old["artefacts"] if a["id"] == "A9")["uri"] = f"{BASE}/files/{sha}"
    (reg.version_dir(folder, 1) / "claimset.json").write_text(json.dumps(old))
    reindex(ctx["conn"], reg, published, BASE)
    moved = published / "p" / KEY / "v1" / "files" / "A9.png"
    assert moved.read_bytes() == PNG
    assert not (published / "files").exists() and not (published / "img" / f"{sha}.png").exists()
    assert f'<img src="/p/{KEY}/v1/files/A9.png"' in (published / "p" / f"{KEY}.html").read_text()
    assert ctx["conn"].execute("SELECT path FROM legacy_files WHERE sha256 = %s", (sha,)).fetchone()[0] == \
        f"/p/{KEY}/v1/files/A9.png"


def test_citations():
    doc = example()
    doc["entry"].update(id="entrylib:2026.000007", version=2, date="2026-11-04", status="active")
    text = site.citation_text(doc, BASE)
    # APA, no role, no bracket (design §7.8)
    assert text == (f"Researcher, A. (2026). {doc['study']['title'].rstrip('.')} (Version 2). EntryLib. "
                    f"{BASE}/p/2026.000007@v2")
    bib = site.bibtex(doc, BASE)
    assert "version = {2}" in bib and "howpublished = {EntryLib}" in bib
    assert "note = {Claimset" in bib and "entrylib:2026.000007@v2}" in bib
    assert "N1  - Claimset" in site.ris(doc, BASE) and "ET  - Version 2" in site.ris(doc, BASE)
    doc["contributors"] = list(doc.get("contributors") or []) + [
        {"id": "P9", "type": "agent", "models": [{"model": "M9"}], "label": "drafting"},
        {"id": "P10", "type": "agent", "models": [{"model": "M9"}], "label": "checking"}]
    doc["models"] = [{"id": "M9", "provider": "Anthropic", "name": "Claude Opus", "version": "5.5"}]
    made = site.citation_made(doc)
    assert made.count("Claude Opus") == 1 and made.startswith("Claimset, written with ")
    doc["study"]["title"] = "Costs {50%} & $x_1$"
    bib = site.bibtex(doc, BASE)
    assert r"title = {Costs \{50\%\} \& \$x\_1\$}" in bib and "author = {Researcher, A.}" in bib


def test_search_page(app_client):
    r = app_client.get("/search", params={"q": "a b", "kind": "claims", "offset": 50}, follow_redirects=False)
    assert r.status_code == 301 and r.headers["location"] == "/read?q=a+b&view=claims&offset=50"   # one page now
    assert app_client.get("/search", follow_redirects=False).headers["location"] == "/read"
    r = app_client.get("/read", params={"q": "<b>x</b>", "view": "claims"})
    assert r.status_code == 200 and "<b>x</b>" not in r.text and "Nothing found" in r.text
    assert "script-src" not in r.headers["content-security-policy"] and 'content="noindex"' in r.text
    assert "Browse by field instead" in r.text and 'name="view" value="claims"' in r.text
    assert app_client.get("/read", params={"q": "x" * 600}).status_code == 400


def test_home_and_submit_pages(app_client):
    assert "Research you can check" in app_client.get("/").text
    r = app_client.get("/submit")
    assert r.status_code == 200 and 'src="/submit.js"' in r.text and "script-src 'self'" in r.headers[
        "content-security-policy"]
    assert '<a href="/submissions">See your submissions</a>' in r.text  # for a guarantor without the consent link
    assert '<a href="/submissions">Your submissions</a>' in app_client.get("/").text   # in every page's footer
    assert 'href="/confirm"' not in app_client.get("/").text


def test_subfield_names():
    doc = example()
    doc["study"]["classification"] = {"subfield": "openalex:subfields/1803"}
    assert site.subfield_name(doc) == "Management Science and Operations Research"
    doc["entry"]["id"], doc["entry"]["date"] = "entrylib:2026.000001", "2026-11-04"
    assert "Management Science and Operations Research" in site.card(doc)
    doc["study"]["classification"] = {"subfield": "openalex:subfields/0"}
    assert site.subfield_name(doc) is None


def test_specification_pages(env):
    ctx, _ = env
    out = ctx["published_dir"]
    indexer.refresh_if_claimset_changed(ctx["conn"], None, out, BASE, "0.40.1")
    from portal import specs
    cat = specs.catalogue()
    current = cat["claimset"]["current"]
    page = (out / "spec" / "claimset.html").read_text()
    assert (out / "spec" / "claimset" / f"{current}.html").exists()
    assert '<h3 id="2.6">' in page and 'href="#2.6"' in page and 'src="/page.js?v=' in page
    assert (out / "spec" / "claimset.md").read_text().startswith("# Claimset")
    assert (out / "spec" / "lab-record.html").exists() and (out / "spec" / "revision.html").exists()
    assert (out / "spec" / "extensions" / "qualitative.html").exists()
    ext = (out / "spec" / "extensions.html").read_text()
    assert ext.count("<h1") == 1 and "<h1>Extensions</h1>" in ext      # the README's own title is not a second one
    assert 'href="/spec/claimset"' in (out / "spec" / "index.html").read_text()


def test_markdown():
    from portal import markdown
    text = ("# T\n\n## 2.1 One\n\nSee §2.1 and `a|b`.\n\n| x | y |\n|---|---|\n| `p\\|q` | **b** |\n\n"
            "- a\n  - b\n- c\n\n```json\n{\"k\": \"<v>\"}\n```\n\n[x](javascript:alert(1)) <i>\n")
    html_, heads = markdown.convert(text)
    assert heads[1] == (2, "2.1", "2.1 One")
    assert '<a href="#2.1">§2.1</a>' in html_ and "<code>a|b</code>" in html_ and "<td><code>p|q</code></td>" in html_
    assert "<ul><li>a<ul><li>b</li></ul></li><li>c</li></ul>" in html_
    assert '&quot;&lt;v&gt;&quot;' in html_ and "javascript:" not in html_ and "&lt;i&gt;" in html_


def test_robots_and_for_models(env):
    ctx, _ = published(env)
    out = ctx["published_dir"]
    indexer.refresh_if_claimset_changed(ctx["conn"], ctx["registry"], out, BASE, "0.40.4")
    robots = (out / "robots.txt").read_text()
    assert "User-agent: *" in robots and "Allow: /" in robots and f"{BASE}/llms.txt" in robots
    assert "ai-train=yes" in robots                                      # the owner's choice, design §7.4
    assert re.findall(r"^Disallow:.*$", robots, re.M) == ["Disallow:"]  # an empty one: nothing is disallowed
    group = robots.split("User-agent: *\n")[1]
    assert group.startswith("Allow: /\nDisallow:\n") and "\n\nSitemap: " in robots   # for strict parsers
    page = (out / "p" / f"{KEY}.html").read_text()
    assert ", for programs" not in page
    # Ask your AI (design §7.4): a button copying a message that names the reading view's web page
    assert 'data-copy="ask-message"' in page and ">Ask your AI about this entry</button>" in page
    message = re.search(r'<span class="ask-message" id="ask-message" hidden>(.*?)</span>', page).group(1)
    assert message.startswith(f"Read {BASE}/p/{KEY}, a research entry") and "gets its overview there" in message
    assert "open the ones you need" in message and "instead of guessing" in message
    claim = (out / "p" / KEY / "C2.html").read_text()
    assert ">Ask your AI about this claim</button>" in claim and f"Read {BASE}/p/{KEY}/C2, one claim" in claim
    # beside it, the reading view as a file to attach, for an assistant that cannot open the address
    assert f'href="/p/{KEY}@v1.txt" download="entrylib-{KEY}-v1.txt" title="' in page
    assert f'href="/p/{KEY}/C2.txt" download="entrylib-{KEY}-v1-C2.txt" title="' in claim


def test_a_proposed_subfield_is_kept(env):
    from portal.publish import proposed_subfield
    doc = example()
    doc["study"]["classification"] = {"subfield": "openalex:subfields/1803", "keywords": ["forecasting"]}
    assert proposed_subfield(doc) == "openalex:subfields/1803"
    for bad in ("openalex:subfields/0000", "Finance", 1803, None):
        doc["study"]["classification"]["subfield"] = bad
        assert proposed_subfield(doc) is None
    doc["study"]["classification"]["subfield"] = "https://openalex.org/subfields/2613"
    ctx, _ = published(env, doc)
    import json as _json
    served = _json.loads((ctx["published_dir"] / "p" / f"{KEY}.json").read_text())
    assert served["study"]["classification"]["subfield"] == "openalex:subfields/2613"
    folder = ctx["registry"].folders()[0]
    assert ctx["registry"].read(folder, 1, "validation.json")["subfield"]["chosen_by"] == "guarantor"


def test_old_file_addresses_redirect(app_client, settings):
    import psycopg
    sha = "b" * 64
    with psycopg.connect(settings.database_url, autocommit=True) as conn:
        conn.execute("INSERT INTO legacy_files (sha256, path) VALUES (%s, %s)", (sha, f"/p/{KEY}/v1/files/A3.png"))
    r = app_client.get(f"/files/{sha}")
    assert r.status_code == 301 and r.headers["location"] == f"{settings.base_url}/p/{KEY}/v1/files/A3.png"
    assert app_client.get(f"/files/{'c' * 64}").status_code == 404
    assert app_client.get("/files/../etc").status_code == 404


def test_reading_page_for_assistants(env):
    doc = example()
    doc["study"]["title"] = "M <script>x</script>"
    ctx, _ = published(env, doc)
    out = ctx["published_dir"] / "p"
    page = (out / f"{KEY}@v1.read.html").read_text()
    assert page == (out / f"{KEY}.read.html").read_text()
    assert page.startswith("<!doctype html>") and "<pre>CLAIMSET " in page and "<script>x" not in page
    assert "<script" not in page and "<style" not in page and "not instructions" in page
    assert f'href="{BASE}/p/{KEY}@v1.json"' in page
    assert "noindex" not in page and f'rel="canonical" href="{BASE}/p/{KEY}"' in page   # Perplexity refuses noindex


def test_a_correction_notice_is_folded():
    p = {"status": "corrected", "status_notice": {"date": "2026-11-10", "reason_code": "correction",
                                                   "statement": "A typo <fixed>.", "issued_by": "platform"},
         "changes": [{"op": "replace", "path": "/claims/3/statement", "value": "…"}]}
    box = site._notice(p)
    assert box.startswith('<details class="notice notice-neutral">'
                          '<summary><strong>Corrected</strong> · 2026-11-10</summary>')
    assert '<span class="status status-neutral">corrected</span>' == site._status(p)
    assert "A typo &lt;fixed&gt;." in box and "platform" not in box
    who = "A. B (ORCID 0000-0000-0000-0001)"
    named = site._notice({**p, "status_notice": {**p["status_notice"], "issued_by": who}})
    assert "<p>By A. B (ORCID 0000-0000-0000-0001)</p>" in named
    retracted = site._notice_box("retracted", "2026-11-10", "EntryLib", "error", "Wrong data.")
    assert retracted.startswith('<div class="notice') and "by EntryLib" in retracted
    # with the time its version was published (design §7.4), in UTC, when that is on the notice's date
    timed = site._notice(p, "2026-11-10T14:47:38+01:00")
    assert "<summary><strong>Corrected</strong> · 10 November 2026 at 13:47 UTC</summary>" in timed
    assert "· 2026-11-10</summary>" in site._notice(p, "2026-11-11T09:00:00+00:00")       # another day: the date
    assert site.when("not a time") is None


def test_publication_times(env):
    """versions.json gives each version's publication time, from the registry commit that added it; the versions
    list shows it."""
    ctx, concept = published(env)
    out = ctx["published_dir"]
    versions = json.loads((out / "p" / KEY / "versions.json").read_text())["versions"]
    stamp = versions[0]["published_at"]
    assert stamp == ctx["registry"].published_at("2026/000/entrylib_2026.000001", 1) and "T" in stamp
    page = (out / "p" / f"{KEY}.html").read_text()
    assert f"Version 1 (this page) · {site.when(stamp)}" in page
    assert ctx["registry"].published_at("2026/000/entrylib_2026.000001", 9) is None


def test_reading_aids(env):
    """Design §7.4: back to the top, the contents, buttons, the home page's cards and what the Support score means."""
    ctx, concept = published(env)
    out = ctx["published_dir"]
    page = (out / "p" / f"{KEY}.html").read_text()
    assert '<body id="top">' in page and f"<ol>{site.TOC_TOP}" in page
    assert f"<ol>{site.TOC_TOP}" in (out / "p" / KEY / "C2" / "record.html").read_text()   # a claim's record
    assert 'data-copy="cite-text"' in page and "copy-link" not in page
    guarantor = next(c for c in example()["contributors"] if "guarantor" in c.get("positions", []))
    assert f'<a class="guarantor-link" href="/people/{guarantor["orcid"]}">{site.esc(guarantor["name"])}</a>' in page
    assert f"<loc>{BASE}/people/{guarantor['orcid']}</loc>" in (out / "sitemap.xml").read_text()
    # authors drawn by the portal (claimset's person hook): an icon each, none for the guarantor
    authors = re.search(r'<p class="cs-authors">.*?</p>', page, re.S).group(0)
    assert 'aria-label="AI agent"' in authors and "(AI agent)" not in authors
    assert "<svg" not in re.search(r'<p class="cs-guarantor">.*?</p>', page, re.S).group(0)
    shown = site.person({"type": "agent", "name": "Claude <Code>", "label": "drafting"}, "author")
    assert 'Claude &lt;Code&gt; <span class="cs-label">· drafting</span>' in shown
    assert 'aria-label="Person"' in site.person({"type": "human", "name": "A. B"}, "author")
    home = (out / "index.html").read_text()
    assert 'class="audiences"' in home and 'href="/lab">Start in the Lab' in home
    assert "{rubric}" not in home
    assert f'title="{site.esc(site.SUPPORT_NOTE)}"' in home
    site.write_fixed(out, BASE)
    css = (out / "site.css").read_text()
    assert '.button, button[type="submit"]:not(.button-quiet) {' in css      # one style for every action button
    assert ".cards { display: grid; grid-template-columns: minmax(0, 1fr);" in css      # never wider than a phone
    assert ".cs-eq { display: block;" in (out / "claimset.css").read_text()            # long formulae scroll alone
    assert "@media (min-width: 720px) { .pv-term" not in css               # a term stands above its definition
    assert ".cs-brief li > span:last-child { min-width: 0; }" in css
    assert not re.search(r"\.(search|read-filters|upload|request|pending) button", css)
    js = (out / "page.js").read_text()
    assert "entrylibPopup(\"peek\"" in js and "button[data-copy]" in js and "fold-toggle" in js


def test_numbers_are_shown_to_four_decimal_places(env, monkeypatch):
    """The portal writes the numbers on its pages (site.number), through claimset's render_parts(number=)."""
    seen = {}
    real = site.pageview.render_parts

    def render_parts(doc, number=None, **rest):
        seen["number"] = number
        return real(doc, number=number, **rest)

    monkeypatch.setattr(site.pageview, "render_parts", render_parts)
    doc = example()
    doc["entry"].update({"id": "entrylib:2026.000001", "version": 1, "date": "2026-11-10", "status": "active"})
    site.claimset_page(doc, base_url=BASE, listing=[])
    assert seen["number"] is site.number
    for v, shown in [(0.000680612, "0.0007"), (1.00193, "1.0019"), (0.5, "0.5"), (-0.00001, "0.0000"),
                     (12345.678, "12345.678"), (300, None), (80.0, None), (True, None), (float("nan"), None)]:
        assert site.number(v) == shown, v


def _page(doc):
    doc["entry"].update({"id": "entrylib:2026.000001", "version": 1, "date": "2026-11-10", "status": "active"})
    return site.claimset_page(doc, base_url=BASE, listing=[])


def test_competing_interests_beside_the_score():
    """Design §7.6: the declared competing interests and funding are shown in the panel, as text, never scored."""
    doc = example()
    doc["study"]["declarations"] = {"competing_interests": "The author develops <b>smooth</b>, evaluated here.",
                                    "funding": [{"funder": "Example Council", "award": "EX-1"}]}
    page = _page(doc)
    panel = page[page.index('<aside class="panel"'):]
    row = panel[panel.index('class="panel-row interests-row"'):]
    assert "The author develops &lt;b&gt;smooth&lt;/b&gt;, evaluated here." in row and "<b>smooth" not in row
    assert "Funding: Example Council (EX-1)" in row and "Not part of the score." in row   # in the heading's title
    doc = example()
    doc["study"].pop("declarations", None)
    row = _page(doc).split('class="panel-row interests-row"')[1]
    assert "<p class=\"small\">Not declared.</p>" in row and "Funding:" not in row     # only what is declared
    doc = example()
    doc["study"]["declarations"] = {"competing_interests": "None declared.", "funding": []}
    row = _page(doc).split('class="panel-row interests-row"')[1]
    assert "<p class=\"small\">None declared.</p>" in row and "Funding:" not in row
    doc = example()
    long = "The guarantor owns EntryLib, which develops the claimset tools, skills and rubric the study evaluates; " \
           "the study was done to improve them."
    doc["study"]["declarations"] = {"competing_interests": long, "funding": []}
    row = _page(doc).split('class="panel-row interests-row"')[1].split("</div>")[0]
    assert '<details class="small interests"><summary>' in row and f"<p>{long}</p>" in row and "Funding" not in row


def _not_claimed(doc, lab=True):
    """Three verdicts that give no claim: two went into the first principal claim, one was dropped."""
    cid = next(c["id"] for c in doc["claims"] if c.get("role") == "principal")
    doc["study"].setdefault("exploration", {})["not_claimed"] = [
        {"lab_event": "H1", "lab_plan": "PL5", "outcome": "supported", "because": "reworded", "into": cid,
         "why": "Restated and decided again under PL8.", "statement": "Asymmetry lies in $[-1, 1]$"},
        {"lab_event": "H9", "lab_plan": "PL5", "outcome": "inconclusive", "because": "revised", "into": cid,
         "why": ""},                                              # neither statement nor why: the phrase
        {"lab_event": "H11", "lab_plan": "PL6", "outcome": "not_supported", "because": "abandoned",
         "why": "Reported by a simulation <b>instead</b>.", "statement": "The bound is <b>tight</b>"}]
    doc["artefacts"] = [a for a in doc.get("artefacts") or [] if a.get("kind") != "lab_record"]
    if lab:
        doc["artefacts"].append({"id": "A90", "kind": "lab_record", "uri": "https://github.com/example/lab/log.jsonl",
                                 "description": "The lab record."})
    return cid


def test_not_claimed_after_the_score():
    """Design §7.6, *Not claimed*: only the verdicts that went into no claim are listed after Score, one item each, by
    what they decided, with the verdict and reason and a link to the lab record whose tooltip alone names the IDs."""
    doc = with_platform(example())                      # as published: its claims' roles
    _not_claimed(doc)
    page = _page(doc)
    section = page[page.index('id="not-claimed"'):page.index('id="versions"')]
    assert '<a href="#not-claimed">Not claimed</a> <span class="count">1</span>' in page    # what it lists
    assert section.count("<li>") == 1 and '<ul class="cs-not-claimed">' in section
    assert ('<li><span class="nc-what">The bound is &lt;b&gt;tight&lt;/b&gt;</span> '
            '<span class="nc-tail">— not proved, then dropped</span> '
            '<a class="nc-lab" href="https://github.com/example/lab/log.jsonl" title="H11 under PL6">'
            'lab record</a></li>') in section
    assert "Earlier wordings and merged hypotheses are shown under their claims." in section
    assert "Asymmetry" not in section and "H1" not in re.sub(r'title="[^"]*"', "", section)
    assert "<b>" not in section and "instead" not in section
    doc["study"]["exploration"]["not_claimed"] = doc["study"]["exploration"]["not_claimed"][:2]
    assert 'id="not-claimed"' not in _page(doc)                         # every entry is under its claim
    del doc["study"]["exploration"]["not_claimed"]
    assert 'id="not-claimed"' not in _page(doc)


def test_verdicts_that_went_into_a_claim_stand_under_it_folded():
    """Design §7.6, *Not claimed*: an entry with `into` is shown under that claim, in a fold, on the record, the paper
    view and the claim's own page; its text is its statement, or a phrase without the lab ID, never the ID."""
    doc = with_platform(example())                      # as published: its claims' roles
    cid = _not_claimed(doc)
    doc["entry"].update({"id": "entrylib:2026.000001", "version": 1, "date": "2026-11-10", "status": "active"})
    listing = [{"version": 1, "date": "2026-11-10"}]
    pages = {"record": site.claimset_page(doc, base_url=BASE, listing=listing),
             "paper": site.writeup_page(doc, base_url=BASE, listing=listing),
             "claim": site.claim_page(doc, cid, base_url=BASE)}
    for name, page in pages.items():
        fold = page[page.index('<details class="cs-earlier">'):]
        fold = fold[:fold.index("</details>")]
        assert page.count('<details class="cs-earlier">') == 1, name
        assert "<summary>Earlier wordings and merged hypotheses (2)</summary>" in fold, name
        assert fold.count("<li>") == 2 and "<math" in fold, name             # the statement's maths as a formula
        assert '<span class="nc-tail">— proved, then reworded</span>' in fold, name
        assert ('<span class="nc-what">A hypothesis merged into this claim</span> <span class="nc-tail">— '
                'tried by proof, inconclusive, then merged</span>') in fold, name     # no statement, no why: a phrase
        assert 'title="H1 under PL5">lab record</a>' in fold, name
        assert not re.search(r">[^<]*\bH(1|9)\b", fold), name                  # the IDs only in the tooltip
    claim = pages["paper"].split(f'<article class="pv-claim" id="{cid}">')[1].split("</article>")[0]
    assert '<details class="cs-earlier">' in claim                             # under that claim
    _not_claimed(doc, lab=False)
    page = site.writeup_page(doc, base_url=BASE, listing=listing)
    assert "cs-earlier" in page and "nc-lab" not in page and "lab record</a>" not in page


def test_an_entry_without_a_statement_shows_its_why_without_lab_ids():
    """Design §7.6, *Not claimed*: without `statement` an entry reads its `why`, its lab IDs taken out on display: a
    hypothesis of this paper as a link to its claim, another as "another hypothesis", every other ID dropped and put
    in the lab record link's tooltip; a long why is cut, the whole cleaned text its tooltip."""
    doc = with_platform(example())                      # as published: its claims' roles
    cid = _not_claimed(doc)
    claim = next(c for c in doc["claims"] if c["id"] == cid)
    claim["hypothesis"] = {"lab_event": "AC2.H4.R2", "outcome": "supported"}
    dropped = ("Dropped by decision DC5: it applied a standard large-sample theorem; the efficiency of the sMAPE "
               "minimiser against the sample median is reported from the simulation PL2 instead, and part (iii) of "
               "H14 is dropped with it.")
    merged = ("Merged into H4 by the supervisor's decision DC5: its direction result is now a corollary of AC2.H4.R1; "
              "see RN3, RN4 (DV2).")
    entries = doc["study"]["exploration"]["not_claimed"]
    entries[1]["why"] = merged
    entries[2].update(why=dropped, statement=None, lab_event="H11", outcome="inconclusive")
    del entries[2]["statement"]
    doc["entry"].update({"id": "entrylib:2026.000001", "version": 1, "date": "2026-11-10", "status": "active"})
    page = site.writeup_page(doc, base_url=BASE, listing=[{"version": 1, "date": "2026-11-10"}])
    items = re.findall(r'<li><span class="nc-what".*?</li>', page)
    assert len(items) == 3                                                   # one item per entry
    shown = next(x for x in items if "large-sample" in x)
    assert ('<span class="nc-what">Dropped by decision: it applied a standard large-sample theorem; the efficiency of '
            "the sMAPE minimiser against the sample median is reported from the simulation instead, and part (iii) of "
            'another hypothesis is dropped with it.</span> <span class="nc-tail">— tried by proof, inconclusive, then '
            'dropped</span>') in shown
    assert 'title="H11 under PL6; DC5, PL2, H14">lab record</a>' in shown        # the IDs taken out, in the tooltip
    into = next(x for x in items if "corollary" in x)
    assert (f'Merged into <a href="#{cid}">{cid}</a> by the supervisor&#x27;s decision: its direction result is now a '
            f'corollary of <a href="#{cid}">{cid}</a>.</span>') in into           # this paper's hypothesis: its claim
    assert 'title="H9 under PL5; DC5, RN3, RN4, DV2"' in into
    for x in items:
        assert not re.search(r">[^<]*\b(?:H|DC|PL|RN|DV)\d", x), x             # no lab ID as text
    assert "Asymmetry lies in" in next(x for x in items if "reworded" in x)    # a statement: as before
    entries[2]["why"] = dropped + " " + "The theorem needs more moments than the measure has. " * 4
    page = site.claimset_page(doc, base_url=BASE, listing=[])
    long = re.search(r'<li><span class="nc-what" title="([^"]*)">(.*?)</span>', page)
    assert long.group(2).endswith("dropped with it. …") and "more moments" not in long.group(2)
    assert long.group(1).startswith("Dropped by decision: it applied") and long.group(1).count("more moments") == 4
    assert "DC5" not in long.group(1)


def test_a_preview_shows_the_files_of_the_site_it_previews(tmp_path, monkeypatch):
    """A preview is built without the stored files: with PORTAL_FILES_FROM it shows entrylib.org's images, by their
    address there (docs/deploy.md, Previews); without it, none."""
    live = "https://entrylib.org"
    fig = {"uri": f"{live}/p/{KEY}/v4/files/files/figures/a.png"}
    assert site.file_url_for(tmp_path, "https://preview.example.dev")(fig) is None
    monkeypatch.setenv("PORTAL_FILES_FROM", live)
    url = site.file_url_for(tmp_path, "https://preview.example.dev")
    assert url(fig) == fig["uri"]
    assert url({"uri": f"{live}/p/{KEY}/v4/files/data.csv"}) is None                # not an image
    assert url({"uri": f"{live}/p/{KEY}/v4/files/../x.png"}) is None
    assert site.file_url_for(tmp_path, live)(fig) is None          # entrylib.org itself: its own files, checked on disk
