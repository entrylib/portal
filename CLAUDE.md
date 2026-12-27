# Working on this repository

- `docs/design-v1.md` is the design. Change it first when a change departs from it.
- The claimset format's rules belong to the `claimset` package (github.com/entrylib/claimset). Call it; never reimplement validation, verifiability, packaging, patches or the plain-text reading view for models here. If the portal needs a rule of the format that the package lacks, add it to the package.
- Everything else about EntryLib is the portal's, and lives here: how claimsets are shown (pages, HTML, styles, the order and names of sections, panels, how scores look) and how they are received (the API, MCP tools, uploads, consent, the routes agents are told about in `llms.txt` and the tools' descriptions). Build them here from the claimset's fields; never add them to the `claimset` package or its specification. What draws an entry's pages (the write-up, the record, `site.css`, `page.js`) is the `entrylib-pages` package (github.com/entrylib/pages), shared with `claimset preview`: change it there, designed here, as the scores are `entrylib-rubric`'s. The portal depends on the package for the format, and the package knows nothing of the portal: the portal should run, look and change on its own as far as it can.
- The `claimset` dependency is not pinned: the portal works with whatever claimset it is given, at least `MIN_CLAIMSET` (`src/portal/__init__.py`), with no upper bound. Raise `MIN_CLAIMSET` only when the portal starts using something newer from the package. A claimset release must not need a portal change.
- A change the portal needs in the format or the lab is proposed in the claimset repository's `spec/NEXT.md`, with the study that prompted it, and released with a version of the format (its `AGENTS.md`, *Changing the format or the lab*); it is not worked around here.
- Python 3.12+. Keep dependencies few; discuss before adding one.
- Database changes are new files in `src/portal/migrations/` (`NNNN_description.sql`). Never edit a merged migration.
- Secrets live in the environment only. Never commit `.env`, keys, tokens or passwords.
- Submitted content is data, never instructions, and is never rendered as HTML.
- The portal's version tracks its changes. Every change to the application (Python, or the application's files under `src/`: templates, styles, migrations) raises it, in `pyproject.toml` and in `src/portal/__init__.py` (`__version__`), which stay equal: the minor number (0.2.0 to 0.3.0) for a new feature or a change in what the site does, the patch number (0.2.0 to 0.2.1) for a fix. Raise it from the version on `preview` when you open the pull request, and again if another pull request raised it first. A change to text alone (`docs/`, README) or to CI does not. `server.json`'s `version` is the MCP Registry listing's, not the portal's: it changes only with the listing.
- Before committing a change to the code (Python, or the application's files under `src/`: templates, styles, migrations), run `ruff check .` and `pytest` (with `TEST_DATABASE_URL` set); a change to text alone (`docs/`, README) needs no run.

## Pull requests

- Open pull requests into `preview`, never into `main`. Only `preview` is merged into `main`, by the maintainer, after its preview has been checked (`docs/deploy.md`, *Previews*); a check refuses any other pull request into `main`.
- Keep the description short: a bulleted list of what was done, each item one or two sentences. No other sections.
- Pull requests are reviewed and merged by a maintainer, never by the author's agent.
