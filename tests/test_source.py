"""A claimset its authors prepared from their published paper (design §4.5): the paper is claimed once, and by one
of its authors. Crossref and DataCite are replaced by `record` in these tests."""

import json

import pytest
from publishing import example, write

from portal import source
from portal.publish import publish

DOI = "10.1016/j.ijforecast.2025.01.001"
JSON = {"Content-Type": "application/json"}


def from_paper(doi=DOI, guarantor=None, manuscript=False):
    """The example restating the published paper `doi`, named in `study.published_as` (from claimset v0.48 the only
    place, rule 121), or with `manuscript` by a manuscript artefact, as files up to v0.47 could name it."""
    doc = example()
    if manuscript:
        doc["artefacts"].append({"id": f"A{len(doc['artefacts']) + 1}", "kind": "manuscript",
                                 "uri": f"https://doi.org/{doi}", "description": "The published article",
                                 "availability": {"level": "public"}, "licence": "CC-BY-4.0"})
    else:
        doc["study"]["published_as"] = {"id_type": "doi", "id": doi}
    if guarantor:
        g = next(c for c in doc["contributors"] if "guarantor" in (c.get("positions") or []))
        g.update(guarantor)
    # the paper's authors first, agents last (claimset spec §3.11, Order)
    doc["contributors"].sort(key=lambda c: c.get("type") == "agent")
    return doc


def the_guarantor(doc):
    return next(c for c in doc["contributors"] if "guarantor" in (c.get("positions") or []))


@pytest.fixture
def record(monkeypatch):
    """The paper's authors as Crossref would give them: set `record.value` (None: an unknown DOI)."""
    class R:
        value = None
        calls = []
    def lookup(doi):
        R.calls.append(doi)
        if isinstance(R.value, Exception):
            raise R.value
        return R.value
    monkeypatch.setattr(source, "lookup", lookup)
    return R


def test_the_doi_is_read_from_the_forms_a_claimset_uses():
    assert source.doi(from_paper()) == DOI and source.doi(from_paper(manuscript=True)) == DOI
    for uri in (f"doi:{DOI.upper()}", f"http://dx.doi.org/{DOI}", DOI):
        doc = from_paper(manuscript=True)
        doc["artefacts"][-1]["uri"] = uri
        assert source.doi(doc) == DOI
    doc = example()
    doc["study"]["published_as"] = {"id_type": "doi", "id": DOI}
    assert source.doi(doc) == DOI
    assert source.doi(example()) is None
    doc = from_paper(manuscript=True)
    doc["artefacts"][-1]["uri"] = "files/draft.pdf"                   # a draft: no DOI, nothing to check
    assert source.doi(doc) is None


def test_authorship_by_orcid_then_by_name():
    rec = {"authors": [{"name": "Ivan Svetunkov", "family": "Svetunkov", "orcid": "0000-0001-7826-0281"},
                       {"name": "Jöhn Smíth", "family": "Smíth", "orcid": None}]}
    assert source.authorship(rec, [("0000-0001-7826-0281", "I. Svetunkov")]) == "orcid"
    assert source.authorship(rec, [("0000-0000-0000-0002", "John Smith")]) == "name"     # accents folded
    assert source.authorship(rec, [("0000-0000-0000-0003", "Ann Other")]) == "absent"
    assert source.authorship({"authors": []}, [("0000-0000-0000-0003", "Ann Other")]) == "unknown"


def test_an_author_submits_their_paper(client, record):
    doc = from_paper()
    g = the_guarantor(doc)
    record.value = {"title": "T", "registry": "Crossref", "authors": [
        {"name": g["name"], "family": g["name"].split()[-1], "orcid": g["orcid"]},
        {"name": "Co Author", "family": "Author", "orcid": "0000-0002-1825-0097"}]}
    r = client.post("/api/submissions", content=json.dumps(doc).encode(), headers=JSON)
    assert r.status_code == 201, r.text
    out = r.json()["source"]
    assert out["doi"] == DOI and out["authorship"].startswith("confirmed")
    assert out["coauthor_orcids"] == ["Co Author: 0000-0002-1825-0097"]          # to add to the claimset


def test_someone_who_is_not_an_author_is_refused(client, record):
    record.value = {"title": "T", "registry": "Crossref", "authors": [
        {"name": "Ann Other", "family": "Other", "orcid": "0000-0002-1825-0097"}]}
    r = client.post("/api/submissions", content=json.dumps(from_paper()).encode(), headers=JSON)
    assert r.status_code == 403 and "not among the authors" in r.json()["error"]


def test_without_orcids_on_the_paper_it_is_flagged_not_refused(client, record):
    record.value = {"title": "T", "registry": "Crossref", "authors": [{"name": "Ann Other", "family": "Other",
                                                                       "orcid": None}]}
    r = client.post("/api/submissions", content=json.dumps(from_paper()).encode(), headers=JSON)
    assert r.status_code == 201 and r.json()["source"]["authorship"].startswith("not confirmed")


