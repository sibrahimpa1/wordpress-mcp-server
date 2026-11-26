"""Change sets: proposed edits with before/after, approved by a person, applied
with that person's own WordPress permissions, and reversible.

Claude proposes through MCP and never applies. Its WordPress user is a
Contributor, so even a bug here could not push edits to other people's posts:
the approver's application password does the writing.
"""
import json
import os
import re
from pathlib import Path

from . import audit as A
from . import drafts

ALLOWED_FIELDS = {"title", "content", "meta._seo_description", "meta._seo_noindex", "alt_text"}
MAX_ITEMS = 25


class Refused(Exception):
    pass


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.data = json.loads(self.path.read_text()) if self.path.exists() else {"sets": [], "log": []}
        self.data.setdefault("policy", {"protected": [203], "max_items": MAX_ITEMS})

    def save(self):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=1))
        os.replace(tmp, self.path)

    def get(self, cs_id):
        for s in self.data["sets"]:
            if s["id"] == cs_id:
                return s
        raise Refused(f"no change set {cs_id}")

    def log(self, who, what, **kw):
        self.data["log"].append({"seq": len(self.data["log"]) + 1, "who": who, "what": what, **kw})


def _kind(t):
    return "posts" if t == "post" else "pages"


def fix_items(wp, findings, ids=None, policy=None):
    """Turn findings into proposed edits. Code fixes what code can; Claude drafts
    alt text, meta descriptions and titles, and code checks every draft."""
    items, skipped = [], []
    cache = {}

    def post(t):
        key = (t["type"], t["id"])
        if key not in cache:
            cache[key] = wp.get(_kind(t["type"]), t["id"])
        return cache[key]

    media = {m["id"]: m for m in wp.media()}
    content_items = {}

    def content_edit(t, p, base, f, fn, why):
        key = (t["type"], t["id"])
        if key in content_items:
            it = content_items[key]
            it["after"] = fn(it["after"])
            it["reason"] += "; " + why
            it["finding"] += ", " + f["id"]
            return
        html = p["content"]["raw"]
        it = {"target": t, "field": "content", "before": html, "after": fn(html), "source": "code", "risk": "normal",
              "finding": f["id"], "reason": why, "base_modified": base}
        content_items[key] = it
        items.append(it)

    protected = set((policy or {}).get("protected", []))
    published = None
    for f in findings:
        if ids and f["id"] not in ids:
            continue
        t = f["target"]
        if t["id"] in protected:
            skipped.append({"finding": f["id"], "reason": "protected page: the policy says Claude may not propose edits here"})
            continue
        if f["check"] == "orphan":
            published = published if published is not None else wp.list("posts")
            target = next(x for x in published if x["id"] == t["id"])
            spots = [(src, m) for src, m in A.link_spots(published, target, A.phrases_for(t["title"])) if src["id"] not in protected]
            if spots:
                src, text = spots[0]
                st = {"type": src["type"], "id": src["id"], "title": src["title"]["raw"], "link": src["link"], "author": src["author"]}
                href = A.path_of(target)
                content_edit(st, src, src["modified"], f, lambda h, text=text, href=href: A.link_into(h, text, href),
                             f'link "{text}" to the orphan post "{t["title"]}"; this page already talks about it')
                continue
            skipped.append({"finding": f["id"], "reason": "no published page mentions it yet; a writer should add a link"})
            continue
        if f["fix"] == "person":
            skipped.append({"finding": f["id"], "reason": "needs a person: " + {
                "outdated_year": "changing the year without re-testing the products would mislead readers",
                "duplicate_title": "decide which article to keep, merge or retitle",
                "thin_content": "needs more writing, not a quick fix",
                "orphan": "choose which articles should link here"}[f["check"]]})
            continue
        p = post(t)
        base = p["modified"]
        t = dict(t, author=p["author"])
        if f["check"] == "missing_alt":
            m = media[f["media_id"]]
            d = drafts.draft("alt", m["id"], {"caption": m.get("caption", ""), "post_title": t["title"]})
            why = drafts.check_alt(d)
            if why:
                skipped.append({"finding": f["id"], "reason": f"Claude's alt text was rejected: {why}", "draft": d})
                continue
            items.append({"target": {"type": "media", "id": m["id"], "title": m["file"], "on": t["id"], "author": p["author"]}, "field": "alt_text",
                          "before": m["alt_text"], "after": d, "source": "claude", "risk": "normal", "finding": f["id"],
                          "reason": "describe the image for screen readers and image search", "base_modified": None})
        elif f["check"] in ("missing_meta", "duplicate_meta"):
            d = drafts.draft("meta", t["id"], {"title": t["title"]})
            why = drafts.check_meta(d, A.text_of(p["content"]["raw"]))
            if why:
                skipped.append({"finding": f["id"], "reason": f"Claude's meta description was rejected: {why}", "draft": d})
                continue
            items.append({"target": t, "field": "meta._seo_description", "before": p["meta"].get("_seo_description", ""), "after": d,
                          "source": "claude", "risk": "normal", "finding": f["id"], "reason": f["label"].lower(), "base_modified": base})
        elif f["check"] == "title_too_long":
            d = drafts.draft("title", t["id"], {"title": t["title"]})
            why = drafts.check_title(d, t["title"])
            if why:
                skipped.append({"finding": f["id"], "reason": f"Claude's title was rejected: {why}", "draft": d})
                continue
            items.append({"target": t, "field": "title", "before": p["title"]["raw"], "after": d, "source": "claude", "risk": "normal",
                          "finding": f["id"], "reason": "keep the title under 60 characters so search results show all of it", "base_modified": base})
        elif f["check"] == "broken_internal_link":
            if f.get("redirect"):
                fn = lambda h, f=f: h.replace(f'href="{f["href"]}"', f'href="{f["redirect"]}"')
                why = f"point the link at {f['redirect']}, where the old guide now lives"
            else:
                fn = lambda h, f=f: re.sub(r'<a [^>]*href="' + re.escape(f["href"]) + r'"[^>]*>(.*?)</a>', r"\1", h)
                why = "remove the dead link and keep its text"
            content_edit(t, p, base, f, fn, why)
        elif f["check"] == "h1_in_content":
            content_edit(t, p, base, f, lambda h: re.sub(r"<h1([\s>])", r"<h2\1", h).replace("</h1>", "</h2>"),
                         "one H1 per page; the theme already prints the title")
        elif f["check"] == "noindex_important":
            items.append({"target": t, "field": "meta._seo_noindex", "before": True, "after": False, "source": "code", "risk": "high",
                          "finding": f["id"], "reason": "a page in the main menu should be findable in search", "base_modified": base})
    return items, skipped


