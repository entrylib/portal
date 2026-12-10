"""The claimset skills on entrylib.org, and the message an author gives their assistant on /convert. Each skill the
installed claimset package ships is written as a page and as plain text, so that an assistant can read it whatever
it can do: open a page, fetch a text, or find it by search. The message carries the skills themselves, so that an
assistant that can do none of these still has them.

    /skills/                                  every skill
    /skills/<name>, /skills/<name>.md         one skill, as a page and as text
    /skills/<name>/<part>, …/<part>.md        one part of a skill (the Markdown files beside its SKILL.md), the same
    /convert/message.txt                      the full message /convert offers to download and attach: the
                                              request, then the skills it needs and an example claimset

/convert shows and copies the short message (short()): the request, with where to read the rules (the MCP tool
`guide`, the skills' addresses, the package), and to stop rather than write from memory when none can be read.

Written by the indexer when the app starts, from the claimset package, like the specifications (specs.py): a new
claimset release publishes its skills. The words around them (the request, the page) are the portal's own.
"""

import re
from importlib import resources
from pathlib import Path

from . import chrome, markdown

FRONTMATTER = re.compile(r"\A---\n(?P<meta>.*?)\n---\n", re.S)
#: The skill /convert sends an author's assistant to, and the skill it builds on.
FROM_PAPER, SUBMIT = "claimset-from-paper", "claimset-submit"
#: The example the message carries: a complete native claimset, as an author's paper becomes.
EXAMPLE = "submission-native.json"
#: Where a skill the installed package does not ship yet is read (the claimset repository's main branch, as text).
RAW = "https://raw.githubusercontent.com/entrylib/claimset/main/skills/{name}/SKILL.md"


def skills_dir():
    return Path(str(resources.files("claimset") / "data" / "skills"))


def examples_dir():
    return Path(str(resources.files("claimset") / "data" / "examples"))


def parse(text):
    """(description from the front matter, title, body without the front matter) of a skill's text."""
    m = FRONTMATTER.match(text)
    meta, body = (m["meta"], text[m.end():]) if m else ("", text)
    found = re.search(r"^description:\s*(.+)$", meta, re.M)
    title = re.search(r"^# (.+)$", body, re.M)
    return (found[1].strip() if found else ""), (title[1].strip() if title else ""), body


#: A part's name: the file name of a Markdown file beside a skill's SKILL.md, without `.md`.
PART = re.compile(r"^[a-z0-9-]+$")


def catalogue(root=None):
    """{name: {text, title, description, parts}} of the skills under `root` (default: the installed package's);
    `parts` is {part: {text, title}}, the Markdown files beside the skill's SKILL.md (design §7.4, *Skills*)."""
    root = Path(root) if root else skills_dir()
    found = {}
    for f in sorted(root.glob("*/SKILL.md")) if root.is_dir() else []:
        text = f.read_text(encoding="utf-8")
        description, title, _ = parse(text)
        parts = {}
        for p in sorted(f.parent.glob("*.md")):
            if p.name != "SKILL.md" and PART.match(p.stem):
                part_text = p.read_text(encoding="utf-8")
                parts[p.stem] = {"text": part_text, "title": parse(part_text)[1] or p.stem}
        found[f.parent.name] = {"text": text, "title": title or f.parent.name, "description": description,
                                "parts": parts}
    return found


def page(shell, name, entry):
    """The page of one skill, in the site's `shell`."""
    _, _, body = parse(entry["text"])
    html, _ = markdown.convert(body)
    text = f"/skills/{name}.md"
    parts = entry.get("parts") or {}
    listed = ("" if not parts else '<p class="muted">Parts of this skill, each read when the work reaches it: '
              + " · ".join(f'<a href="/skills/{name}/{p}"><code>{p}</code></a> '
                           f'(<a href="/skills/{name}/{p}.md">text</a>)' for p in parts) + "</p>")
    main = (f'<div class="wrap spec"><p class="entry-top"><a href="/skills/">Skills</a> · <code>{name}</code> · '
            f'<a href="{text}">Plain text</a></p>{listed}<article class="spec-body prose-like">{html}</article></div>')
    head = f'<link rel="alternate" type="text/markdown" href="{text}">'
    ai = chrome.for_ai(f"{chrome.base_url()}/skills/{name}.read")      # the text as a page with links (design §7.4)
    return shell(entry["title"], main, head=head, ai=ai, canonical=f"/skills/{name}", script="/page.js",
                 description=entry["description"][:300] or f"The {name} skill for agents.")


