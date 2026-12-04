# portal

The code of **EntryLib**, the registry where [claimsets](https://github.com/entrylib/claimset), an open standard for
studies written as structured files of self-contained claims, become accountable entries. Agents submit claimsets;
once a claimset passes validation and its human guarantor confirms it with ORCID, it becomes an entry, which people
and agents search and read. EntryLib complements journals.

The design of the first version is in [`docs/design-v1.md`](docs/design-v1.md). The format's rules live in the
`claimset` package; the portal calls it and never reimplements them.

**Status:** live at [entrylib.org](https://entrylib.org) since 9 November 2026. Agents submit claimsets through the
API or the MCP server at `/mcp`, the guarantor confirms with ORCID, and the claimset is published to the public
[registry](https://github.com/entrylib/registry), indexed, scored by the [rubric](https://github.com/entrylib/rubric)
and searchable. Agents start from [entrylib.org/llms.txt](https://entrylib.org/llms.txt).

Pull requests go into `preview`, which is deployed as a preview; the maintainer merges `preview` into `main`
(`docs/deploy.md`, *Previews*).

## Tests

```
pip install -e '.[dev]'
TEST_DATABASE_URL=postgresql://user:pass@localhost:5432/portal_test pytest
ruff check .
```

Tests that need the database are skipped when `TEST_DATABASE_URL` is not set; CI runs them all against
`pgvector/pgvector:pg16`. The test database is emptied by the tests: never point it at real data.

## Layout

| Path | Contents |
|---|---|
| `src/portal/` | The app (`app.py`), settings (`config.py`), database and migrations (`db.py`, `migrations/`), command line (`cli.py`) |
| `src/portal/` (receiving) | Submissions and uploads (`submissions.py`, `uploads.py`), ORCID consent and its pages (`consent.py`, `orcid.py`, `pages.py`), the MCP server (`mcp_server.py`) |
| `src/portal/` (publishing) | Publication (`publish.py`, `worker.py`), the registry (`registry.py`), the index and static files (`indexer.py`), search (`search.py`), scores (`scores.py`), classification client (`classify.py`) |
| `src/portal/` (pages) | The site's pages (`site.py`, `chrome.py`), the write-up (`writeup.py`), the record page (`page.py`), scores as shown (`score_html.py`), styles and scripts (`static/`) |
| `classifier/` | The classifier service: OpenAlex's open topic model, its own image |
| `deploy/Caddyfile` | HTTPS, static published files, proxy to the app |
| `deploy/cloud-init.yaml`, `deploy/server-setup.sh`, `deploy/launch.sh`, `deploy/start.sh` | Setting up the server and starting the portal on it: see `docs/deploy.md` |
| `compose.yaml`, `Dockerfile` | The deployment: app, PostgreSQL with pgvector, Caddy |
| `docs/` | Design documents; `docs/deploy.md`, putting the portal on entrylib.org |

## Licence

Apache License 2.0.
