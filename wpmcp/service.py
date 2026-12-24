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
- Nobody's work is overwritten: right before a write, and before a revert, the live value is compared
  with the one the editor saw. If someone changed it in between, the edit is held and left alone.
- Every write uses the approver's own WordPress credentials, as before; the agent's account is a
  Contributor and never writes.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import threading
import time

from . import audit as A
from . import changes as C
from .platform.adapters import Mock, SlackWebhook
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
    "errors.manage": ["Admin"], "settings.edit": ["Admin"], "worker.run": ["Editor", "Admin"],
    "records.read": ["Editor", "Admin"], "read": ["Editor", "Author", "Agent", "Admin"],
}
DEFAULT_SETTINGS = {"write_window": [19, 23], "verify": True, "max_attempts": 4, "notify_channel": "#web-content"}
ENV = {"WordPress REST": ["WP_URL", "WP_USER", "WP_APP_PASSWORD"], "Slack": ["SLACK_WEBHOOK_URL"], "Claude (MCP client)": ["(connects over stdio)"]}


def _int(lo, hi):
    return lambda v: isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi


VALID = {
    "write_window": (lambda v: isinstance(v, list) and len(v) == 2 and all(_int(0, 24)(x) for x in v) and v[0] < v[1], "two hours like [19, 23], the first earlier"),
    "verify": (lambda v: isinstance(v, bool), "true or false"),
    "max_attempts": (_int(1, 10), "a whole number from 1 to 10"),
    "notify_channel": (lambda v: isinstance(v, str) and bool(re.fullmatch(r"#[a-z0-9_-]{1,80}", v)), "a channel name like #web-content"),
}


def h(v):
    return hashlib.sha256(str(v).encode()).hexdigest()[:10]


