"""Builds site/index.html: the review console, with a real recorded session.

It runs the MCP server as a subprocess against the fixture site, replays the
recorded Claude session through it, and embeds the transcript, the tool list,
the audit and the change set it produced."""
import base64
import hashlib
import json
import re
from pathlib import Path

from . import changes as C
from . import evals
from .__main__ import session
from .audit import CHECKS
from .fixture import MEDIA, POSTS, SITE, USERS

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"


def scrub(obj, url):
    s = json.dumps(obj).replace(url, SITE["url"])
    return json.loads(re.sub(r'"(F-\d{3})"', r'"\1"', s))


def payload():
    s = session()
    store = C.Store(s["store"])
    url = s["url"]
    s["server"].shutdown()
    ev = evals.run()
    ev.pop("findings")
    audit_result = next(t["result"] for t in s["transcript"] if t.get("tool") == "audit_site")
    users = {k: {"name": v[1]["name"], "roles": v[1]["roles"], "capabilities": v[1]["capabilities"], "id": v[1]["id"]} for k, v in USERS.items()}
    return scrub({
        "site": SITE, "users": users, "posts": POSTS, "media": MEDIA, "checks": CHECKS,
        "init": s["init"], "tools": s["tools"], "transcript": s["transcript"],
        "findings": audit_result["findings"], "sets": store.data["sets"], "log": store.data["log"], "evals": ev,
        "policy": store.data["policy"], "svc": svc_payload(),
    }, url)


def svc_payload():
    """The service run after the recorded session: the scheduled apply, retries, verify and revert,
    the nightly audits, jobs and the audit chain. Fixed demo clock, so every build is the same."""
    import time as _t

    from .platform.logs import RECENT
    from .service import USERS as SU, demo_run
    RECENT.clear()
    svc, store = demo_run()
    when = lambda t: _t.strftime("%a %H:%M", _t.gmtime(t)) if t else None  # noqa: E731
    cs = store.data["sets"][0]
    jobs = svc.jobs.list(limit=1000)
    failed = {r["job"]: r["error"] for r in RECENT if r.get("msg") == "job failed"}
    write = {j["payload"]["n"]: j for j in jobs if j["kind"] == "edit.write"}
    items = [{"n": it["n"], "field": it["field"], "title": it["target"]["title"], "type": it["target"]["type"], "decision": it.get("decision"),
              "edited": bool(it.get("edited_by")), "note": it.get("note", ""), "after": it["after"], "applied": it["n"] in cs["applied"],
              "verify": cs["verify"].get(str(it["n"])), "attempts": write[it["n"]]["attempts"] if it["n"] in write else 0,
              "written": when(write[it["n"]]["finished_at"]) if it["n"] in write else None,
              "error": failed.get(write[it["n"]]["id"]) if it["n"] in write else None} for it in cs["items"]]
    kinds = {}
    for j in jobs:
        k = kinds.setdefault(j["kind"], {"kind": j["kind"], "done": 0, "retried": 0, "dead": 0})
        k["done"] += j["status"] == "done"
        k["retried"] += j["attempts"] > 1
        k["dead"] += j["status"] == "dead"
    return {
        "cs": {"id": cs["id"], "status": cs["status"], "queued": cs["queued"]}, "items": items,
        "health": [{"day": x["day"], "score": x["score"], "findings": x["findings"], "new": len(x["new"]), "fixed": len(x["fixed"])} for x in svc.s.list("health")],
        "kinds": sorted(kinds.values(), key=lambda k: k["kind"]), "counts": svc.jobs.counts(),
        "notable": [{"id": j["id"], "kind": j["kind"], "attempts": j["attempts"], "status": j["status"], "error": j["last_error"] or failed.get(j["id"]),
                     "at": when(j["created_at"])} for j in reversed(jobs) if j["attempts"] > 1 or j["status"] != "done"],
        "audit": [{"at": when(e["at"]), "actor": e["actor"], "action": e["action"], "target": e["target"], "detail": e["detail"], "hash": e["hash"][:10]}
                  for e in svc.audit.entries(limit=200)],
        "verify": svc.audit.verify(), "roles": svc.roles.matrix(), "users": SU, "integrations": svc.integrations(),
        "settings": {k: svc.s.setting(k) for k in ("write_window", "verify", "notify_channel")},
        "slack": [c["text"] for c in svc.adapters["Slack"].calls if c.get("text")],
        "logs": [{k: v for k, v in r.items() if k != "ts"} for r in RECENT][-16:],
    }


def with_csp(html):
    """Only the scripts built into the page may run, and the page may not call anywhere."""
    hashes = " ".join("'sha256-" + base64.b64encode(hashlib.sha256(s.encode()).digest()).decode() + "'" for s in re.findall(r"<script>(.*?)</script>", html, re.S))
    return html.replace("<!--CSP-->", '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; img-src data:; '
                        f'base-uri \'none\'; form-action \'none\'; script-src {hashes}">')


def build(out=ROOT / "site" / "index.html"):
    html = (WEB / "index.html").read_text()
    data = json.dumps(payload(), separators=(",", ":")).replace("<", "\\u003c")
    html = (html.replace("/*CSS*/", (WEB / "style.css").read_text())
                .replace("/*DATA*/", "window.PROOF = " + data + ";")
                .replace("/*OPS*/", (WEB / "ops.js").read_text())
                .replace("/*APP*/", (WEB / "app.js").read_text()))
    Path(out).write_text(with_csp(html), encoding="utf-8")
    return str(Path(out).relative_to(ROOT))
