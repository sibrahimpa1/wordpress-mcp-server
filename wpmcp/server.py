"""The MCP server (Model Context Protocol, JSON-RPC 2.0 over stdio).

Claude Desktop, Claude Code or any MCP client starts it as a subprocess. It
exposes tools to read the site, audit it, propose fixes and edits, and create
drafts. It has no tool to approve, apply, publish or delete: approval happens
in the review console, by a person, with their own WordPress permissions.

Every call passes the agent policy (guard.py), is written to the call log, and has planted
instructions cut out of its result before the agent sees it.

Environment:
  WP_URL, WP_USER, WP_APP_PASSWORD   the site and the MCP user's application password
  WPMCP_STORE                        where change sets are kept (default ./wpmcp-changes.json)
  WPMCP_MODE                         "propose" (default) or "read" (no proposals or drafts)
  WPMCP_REDIRECTS                    optional JSON file of old path -> new path
"""
import copy
import hashlib
import json
import os
import sys
import tempfile
import time
import traceback

from . import audit as A
from . import changes as C
from . import guard, house
from . import impact as I
from .wp import WP, WPError

PROTOCOL = "2025-06-18"
SUPPORTED = (PROTOCOL, "2025-03-26", "2024-11-05")
VERSION = "2.0.0"
MAX_LINE = 2 * 1024 * 1024

GUIDELINES = """Editorial rules for AI help:
- Never change prices, dates or product claims without a source in the article.
- Alt text describes the image, not the keyword.
- Changes go live only after an editor approves them in the review console."""


def schema(props, required=()):
    return {"type": "object", "properties": props, "required": list(required), "additionalProperties": False}


TYPES = {"string": str, "integer": int, "array": list, "object": dict, "boolean": bool}


def invalid(value, sch, at="arguments"):
    """The first thing wrong with value under this JSON schema, or None. Covers what TOOLS uses."""
    want = TYPES.get(sch.get("type"))
    if want and (not isinstance(value, want) or (want is int and isinstance(value, bool))):
        return f"{at} must be {'an' if sch['type'][0] in 'aio' else 'a'} {sch['type']}"
    if "enum" in sch and value not in sch["enum"]:
        return f"{at} must be one of {', '.join(map(str, sch['enum']))}"
    if isinstance(value, str) and len(value) > sch.get("maxLength", 200_000):
        return f"{at} is too long"
    if isinstance(value, int) and value < sch.get("minimum", value):
        return f"{at} must be at least {sch['minimum']}"
    if isinstance(value, list):
        if len(value) > sch.get("maxItems", 200):
            return f"{at} has too many entries"
        return next((w for w in (invalid(v, sch.get("items", {}), f"{at}[{n}]") for n, v in enumerate(value)) if w), None)
    if isinstance(value, dict) and "properties" in sch:
        for k in sch.get("required", []):
            if k not in value:
                return f"{at}.{k} is required"
        for k, v in value.items():
            if k not in sch["properties"]:
                return f"{at}.{k} is not a known argument"
            why = invalid(v, sch["properties"][k], f"{at}.{k}")
            if why:
                return why
    return None


ID = {"type": "integer", "minimum": 1}
SHORT = {"type": "string", "maxLength": 300}


