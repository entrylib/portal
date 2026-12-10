"""The specifications on entrylib.org (portal issue #46): each one as a page and as plain text, from the Markdown that
ships with the installed claimset package (from the baseline on).

    /spec/                                   every specification
    /spec/claimset, /spec/claimset/0.40      the current version, a given version (+ .md: the text)
    /spec/lab-record/<v>, /spec/revision/<v>
    /spec/extensions, /spec/extensions/<name>, /spec/extensions/<name>/<v>

Written by the indexer when the app starts, so a new claimset release publishes its specifications.
"""

import re
from importlib import resources
from pathlib import Path

from . import chrome, markdown

KINDS = {"claimset": ("claimset", "Claimset"), "lab-record": ("lab-record", "Lab record"),
         "claimset-revision": ("revision", "Revision of published claimsets")}
FILE = re.compile(r"^(?P<name>[a-z][a-z0-9-]*?)-v(?P<version>\d+\.\d+)\.md$")
#: Headings left out of the contents: the change history at the top of each specification.
HISTORY = re.compile(r"^Changes (in|since) v")


def spec_dir():
    return Path(str(resources.files("claimset") / "data" / "spec"))


def _version_key(v):
    return tuple(int(x) for x in v.split("."))


def catalogue(root=None):
    """{address: {title, versions: {version: file}, current}}, address `claimset`, `extensions/qualitative`..."""
    root = Path(root) if root else spec_dir()
    found = {}
    for folder, prefix in ((root, ""), (root / "extensions", "extensions/")):
        if not folder.is_dir():
            continue
        for f in sorted(folder.glob("*.md")):
            m = FILE.match(f.name)
            if not m:
                continue
            if prefix:
                address, label = prefix + m["name"], m["name"].replace("-", " ").capitalize()
            elif m["name"] in KINDS:
                address, label = KINDS[m["name"]]
            else:
                continue
            entry = found.setdefault(address, {"label": label, "versions": {}})
            entry["versions"][m["version"]] = f
    for entry in found.values():
        entry["current"] = max(entry["versions"], key=_version_key)
        entry["title"] = _title(entry["versions"][entry["current"]])
    return found


def _title(f):
    first = f.read_text(encoding="utf-8").split("\n", 1)[0]
    return first.lstrip("# ").strip() or f.stem


def _contents(headings):
    items = [(level, anchor, title) for level, anchor, title in headings
             if level in (2, 3) and not HISTORY.match(title)]
    rows = "".join(f'<li class="toc-l{level}"><a href="#{markdown.esc(anchor)}">{markdown.inline(title)}</a></li>'
                   for level, anchor, title in items)
    return (f'<nav class="cs-toc spec-toc" aria-label="Contents"><p class="cs-toc-title">Contents</p><ol>{rows}</ol>'
            "</nav>")


def page(shell, address, entry, version):
    """The page of one version of a specification, in the site's `shell`."""
    f = entry["versions"][version]
    body, headings = markdown.convert(f.read_text(encoding="utf-8"))
    current = version == entry["current"]
    others = [v for v in sorted(entry["versions"], key=_version_key, reverse=True) if v != version]
    links = " · ".join(f'<a href="/spec/{address}/{v}">{v}</a>' for v in others)
    text = f"/spec/{address}/{version}.md"
    meta = [f"Version {version}" + (" (current)" if current else
                                    f' · <a href="/spec/{address}">current: {entry["current"]}</a>'),
            f'<a href="{text}">Plain text</a>']
    if links:
        meta.append(f"Other versions: {links}")
    main = (f'<div class="wrap spec"><p class="entry-top"><a href="/spec/">Specifications</a> · '
            f'{" · ".join(meta)}</p><div class="cs-layout">{_contents(headings)}'
            f'<article class="spec-body prose-like">{body}</article></div></div>')
    head = f'<link rel="alternate" type="text/markdown" href="{text}">'
    canonical = f"/spec/{address}" if current else f"/spec/{address}/{version}"
    ai = chrome.for_ai(read_href(chrome.base_url() + text, chrome.base_url()))   # its page for assistants (§7.4)
    return shell(entry["title"], main, head=head, ai=ai, canonical=canonical, script="/page.js",
                 description=f"{entry['label']} specification, version {version}.")


