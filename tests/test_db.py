import psycopg

from portal.db import migrate, migration_files


def test_migration_files_are_numbered_in_order():
    files = migration_files()
    assert files and files[0][1] == "0001_init.sql"
    assert [v for v, _, _ in files] == sorted(v for v, _, _ in files)


def test_migrate_applies_once(database_url):
    first = migrate(database_url)
    assert first == [name for _, name, _ in migration_files()]
    assert migrate(database_url) == []
    with psycopg.connect(database_url) as conn:
        extensions = {row[0] for row in conn.execute("SELECT extname FROM pg_extension")}
    assert {"vector", "pg_trgm"} <= extensions


def test_settings_defaults():
    from portal.config import Settings
    s = Settings.from_env({"PORTAL_BASE_URL": "https://example.org/"})
    assert s.base_url == "https://example.org"
    assert s.environment == "development"


def test_published_claimsets_are_entries(database_url):
    """Migration 0019 (design §2, principle 8): the table of published claimsets is `entries`, its indexes
    `entries_*`, and a submission says it is a new entry in `new_entry`."""
    migrate(database_url)
    with psycopg.connect(database_url) as conn:
        tables = {r[0] for r in conn.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")}
        indexes = {r[0] for r in conn.execute("SELECT indexname FROM pg_indexes WHERE tablename = 'entries'")}
        columns = {r[0] for r in conn.execute("SELECT column_name FROM information_schema.columns"
                                              " WHERE table_name = 'submissions'")}
    assert "entries" in tables and "papers" not in tables
    assert indexes and all(name.startswith("entries_") for name in indexes)
    assert "new_entry" in columns and "new_paper" not in columns