def propose(store, wp, findings, title, ids=None, who="claude-mcp"):
    items, skipped = fix_items(wp, findings, ids, store.data["policy"])
    if not items:
        raise Refused("nothing to propose: " + "; ".join(s["reason"] for s in skipped) if skipped else "no fixable findings")
    limit = min(MAX_ITEMS, store.data["policy"].get("max_items", MAX_ITEMS))
    if len(items) > limit:
        raise Refused(f"{len(items)} edits is more than the {limit} allowed in one change set; split it")
    for n, it in enumerate(items, 1):
        assert it["field"] in ALLOWED_FIELDS
        it["n"] = n
    cs = {"id": f"CS-{len(store.data['sets']) + 1}", "title": title, "status": "proposed", "created_by": who,
          "items": items, "skipped": skipped, "approvals": [], "applied": [], "risk": "high" if any(i["risk"] == "high" for i in items) else "normal"}
    store.data["sets"].append(cs)
    store.log(who, "proposed", set=cs["id"], items=len(items))
    store.save()
    return cs


def edit_proposal(store, wp, kind, pid, fields, reason, who="claude-mcp"):
    """A free-form edit Claude suggests (e.g. rewrite a paragraph). Still only a proposal."""
    bad = set(fields) - {"title", "content", "meta._seo_description"}
    if bad:
        raise Refused(f"these fields can't be changed through MCP: {', '.join(sorted(bad))}")
    if pid in store.data["policy"].get("protected", []):
        raise Refused("protected page: the policy says Claude may not propose edits here")
    p = wp.get(kind, pid)
    t = {"type": p["type"], "id": p["id"], "title": p["title"]["raw"], "link": p["link"], "author": p["author"]}
    cur = {"title": p["title"]["raw"], "content": p["content"]["raw"], "meta._seo_description": p["meta"].get("_seo_description", "")}
    items = [{"n": n, "target": t, "field": k, "before": cur[k], "after": v, "source": "claude", "risk": "normal", "finding": None,
              "reason": reason, "base_modified": p["modified"]} for n, (k, v) in enumerate(fields.items(), 1) if cur[k] != v]
    if not items:
        raise Refused("nothing would change")
    cs = {"id": f"CS-{len(store.data['sets']) + 1}", "title": f"Edit: {t['title']}", "status": "proposed", "created_by": who,
          "items": items, "skipped": [], "approvals": [], "applied": [], "risk": "normal"}
    store.data["sets"].append(cs)
    store.log(who, "proposed", set=cs["id"], items=len(items))
    store.save()
    return cs