TOOLS = [
    {"name": "site_overview", "title": "Site overview", "read": True,
     "description": "Name, URL, the MCP user's role, how many posts and pages are published, and the current mode.",
     "inputSchema": schema({})},
    {"name": "search_content", "title": "Search posts and pages", "read": True,
     "description": "Find published posts or pages by words in the title or body. Returns id, title, link and word count.",
     "inputSchema": schema({"query": SHORT, "type": {"enum": ["posts", "pages", "any"], "default": "any"}}, ["query"])},
    {"name": "get_content", "title": "Read one post or page", "read": True,
     "description": "Full raw content, title, meta description and last modified time of one post or page.",
     "inputSchema": schema({"type": {"enum": ["posts", "pages"]}, "id": ID}, ["type", "id"])},
    {"name": "audit_site", "title": "Audit content and SEO", "read": True,
     "description": "Checks every published post and page: missing alt text, broken internal links, missing or duplicate meta descriptions, "
                    "extra H1s, long or duplicate titles, old years in titles, thin content, orphan posts and menu pages hidden from search. "
                    "Each finding has an id, evidence and whether it can be fixed automatically or needs a person. Also returns a 0-100 health score.",
     "inputSchema": schema({"checks": {"type": "array", "items": {"enum": list(A.CHECKS)}}})},
    {"name": "propose_fixes", "title": "Propose fixes for audit findings", "read": False,
     "description": "Builds a change set for the given finding ids (or all fixable ones) with before/after for every edit. For posts nobody links to, it "
                    "finds pages that already mention them and proposes the link. Protected pages are never touched. Nothing is changed "
                    "on the site: a person reviews, approves and applies it in the review console. Returns the change set id.",
     "inputSchema": schema({"finding_ids": {"type": "array", "items": SHORT}, "title": SHORT}, ["title"])},
    {"name": "propose_edit", "title": "Propose an edit to a post or page", "read": False,
     "description": "Suggest a new title, content or meta description for one post or page. Creates a change set for review; nothing goes live.",
     "inputSchema": schema({"type": {"enum": ["posts", "pages"]}, "id": ID, "title": SHORT,
                            "content": {"type": "string"}, "meta_description": SHORT, "reason": {"type": "string", "maxLength": 1000}},
                           ["type", "id", "reason"])},
    {"name": "create_draft", "title": "Create a draft post", "read": False,
     "description": "Creates a new post as a draft. It cannot be published from here.",
     "inputSchema": schema({"title": SHORT, "content": {"type": "string"}}, ["title", "content"])},
    {"name": "list_change_sets", "title": "List change sets", "read": True,
     "description": "Change sets and their status: proposed, approved, applied, rejected, stale or rolled back.",
     "inputSchema": schema({"status": SHORT})},
    {"name": "get_change_set", "title": "Read a change set", "read": True,
     "description": "Every edit in a change set with before/after, each reviewer decision and note (rejected edits come back here so you can learn from them), who approved it and what was applied.",
     "inputSchema": schema({"id": SHORT}, ["id"])},
]


class RpcError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


KEEP_CALLS, KEEP_ARGS = 1000, 20_000


def summary(name, out):
    """One line about a result, for the call log."""
    if name == "site_overview":
        return f"{out['published_posts']} posts, {out['published_pages']} pages"
    if name == "search_content":
        return f"{len(out['results'])} results"
    if name == "get_content":
        return f"{A.word_count(out['content'])} words"
    if name == "audit_site":
        return f"{len(out['findings'])} findings, health {out['health']}"
    if name in ("propose_fixes", "propose_edit"):
        return f"{out['edits']} edit{'' if out['edits'] == 1 else 's'} proposed"
    if name == "create_draft":
        return "draft saved"
    if name == "list_change_sets":
        return f"{len(out['change_sets'])} change sets"
    return f"{len(out['items'])} edits, {out['status']}"


