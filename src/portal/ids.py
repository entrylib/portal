"""Claimset identifiers (claimset spec §7): the platform's provisional identifier `entrylib:<year>.<number>`."""


from claimset.revision import record_folder
from entrylib_pages.refs import url_key, year_number  # noqa: F401 - shared with the pages

PREFIX = "entrylib:"


def make_id(year, number):
    return f"{PREFIX}{year}.{number:06d}"


def allocate(conn, year):
    """The next identifier for `year`. Runs in its own statement, so a number is never handed out twice."""
    row = conn.execute(
        "INSERT INTO id_counters (year, last) VALUES (%s, 1) "
        "ON CONFLICT (year) DO UPDATE SET last = id_counters.last + 1 RETURNING last", (year,)).fetchone()
    return make_id(year, row[0])


def folder(concept_id):
    """The claimset's registry folder, `2026/000/entrylib_2026.000123` (revision spec §2.4)."""
    return record_folder(concept_id)
