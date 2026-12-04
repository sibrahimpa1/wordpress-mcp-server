"""The service around the MCP server: applying, verifying and rolling back change sets, and a
nightly site audit, as background jobs with roles and a hash-chained audit log.

- Applying is one job per accepted edit, keyed by change set, edit and the approved text, so a
  retried or repeated apply writes nothing twice. Writes wait for the site's write window (by
  default the evening, outside shop hours); a WordPress 503 or 429 retries with backoff.
- After each write a verify job reads the post back. If WordPress stored something other than
  what the editor approved (a plugin trimmed it, a filter stripped markup), that edit is reverted
  on its own and the editor is told why. The rest of the change set stays applied.
- The nightly audit scores site health, keeps the history, and reports findings that are new
  since the night before.
- Every write uses the approver's own WordPress credentials, as before; the agent's account is a
  Contributor and never writes.
"""
from __future__ import annotations

import hashlib
import logging

from . import audit as A
from . import changes as C
from .platform.adapters import Mock
from .platform.audit import Audit
from .platform.auth import Forbidden, Roles
from .platform.jobs import Jobs, Permanent
from .platform.store import Store
from .wp import WP, WPError

log = logging.getLogger("wpmcp")

USERS = {"mara": {"name": "Mara Lind", "role": "Editor"}, "ivo": {"name": "Ivo Berg", "role": "Author"},
         "claude-mcp": {"name": "Claude (MCP)", "role": "Agent"}, "nadia": {"name": "Nadia Sato", "role": "Admin"}}
PERMISSIONS = {
    "changeset.apply": ["Editor", "Author"], "changeset.rollback": ["Editor"], "audit.run": ["Editor", "Admin"],
    "errors.manage": ["Admin"], "settings.edit": ["Admin"], "read": ["Editor", "Author", "Agent", "Admin"],
}
DEFAULT_SETTINGS = {"write_window": [19, 23], "verify": True, "max_attempts": 4, "notify_channel": "#web-content"}
ENV = {"WordPress REST": ["WP_URL", "WP_USER", "WP_APP_PASSWORD"], "Slack": ["SLACK_WEBHOOK_URL"], "Claude (MCP client)": ["(connects over stdio)"]}


def h(v):
    return hashlib.sha256(str(v).encode()).hexdigest()[:10]