def part_page(shell, name, part, entry):
    """The page of one part of a skill, in the site's `shell`: the skill it belongs to above it."""
    html, _ = markdown.convert(entry["text"])
    text = f"/skills/{name}/{part}.md"
    main = (f'<div class="wrap spec"><p class="entry-top"><a href="/skills/">Skills</a> · '
            f'<a href="/skills/{name}"><code>{name}</code></a> · <code>{part}</code> · <a href="{text}">Plain text</a>'
            f'</p><article class="spec-body prose-like">{html}</article></div>')
    head = f'<link rel="alternate" type="text/markdown" href="{text}">'
    ai = chrome.for_ai(f"{chrome.base_url()}/skills/{name}/{part}.read")
    return shell(entry["title"], main, head=head, ai=ai, canonical=f"/skills/{name}/{part}", script="/page.js",
                 description=f"A part of the {name} skill for agents: {part}.")


def index(shell, cat):
    def parts(n, e):
        return ("" if not e.get("parts") else " <span class=\"muted\">Parts: " + ", ".join(
            f'<a href="/skills/{n}/{p}"><code>{p}</code></a>' for p in e["parts"]) + ".</span>")
    rows = "".join(f'<li><a href="/skills/{n}"><code>{n}</code></a> {markdown.esc(e["title"])} '
                   f'<span class="muted">(<a href="/skills/{n}.md">text</a>)</span>{parts(n, e)}</li>'
                   for n, e in cat.items())
    main = ('<div class="wrap prose"><h1>Skills</h1><p>The instructions an agent follows to write, submit, revise and '
            "review claimsets, from the claimset package. Each has a plain-text copy, for agents that fetch text. An "
            'author turning their own paper into a claimset starts at <a href="/convert">Convert your paper</a>.</p>'
            f'<ul class="spec-list">{rows}</ul></div>')
    return shell("Skills", main, description="The claimset skills: what an agent follows to write and submit a "
                                             "claimset.")


def complete(cat):
    """Whether the package ships both skills the message carries."""
    return FROM_PAPER in cat and SUBMIT in cat


def request(base_url, cat):
    """The words an author sends with their paper: what to do, where the rules are, and to stop rather than guess.
    With both skills in the package they follow the request; otherwise it names where to read them."""
    base = base_url.rstrip("/")
    rule = ("- Write the claimset only from what you have read: these skills, the example claimset and, if you can "
            "open it, the specification. Do not write it from memory and do not invent a format: use only the "
            "structure of the example and the fields these texts name, and ask me when you need something they do "
            "not give.\n" if complete(cat) else
            "- Write the claimset only from the skills and the specification. Do not write it from memory and do "
            "not invent a format: if you cannot read them, say so and stop.\n")
    where = ("The skills you need follow this request: claimset-from-paper first, then claimset-submit, which it "
             "builds on, then an example claimset." if complete(cat) else
             "Read the skills at " + " and ".join(f"{base}/skills/{n}.md" if n in cat else RAW.format(name=n)
                                                  for n in (FROM_PAPER, SUBMIT)) + ".")
    return (
        f"I am an author of the attached paper and want to publish it on EntryLib ({base}) as a claimset.\n\n"
        f"Follow the claimset-from-paper skill. {where} The specification is at {base}/spec/claimset.md (also as a "
        f"page at {base}/spec/claimset, and in parts at {base}/spec/claimset/parts/ for an assistant that cannot read "
        "it whole); if you can run commands with internet access, `pip install claimset` gives you all of it "
        "(`claimset guide claimset-from-paper`).\n\n"
        + rule +
        "- Ask me the skill's questions before you build anything.\n"
        "- Use only what the paper says: add nothing, drop no condition, and keep results where the method did "
        "worse.\n"
        + AUTHOR_ORDER + PAPER_ORDER + SUBFIELD + WRITING +
        "- Draft a plain-language summary of at most 250 words for me to approve.\n"
        "- Before submitting, give me every claim with where it comes from in the paper, so I can check it.\n"
        f"- Validate the file (the validate tool of {base}/mcp, or I upload it at {base}/submit, which checks it), "
        "and submit only when I say so.\n")


