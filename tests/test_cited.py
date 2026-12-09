"""Claims and definitions cited from entries (claimset v0.48 §3.15; design §4.7, §7.2, §7.4): checked against what
EntryLib publishes and filled at submission and publication, marked on the pages from the database, never indexed as
the citing entry's, and found by definition search."""

import datetime as dt
import json

import pytest
from publishing import BASE, example, write
from test_mcp import call, data, published

from portal import cited, search, site, submissions
from portal.publish import PublishError, publish

NAME = "Method M improves forecast skill"


def cited_entry(env):
    """Entry A, the example with a name on its claim C2: what B cites."""
    ctx, tmp = env
    doc = example()
    next(c for c in doc["claims"] if c["id"] == "C2")["name"] = NAME
    concept, _ = publish(write(tmp, doc, "a.claimset.json"), **ctx)
    return concept


def citing(concept, version=1, claim=None, definition=None):
    """Entry B: its claim C2 rests on claim C2 of `concept` and its claim C1 uses that entry's term D1, the words of
    each given (`claim`, `definition`) or left out for EntryLib to copy."""
    key = concept.split(":", 1)[1]
    doc = example()
    doc["study"]["title"] = "A study that rests on another"
    doc["cited_claims"] = [{"target": f"{concept}@v{version}#C2", **(claim or {})}]
    doc["cited_definitions"] = [{"target": f"{concept}@v{version}#D1", **(definition or {})}]
    claims = {c["id"]: c for c in doc["claims"]}
    claims["C2"]["depends_on"] = [*claims["C2"].get("depends_on", []), f"{concept}@v{version}#C2"]
    claims["C1"]["statement"] += f" Measured by [[{key}@v{version}#D1:forecast skill]]."
    return doc


def a_claim(env, concept, cid="C2"):
    file = env[0]["conn"].execute("SELECT file FROM versions WHERE concept_id = %s ORDER BY version DESC LIMIT 1",
                                  (concept,)).fetchone()[0]
    return file, next(c for c in file["claims"] if c["id"] == cid)


def test_the_words_left_out_are_copied_at_publication(env):
    ctx, tmp = env
    a = cited_entry(env)
    a_file, c2 = a_claim(env, a)
    d1 = next(d for d in a_file["definitions"] if d["id"] == "D1")
    doc = citing(a)
    assert cited.problems(ctx["conn"], doc) == []
    b, _ = publish(write(tmp, doc, "b.claimset.json"), **ctx)
    b_file, _ = a_claim(env, b)
    assert b_file["cited_claims"] == [{"target": f"{a}@v1#C2", "name": NAME, "statement": c2["statement"]}]
    assert b_file["cited_definitions"] == [{"target": f"{a}@v1#D1", "term": d1["term"],
                                            "definition": d1["definition"]}]      # no symbol or short: none there
    assert doc["cited_claims"] == [{"target": f"{a}@v1#C2"}]                       # the submission is not changed


def test_a_claim_without_a_name_is_cited_without_one(env):
    ctx, tmp = env
    a = cited_entry(env)
    doc = citing(a)
    doc["cited_claims"][0]["target"] = f"{a}@v1#C1"
    next(c for c in doc["claims"] if c["id"] == "C2")["depends_on"] = [f"{a}@v1#C1"]
    filled = cited.filled(ctx["conn"], doc)
    _, c1 = a_claim(env, a, "C1")
    assert filled["cited_claims"] == [{"target": f"{a}@v1#C1", "statement": c1["statement"]}]


def test_words_that_differ_are_refused_with_the_difference(env):
    ctx, tmp = env
    a = cited_entry(env)
    _, c2 = a_claim(env, a)
    wrong = c2["statement"].replace("improves", "worsens")
    doc = citing(a, claim={"statement": wrong, "name": NAME})
    issues = cited.problems(ctx["conn"], doc)
    assert [(i["rule"], i["where"]) for i in issues] == [("cited", "cited_claims[0].statement")]
    message = issues[0]["message"]
    assert "differs from the statement of" in message and "worsens" in message and "improves" in message
    assert message.endswith(json.dumps(c2["statement"], ensure_ascii=False))      # the words to copy
    with pytest.raises(PublishError, match="not what EntryLib"):
        publish(write(tmp, doc, "b.claimset.json"), **ctx)
    assert cited.problems(ctx["conn"], citing(a, claim={"statement": c2["statement"], "name": NAME})) == []


