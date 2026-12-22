"""EntryLib's good practice for planning a study on entrylib.org, and the message a researcher gives their assistant
on /lab to plan a study with it. Each guide of https://github.com/entrylib/study-planning, read from the repository,
is written as a page and as plain text, so that an assistant can read it whatever it can do: open a page, fetch a
text, or find it by search; the MCP tool `guide` reads the same guides through the claimset package.

    /study-planning/                          the guides, with what a guide holds
    /study-planning/<field>/README, .md       a field's routes: the entries to read for each kind of study
    /study-planning/<field>/<guide>, .md      one guide, as a page and as text
    /study-planning/<old>, <old>.md           a guide's old place, whose anchors point to where each entry is now
    /study-planning/message.txt               the full message /lab offers to download and attach: the request, then
                                              every guide
    /study-planning.txt                       the instructions /lab's line points to (short())

/lab gives one line to copy, "Help me plan a study before we run it, following <base>/study-planning.txt". That file
is the short message (short()): the request, with where to read the guides (the MCP tool `guide`, the guides'
addresses, the package), and to stop rather than plan from memory when none can be read.

The guides are read from their repository (claimset.bundle.study_planning_dir, from claimset 0.51.4: downloaded,
kept for an hour, and the last copy read when the repository cannot be reached), written when the app starts, and
written again when the repository has moved on (refresh(), from the app's periodic round). An older claimset gives
the copy it carries. The words around the guides (the request, the pages) are the portal's own.
"""

import json
import re
from importlib import resources
from pathlib import Path

from . import chrome, markdown

REPOSITORY = "https://github.com/entrylib/study-planning"


#: Files of the repository for those who work on it, not guides.
NOT_GUIDES = ("AGENTS.md", "CLAUDE.md")
#: A guide's old place: its entries say where each is now ("Moved to [prediction/evaluation#mean-forecasts](…)").
MOVED = re.compile(r"^Moved to \[", re.M)


def planning_dir():
    """The folder of guides to publish: from the guides' repository, as the claimset package reads it
    (claimset.bundle.study_planning_dir); from a claimset older than 0.51.4, the copy it carries. None without any."""
    try:
        from claimset.bundle import study_planning_dir
    except ImportError:
        old = Path(str(resources.files("claimset") / "data" / "study-planning"))
        return old if (old / "README.md").is_file() else None
    try:
        return study_planning_dir()
    except FileNotFoundError:
        return None


def catalogue(root=None):
    """{"readme": text or None, "source": SOURCE.json or {}, "guides": {name: {text, title, version, kind}}} of the
    guides under `root` (default: planning_dir()), by their path without .md: `prediction/README` (kind `routes`, a
    field's routes), `prediction/evaluation` (`guide`), `prediction` (`moved`, an old place), and any other text
    (`other`). Empty without guides."""
    root = Path(root) if root else planning_dir()
    if root is None or not (root / "README.md").is_file():
        return {"readme": None, "source": {}, "guides": {}}
    guides = {}
    for f in sorted(root.rglob("*.md")):
        rel = f.relative_to(root)
        if rel.as_posix() == "README.md" or f.name in NOT_GUIDES or any(p.startswith(".") for p in rel.parts):
            continue
        text = f.read_text(encoding="utf-8")
        title = re.search(r"^# (.+)$", text, re.M)
        version = re.search(r"^Version (\S+)", text, re.M)
        field = (len(rel.parts) == 2 and (root / rel.parts[0] / "README.md").is_file()
                 and rel.parts[0] != "claimset-code")
        kind = ("moved" if len(rel.parts) == 1 and MOVED.search(text) else "routes" if field and f.name == "README.md"
                else "guide" if field or len(rel.parts) == 1 else "other")
        guides[rel.with_suffix("").as_posix()] = {"text": text, "title": title[1].strip() if title else rel.stem,
                                                  "version": version[1] if version else "", "kind": kind}
    source = root / "SOURCE.json"
    return {"readme": (root / "README.md").read_text(encoding="utf-8"),
            "source": json.loads(source.read_text(encoding="utf-8")) if source.is_file() else {}, "guides": guides}


def _read(cat):
    """The guides an assistant reads, in order: each field's routes, then its guides (not the old places)."""
    return {n: e for n, e in cat["guides"].items() if e["kind"] in ("routes", "guide")}


def _links(text, name, prefix):
    """`text` with its links to the repository's Markdown files (`evaluation.md#x`, `../simulation/design.md`) made
    addresses under `prefix`: pages (prefix "/study-planning", without .md) or texts (a full address, with .md)."""
    import posixpath
    folder = posixpath.dirname(name)
    texts = prefix.startswith("http")

    def to(m):
        path = posixpath.normpath(posixpath.join("/", folder, m[1])).lstrip("/")
        return f"]({prefix}/{path}{'.md' if texts else ''}{m[2] or ''})"
    return re.sub(r"\]\((?![a-z]+:|/|#)([^)\s#]+)\.md(#[^)\s]*)?\)", to, text)


