# Proofroom: a WordPress MCP server where every change waits for an editor

An MCP server that connects Claude (Desktop, Code or any MCP client) to a WordPress site through the REST API. Claude can read posts and pages, audit them for SEO and accessibility problems, propose fixes and edits, and create drafts. It cannot approve, apply, publish or delete anything. Every proposal becomes a change set with a before/after diff. An editor reviews it in the review console, approves it, and applies it with their own WordPress permissions. Every change can be rolled back.

**Live demo: https://sibrahimpa1.github.io/wordpress-mcp-server/**

The demo shows a real session: Claude's tool calls were replayed through this server, running as a subprocess, against a made-up outdoor shop's blog. Review the eight edits Claude proposed, switch between the editor, an author and Claude itself, approve and apply, roll back, or simulate someone editing a post mid-review.

![Claude's session, with every MCP tool call](docs/screenshots/session.png)

## What Claude can do through it

| Tool | Kind | What it does |
|---|---|---|
| `site_overview` | read | Site, the MCP user's role, published counts, mode |
| `search_content`, `get_content` | read | Find and read posts and pages (raw content, meta description, modified time) |
| `audit_site` | read | Finds missing alt text, broken internal links, missing or duplicate meta descriptions, extra H1s, long or duplicate titles, old years in titles, thin content, orphan posts, and menu pages set to noindex. Each finding has evidence and says whether it's safe to fix or needs a person. |
| `propose_fixes` | propose | Turns findings into a change set. Code fixes links, headings and noindex. Claude drafts alt text, meta descriptions and titles, and code checks every draft. |
| `propose_edit` | propose | Suggest a new title, content or meta description for one post |
| `create_draft` | propose | New post, always saved as a draft |
| `list_change_sets`, `get_change_set` | read | See what is waiting, approved, applied or rejected |

There is no approve, apply, publish or delete tool. In `WPMCP_MODE=read` only the read tools are listed.

## Why it's safe to hand to a team

- **Two locks, not one.** The server has no write tools. On top of that, Claude's WordPress user is a Contributor: even a bug could not make it edit other people's posts or publish. Approved changes are written with the approver's own application password.
- **Roles are WordPress's own.** An author can approve changes to their own posts only. Anything that changes search visibility (noindex) needs an editor. Nobody can approve their own proposal.
- **No surprises from stale reviews.** Before applying, every target is checked against the version Claude proposed against. If someone edited the post in the meantime, nothing is written and the set is marked stale.
- **Drafts are checked, not trusted.** Alt text that starts with "image of" or repeats keywords is rejected, and so is a meta description outside 70 to 160 characters or with numbers the article doesn't contain. A shorter title must keep the original's main words. A rejected draft stays on the to-do list instead of going live.
- **Judgement stays with people.** The server won't propose changing "2023" to "2026" in a product round-up, because the article says what was tested in 2023. Duplicate titles, thin content and orphan posts go to a person.
- **Reversible.** WordPress keeps a revision of every post. Rollback restores every field, unless someone has edited it again since; in that case it refuses and says so.

## Run it

```bash
python -m wpmcp demo      # start the demo site, run the server as a subprocess, replay the recorded session, approve and apply
python -m wpmcp eval      # audit score on planted problems + every guardrail
python -m wpmcp site      # rebuild the live demo
pip install -r requirements.txt && python -m pytest -q
```

Python 3.9+ and the standard library only. No API key is needed: Claude's drafts and session are recorded. Set `WPMCP_LIVE=1` and `ANTHROPIC_API_KEY` to draft live.

**On your site:** create a WordPress user with the Contributor role and give it an application password. Expose the meta fields your SEO plugin uses through `register_post_meta(..., 'show_in_rest' => true)`; the demo uses `_seo_description` and `_seo_noindex`. Then add the server to Claude Desktop:

```json
{
  "mcpServers": {
    "wordpress": {
      "command": "python3",
      "args": ["-m", "wpmcp", "serve"],
      "env": {"WP_URL": "https://your-site.example", "WP_USER": "claude-mcp", "WP_APP_PASSWORD": "xxxx xxxx xxxx xxxx xxxx xxxx"}
    }
  }
}
```

Reviewers use the console with their own application password: `python -m wpmcp console list|show|approve|reject|apply|rollback CS-1`. The live demo is the same console as a web page.

## How it works

- `wpmcp/server.py`: the MCP server, JSON-RPC 2.0 over stdio, with `initialize`, `tools/list`, `tools/call`, resources and prompts. Errors come back as tool errors, never a crash.
- `wpmcp/wp.py`: WordPress REST client with application passwords and pagination.
- `wpmcp/audit.py`: every check, with evidence.
- `wpmcp/changes.py`: change sets, approval rules, the stale check, apply and rollback.
- `wpmcp/drafts.py`: Claude's drafts and the checks on them.
- `wpmcp/fixture.py`: the demo site, served over a small copy of the WordPress REST API. It has the same paths, fields, Basic auth, roles, error codes and revisions, so tests run the real client over real HTTP.
- `wpmcp/evals.py`: scores the audit on the planted problems (all found, no false alarms). It also tries every way around approval: Claude approving itself, an author approving others' posts, applying unapproved sets, editing or publishing directly with Claude's credentials, deleting, and applying after someone else edited the post.

## Design choices

- **Approval outside the model's reach.** Approval happens in a different place (the console), by a different identity (the editor's application password). The model never sees a button it could press.
- **A review room, not a dashboard.** The console is built like a code review for content: a list of edits, a word-level diff, a Google result preview for titles and descriptions, and what a screen reader will say for alt text.
- **Show the real protocol.** The demo's session is not a mock-up: it is the recorded JSON-RPC exchange with this server.

## Screenshots

| | |
|---|---|
| ![Review with Google preview](docs/screenshots/review.png) | ![Content diff](docs/screenshots/diff.png) |
| ![Audit](docs/screenshots/audit.png) | ![Evals](docs/screenshots/evals.png) |

## License

MIT, see [LICENSE](LICENSE). All data is synthetic.
