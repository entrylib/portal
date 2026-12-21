"""Coauthors confirm an entry that names them (design §4.5, Taking over): published without waiting for them, each
confirms on Your submissions, and may withdraw; the confirmation is the portal's, never in the file."""

import urllib.parse

from publishing import example
from test_confirm import confirm, sign_in_at_confirm, signed_in, tickets
from test_consent import submit

from portal import consent

CO = "0000-0002-1825-0097"
FORM = {"Content-Type": "application/x-www-form-urlencoded"}


def with_coauthor():
    doc = example()
    doc["contributors"].insert(1, {"id": f"P{len(doc['contributors']) + 1}", "type": "human", "name": "Bea Second",
                                   "orcid": CO, "positions": ["coauthor"]})
    return doc


def published(c):
    submit(c, with_coauthor())
    [ticket] = tickets(sign_in_at_confirm(c).text)
    assert confirm(c, ticket).status_code == 200
    c.cookies.clear()
    return "entrylib:2026.000001"


def post(c, entry, action):
    return c.post("/submissions/coauthor", content=urllib.parse.urlencode({"entry": entry, "action": action}),
                  headers=FORM, follow_redirects=False)


def test_a_coauthor_confirms_and_withdraws(app_client):
    entry = published(app_client)
    signed_in(app_client, CO)
    page = app_client.get("/submissions").text
    assert "Named as co-author" in page and "not confirmed" in page and 'value="confirm"' in page
    assert post(app_client, entry, "confirm").status_code == 303
    page = app_client.get("/submissions").text
    assert "confirmed " in page and 'value="withdraw"' in page
    assert post(app_client, entry, "withdraw").status_code == 303
    assert "not confirmed" in app_client.get("/submissions").text


def test_only_a_named_coauthor_confirms(app_client):
    entry = published(app_client)
    assert post(app_client, entry, "confirm").headers["location"] == "/submissions"     # no session: sign in
    signed_in(app_client, "0000-0001-5109-3700")
    assert post(app_client, entry, "confirm").status_code == 403
    assert "Named as co-author" not in app_client.get("/submissions").text


def test_confirmations_hold_for_the_entry_while_it_names_them(env):
    ctx, tmp = env
    from publishing import write

    from portal.publish import publish
    concept, _ = publish(write(tmp, with_coauthor()), **ctx)
    conn = ctx["conn"]
    assert consent.confirm_coauthor(conn, CO, concept)
    assert consent.confirmed_coauthors(conn, concept) == {CO}
    assert [x["confirmed"] is not None for x in consent.coauthored(conn, CO)] == [True]
    conn.execute("UPDATE entries SET coauthors = '{}' WHERE concept_id = %s", (concept,))   # a version without them
    assert consent.confirmed_coauthors(conn, concept) == set() and consent.coauthored(conn, CO) == []
    assert not consent.confirm_coauthor(conn, CO, concept)