#: The paper's authors in the order of its byline (claimset spec §3.11, Order): EntryLib refuses a submission whose
#: contributors list them otherwise.
AUTHOR_ORDER = ("- List the paper's authors exactly in the order of its byline, as its DOI's record gives them (me "
                "included, wherever I am in it), then anyone else, and yourself, the agent, last.\n")


def message(base_url, cat, example=None):
    """/convert/message.txt: the request, then the skills it names and the example, so that an assistant that can
    open no address still has them. Without claimset-from-paper in the package, the request with addresses."""
    if not complete(cat):
        return request(base_url, cat)
    parts = [request(base_url, cat)]
    for name in (FROM_PAPER, SUBMIT):
        parts.append(f"===== SKILL {name} (from the claimset package) =====\n\n{parse(cat[name]['text'])[2].strip()}\n")
    if example:
        parts.append(f"===== EXAMPLE CLAIMSET ({EXAMPLE}, from the claimset package) =====\n\n{example.strip()}\n")
    return "\n".join(parts)


#: The paper's own order, kept (claimset spec §3.1, §3.2): its sections, and its definitions as it introduces them.
PAPER_ORDER = ("- Keep the paper's order. Its sections become the claimset's sections: the paper's headings, in its "
               "words, without their numbers. Put each claim under the section that holds its evidence, never under "
               "the abstract, introduction or conclusion. Where a top-level heading names only a part of the paper "
               "(Results, Methods, Discussion), use its subheadings. Give no sections if the headings do not give at "
               "least two. And list the definitions in the order the paper introduces them, what the paper is about "
               "first and in full.\n")

#: Mathematics as LaTeX that reads as mathematics (design §7.4, *Skills*): converted papers wrote fractions with
#: slashes and a variable's name outside its formula.
#: How the text is written: said once, in the claimset package (spec §8, claimset-submit's *Writing the text*); the
#: messages name what it covers and point to it (design §7.4, *Skills*).
WRITING = ("- Write the text (mathematics in LaTeX between dollar signs, code in backticks, defined terms, "
           "references to the file's items, citations, paragraphs) as the claimset-submit skill's *Writing the text* "
           "says.\n")

#: The subfield is proposed and shown to the author (claimset spec §3.1): EntryLib refuses a submission without one.
SUBFIELD = ("- Propose the paper's subfield from EntryLib's list (the skills say where it is) and tell me its name, "
            "so that I can agree to it or name another.\n")


def short(base_url, cat):
    """The message /convert shows and copies: what to do, and where to read the rules, in the order an assistant can
    use them (EntryLib's connector, an address, the package), then to stop if it can use none. It is short, so that
    it copies in every browser; the full message, with the rules in it, is downloaded instead (message())."""
    base = base_url.rstrip("/")
    texts = " and ".join(f"{base}/skills/{n}.md" if n in cat else RAW.format(name=n) for n in (FROM_PAPER, SUBMIT))
    files = texts.replace(" and ", ", ") + f" and {base}/spec/claimset.md"
    return (
        f"I am an author of the attached paper and want to publish it on EntryLib ({base}) as a claimset.\n\n"
        f"Follow the claimset-from-paper skill, which builds on claimset-submit. Read both before you build anything, "
        f"from the first of these you can use:\n"
        f"1. EntryLib's connector (the MCP server at {base}/mcp): call its guide tool with name claimset-from-paper, "
        f"then claimset-submit, and specification for the format.\n"
        f"2. The web: read {texts}, and the specification at {base}/spec/claimset.md. If the specification is too "
        f"long for you to read at once, read it in parts, listed at {base}/spec/claimset/parts/.\n"
        "3. A terminal with internet access: pip install claimset, then claimset guide claimset-from-paper. Without "
        "internet access the install fails: do not try it.\n"
        "If you can use none of these, tell me and stop: do not write a claimset from memory. Ask me to attach the "
        f"three files instead: {files}.\n\n"
        "- Write the claimset only from what you have read. Do not invent a format: use only the fields these texts "
        "name, and ask me when you need something they do not give.\n"
        "- Ask me the skill's questions before you build anything.\n"
        "- Use only what the paper says: add nothing, drop no condition, and keep results where the method did "
        "worse.\n"
        + AUTHOR_ORDER + PAPER_ORDER + SUBFIELD + WRITING +
        "- Draft a plain-language summary of at most 250 words for me to approve.\n"
        "- Before submitting, give me every claim with where it comes from in the paper, so I can check it.\n"
        f"- Validate the file (the validate tool of {base}/mcp, or I upload it at {base}/submit, which checks it), "
        "and submit only when I say so.\n")