def test_what_entrylib_does_not_publish_is_refused(env):
    ctx, _ = env
    a = cited_entry(env)
    conn = ctx["conn"]

    def messages(doc):
        return [i["message"] for i in cited.problems(conn, doc)]
    assert any("has no version 2: its versions are 1 to 1" in m for m in messages(citing(a, version=2)))
    other = citing("entrylib:2026.000999")
    assert any("is not an entry published on EntryLib" in m for m in messages(other))
    doc = citing(a)
    doc["cited_claims"][0]["target"] = f"{a}@v1#C9"
    next(c for c in doc["claims"] if c["id"] == "C2")["depends_on"] = [f"{a}@v1#C9"]
    assert any("has no claim C9" in m for m in messages(doc))
    doc = citing(a, definition={"symbol": "$s$"})
    assert any("has no symbol in that version" in m for m in messages(doc))
    conn.execute("INSERT INTO removed (concept_id, url_key, notice) VALUES (%s, %s, '{}')",
                 (a, a.split(":", 1)[1]))
    assert any("was removed from EntryLib" in m for m in messages(citing(a)))


def test_a_claimset_that_cites_nothing_has_nothing_to_check(env):
    ctx, _ = env
    assert cited.problems(ctx["conn"], example()) == []
    assert cited.filled(ctx["conn"], example()) == example()


def test_the_check_of_a_submission_looks_the_targets_up(env):
    ctx, tmp = env
    a = cited_entry(env)
    path = write(tmp, citing(a, version=3), "b.claimset.json")
    result = submissions.check(path, conn=ctx["conn"])
    assert not result.ok and any(e["rule"] == "cited" for e in result.errors)
    assert submissions.check(path).ok                     # without the database, the validator's checks alone


def test_validate_and_submit_check_what_is_cited(app_client):
    a = published(app_client)
    bad = citing(a, version=2)
    out = data(app_client, "validate", claimset=json.dumps(bad))
    assert out["valid"] is False and any(e["rule"] == "cited" for e in out["errors"])
    r = app_client.post("/api/validate", content=json.dumps(bad).encode(),
                        headers={"Content-Type": "application/json"})
    assert any(e["rule"] == "cited" for e in r.json()["errors"]), r.text
    refused = data(app_client, "submit", claimset=json.dumps(bad))
    assert "not valid" in refused["error"] and any(e["rule"] == "cited" for e in refused["errors"])
    assert data(app_client, "validate", claimset=json.dumps(citing(a)))["valid"] is True


def test_cited_claims_and_terms_are_not_the_entry_s_own_in_the_index(env):
    ctx, tmp = env
    a = cited_entry(env)
    b, _ = publish(write(tmp, citing(a), "b.claimset.json"), **ctx)
    conn = ctx["conn"]
    assert {r[0] for r in conn.execute("SELECT claim_id FROM claims WHERE concept_id = %s", (b,)).fetchall()} == \
        {c["id"] for c in example()["claims"]}
    assert all("#" not in r[0] for r in conn.execute("SELECT definition_id FROM definitions").fetchall())
    hits = search.search_definitions(conn, BASE, "forecast skill")["results"]
    assert {(r["entry"], r["definition_id"]) for r in hits} == {(a, "D1"), (b, "D1")}   # each its own D1, not A's twice
    assert [r for r in hits if r["entry"] == b][0]["id"] == f"{b}@v1#D1"


def test_definition_search(env):
    ctx, tmp = env
    a = cited_entry(env)
    conn = ctx["conn"]
    out = search.search_definitions(conn, BASE, "seasonal naive")
    assert out["query"] == "seasonal naive" and out["limit"] == 10 and out["offset"] == 0
    top = out["results"][0]
    key = a.split(":", 1)[1]
    assert top["id"] == f"{a}@v1#D3" and top["definition_id"] == "D3" and top["term"] == "seasonal naive method"
    assert top["definition"].startswith("Forecasts each month") and top["entry"] == a and top["version"] == 1
    assert top["page"] == f"{BASE}/p/{key}@v1#D3" and top["reading_view"] == f"{BASE}/p/{key}@v1.txt"
    assert top["entry_title"] and top["status"] == "active" and "symbol" not in top and "warnings" not in top
    assert search.search_definitions(conn, BASE, "photosynthesis")["results"] == []
    with pytest.raises(search.SearchError):
        search.search_definitions(conn, BASE, "  ")
    with pytest.raises(search.SearchError):
        search.search_definitions(conn, BASE, "skill", limit=51)
    # only current versions: a new version that renames the term is found by its new term only
    doc = example()
    doc["entry"]["id"], doc["entry"]["correction_reason"] = a, "Clearer term."
    d3 = next(d for d in doc["definitions"] if d["id"] == "D3")
    d3["term"] = "same-month benchmark"
    for c in doc["claims"]:
        c["statement"] = c["statement"].replace("[[D3:seasonal naive method]]", "[[D3:same-month benchmark]]")
    publish(write(tmp, doc, "a2.claimset.json"), **{**ctx, "today": dt.date(2026, 11, 5)})
    hits = search.search_definitions(conn, BASE, "same-month benchmark")["results"]
    assert [(r["id"], r["version"], r["status"]) for r in hits][:1] == [(f"{a}@v2#D3", 2, "corrected")]
    assert all(r["version"] == 2 for r in search.search_definitions(conn, BASE, "seasonal")["results"])


