"""Builds site/index.html: the review console, with a real recorded session.

It runs the MCP server as a subprocess against the fixture site, replays the
recorded Claude session through it, and embeds the transcript, the tool list,
the audit and the change set it produced."""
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
        "policy": store.data["policy"],
    }, url)


def build(out=ROOT / "site" / "index.html"):
    html = (WEB / "index.html").read_text()
    data = json.dumps(payload(), separators=(",", ":")).replace("</", "<\\/")
    html = (html.replace("/*CSS*/", (WEB / "style.css").read_text())
                .replace("/*DATA*/", "window.PROOF = " + data + ";")
                .replace("/*APP*/", (WEB / "app.js").read_text()))
    Path(out).write_text(html)
    return str(Path(out).relative_to(ROOT))
