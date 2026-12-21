"""The skills on entrylib.org and the message of /convert (design §7.4, *Skills*): every skill the claimset package
ships as a page and as text, the message that carries the skills themselves, and the MCP tool guide."""

from pathlib import Path

import pytest
from publishing import BASE

from portal import indexer, planning, reading, site, skills, specs

SKILL = "---\nname: {n}\ndescription: What {n} is for.\n---\n\n# The {n} skill\n\nBody of {n}.\n"


def fake(tmp, names=("claimset-from-paper", "claimset-submit")):
    root, examples = tmp / "skills", tmp / "examples"
    for n in names:
        (root / n).mkdir(parents=True)
        (root / n / "SKILL.md").write_text(SKILL.format(n=n), encoding="utf-8")
    examples.mkdir()
    (examples / skills.EXAMPLE).write_text('{"schema_version": "0.42"}\n', encoding="utf-8")
    return root, examples


def test_the_message_carries_the_skills(tmp_path):
    root, examples = fake(tmp_path)
    cat = skills.catalogue(root)
    assert cat["claimset-submit"]["title"] == "The claimset-submit skill"
    msg = skills.message(BASE, cat, (examples / skills.EXAMPLE).read_text())
    assert msg.startswith("I am an author of the attached paper")
    assert "never" not in msg.split("\n\n")[0]
    assert "Do not write it from memory and do not invent a format: use only the structure of the example" in msg
    order = [msg.index(x) for x in ("Body of claimset-from-paper", "Body of claimset-submit", '"schema_version"')]
    assert order == sorted(order)
    assert "name: claimset-submit" not in msg                       # front matter left out
    shown = skills.shown(BASE, cat)
    assert "Body of" not in shown and len(shown) < 3000                 # short: it copies in every browser
    assert "call its guide tool with name claimset-from-paper" in shown
    assert f"{BASE}/skills/claimset-from-paper.md and {BASE}/skills/claimset-submit.md" in shown
    assert "pip install claimset" in shown and "do not write a claimset from memory" in shown


def test_without_the_from_paper_skill_the_request_names_where_to_read(tmp_path):
    root, _ = fake(tmp_path, names=("claimset-submit",))
    cat = skills.catalogue(root)
    msg = skills.message(BASE, cat)
    assert skills.RAW.format(name="claimset-from-paper") in msg
    assert f"{BASE}/skills/claimset-submit.md" in msg and "Body of" not in msg
    assert "if you cannot read them, say so and stop" in msg
    assert skills.RAW.format(name="claimset-from-paper") in skills.shown(BASE, cat)


def test_pages_texts_and_guide(tmp_path):
    root, examples = fake(tmp_path)
    out, written = tmp_path / "out", {}

    def write_file(path, text):
        written[Path(path).relative_to(out).as_posix()] = text

    skills.write(out, site.shell, write_file, BASE, root=root, examples=examples)
    assert {"skills/index.html", "skills/claimset-submit.html", "skills/claimset-submit.md",
            "convert/message.txt"} <= set(written)
    assert written["skills/claimset-submit.md"] == SKILL.format(n="claimset-submit")
    assert "Body of claimset-submit" in written["skills/claimset-submit.html"]
    assert 'href="/skills/claimset-submit.md"' in written["skills/claimset-submit.html"]
    assert "Body of claimset-submit" in written["convert/message.txt"]
    assert skills.paths(skills.catalogue(root)) == ["/skills/", "/skills/claimset-from-paper",
                                                    "/skills/claimset-submit"]
    assert "claimset-submit" in skills.guide(root=root) and "never from memory" in skills.guide(root=root)
    assert skills.guide("claimset-submit", root=root) == SKILL.format(n="claimset-submit")
    with pytest.raises(KeyError):
        skills.guide("nothing", root=root)


def test_a_section_of_the_specification():
    spec = ("# Spec\n\n## 3. Objects\n\nintro\n\n### 3.4 Evidence\n\nev\n\n#### 3.4.1 Tables\n\nt\n\n"
            "### 3.5 Other\n\nx\n")
    part = skills.guide("specification", "3.4", spec_text=spec)
    assert part.startswith("### 3.4 Evidence") and "3.4.1 Tables" in part and "3.5" not in part
    assert skills.guide("specification", spec_text=spec) == spec
    with pytest.raises(KeyError):
        skills.guide("specification", "9.9", spec_text=spec)


