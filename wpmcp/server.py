"""The MCP server (Model Context Protocol, JSON-RPC 2.0 over stdio).

Claude Desktop, Claude Code or any MCP client starts it as a subprocess. It
exposes tools to read the site, audit it, propose fixes and edits, and create
drafts. It has no tool to approve, apply, publish or delete: approval happens
in the review console, by a person, with their own WordPress permissions.

Environment:
  WP_URL, WP_USER, WP_APP_PASSWORD   the site and the MCP user's application password
  WPMCP_STORE                        where change sets are kept (default ./wpmcp-changes.json)
  WPMCP_MODE                         "propose" (default) or "read" (no proposals or drafts)
  WPMCP_REDIRECTS                    optional JSON file of old path -> new path
"""
import json
import os
import sys
import traceback

from . import audit as A
from . import changes as C
from .wp import WP, WPError

PROTOCOL = "2025-06-18"
VERSION = "1.0.0"

GUIDELINES = """Kestrel editorial rules for AI help:
- Never change prices, dates or product claims without a source in the article.
- Alt text describes the image, not the keyword.
- Changes go live only after an editor approves them in the review console."""


def schema(props, required=()):
    return {"type": "object", "properties": props, "required": list(required), "additionalProperties": False}


TOOLS = [
    {"name": "site_overview", "title": "Site overview", "read": True,
     "description": "Name, URL, the MCP user's role, how many posts and pages are published, and the current mode.",
     "inputSchema": schema({})},
    {"name": "search_content", "title": "Search posts and pages", "read": True,
     "description": "Find published posts or pages by words in the title or body. Returns id, title, link and word count.",
     "inputSchema": schema({"query": {"type": "string"}, "type": {"enum": ["posts", "pages", "any"], "default": "any"}}, ["query"])},
    {"name": "get_content", "title": "Read one post or page", "read": True,
     "description": "Full raw content, title, meta description and last modified time of one post or page.",
     "inputSchema": schema({"type": {"enum": ["posts", "pages"]}, "id": {"type": "integer"}}, ["type", "id"])},
    {"name": "audit_site", "title": "Audit content and SEO", "read": True,
     "description": "Checks every published post and page: missing alt text, broken internal links, missing or duplicate meta descriptions, "
                    "extra H1s, long or duplicate titles, old years in titles, thin content, orphan posts and menu pages hidden from search. "
                    "Each finding has an id, evidence and whether it can be fixed automatically or needs a person. Also returns a 0-100 health score.",
     "inputSchema": schema({"checks": {"type": "array", "items": {"enum": list(A.CHECKS)}}})},
    {"name": "propose_fixes", "title": "Propose fixes for audit findings", "read": False,
     "description": "Builds a change set for the given finding ids (or all fixable ones) with before/after for every edit. For posts nobody links to, it "
                    "finds pages that already mention them and proposes the link. Protected pages are never touched. Nothing is changed "
                    "on the site: a person reviews, approves and applies it in the review console. Returns the change set id.",
     "inputSchema": schema({"finding_ids": {"type": "array", "items": {"type": "string"}}, "title": {"type": "string"}}, ["title"])},
    {"name": "propose_edit", "title": "Propose an edit to a post or page", "read": False,
     "description": "Suggest a new title, content or meta description for one post or page. Creates a change set for review; nothing goes live.",
     "inputSchema": schema({"type": {"enum": ["posts", "pages"]}, "id": {"type": "integer"}, "title": {"type": "string"},
                            "content": {"type": "string"}, "meta_description": {"type": "string"}, "reason": {"type": "string"}},
                           ["type", "id", "reason"])},
    {"name": "create_draft", "title": "Create a draft post", "read": False,
     "description": "Creates a new post as a draft. It cannot be published from here.",
     "inputSchema": schema({"title": {"type": "string"}, "content": {"type": "string"}}, ["title", "content"])},
    {"name": "list_change_sets", "title": "List change sets", "read": True,
     "description": "Change sets and their status: proposed, approved, applied, rejected, stale or rolled back.",
     "inputSchema": schema({"status": {"type": "string"}})},
    {"name": "get_change_set", "title": "Read a change set", "read": True,
     "description": "Every edit in a change set with before/after, each reviewer decision and note (rejected edits come back here so you can learn from them), who approved it and what was applied.",
     "inputSchema": schema({"id": {"type": "string"}}, ["id"])},
]


