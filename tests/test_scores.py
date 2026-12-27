"""Scores on the site (design §7.6): computed by the rubric at publication, shown on the page, the reading view and
score.json; the close-match check against earlier claimsets."""

import json
import re
import shutil

import pytest
from publishing import BASE, example, with_platform, write

from portal import score_html, scores, site
from portal.publish import publish

pytest.importorskip("rubric")

KEY = "2026.000001"


def test_scores_are_written_and_shown(env):
    ctx, tmp = env
    publish(write(tmp, example()), **ctx)
    p = ctx["published_dir"] / "p"
    data = json.loads((p / f"{KEY}.score.json").read_text())
    assert data == json.loads((p / f"{KEY}@v1.score.json").read_text())
    assert data["rubric"] == scores.version() and data["claimset"]["score"] is not None
    assert data["note"].startswith("Scores are computed by rules")
    page = (p / f"{KEY}.html").read_text()
    paper = data["claimset"]
    num = f'aria-label="Support {paper["score"]} of 100: why">{paper["score"]}</a>'
    assert 'class="score-num" href="#score" data-popup="score-entry"' in page and num in page
    assert 'id="score"' in page and 'id="score-entry"' in page and '<a href="#score">Score</a>' in page
    for cid in data["claims"]:
        assert f'id="score-{cid}"' in page
        assert f'href="#score-{cid}" data-popup="score-{cid}"' in page
    assert page.count('class="dots"') >= len(data["claims"])
    assert "SCORES" in (p / f"{KEY}.txt").read_text()
    assert "SCORES" in (p / f"{KEY}.read.html").read_text()
    issues = (p / f"{KEY}.issues.txt").read_text()
    assert issues == (p / f"{KEY}@v1.issues.txt").read_text() and "To fix:" in issues
    assert all(f"{pid}. " in issues for pid in data["claimset"]["problems"])
    assert page.count(f'href="/p/{KEY}@v1.issues.txt"') == 2            # the panel and the section Score


def test_problem_text_is_escaped():
    doc = example()
    doc["limitations"] = [{"id": "L9", "category": "other", "statement": "<script>alert(1)</script>",
                           "affects": ["C2"], "impact": "could_reverse", "mitigation": "none"}]
    html = score_html.section(scores.compute(None, doc))
    assert "<script>" not in html and "&lt;script&gt;" in html


def test_the_rubric_scores_and_reports():
    """One place for scoring (design §7.6): the portal's scores are rubric.assess on the file with the verifiability
    the platform sets, and the issues are rubric.report, the same as `claimset score` gives before submission."""
    import rubric
    from claimset.validate import with_verifiability
    if not hasattr(rubric, "assess"):
        pytest.skip("the installed rubric is older than rubric.assess")
    doc = with_verifiability(example())
    result = scores.compute(None, doc)
    assert {k: v for k, v in result.items() if k != "note"} == rubric.assess(doc)
    assert all(not n["checked"] for n in result["novelty"].values())       # no database: nothing compared
    text = scores.issues_text(result, "entrylib:2026.000001", 1, "https://entrylib.org")
    assert text.endswith(scores.report(result)) and "claimset score" in text     # the rubric's, under the site's name


def test_the_rubric_reads_the_validators_warnings(monkeypatch):
    """Design §7.6: the portal gives the rubric the current validator's warnings, from rubric 0.3, and says how the
    paper's score is made (the mean, with the lowest) in the page and the reading view."""
    import rubric
    if "warnings" not in __import__("inspect").signature(rubric.score).parameters:
        pytest.skip("the installed rubric is older than 0.3")
    seen = {}
    real = scores._warnings
    monkeypatch.setattr(scores, "_warnings", lambda doc: seen.setdefault("w", real(doc)))
    doc = with_platform(example())                      # as published: its claims' roles
    doc["entry"]["id"] = "entrylib:2026.000001"
    result = scores.compute(None, doc)
    assert isinstance(seen["w"], list) and result["claimset"]["lowest_score"] is not None
    assert "the mean of its" in scores.text(result) and "The mean of its" in score_html.section(result)
    assert scores.entry_score(doc)["score"] == result["claimset"]["score"]       # lists and pages agree


