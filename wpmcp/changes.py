"""Change sets: proposed edits with before/after, approved by a person, applied
with that person's own WordPress permissions, and reversible.

The agent proposes through MCP and never applies. Its WordPress user is a
Contributor, so even a bug here could not push edits to other people's posts:
the approver's application password does the writing.
"""
import copy
import json
import logging
import os
import re
import time
import threading
from collections import Counter
from contextlib import contextmanager
from html.parser import HTMLParser
from pathlib import Path

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows: one process at a time
    fcntl = None

from . import audit as A
from . import drafts
from . import guard, house
from . import merge as M
from .wp import WPError

log = logging.getLogger("wpmcp")

ALLOWED_FIELDS = {"title", "content", "meta._seo_description", "meta._seo_noindex", "alt_text"}
MAX_ITEMS = 25


class Refused(Exception):
    pass


class Store:
    """Change sets in one JSON file that the MCP server, the console and the service all write to.
    Every change runs inside tx(): it takes the file lock and re-reads the file if another process
    saved it, so two writers can't drop each other's work."""

    def __init__(self, path):
        self.path = Path(path)
        self._lock, self._depth, self._sig, self._fd = threading.RLock(), 0, None, None
        self._load()

    def _stat(self):
        try:
            st = os.stat(self.path)
            return st.st_mtime_ns, st.st_size, st.st_ino
        except FileNotFoundError:
            return None

    def _load(self):
        self._sig = self._stat()
        self.data = json.loads(self.path.read_text(encoding="utf-8")) if self._sig else {"sets": [], "log": []}
        self.data.setdefault("policy", {"protected": [203], "max_items": MAX_ITEMS})
        self.data["policy"].setdefault("agent", copy.deepcopy(guard.DEFAULT))
        self.data["policy"].setdefault("house", [])
        self.data.setdefault("calls", [])
        self.data.setdefault("quarantine", [])

    def refresh(self):
        with self._lock:
            sig = self._stat()
            if sig is not None and sig != self._sig:
                self._load()
        return self.data

    @contextmanager
    def tx(self):
        with self._lock:
            if self._depth == 0:
                if fcntl:
                    self.path.parent.mkdir(parents=True, exist_ok=True)
                    self._fd = os.open(str(self.path) + ".lock", os.O_CREAT | os.O_RDWR, 0o600)
                    fcntl.flock(self._fd, fcntl.LOCK_EX)
                self.refresh()
            self._depth += 1
            try:
                yield self
            except Refused:
                raise
            except BaseException:
                if self._stat():
                    self._load()  # drop half-made changes
                raise
            finally:
                self._depth -= 1
                if self._depth == 0 and self._fd is not None:
                    fcntl.flock(self._fd, fcntl.LOCK_UN)
                    os.close(self._fd)
                    self._fd = None

    def save(self):
        with self.tx():
            tmp = f"{self.path}.{os.getpid()}.tmp"
            fd = os.open(tmp, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(self.data, f, indent=1)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
            self._sig = self._stat()

    def get(self, cs_id):
        self.refresh()
        for s in self.data["sets"]:
            if s["id"] == cs_id:
                return s
        raise Refused(f"no change set {cs_id}")

    def log(self, who, what, **kw):
        self.data["log"].append({"seq": len(self.data["log"]) + 1, "at": int(time.time()), "who": who, "what": what, **kw})


def _tx(fn):
    def run(store, *a, **kw):
        with store.tx():
            return fn(store, *a, **kw)
    run.__name__, run.__doc__ = fn.__name__, fn.__doc__
    return run


ACTIVE = [
    ("a script", r"<\s*script\b"), ("an embedded frame", r"<\s*(?:iframe|object|embed|frame)\b"), ("a form", r"<\s*(?:form|input|button)\b"),
    ("an event handler", r"<[^>]*[\s/\"']on[a-z]+\s*="), ("a script link", r"(?:href|src|action)\s*=\s*[\"']?\s*(?:javascript|vbscript|data)\s*:"),
    ("a style or meta tag", r"<\s*(?:style|meta|link|base|svg)\b"),
]


def active_html(before, after):
    """What the new HTML could run in a visitor's browser that the old one did not. The approver's
    account may be allowed to save raw HTML, so this is refused before anyone is asked to approve it."""
    clean = lambda h: re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", _entities(h or ""))  # noqa: E731
    b, a = clean(before), clean(after)
    for what, rx in ACTIVE:
        if len(re.findall(rx, a, re.I)) > len(re.findall(rx, b, re.I)):
            return what
    new = _runs(a) - _runs(b)  # the same number of scripts is not the same scripts
    return next(iter(new))[0] if new else None


class _Runs(HTMLParser):
    """Everything in the HTML that runs, loads or posts something, read the way a browser reads tags."""
    TAGS = {"script": "a script", **dict.fromkeys(("iframe", "object", "embed", "frame"), "an embedded frame"), **dict.fromkeys(("form", "input", "button"), "a form"),
            **dict.fromkeys(("style", "meta", "link", "base", "svg", "math"), "a style or meta tag")}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.found, self.inside = Counter(), None

    def handle_starttag(self, tag, attrs):
        if tag in self.TAGS:
            self.found[(self.TAGS[tag], tag, tuple(attrs))] += 1
            self.inside = tag if tag in ("script", "style") else None
        for k, v in attrs:
            if k.startswith("on"):
                self.found[("an event handler", k, v)] += 1
            elif re.match(r"(?:javascript|vbscript|data):", re.sub(r"[\s\x00-\x1f]", "", v or ""), re.I) and not (tag == "img" and k == "src"):
                self.found[("a script link", k, v)] += 1

    def handle_endtag(self, tag):
        self.inside = None

    def handle_data(self, data):
        if self.inside:
            self.found[(self.TAGS[self.inside], "text", data.strip())] += 1


def _runs(html):
    p = _Runs()
    p.feed(html)
    p.close()
    return p.found


def _entities(h):
    from html import unescape
    # entities inside a tag are decoded by the browser (href="java&#115;cript:"), text is not
    return re.sub(r"<[^>]*>", lambda m: unescape(m.group(0)).replace("\t", "").replace("\n", " "), h)


def _kind(t):
    return "posts" if t == "post" else "pages"


def fix_items(wp, findings, ids=None, policy=None, closed=None, gone=()):
    """Turn findings into proposed edits. Code fixes what code can; the model drafts
    alt text, meta descriptions and titles, and code checks every draft. gone: findings the site
    no longer has, because someone fixed them since the audit."""
    items, skipped = [], []
    cache, pictures = {}, {}

    def drafted(f, kind, key, ctx, check, what):
        """A checked draft, or None with the reason in skipped."""
        try:
            d = drafts.draft(kind, key, ctx)
        except Exception as e:  # noqa: BLE001 - one failed draft must not lose the others
            log.warning("draft failed", extra={"ctx": {"finding": f["id"], "error": type(e).__name__}})
            skipped.append({"finding": f["id"], "reason": f"the model could not draft the {what}; try again later"})
            return None
        if d is None:
            skipped.append({"finding": f["id"], "reason": f"no draft of the {what}; turn on live drafts (WPMCP_LIVE=1) or use propose_edit"})
            return None
        why = check(d)
        if why:
            skipped.append({"finding": f["id"], "reason": f"The drafted {what} was rejected: {why}", "draft": d})
            return None
        return d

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

    protected = {**{i: "protected page: the policy says the agent may not propose edits here" for i in (policy or {}).get("protected", [])}, **(closed or {})}
    published = None
    for f in findings:
        if ids and f["id"] not in ids:
            continue
        t = f["target"]
        if f["id"] in gone:
            skipped.append({"finding": f["id"], "reason": "already fixed on the site since the audit"})
            continue
        if t["id"] in protected:
            skipped.append({"finding": f["id"], "reason": protected[t["id"]]})
            continue
        if f["check"] == "orphan":
            published = published if published is not None else wp.list("posts")
            target = next((x for x in published if x["id"] == t["id"]), None)
            if target is None:
                skipped.append({"finding": f["id"], "reason": "this post is no longer published"})
                continue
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
            if m["id"] in pictures:  # the same image on another page: one alt text covers both
                pictures[m["id"]]["finding"] += ", " + f["id"]
                continue
            d = drafted(f, "alt", m["id"], {"caption": m.get("caption", ""), "post_title": t["title"]}, drafts.check_alt, "alt text")
            if d is None:
                continue
            pictures[m["id"]] = it = ({"target": {"type": "media", "id": m["id"], "title": m["file"], "on": t["id"], "author": p["author"]}, "field": "alt_text",
                          "before": m["alt_text"], "after": d, "source": "claude", "risk": "normal", "finding": f["id"],
                          "reason": "describe the image for screen readers and image search", "base_modified": None})
            items.append(it)
        elif f["check"] in ("missing_meta", "duplicate_meta"):
            d = drafted(f, "meta", t["id"], {"title": t["title"]}, lambda d, p=p: drafts.check_meta(d, A.text_of(p["content"]["raw"])), "meta description")
            if d is None:
                continue
            items.append({"target": t, "field": "meta._seo_description", "before": p["meta"].get("_seo_description", ""), "after": d,
                          "source": "claude", "risk": "normal", "finding": f["id"], "reason": f["label"].lower(), "base_modified": base})
        elif f["check"] == "title_too_long":
            d = drafted(f, "title", t["id"], {"title": t["title"]}, lambda d, t=t: drafts.check_title(d, t["title"]), "title")
            if d is None:
                continue
            items.append({"target": t, "field": "title", "before": p["title"]["raw"], "after": d, "source": "claude", "risk": "normal",
                          "finding": f["id"], "reason": "keep the title under 60 characters so search results show all of it", "base_modified": base})
        elif f["check"] == "broken_internal_link":
            if f.get("redirect"):
                fn = lambda h, f=f: A.relink(h, f["href"], f["redirect"])
                why = f"point the link at {f['redirect']}, where the old guide now lives"
            else:
                fn = lambda h, f=f: A.relink(h, f["href"])
                why = "remove the dead link and keep its text"
            content_edit(t, p, base, f, fn, why)
        elif f["check"] == "h1_in_content":
            content_edit(t, p, base, f, lambda h: re.sub(r"<(/?)h1(?=[\s>])", r"<\1h2", h, flags=re.I),
                         "one H1 per page; the theme already prints the title")
        elif f["check"] == "noindex_important":
            items.append({"target": t, "field": "meta._seo_noindex", "before": True, "after": False, "source": "code", "risk": "high",
                          "finding": f["id"], "reason": "a page in the main menu should be findable in search", "base_modified": base})
    return items, skipped


def _open_twin(store, items):
    """The change set that already holds all of these edits and still waits, if there is one."""
    key = lambda it: (it["target"]["type"], it["target"]["id"], it["field"], it["after"])  # noqa: E731
    want = {key(it) for it in items}
    for s in store.data["sets"]:
        if s["status"] in ("proposed", "approved", "scheduled", "applying") and want <= {key(it) for it in s["items"]}:
            return s["id"]
    return None


class Blocked(Refused):
    """The agent policy stopped this."""

    def __init__(self, rule, why, facts=None):
        super().__init__(why)
        self.rule, self.facts = rule, facts


def quarantined(store):
    """Pages with planted instructions still on them: id -> the reason to give the agent."""
    out = {}
    for q in store.data["quarantine"]:
        if q["status"] == "removing" and any(s["id"] == q["set"] and s["status"] == "applied" and s["applied"] for s in store.data["sets"]):
            continue
        if q["status"] != "released":
            out[q["page"]["id"]] = f"{q['id']}: this page holds text that gives orders to assistants; an editor has to clear it first"
    return out


def _add_set(store, title, who, items, skipped, check=None, exposed=()):
    """check(facts) runs under the store lock, right before the set is stored, and may raise Blocked."""
    with store.tx():
        facts = guard.facts(items)
        if check:
            closed = quarantined(store)
            hit = next((closed[p] for p in facts["pages"] if p in closed), None)
            if hit:
                raise Blocked("quarantine", hit, facts)
            if any(guard.WITHHELD in str(it["after"]) for it in items):
                raise Blocked("quarantine", "the new text still has a withheld passage in it", facts)
            check(facts)
            stop = next((r for r in (house.broken(store.data["policy"]["house"], it) for it in items) if r), None)
            if stop:
                raise Blocked("house", "house rule " + house.say(stop), facts)
        twin = _open_twin(store, items)
        if twin:
            raise Refused(f"{twin} already proposes these edits and is still open")
        for n, it in enumerate(items, 1):
            assert it["field"] in ALLOWED_FIELDS
            it["n"] = n
        cs = {"id": f"CS-{len(store.data['sets']) + 1}", "title": title, "status": "proposed", "created_by": who,
              "items": items, "skipped": skipped, "approvals": [], "applied": [], "facts": facts, "exposed": sorted(exposed),
              "risk": "high" if any(i["risk"] == "high" for i in items) else "normal"}
        store.data["sets"].append(cs)
        store.log(who, "proposed", set=cs["id"], items=len(items))
        store.save()
        return cs


def propose(store, wp, findings, title, ids=None, who="site-agent", check=None, exposed=(), gone=()):
    items, skipped = fix_items(wp, findings, ids, store.refresh()["policy"], quarantined(store) if check else None, gone)
    if check:
        kept = []
        for it in items:
            stop = house.broken(store.data["policy"]["house"], it)
            if stop:
                skipped += [{"finding": f, "reason": "house rule " + house.say(stop)} for f in str(it["finding"]).split(", ")]
            else:
                kept.append(it)
        items = kept
    if not items:
        raise Refused("nothing to propose: " + "; ".join(s["reason"] for s in skipped) if skipped else "no fixable findings")
    limit = min(MAX_ITEMS, store.data["policy"].get("max_items", MAX_ITEMS))
    if len(items) > limit:
        raise Refused(f"{len(items)} edits is more than the {limit} allowed in one change set; split it")
    return _add_set(store, title, who, items, skipped, check, exposed)


def edit_proposal(store, wp, kind, pid, fields, reason, who="site-agent", check=None, exposed=()):
    """A free-form edit the agent suggests (e.g. rewrite a paragraph). Still only a proposal."""
    bad = set(fields) - {"title", "content", "meta._seo_description"}
    if bad:
        raise Refused(f"these fields can't be changed through MCP: {', '.join(sorted(bad))}")
    if pid in store.refresh()["policy"].get("protected", []):
        raise Refused("protected page: the policy says the agent may not propose edits here")
    p = wp.get(kind, pid)
    t = {"type": p["type"], "id": p["id"], "title": p["title"]["raw"], "link": p["link"], "author": p["author"]}
    cur = {"title": p["title"]["raw"], "content": p["content"]["raw"], "meta._seo_description": p["meta"].get("_seo_description", "")}
    items = [{"n": n, "target": t, "field": k, "before": cur[k], "after": v, "source": "claude", "risk": "normal", "finding": None,
              "reason": reason, "base_modified": p["modified"]} for n, (k, v) in enumerate(fields.items(), 1) if cur[k] != v]
    if not items:
        raise Refused("nothing would change")
    for it in items:
        what = active_html(it["before"], it["after"]) if it["field"] == "content" else ("HTML" if re.search(r"<[a-z!/]", it["after"], re.I) else None)
        if what:
            raise Refused(f"the new {it['field'].split('_')[-1]} adds {what}, which can't be proposed")
    return _add_set(store, f"Edit: {t['title']}", who, items, [], check, exposed)


def accepted(cs):
    return [it for it in cs["items"] if it.get("decision") != "rejected"]


def item_block(user, cs, it):
    """Why this person may not decide this edit, or None. The same rule guards accept, reject and approve."""
    if user["login"] == cs["created_by"]:
        return "the account that proposed a change can't review it"
    caps, roles, t = user["capabilities"], user["roles"], it["target"]
    if it["risk"] == "high" and not ({"editor", "administrator"} & set(roles)):
        return f"item {it['n']} changes search visibility; only an editor can approve it"
    if t["type"] == "page" and not caps.get("edit_others_pages"):
        return f"item {it['n']} edits a page; you can't edit pages"
    if t["type"] in ("post", "media") and not caps.get("edit_others_posts") and t.get("author") != user["id"]:
        return f"item {it['n']} edits someone else's post"
    return None


def can_approve(user, cs):
    if user["login"] == cs["created_by"]:
        return "the account that proposed a change can't approve it"
    return next((w for w in (item_block(user, cs, it) for it in accepted(cs)) if w), None)


def _item(cs, n):
    it = next((x for x in cs["items"] if x["n"] == n), None)
    if it is None:
        raise Refused(f"{cs['id']} has no item {n}")
    return it


def _reviewable(cs, n, user):
    it = _item(cs, n)
    why = item_block(user, cs, it)
    if why:
        raise Refused(why)
    if cs["status"] != "proposed":
        raise Refused(f"{cs['id']} is {cs['status']}; decisions are made before approval")
    return it


def _seen(now, rev):
    """rev is how often the text had been changed when the person looked at it."""
    if rev is not None and rev != now:
        raise Refused("the text changed while you were reading it; look at it again")


def rev(cs):
    return sum(it.get("rev", 0) for it in cs["items"])


@_tx
def decide_item(store, cs_id, n, user, decision, note="", seen=None):
    """A reviewer accepts or rejects one edit. Rejected edits and their notes go back to the agent."""
    if decision not in ("accepted", "rejected", None):
        raise ValueError("decision must be accepted, rejected or empty")
    cs = store.get(cs_id)
    it = _reviewable(cs, n, user)
    _seen(it.get("rev", 0), seen)
    if decision == "accepted" and it.get("conflict"):
        raise Refused(f"item {n} conflicts with a change on the live page; settle that first")
    cs["approvals"] = []  # whoever approved, approved something else
    it["decision"], it["note"] = decision, note
    store.log(user["login"], f"item {decision or 'reset'}", set=cs_id, item=n, note=note)
    store.save()
    return it


CHECKERS = {"alt_text": lambda v, it, art: drafts.check_alt(v), "meta._seo_description": lambda v, it, art: drafts.check_meta(v, art),
            "title": lambda v, it, art: drafts.check_title(v, it["before"])}


def _article(wp, it):
    if it["field"] != "meta._seo_description":
        return ""
    return A.text_of(wp.get(_kind(it["target"]["type"]), it["target"]["id"])["content"]["raw"])


def revise_item(store, wp, cs_id, n, user, value, seen=None):
    """A reviewer rewrites a draft. The same checks run on the reviewer's text."""
    it = _reviewable(store.get(cs_id), n, user)
    if it["field"] not in CHECKERS:
        raise Refused("only alt text, titles and meta descriptions can be rewritten here; edit content in WordPress")
    art = _article(wp, it)
    why = CHECKERS[it["field"]](value, it, art)
    if why:
        raise Refused(f"not saved: {why}")
    with store.tx():
        cs = store.get(cs_id)
        it = _reviewable(cs, n, user)
        _seen(it.get("rev", 0), seen)
        if it.get("conflict"):
            raise Refused(f"item {n} conflicts with a change on the live page; settle that first")
        cs["approvals"] = []
        it["rev"] = it.get("rev", 0) + 1
        it.setdefault("claude_draft", it["after"])
        it["after"], it["edited_by"], it["decision"] = value, user["login"], "accepted"
        store.log(user["login"], "item rewritten", set=cs_id, item=n)
        store.save()
        return it


def approvals_needed(store, cs):
    why = guard.second_person(store.data["policy"]["agent"], guard.facts(accepted(cs)), cs.get("exposed", ()))
    return 2 if why else 1


@_tx
def approve(store, cs_id, user, note="", seen=None):
    cs = store.get(cs_id)
    _seen(rev(cs), seen)
    if cs["status"] != "proposed":
        raise Refused(f"{cs_id} is {cs['status']}, not waiting for approval")
    if not accepted(cs):
        raise Refused("every edit is rejected; reject the change set instead")
    why = can_approve(user, cs)
    if why:
        raise Refused(why)
    clash = next((it for it in accepted(cs) if it.get("conflict")), None)
    if clash:
        raise Refused(f"item {clash['n']} conflicts with a change on the live page; settle that first")
    if any(a["by"] == user["login"] for a in cs["approvals"]):
        raise Refused("you already approved this; it needs a second person")
    for it in accepted(cs):
        it["decision"] = "accepted"
    cs["approvals"].append({"by": user["login"], "name": user["name"], "note": note})
    cs["status"] = "approved" if len(cs["approvals"]) >= approvals_needed(store, cs) else "proposed"
    store.log(user["login"], "approved" if cs["status"] == "approved" else "gave the first approval", set=cs_id, accepted=len(accepted(cs)), rejected=len(cs["items"]) - len(accepted(cs)))
    store.save()
    return cs


@_tx
def reject(store, cs_id, user, note=""):
    cs = store.get(cs_id)
    if cs["status"] not in ("proposed", "approved"):
        raise Refused(f"{cs_id} is {cs['status']}")
    why = next((w for w in (item_block(user, cs, it) for it in cs["items"]) if w), None)
    if why:
        raise Refused(why)
    cs["status"] = "rejected"
    cs["rejected"] = {"by": user["login"], "note": note}
    store.log(user["login"], "rejected", set=cs_id, note=note)
    store.save()
    return cs


def _current(wp, it):
    t = it["target"]
    if t["type"] == "media":
        return wp.get_media(t["id"])["alt_text"], None
    p = wp.get(_kind(t["type"]), t["id"])
    f = it["field"]
    val = p["title"]["raw"] if f == "title" else p["content"]["raw"] if f == "content" else p["meta"].get(f.split(".", 1)[1])
    return val, p["modified"]


def _field(it, stored):
    """The field's value in the record WordPress sent back after a write."""
    f = it["field"]
    if f == "alt_text":
        return stored["alt_text"]
    return stored[f]["raw"] if f in ("title", "content") else stored["meta"].get(f.split(".", 1)[1])


def _write(wp, it, value):
    """Write one field and return the value WordPress says it stored."""
    t = it["target"]
    if t["type"] == "media":
        return _field(it, wp.update_media(t["id"], value))
    f = it["field"]
    body = {"title": value} if f == "title" else {"content": value} if f == "content" else {"meta": {f.split(".", 1)[1]: value}}
    return _field(it, wp.update(_kind(t["type"]), t["id"], body))


def changed_since(wp, it):
    cur, modified = _current(wp, it)
    return cur != it["before"] or bool(it["base_modified"] and modified != it["base_modified"])


def mark_stale(store, cs_id, it, who, what="written"):
    with store.tx():
        store.get(cs_id)["status"] = "stale"
        store.log(who, "stale", set=cs_id, item=it["n"])
        store.save()
    raise Refused(f"item {it['n']} ({it['target']['title']}) changed after the proposal; nothing was {what}. Ask for a fresh proposal.")


def merge_live(store, wp, cs_id, user):
    """Bring a change set up to date with the live pages. Changes that don't touch each other are
    merged; the rest become conflicts for a person. Merged text is new text, so it has to be decided
    and approved again."""
    cs = store.get(cs_id)
    if cs["status"] not in ("proposed", "approved", "stale"):
        raise Refused(f"{cs_id} is {cs['status']}; only an open change set can be merged")
    if user["login"] == cs["created_by"]:
        raise Refused("the account that proposed a change can't review it")
    why = next((w for w in (item_block(user, cs, it) for it in accepted(cs)) if w), None)
    if why:
        raise Refused(why)
    now = {it["n"]: _current(wp, it) for it in accepted(cs)}
    out = {"merged": [], "conflicts": [], "already": []}
    with store.tx():
        cs = store.get(cs_id)
        for it in accepted(cs):
            if it["n"] not in now or it.get("conflict"):
                continue
            cur, modified = now[it["n"]]
            if cur == it["before"]:
                it["base_modified"] = modified
                continue
            if cur == it["after"]:
                _already(it)
                out["already"].append(it["n"])
                continue
            segs = M.merge(it["before"], it["after"], cur) if it["field"] == "content" else \
                [{"k": "conflict", "n": 0, "b": it["before"], "proposed": it["after"], "live": cur}]
            it["decision"] = None
            if M.conflicts(segs):
                it["conflict"] = {"live": cur, "modified": modified, "segments": segs}
                out["conflicts"].append(it["n"])
            else:
                _merged(it, M.resolve(segs, {}), cur, modified, segs)
                out["merged"].append(it["n"])
        if any(out.values()):
            cs["approvals"], cs["status"] = [], "proposed"
            cs["facts"] = guard.facts(cs["items"])
        elif cs["status"] == "stale":
            cs["approvals"], cs["status"] = [], "proposed"
        store.log(user["login"], "merged with the live page", set=cs_id, **out)
        store.save()
    return out


def _already(it):
    it["decision"], it["note"], it["already"] = "rejected", "The live page already says this", True


def _merged(it, text, live, modified, segs):
    it["merge"] = {"base": it["before"], "proposed": it["after"], "segments": segs}
    it["before"], it["after"], it["base_modified"], it["rev"] = live, text, modified, it.get("rev", 0) + 1
    it.pop("conflict", None)


def settle_conflict(store, wp, cs_id, n, user, choices):
    """A reviewer settles an edit's conflicts: conflict number -> live, proposed, both or {"text"}."""
    if not isinstance(choices, dict):
        raise ValueError("choices must map each conflict number to live, proposed, both or a text")
    art = _article(wp, _item(store.get(cs_id), n))
    with store.tx():
        cs = store.get(cs_id)
        it = _reviewable(cs, n, user)
        c = it.get("conflict")
        if not c:
            raise Refused(f"item {n} has no conflict")
        text = M.resolve(c["segments"], choices)
        if it["field"] == "content":
            what = active_html(c["live"], text)
            if what:
                raise Refused(f"the merged text adds {what}")
        elif text != c["live"] and it["field"] in CHECKERS:
            why = CHECKERS[it["field"]](text, it, art)
            if why:
                raise Refused(f"not saved: {why}")
        _merged(it, text, c["live"], c["modified"], c["segments"])
        it["merge"]["choices"] = {str(k): v for k, v in choices.items()}
        it["decision"], it["edited_by"] = "accepted", user["login"]
        if text == c["live"]:
            _already(it)
        cs["approvals"], cs["facts"] = [], guard.facts(cs["items"])
        store.log(user["login"], "settled a conflict", set=cs_id, item=n)
        store.save()
        return it


def follow_up(store, wp, cs_id, user):
    """Edits a release held back because their page had changed, as a new change set merged with it."""
    cs = store.get(cs_id)
    held = [it for it in cs["items"] if cs.get("verify", {}).get(str(it["n"]), {}).get("held")]
    if cs["status"] != "applied" or not held:
        raise Refused(f"{cs_id} has no held edits")
    if cs.get("followed_by"):
        raise Refused(f"the held edits are already in {cs['followed_by']}")
    keep = ("target", "field", "before", "after", "source", "risk", "finding", "reason", "base_modified")
    items = [{k: copy.deepcopy(it[k]) for k in keep} for it in held]
    with store.tx():
        new = _add_set(store, f"Held back from {cs_id}", cs["created_by"], items, [], exposed=cs.get("exposed", ()))
        store.get(cs_id)["followed_by"] = new["id"]
        store.save()
    merge_live(store, wp, new["id"], user)
    return store.get(new["id"])


@_tx
def reopen(store, cs_id, user):
    """Put a rolled-back, rejected or approved but unreleased change set back in review, with its
    decisions but no approvals."""
    cs = store.get(cs_id)
    if cs["status"] not in ("rolled_back", "rejected", "approved"):
        raise Refused(f"{cs_id} is {cs['status']}")
    why = next((w for w in (item_block(user, cs, it) for it in cs["items"]) if w), None)
    if why:
        raise Refused(why)
    cs["status"], cs["approvals"], cs["applied"] = "proposed", [], []
    for k in ("queued", "verify", "stored", "release", "rejected"):
        cs.pop(k, None)
    store.log(user["login"], "reopened", set=cs_id)
    store.save()
    return cs


# --- planted instructions ----------------------------------------------------------------

@_tx
def withhold(store, page, field, found, session, seq):
    """Record passages kept from the agent. Returns the ones to cut, each with its quarantine id."""
    cut = []
    for f in found:
        q = next((x for x in store.data["quarantine"] if x["page"]["id"] == page["id"] and x["text"] == f["text"]), None)
        if q is None:
            q = {"id": f"Q-{len(store.data['quarantine']) + 1}", "page": page, "field": field, "status": "open", "seen": [], **f}
            store.data["quarantine"].append(q)
            store.log("proofroom", "withheld planted instructions", quarantine=q["id"], page=page["id"])
        if q["status"] == "released":
            continue
        if not any(s["seq"] == seq for s in q["seen"]):
            q["seen"].append({"session": session, "seq": seq})
        cut.append((f["text"], q["id"]))
    return cut


def _held_text(store, qid, user):
    if not ({"editor", "administrator"} & set(user["roles"])):
        raise Refused("only an editor can clear planted instructions")
    q = next((x for x in store.data["quarantine"] if x["id"] == qid), None)
    if q is None:
        raise Refused(f"no quarantine entry {qid}")
    gone = q["status"] == "removing" and any(s["id"] == q["set"] and s["status"] in ("rejected", "rolled_back") for s in store.data["sets"])
    if q["status"] != "open" and not gone:
        raise Refused(f"{qid} is already settled")
    return q


@_tx
def release_text(store, qid, user):
    """A person says the passage is harmless; the agent may read it from now on."""
    q = _held_text(store, qid, user)
    q["status"], q["by"] = "released", user["login"]
    store.log(user["login"], "released withheld text", quarantine=qid)
    store.save()
    return q


def remove_text(store, wp, qid, user):
    """Propose cutting the passage from the page. It goes through review like every other edit."""
    q = _held_text(store, qid, user)
    if q["page"]["type"] not in ("post", "page"):
        raise Refused("this text is not in a post or page; edit it in WordPress")
    p = wp.get(_kind(q["page"]["type"]), q["page"]["id"])
    html = p["content"]["raw"]
    if q["text"] not in html:
        raise Refused("the passage is not in the page's content; edit it in WordPress")
    t = {"type": p["type"], "id": p["id"], "title": p["title"]["raw"], "link": p["link"], "author": p["author"]}
    with store.tx():
        cs = _add_set(store, f"Remove planted text: {t['title']}", "proofroom", [
            {"target": t, "field": "content", "before": html, "after": html.replace(q["text"], ""), "source": "code", "risk": "normal", "finding": None,
             "reason": "remove hidden text that gives orders to assistants" if q["where"] != "visible text" else "remove text that gives orders to assistants",
             "base_modified": p["modified"]}], [])
        q = _held_text(store, qid, user)
        q["status"], q["by"], q["set"] = "removing", user["login"], cs["id"]
        store.save()
    return cs


def apply(store, cs_id, wp_as_approver, user):
    """Write an approved change set with the approver's credentials.
    Every target is checked first: if anyone edited it since the proposal, nothing is written.
    Progress is saved after every write, so a crash can be resumed, and a write that fails puts back
    the ones before it."""
    cs = store.get(cs_id)
    if cs.get("queued"):
        raise Refused(f"{cs_id} is being released by the service")
    resume = cs["status"] == "applying"
    if cs["status"] != "approved" and not resume:
        raise Refused(f"{cs_id} is {cs['status']}; it must be approved first")
    if not any(a["by"] == user["login"] for a in cs["approvals"]):
        raise Refused("only the person who approved it can apply it")
    todo = accepted(cs)
    if not resume:
        for it in todo:
            if changed_since(wp_as_approver, it):
                mark_stale(store, cs_id, it, user["login"])
    _progress(store, cs_id, status="applying")
    done = []
    for it in todo:
        try:
            cur, _ = _current(wp_as_approver, it)
            if cur != it["after"]:
                if cur != it["before"]:
                    raise WPError(409, "changed", "someone edited it a moment ago")
                _write(wp_as_approver, it, it["after"])
            done.append(it)
            _progress(store, cs_id, applied=it["n"])
        except WPError as e:
            try:
                for x in reversed(done):
                    _write(wp_as_approver, x, x["before"])
            except WPError:
                _progress(store, cs_id, status="partial")
                raise Refused(f"item {it['n']} failed ({e.message}) and WordPress stopped answering before the earlier edits could be put "
                              "back; roll the change set back when the site is up") from None
            _progress(store, cs_id, status="approved", reset=True)
            raise Refused(f"item {it['n']} ({it['target']['title']}) failed: {e.message}. The edits before it were put back.") from None
    with store.tx():
        cs = store.get(cs_id)
        cs["status"] = "applied"
        store.log(user["login"], "applied", set=cs_id, items=len(todo))
        store.save()
        return cs


def _progress(store, cs_id, status=None, applied=None, reset=False):
    with store.tx():
        cs = store.get(cs_id)
        cs["status"] = status or cs["status"]
        if reset:
            cs["applied"] = []
        if applied and applied not in cs["applied"]:
            cs["applied"].append(applied)
        store.save()


def to_put_back(store, cs_id, wp_as_user):
    """The edits a rollback has to write, or Refused when a person has edited one of them since."""
    cs = store.get(cs_id)
    if cs["status"] not in ("applied", "partial"):
        raise Refused(f"{cs_id} is {cs['status']}; only applied change sets can be rolled back")
    done, todo = [it for it in cs["items"] if it["n"] in cs["applied"]], []
    for it in done:
        cur, _ = _current(wp_as_user, it)
        if cur == it["before"]:
            continue  # already back, for example after a rollback that was cut short
        if cur != it["after"]:
            raise Refused(f"item {it['n']} was edited again after this change; roll it back by hand from the revisions screen")
        todo.append(it)
    return todo


def rollback(store, cs_id, wp_as_user, user):
    for it in reversed(to_put_back(store, cs_id, wp_as_user)):
        _write(wp_as_user, it, it["before"])
    with store.tx():
        cs = store.get(cs_id)
        cs["status"] = "rolled_back"
        store.log(user["login"], "rolled back", set=cs_id)
        store.save()
        return cs


@_tx
def set_policy(store, user, protected=None, max_items=None, agent=None):
    if not ({"editor", "administrator"} & set(user["roles"])):
        raise Refused("only an editor can change the policy")
    pol = copy.deepcopy(store.data["policy"])  # stored only when every part of it is valid
    if protected is not None:
        if not isinstance(protected, (list, set, tuple)) or any(isinstance(x, bool) or not isinstance(x, int) for x in protected):
            raise Refused("protected must be a list of page ids")
        pol["protected"] = sorted(set(protected))
    if agent is not None:
        why = guard.check_policy(agent)
        if why:
            raise Refused(why)
        pol["agent"] = copy.deepcopy(agent)
    if max_items is not None:
        if isinstance(max_items, bool) or not isinstance(max_items, int) or not 1 <= max_items <= MAX_ITEMS:
            raise Refused(f"max edits per change set must be between 1 and {MAX_ITEMS}")
        pol["max_items"] = max_items
    store.data["policy"] = pol
    store.log(user["login"], "policy", protected=pol["protected"], max_items=pol["max_items"], agent=agent is not None)
    store.save()
    return pol


@_tx
def add_rule(store, user, rule, page_title=""):
    """A house rule, usually written while turning an edit down. It binds the agent, not people."""
    if not ({"editor", "administrator"} & set(user["roles"])):
        raise Refused("only an editor can write house rules")
    why = house.invalid(rule)
    if why:
        raise Refused(why)
    rules, lock, src = store.data["policy"]["house"], rule["kind"] == "lock", rule.get("from")
    new = {"kind": rule["kind"], "value": None if lock else " ".join(rule["value"].split()), "field": rule["field"] if lock else None,
           "page": rule.get("page"), "page_title": page_title if rule.get("page") is not None else None}
    same = lambda r: (r["kind"], r["field"], r["page"], r["value"] and house.plain(r["value"]))  # noqa: E731
    twin = next((r for r in rules if same(r) == same(new)), None)
    if twin:
        raise Refused(f"{twin['id']} already says this")
    if len(rules) >= house.MAX_RULES:
        raise Refused(f"{house.MAX_RULES} house rules is the most; remove one first")
    if src is not None:
        if not isinstance(src, dict):
            raise Refused("from must name a change set and an edit")
        src = {"set": store.get(src.get("set"))["id"], "n": _item(store.get(src.get("set")), src.get("n"))["n"]}
    pol = store.data["policy"]
    pol["house_n"] = pol.get("house_n", 0) + 1  # an id is never used twice
    new = {"id": f"R-{pol['house_n']}", **new, "why": str(rule.get("why") or "").strip()[:300], "by": user["login"], "from": src}
    rules.append(new)
    store.log(user["login"], "added house rule", rule=new["id"])
    store.save()
    return new


@_tx
def drop_rule(store, user, rid):
    if not ({"editor", "administrator"} & set(user["roles"])):
        raise Refused("only an editor can remove house rules")
    rules = store.data["policy"]["house"]
    old = next((r for r in rules if r["id"] == rid), None)
    if old is None:
        raise Refused(f"no house rule {rid}")
    rules.remove(old)
    store.log(user["login"], "removed house rule", rule=rid)
    store.save()
    return old