def accepted(cs):
    return [it for it in cs["items"] if it.get("decision") != "rejected"]


def _reviewer(user, cs):
    if user["login"] == cs["created_by"]:
        raise Refused("the account that proposed a change can't review it")


def can_approve(user, cs):
    if user["login"] == cs["created_by"]:
        return "the account that proposed a change can't approve it"
    caps, roles = user["capabilities"], user["roles"]
    for it in accepted(cs):
        t = it["target"]
        if it["risk"] == "high" and not ({"editor", "administrator"} & set(roles)):
            return f"item {it['n']} changes search visibility; only an editor can approve it"
        if t["type"] == "page" and not caps.get("edit_others_pages"):
            return f"item {it['n']} edits a page; you can't edit pages"
        if t["type"] in ("post", "media") and not caps.get("edit_others_posts") and t.get("author") != user["id"]:
            return f"item {it['n']} edits someone else's post"
    return None


def decide_item(store, cs_id, n, user, decision, note=""):
    """A reviewer accepts or rejects one edit. Rejected edits and their notes go back to Claude."""
    cs = store.get(cs_id)
    _reviewer(user, cs)
    if cs["status"] != "proposed":
        raise Refused(f"{cs_id} is {cs['status']}; decisions are made before approval")
    if decision not in ("accepted", "rejected", None):
        raise ValueError(decision)
    it = next((x for x in cs["items"] if x["n"] == n), None)
    if it is None:
        raise Refused(f"{cs_id} has no item {n}")
    it["decision"], it["note"] = decision, note
    store.log(user["login"], f"item {decision or 'reset'}", set=cs_id, item=n, note=note)
    store.save()
    return it


CHECKERS = {"alt_text": lambda v, it, art: drafts.check_alt(v), "meta._seo_description": lambda v, it, art: drafts.check_meta(v, art),
            "title": lambda v, it, art: drafts.check_title(v, it["before"])}


def revise_item(store, wp, cs_id, n, user, value):
    """A reviewer rewrites Claude's draft. The same checks run on the reviewer's text."""
    cs = store.get(cs_id)
    _reviewer(user, cs)
    if cs["status"] != "proposed":
        raise Refused(f"{cs_id} is {cs['status']}")
    it = next(x for x in cs["items"] if x["n"] == n)
    if it["field"] not in CHECKERS:
        raise Refused("only alt text, titles and meta descriptions can be rewritten here; edit content in WordPress")
    art = "" if it["target"]["type"] == "media" else A.text_of(wp.get(_kind(it["target"]["type"]), it["target"]["id"])["content"]["raw"])
    why = CHECKERS[it["field"]](value, it, art)
    if why:
        raise Refused(f"not saved: {why}")
    it.setdefault("claude_draft", it["after"])
    it["after"], it["edited_by"], it["decision"] = value, user["login"], "accepted"
    store.log(user["login"], "item rewritten", set=cs_id, item=n)
    store.save()
    return it


