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


def test_a_conversion_is_not_converted_again():
    doc = by_entrylib()
    doc.setdefault("entry", {})["id"] = "entrylib:2026.000001"
    assert "not converted again" in submissions.conversion_problem(doc)
    assert submissions.conversion_problem(by_entrylib()) is None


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
