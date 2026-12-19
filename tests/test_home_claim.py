"""The home page's claim example, *A recent claim* (design §7.4, *Home page*)."""

import copy
import re

from publishing import example, with_platform, write

from portal import site
from portal.publish import publish

KEY = "2026.000001"


def published(doc=None, n=1):
    d = copy.deepcopy(doc or with_platform(example()))
    d["entry"] = {**d.get("entry", {}), "id": f"entrylib:2026.{n:06d}", "version": 1}
    return d


def claim(d, cid="C2"):
    return next(c for c in d["claims"] if c["id"] == cid)


def test_the_first_principal_claim_of_the_newest_entry():
    box = site.claim_example([published()])
    assert box.startswith('<aside class="claim-example"') and 'A recent claim:' in box
    assert '<h2 id="ex-claim"><a href="/p/2026.000001/C2">' in box
    # the write-up's tags (design §7.4, *Tags*), each a link to the claim's place in the record that opens its panel
    assert ('<a class="pv-how pv-tag pv-plan pv-plan-plan" href="/p/2026.000001/record#C2" '
            'data-help="tag-ex-C2-1" data-help-class="tag"') in box
    assert ('<a class="pv-how pv-tag pv-key" href="/p/2026.000001/C2" data-help="tag-ex-C2-key" '
            'data-help-class="tag"') in box and ">key</a>" in box
    assert ">evidence</a>" not in box                                 # no tag for the kind of support
    assert '<a class="chip" href="/p/2026.000001/record#E1">Evidence E1</a>' in box
    assert "May not hold:</span> All 1,200 series come from one retailer" in box
    assert '<a class="orcid" href="/people/0000-0000-0000-0000">' in box and "Guarantor:" in box
    assert '<a class="ex-id" href="/p/2026.000001">entrylib:2026.000001</a>' in box
    assert '<a class="ex-more" href="/p/2026.000001/C2">more</a>' in box
    assert "score-badge" not in box                                   # no published scores, no badge


def test_the_score_is_the_published_one():
    box = site.claim_example([published()], lambda key: {"claims": {"C2": {"score": 73, "band": "medium"}}})
    top = box.split('<div class="ex-top">')[1].split("</div>")[0]
    assert '<a class="score-badge band-medium" href="/p/2026.000001#score-C2" data-help="ex-help-score"' in top
    assert ">73 <span" in top and '<template id="ex-help-score"><h2>Support 73: ' in box
    assert site.claim_example([published()], lambda key: None).count("score-badge") == 0


def test_the_box_keeps_its_size():
    d = published()
    c = claim(d)
    c["name"] = "A named claim"
    c["statement"] = "word " * 80
    c["support"] = [{"kind": "empirical_quant", "evidence": e} for e in ("E1", "E1", "E2", "E3", "E4")]
    c["support"].append({"kind": "cited", "reference": "B1"})
    d["evidence"] += [{**d["evidence"][0], "id": e} for e in ("E2", "E3", "E4")]
    d["limitations"].append({"id": "L2", "statement": "long " * 60, "affects": ["C2"]})
    d["limitations"].insert(0, d["limitations"].pop())
    box = site.claim_example([d])
    statement = re.search(r'<p class="ex-statement">(.*?) <a class="ex-more"', box).group(1)
    assert len(statement) <= site.EXAMPLE_STATEMENT + 1 and statement.endswith("…")
    assert box.count('class="chip"') == site.EXAMPLE_CHIPS + 1            # three, and the rest in one
    assert '<a class="chip" href="/p/2026.000001/C2/record">+2 more</a>' in box   # E4 and B1; E1 once
    limit = re.search(r'May not hold:</span> (.*?) <a', box).group(1)
    assert len(limit) <= site.EXAMPLE_LIMITATION + 1 and limit.endswith("…")
    assert '+1 more</a></p>' in box and "A named claim" in box


def test_the_lab_run_and_plan_are_chips():
    d = published()
    d["evidence"][0]["lab_runs"] = ["RN3"]
    claim(d)["estimate"] = {"lab_plan": "PL3"}
    chips = re.findall(r'class="chip" href="([^"]+)">([^<]+)<', site.claim_example([d]))
    assert [t for _h, t in chips] == ["Evidence E1", "Run RN3", "Plan PL3"]
    assert chips[1][0] == chips[2][0] == "/p/2026.000001/C2/record"


