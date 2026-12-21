"""EntryLib's good practice for planning a study on entrylib.org and the message of /lab (design §7.4, *Planning a
study*): every guide of the study-planning repository, as the claimset package reads it, as a page and as text; the
message that carries the guides themselves, and the short message /lab copies; a refresh when the repository moves
on."""

import json
from pathlib import Path

from publishing import BASE

from portal import indexer, markdown, planning, reading, site

GUIDE = ("# {title}\n\nVersion 0.2 (draft) · 2026-11-13\n\n## Principle\n\nWhy.\n\n## first-entry\n\n"
         "- **Default:** do this ([Someone 2020](https://doi.org/10.1/x)).\n\n## References\n\n"
         "- Someone, A. (2020). A paper. *A Journal*, 1. [doi:10.1/x](https://doi.org/10.1/x)\n"
         "- Other, B. (1999). A book. <https://example.org/book>\n")
README = ("# Good practice for planning a study\n\nDefaults for the choices a study makes.\n\n"
          "| Field | Kinds of study |\n|---|---|\n| [prediction](prediction/README.md) | predictions |\n\n"
          "## What a guide holds\n\n- A principle first; see [prediction/evaluation.md](prediction/evaluation.md).\n")
ROUTES = ("# Prediction\n\n## Routes\n\n- A forecasting study: [first-entry](evaluation.md#first-entry), then "
          "[design](../inference/design.md#first-entry).\n")
STUB = ("# Prediction (moved)\n\n## first-entry\n\n"
        "Moved to [prediction/evaluation#first-entry](prediction/evaluation.md#first-entry).\n")


def fake(tmp, commit="104ba1c" + "0" * 33):
    root = tmp / "study-planning"
    for field, guide in (("prediction", "evaluation"), ("inference", "design")):
        (root / field).mkdir(parents=True)
        (root / field / f"{guide}.md").write_text(GUIDE.format(title=f"The {field} {guide} guide"), encoding="utf-8")
        (root / field / "README.md").write_text(ROUTES, encoding="utf-8")
    (root / "prediction.md").write_text(STUB, encoding="utf-8")
    (root / "AGENTS.md").write_text("# Working on this repository\n", encoding="utf-8")
    (root / "README.md").write_text(README, encoding="utf-8")
    (root / "SOURCE.json").write_text(json.dumps({"commit": commit, "date": "2026-11-13"}), encoding="utf-8")
    return root


def test_catalogue_and_messages(tmp_path):
    cat = planning.catalogue(fake(tmp_path))
    assert {n: e["kind"] for n, e in cat["guides"].items()} == {
        "inference/README": "routes", "inference/design": "guide", "prediction": "moved",
        "prediction/README": "routes", "prediction/evaluation": "guide"}          # AGENTS.md is not a guide
    guide = cat["guides"]["prediction/evaluation"]
    assert guide["title"] == "The prediction evaluation guide" and guide["version"] == "0.2"
    short = planning.short(BASE, cat)
    assert "Why." not in short and len(short) < 3000                     # short: it copies in every browser
    assert "call its guide tool with name study-planning" in short
    assert (f"{BASE}/study-planning/README.md lists the kinds of study; the routes of each field name the entries "
            f"to read, in order: {BASE}/study-planning/inference/README.md, "
            f"{BASE}/study-planning/prediction/README.md") in short
    assert "pip install claimset" in short and "do not plan from memory" in short
    assert "A precedent is not a reason" in short and "one choice at a time" in short
    assert "claimset lab plan --choice" in short                          # the plan carries over to the lab
    full = planning.message(BASE, cat)
    assert full.startswith("Help me plan a study") and "never from memory" in full
    order = [full.index(x) for x in ("WHAT A GUIDE HOLDS", "ROUTES study-planning/inference/README",
                                     "GUIDE study-planning/inference/design (v0.2)",
                                     "ROUTES study-planning/prediction/README",
                                     "GUIDE study-planning/prediction/evaluation (v0.2)")]
    assert order == sorted(order) and full.count("Why.") == 2
    assert "study-planning/prediction (" not in full and "Moved to" not in full      # old places: not read
    line = planning.line(BASE, cat)
    assert f"prediction ({BASE}/study-planning/prediction/README.read)" in line


def test_without_guides_in_the_package_the_messages_name_the_repository(tmp_path):
    empty = tmp_path / "none"
    empty.mkdir()
    cat = planning.catalogue(empty)
    assert cat["guides"] == {} and planning.paths(cat) == []
    assert planning.REPOSITORY in planning.short(BASE, cat)
    assert planning.message(BASE, cat) == planning.short(BASE, cat)
    written = []
    planning.write(tmp_path / "out", site.shell, lambda p, t: written.append(p), BASE, root=empty)
    # /lab's line still has its instructions, as text and as a page with links (design §7.4)
    assert written == [tmp_path / "out" / "study-planning.txt", tmp_path / "out" / "study-planning.read.html"]


