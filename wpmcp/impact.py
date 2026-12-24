"""What a set of edits does to the whole site, before anything is written.

The edits are applied to a copy of the site's content, the copy is audited, and the two audits and
link graphs are compared. web/rules.js has the same rules (tests/test_parity.py).
"""
import copy
from urllib.parse import urlsplit

from . import audit as A


def with_edits(posts, pages, media, edits):
    posts, pages, media = copy.deepcopy(posts), copy.deepcopy(pages), copy.deepcopy(media)
    by_id = {i["id"]: i for i in posts + pages}
    pics = {m["id"]: m for m in media}
    for e in edits:
        t, f = e["target"], e["field"]
        if t["type"] == "media":
            if t["id"] in pics:
                pics[t["id"]]["alt_text"] = e["after"]
        elif t["id"] in by_id:
            i = by_id[t["id"]]
            if f in ("title", "content"):
                i[f]["raw"] = e["after"]
            else:
                i["meta"][f.split(".", 1)[1]] = e["after"]
    return posts, pages, media


def link_targets(html, by_path, host):
    """Ids of the pages this HTML links to, in order, without repeats."""
    out = []
    for href, _ in A.links(html):
        p = by_path.get(A.local_path(href, host) or "")
        if p and p["id"] not in out:
            out.append(p["id"])
    return out


def graph(posts, pages):
    items = posts + pages
    by_path = {A.page_path(i): i for i in items}
    out = {i["id"]: [t for t in link_targets(i["content"]["raw"], by_path, urlsplit(i["link"]).netloc.lower()) if t != i["id"]] for i in items}
    inbound = {i["id"]: 0 for i in items}
    for ts in out.values():
        for t in ts:
            inbound[t] += 1
    # clicks from the main menu
    depth = {i["id"]: 1 for i in pages if i.get("menu_order", 99) == 0}
    queue = sorted(depth)
    while queue:
        x = queue.pop(0)
        for t in out[x]:
            if t not in depth:
                depth[t] = depth[x] + 1
                queue.append(t)
    return {"out": out, "inbound": inbound, "depth": depth}


def measure(posts, pages, media, redirects=None, year=None, live=()):
    f, g, items = A.audit(posts, pages, media, redirects, year, live), graph(posts, pages), posts + pages
    return {"findings": f, "graph": g, "summary": {
        "health": A.score(f, len(items)),
        "high": sum(x["severity"] == "high" for x in f), "medium": sum(x["severity"] == "medium" for x in f), "low": sum(x["severity"] == "low" for x in f),
        "indexable": sum(not i["meta"].get("_seo_noindex") for i in items),
        "links": sum(len(v) for v in g["out"].values()),
        "reachable": len(g["depth"])}}


def key(f):
    return f"{f['check']}:{f['target']['id']}:{f.get('media_id') or f.get('href') or ''}"


def impact(posts, pages, media, edits, redirects=None, year=None, live=()):
    a = measure(posts, pages, media, redirects, year, live)
    after = with_edits(posts, pages, media, edits)
    b = measure(*after, redirects, year, live)
    ka, kb = {key(f) for f in a["findings"]}, {key(f) for f in b["findings"]}
    touched = {e["target"].get("on") or e["target"]["id"] for e in edits}
    was = {i["id"]: i for i in posts + pages}
    rows = []
    for i in after[0] + after[1]:
        x = i["id"]
        row = {"id": x, "edited": x in touched,
               "inbound": [a["graph"]["inbound"][x], b["graph"]["inbound"][x]],
               "clicks": [a["graph"]["depth"].get(x), b["graph"]["depth"].get(x)],
               "indexable": [not was[x]["meta"].get("_seo_noindex"), not i["meta"].get("_seo_noindex")]}
        if row["edited"] or any(row[k][0] != row[k][1] for k in ("inbound", "clicks", "indexable")):
            rows.append(row)
    return {"before": a["summary"], "after": b["summary"], "resolved": sorted(ka - kb), "introduced": sorted(kb - ka), "pages": rows}