def test_an_earlier_entry_keeps_the_warnings_it_had():
    """An entry published before the format's baseline, v0.60, is scored with the warnings its last validator gave it
    (`claimset.legacy.warnings`): the current validator checks no such file, and an entry's scores do not change
    because the package did."""
    from claimset import legacy
    from claimset.validate import validate
    old = example()
    old["schema_version"] = "0.50"
    assert validate(old, published=True).warnings == []             # the current validator: rule 79, and no more
    given = scores._warnings(old)
    assert given is not None and given == legacy.warnings(old)
    assert scores._warnings(example()) == validate(example(), published=True).warnings


def test_a_scope_is_found_by_its_definitions_terms():
    """A condition a claim's scope names by its definition (claimset v0.60) is found by the definition's term."""
    from portal.indexer import claim_text
    defs = {"D4": {"id": "D4", "term": "retail sales series"}}
    claim = {"statement": "M is more accurate.", "scope": {"conditions": ["D4", "horizons of 1 to 12 months"],
                                                           "excludes": ["daily data"]}}
    assert claim_text(claim, defs) == "retail sales series horizons of 1 to 12 months daily data"
    assert "D4" not in claim_text(claim, defs)


def test_without_scores_the_page_shows_a_dash():
    doc = example()
    doc["entry"].update({"id": "entrylib:2026.000001", "version": 1, "date": "2026-11-10", "status": "active"})
    page = site.claimset_page(doc, base_url="https://entrylib.org", listing=[])
    assert '<p class="score">–</p>' in page and 'id="score"' not in page and 'class="lights"' in page
    assert score_html.marker(None)({"id": "C1"}, "claim") is None              # the package's light then


def test_close_match_with_an_earlier_claimset(env):
    ctx, tmp = env
    first = example()
    publish(write(tmp, first, "a.claimset.json"), **ctx)
    second = example()
    second["study"]["title"] = "A different study of the same thing"
    ctx2 = {**ctx, "today": ctx["today"].replace(day=ctx["today"].day + 1)}
    concept, _ = publish(write(tmp, second, "b.claimset.json"), **ctx2)
    data = json.loads((ctx["published_dir"] / "p" / f"{concept.split(':')[1]}.score.json").read_text())
    principal = data["claimset"]["principal"][0]
    n = data["novelty"][principal]
    assert n["checked"] and n["check"] == "unacknowledged"
    assert n["matches"][0]["claim"] == f"entrylib:2026.000001#{principal}"
    first_scores = json.loads((ctx["published_dir"] / "p" / f"{KEY}.score.json").read_text())
    assert first_scores["novelty"][principal]["check"] == "none"     # only earlier claimsets count


def test_lists_show_support(env):
    ctx, tmp = env
    publish(write(tmp, example()), **ctx)
    score = json.loads((ctx["published_dir"] / "p" / f"{KEY}.score.json").read_text())["claimset"]
    for page in ("index.html", "all.html"):
        text = (ctx["published_dir"] / page).read_text()
        assert f'<span class="card-score-num">{score["score"]}</span>' in text, page
        assert f'href="/p/{KEY}#score"' in text


def test_a_rubric_without_what_the_portal_calls_counts_as_not_installed(monkeypatch):
    import importlib
    import types

    old = types.ModuleType("rubric")
    old.VERSION, old.RUBRIC = "0.2.0", {"groups": []}
    old.score = old.stems = lambda *a: None                     # no assess and no report, as before they were added
    monkeypatch.setitem(__import__("sys").modules, "rubric", old)
    try:
        reloaded = importlib.reload(scores)
        assert reloaded.rubric is None
        assert reloaded.compute(None, example()) is None and reloaded.version() is None
    finally:
        monkeypatch.undo()
        importlib.reload(scores)
    assert scores.rubric is not None


