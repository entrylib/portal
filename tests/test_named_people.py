"""People an entry names confirm or decline it (design §4.5, Taking over): coauthors, supervisors and contributors,
the guarantor aside. Published without asking them, each answers on Your submissions (confirming with their own
CRediT roles and a note, or saying they did not take part) and may withdraw it; what they say is the portal's, never
in the file."""

import urllib.parse

from publishing import example
from test_confirm import confirm, sign_in_at_confirm, signed_in, tickets
from test_consent import GUARANTOR, submit

from portal import consent

KOLASSA = "0000-0001-9393-0765"
FORM = {"Content-Type": "application/x-www-form-urlencoded"}


def with_contributor(position="contributor"):
    """The example naming a person who checked it, as entrylib:2026.000013 names Stephan Kolassa."""
    doc = example()
    doc["contributors"].insert(1, {"id": f"P{len(doc['contributors']) + 1}", "type": "human",
                                   "name": "Stephan Kolassa", "orcid": KOLASSA, "positions": [position],
                                   "credit_roles": ["validation", "writing_review_editing"]})
    return doc


def published(c, doc=None):
    submit(c, doc or with_contributor())
    [ticket] = tickets(sign_in_at_confirm(c).text)
    assert confirm(c, ticket).status_code == 200
    c.cookies.clear()
    return "entrylib:2026.000001"


def answer(c, entry, action, roles=(), note=""):
    fields = [("entry", entry), ("action", action), ("note", note)] + [("roles", r) for r in roles]
    return c.post("/submissions/named", content=urllib.parse.urlencode(fields), headers=FORM,
                  follow_redirects=False)


def test_a_contributor_confirms_with_their_roles_and_a_note(app_client):
    entry = published(app_client)
    signed_in(app_client, KOLASSA)
    page = app_client.get("/submissions").text
    assert "Entries that name you" in page
    assert "listed as contributor (Validation, Writing – review &amp; editing)" in page
    assert 'value="validation" checked' in page                   # the file's roles, ticked to start from
    r = answer(app_client, entry, "confirm", ["validation", "formal_analysis", "made_up"], "Checked the proof of C4.")
    assert r.status_code == 303 and r.headers["location"] == "/submissions#named"
    page = app_client.get("/submissions").text
    assert "You confirmed taking part" in page and "as Validation, Formal analysis." in page
    assert "Your note: Checked the proof of C4." in page and "made_up" not in page
    assert answer(app_client, entry, "withdraw").status_code == 303
    assert "You have not said anything of this entry yet" in app_client.get("/submissions").text


def test_a_named_person_says_they_did_not_take_part(app_client):
    entry = published(app_client, with_contributor("supervisor"))
    signed_in(app_client, KOLASSA)
    assert answer(app_client, entry, "decline", ["validation"]).status_code == 303
    page = app_client.get("/submissions").text
    assert "You said you did not take part" in page and "as Validation" not in page


def test_only_people_the_entry_names_answer(app_client):
    entry = published(app_client)
    assert answer(app_client, entry, "confirm").headers["location"] == "/submissions"     # no session: sign in
    signed_in(app_client, "0000-0002-1825-0097")
    assert answer(app_client, entry, "confirm").status_code == 403
    assert answer(app_client, entry, "approve").status_code == 400
    signed_in(app_client, GUARANTOR)                                  # the guarantor confirmed it already
    assert "Entries that name you" not in app_client.get("/submissions").text


def test_what_they_said_holds_while_the_entry_names_them(env):
    ctx, tmp = env
    from publishing import write

    from portal.publish import publish
    concept, _ = publish(write(tmp, with_contributor()), **ctx)
    conn = ctx["conn"]
    assert consent.say(conn, KOLASSA, concept, "confirmed", ["validation"], "x" * 400)
    said = consent.said_of(conn, concept)[KOLASSA]
    assert said["state"] == "confirmed" and said["credit_roles"] == ["validation"]
    assert len(said["note"]) == consent.NOTE_LENGTH
    conn.execute("UPDATE entries SET named = '{}' WHERE concept_id = %s", (concept,))   # a version without them
    assert consent.said_of(conn, concept) == {} and consent.named_in(conn, KOLASSA) == []
    assert not consent.say(conn, KOLASSA, concept, "declined")


def test_the_entry_page_marks_what_they_said(app_client, settings):
    """The write-up (static, served by Caddy) is drawn again when they answer."""
    entry = published(app_client)

    def page():
        return (settings.published_dir / "p" / "2026.000001.html").read_text(encoding="utf-8")
    assert 'class="named-unconfirmed"' in page() and "named-confirmed" not in page()      # grey until they answer
    signed_in(app_client, KOLASSA)
    answer(app_client, entry, "confirm", ["validation"], "Checked the proof of C4.")
    assert 'class="named-confirmed" title="Confirmed taking part, as Validation. Checked the proof of C4."' in page()
    answer(app_client, entry, "withdraw")
    answer(app_client, entry, "decline")
    assert "says they did not take part" in page()
