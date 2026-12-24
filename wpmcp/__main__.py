"""python -m wpmcp serve | demo | eval | rehearse [fault] | console <action> ... | site

serve     run the MCP server on stdio (configure with WP_URL, WP_USER, WP_APP_PASSWORD)
demo      start the fixture site, run the MCP server as a real subprocess and replay a
          recorded Claude session against it, then approve and apply as the editor
eval      score the audit and the guardrails
rehearse  release the recorded edits on the demo site with a fault: none, outage, error, noindex, plugin or edited
console   the review console for people: list, show, merge, approve, reject, apply, rollback, calls
site      rebuild the live demo page
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from . import changes as C
from .wp import WP


def console(argv):
    import argparse
    ap = argparse.ArgumentParser(prog="wpmcp console")
    ap.add_argument("action", choices=["list", "show", "merge", "approve", "reject", "apply", "rollback", "calls"])
    ap.add_argument("id", nargs="?")
    ap.add_argument("--note", default="")
    a = ap.parse_args(argv)
    store = C.Store(os.environ.get("WPMCP_STORE", "wpmcp-changes.json"))
    if a.action == "list":
        for s in store.data["sets"]:
            print(f"{s['id']}  {s['status']:<11} {len(s['items'])} edits  {s['title']}")
        return 0
    if a.action == "calls":
        for c in store.data["calls"]:
            print(f"{c['seq']:>5}  {c['session']:<5} {c['tool']:<17} {c['outcome']:<8} {c.get('result') or c.get('why') or ''}")
        return 0
    if a.id is None:
        ap.error("name a change set, for example CS-1")
    if a.action == "show":
        print(json.dumps(store.get(a.id), indent=1))
        return 0
    # people act with their own application password
    wp = WP(os.environ["WP_URL"], os.environ["WP_REVIEWER"], os.environ["WP_REVIEWER_APP_PASSWORD"])
    user = dict(wp.me(), login=os.environ["WP_REVIEWER"])
    try:
        fn = {"approve": lambda: C.approve(store, a.id, user, a.note), "reject": lambda: C.reject(store, a.id, user, a.note),
              "merge": lambda: {"status": json.dumps(C.merge_live(store, wp, a.id, user))}, "apply": lambda: C.apply(store, a.id, wp, user), "rollback": lambda: C.rollback(store, a.id, wp, user)}[a.action]
        print(fn()["status"])
        return 0
    except C.Refused as e:
        print("Refused:", e)
        return 1


class Client:
    """A minimal MCP client: start the server as a subprocess and talk JSON-RPC over stdio."""

    def __init__(self, env):
        self.p = subprocess.Popen([sys.executable, "-m", "wpmcp", "serve"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  text=True, env={**os.environ, **env}, cwd=str(Path(__file__).resolve().parent.parent))
        self.n = 0

    def request(self, method, params=None):
        self.n += 1
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params or {}}) + "\n")
        self.p.stdin.flush()
        return json.loads(self.p.stdout.readline())

    def notify(self, method):
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method}) + "\n")
        self.p.stdin.flush()

    def close(self):
        self.p.stdin.close()
        self.p.wait(timeout=10)


def session(store_path=None, quiet=False):
    """Replay the recorded Claude session (session.json) through the real server process."""
    from .fixture import REDIRECTS, USERS, serve
    url, site, srv = serve()
    tmp = tempfile.mkdtemp(prefix="proofroom-")
    store_path = store_path or os.path.join(tmp, "changes.json")
    red = os.path.join(tmp, "redirects.json")
    Path(red).write_text(json.dumps(REDIRECTS))
    c = Client({"WP_URL": url, "WP_USER": "claude-mcp", "WP_APP_PASSWORD": USERS["claude-mcp"][0], "WPMCP_STORE": store_path, "WPMCP_REDIRECTS": red})
    script = json.loads((Path(__file__).parent / "session.json").read_text())
    transcript = []
    init = c.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "replay", "version": "1"}})
    c.notify("notifications/initialized")
    tools = c.request("tools/list")["result"]["tools"]
    for step in script:
        if step["role"] in ("user", "assistant"):
            transcript.append(step)
            continue
        r = c.request("tools/call", {"name": step["tool"], "arguments": step.get("arguments", {})})["result"]
        transcript.append({"role": "tool", "tool": step["tool"], "arguments": step.get("arguments", {}), "isError": r["isError"],
                           "result": r.get("structuredContent") or r["content"][0]["text"]})
    c.close()
    return {"url": url, "site": site, "server": srv, "store": store_path, "init": init["result"], "tools": tools, "transcript": transcript}


def demo():
    from .audit import audit
    from .fixture import REDIRECTS, USERS
    s = session()
    for t in s["transcript"]:
        if t["role"] == "tool":
            res = t["result"]
            summary = res if isinstance(res, str) else ", ".join(f"{k}={v if not isinstance(v, (list, dict)) else len(v)}" for k, v in res.items())
            print(f"  [tool] {t['tool']}({json.dumps(t['arguments'])[:60]}) -> {'REFUSED ' if t['isError'] else ''}{summary[:110]}")
        else:
            print(f"{t['role']}: {t['text'][:150]}")
    store = C.Store(s["store"])
    mara = WP(s["url"], "mara", USERS["mara"][0])
    user = dict(mara.me(), login="mara")
    cs = store.data["sets"][0]["id"]
    C.approve(store, cs, user, "Checked the diffs")
    C.apply(store, cs, mara, user)
    left = audit(mara.list("posts"), mara.list("pages"), mara.media(), REDIRECTS)
    person = sum(1 for f in left if f["fix"] == "person")
    print(f"\nMara approved and applied {cs}. Findings left: {len(left)} ({person} need a person, {len(left) - person} had drafts the server rejected).")
    return 0


def main(argv):
    cmd = argv[0] if argv else "demo"
    if cmd == "serve":
        from .server import main as serve_main
        serve_main()
        return 0
    if cmd == "demo":
        return demo()
    if cmd == "rehearse":
        from .service import rehearse
        svc, store, _ = rehearse(argv[1] if len(argv) > 1 else "none")
        rel = svc.s.list("releases")[0]
        for e in rel["events"]:
            print(f"  wave {e['wave'] + 1}  {e['what']:<13} {' '.join(str(e[k]) for k in ('cs', 'n', 'page', 'why') if k in e)}")
        print(f"{rel['id']}: {rel['_status'].replace('_', ' ')}{', because ' + rel['why'] if rel['why'] else ''}")
        return 0
    if cmd == "console":
        return console(argv[1:])
    if cmd == "eval":
        from . import evals
        r = evals.run()
        print(json.dumps({k: v for k, v in r.items() if k != "findings"}, indent=1))
        return 0 if r["ok"] else 1
    if cmd == "site":
        from . import sitebuild
        print("wrote", sitebuild.build())
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