def test_an_unknown_doi_or_an_unreachable_registry_does_not_block(client, record):
    record.value = None
    r = client.post("/api/submissions", content=json.dumps(from_paper()).encode(), headers=JSON)
    assert r.status_code == 201 and "not registered" in r.json()["source"]["authorship"]
    record.value = source.Unavailable("timeout")
    r = client.post("/api/submissions", content=json.dumps(from_paper("10.1000/other")).encode(), headers=JSON)
    assert r.status_code == 201 and "could not be reached" in r.json()["source"]["authorship"]


def test_a_paper_is_published_once(env, client, record):
    ctx, tmp = env
    doc = from_paper()
    publish(write(tmp, doc), **ctx)
    assert ctx["conn"].execute("SELECT source_doi FROM entries").fetchone()[0] == DOI
    again = from_paper()
    again["study"]["title"] = "Another title for the same paper"
    r = client.post("/api/submissions", content=json.dumps(again).encode(), headers=JSON)
    assert r.status_code == 409 and "already restates the paper" in r.json()["error"]
    assert "any of the paper's authors submits a new version" in r.json()["error"]
    assert record.calls == []                                            # refused before asking anyone


def test_lookups_are_off_when_asked(monkeypatch):
    monkeypatch.setenv("PORTAL_CROSSREF", "0")
    with pytest.raises(source.Unavailable):
        source.lookup(DOI)
    assert source.lookup("not a doi") is None


def test_the_guarantor_sees_the_paper_when_confirming(client, record):
    doc = from_paper()
    g = the_guarantor(doc)
    record.value = {"title": "Forecasting <things>", "registry": "Crossref", "authors": [
        {"name": g["name"], "family": g["name"].split()[-1], "orcid": g["orcid"]},
        {"name": "Co Author", "family": "Author", "orcid": "0000-0002-1825-0097"}]}
    out = client.post("/api/submissions", content=json.dumps(doc).encode(), headers=JSON).json()
    link = out["consent"][0]["consent_url"]
    page = client.get(link[link.index("/consent/"):]).text
    assert f'Converted by its authors from <a href="https://doi.org/{DOI}">Forecasting &lt;things&gt;</a>' in page
    assert "Authorship: confirmed" in page and "Co Author: 0000-0002-1825-0097" in page


def person(name, orcid=None, positions=("coauthor", "contributor")):
    p = {"id": "P9", "type": "human", "name": name, "positions": list(positions)}
    if orcid:
        p["orcid"] = orcid
    return p


GRUNDY = {"name": "Thomas Grundy", "family": "Grundy", "orcid": None}
KILLICK = {"name": "Rebecca Killick", "family": "Killick", "orcid": "0000-0003-0583-3960"}
SVETUNKOV = {"name": "Ivan Svetunkov", "family": "Svetunkov", "orcid": "0000-0001-7826-0281"}
BYLINE = {"title": "T", "registry": "Crossref", "authors": [GRUNDY, KILLICK, SVETUNKOV]}
AGENT = {"id": "P8", "type": "agent", "name": "Claude Code", "positions": ["author"]}


def listed(*people):
    return {"contributors": [dict(p, id=f"P{i + 1}") for i, p in enumerate(people)]}


def test_the_authors_follow_the_byline():
    g, k = person("T. Grundy"), person("Rebecca Killick", "0000-0003-0583-3960")
    s = person("Ivan Svetunkov", "0000-0001-7826-0281", ("guarantor", "contributor"))
    ok = source.author_order(BYLINE, listed(g, k, s, AGENT))
    assert ok["follows"] and ok["unmatched"] == []
    first = source.author_order(BYLINE, listed(s, g, k, AGENT))          # the guarantor moved to the front
    assert not first["follows"]
    assert first["expected"] == ["Thomas Grundy", "Rebecca Killick", "Ivan Svetunkov"]
    assert first["given"] == ["Ivan Svetunkov", "T. Grundy", "Rebecca Killick"]
    assert not source.author_order(BYLINE, listed(AGENT, g, k, s))["follows"]     # an agent before the authors
    assert not source.author_order(BYLINE, listed(g, person("Ann Other"), k, s))["follows"]


def test_an_author_not_found_is_left_out_and_reported():
    g, s = person("Thomas Grundy"), person("Ivan Svetunkov", "0000-0001-7826-0281")
    got = source.author_order(BYLINE, listed(g, s, AGENT))
    assert got["follows"] and got["unmatched"] == ["Rebecca Killick"]
    assert source.author_order(BYLINE, listed(AGENT)) is None
    assert source.author_order({"authors": []}, listed(g, s)) is None
    # two contributors that could be one author: not matched, so not compared
    twins = {"authors": [{"name": "A. Smith", "family": "Smith", "orcid": None}, SVETUNKOV]}
    got = source.author_order(twins, listed(person("Ann Smith"), person("Bob Smith"), s))
    assert got["unmatched"] == ["A. Smith"]