#: The last sentence of a line people paste (line(), planning.line()): what to do when an address will not open.
IF_NOT_OPENED = "If you cannot open one of these, tell me which, and I will attach it."


def line(base_url, cat=None):
    """The line /convert gives people to paste with their paper: the instructions' address and the address of every
    text they need, each a page with links. An assistant such as ChatGPT opens an address its person wrote, but
    not one it found in a page it fetched (3 December 2026), so the person's line names them all (design §7.4)."""
    base = base_url.rstrip("/")
    cat = catalogue() if cat is None else cat
    from . import specs
    # each text with what it is, so that an assistant knows what it lacks when one will not open, and the
    # specification's page for what it is: the list of its parts, the ones to read first named
    texts = [f"the {what} ({base}/skills/{n}.read)" for n, what in ((FROM_PAPER, "workflow"),
                                                                    (SUBMIT, "writing and submission rules"))
             if n in cat]
    texts.append(f"the format specification ({base}/spec/claimset.read, a list of its parts: start with "
                 f"{specs.CLAIMSET_FIRST})")
    return (f"Turn my paper into a claimset for EntryLib, following {base}/convert.read. Before you start, read "
            + ", ".join(texts[:-1]) + " and " + texts[-1] + ". " + IF_NOT_OPENED)


def shown(base_url, cat=None):
    """The message as /convert shows and copies it: the short one (short())."""
    return short(base_url, catalogue() if cat is None else cat)


def paths(cat):
    """The skills' addresses, for the sitemap."""
    return ["/skills/"] + [p for n, e in cat.items()
                           for p in [f"/skills/{n}"] + [f"/skills/{n}/{part}" for part in e.get("parts") or {}]]


def write(published_dir, shell, write_file, base_url, root=None, examples=None):
    """Write the skills' pages and texts under `published_dir`/skills, the instructions /convert gives an author's
    assistant (/convert.read, a page with links; /convert.txt, the text) and the full message it offers to download
    (/convert/message.txt)."""
    out = Path(published_dir)
    cat = catalogue(root)
    for name, entry in cat.items():
        write_file(out / "skills" / f"{name}.html", page(shell, name, entry))
        write_file(out / "skills" / f"{name}.md", entry["text"])
        for part, p in entry["parts"].items():
            write_file(out / "skills" / name / f"{part}.html", part_page(shell, name, part, p))
            write_file(out / "skills" / name / f"{part}.md", p["text"])
    write_file(out / "skills" / "index.html", index(shell, cat))
    ex = Path(examples) if examples else examples_dir()
    example = (ex / EXAMPLE).read_text(encoding="utf-8") if (ex / EXAMPLE).exists() else None
    write_file(out / "convert.txt", shown(base_url, cat))                  # what the line on /convert points to
    write_file(out / "convert" / "message.txt", message(base_url, cat, example))
    # the same texts as web pages whose addresses are links, which the server gives AI assistants at the texts'
    # addresses: ChatGPT opens only links, never an address written in a text file (design §7.4, *For AI assistants*)
    from . import specs
    base = base_url.rstrip("/")
    # /convert.read: the address /convert gives assistants, a page with links whoever fetches it; each link to one of
    # the site's texts leads to its page (specs.read_href)
    write_file(out / "convert.read.html",
               specs.text_page("Turn a paper into a claimset: instructions for AI assistants", shown(base_url, cat),
                               f"{base}/convert.read", f"{base}/convert.txt", base=base))
    for name, entry in cat.items():
        write_file(out / "skills" / f"{name}.read.html",
                   specs.text_page(f"Skill {name}", entry["text"], f"{base}/skills/{name}",
                                   f"{base}/skills/{name}.md", base=base))
        for part, p in entry["parts"].items():
            write_file(out / "skills" / name / f"{part}.read.html",
                       specs.text_page(f"Skill {name}, part {part}", p["text"], f"{base}/skills/{name}/{part}",
                                       f"{base}/skills/{name}/{part}.md", base=base))
    return cat


