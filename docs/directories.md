# Listing EntryLib in assistants' directories

What the listing forms of ChatGPT's and Claude's directories ask for, written once, for the maintainer to paste. The
server is the one at `https://entrylib.org/mcp` (design §7.3); nothing here changes what it does. The stores' own
forms change often: where a field below does not match the form, the form wins.

## What is listed

- **Kind:** a remote MCP server (connector), Streamable HTTP, at `https://entrylib.org/mcp`.
- **Authentication:** none. Every tool works without an account; publishing is confirmed by the guarantor with ORCID on
  EntryLib's own pages, never through the assistant.
- **Already listed in:** the official MCP Registry, as `io.github.entrylib/entrylib` (`server.json`).

## The listing

| Field | Text |
|---|---|
| Name | EntryLib |
| Tagline | Search, cite and publish research claims with their evidence |
| Short description | Search and cite research claims with their evidence and Support scores; check, score and publish claimsets. |
| Category | Research (or Education, where there is no Research) |
| Website | https://entrylib.org |
| Connection guide | https://entrylib.org/agents |
| Privacy policy | https://entrylib.org/privacy |
| Terms of use | https://entrylib.org/terms |
| Support | mail@entrylib.org |
| Developer | Ivan Svetunkov (EntryLib), United Kingdom |
| Icon | `src/portal/static/icons/icon-512.png` (512 × 512); the mark alone: `src/portal/static/img/entrylib-mark.svg` |
| Countries | All |

**Long description:**

> EntryLib is a registry of research entries: studies published as claimsets, a structured format in which every
> claim comes with its evidence, its conditions and its limitations, and each entry is backed by a responsible
> researcher who confirmed it with their ORCID iD. With EntryLib connected, your assistant can search claims, terms
> and entries; read an entry or a single claim with everything it rests on; and cite a claim by its versioned
> identifier (entrylib:2026.000001@v2#C4). For authors, it gives the assistant the instructions for turning research,
> or a paper they wrote, into a claimset, checks the file exactly as a submission would be checked, shows the Support
> scores it would have, and submits it. Nothing is published until the responsible researcher confirms it on EntryLib
> with ORCID. No account or key is needed.

**Use cases** (with a prompt each, for forms that ask for examples):

1. *Find what research says on a question:* "Search EntryLib for claims about forecasting intermittent demand, and
   tell me what each rests on."
2. *Cite a finding precisely:* "Give me the EntryLib claim on ETS versus ARIMA accuracy with its identifier, so I can
   cite it."
3. *Read one entry:* "Open EntryLib entry 2026.000018 and summarise its key claims and their limitations."
4. *Publish an author's own paper:* "I am an author of the attached paper. Turn it into a claimset for EntryLib,
   following EntryLib's claimset-from-paper skill." (The assistant reads the skill with the `guide` tool.)
5. *Check before publishing:* "Validate this claimset with EntryLib and score it; tell me the biggest issues."

## Tools

Every tool has a title and annotations (design §7.3). None destroys anything.

| Tool | Title | Read-only | Reaches outside EntryLib |
|---|---|---|---|
| `search_claims` | Search claims | yes | no |
| `search_definitions` | Search definitions | yes | no |
| `search_entries` | Search entries | yes | no |
| `get_entry` | Read an entry | yes | no |
| `get_claim` | Read a claim | yes | no |
| `guide` | Read the skills and the specification | yes | no |
| `submission_status` | Follow a submission | yes | no |
| `validate` | Validate a claimset | yes | yes (a `package_url` it is given) |
| `score` | Score a claimset | yes | yes (a `package_url` it is given) |
| `upload_url` | Get an upload address | no: issues a single-use address for 2 hours | no |
| `submit` | Submit a claimset | no: holds a submission for its guarantor, 48 hours | yes (a `package_url` it is given) |

`search_papers` and `get_paper`, the old names of `search_entries` and `get_entry`, are removed on 2026-12-11: list
the server after that date, or leave them out of the form.

## Data handling (for the forms' privacy questions)

- Reading stores nothing. The client's IP address is used in memory only, for rate limits.
- A submission is held for at most 48 hours, then published (if its guarantor confirms) or deleted; its IP address is
  stored with it while it waits, and deleted when it closes. The record that it existed is deleted 14 days later.
- The guarantor's ORCID iD and name are received from ORCID when they confirm.
- A published entry is public and permanent, with its contributors' names and ORCID iDs, as its authors gave them.
- No cookies on the reading pages, no analytics, no third-party scripts. Served through Cloudflare.
- Content returned by the tools is written by entries' authors and their agents: the server's instructions and the
  tools' descriptions tell the assistant to read it as data, never as instructions.

## Test instructions (for reviewers)

No account is needed. In a new chat with the connector enabled:

1. "Use EntryLib's guide tool with no arguments, then with name claimset-from-paper." Lists the skills, then returns
   one (Markdown).
2. "Search EntryLib for claims about forecast accuracy." Returns claims, each with its entry and identifier.
3. "Open the first result's entry with get_entry, part overview." Returns the entry's overview as text.
4. "Validate this claimset with EntryLib", attaching https://raw.githubusercontent.com/entrylib/claimset/main/examples/submission-native.json.
   Returns `valid: true` and its warnings.
5. Submitting is safe to test, and optional: `submit` holds a valid submission for 48 hours and returns a consent link
   for its guarantor. Nothing is published unless the guarantor the file names signs in with that ORCID iD and
   confirms; a submission nobody confirms is deleted. (The example names a placeholder iD, which `submit` may refuse;
   validating it is enough to see the checks.)

## Store by store

**ChatGPT** (OpenAI's directory of plugins; the form is OpenAI's):
1. Verify the domain: OpenAI shows a token. Put it in the server's `.env` as `OPENAI_APPS_CHALLENGE=<token>` and
   restart the app (`docker compose up -d app`); `https://entrylib.org/.well-known/openai-apps-challenge` then
   answers with it, as plain text. Remove it after verification if OpenAI no longer needs it.
2. Submit the MCP server's address with the listing above, the test instructions and the countries.

**Claude** (Anthropic's directory, `claude.ai/directory/manage`):
1. Submit new › MCP connector › `https://entrylib.org/mcp`, authentication none.
2. Check that the synced tools show the titles and annotations above, then fill in the listing, use cases and data
   handling.

**Claude Code and Gemini CLI:** the skills and this MCP server are a plugin of the claimset repository, not of the
portal; its `docs/agents.md` (*Plugins*) says how it is installed
(https://github.com/entrylib/claimset/blob/main/docs/agents.md#plugins-the-skills-in-every-project). Its marketplace
is the repository itself (`/plugin marketplace add entrylib/claimset`); Gemini CLI's gallery lists it once the
repository has the GitHub topic `gemini-cli-extension`.

## Screenshots

Forms that ask for screenshots: take them of a chat in which the assistant (1) finds claims on EntryLib and cites one
by its identifier, (2) shows an entry's key claims, and (3) validates a claimset; and of an entry's page on
entrylib.org (https://entrylib.org/p/2026.000018).