def test_a_failing_rubric_leaves_out_the_scores_and_nothing_else(env, monkeypatch, capsys):
    ctx, tmp = env

    def broken(doc, find):
        raise ValueError("a bug in the rubric")

    monkeypatch.setattr(scores.rubric, "assess", broken)
    concept, version = publish(write(tmp, example()), **ctx)          # published all the same
    assert (concept, version) == ("entrylib:2026.000001", 1)
    p = ctx["published_dir"] / "p"
    assert (p / f"{KEY}.html").exists() and (p / f"{KEY}@v1.json").exists()
    assert not (p / f"{KEY}.score.json").exists()
    assert ctx["conn"].execute("SELECT current_version FROM entries").fetchall() == [(1,)]
    err = capsys.readouterr().err
    assert "RUBRIC ERROR while scoring entrylib:2026.000001@v1" in err and "a bug in the rubric" in err


def test_a_failed_query_of_the_rubric_does_not_abort_a_rebuild(env, monkeypatch, capsys):
    from portal.indexer import reindex
    ctx, tmp = env
    publish(write(tmp, example()), **ctx)
    publish(write(tmp, example(), "b.claimset.json"), **ctx)
    monkeypatch.setattr(scores, "_candidates", lambda conn, *a, **k: conn.execute("SELECT nonsense FROM nowhere"))
    monkeypatch.setattr(scores.rubric, "assess", lambda doc, find: find("forecast accuracy"))
    shutil.rmtree(ctx["published_dir"] / ".rendered")                    # written again, and scored again:
    for f in (ctx["published_dir"] / "p").glob("*.score.json"):          # no score kept
        f.unlink()
    reindex(ctx["conn"], ctx["registry"], ctx["published_dir"], BASE)
    rows = ctx["conn"].execute("SELECT concept_id, current_version FROM entries ORDER BY 1").fetchall()
    assert rows == [("entrylib:2026.000001", 1), ("entrylib:2026.000002", 1)]
    assert "RUBRIC ERROR" in capsys.readouterr().err


def test_a_failing_report_leaves_out_the_issues(env, monkeypatch):
    ctx, tmp = env

    def broken(result):
        raise KeyError("group")

    monkeypatch.setattr(scores.rubric, "report", broken)
    publish(write(tmp, example()), **ctx)
    p = ctx["published_dir"] / "p"
    assert (p / f"{KEY}.score.json").exists() and not (p / f"{KEY}.issues.txt").exists()


def test_cited_claims_published_here_go_to_the_rubric(tmp_path, monkeypatch):
    """Design §7.6, cited claims: a claim citing a claim published here costs by its score here (rubric 0.5)."""
    claimset_score = pytest.importorskip("claimset.score")
    if not hasattr(claimset_score, "published_scores"):
        pytest.skip("the installed claimset is older than 0.42.7")
    target = "entrylib:2026.000014@v2#C3"
    (tmp_path / "p").mkdir()
    (tmp_path / "p" / "2026.000014@v2.score.json").write_text(json.dumps({"claims": {"C3": {"score": 92}}}))
    seen = {}

    def assess(doc, find=None, warnings=None, cited=None):
        seen["cited"] = cited
        return {"rubric": "9.9", "claims": {}, "claimset": None, "problems": {}, "novelty": {}}
    monkeypatch.setattr(scores.rubric, "assess", assess)
    doc = example()
    doc.setdefault("references", []).append({"id": "B77", "target": target, "id_type": "claimset"})
    doc["claims"][0].setdefault("support", []).append({"kind": "cited", "reference": "B77"})
    monkeypatch.setattr(scores, "_cited", None)
    scores.compute(None, doc)
    assert seen["cited"] is None                                  # no published folder given: none read
    scores.use_published(tmp_path)
    scores.compute(None, doc)
    assert seen["cited"] == {target: 92}


def test_synthesis_is_named():
    """Claimset v0.43: a claim that states what the works it cites establish 'summarises earlier work'."""
    from portal import page, read
    assert scores.label({"label": "synthesis"}) == "summarises earlier work, by the authors"
    assert page.NOVELTY_WORDS["synthesis"] == "summarises earlier work"
    assert read.NOVELTY["synthesis"] == "Summarises"