class RpcError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class Server:
    def __init__(self, wp, store, mode="propose", redirects=None):
        self.wp, self.store, self.mode, self.redirects = wp, store, mode, redirects or {}
        self.last_audit = []

    def tools(self):
        return [t for t in TOOLS if t["read"] or self.mode == "propose"]

    # ---------------------------------------------------------------- tools
    def call(self, name, args):
        if name not in {t["name"] for t in self.tools()}:
            if name in {t["name"] for t in TOOLS}:
                raise C.Refused(f"{name} is turned off: the server runs in {self.mode} mode")
            raise RpcError(-32602, f"Unknown tool: {name}")
        wp = self.wp
        if name == "site_overview":
            me = wp.me()
            return {"site": wp.base.rsplit("/wp-json", 1)[0], "user": me["name"], "roles": me["roles"], "mode": self.mode,
                    "published_posts": len(wp.list("posts")), "published_pages": len(wp.list("pages")),
                    "can_publish": bool(me["capabilities"].get("publish_posts")),
                    "note": "Edits go live only after a person approves them in the review console."}
        if name == "search_content":
            kinds = ["posts", "pages"] if args.get("type", "any") == "any" else [args["type"]]
            out = []
            for k in kinds:
                for p in wp.list(k, search=args["query"]):
                    out.append({"type": p["type"], "id": p["id"], "title": p["title"]["raw"], "link": p["link"], "words": A.word_count(p["content"]["raw"])})
            return {"results": out}
        if name == "get_content":
            p = wp.get(args["type"], args["id"])
            return {"type": p["type"], "id": p["id"], "title": p["title"]["raw"], "status": p["status"], "link": p["link"],
                    "modified": p["modified"], "meta_description": p["meta"].get("_seo_description", ""), "content": p["content"]["raw"]}
        if name == "audit_site":
            f = A.audit(wp.list("posts"), wp.list("pages"), wp.media(), self.redirects)
            if args.get("checks"):
                f = [x for x in f if x["check"] in args["checks"]]
            self.last_audit = f
            n = len(wp.list("posts")) + len(wp.list("pages"))
            return {"health": A.score(f, n), "findings": f, "fixable": sum(1 for x in f if x["fix"] == "fix"),
                    "need_a_person": sum(1 for x in f if x["fix"] == "person")}
        if name == "propose_fixes":
            if not self.last_audit:
                self.call("audit_site", {})
            cs = C.propose(self.store, wp, self.last_audit, args["title"], ids=args.get("finding_ids"))
            fixed = {x for it in cs["items"] for x in str(it["finding"]).split(", ")}
            n = len(wp.list("posts")) + len(wp.list("pages"))
            return {"change_set": cs["id"], "edits": len(cs["items"]), "skipped": cs["skipped"], "status": cs["status"],
                    "health_now": A.score(self.last_audit, n), "health_if_approved": A.score([x for x in self.last_audit if x["id"] not in fixed], n),
                    "next": "A person reviews and approves this in the review console. Nothing has changed on the site."}
        if name == "propose_edit":
            fields = {k2: args[k1] for k1, k2 in (("title", "title"), ("content", "content"), ("meta_description", "meta._seo_description")) if k1 in args}
            cs = C.edit_proposal(self.store, wp, args["type"], args["id"], fields, args["reason"])
            return {"change_set": cs["id"], "edits": len(cs["items"]), "status": cs["status"]}
        if name == "create_draft":
            p = wp.create_draft("posts", args["title"], args["content"])
            self.store.log("claude-mcp", "created draft", post=p["id"])
            self.store.save()
            return {"id": p["id"], "status": p["status"], "link": p["link"], "note": "Saved as a draft. Publishing is done in WordPress by a person."}
        if name == "list_change_sets":
            return {"change_sets": [{"id": s["id"], "title": s["title"], "status": s["status"], "edits": len(s["items"]), "risk": s["risk"]}
                                    for s in self.store.data["sets"] if not args.get("status") or s["status"] == args["status"]]}
        if name == "get_change_set":
            return self.store.get(args["id"])
        raise RpcError(-32602, f"Unknown tool: {name}")

    # ---------------------------------------------------------------- protocol
    def handle(self, msg):
        if "id" not in msg:  # notification
            return None
        mid, method, params = msg["id"], msg.get("method"), msg.get("params") or {}
        try:
            if method == "initialize":
                result = {"protocolVersion": PROTOCOL, "serverInfo": {"name": "wordpress-mcp", "title": "WordPress (safe edits)", "version": VERSION},
                          "capabilities": {"tools": {"listChanged": False}, "resources": {}, "prompts": {}},
                          "instructions": "Read and audit the WordPress site, then propose fixes. Every change waits for a person's approval in the review console."}
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": [{"name": t["name"], "title": t["title"], "description": t["description"], "inputSchema": t["inputSchema"],
                                     "annotations": {"readOnlyHint": t["read"], "destructiveHint": False, "openWorldHint": False}} for t in self.tools()]}
            elif method == "tools/call":
                name, args = params.get("name"), params.get("arguments") or {}
                try:
                    out = self.call(name, args)
                    result = {"content": [{"type": "text", "text": json.dumps(out, indent=1)}], "structuredContent": out, "isError": False}
                except (C.Refused, WPError) as e:
                    result = {"content": [{"type": "text", "text": f"Refused: {e}"}], "isError": True}
            elif method == "resources/list":
                result = {"resources": [{"uri": "wpmcp://guidelines", "name": "Editorial rules", "mimeType": "text/plain"}]}
            elif method == "resources/read":
                if params.get("uri") != "wpmcp://guidelines":
                    raise RpcError(-32602, "Unknown resource")
                result = {"contents": [{"uri": "wpmcp://guidelines", "mimeType": "text/plain", "text": GUIDELINES}]}
            elif method == "prompts/list":
                result = {"prompts": [{"name": "audit-and-fix", "title": "Audit the site and propose fixes", "arguments": []}]}
            elif method == "prompts/get":
                result = {"messages": [{"role": "user", "content": {"type": "text", "text": "Audit the site, explain the top problems in plain words, then propose fixes for the ones that can be fixed safely."}}]}
            else:
                raise RpcError(-32601, f"Method not found: {method}")
            return {"jsonrpc": "2.0", "id": mid, "result": result}
        except RpcError as e:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": e.code, "message": str(e)}}
        except Exception as e:  # never crash the stdio loop
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": f"{type(e).__name__}: {e}"}}


def from_env():
    redirects = {}
    if os.environ.get("WPMCP_REDIRECTS"):
        redirects = json.loads(open(os.environ["WPMCP_REDIRECTS"]).read())
    wp = WP(os.environ["WP_URL"], os.environ["WP_USER"], os.environ["WP_APP_PASSWORD"])
    return Server(wp, C.Store(os.environ.get("WPMCP_STORE", "wpmcp-changes.json")), os.environ.get("WPMCP_MODE", "propose"), redirects)


def main():
    server = from_env()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            out = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        else:
            out = server.handle(msg)
        if out is not None:
            sys.stdout.write(json.dumps(out) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc(file=sys.stderr)
        sys.exit(1)