def approve(store, cs_id, user, note=""):
    cs = store.get(cs_id)
    if cs["status"] != "proposed":
        raise Refused(f"{cs_id} is {cs['status']}, not waiting for approval")
    if not accepted(cs):
        raise Refused("every edit is rejected; reject the change set instead")
    why = can_approve(user, cs)
    if why:
        raise Refused(why)
    for it in accepted(cs):
        it["decision"] = "accepted"
    cs["approvals"].append({"by": user["login"], "name": user["name"], "note": note})
    cs["status"] = "approved"
    store.log(user["login"], "approved", set=cs_id, accepted=len(accepted(cs)), rejected=len(cs["items"]) - len(accepted(cs)))
    store.save()
    return cs


def reject(store, cs_id, user, note=""):
    cs = store.get(cs_id)
    if cs["status"] not in ("proposed", "approved"):
        raise Refused(f"{cs_id} is {cs['status']}")
    cs["status"] = "rejected"
    cs["rejected"] = {"by": user["login"], "note": note}
    store.log(user["login"], "rejected", set=cs_id, note=note)
    store.save()
    return cs


def _current(wp, it):
    t = it["target"]
    if t["type"] == "media":
        return next(m for m in wp.media() if m["id"] == t["id"])["alt_text"], None
    p = wp.get(_kind(t["type"]), t["id"])
    f = it["field"]
    val = p["title"]["raw"] if f == "title" else p["content"]["raw"] if f == "content" else p["meta"].get(f.split(".", 1)[1])
    return val, p["modified"]


def _write(wp, it, value):
    t = it["target"]
    if t["type"] == "media":
        return wp.update_media(t["id"], value)
    f = it["field"]
    body = {"title": value} if f == "title" else {"content": value} if f == "content" else {"meta": {f.split(".", 1)[1]: value}}
    return wp.update(_kind(t["type"]), t["id"], body)


def apply(store, cs_id, wp_as_approver, user):
    """Write an approved change set with the approver's credentials.
    Every target is checked first: if anyone edited it since the proposal, nothing is written."""
    cs = store.get(cs_id)
    if cs["status"] != "approved":
        raise Refused(f"{cs_id} is {cs['status']}; it must be approved first")
    if not any(a["by"] == user["login"] for a in cs["approvals"]):
        raise Refused("only the person who approved it can apply it")
    todo = accepted(cs)
    for it in todo:
        cur, modified = _current(wp_as_approver, it)
        if cur != it["before"] or (it["base_modified"] and modified != it["base_modified"]):
            cs["status"] = "stale"
            store.log(user["login"], "stale", set=cs_id, item=it["n"])
            store.save()
            raise Refused(f"item {it['n']} ({it['target']['title']}) changed after the proposal; nothing was written. Ask for a fresh proposal.")
    for it in todo:
        _write(wp_as_approver, it, it["after"])
        cs["applied"].append(it["n"])
    cs["status"] = "applied"
    store.log(user["login"], "applied", set=cs_id, items=len(todo))
    store.save()
    return cs


def rollback(store, cs_id, wp_as_user, user):
    cs = store.get(cs_id)
    if cs["status"] != "applied":
        raise Refused(f"{cs_id} is {cs['status']}; only applied change sets can be rolled back")
    done = [it for it in cs["items"] if it["n"] in cs["applied"]]
    for it in done:
        cur, _ = _current(wp_as_user, it)
        if cur != it["after"]:
            raise Refused(f"item {it['n']} was edited again after this change; roll it back by hand from the revisions screen")
    for it in reversed(done):
        _write(wp_as_user, it, it["before"])
    cs["status"] = "rolled_back"
    store.log(user["login"], "rolled back", set=cs_id)
    store.save()
    return cs


def set_policy(store, user, protected=None, max_items=None):
    if not ({"editor", "administrator"} & set(user["roles"])):
        raise Refused("only an editor can change the policy")
    pol = store.data["policy"]
    if protected is not None:
        pol["protected"] = sorted(set(int(x) for x in protected))
    if max_items is not None:
        if not 1 <= int(max_items) <= MAX_ITEMS:
            raise Refused(f"max edits per change set must be between 1 and {MAX_ITEMS}")
        pol["max_items"] = int(max_items)
    store.log(user["login"], "policy", **pol)
    store.save()
    return pol