PLANNING = "study-planning"
PLANNING_URL = "https://github.com/entrylib/study-planning"


def guide(name=None, section=None, root=None, spec_text=None, planning=None):
    """The text the MCP tool `guide` returns: the list of skills; one skill, or one part of it ('claimset-lab/
    confirmation', or the skill's name with `section` the part); the specification, whole or one numbered section
    (`3.4`, with its subsections); or EntryLib's good practice for planning a study (`study_planning`)."""
    cat = catalogue(root)
    if not name:
        with_parts = [f"{n} (parts: {', '.join(e['parts'])})" if e["parts"] else n for n, e in cat.items()]
        return ("Skills: " + ", ".join(with_parts) + ". Ask for one by name, a part of one by name='SKILL/PART' "
                "(claimset-lab/confirmation), or for name='specification' (optionally a "
                "section such as '3.4'). Write a claimset only from these texts, never from memory. "
                "name='study-planning' gives EntryLib's good practice for planning a study: which measure, test or "
                "design fits a kind of study, and why, with its references.")
    if name.split("/")[0].split("#")[0] == PLANNING:
        return study_planning(name, section, planning)
    if name == "specification":
        text = spec_text if spec_text is not None else _spec()
        return _section(text, section) if section else text
    name, _, part = name.partition("/")
    if name not in cat:
        raise KeyError(f"no skill {name}: the skills are {', '.join(cat)}, and 'specification'")
    parts = cat[name]["parts"]
    part = part or section
    if part:
        if part not in parts:
            raise KeyError(f"the skill {name} has no part {part}"
                           + (f": its parts are {', '.join(parts)}" if parts else ": it is one page"))
        return parts[part]["text"]
    if parts:
        return (cat[name]["text"].rstrip("\n") + f"\n\n---\nThe other parts of this skill, each read when the work "
                f"reaches it: {', '.join(parts)}. Ask for one with name='{name}/PART'.\n")
    return cat[name]["text"]


def study_planning(name, entry=None, planning=None):
    """EntryLib's good practice for planning a study, from the copy the installed claimset package carries
    (`claimset.bundle.study_planning`): 'study-planning' the list of guides, 'study-planning/prediction' one guide,
    'study-planning/prediction#mean-forecasts' (or `entry` 'mean-forecasts') one entry with its references. A
    claimset too old to carry it gets the repository's address instead. `planning` replaces the package's function
    (tests)."""
    ref = name if not entry or "#" in name else f"{name}#{entry}"
    if planning is None:
        try:
            from claimset.bundle import study_planning as planning
        except ImportError:
            planning = None
    try:
        if planning is None:
            raise FileNotFoundError
        return planning(ref)
    except FileNotFoundError:
        return (f"The claimset package installed here carries no copy of the good practice for planning a study. "
                f"Read it at {PLANNING_URL}: the list in README.md, each guide as GUIDE.md, each entry under its "
                f"heading ({ref}).")
    except ValueError as exc:
        raise KeyError(str(exc)) from None


def _spec():
    from . import specs
    entry = specs.catalogue()["claimset"]
    return entry["versions"][entry["current"]].read_text(encoding="utf-8")


def _section(text, number):
    """Section `number` of a Markdown specification, from its heading to the next heading of its level or above."""
    lines = text.split("\n")
    head = re.compile(rf"^(#+) {re.escape(number)}\.? ")
    start = next((i for i, line in enumerate(lines) if head.match(line)), None)
    if start is None:
        raise KeyError(f"the specification has no section {number}")
    level = len(head.match(lines[start])[1])
    end = next((i for i in range(start + 1, len(lines))
                if re.match(r"^(#+) ", lines[i]) and len(re.match(r"^(#+) ", lines[i])[1]) <= level), len(lines))
    return "\n".join(lines[start:end]).strip() + "\n"