def test_a_submission_out_of_byline_order_is_refused(client, record):
    doc = from_paper()
    g = the_guarantor(doc)
    co = {"id": f"P{len(doc['contributors']) + 1}", "type": "human", "name": "Rebecca Killick",
          "orcid": "0000-0003-0583-3960", "positions": ["coauthor", "contributor"]}
    record.value = {"title": "T", "registry": "Crossref", "authors": [
        {"name": "Rebecca Killick", "family": "Killick", "orcid": "0000-0003-0583-3960"},
        {"name": g["name"], "family": g["name"].split()[-1], "orcid": g["orcid"]}]}
    people = [c for c in doc["contributors"] if c is not g]
    doc["contributors"] = [g, co] + people
    r = client.post("/api/submissions", content=json.dumps(doc).encode(), headers=JSON)
    assert r.status_code == 422, r.text
    assert "byline" in r.json()["error"] and "Rebecca Killick" in r.json()["error"]
    doc["contributors"] = [co, g] + people
    r = client.post("/api/submissions", content=json.dumps(doc).encode(), headers=JSON)
    assert r.status_code == 201, r.text
    assert r.json()["source"]["author_order"] == "follows the byline"


# Taking over (design §4.5; portal issue #35): any author of the paper may publish the next version, as its guarantor.

B = {"orcid": "0000-0002-1825-0097", "name": "Bea Second"}


def published_by_a(env, record):
    """An entry restating DOI, published with the example's guarantor (author A); the paper lists A then B. Returns
    the entry's identifier and A's contributor entry."""
    ctx, tmp = env
    doc = from_paper()
    a = dict(the_guarantor(doc))
    publish(write(tmp, doc), **ctx)
    concept = ctx["conn"].execute("SELECT concept_id FROM entries").fetchone()[0]
    record.value = {"title": "T", "registry": "Crossref", "authors": [
        {"name": a["name"], "family": a["name"].split()[-1], "orcid": a["orcid"]},
        {"name": B["name"], "family": "Second", "orcid": B["orcid"]}]}
    return concept, a


def next_version(concept, guarantor=B, doi=DOI):
    doc = from_paper(doi, guarantor=guarantor)
    doc["entry"].update({"id": concept, "based_on": f"{concept}@v1",
                         "correction_reason": "The first claim's statement omitted that it held in every run."})
    doc["claims"][0]["statement"] = doc["claims"][0]["statement"].rstrip(".") + " in every run."
    return json.dumps(doc).encode()


def test_another_author_of_the_paper_takes_over(env, client, record):
    concept, a = published_by_a(env, record)
    r = client.post("/api/submissions", content=next_version(concept), headers=JSON)
    assert r.status_code == 201, r.text
    assert r.json()["kind"] == "correction"
    assert r.json()["source"]["takeover"] == (f"{B['orcid']}, an author of doi:{DOI}, takes over from the "
                                              f"guarantor of the current version ({a['orcid']})")


def test_someone_not_on_the_paper_does_not_take_over(env, client, record):
    concept, _ = published_by_a(env, record)
    r = client.post("/api/submissions", content=next_version(concept, {"orcid": "0000-0001-5109-3700",
                                                                       "name": "Nobody Else"}), headers=JSON)
    assert r.status_code == 403 and "whose ORCID iD is on the paper's record" in r.json()["error"]


def test_an_author_found_by_name_alone_does_not_take_over_yet(env, client, record):
    concept, _ = published_by_a(env, record)
    record.value["authors"][1]["orcid"] = None
    r = client.post("/api/submissions", content=next_version(concept), headers=JSON)
    assert r.status_code == 403 and "no ORCID iD to confirm" in r.json()["error"]


def test_a_takeover_restates_the_same_paper(env, client, record):
    concept, _ = published_by_a(env, record)
    r = client.post("/api/submissions", content=next_version(concept, doi="10.1000/other"), headers=JSON)
    assert r.status_code == 422 and "restates the same paper" in r.json()["error"]


def test_a_takeover_waits_for_the_registry(env, client, record):
    concept, _ = published_by_a(env, record)
    record.value = source.Unavailable("timeout")
    r = client.post("/api/submissions", content=next_version(concept), headers=JSON)
    assert r.status_code == 503 and "Try again later" in r.json()["error"]


def test_an_entry_of_no_paper_is_changed_by_its_guarantor_only(env, client, record):
    ctx, tmp = env
    publish(write(tmp, example()), **ctx)
    concept = ctx["conn"].execute("SELECT concept_id FROM entries").fetchone()[0]
    doc = example()
    the_guarantor(doc).update(B)
    doc["entry"].update({"id": concept, "based_on": f"{concept}@v1", "correction_reason": "A fix of the text."})
    r = client.post("/api/submissions", content=json.dumps(doc).encode(), headers=JSON)
    assert r.status_code == 403 and "submitted by the guarantor of the current version" in r.json()["error"]