class Service:
    def __init__(self, wp_url, creds, changes, store=None, redirects=None):
        """creds: login -> WordPress application password (in production, from your secret store)."""
        self.s = store or Store()
        self.audit = Audit(self.s)
        self.jobs = Jobs(self.s, self.audit, base_delay=60)
        self.roles = Roles(USERS, PERMISSIONS)
        self.url, self.creds, self.cs, self.redirects = wp_url, creds, changes, redirects or {}
        self.adapters = {"WordPress REST": Mock("WordPress REST"), "Slack": Mock("Slack"), "Claude (MCP client)": Mock("Claude (MCP client)")}
        for k, v in DEFAULT_SETTINGS.items():
            if self.s.setting(k) is None:
                self.s.set_setting(k, v)
        self.jobs.handler("edit.write")(lambda p, j: self._write(p))
        self.jobs.handler("edit.verify")(lambda p, j: self._verify(p))
        self.jobs.handler("changeset.rollback")(lambda p, j: self._rollback(p))
        self.jobs.handler("site.audit")(lambda p, j: self._audit(p))
        self.jobs.handler("notify")(lambda p, j: self.adapters["Slack"].call("chat.postMessage", channel=self.s.setting("notify_channel"), text=p["text"]))

    def wp(self, login):
        return WP(self.url, login, self.creds[login])

    def _require(self, user, perm):
        try:
            self.roles.require(user, perm)
        except Forbidden as e:
            self.audit.record(user, "refused", perm, {"why": str(e)}, USERS.get(user, {}).get("role"))
            raise

    def notify(self, text, key):
        self.jobs.enqueue("notify", {"text": text}, key=key)

    # ---------------------------------------------------------------- apply
    def delay_to_window(self):
        import time
        start, end = self.s.setting("write_window")
        now = self.s.clock()
        hour = time.gmtime(now).tm_hour + time.gmtime(now).tm_min / 60
        if start <= hour < end:
            return 0.0
        wait = (start - hour) % 24
        return round(wait * 3600 - time.gmtime(now).tm_sec, 0)

    def apply(self, user, cs_id):
        """Queue the approved edits. Checks first, like a direct apply: approved, by this person, and
        nothing edited since the proposal; otherwise nothing is queued."""
        self._require(user, "changeset.apply")
        cs = self.cs.get(cs_id)
        why = (f"{cs_id} is {cs['status']}; it must be approved first" if cs["status"] != "approved" else
               "only the person who approved it can apply it" if not any(a["by"] == user for a in cs["approvals"]) else None)
        if why:
            self.audit.record(user, "refused", "changeset.apply", {"why": why}, USERS[user]["role"])
            raise C.Refused(why)
        wp = self.wp(user)
        for it in C.accepted(cs):
            cur, modified = C._current(wp, it)
            if cur != it["before"] or (it["base_modified"] and modified != it["base_modified"]):
                cs["status"] = "stale"
                self.cs.log(user, "stale", set=cs_id, item=it["n"])
                self.cs.save()
                self.audit.record(user, "changeset.stale", f"changeset:{cs_id}", {"item": it["n"]}, USERS[user]["role"])
                raise C.Refused(f"item {it['n']} ({it['target']['title']}) changed after the proposal; nothing was queued.")
        delay = self.delay_to_window()
        cs["status"], cs["queued"] = "scheduled", {"by": user, "items": [it["n"] for it in C.accepted(cs)], "delay": delay}
        cs.setdefault("verify", {})
        self.cs.save()
        for it in C.accepted(cs):
            self.jobs.enqueue("edit.write", {"cs": cs_id, "n": it["n"], "user": user}, key=f"write:{cs_id}:{it['n']}:{h(it['after'])}", delay=delay)
        self.audit.record(user, "changeset.scheduled", f"changeset:{cs_id}", {"items": len(C.accepted(cs)), "wait_s": delay}, USERS[user]["role"])
        return {"queued": len(C.accepted(cs)), "wait_s": delay}

    def _item(self, cs, n):
        return next(x for x in cs["items"] if x["n"] == n)

    def _write(self, p):
        cs = self.cs.get(p["cs"])
        it = self._item(cs, p["n"])
        if it["n"] in cs["applied"]:
            return {"skipped": "already written"}
        self.adapters["WordPress REST"].call("write", target=it["target"]["id"], field=it["field"])
        try:
            C._write(self.wp(p["user"]), it, it["after"])
        except WPError as e:
            if e.status in (401, 403, 404, 400):
                raise Permanent(str(e))
            raise ConnectionError(str(e))
        cs["status"] = "applying"
        cs["applied"].append(it["n"])
        self.cs.log(p["user"], "item applied", set=p["cs"], item=it["n"])
        self.cs.save()
        if self.s.setting("verify"):
            self.jobs.enqueue("edit.verify", p, key=f"verify:{p['cs']}:{it['n']}:{h(it['after'])}")
        else:
            self._settle(cs, p["user"])
        return {"written": it["n"]}

    def _verify(self, p):
        cs = self.cs.get(p["cs"])
        it = self._item(cs, p["n"])
        cur, _ = C._current(self.wp(p["user"]), it)
        if cur == it["after"]:
            cs["verify"][str(it["n"])] = {"ok": True}
        else:
            C._write(self.wp(p["user"]), it, it["before"])
            cs["applied"].remove(it["n"])
            cs["verify"][str(it["n"])] = {"ok": False, "stored": cur, "why": "WordPress stored a different value than the one approved, so this edit was reverted"}
            self.cs.log("system", "item reverted", set=p["cs"], item=it["n"])
            self.audit.record("system", "edit.reverted", f"changeset:{p['cs']}", {"item": it["n"], "stored": h(cur), "approved": h(it["after"])})
            self.notify(f"{p['cs']} item {it['n']} ({it['target']['title']}) was reverted: WordPress saved something other than the approved text.",
                        f"notify:revert:{p['cs']}:{it['n']}")
        self.cs.save()
        self._settle(cs, p["user"])
        return cs["verify"][str(it["n"])]

    def _settle(self, cs, user):
        done = set(cs["applied"]) | {int(n) for n, v in cs["verify"].items() if not v["ok"]}
        if set(cs["queued"]["items"]) <= done and cs["status"] != "applied":
            cs["status"] = "applied"
            self.cs.log(user, "applied", set=cs["id"], items=len(cs["applied"]))
            self.cs.save()
            bad = [n for n, v in cs["verify"].items() if not v["ok"]]
            self.audit.record(user, "changeset.applied", f"changeset:{cs['id']}", {"applied": len(cs["applied"]), "reverted": bad}, USERS[user]["role"])

    def rollback(self, user, cs_id):
        self._require(user, "changeset.rollback")
        return self.jobs.enqueue("changeset.rollback", {"cs": cs_id, "user": user}, key=f"rollback:{cs_id}")

    def _rollback(self, p):
        try:
            C.rollback(self.cs, p["cs"], self.wp(p["user"]), {"login": p["user"]})
        except C.Refused as e:
            raise Permanent(str(e))
        self.audit.record(p["user"], "changeset.rolled_back", f"changeset:{p['cs']}", None, USERS[p["user"]]["role"])
        return {"rolled_back": p["cs"]}

    # ---------------------------------------------------------------- nightly audit
    def run_audit(self, user, day):
        self._require(user, "audit.run")
        return self.jobs.enqueue("site.audit", {"day": day}, key=f"audit:{day}")

    def _audit(self, p):
        wp = self.wp("mara")
        posts, pages = wp.list("posts"), wp.list("pages")
        found = A.audit(posts, pages, wp.media(), self.redirects)
        score = A.score(found, len(posts) + len(pages))
        keys = sorted({f"{f['check']}:{f.get('target', {}).get('id', f.get('id', ''))}" for f in found})
        prev = self.s.list("health", limit=1000)
        before = set(prev[-1]["keys"]) if prev else set(keys)
        new, fixed = sorted(set(keys) - before), sorted(before - set(keys))
        self.s.put("health", p["day"], {"day": p["day"], "score": score, "findings": len(found), "keys": keys, "new": new, "fixed": fixed}, status="done")
        if new:
            self.notify(f"Site audit {p['day']}: health {score}, {len(new)} new finding(s).", f"notify:audit:{p['day']}")
        log.info("site audited", extra={"ctx": {"day": p["day"], "score": score, "new": len(new), "fixed": len(fixed)}})
        return {"score": score, "new": len(new), "fixed": len(fixed)}

    # ---------------------------------------------------------------- admin
    def error_action(self, user, job_id, what):
        self._require(user, "errors.manage")
        (self.jobs.retry if what == "retry" else self.jobs.drop)(job_id, user)

    def update_setting(self, user, k, v):
        self._require(user, "settings.edit")
        if k not in DEFAULT_SETTINGS:
            raise KeyError(k)
        old = self.s.setting(k)
        self.s.set_setting(k, v)
        self.audit.record(user, "setting.changed", f"setting:{k}", {"from": old, "to": v}, USERS[user]["role"])

    def integrations(self):
        return [dict(a.status(), env=ENV[k]) for k, a in self.adapters.items()]


