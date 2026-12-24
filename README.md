# Proofroom

An MCP server that lets an AI agent work on a WordPress site, and a review room where people decide what goes live. The agent can read, audit and propose. It cannot approve, publish or delete.

**Demo: https://sibrahimpa1.github.io/wordpress-mcp-server/**

![Site health, what waits for a person and what the agent did](docs/screenshots/overview.png)

![An edit marked on the page, with its decision beside it](docs/screenshots/review.png)

The demo site, its people, the agent session and the drafts are sample data written for this project. The change sets, the call log and the merge conflict come from running that sample through the real server.

## What it does

- **Review on the page.** Every edit is marked on the page itself: text, links, headings, image descriptions, and the search result. Switch between the changes, before, after and side by side, at desktop or phone width. Accept, reject with a reason, or rewrite with the same checks the draft had to pass.
- **Merge when the page has moved on.** If someone edits a page while its change set waits, the live text and the proposal are merged by block and by sentence. What overlaps becomes a conflict to settle: live, proposed, both, or your own words. Merged text needs a new approval.
- **Release in waves.** Several change sets can go out together. Image descriptions go first and search visibility last, and a page always goes before the pages that will link to it. After each wave the public pages are fetched and compared with before. If one starts to show an error, loses text or drops out of search, the whole release is put back.
- **See the effect first.** Site health, internal links, clicks from the menu and pages in search, before anything is written. A rehearsal shows what happens if WordPress is down, a plugin changes a value, or a colleague edits a page.
- **Limit the agent.** Calls an hour per tool, pages per change set and per day, how much of a page one edit may change, which fields, which pages. Try new limits on past calls before saving them. Large or risky change sets need two people.
- **Say no once.** Turn an edit down and make it a house rule: never write these words, always keep them, or leave this field of this page alone. The form suggests words from the edit and says what the rule would have stopped. From then on the server refuses such a proposal and gives the agent your reason. The rules are also in the guidelines the agent can read.
- **Catch planted instructions.** Text on a page that gives orders to an assistant is cut out of what the agent receives, the page is closed to the agent until an editor clears it, and change sets from that session need two approvals.

| | |
|---|---|
| ![A conflict between the live page and the proposal](docs/screenshots/conflict.png) | ![A rehearsed release that stops and puts everything back](docs/screenshots/release.png) |
| ![A rejected edit turned into a house rule](docs/screenshots/rule.png) | ![House rules and what they stopped](docs/screenshots/rules.png) |
| ![New limits tried on past calls](docs/screenshots/limits.png) | ![A page with its problems](docs/screenshots/site.png) |

## Run it

```bash
python -m wpmcp demo             # demo site, server as a subprocess, sample session, approve and apply
python -m wpmcp rehearse error   # a release that goes wrong: outage, error, noindex, plugin or edited
python -m wpmcp eval             # the audit on planted problems, and every way around approval
python -m wpmcp site             # rebuild the demo page
pip install -r requirements.txt && python -m pytest -q
```

Python 3.9 or newer. The MCP server uses the standard library only. No API key is needed; set `WPMCP_LIVE=1` and `ANTHROPIC_API_KEY` to have a model write the drafts.

**On your site:** create a WordPress user with the Contributor role and give it an application password. Expose the meta fields your SEO plugin uses through `register_post_meta(..., 'show_in_rest' => true)`; the demo uses `_seo_description` and `_seo_noindex`. Then add the server to your MCP client:

```json
{
  "mcpServers": {
    "wordpress": {
      "command": "python3",
      "args": ["-m", "wpmcp", "serve"],
      "env": {"WP_URL": "https://your-site.example", "WP_USER": "agent-login", "WP_APP_PASSWORD": "xxxx xxxx xxxx xxxx xxxx xxxx"}
    }
  }
}
```

The service and the console, with Docker:

```bash
cp .env.example .env      # WP_URL, the reviewers' application passwords and API tokens
docker compose up --build # http://localhost:8006, on this machine only
```

Sign in with an API token. Each token belongs to one WordPress login, and that person's application password does the writing. Without the service, `python -m wpmcp console list|show|approve|reject|merge|apply|rollback CS-1` does the same review in a terminal.

## MCP tools

