"""Tests that need PostgreSQL (with pgvector) read TEST_DATABASE_URL; without it they are skipped."""

import datetime as dt
import os
import types
from pathlib import Path

import psycopg
import pytest

from portal.config import Settings
from portal.db import make_pool, migrate

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
os.environ["PORTAL_CROSSREF"] = "0"           # never ask Crossref from tests; test_crossref gives a fake answer
os.environ["PORTAL_LAB_FETCH"] = "0"          # never fetch a lab record from tests; test_labrecord fakes one
# never download the study-planning guides from tests: a stand-in checkout of their repository
os.environ["CLAIMSET_STUDY_PLANNING"] = str(Path(__file__).resolve().parent / "data" / "study-planning")


#: The day the tests publish on, when they give none: identifiers carry its year (ids.allocate), and the tests name
#: entries 2026.NNNNNN. Without it they failed from 1 January 2027, when the real day's year became 2027.
TEST_DAY = dt.date(2026, 12, 1)


class _TestDate(dt.date):
    @classmethod
    def today(cls):
        return TEST_DAY


@pytest.fixture(autouse=True)
def fixed_day(monkeypatch):
    """Publishing without a given day uses TEST_DAY, whatever the real date is."""
    from portal import publish
    monkeypatch.setattr(publish, "dt", types.SimpleNamespace(**{**vars(dt), "date": _TestDate}))


@pytest.fixture
def database_url():
    if not TEST_DATABASE_URL:
        pytest.skip("TEST_DATABASE_URL is not set")
    with psycopg.connect(TEST_DATABASE_URL, autocommit=True) as conn:       # start each test from an empty schema
        conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
    return TEST_DATABASE_URL


@pytest.fixture
def settings(database_url, tmp_path):
    return Settings.from_env({"DATABASE_URL": database_url, "PORTAL_PUBLISHED_DIR": str(tmp_path / "published"),
                              "PORTAL_SUBMISSIONS_DIR": str(tmp_path / "submissions"),
                              "PORTAL_REGISTRY_DIR": str(tmp_path / "registry"),
                              "PORTAL_BASE_URL": "https://entrylib.test"})


@pytest.fixture
def client(settings):
    from fastapi.testclient import TestClient

    from portal.app import create_app
    migrate(settings.database_url)
    pool = make_pool(settings.database_url, min_size=1, max_size=2)
    pool.open()
    try:
        with TestClient(create_app(settings, pool=pool, run_expiry=False)) as c:
            yield c
    finally:
        pool.close()


@pytest.fixture
def env(database_url, tmp_path):
    """A migrated database (an autocommit connection), a registry and a published directory, for publishing."""
    from publishing import BASE, TODAY, fake_classifier

    from portal.registry import Registry
    from portal.storage import FileStore
    migrate(database_url)
    conn = psycopg.connect(database_url, autocommit=True)
    published = tmp_path / "published"
    ctx = {"conn": conn, "registry": Registry(tmp_path / "registry").init(), "store": FileStore(published, BASE),
           "classifier": fake_classifier, "published_dir": published, "base_url": BASE, "today": TODAY}
    yield ctx, tmp_path
    conn.close()


@pytest.fixture
def app_client(settings):
    """The app with a local registry, a fake classifier and a fake ORCID (test_consent.FakeOrcid)."""
    from fastapi.testclient import TestClient
    from publishing import fake_classifier
    from test_consent import FakeOrcid

    from portal.app import create_app
    from portal.registry import Registry
    from portal.storage import FileStore
    migrate(settings.database_url)
    pool = make_pool(settings.database_url, min_size=1, max_size=3)
    pool.open()
    publisher = {"registry": Registry(settings.registry_dir).init(),
                 "store": FileStore(settings.published_dir, settings.base_url), "classifier": fake_classifier}
    try:
        with TestClient(create_app(settings, pool=pool, run_expiry=False, orcid=FakeOrcid(), publisher=publisher),
                        follow_redirects=False) as c:
            yield c
    finally:
        pool.close()