def digest(out):
    return hashlib.sha256(json.dumps(out, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


class Server:
    def __init__(self, wp, store, mode="propose", redirects=None, clock=time.time):
        self.wp, self.store, self.mode, self.redirects, self.clock = wp, store, mode, redirects or {}, clock
        self.last_audit = []
        self.session, self.client, self.exposed, self._check = None, "", set(), None

    # ---------------------------------------------------------------- policy and call log
    def run(self, name, args):
        """One tool call: policy, call log, the tool itself, then the result without planted text."""
        self._known(name, args)
        started = time.monotonic()
        with self.store.tx():
            calls = self.store.data["calls"]
            if self.session is None:
                self.session = f"S-{max([int(c['session'][2:]) for c in calls] or [0]) + 1}"
            entry = {"seq": calls[-1]["seq"] + 1 if calls else 1, "session": self.session, "client": self.client, "t": round(self.clock(), 3),
                     "tool": name, "target": args.get("id") if isinstance(args.get("id"), int) else None, "outcome": "started",
                     "args": args if len(json.dumps(args)) <= KEEP_ARGS else None}
            no = guard.decide(self.policy(), calls, entry)
            if no:
                entry.update(outcome="blocked", blocked=True, **no)
            calls.append(entry)
            del calls[:-KEEP_CALLS]
            self.store.save()
        if no:
            raise C.Blocked(no["rule"], no["why"])

        def check(facts):
            v = guard.decide(self.policy(), [c for c in self.store.data["calls"] if c["seq"] < entry["seq"]], dict(entry, facts=facts))
            if v:
                raise C.Blocked(v["rule"], v["why"], facts)

        self._check, end = check, {}
        try:
            out = self.call(name, args)
            end = {"outcome": "ok", "result": summary(name, out)}
            if isinstance(out, dict) and out.get("change_set"):
                end.update(set=out["change_set"], facts=self.store.get(out["change_set"])["facts"])
            else:
                end["digest"] = digest(out)
            out, held = self.shield(out, entry["seq"])
            if held:
                end["withheld"] = held
                self.exposed |= set(held)
            return out
        except C.Blocked as e:
            end = {"outcome": "blocked", "blocked": True, "rule": e.rule, "why": str(e), "facts": e.facts}
            raise
        except (C.Refused, WPError) as e:
            end = {"outcome": "refused", "why": str(e)[:500]}
            raise
        except Exception:
            end = {"outcome": "error"}
            raise
        finally:
            self._check = None
            with self.store.tx():
                e = next((c for c in reversed(self.store.data["calls"]) if c["seq"] == entry["seq"]), None)
                if e is not None:
                    e.update(end, ms=round((time.monotonic() - started) * 1000))
                    self.store.save()

    def policy(self):
        return self.store.data["policy"]["agent"]

    def shield(self, out, seq):
        """The result with planted instructions cut out, and the quarantine ids."""
        held = []

        def walk(v, page, field):
            if isinstance(v, dict):
                at = v if isinstance(v.get("id"), int) else v.get("target")
                if isinstance(at, dict) and isinstance(at.get("id"), int):
                    page = {"id": at.get("on") or at["id"], "type": at.get("type", "post"), "title": str(at.get("title") or at["id"])}
                return {k: walk(x, page, k) for k, x in v.items()}
            if isinstance(v, list):
                return [walk(x, page, field) for x in v]
            if isinstance(v, str) and len(v) > 12:
                page = page or {"id": 0, "type": "site", "title": "Site"}
                for text, qid in C.withhold(self.store, page, field, guard.scan(v), self.session, seq):
                    v = v.replace(text, guard.WITHHELD + qid + "]")
                    if qid not in held:
                        held.append(qid)
            return v
        out = walk(out, None, None)
        return out, held

    def replay(self, seq):
        """Run a logged call again on the site as it is now. Nothing is stored: proposals are built
        in a copy of the change-set file, and drafts are not created."""
        c = next((x for x in self.store.refresh()["calls"] if x["seq"] == seq), None)
        if c is None:
            raise C.Refused(f"no call {seq}")
        if c.get("args") is None:
            raise C.Refused("this call's arguments were too long to keep")
        if c["tool"] == "create_draft":
            raise C.Refused("a draft can't be replayed without creating it")
        with tempfile.TemporaryDirectory(prefix="proofroom-") as d:
            copy_ = C.Store(os.path.join(d, "changes.json"))
            copy_.data = copy.deepcopy(self.store.data)
            for s in copy_.data["sets"]:
                s["status"] = "closed"  # so the same proposal is not refused as a repeat
            s = Server(self.wp, copy_, "propose", self.redirects, self.clock)
            before = {k: c.get(k) for k in ("outcome", "result", "why")}
            s._check = lambda facts: None
            try:
                out = s.call(c["tool"], c["args"])
                now = {"outcome": "ok", "result": summary(c["tool"], out), "why": None}
                same = digest(out) == c["digest"] if c.get("digest") else now["result"] == before["result"]
            except (C.Refused, WPError) as e:
                now = {"outcome": "refused", "result": None, "why": str(e)[:500]}
                same = c["outcome"] == "refused" and now["why"] == before["why"]
        return {"seq": seq, "then": before, "now": now, "same": same}

    def audit(self):
        posts, pages = self.wp.list("posts"), self.wp.list("pages")
        return A.audit(posts, pages, self.wp.media(), self.redirects, live=A.open_paths(self.wp, A.unlisted(posts, pages)))

    def guidelines(self):
        return "\n".join([GUIDELINES] + ["- " + house.say(r) for r in self.store.refresh()["policy"]["house"]])

    def tools(self):
        return [t for t in TOOLS if t["read"] or self.mode == "propose"]

    # ---------------------------------------------------------------- tools
    def _known(self, name, args):
        if name not in {t["name"] for t in self.tools()}:
            if name in {t["name"] for t in TOOLS}:
                raise C.Refused(f"{name} is turned off: the server runs in {self.mode} mode")
            raise RpcError(-32602, f"Unknown tool: {name}")
        why = invalid(args, next(t for t in TOOLS if t["name"] == name)["inputSchema"])
        if why:
            raise RpcError(-32602, why)

    def call(self, name, args):
        """The tool itself. The protocol goes through run(), which adds the policy and the log."""
        self._known(name, args)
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
            f = self.audit()
            if args.get("checks"):
                f = [x for x in f if x["check"] in args["checks"]]
            self.last_audit = f
            n = len(wp.list("posts")) + len(wp.list("pages"))
            return {"health": A.score(f, n), "findings": f, "fixable": sum(1 for x in f if x["fix"] == "fix"),
                    "need_a_person": sum(1 for x in f if x["fix"] == "person")}
        if name == "propose_fixes":
            fresh = self.audit()
            self.last_audit = self.last_audit or fresh
            there = {I.key(x) for x in fresh}
            gone = {x["id"] for x in self.last_audit if I.key(x) not in there}
            cs = C.propose(self.store, wp, self.last_audit, args["title"], ids=args.get("finding_ids"), who=wp.user, check=self._check, exposed=self.exposed, gone=gone)
            fixed = {x for it in cs["items"] for x in str(it["finding"]).split(", ")}
            n = len(wp.list("posts")) + len(wp.list("pages"))
            return {"change_set": cs["id"], "edits": len(cs["items"]), "skipped": cs["skipped"], "status": cs["status"],
                    "health_now": A.score(fresh, n), "health_if_approved": A.score([x for x in self.last_audit if x["id"] not in fixed | gone], n),
                    "next": "A person reviews and approves this in the review console. Nothing has changed on the site."}
        if name == "propose_edit":
            fields = {k2: args[k1] for k1, k2 in (("title", "title"), ("content", "content"), ("meta_description", "meta._seo_description")) if k1 in args}
            cs = C.edit_proposal(self.store, wp, args["type"], args["id"], fields, args["reason"], who=wp.user, check=self._check, exposed=self.exposed)
            return {"change_set": cs["id"], "edits": len(cs["items"]), "status": cs["status"]}
        if name == "create_draft":
            what = C.active_html("", args["content"])
            if what:
                raise C.Refused(f"the draft contains {what}, which can't be saved from here")
            it = [{"target": {"id": 0}, "field": f, "before": "", "after": args[f]} for f in ("title", "content")]
            stop = next((r for r in (house.broken(self.store.refresh()["policy"]["house"], x) for x in it) if r), None)
            if stop and self._check:
                raise C.Blocked("house", "house rule " + house.say(stop))
            p = wp.create_draft("posts", args["title"], args["content"])
            with self.store.tx():
                self.store.log(wp.user, "created draft", post=p["id"])
                self.store.save()
            return {"id": p["id"], "status": p["status"], "link": p["link"], "note": "Saved as a draft. Publishing is done in WordPress by a person."}
        if name == "list_change_sets":
            return {"change_sets": [{"id": s["id"], "title": s["title"], "status": s["status"], "edits": len(s["items"]), "risk": s["risk"]}
                                    for s in self.store.refresh()["sets"] if not args.get("status") or s["status"] == args["status"]]}
        if name == "get_change_set":
            return self.store.get(args["id"])
        raise RpcError(-32602, f"Unknown tool: {name}")

    # ---------------------------------------------------------------- protocol
    def handle(self, msg):
        if not isinstance(msg, dict):
            return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}}
        if "id" not in msg:  # notification
            return None
        mid, method, params = msg["id"], msg.get("method"), msg.get("params") or {}
        if not isinstance(params, dict):
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": "params must be an object"}}
        try:
            if method == "initialize":
                self.session, self.exposed = None, set()
                info = params.get("clientInfo")
                self.client = str(info.get("name", ""))[:80] if isinstance(info, dict) else ""
                asked = params.get("protocolVersion")
                result = {"protocolVersion": asked if asked in SUPPORTED else PROTOCOL, "serverInfo": {"name": "wordpress-mcp", "title": "Proofroom for WordPress", "version": VERSION},
                          "capabilities": {"tools": {"listChanged": False}, "resources": {}, "prompts": {}},
                          "instructions": "Read and audit the WordPress site, then propose fixes. Every change waits for a person's approval in the review console. Read wpmcp://guidelines before you propose anything."}
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": [{"name": t["name"], "title": t["title"], "description": t["description"], "inputSchema": t["inputSchema"],
                                     "annotations": {"readOnlyHint": t["read"], "destructiveHint": False, "openWorldHint": False}} for t in self.tools()]}
            elif method == "tools/call":
                name, args = params.get("name"), params.get("arguments") or {}
                try:
                    out = self.run(name, args)
                    result = {"content": [{"type": "text", "text": json.dumps(out, indent=1)}], "structuredContent": out, "isError": False}
                except (C.Refused, WPError) as e:
                    result = {"content": [{"type": "text", "text": f"Refused: {e}"}], "isError": True}
            elif method == "resources/list":
                result = {"resources": [{"uri": "wpmcp://guidelines", "name": "Editorial rules", "mimeType": "text/plain"}]}
            elif method == "resources/read":
                if params.get("uri") != "wpmcp://guidelines":
                    raise RpcError(-32602, "Unknown resource")
                result = {"contents": [{"uri": "wpmcp://guidelines", "mimeType": "text/plain", "text": self.guidelines()}]}
            elif method == "prompts/list":
                result = {"prompts": [{"name": "audit-and-fix", "title": "Audit the site and propose fixes", "arguments": []}]}
            elif method == "prompts/get":
                result = {"messages": [{"role": "user", "content": {"type": "text", "text": "Audit the site, explain the top problems in plain words, then propose fixes for the ones that can be fixed safely."}}]}
            else:
                raise RpcError(-32601, f"Method not found: {method}")
            return {"jsonrpc": "2.0", "id": mid, "result": result}
        except RpcError as e:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": e.code, "message": str(e)}}
        except Exception:  # never crash the stdio loop; the details stay in the server's own log
            traceback.print_exc(file=sys.stderr)
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": "Internal error; see the server log"}}


def read_redirects():
    if not os.environ.get("WPMCP_REDIRECTS"):
        return {}
    with open(os.environ["WPMCP_REDIRECTS"], encoding="utf-8") as f:
        return json.load(f)


def from_env():
    wp = WP(os.environ["WP_URL"], os.environ["WP_USER"], os.environ["WP_APP_PASSWORD"])
    return Server(wp, C.Store(os.environ.get("WPMCP_STORE", "wpmcp-changes.json")), os.environ.get("WPMCP_MODE", "propose"), read_redirects())


def read_lines(stream, limit=MAX_LINE):
    """Lines from the client. One longer than the limit is skipped and comes back as None."""
    while True:
        line = stream.readline(limit)
        if not line:
            return
        if len(line) == limit and not line.endswith("\n"):
            while line and not line.endswith("\n"):
                line = stream.readline(limit)
            yield None
            continue
        yield line.strip()


def main():
    server = from_env()
    for line in read_lines(sys.stdin):
        if line == "":
            continue
        try:
            msg = json.loads(line if line is not None else "")
        except (ValueError, RecursionError):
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