def paths(cat):
    """The guides' addresses, for the sitemap."""
    return ["/study-planning/"] + [f"/study-planning/{n}" for n in cat["guides"]] if cat["guides"] else []


def _from(cat):
    s = cat["source"]
    commit = (s.get("commit") or "")[:7]
    return (f'From <a href="{REPOSITORY}">entrylib/study-planning</a>'
            + (f' at <a href="{REPOSITORY}/tree/{s["commit"]}">{commit}</a> ({markdown.esc(s.get("date", ""))})'
               if commit else "") + ".")


def page(shell, name, entry, cat):
    """The page of one guide, in the site's `shell`."""
    html, _ = markdown.convert(_links(entry["text"], name, "/study-planning"))
    text = f"/study-planning/{name}.md"
    main = (f'<div class="wrap spec"><p class="entry-top"><a href="/study-planning/">Planning a study</a> · '
            f'<code>{name}</code> · <a href="{text}">Plain text</a></p>'
            f'<article class="spec-body prose-like">{html}</article>'
            f'<p class="muted small">{_from(cat)} Changes are proposed there, with the references that support them.'
            f"</p></div>")
    head = f'<link rel="alternate" type="text/markdown" href="{text}">'
    ai = chrome.for_ai(f"{chrome.base_url()}/study-planning/{name}.read")    # the text as a page with links
    return shell(entry["title"], main, head=head, ai=ai, canonical=f"/study-planning/{name}", script="/page.js",
                 description=f"EntryLib's good practice for planning a study: {entry['title']}. Defaults for the "
                             f"choices a study makes, each with its reason and references.")


def index(shell, cat):
    """/study-planning/: the guides, then what a guide holds and how it changes (those sections of the repository's
    README; its opening and its list of guides are the page's own)."""
    def row(n, e):
        version = f"v{markdown.esc(e['version'])}, " if e["version"] else ""
        return (f'<li><a href="/study-planning/{n}">{markdown.esc(e["title"])}</a> '
                f'<span class="muted">({version}<a href="/study-planning/{n}.md">text</a>)</span></li>')
    rows = "".join(row(n, e) for n, e in _read(cat).items())
    readme = ""
    if cat["readme"]:
        start = cat["readme"].find("\n## What a guide holds")
        text = cat["readme"][start:] if start >= 0 else ""
        text = _links(text, "README", "/study-planning")
        text = text.replace("`LICENSE`", f"[LICENSE]({REPOSITORY}/blob/main/LICENSE)")    # a file of the repository
        readme, _ = markdown.convert(text) if text else ("", None)
    main = ('<div class="wrap prose"><h1>Good practice for planning a study</h1>'
            "<p>Defaults for the choices a study makes before it is run: which measure, which test, which design fits "
            "a kind of study, and why. Each default cites the papers it rests on. They are proposals, never "
            "requirements: a study may choose otherwise, and says why. An assistant planning a study with you "
            'proposes them and asks you about the rest (<a href="/lab#plan">plan a study with any assistant</a>).</p>'
            f'<ul class="spec-list">{rows}</ul>'
            f'<article class="prose-like">{readme}</article><p class="muted small">{_from(cat)}</p></div>')
    return shell("Good practice for planning a study", main, canonical="/study-planning/",
                 description="Defaults for designing and evaluating research, each with its reason and references: "
                             "measures, tests and designs by kind of study.")


def line(base_url, cat=None):
    """The line /lab gives people to paste: the instructions' address and every guide's, each a page with links,
    since an assistant such as ChatGPT opens an address its person wrote but not one it found in a page it fetched
    (design §7.4)."""
    from .skills import IF_NOT_OPENED
    base = base_url.rstrip("/")
    cat = cat or catalogue()
    routes = [f"{name.split('/')[0]} ({base}/study-planning/{name}.read)"
              for name, e in cat["guides"].items() if e["kind"] == "routes"]
    return (f"Help me plan a study before we run it, following {base}/study-planning.read"
            + (f". Then read the routes of the field of the study, which name the entries of the guides to read: "
               f"{', '.join(routes)}" if routes else "")
            + ". " + IF_NOT_OPENED)


