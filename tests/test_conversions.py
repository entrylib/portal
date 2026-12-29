"""EntryLib's conversion route (design §4.8): its conversions of published papers, sent with a key, checked as every
submission is, confirmed at once and published by the worker; one entry per paper."""

import dataclasses
import json

import pytest
from test_submissions import converted

from portal import source, submissions

JSON = {"Content-Type": "application/json"}
KEY = "test-conversion-key"


def by_entrylib(doc=None, arxiv="2601.00000"):
    doc = doc or converted()
    doc["study"]["converted_from"]["source_id"] = f"arXiv:{arxiv}"
    for c in doc["contributors"]:
        if "conversion_guarantor" in c["positions"]:
            c.clear()
            c.update({"id": "P3", "type": "organisation", "name": "EntryLib", "positions": ["conversion_guarantor"]})
    return doc


@pytest.fixture
def make_client(settings):
    from fastapi.testclient import TestClient
    from publishing import fake_classifier

    from portal.app import create_app
    from portal.db import make_pool, migrate
    from portal.registry import Registry
    from portal.storage import FileStore
    migrate(settings.database_url)
    made = []

    def make(key=KEY):
        s = dataclasses.replace(settings, conversion_key=key)
        pool = make_pool(s.database_url, min_size=1, max_size=3)
        pool.open()
        publisher = {"registry": Registry(s.registry_dir).init(),
                     "store": FileStore(s.published_dir, s.base_url), "classifier": fake_classifier}
        c = TestClient(create_app(s, pool=pool, run_expiry=False, publisher=publisher))
        c.__enter__()
        made.append((c, pool))
        return c
    yield make
    for c, pool in made:
        c.__exit__(None, None, None)
        pool.close()


def send(client, doc, key=KEY):
    return client.post("/api/conversions", content=json.dumps(doc).encode(),
                       headers={**JSON, **({"Authorization": f"Bearer {key}"} if key else {})})


def test_off_without_a_key(make_client):
    r = send(make_client(key=""), by_entrylib())
    assert r.status_code == 404


def test_refused_without_the_right_key(make_client, settings):
    c = make_client()
    for key in (None, "wrong"):
        r = send(c, by_entrylib(), key=key)
        assert r.status_code == 401 and r.headers["WWW-Authenticate"] == "Bearer"
    assert not list(settings.submissions_dir.glob("sub_*"))


def test_a_conversion_is_published_without_consent(make_client, settings):
    c = make_client()
    r = send(c, by_entrylib())
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["guarantors"] == [] and "confirm_url" not in out
    status = c.get(f"/api/submissions/{out['id']}").json()
    assert status["state"] == "published", status
    import psycopg
    with psycopg.connect(settings.database_url) as conn:
        assert conn.execute("SELECT source_doi FROM entries").fetchone()[0] == "10.48550/arxiv.2601.00000"
    # a paper is converted once (design §4.8): the same paper again is refused, naming the entry
    again = send(c, by_entrylib())
    assert again.status_code == 409 and "already restates the paper doi:10.48550/arxiv.2601.00000" in \
        again.json()["error"]
    other = send(c, by_entrylib(arxiv="2601.00001"))
    assert other.status_code == 201, other.text


@pytest.mark.parametrize("change, words", [
    (lambda d: d["study"].pop("converted_from") and d["contributors"].__setitem__(slice(None), [
        {"id": "P4", "type": "human", "name": "B. Scholar", "orcid": "0000-0000-0000-0001",
         "positions": ["guarantor"]}]), None),
    (lambda d: d["contributors"][1].update(name="Example Ltd", registration="00000000"), "organisation EntryLib"),
    (lambda d: d["contributors"].append({"id": "P4", "type": "human", "name": "B. Scholar",
                                         "orcid": "0000-0000-0000-0001", "positions": ["guarantor"]}),
     "through POST /api/submissions"),
])
def test_only_entrylibs_conversions(make_client, change, words):
    doc = by_entrylib()
    change(doc)
    r = send(make_client(), doc)
    assert r.status_code == 422, r.text
    if words:
        assert words in r.json()["error"]


def test_what_the_route_takes():
    assert submissions.conversion_problem(by_entrylib()) is None
    again = by_entrylib()
    again.setdefault("entry", {})["id"] = "entrylib:2026.000001"       # a new version is its to take (§4.8)
    assert submissions.conversion_problem(again) is None


def published(client, settings, arxiv="2601.00000"):
    """A conversion published by the route: (its entry's ID, the claimset as published)."""
    import psycopg
    r = send(client, by_entrylib(arxiv=arxiv))
    assert r.status_code == 201, r.text
    assert client.get(f"/api/submissions/{r.json()['id']}").json()["state"] == "published"
    with psycopg.connect(settings.database_url) as conn:
        return conn.execute("SELECT p.concept_id, v.file FROM entries p JOIN versions v ON v.concept_id = p.concept_id"
                            " AND v.version = p.current_version WHERE p.source_doi = %s",
                            (f"10.48550/arxiv.{arxiv}",)).fetchone()


def new_version(concept, arxiv="2601.00000", based_on=1):
    doc = by_entrylib(arxiv=arxiv)
    doc["entry"] = {**doc.get("entry", {}), "id": concept, "correction_reason": "The converter reads tables better.",
                    "based_on": f"{concept}@v{based_on}"}
    doc["claims"][0]["statement"] += " Restated by the improved converter."
    return doc