def test_the_site_publishes_the_installed_skills(env):
    ctx, _ = env
    out = ctx["published_dir"]
    indexer.refresh_if_claimset_changed(ctx["conn"], None, out, BASE, "0.40.1")
    cat = skills.catalogue()
    assert "claimset-submit" in cat                                  # every claimset release ships it
    assert (out / "skills" / "claimset-submit.md").read_text() == cat["claimset-submit"]["text"]
    assert (out / "skills" / "claimset-submit.html").exists() and (out / "skills" / "index.html").exists()
    assert (out / "convert" / "message.txt").read_text() == skills.message(
        BASE, cat, (skills.examples_dir() / skills.EXAMPLE).read_text(encoding="utf-8"))
    assert (out / "convert.txt").read_text() == skills.shown(BASE, cat)              # the instructions /convert gives
    assert "do not write a claimset from memory" in (out / "convert.txt").read_text()
    convert = (out / "convert.html").read_text()
    assert 'data-copy="convert-line"' in convert and "do not write a claimset from memory" not in convert
    assert '<a href="/convert/message.txt"\ndownload="entrylib-convert-message.txt">' in convert
    assert "/skills/claimset-submit</loc>" in site.sitemap([], BASE)
    caddy = (Path(__file__).resolve().parent.parent / "deploy" / "Caddyfile").read_text()
    assert " /skills /skills/* " in caddy and " /convert/message.txt " in caddy and "/skills/*.md" in caddy
    llms = reading.llms_txt(BASE)
    assert f"{BASE}/skills/claimset-from-paper.md" in llms and "never from memory" in llms and " guide," in llms


def test_guide_gives_good_practice_for_planning_a_study():
    asked = []

    def planning(ref):
        asked.append(ref)
        if ref.endswith("#nothing"):
            raise ValueError("no entry 'nothing' in study-planning/prediction: the entries are mean-forecasts")
        return f"text of {ref}"

    assert skills.guide("study-planning", planning=planning) == "text of study-planning"
    assert skills.guide("study-planning/prediction", "mean-forecasts", planning=planning) == \
        "text of study-planning/prediction#mean-forecasts"
    assert skills.guide("study-planning/prediction#mean-forecasts", "ignored", planning=planning) == \
        "text of study-planning/prediction#mean-forecasts"
    with pytest.raises(KeyError, match="the entries are"):
        skills.guide("study-planning/prediction", "nothing", planning=planning)
    assert "study-planning" in skills.guide()


def test_guide_without_a_copy_of_good_practice_points_to_the_repository():
    def planning(ref):
        raise FileNotFoundError(ref)

    text = skills.guide("study-planning/prediction", planning=planning)
    assert skills.PLANNING_URL in text and "study-planning/prediction" in text


def test_guide_reads_the_guides_through_the_installed_claimset():
    bundle = pytest.importorskip("claimset.bundle")
    if not hasattr(bundle, "study_planning_dir"):
        pytest.skip("the installed claimset reads no repository of guides (before 0.51.4)")
    text = skills.guide("study-planning/prediction", "mean-forecasts")
    assert "## mean-forecasts" in text and "## References" in text


def test_the_requests_ask_for_the_byline_order():
    cat = {skills.FROM_PAPER: {"text": "x"}, skills.SUBMIT: {"text": "y"}}
    for text in (skills.short("https://entrylib.org", cat), skills.request("https://entrylib.org", cat)):
        assert "order of its byline" in text and "the agent, last" in text