def index(shell, cat, root=None):
    root = Path(root) if root else spec_dir()
    rows = []
    for address in sorted(cat, key=lambda a: (a.startswith("extensions/"), a)):
        e = cat[address]
        older = [v for v in sorted(e["versions"], key=_version_key, reverse=True) if v != e["current"]]
        tail = (" · earlier: " + ", ".join(f'<a href="/spec/{address}/{v}">{v}</a>' for v in older)) if older else ""
        rows.append(f'<li><a href="/spec/{address}">{markdown.esc(e["label"])}</a> {e["current"]}'
                    f' <span class="muted">(<a href="/spec/{address}.md">text</a>{tail})</span></li>')
    main = ('<div class="wrap prose"><h1>Specifications</h1><p>The Claimset format is specified here: the claimset '
            "itself, the lab record it can come from, and how published claimsets are revised. Extensions add what "
            'one kind of work needs (<a href="/spec/extensions">about extensions</a>). Each page has a plain-text '
            "copy, for models and for diffing.</p>"
            f'<ul class="spec-list">{"".join(rows)}</ul></div>')
    return shell("Specifications", main, description="The Claimset specification, the lab record and the extensions.")


def extensions_page(shell, cat, root=None):
    root = Path(root) if root else spec_dir()
    readme = root / "extensions" / "README.md"
    text = readme.read_text(encoding="utf-8") if readme.exists() else ""
    text = re.sub(r"\A# [^\n]*\n+", "", text)                 # the README's own title: the page has one
    body, _ = markdown.convert(text) if text else ("", [])
    # the README links each specification by its file, as GitHub needs; here its page
    body = re.sub(r'href="([a-z][a-z0-9-]*)-v\d+\.\d+\.md"', r'href="/spec/extensions/\1"', body)
    rows = "".join(f'<li><a href="/spec/{a}">{markdown.esc(cat[a]["label"])}</a> {cat[a]["current"]}</li>'
                   for a in sorted(cat) if a.startswith("extensions/"))
    main = (f'<div class="wrap prose"><p class="entry-top"><a href="/spec/">Specifications</a></p>'
            f'<h1>Extensions</h1><ul class="spec-list">{rows}</ul>{body}</div>')
    return shell("Extensions", main)


def write(published_dir, shell, write_file, root=None):
    """Write every specification's pages and texts under `published_dir`/spec."""
    out = Path(published_dir) / "spec"
    cat = catalogue(root)
    for address, entry in cat.items():
        for version, f in entry["versions"].items():
            text = f.read_text(encoding="utf-8")
            write_file(out / address / f"{version}.html", page(shell, address, entry, version))
            write_file(out / address / f"{version}.md", text)
            if version == entry["current"]:
                write_file(out / f"{address}.html", page(shell, address, entry, version))
                write_file(out / f"{address}.md", text)
    write_file(out / "index.html", index(shell, cat, root))
    write_file(out / "extensions.html", extensions_page(shell, cat, root))
    return cat


# ---------- for AI assistants: texts as pages with links, the long specifications in parts ----------
#
# ChatGPT opens only links, never an address written in a text file, and its fetcher could not read the 355 KB
# Claimset specification (3 December 2026). Every text the site addresses to assistants therefore has a page at the
# same address with `.read` for its extension: the text, with every address in it a link that leads to the page of
# the same kind (read_href). A specification longer than PART_LIMIT is also published in parts, and its `.read` page
# is the list of them (design §7.4, *For AI assistants*).

#: The largest part of a specification, in bytes: well under what assistants' fetchers read whole.
PART_LIMIT = 40_000
#: A web address in a text, without the punctuation after it.
URL = re.compile(r"https?://[^\s<>\"'`)\]]+[^\s<>\"'`)\].,;:]")
#: The site's texts that have a page at their `.read` address (path pattern, its page).
READ_PAGES = [
    (re.compile(r"^/(llms|convert|study-planning)\.txt$"), r"/\1.read"),
    (re.compile(r"^/(skills|study-planning)/([a-z0-9-]+)\.md$"), r"/\1/\2.read"),
    (re.compile(r"^/skills/([a-z0-9-]+/[a-z0-9-]+)\.md$"), r"/skills/\1.read"),           # a part of a skill
    (re.compile(r"^/spec/([a-z][a-z/-]*)/parts/([A-Za-z0-9.-]+)\.md$"), r"/spec/\1/parts/\2"),
    (re.compile(r"^/spec/([a-z][a-z/-]*[a-z])\.md$"), r"/spec/\1.read"),
]