def test_novelty_is_named_once(tmp_path):
    """A claim's meta line names its novelty once: by the score's marker when the claim is scored, otherwise in the
    meta line itself."""
    from portal import site
    doc = example()
    for c in doc["claims"]:
        if c.get("novelty") == "no_prior_found":
            c["novelty"] = "extension"
    doc["entry"].update(id="entrylib:2026.000001", version=1, date="2026-11-14", status="active")
    scored = site.claimset_page(doc, base_url=BASE, listing=[{"version": 1}], scores=scores.compute(None, doc))
    for line in re.findall(r'<p class="cs-claim-meta">.*?</p>', scored, re.S):
        assert line.count("extends earlier work") <= 1, line
    assert "novelty: extends earlier work, by the authors" in scored
    plain = site.claimset_page(doc, base_url=BASE, listing=[{"version": 1}], scores=None)
    assert "extends earlier work" in plain and "novelty:" not in plain


def test_a_score_is_computed_once_per_version_and_rubric(env, monkeypatch):
    """Design §7.1: only a new rubric, or a new version (a re-upload), scores again; a newer claimset package, a change
    to the site, a notice or a cited paper's new score does not."""
    from portal import labrecord
    from portal.indexer import reindex
    ctx, tmp = env
    publish(write(tmp, example()), **ctx)
    out = ctx["published_dir"]
    page, path = out / "p" / "2026.000001.html", out / "p" / "2026.000001@v1.score.json"
    score = path.read_text()
    assert json.loads(score)["computed_with"] == {"claimset": labrecord.package_version()}
    computed = []
    real = scores.compute
    monkeypatch.setattr(scores, "compute", lambda conn, doc: computed.append(1) or real(conn, doc))
    page.write_text("old page")
    monkeypatch.setattr(site, "fingerprint", lambda: "a new look")
    monkeypatch.setattr(site, "claimset_fingerprint", lambda: "a newer claimset")
    monkeypatch.setattr(scores, "cited_scores", lambda doc: {"entrylib:2026.000009@v1#C1": 12})
    reindex(ctx["conn"], ctx["registry"], out, BASE)
    assert page.read_text() != "old page" and computed == [] and path.read_text() == score
    monkeypatch.setattr(scores, "version", lambda: "9.9")             # a new rubric scores again (and is part of
    monkeypatch.setattr(site, "fingerprint", lambda: "rubric 9.9")     # the site's fingerprint, faked here)
    reindex(ctx["conn"], ctx["registry"], out, BASE)
    assert computed == [1]


def test_scores_held_under_paper_are_scored_again():
    """Rubric 0.9.1 names the whole claimset's score `claimset` (it was `paper`) without a new rubric version: a score
    file that has `paper` is out of date, so the rebuild after the update scores it again (design §2, principle 8)."""
    claims = {"C1": {"score": 90, "band": "well"}}
    assert scores.current({"rubric": scores.version(), "claims": claims, "claimset": {"score": 90}})
    assert not scores.current({"rubric": scores.version(), "claims": claims, "paper": {"score": 90}})
    assert not scores.current({"rubric": "0.1", "claims": claims, "claimset": {"score": 90}})


def test_list_cards_read_the_written_score_and_never_validate_again(env, monkeypatch):
    """A card's score is the one written with the version (its page's), read once; computing it validated the whole
    file on every visit to Read or search, seconds for a large one."""
    ctx, tmp = env
    publish(write(tmp, example()), **ctx)
    scores.use_published(ctx["published_dir"])
    scores._computed.clear()                                   # other tests publish the same ID
    path = ctx["published_dir"] / "p" / "2026.000001@v1.score.json"
    held = json.loads(path.read_text())
    held["claimset"] = {**held["claimset"], "score": 42, "band": "low"}
    path.write_text(json.dumps(held))
    calls = []
    monkeypatch.setattr(scores, "_warnings", lambda doc: calls.append(doc) or [])
    doc = json.loads((ctx["published_dir"] / "p" / "2026.000001@v1.json").read_text())
    assert scores.entry_score(doc)["score"] == 42 and calls == []
    path.unlink()                                              # without it: computed once, then remembered
    scores.entry_score(doc)
    scores.entry_score(doc)
    assert len(calls) == 1