def demo_run(session=None):
    """After the recorded Claude session: the nightly audit, Mara's review (eight accepted, one
    rewritten, one rejected), approval at 14:10 with writes held for the 19:00 window, a WordPress
    503 on the first write that retries, an SEO plugin that trims one meta description so verify
    reverts that edit alone, the next night's audit showing what changed, and roles refused."""
    import calendar

    from .__main__ import session as run_session
    from .fixture import REDIRECTS, USERS as WPUSERS
    from .platform import logs
    logs.setup()
    s = session or run_session()
    site = s["site"]
    clock = [float(calendar.timegm((2026, 11, 26, 2, 0, 0)))]
    store = C.Store(s["store"])
    svc = Service(s["url"], {k: v[0] for k, v in WPUSERS.items()}, store, Store(clock=lambda: clock[0]), REDIRECTS)
    tick = lambda sec: clock.__setitem__(0, clock[0] + sec)  # noqa: E731

    def attempt(fn, *a):
        try:
            return fn(*a)
        except (Forbidden, C.Refused, ValueError, KeyError) as e:
            log.info("refused", extra={"ctx": {"action": fn.__name__, "why": str(e)}})

    def drain():
        for _ in range(8):
            svc.jobs.run_due()
            tick(120)

    svc.run_audit("mara", "2026-11-26")
    drain()
    tick(12 * 3600)                                                  # 14:10
    mara = dict(svc.wp("mara").me(), login="mara")
    cs = store.data["sets"][0]["id"]
    for it in store.data["sets"][0]["items"]:
        if it["n"] == 4:
            C.decide_item(store, cs, 4, mara, "rejected", "The returns page must stay in search.")
        elif it["n"] == 9:
            C.revise_item(store, svc.wp("mara"), cs, 9, mara, "Ultralight Backpacking Kit: What We Actually Carry")
        else:
            C.decide_item(store, cs, it["n"], mara, "accepted")
    C.approve(store, cs, mara, "Checked the diffs; item 4 stays out.")
    attempt(svc.apply, "ivo", cs)                                    # not the approver
    attempt(svc.apply, "claude-mcp", cs)                             # the agent never applies
    svc.apply("mara", cs)
    attempt(svc.apply, "mara", cs)                                   # double click: already scheduled

    orig = site.update                                               # an SEO plugin trims long meta descriptions on save
    def trimmed(pid, body, user):
        meta = body.get("meta", {})
        if len(meta.get("_seo_description", "")) > 105:
            body = dict(body, meta=dict(meta, _seo_description=meta["_seo_description"][:102].rstrip() + "..."))
        return orig(pid, body, user)
    site.update = trimmed
    svc.adapters["WordPress REST"].fail_next(1, ConnectionError("503 Service Unavailable: the host is restarting PHP"))
    drain()
    tick(5 * 3600)                                                   # 19:00 window opens
    drain()
    drain()
    tick(7 * 3600)
    svc.run_audit("nadia", "2026-11-27")
    drain()
    attempt(svc.rollback, "ivo", cs)
    attempt(svc.update_setting, "mara", "write_window", [18, 23])
    svc.update_setting("nadia", "write_window", [18, 23])
    s["server"].shutdown()
    return svc, store