| Tool | Kind | What it does |
|---|---|---|
| `site_overview` | read | Site, the MCP user's role, published counts, mode |
| `search_content`, `get_content` | read | Find and read posts and pages (raw content, meta description, modified time) |
| `audit_site` | read | Finds missing alt text, internal links that answer 404, missing or duplicate meta descriptions, extra H1s, long or duplicate titles, old years in titles, thin content, orphan posts, and menu pages set to noindex. Each finding has evidence and says whether it's safe to fix or needs a person. |
| `propose_fixes` | propose | Turns findings into a change set. Code fixes links, headings and noindex. A model drafts alt text, meta descriptions and titles, and code checks every draft. |
| `propose_edit` | propose | Suggest a new title, content or meta description for one post |
| `create_draft` | propose | New post, always saved as a draft |
| `list_change_sets`, `get_change_set` | read | See what is waiting, approved, applied or rejected |

With `WPMCP_MODE=read` only the read tools are listed.

## API

| Endpoint | What it does |
|---|---|
| `GET /`, `/api/state` | The review console and its data |
| `GET /api/changesets` | Change sets with edits, decisions and read-back results  |
| `POST /api/changesets/{id}/items/{n}` | Decide, rewrite or settle a conflict |
| `POST /api/changesets/{id}/merge`, `approve`, `reject`, `reopen`, `follow_up` | Review |
| `POST /api/releases/preview`, `/api/releases`, `/api/releases/{id}/cancel` | Waves and site impact; release one or more change sets |
| `PUT /api/policy`, `POST /api/rules`, `DELETE /api/rules/{id}`, `POST /api/quarantine/{id}/release` or `remove`, `POST /api/calls/{seq}/replay` | The agent |
| `POST /api/changesets/{id}/rollback` | Queue a rollback |
| `POST /api/audit/run`, `GET /api/health-history` | The site audit and its history |
| `GET /api/jobs`, `/api/errors`, `/api/audit`, `/api/logs` | Records, for editors and admins |
| `GET /api/health`, `/api/ready` | Liveness and readiness, no token |
| `POST /api/errors/{job}/retry\|drop`, `PUT /api/settings/{key}`, `POST /api/worker/run` | Admin |

## Design choices

- **Approval is out of the model's reach.** It happens in another place, by another identity. The agent's WordPress user is a Contributor, so even a bug in this server could not publish.
- **WordPress decides who may do what.** Authors approve edits to their own posts. Changes to search visibility need an editor. Nobody approves their own proposal.
- **Code decides, the model drafts.** Drafts are checked for length, repeated keywords, unproven claims and numbers the article does not contain. A year in a review title is never bumped, because the article says when the products were tested.
- **Jobs that can die halfway.** One job per edit, with a lease and a key, so a crash or a second click writes nothing twice. A rollback leaves text that a person has edited since.
- **One set of rules, two languages.** `web/rules.js` repeats the Python rules so the console can preview without a round trip. `tests/test_parity.py` gives both the same input and expects the same answer.

Where things are: `wpmcp/server.py` (MCP), `wp.py` (REST client), `audit.py`, `changes.py` (change sets and approval), `merge.py`, `guard.py` (limits, call log, planted text), `house.py` (house rules), `impact.py`, `release.py`, `service.py` and `platform/` (jobs, roles, audit log), `api.py`, `web/` (console), `fixture.py` (the demo site, a small copy of the WordPress REST API).

## Limits

- Tested against the demo site's copy of the WordPress REST API, not against a live WordPress. Meta fields need `register_post_meta` as described above, and page builders that keep content outside `post_content` are not covered.
- Planted text is found by patterns. New wording can get through, which is why approval does not depend on it.
- House rules match words, not meaning. "Cheap" does not stop "low-cost". They bind the agent; people can still write what they like.
- A link counts as broken when the site answers 404 or 410. At most 200 linked addresses outside posts and pages are checked per audit.
- The page check reads HTML. It does not notice a broken layout.
- Change sets live in one JSON file with a lock, and jobs in SQLite: one service on one machine.
- The console shows a placeholder for images; the pictures in the demo are drawings.

## License

MIT, see [LICENSE](LICENSE). The console uses the DM Sans font ([OFL](web/fonts/dm-sans-LICENSE.txt)) and Lucide icons (ISC).