def short(base_url, cat=None):
    """/study-planning.txt, the instructions /lab's line points to: plan the study with me, one choice at a time,
    from the guides; where to read them, in the order an assistant can use them (EntryLib's connector, an address,
    the package); and to stop if it can use none. The full message, with the guides in it, is downloaded instead
    by an assistant that can open no address (message())."""
    cat = catalogue() if cat is None else cat
    base = base_url.rstrip("/")
    routes = [f"{base}/study-planning/{n}.md" for n, e in cat["guides"].items() if e["kind"] == "routes"]
    web = (f"{base}/study-planning/README.md lists the kinds of study; the routes of each field name the entries "
           f"to read, in order: {', '.join(routes)}" if routes else f"the .md files at {REPOSITORY}")
    return (
        "Help me plan a study before we run it. I will describe the question, the data or material, and what I "
        "want to compare or find out.\n\n"
        "Use EntryLib's good practice for planning a study, read from the first of these you can use:\n"
        f"1. EntryLib's connector (the MCP server at {base}/mcp): call its guide tool with name study-planning, then "
        "the field that fits the study (for example study-planning/prediction), whose routes name the entries to "
        "read (for example study-planning/prediction/evaluation#mean-forecasts).\n"
        f"2. The web: {web}.\n"
        "3. A terminal: pip install claimset, then claimset guide study-planning.\n"
        "If you can use none of these, tell me and stop: do not plan from memory. I will attach the guides instead."
        "\n\n" + _rules())


def _rules():
    return (
        "- Agree the design with me one choice at a time: what is measured or compared, the data, the measures, the "
        "test or analysis, the decision rule, the sample and when to stop.\n"
        "- When a guide entry fits, propose its default with its reason and its reference (for example "
        "study-planning/prediction#mean-forecasts) and ask whether I agree. When none fits, ask me openly, or "
        "propose a methodological source you can cite; never a choice you cannot justify.\n"
        "- A precedent is not a reason: that a well-known study or competition used a measure says what it did, not "
        "why it fits this study.\n"
        "- Do not decide for me. When I choose otherwise, record my choice and my reason.\n"
        "- End with the agreed plan as a list: each choice, what was chosen, and where it came from (me, a guide "
        "entry, a paper with its DOI). If the research is then done with an agent that can run commands, this list "
        "becomes the plan of its lab record (claimset lab plan --choice), recorded before any data is seen.\n")


def message(base_url, cat=None):
    """/study-planning/message.txt: the request, then every guide, so that an assistant that can open no address
    still has them. Without guides in the package, the short message alone."""
    cat = catalogue() if cat is None else cat
    if not cat["guides"]:
        return short(base_url, cat)
    base = base_url.rstrip("/")
    head = ("Help me plan a study before we run it. I will describe the question, the data or material, and what I "
            "want to compare or find out.\n\n"
            "Use EntryLib's good practice for planning a study: the guides follow this request, from "
            f"{REPOSITORY} (also at {base}/study-planning/). Plan only from them and from what I tell you, never "
            "from memory.\n\n" + _rules())
    parts = [head]
    if cat["readme"]:
        parts.append(f"===== WHAT A GUIDE HOLDS (study-planning README) =====\n\n{cat['readme'].strip()}\n")
    for name, entry in _read(cat).items():
        what = "ROUTES" if entry["kind"] == "routes" else "GUIDE"
        version = f" (v{entry['version']})" if entry["version"] else ""
        parts.append(f"===== {what} study-planning/{name}{version} =====\n\n{entry['text'].strip()}\n")
    return "\n".join(parts)


def write(published_dir, shell, write_file, base_url, root=None):
    """Write the guides' pages and texts under `published_dir`/study-planning, with the full message, and
    /study-planning.txt. Returns the catalogue; without guides to read, /study-planning.txt alone."""
    out = Path(published_dir) / "study-planning"
    cat = catalogue(root)
    from . import specs
    base = base_url.rstrip("/")
    write_file(Path(published_dir) / "study-planning.txt", short(base_url, cat))
    # each text also as a page with its addresses as links, for assistants that open only links (design §7.4)
    write_file(Path(published_dir) / "study-planning.read.html",
               specs.text_page("Plan a study: instructions for AI assistants", short(base_url, cat),
                               f"{base}/study-planning.read", f"{base}/study-planning.txt", base=base))
    if not cat["guides"]:
        return cat
    for name, entry in cat["guides"].items():
        write_file(out / f"{name}.html", page(shell, name, entry, cat))
        write_file(out / f"{name}.md", entry["text"])
        write_file(out / f"{name}.read.html", specs.text_page(entry["title"],
                                                              _links(entry["text"], name, f"{base}/study-planning"),
                                                              f"{base}/study-planning/{name}",
                                                              f"{base}/study-planning/{name}.md", base=base))
    if cat["readme"]:
        write_file(out / "README.md", cat["readme"])
    if cat["source"]:
        write_file(out / "SOURCE.json", json.dumps(cat["source"], indent=1) + "\n")    # what refresh() compares
    write_file(out / "index.html", index(shell, cat))
    write_file(out / "message.txt", message(base_url, cat))
    return cat


def written_commit(published_dir):
    """The commit of the guides written last under `published_dir`, or None."""
    try:
        source = Path(published_dir) / "study-planning" / "SOURCE.json"
        return json.loads(source.read_text(encoding="utf-8"))["commit"]
    except (OSError, ValueError, KeyError):
        return None