class Service:
    def __init__(self, wp_url, creds, changes, store=None, redirects=None, users=None):
        """creds: login -> WordPress application password (in production, from your secret store)."""
        self.s = store or Store()
        self.audit = Audit(self.s)
        self.jobs = Jobs(self.s, self.audit, base_delay=60)
        self.users = users or USERS
        self.roles = Roles(self.users, PERMISSIONS)
        self.url, self.creds, self.cs, self.redirects = wp_url, creds, changes, redirects or {}
        self.adapters = {"WordPress REST": Mock("WordPress REST"), "Slack": SlackWebhook("Slack", ["SLACK_WEBHOOK_URL"]) if os.environ.get("SLACK_WEBHOOK_URL") else Mock("Slack"),
                         "Claude (MCP client)": Mock("Claude (MCP client)")}
        for k, v in DEFAULT_SETTINGS.items():
            if self.s.setting(k) is None:
                self.s.set_setting(k, v)
        self.jobs.handler("edit.write")(lambda p, j: self._write(p))
        self.jobs.handler("edit.verify")(lambda p, j: self._verify(p))
        self.jobs.handler("changeset.rollback")(lambda p, j: self._rollback(p))
        self.jobs.handler("site.audit")(lambda p, j: self._audit(p))
        self.jobs.handler("notify")(lambda p, j: self.adapters["Slack"].call("chat.postMessage", channel=self.s.setting("notify_channel"), text=p["text"]))

    def wp(self, login):
        if not self.creds.get(login):
            raise Permanent(f"no WordPress application password is configured for {login}")
        return WP(self.url, login, self.creds[login])

    def _role(self, user):
        return self.users.get(user, {}).get("role")

    def _require(self, user, perm):
        try:
            self.roles.require(user, perm)
        except Forbidden as e:
            self.audit.record(user, "refused", perm, {"why": str(e)}, self._role(user))
            raise

    def notify(self, text, key):
        self._enqueue("notify", {"text": text}, key)

    def _enqueue(self, kind, payload, key, delay=0.0):
        return self.jobs.enqueue(kind, payload, key=key, delay=delay, max_attempts=self.s.setting("max_attempts"))

    # ---------------------------------------------------------------- apply
    def delay_to_window(self):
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
            self.audit.record(user, "refused", "changeset.apply", {"why": why}, self._role(user))
            raise C.Refused(why)
        wp = self.wp(user)
        for it in C.accepted(cs):
            if C.changed_since(wp, it):
                self.audit.record(user, "changeset.stale", f"changeset:{cs_id}", {"item": it["n"]}, self._role(user))
                C.mark_stale(self.cs, cs_id, it, user, "queued")
        delay = self.delay_to_window()
        with self.cs.tx():
            cs = self.cs.get(cs_id)
            if cs["status"] != "approved":
                raise C.Refused(f"{cs_id} is {cs['status']}; it must be approved first")
            # The jobs go in first: if the process dies here, the same apply can be repeated and queues nothing twice.
            for it in C.accepted(cs):
                self._enqueue("edit.write", {"cs": cs_id, "n": it["n"], "user": user}, f"write:{cs_id}:{it['n']}:{h(it['after'])}", delay)
            cs["status"], cs["queued"] = "scheduled", {"by": user, "items": [it["n"] for it in C.accepted(cs)], "delay": delay}
            cs.setdefault("verify", {})
            self.cs.save()
        self.audit.record(user, "changeset.scheduled", f"changeset:{cs_id}", {"items": len(C.accepted(cs)), "wait_s": delay}, self._role(user))
        return {"queued": len(C.accepted(cs)), "wait_s": delay}

    def _item(self, cs, n):
        return next(x for x in cs["items"] if x["n"] == n)

    def _write(self, p):
        cs = self.cs.get(p["cs"])
        it = self._item(cs, p["n"])
        if "queued" not in cs:
            raise ConnectionError("the change set is still being queued")
        if it["n"] in cs["applied"] or str(it["n"]) in cs["verify"]:
            return {"skipped": "already settled"}
        self.adapters["WordPress REST"].call("write", target=it["target"]["id"], field=it["field"])
        wp = self.wp(p["user"])
        try:
            cur, _ = C._current(wp, it)
            if cur == it["after"]:
                stored = cur  # an earlier try got through before its answer was lost
            elif cur != it["before"]:
                return self._hold(p, it, "Someone edited this after it was approved, so nothing was written")
            else:
                stored = C._write(wp, it, it["after"])
        except WPError as e:
            if e.status in (400, 401, 403, 404):
                raise Permanent(str(e))
            raise ConnectionError(str(e))
        with self.cs.tx():
            cs = self.cs.get(p["cs"])
            cs["status"] = "applying"
            if it["n"] not in cs["applied"]:
                cs["applied"].append(it["n"])
            cs.setdefault("stored", {})[str(it["n"])] = stored
            self.cs.log(p["user"], "item applied", set=p["cs"], item=it["n"])
            self.cs.save()
        if self.s.setting("verify"):
            self._enqueue("edit.verify", p, f"verify:{p['cs']}:{it['n']}:{h(it['after'])}")
        else:
            self._settle(p["cs"], p["user"])
        return {"written": it["n"]}

    def _hold(self, p, it, why):
        self._record(p, it, {"ok": False, "held": True, "why": why})
        self.audit.record("system", "edit.held", f"changeset:{p['cs']}", {"item": it["n"]})
        self.notify(f"{p['cs']} item {it['n']} ({it['target']['title']}) was not written: the page changed after approval.", f"notify:held:{p['cs']}:{it['n']}")
        self._settle(p["cs"], p["user"])
        return {"held": it["n"]}

    def _record(self, p, it, result, undone=False):
        with self.cs.tx():
            cs = self.cs.get(p["cs"])
            cs["verify"][str(it["n"])] = result
            if undone and it["n"] in cs["applied"]:
                cs["applied"].remove(it["n"])
                self.cs.log("system", "item reverted", set=p["cs"], item=it["n"])
            self.cs.save()

    def _verify(self, p):
        cs = self.cs.get(p["cs"])
        it = self._item(cs, p["n"])
        wp = self.wp(p["user"])
        try:
            cur, _ = C._current(wp, it)
            stored = cs.get("stored", {}).get(str(it["n"]), it["after"])
            if cur == it["after"]:
                result = {"ok": True}
            elif cur == stored:
                C._write(wp, it, it["before"])
                result = {"ok": False, "stored": cur, "why": "WordPress stored a different value than the one approved, so this edit was reverted"}
            elif cur == it["before"]:
                result = {"ok": False, "stored": stored, "why": "WordPress stored a different value than the one approved, so this edit was reverted"}
            else:
                result = {"ok": True, "edited_since": True}  # a person is already working on it; their text stays
        except WPError as e:
            raise ConnectionError(str(e))
        self._record(p, it, result, undone=not result["ok"])
        if not result["ok"]:
            self.audit.record("system", "edit.reverted", f"changeset:{p['cs']}", {"item": it["n"], "stored": h(result["stored"]), "approved": h(it["after"])})
            self.notify(f"{p['cs']} item {it['n']} ({it['target']['title']}) was reverted: WordPress saved something other than the approved text.",
                        f"notify:revert:{p['cs']}:{it['n']}")
        self._settle(p["cs"], p["user"])
        return result

    def _settle(self, cs_id, user):
        with self.cs.tx():
            cs = self.cs.get(cs_id)
            done = set(cs["applied"]) | {int(n) for n, v in cs["verify"].items() if not v["ok"]}
            if not set(cs["queued"]["items"]) <= done or cs["status"] == "applied":
                return
            cs["status"] = "applied"
            self.cs.log(user, "applied", set=cs["id"], items=len(cs["applied"]))
            self.cs.save()
            bad = [n for n, v in cs["verify"].items() if not v["ok"]]
        self.audit.record(user, "changeset.applied", f"changeset:{cs_id}", {"applied": len(cs["applied"]), "reverted": bad}, self._role(user))

    def rollback(self, user, cs_id):
        self._require(user, "changeset.rollback")
        if self.cs.get(cs_id)["status"] != "applied":
            raise C.Refused(f"{cs_id} is {self.cs.get(cs_id)['status']}; only applied change sets can be rolled back")
        return self._enqueue("changeset.rollback", {"cs": cs_id, "user": user}, f"rollback:{cs_id}")

    def _rollback(self, p):
        try:
            C.rollback(self.cs, p["cs"], self.wp(p["user"]), {"login": p["user"]})
        except C.Refused as e:
            raise Permanent(str(e))
        except WPError as e:
            raise ConnectionError(str(e))
        self.audit.record(p["user"], "changeset.rolled_back", f"changeset:{p['cs']}", None, self._role(p["user"]))
        return {"rolled_back": p["cs"]}

    # ---------------------------------------------------------------- nightly audit
    def run_audit(self, user, day):
        self._require(user, "audit.run")
        return self._enqueue("site.audit", {"day": day, "user": user}, f"audit:{day}")

    def _audit(self, p):
        login = p.get("user")
        if not self.creds.get(login):  # an admin of this service may have no WordPress login of their own
            login = next((u for u in self.users if self._role(u) == "Editor" and self.creds.get(u)), login)
        wp = self.wp(login)
        try:
            posts, pages, media = wp.list("posts"), wp.list("pages"), wp.media()
        except WPError as e:
            raise ConnectionError(str(e))
        found = A.audit(posts, pages, media, self.redirects, time.gmtime(self.s.clock()).tm_year)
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
        ok, want = VALID[k]
        if not ok(v):
            raise ValueError(f"{k} must be {want}")
        old = self.s.setting(k)
        self.s.set_setting(k, v)
        self.audit.record(user, "setting.changed", f"setting:{k}", {"from": old, "to": v}, self._role(user))

    def integrations(self):
        return [dict(a.status(), env=ENV[k]) for k, a in self.adapters.items()]


class Worker:
    """Runs due jobs in a background thread. stop() lets the job in hand finish."""

    def __init__(self, svc, interval=5.0):
        self.svc, self.interval, self._stop = svc, interval, threading.Event()
        self.thread = threading.Thread(target=self._loop, name="proofroom-worker", daemon=True)

    def _loop(self):
        while not self._stop.is_set():
            try:
                while not self._stop.is_set() and self.svc.jobs.run_due(limit=1):
                    pass
            except Exception:  # noqa: BLE001 - a full disk or locked file must not end the worker
                log.exception("worker error")
            self._stop.wait(self.interval)

    def start(self):
        self.thread.start()
        return self

    def alive(self):
        return self.thread.is_alive()

    def stop(self, timeout=30):
        self._stop.set()
        self.thread.join(timeout)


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