def test_pages_and_texts(tmp_path):
    root, out, written = fake(tmp_path), tmp_path / "out", {}

    def write_file(path, text):
        written[Path(path).relative_to(out).as_posix()] = text

    cat = planning.write(out, site.shell, write_file, BASE, root=root)
    assert {"study-planning/index.html", "study-planning/prediction/evaluation.html",
            "study-planning/prediction/evaluation.md", "study-planning/prediction/README.html",
            "study-planning/prediction.md", "study-planning/README.md", "study-planning/message.txt",
            "study-planning/SOURCE.json"} <= set(written)
    assert "study-planning/AGENTS.md" not in written
    assert written["study-planning/prediction/evaluation.md"] == cat["guides"]["prediction/evaluation"]["text"]
    page = written["study-planning/prediction/evaluation.html"]
    assert '<a href="https://doi.org/10.1/x">Someone 2020</a>' in page
    assert '<a href="https://example.org/book">https://example.org/book</a>' in page      # an autolink
    assert 'href="/study-planning/prediction/evaluation.md"' in page and "/tree/104ba1c" in page
    routes = written["study-planning/prediction/README.html"]           # links between guides lead to their pages
    assert 'href="/study-planning/prediction/evaluation#first-entry"' in routes
    assert 'href="/study-planning/inference/design#first-entry"' in routes
    stub = written["study-planning/prediction.html"]
    assert 'href="/study-planning/prediction/evaluation#first-entry"' in stub
    read = written["study-planning/prediction/README.read.html"]       # for assistants: the texts' addresses
    assert f"{BASE}/study-planning/prediction/evaluation.md#first-entry" in read
    assert written["study-planning/prediction/README.md"] == ROUTES      # the text as the repository has it
    index = written["study-planning/index.html"]
    assert 'href="/study-planning/prediction/evaluation"' in index and 'href="/study-planning/prediction"' not in index
    assert 'href="/study-planning/prediction/README"' in index
    assert "What a guide holds" in index and "Kinds of study" not in index   # the README's sections, not its list
    assert 'href="/lab#plan"' in index
    assert planning.paths(cat) == ["/study-planning/"] + [f"/study-planning/{n}" for n in cat["guides"]]
    assert planning.written_commit(out) is None                         # write_file here keeps nothing on disk


def test_the_guides_are_written_again_when_the_repository_moves_on(tmp_path, monkeypatch):
    out = tmp_path / "out"
    first = fake(tmp_path / "a")
    monkeypatch.setenv("CLAIMSET_STUDY_PLANNING", str(first))
    monkeypatch.setattr(site.indexnow, "notify", lambda *a, **k: None)
    site.write_planning(out, BASE)
    assert planning.written_commit(out) == "104ba1c" + "0" * 33
    assert site.refresh_planning(out, BASE) is False                    # the same commit: nothing to write
    second = fake(tmp_path / "b", commit="9" * 40)
    (second / "prediction" / "evaluation.md").write_text("# Changed\n", encoding="utf-8")
    monkeypatch.setenv("CLAIMSET_STUDY_PLANNING", str(second))
    assert site.refresh_planning(out, BASE) is True
    assert (out / "study-planning" / "prediction" / "evaluation.md").read_text() == "# Changed\n"
    assert planning.written_commit(out) == "9" * 40


def test_autolinks_only_for_web_addresses():
    assert markdown.inline("<https://a.org/b>") == '<a href="https://a.org/b">https://a.org/b</a>'
    assert markdown.inline("<javascript:alert(1)> <b>") == "&lt;javascript:alert(1)&gt; &lt;b&gt;"


def test_the_site_publishes_the_guides(env, tmp_path, monkeypatch):
    ctx, _ = env
    out = ctx["published_dir"]
    monkeypatch.setenv("CLAIMSET_STUDY_PLANNING", str(fake(tmp_path)))     # never the network in tests
    indexer.refresh_if_claimset_changed(ctx["conn"], None, out, BASE, "0.40.1")
    cat = planning.catalogue()
    name = "prediction/evaluation"
    assert (out / "study-planning" / f"{name}.md").read_text() == cat["guides"][name]["text"]
    assert (out / "study-planning" / "index.html").exists()
    assert (out / "study-planning" / "message.txt").read_text() == planning.message(BASE, cat)
    lab = (out / "lab.html").read_text()
    assert 'id="plan"' in lab and 'data-copy="plan-line"' in lab and f"{BASE}/study-planning.read" in lab
    assert (out / "study-planning.txt").read_text() == planning.short(BASE, cat)
    assert "do not plan from memory" in (out / "study-planning.txt").read_text()
    assert "/study-planning.txt</loc>" in site.sitemap([], BASE)
    assert '<a href="/study-planning/message.txt"\ndownload="entrylib-study-planning-message.txt">' in lab
    assert f"/study-planning/{name}</loc>" in site.sitemap([], BASE)
    caddy = (Path(__file__).resolve().parent.parent / "deploy" / "Caddyfile").read_text()
    assert " /study-planning /study-planning/* " in caddy and " /study-planning/*/*.md" in caddy
    assert " /study-planning.txt " in caddy
    assert f"{BASE}/study-planning/" in reading.llms_txt(BASE)