def test_definition_search_over_http_and_mcp(app_client):
    a = published(app_client)
    r = app_client.get("/api/search/definitions", params={"q": "forecast skill", "limit": 5})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["limit"] == 5 and body["results"][0]["id"] == f"{a}@v1#D1"
    assert app_client.get("/api/search/definitions", params={"q": ""}).status_code == 400
    out = data(app_client, "search_definitions", q="forecast skill")
    assert out["results"][0]["id"] == f"{a}@v1#D1" and out["results"][0]["term"] == "forecast skill"
    assert call(app_client, "search_definitions", q=" ")[0]


def test_pages_mark_a_newer_version_and_a_retraction(env):
    ctx, tmp = env
    a = cited_entry(env)
    b, _ = publish(write(tmp, citing(a), "b.claimset.json"), **ctx)
    key = b.split(":", 1)[1]
    page = (ctx["published_dir"] / "p" / f"{key}.html").read_text(encoding="utf-8")
    assert 'class="cited-ref"' in page and "cited-mark" not in page         # the version cited is the current one
    assert cited.info(ctx["conn"], [f"{a}@v1#C2"]) == {}
    doc = example()
    next(c for c in doc["claims"] if c["id"] == "C2")["name"] = NAME
    doc["entry"]["id"], doc["entry"]["correction_reason"] = a, "Clearer wording."
    c1 = next(c for c in doc["claims"] if c["id"] == "C1")
    c1["statement"] = "Monthly retail sales series show yearly cycles."
    publish(write(tmp, doc, "a2.claimset.json"), **{**ctx, "today": dt.date(2026, 11, 5)})
    assert cited.info(ctx["conn"], [f"{a}@v1#C2", f"{a}@v2#C2"]) == {f"{a}@v1#C2": {"latest": 2}}
    page = (ctx["published_dir"] / "p" / f"{key}.html").read_text(encoding="utf-8")   # drawn again
    assert '<span class="cited-mark">· v2 published</span>' in page
    ctx["conn"].execute("UPDATE versions SET status = 'retracted' WHERE concept_id = %s", (a,))
    ctx["conn"].execute("UPDATE entries SET status = 'retracted' WHERE concept_id = %s", (a,))
    assert cited.info(ctx["conn"], [f"{a}@v1#D1"]) == {f"{a}@v1#D1": {"latest": 2, "status": "retracted"}}
    assert cited.citing(ctx["conn"], a) == [ctx["conn"].execute(
        "SELECT folder FROM entries WHERE concept_id = %s", (b,)).fetchone()[0]]
    assert cited.citing(ctx["conn"], b) == []


def test_the_values_a_page_derives_are_derived_once(env, monkeypatch):
    ctx, tmp = env
    a = cited_entry(env)
    file, _ = a_claim(env, a)
    calls = []
    real = site.derived
    monkeypatch.setattr(site, "derived", lambda doc: calls.append(1) or real(doc))
    listing = [{"version": 1, "date": "2026-11-04"}]
    site.writeup_page(file, base_url=BASE, listing=listing)
    assert len(calls) == 1
    site.claimset_page(file, base_url=BASE, listing=listing)
    assert len(calls) == 2


def test_a_claim_s_record_lists_what_it_cites(env):
    ctx, tmp = env
    a = cited_entry(env)
    b, _ = publish(write(tmp, citing(a), "b.claimset.json"), **ctx)
    file, _ = a_claim(env, b)
    label = a.split(":", 1)[1] + "@v1#C2"
    marks = {f"{a}@v1#C2": {"latest": 3}}
    record = site.claim_page(file, "C2", base_url=BASE, view="record", cited=marks)
    assert 'id="cited-claims"' in record and NAME in record and label in record
    assert f'data-popup="cited-{label.replace("#", "-").replace("@", "-")}"' in record   # opens in the pop-up
    assert 'class="cs-cited-peek"' in record and "· v3 published" in record
    page = site.claim_page(file, "C2", base_url=BASE, cited=marks)
    assert "Rests on" in page and 'class="cited-ref"' in page and "· v3 published" in page
    on_disk = ctx["published_dir"] / "p" / b.split(":", 1)[1] / "C2" / "record.html"
    assert 'id="cited-claims"' in on_disk.read_text(encoding="utf-8")


def test_llms_txt_tells_agents_to_cite_and_to_search_definitions():
    from portal import reading
    text = reading.LLMS_TXT
    assert "/api/search/definitions?q=" in text and "search_definitions" in text
    assert "cited_claims" in text and "cited_definitions" in text