def test_the_requests_name_each_step_and_where_its_rule_is(tmp_path):
    """Design §7.4, *Skills* (decided 10 December 2026): /convert asks an author's assistant for the steps it most
    often misses, in order, each with the section of the skill that holds its rule, and restates no rule, so that a
    weaker model has a list to work through and no second copy of a rule to diverge from the skill."""
    cat = skills.catalogue()
    pointers = ("(claimset-from-paper, section 2, *Ask the author*)", "(claimset-from-paper, *Non-negotiable rules*)",
                "(claimset-from-paper, section 3, *Contributors*)",
                "(claimset-from-paper, section 4, *Keep the paper's order*)", "(claimset-submit, *Classification*)",
                "claimset-submit's *Writing the text*", "(claimset-from-paper, section 3, `study.summary`)",
                "(claimset-from-paper, section 4, *Check with the author*)")
    skill = {n: cat[n]["text"] for n in (skills.FROM_PAPER, skills.SUBMIT)}
    for text in (skills.short(BASE, cat), skills.request(BASE, cat)):
        text = " ".join(text.split())
        for pointer in pointers:
            assert pointer in text, pointer
        assert text.index(pointers[0]) < text.index(pointers[-1]) < text.index("submit only when I say so")
        assert "Propose the paper's subfield" in text and "tell me its name" in text
        for detail in ("250 words", "subheadings", "Its sections become", "DOI's record"):   # said in the skills only
            assert detail not in text, detail
    sections = {"claimset-from-paper": ("## 2. Ask the author", "**Contributors**", "**Keep the paper's order**",
                                        "study.summary", "## 4. Check with the author", "## Non-negotiable rules"),
                "claimset-submit": ("**Classification**", "Writing the text")}
    for name, section in ((n, x) for n, xs in sections.items() for x in xs):
        assert section in skill[name], (name, section)                  # every pointer leads to a real section
    message = skills.message(BASE, cat)
    assert "at most 250 words" in message and "subheadings" in message  # the skills it carries say it
    llms = reading.llms_txt(BASE)
    assert "`study.sections`" in llms and "what the study is about first, defined in full" in llms


def test_the_texts_for_agents_point_to_the_one_summary_of_the_writing_rules():
    """Design §7.4, *Skills*: where the portal tells agents how to write a claimset (llms.txt, the MCP server's
    instructions, the messages of /convert), it names what the writing rules cover and points to the one summary of
    them, the claimset-submit skill's *Writing the text*, without restating them."""
    from portal import mcp_server
    cat = skills.catalogue()
    for text in (skills.short(BASE, cat), skills.request(BASE, cat), skills.message(BASE, cat),
                 reading.llms_txt(BASE), mcp_server.INSTRUCTIONS):
        text = " ".join(text.split())
        assert "*Writing the text*" in text and "claimset-submit" in text
        assert "LaTeX between dollar signs" in text and "code in backticks" in text
    for text in (skills.short(BASE, cat), skills.request(BASE, cat), reading.llms_txt(BASE), mcp_server.INSTRUCTIONS):
        assert "\\frac{a}{b}" not in text        # not restated in the portal's words (message.txt carries the skills)
    assert len(skills.short(BASE, cat)) < 3000                          # still short: it copies in every browser