def read_href(url, base):
    """The page an assistant is led to for the site's text at `url`: its `.read` page, or `url` itself."""
    base = base.rstrip("/")
    if not url.startswith(base + "/"):
        return url
    path = url[len(base):]
    for pattern, page_path in READ_PAGES:
        if pattern.match(path):
            return base + pattern.sub(page_path, path)
    return url


def text_page(title, text, canonical, alternate=None, intro="", base=None, href=None):
    """A text (Markdown or plain) as a minimal web page for AI assistants: the text, escaped, with every web address
    in it a link, since an assistant such as ChatGPT opens only links, never an address written in a text file
    (design §7.4, *For AI assistants*). An address of one of the site's texts (`base`) is shown and linked as its page
    (read_href), or as `href(address)` says: an assistant quotes the address it reads, and the text's own address
    ChatGPT could not open (3 December 2026). No styles, no scripts, no navigation but `intro`."""
    href = href or ((lambda u: read_href(u, base)) if base else (lambda u: u))
    body = "".join(f'<a href="{markdown.esc(href(m))}">{markdown.esc(href(m))}</a>' if i % 2 else markdown.esc(m)
                   for i, m in enumerate(_split_urls(text)))
    alt = f'<link rel="alternate" type="text/plain" href="{markdown.esc(alternate)}">' if alternate else ""
    return ('<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
            f"<title>{markdown.esc(title)}</title><link rel=\"canonical\" href=\"{markdown.esc(canonical)}\">{alt}"
            f"</head>\n<body>{intro}\n<pre>{body}</pre>\n</body></html>\n")


def _split_urls(text):
    """The text cut at its web addresses: text, address, text, address, ..., text."""
    out, last = [], 0
    for m in URL.finditer(text):
        out += [text[last:m.start()], m.group(0)]
        last = m.end()
    return out + [text[last:]]


def parts(text):
    """A specification's text in parts for an assistant that cannot read it whole: [(id, title, text)]. The title
    with its status and errata ("intro"), then each numbered section and appendix; a section larger than PART_LIMIT is
    cut at its subsections, consecutive ones put together while they fit, and a subsection larger than PART_LIMIT at
    its own (`####`) subsections, in the same way. The history of changes is left out: it is in the whole file, and
    writing a claimset does not need it."""
    lines = text.split("\n")
    tops = [i for i, line in enumerate(lines) if line.startswith("## ")] + [len(lines)]
    out = [("intro", "Title, status and errata", "\n".join(lines[:tops[0]]))]
    for a, b in zip(tops, tops[1:], strict=False):
        heading = lines[a][3:].strip()
        if HISTORY.match(heading):
            continue
        if heading == "Errata":
            out[0] = ("intro", out[0][1], out[0][2] + "\n" + "\n".join(lines[a:b]))
            continue
        block = "\n".join(lines[a:b])
        if len(block.encode()) <= PART_LIMIT:
            out.append((_part_id(heading), heading, block))
            continue
        pieces = []
        for s, e in _cut(lines, a, b, "### "):
            if len("\n".join(lines[s:e]).encode()) > PART_LIMIT:      # a subsection too large itself (claimset §3.3)
                pieces += _cut(lines, s, e, "#### ")
            else:
                pieces.append((s, e))
        group = []
        for s, e in pieces:
            piece = "\n".join(lines[s:e])
            if group and len(("\n".join(p for _, p in group) + "\n" + piece).encode()) > PART_LIMIT:
                out.append(_group(heading, group))
                group = []
            group.append((lines[s].lstrip("#").strip(), piece))
        out.append(_group(heading, group))
    return out


def _cut(lines, a, b, mark):
    """The lines a to b cut before each heading that starts with `mark`: [(start, end)], the first piece the text
    before the first such heading."""
    subs = [i for i in range(a + 1, b) if lines[i].startswith(mark)]
    return [(a, subs[0] if subs else b)] + list(zip(subs, subs[1:] + [b], strict=True))


def _part_id(heading):
    m = re.match(r"(\d+(?:\.\d+)*)\.? |Appendix ([A-Z])\b", heading)
    return (m[1] or m[2]) if m else re.sub(r"[^a-z0-9]+", "-", heading.lower()).strip("-")


