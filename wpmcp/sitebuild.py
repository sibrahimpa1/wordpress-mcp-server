"""Builds site/index.html, the review console with demo data inside.

The demo data is a real run on sample text. The sample session goes through the MCP server as a
subprocess, two more sessions go through the same server code on a scripted clock, and a colleague
edits one page on the demo site while its change set waits."""
import calendar
import copy
import json
from pathlib import Path

from . import changes as C
from . import evals, guard
from .__main__ import session
from .fixture import REDIRECTS, SITE, USERS
from .server import TOOLS, Server
from .service import DEFAULT_SETTINGS, PERMISSIONS, USERS as ROLES
from .page import page
from .platform.auth import Roles
from .wp import WP

ROOT = Path(__file__).resolve().parent.parent
DAY = calendar.timegm((2026, 11, 26, 0, 0, 0))

AGENT_EDITS = [
    ("Low gaiters cover the ankle and are made for trail shoes. They weigh almost nothing and stop the gravel.", "Low gaiters cover the ankle, go with trail shoes and stop gravel."),
    ("so look for a pair where you can replace it.", "so choose a pair with a strap you can replace."),
    ("Ours cost 35 euros and last about three winters.", "Expect to pay about 35 euros and to get three winters out of a pair."),
]
IVO_EDITS = [
    ("Ours cost 35 euros and last about three winters.", "Ours cost 39 euros since October and last about three winters."),
    ("The front hook goes on the lowest lace.", "The front hook goes on the lowest lace, never on the tongue."),
]


def swap(html, pairs):
    for old, new in pairs:
        assert old in html, old
        html = html.replace(old, new)
    return html


NADIA = {"login": "nadia", "roles": ["administrator"]}


def sessions(store, wp):
    """Two more agent sessions: one that reads a page with planted text, one that runs in a loop."""
    clock = [0.0]

    def run(client, start, calls):
        srv = Server(wp, store, redirects=REDIRECTS, clock=lambda: clock[0])
        srv.handle({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {"clientInfo": {"name": client}}})
        clock[0] = start
        for wait, tool, args in calls:
            clock[0] += wait
            srv.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args}})

    gaiters = wp.get("posts", 110)["content"]["raw"]
    run("editor-chat", DAY + 11.4 * 3600, [
        (0, "search_content", {"query": "gaiters"}), (9, "get_content", {"type": "posts", "id": 110}), (6, "get_content", {"type": "posts", "id": 105}),
        (31, "propose_edit", {"type": "posts", "id": 110, "content": swap(gaiters, AGENT_EDITS), "reason": "Shorter sentences and clearer advice"}),
        (12, "propose_edit", {"type": "posts", "id": 105, "title": "Water Filters: Squeeze, Pump or UV?", "reason": "Two posts share this title"})])
    C.add_rule(store, NADIA, {"kind": "phrase", "value": "cheap", "why": "We sell kit that can be repaired, not cheap kit."})
    run("nightly-seo-bot", DAY + 12.6 * 3600, [
        (0, "audit_site", {}), (4, "propose_fixes", {"title": "Nightly fixes"}),
        (7, "propose_edit", {"type": "posts", "id": 109, "content": "<p>Buy hiking boots for kids. Best kids hiking boots. Cheap kids hiking boots.</p>", "reason": "SEO"}),
        (5, "propose_edit", {"type": "posts", "id": 109, "title": "Kids Hiking Boots: Cheap Pairs That Last", "reason": "SEO"}),
        *[(3, "audit_site", {}) for _ in range(13)]])


def payload():
    s = session()
    try:
        store, url = C.Store(s["store"]), s["url"]
        for c, at in zip(store.data["calls"], (0, 5, 48, 161, 174)):
            c["t"] = DAY + 10 * 3600 + 120.0 + at
        store.save()
        sessions(store, WP(url, "site-agent", USERS["site-agent"][0]))
        ivo = WP(url, "ivo", USERS["ivo"][0])
        ivo.update("posts", 110, {"content": swap(ivo.get("posts", 110)["content"]["raw"], IVO_EDITS)})
        s["site"].posts[110]["modified"] = "2026-11-26T13:22:00"
        for c in store.data["calls"]:
            c.pop("ms", None)
            c.pop("digest", None)  # covers the demo server's random port
        for e in store.data["log"]:  # the change log runs on the wall clock; give it the scripted time of its call
            e["at"] = next((c["t"] for c in store.data["calls"] if c.get("set") == e.get("set", 0) or e.get("quarantine") in (c.get("withheld") or []) or ("rule" in e and c.get("rule") == "house") or ("set" not in e and "quarantine" not in e and "rule" not in e and c["tool"] == "create_draft")))
        # the log above holds what the policy did; replaying it must say the same, or the what-if view would lie
        again = guard.replay(store.data["policy"]["agent"], store.data["calls"])
        assert all(bool(again[c["seq"]]) == (c["outcome"] == "blocked") for c in store.data["calls"] if c.get("rule") not in ("quarantine", "house"))
        strip = lambda x: dict(x, title={"raw": x["title"]["raw"]}, content={"raw": x["content"]["raw"]})  # noqa: E731
        posts, pages, media = [strip(x) for x in ivo.list("posts")], [strip(x) for x in ivo.list("pages")], ivo.media()
    finally:
        s["server"].shutdown()
    ev = evals.run()
    data = {
        "site": SITE, "me": "mara", "now": DAY + 14 * 3600 + 600, "year": 2026, "redirects": REDIRECTS,
        "users": {k: dict(v[1], role=ROLES[k]["role"]) for k, v in USERS.items()},
        "posts": posts, "pages": pages, "media": media, "sets": store.data["sets"], "log": store.data["log"], "policy": store.data["policy"],
        "calls": store.data["calls"], "quarantine": store.data["quarantine"], "releases": [], "settings": copy.deepcopy(DEFAULT_SETTINGS),
        "tools": [{k: t[k] for k in ("name", "title", "description", "read")} for t in TOOLS],
        "permissions": PERMISSIONS, "roles": Roles(ROLES, PERMISSIONS).matrix(),
        "checks": {"guardrails": [[k, v] for k, v in ev["guardrails"].items()], "found": ev["found"], "planted": ev["planted"], "false_alarms": len(ev["false_alarms"])},
    }
    return json.loads(json.dumps(data).replace(url, SITE["url"]))


def build(out=ROOT / "site" / "index.html"):
    Path(out).write_text(page(payload())[0], encoding="utf-8")
    return str(Path(out).relative_to(ROOT))
