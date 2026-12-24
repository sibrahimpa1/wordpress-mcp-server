"""Change sets: proposed edits with before/after, approved by a person, applied
with that person's own WordPress permissions, and reversible.

Claude proposes through MCP and never applies. Its WordPress user is a
Contributor, so even a bug here could not push edits to other people's posts:
the approver's application password does the writing.
"""
import json
import os
import re
import threading
from contextlib import contextmanager
from pathlib import Path

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows: one process at a time
    fcntl = None

from . import audit as A
from . import drafts
from .wp import WPError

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
        self.data["log"].append({"seq": len(self.data["log"]) + 1, "who": who, "what": what, **kw})


def _tx(fn):
    def run(store, *a, **kw):
        with store.tx():
            return fn(store, *a, **kw)
    run.__name__, run.__doc__ = fn.__name__, fn.__doc__
    return run


ACTIVE = [
    ("a script", r"<\s*script\b"), ("an embedded frame", r"<\s*(?:iframe|object|embed|frame)\b"), ("a form", r"<\s*(?:form|input|button)\b"),
    ("an event handler", r"<[^>]*\son[a-z]+\s*="), ("a script link", r"(?:href|src|action)\s*=\s*[\"']?\s*(?:javascript|vbscript|data)\s*:"),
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
    return None


def _entities(h):
    from html import unescape
    # entities inside a tag are decoded by the browser (href="java&#115;cript:"), text is not
    return re.sub(r"<[^>]*>", lambda m: unescape(m.group(0)).replace("\t", "").replace("\n", " "), h)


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


def _open_twin(store, items):
    """The change set that already holds all of these edits and still waits, if there is one."""
    key = lambda it: (it["target"]["type"], it["target"]["id"], it["field"], it["after"])  # noqa: E731
    want = {key(it) for it in items}
    for s in store.data["sets"]:
        if s["status"] in ("proposed", "approved", "scheduled", "applying") and want <= {key(it) for it in s["items"]}:
            return s["id"]
    return None


def _add_set(store, title, who, items, skipped):
    with store.tx():
        twin = _open_twin(store, items)
        if twin:
            raise Refused(f"{twin} already proposes these edits and is still open")
        for n, it in enumerate(items, 1):
            assert it["field"] in ALLOWED_FIELDS
            it["n"] = n
        cs = {"id": f"CS-{len(store.data['sets']) + 1}", "title": title, "status": "proposed", "created_by": who,
              "items": items, "skipped": skipped, "approvals": [], "applied": [],
              "risk": "high" if any(i["risk"] == "high" for i in items) else "normal"}
        store.data["sets"].append(cs)
        store.log(who, "proposed", set=cs["id"], items=len(items))
        store.save()
        return cs


def propose(store, wp, findings, title, ids=None, who="claude-mcp"):
    items, skipped = fix_items(wp, findings, ids, store.refresh()["policy"])
    if not items:
        raise Refused("nothing to propose: " + "; ".join(s["reason"] for s in skipped) if skipped else "no fixable findings")
    limit = min(MAX_ITEMS, store.data["policy"].get("max_items", MAX_ITEMS))
    if len(items) > limit:
        raise Refused(f"{len(items)} edits is more than the {limit} allowed in one change set; split it")
    return _add_set(store, title, who, items, skipped)


def edit_proposal(store, wp, kind, pid, fields, reason, who="claude-mcp"):
    """A free-form edit Claude suggests (e.g. rewrite a paragraph). Still only a proposal."""
    bad = set(fields) - {"title", "content", "meta._seo_description"}
    if bad:
        raise Refused(f"these fields can't be changed through MCP: {', '.join(sorted(bad))}")
    if pid in store.refresh()["policy"].get("protected", []):
        raise Refused("protected page: the policy says Claude may not propose edits here")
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
    return _add_set(store, f"Edit: {t['title']}", who, items, [])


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


@_tx
def decide_item(store, cs_id, n, user, decision, note=""):
    """A reviewer accepts or rejects one edit. Rejected edits and their notes go back to Claude."""
    if decision not in ("accepted", "rejected", None):
        raise ValueError("decision must be accepted, rejected or empty")
    it = _reviewable(store.get(cs_id), n, user)
    it["decision"], it["note"] = decision, note
    store.log(user["login"], f"item {decision or 'reset'}", set=cs_id, item=n, note=note)
    store.save()
    return it


CHECKERS = {"alt_text": lambda v, it, art: drafts.check_alt(v), "meta._seo_description": lambda v, it, art: drafts.check_meta(v, art),
            "title": lambda v, it, art: drafts.check_title(v, it["before"])}


def revise_item(store, wp, cs_id, n, user, value):
    """A reviewer rewrites Claude's draft. The same checks run on the reviewer's text."""
    it = _reviewable(store.get(cs_id), n, user)
    if it["field"] not in CHECKERS:
        raise Refused("only alt text, titles and meta descriptions can be rewritten here; edit content in WordPress")
    art = "" if it["target"]["type"] == "media" else A.text_of(wp.get(_kind(it["target"]["type"]), it["target"]["id"])["content"]["raw"])
    why = CHECKERS[it["field"]](value, it, art)
    if why:
        raise Refused(f"not saved: {why}")
    with store.tx():
        it = _reviewable(store.get(cs_id), n, user)
        it.setdefault("claude_draft", it["after"])
        it["after"], it["edited_by"], it["decision"] = value, user["login"], "accepted"
        store.log(user["login"], "item rewritten", set=cs_id, item=n)
        store.save()
        return it


@_tx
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


def rollback(store, cs_id, wp_as_user, user):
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
    for it in reversed(todo):
        _write(wp_as_user, it, it["before"])
    with store.tx():
        cs = store.get(cs_id)
        cs["status"] = "rolled_back"
        store.log(user["login"], "rolled back", set=cs_id)
        store.save()
        return cs


@_tx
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