def test_submitted_text_is_data():
    d = published()
    claim(d)["statement"] = '<script>alert(1)</script> and <b>bold</b>'
    d["limitations"][0]["statement"] = '<img src=x onerror=alert(1)>'
    box = site.claim_example([d])
    assert "<script>" not in box and "<img" not in box and "<b>" not in box and "&lt;script&gt;" in box


def test_which_entry_or_none():
    assert site.claim_example([]) == ""
    old, new = published(n=1), published(n=2)
    new["entry"]["status"] = "retracted"
    assert '/p/2026.000001/C2' in site.claim_example([new, old])        # the newest in force
    none = published()
    for c in none["claims"]:
        c["role"] = "supporting"
    none["study"]["contributions"] = []
    assert site.claim_example([none]) == ""
    page = site.home([])
    assert "claim-example" not in page and "{claim_example}" not in page


def test_the_home_page_shows_it(env):
    ctx, tmp = env
    publish(write(tmp, example()), **ctx)
    home = (ctx["published_dir"] / "index.html").read_text()
    hero = home.split('<section class="hero">')[1].split("</section>")[0]
    assert '<aside class="claim-example"' in hero and f'href="/p/{KEY}/C2"' in hero
    assert "score-badge" in hero.split('<div class="ex-top">')[1].split("</div>")[0]    # the published score


def test_each_tag_opens_what_it_means():
    box = site.claim_example([published()])
    for hid in ("tag-ex-C2-1", "tag-ex-C2-key"):
        assert f'data-help="{hid}"' in box and f'<template id="{hid}"><h2>' in box   # page.js: a pop-up
    plan = box.split('<template id="tag-ex-C2-1">')[1].split("</template>")[0]
    assert "<h2>Exploratory</h2>" in plan and "This claim rests on what the researchers found" in plan
    assert 'href="/read?view=claims&amp;planning=exploratory">Claims like this →' in plan     # Read's, with that tag
    assert "<h2>Key claim</h2><p>One of the findings the authors chose to highlight" in box
    assert 'src="/page.js' in site.home([published()])                           # the script that opens them
    d = published()
    c = claim(d)
    c.update(planning="confirmatory_with_deviations", hypothesis={"outcome": "not_supported"})
    box = site.claim_example([d])
    assert ">confirmatory*</a>" in box and ">refuted</a>" in box                  # both levels
    assert 'href="/read?view=claims&amp;planning=test">Claims like this' in box  # listed with the tests
    c.update(type="formal", support=[{"kind": "formal_proof", "evidence": "E1"}])
    box = site.claim_example([d])
    assert ">proof</a>" in box and ">proved</a>" not in box                     # the kind is not said twice
    c.update(type="prescriptive", support=[{"kind": "argument"}], alternatives=[{"option": "x", "reason": "y"}])
    c.pop("hypothesis", None)
    c.pop("planning", None)
    box = site.claim_example([d])
    assert ">choice</a>" in box and "Chosen over 1 alternative." in box     # a design choice (claimset v0.51)
    assert 'href="/read?view=claims&amp;planning=choice">Claims like this' in box


def test_formulae_are_rendered_and_never_cut():
    d = published()
    c = claim(d)
    c["name"] = "A constant $c$ added to the data"
    c["statement"] = ("For a model of data $z_t$ with a state direction $\\mathbf{w}_t'\\mathbf{u} = 1$ for every "
                      "[[D1:forecast skill]] and $F\\mathbf{u} = \\mathbf{u}$, " + "and more words " * 12)
    box = site.claim_example([d])
    statement = box.split('<p class="ex-statement">')[1].split('<a class="ex-more"')[0]
    assert "\\mathbf" not in statement.replace('encoding="application/x-tex">', "").split("<annotation")[0]
    assert statement.count("<math") == statement.count("</math>") >= 2 and "$" not in statement
    assert "forecast skill" in statement and "[[" not in statement and statement.rstrip().endswith("…")
    assert "<math" in box.split('<h2 id="ex-claim">')[1].split("</h2>")[0]
    for limit in range(5, 140, 3):                       # wherever it is cut, no formula is cut part way
        cut = site._cut_html(c["statement"], limit)
        assert cut.count("<math") == cut.count("</math>") and "$" not in cut
    assert site._cut_html("$x^2 + y^2 + z^2 + w^2$ is long", 3) == site._cut_html("$x^2 + y^2 + z^2 + w^2$", 99) + "…"