def test_assistants_get_the_texts_as_pages_with_links_and_the_specification_in_parts(env):
    """ChatGPT opens only links, never an address written in a text file, and its fetcher could not read the 355 KB
    specification (3 December 2026): assistants get /convert.txt, the skills and the specification as web pages whose
    addresses are links, and the specification in parts of at most PART_LIMIT bytes (design §7.4)."""
    from portal import specs
    ctx, _ = env
    out = ctx["published_dir"]
    indexer.refresh_if_claimset_changed(ctx["conn"], None, out, BASE, "0.40.1")
    cat = skills.catalogue()
    page = (out / "convert.read.html").read_text()
    for n in ("claimset-from-paper", "claimset-submit"):
        assert f'<a href="{BASE}/skills/{n}.read">{BASE}/skills/{n}.read</a>' in page      # shown as it leads
        assert (out / "skills" / f"{n}.read.html").exists()
    assert f'<a href="{BASE}/spec/claimset/parts/">{BASE}/spec/claimset/parts/</a>' in page
    assert '<link rel="canonical" href="https://entrylib.test/convert.read">' in page and "<script" not in page
    assert "/convert.read" in site.SITEMAP_PAGES                                  # indexed: Gemini opens only those
    skill = (out / "skills" / "claimset-submit.read.html").read_text()
    assert "<pre>" in skill and '<link rel="canonical" href="https://entrylib.test/skills/claimset-submit">' in skill
    # the specification in parts: every numbered section and appendix is in one, none too large, nothing lost but
    # the history of changes
    entry = specs.catalogue()["claimset"]
    whole = entry["versions"][entry["current"]].read_text(encoding="utf-8")
    parts = specs.parts(whole)
    ids = [p[0] for p in parts]
    assert ids[:4] == ["intro", "1", "2", "3"] and "8" in ids and "A" in ids and len(ids) == len(set(ids))
    assert all(len(t.encode()) <= specs.PART_LIMIT for _, _, t in parts)
    kept = "\n".join(t for _, _, t in parts)
    for heading in (h for h in whole.split("\n") if h.startswith(("## ", "### "))):
        if not specs.HISTORY.match(heading.lstrip("# ")):
            assert heading in kept, heading
    folder = out / "spec" / "claimset" / "parts"
    index = (folder / "index.html").read_text()
    assert f'<a href="{BASE}/spec/claimset/parts/8">{BASE}/spec/claimset/parts/8</a>' in index    # to its page
    assert (out / "spec" / "claimset.read.html").read_text() == index          # the specification's page: its parts
    lab = (out / "spec" / "lab-record.read.html").read_text()                  # every long one, in parts
    assert f'<a href="{BASE}/spec/lab-record/parts/1">' in lab
    assert (out / "spec" / "lab-record" / "parts" / "1.md").exists()
    small = (out / "spec" / "extensions" / "review.read.html").read_text()     # a short one, whole
    assert "<pre># " in small and "/parts/" not in small
    assert (folder / "8.md").read_text().startswith("## 8. Statement text rules")
    eight = (folder / "8.html").read_text()
    assert f'previous: <a href="{BASE}/spec/claimset/parts/7">' in eight
    assert f'next: <a href="{BASE}/spec/claimset/parts/9">' in eight
    assert f'{BASE}/spec/claimset/{entry["current"]}.md' in eight               # the whole, not rewritten for them
    shown = skills.shown(BASE, cat)
    assert f"{BASE}/spec/claimset/parts/" in shown and "Without internet access the install fails" in shown
    assert "Ask me to attach the three files instead" in shown
    assert f"{BASE}/spec/claimset/parts/" in reading.llms_txt(BASE)
    caddy = (Path(__file__).resolve().parent.parent / "deploy" / "Caddyfile").read_text()
    for rule in ("rewrite @assistant_text /{re.readtext.1}.read.html",
                 "rewrite @assistant_guide /{re.guide.1}/{re.guide.2}.read.html",
                 "rewrite @assistant_spec /spec/{re.spec.1}.read.html",
                 "rewrite @assistant_spec_part /spec/{re.specpart.1}/parts/{re.specpart.2}.html"):
        assert rule in caddy, rule
    for path in ("/convert.read", "/llms.read", "/study-planning.read"):        # served from the published files
        assert f" {path} " in caddy and f" {path}.html " in caddy, path
    assert (out / "llms.read.html").exists() and (out / "study-planning.read.html").exists()
    # every address an assistant is led to has its page, and the versions' whole texts are left alone
    for path, page in (("/llms.txt", "/llms.read"), ("/skills/claimset-submit.md", "/skills/claimset-submit.read"),
                       ("/study-planning/prediction.md", "/study-planning/prediction.read"),
                       ("/spec/claimset.md", "/spec/claimset.read"),
                       ("/spec/claimset/0.46.md", "/spec/claimset/0.46.md"),
                       ("/spec/lab-record/parts/5.17.md", "/spec/lab-record/parts/5.17")):
        assert specs.read_href(BASE + path, BASE) == BASE + page, path


def test_a_text_page_links_every_address_and_escapes_the_rest():
    from portal import specs
    page = specs.text_page("T", "See https://entrylib.org/spec/claimset.md; then <b>x</b> & https://a.org/x.", "c")
    assert '<a href="https://entrylib.org/spec/claimset.md">https://entrylib.org/spec/claimset.md</a>; then' in page
    assert "&lt;b&gt;x&lt;/b&gt; &amp; " in page and '<a href="https://a.org/x">https://a.org/x</a>.' in page