def test_a_new_version_of_a_conversion_entrylib_guarantees(make_client, settings):
    """Design §4.8, *New versions*: republished when the converter improves, as a correction, without consent."""
    import psycopg
    c = make_client()
    concept, _ = published(c, settings)
    r = send(c, new_version(concept))
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["guarantors"] == [] and "confirm_url" not in out
    assert c.get(f"/api/submissions/{out['id']}").json()["state"] == "published"
    with psycopg.connect(settings.database_url) as conn:
        version, doc = conn.execute("SELECT p.current_version, v.file FROM entries p JOIN versions v ON v.concept_id"
                                    " = p.concept_id AND v.version = p.current_version WHERE p.concept_id = %s",
                                    (concept,)).fetchone()
        assert conn.execute("SELECT count(*) FROM entries").fetchone()[0] == 1          # no second entry
    entry = doc["entry"]
    assert version == 2 and entry["previous_version"] == f"{concept}@v1" and entry["status"] == "corrected"
    assert entry["changes"] and all(ch["reason"] == "The converter reads tables better." for ch in entry["changes"])
    assert entry["status_notice"]["issued_by"] == "EntryLib, the conversion guarantor"
    third = new_version(concept, based_on=2)             # and the version after that, made from the current one
    third["claims"][0]["statement"] += " Again."
    assert send(c, third).status_code == 201


def test_removals_are_reported(make_client, settings):
    c = make_client()
    concept, doc = published(c, settings)
    again = new_version(concept)
    del again["study"]["highlights"]
    r = send(c, again)
    assert r.status_code == 201, r.text
    assert "study.highlights" in r.json()["removals"] and concept in r.json()["removals_note"]


def test_a_conversion_an_author_took_over_is_theirs(make_client, settings):
    import psycopg
    c = make_client()
    concept, doc = published(c, settings)
    doc["contributors"].append({"id": "P9", "type": "human", "name": "B. Scholar", "orcid": "0000-0002-1825-0097",
                                "positions": ["guarantor"]})
    with psycopg.connect(settings.database_url) as conn:
        conn.execute("UPDATE versions SET file = %s WHERE concept_id = %s", (json.dumps(doc), concept))
    r = send(c, new_version(concept))
    assert r.status_code == 409, r.text
    assert "taken over" in r.json()["error"] and "B. Scholar (ORCID 0000-0002-1825-0097)" in r.json()["error"]
    assert "POST /api/submissions" in r.json()["error"]


def test_a_new_version_does_not_take_another_entrys_paper(make_client, settings):
    c = make_client()
    concept, _ = published(c, settings)
    other, _ = published(c, settings, arxiv="2601.00001")
    r = send(c, new_version(concept, arxiv="2601.00001"))               # the paper the other entry restates
    assert r.status_code == 409 and f"{other} already restates the paper doi:10.48550/arxiv.2601.00001" in \
        r.json()["error"]
    r = send(c, new_version(concept, arxiv="2601.00002"))               # a paper no entry restates: not this entry's
    assert r.status_code == 422 and "restates the same paper" in r.json()["error"]


def test_a_new_version_made_from_an_older_one_is_refused(make_client, settings):
    c = make_client()
    concept, _ = published(c, settings)
    assert send(c, new_version(concept)).status_code == 201
    stale = new_version(concept, based_on=1)
    stale["claims"][0]["statement"] += " And more."
    r = send(c, stale)
    assert r.status_code == 409 and f"the current version of {concept} is v2" in r.json()["error"]


def test_a_new_version_names_a_published_entry(make_client):
    r = send(make_client(), new_version("entrylib:2026.999999"))
    assert r.status_code == 422 and "not published on EntryLib" in r.json()["error"]


def test_an_invalid_conversion_comes_back_with_its_errors(make_client):
    doc = by_entrylib()
    doc["claims"][0]["support"] = []
    r = send(make_client(), doc)
    assert r.status_code == 422 and r.json()["errors"]


def test_the_paper_key():
    doc = by_entrylib()
    for given, key in (("arXiv:2601.00000", "10.48550/arxiv.2601.00000"), ("2601.00000v3", "10.48550/arxiv.2601.00000"),
                       ("math.ST/0601001", "10.48550/arxiv.math.st/0601001")):
        doc["study"]["converted_from"]["source_id"] = given
        assert source.key(doc) == key
    doc["study"]["converted_from"].update(id_type="doi", source_id="10.1002/NAV.22074")
    doc["study"]["origin"] = "converted"
    assert source.key(doc) == "10.1002/nav.22074"


def test_a_conversion_comes_as_a_package(make_client, tmp_path):
    """The converter sends a package (claimset.package), its tables' files with it."""
    from test_submissions import ZIP, package
    data = package(tmp_path, by_entrylib(arxiv="2601.00002"), files={"results.csv": b"a,b\n1,2\n"})
    c = make_client()
    r = c.post("/api/conversions", content=data, headers={**ZIP, "Authorization": f"Bearer {KEY}"})
    assert r.status_code == 201, r.text
    assert c.get(f"/api/submissions/{r.json()['id']}").json()["state"] == "published"
