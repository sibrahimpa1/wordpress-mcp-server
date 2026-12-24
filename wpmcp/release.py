"""Release planning and the health gate between waves.

Edits are grouped by page and written in waves, least visible first: image texts, then descriptions,
then titles and content, then anything that changes what search engines may index. A page that gains
a link waits until the page it links to has been released. After each wave the public pages are
fetched like a visitor would, and the release stops and undoes itself if one of them got worse.
web/rules.js has the same rules (tests/test_parity.py).
"""
import re
from urllib.parse import urlsplit

from . import audit as A
from . import impact as I
from .merge import words

TIER = {"alt_text": 0, "meta._seo_description": 1, "title": 2, "content": 2, "meta._seo_noindex": 3}


def node_key(target):
    return ("media:" if target["type"] == "media" else "page:") + str(target["id"])


def plan(edits, posts, pages, size=3):
    """edits: [{cs, n, target, field, before, after, risk}]. Returns the waves."""
    items = {i["id"]: i for i in posts + pages}
    by_path = {A.page_path(i): i for i in items.values()}
    inbound = I.graph(posts, pages)["inbound"]
    nodes = {}
    for e in edits:
        k, t = node_key(e["target"]), e["target"]
        page = t.get("on") or t["id"]
        n = nodes.setdefault(k, {"key": k, "page": page, "title": t["title"], "tier": 0, "edits": [], "after": [],
                                 "reach": inbound.get(page, 0) + (100 if items.get(page, {}).get("menu_order", 99) == 0 else 0)})
        n["tier"] = max(n["tier"], TIER[e["field"]], 3 if e["risk"] == "high" else 0)
        n["edits"].append([e["cs"], e["n"]])
    for e in edits:
        if e["field"] != "content" or e["target"]["id"] not in items:
            continue
        host = urlsplit(items[e["target"]["id"]]["link"]).netloc.lower()
        old = I.link_targets(e["before"], by_path, host)
        me = node_key(e["target"])
        for t in I.link_targets(e["after"], by_path, host):
            k = f"page:{t}"
            if t not in old and k in nodes and k != me and k not in nodes[me]["after"]:
                nodes[me]["after"].append(k)
    rank = lambda n: (n["tier"], n["reach"], n["key"])  # noqa: E731
    left, placed, waves = sorted(nodes.values(), key=rank), set(), []
    while left:
        ready = [n for n in left if set(n["after"]) <= placed] or left[:1]  # pages that link to each other: start with the least visible
        wave = [n for n in ready if n["tier"] == ready[0]["tier"]][:size]
        waves.append(wave)
        placed |= {n["key"] for n in wave}
        left = [n for n in left if n["key"] not in placed]
    return waves


def read_page(status, html):
    """What a visitor and a search engine get from one public page."""
    body = re.sub(r"<(script|style)\b.*?</\1>", " ", html, flags=re.S | re.I)
    robots = " ".join(re.findall(r'<meta[^>]*name="robots"[^>]*>', body, re.I))
    return {"status": status, "h1": len(re.findall(r"<h1[\s>]", body, re.I)), "noindex": "noindex" in robots.lower(),
            "words": len(words(body)), "error": bool(re.search(r"there has been a critical error|fatal error|error establishing a database", body, re.I))}


def gate(before, now, delta_words=0):
    """Why this page is worse than before the release, or None."""
    if now["status"] != 200:
        return f"answers {now['status']}" if now["status"] != before["status"] else None
    if now["error"] and not before["error"]:
        return "shows an error message"
    if now["h1"] == 0 and before["h1"] > 0:
        return "lost its heading"
    if now["noindex"] and not before["noindex"]:
        return "became hidden from search"
    if now["words"] * 10 < (before["words"] + delta_words) * 7:
        return "lost part of its text"
    return None