def _group(section, group):
    """A part made of consecutive pieces of `section`: its title names the section and the subsections it holds."""
    subs = [t for t, _ in group if t != section]
    if not subs:
        what = "introduction"
    elif len(subs) <= 3:
        what = ", ".join(subs)
    else:
        what = f"{_part_id(subs[0])} to {_part_id(subs[-1])}"
    if group[0][0] == section and subs:
        what = f"introduction, {what}"
    return _part_id(group[0][0]), f"{section}: {what}", "\n".join(p for _, p in group)


#: The parts of the Claimset specification to read first, as the lines people paste name them (skills.line).
CLAIMSET_FIRST = "sections 1 to 3, 8 and 10, and Appendix A"
#: How to read the Claimset specification's parts, to write a claimset.
CLAIMSET_ADVICE = ("Read the parts in order: 1, 2 and 3 say what a claimset holds, 8 how its text is written, 10 "
                   "what the validator checks; Appendix A is a whole example. ")


def parts_index_text(address, entry, version, part_list, base):
    """The list of a specification's parts, as text."""
    folder = f"{base}/spec/{address}/parts"
    rows = "\n".join(f"- {folder}/{pid}.md ({len(t.encode()) // 1000 + 1} KB): {title}" for pid, title, t in part_list)
    advice = CLAIMSET_ADVICE if address == "claimset" else ""
    return (f"# {entry['title']}: in parts\n\n{entry['label']} specification, version {version}, in {len(part_list)} "
            f"parts, for an AI assistant that cannot read the whole file ({base}/spec/{address}/{version}.md) at "
            f"once. {advice}The history of changes is only in the whole file.\n\n{rows}\n")


def write_read_pages(published_dir, write_file, base_url, cat=None):
    """Each current specification as a page for assistants at /spec/<address>.read: the whole text, or for one longer
    than PART_LIMIT the list of its parts, which are published under /spec/<address>/parts/ (each as text, <id>.md,
    and as a page, <id>.html; their list as index.md and index.html)."""
    cat = cat or catalogue()
    base = base_url.rstrip("/")
    out = Path(published_dir) / "spec"
    for address, entry in cat.items():
        version = entry["current"]
        text = entry["versions"][version].read_text(encoding="utf-8")
        whole = f"{base}/spec/{address}/{version}.md"
        folder = out / address / "parts"
        if len(text.encode()) <= PART_LIMIT:
            write_file(out / f"{address}.read.html", text_page(entry["title"], text, f"{base}/spec/{address}",
                                                               f"{base}/spec/{address}.md", base=base))
            continue
        part_list = parts(text)
        for old in folder.glob("*") if folder.is_dir() else []:    # a part the new version no longer has
            if old.is_file() and old.stem not in {p[0] for p in part_list} | {"index"}:
                old.unlink()
        for n, (pid, title, part) in enumerate(part_list):
            write_file(folder / f"{pid}.md", part.strip() + "\n")
            nav = [f'<a href="{base}/spec/{address}/parts/">All parts</a>']
            for word, m in (("previous", n - 1), ("next", n + 1)):
                if 0 <= m < len(part_list):
                    nav.append(f'{word}: <a href="{base}/spec/{address}/parts/{part_list[m][0]}">'
                               f"{markdown.esc(part_list[m][1])}</a>")
            intro = (f"<p>Part of the {markdown.esc(entry['label'])} specification, version {version} (the whole: "
                     f'<a href="{whole}">{whole}</a>). {" · ".join(nav)}</p>')
            write_file(folder / f"{pid}.html",
                       text_page(f"{entry['title']}: {title}", part.strip() + "\n", f"{base}/spec/{address}",
                                 f"{base}/spec/{address}/parts/{pid}.md", intro, base=base))
        index_text = parts_index_text(address, entry, version, part_list, base)
        write_file(folder / "index.md", index_text)
        index_page = text_page(f"{entry['title']}, in parts", index_text, f"{base}/spec/{address}",
                               f"{base}/spec/{address}/parts/index.md", base=base)
        write_file(folder / "index.html", index_page)
        write_file(out / f"{address}.read.html", index_page)       # its page for assistants: the list of its parts
    return cat