def test_the_lines_people_paste_name_every_text_the_assistant_needs():
    """ChatGPT opened the instructions a person's line gave, but none of the texts they named (3 December 2026): it
    opens an address its person wrote, not one it found in a page. So the line to paste names them all, each a page
    with links (design §7.4); the plan line names every guide."""
    line = skills.line(BASE)
    for path in ("/convert.read", "/skills/claimset-from-paper.read", "/skills/claimset-submit.read",
                 "/spec/claimset.read"):
        assert BASE + path in line, path
    assert ".md" not in line and ".txt" not in line
    # what each text is, where to start in the specification, and what to do when one will not open
    assert f"the workflow ({BASE}/skills/claimset-from-paper.read)" in line
    assert f"the writing and submission rules ({BASE}/skills/claimset-submit.read)" in line
    assert f"the format specification ({BASE}/spec/claimset.read, a list of its parts: start with sections 1" in line
    assert line.endswith("If you cannot open one of these, tell me which, and I will attach it.")
    entry = specs.catalogue()["claimset"]
    ids = [p[0] for p in specs.parts(entry["versions"][entry["current"]].read_text(encoding="utf-8"))]
    assert {"1", "2", "3", "8", "10", "A"} <= set(ids)                  # the parts the line names exist
    convert = site.fixed_page("convert", BASE)
    assert f'id="convert-line">{line}</p>' in convert
    assert 'href="/spec/claimset.md" download="claimset-specification.md"' in convert   # with the message, offline
    plan = planning.line(BASE)
    assert plan.startswith(f"Help me plan a study before we run it, following {BASE}/study-planning.read")
    assert plan.endswith(skills.IF_NOT_OPENED)
    routes = [n for n, e in planning.catalogue()["guides"].items() if e["kind"] == "routes"]
    assert routes and all(f"{BASE}/study-planning/{name}.read" in plan for name in routes)
    assert f'id="plan-line">{plan}</p>' in site.fixed_page("lab", BASE)


PART = ("# Keeping a lab record: confirmation and finishing\n\nA part of the claimset-lab skill.\n\n"
        "## Rehearse the plan\n")


def with_parts(tmp):
    """A package whose lab skill comes in parts (design §7.4, *Skills*): Markdown files beside its SKILL.md."""
    root, examples = fake(tmp, names=("claimset-from-paper", "claimset-submit", "claimset-lab"))
    (root / "claimset-lab" / "confirmation.md").write_text(PART, encoding="utf-8")
    (root / "claimset-lab" / "sources.md").write_text("# Sources\n\nBody.\n", encoding="utf-8")
    return root, examples


def test_a_skill_in_parts_is_written_with_each_part(tmp_path):
    root, examples = with_parts(tmp_path)
    out, written = tmp_path / "out", {}

    def write_file(path, text):
        written[Path(path).relative_to(out).as_posix()] = text

    cat = skills.write(out, site.shell, write_file, BASE, root=root, examples=examples)
    assert list(cat["claimset-lab"]["parts"]) == ["confirmation", "sources"]
    assert cat["claimset-submit"]["parts"] == {}
    assert written["skills/claimset-lab/confirmation.md"] == PART
    page = written["skills/claimset-lab/confirmation.html"]
    assert "Rehearse the plan" in page and 'href="/skills/claimset-lab"' in page
    assert 'href="/skills/claimset-lab/confirmation.md"' in page
    assert "/skills/claimset-lab/confirmation.md" in written["skills/claimset-lab/confirmation.read.html"]
    assert 'href="/skills/claimset-lab/sources"' in written["skills/claimset-lab.html"]    # the skill lists its parts
    assert 'href="/skills/claimset-lab/confirmation"' in written["skills/index.html"]
    assert "/skills/claimset-lab/confirmation" in skills.paths(cat)
    assert "/skills/claimset-submit/" not in "".join(skills.paths(cat))


def test_guide_gives_a_part(tmp_path):
    root, _ = with_parts(tmp_path)
    assert skills.guide("claimset-lab/confirmation", root=root) == PART
    assert skills.guide("claimset-lab", "confirmation", root=root) == PART
    assert skills.guide("claimset-lab", root=root) == SKILL.format(n="claimset-lab")     # as the package ships it
    assert skills.guide("claimset-submit", root=root) == SKILL.format(n="claimset-submit")
    assert "claimset-lab (parts: confirmation, sources)" in skills.guide(root=root)
    with pytest.raises(KeyError, match="its parts are confirmation, sources"):
        skills.guide("claimset-lab/plans", root=root)
    with pytest.raises(KeyError, match="it is one page"):
        skills.guide("claimset-submit/plans", root=root)


def test_an_assistant_asking_for_a_part_gets_its_page():
    assert specs.read_href(f"{BASE}/skills/claimset-lab/confirmation.md", BASE) == \
        f"{BASE}/skills/claimset-lab/confirmation.read"
    caddy = (Path(__file__).resolve().parent.parent / "deploy" / "Caddyfile").read_text()
    assert "rewrite @assistant_skill_part /{re.skillpart.1}/{re.skillpart.2}/{re.skillpart.3}.read.html" in caddy
    assert "/skills/*/*.md" in caddy
