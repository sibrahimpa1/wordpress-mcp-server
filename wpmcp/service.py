"""The service around the MCP server: releases, their health checks and rollback, and a nightly
site audit, as background jobs with roles and a hash-chained audit log.

- A release takes one or more approved change sets and writes them in waves (release.py), one job
  per edit, each keyed by release, edit and the approved text, so a retry writes nothing twice. It
  waits for the site's write window; a WordPress 503 or 429 retries with backoff.
- After every wave the public pages it touched are fetched and compared with how they were before
  the release. If one got worse, or a write fails for good, the whole release is put back.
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
from . import impact as I
from . import release as R
from .platform.adapters import Mock, SlackWebhook
from .platform.audit import Audit
from .platform.auth import Forbidden, Roles
from .platform.jobs import Jobs, Permanent
from .platform.store import Store
from .wp import WP, WPError

log = logging.getLogger("wpmcp")

USERS = {"mara": {"name": "Mara Lind", "role": "Editor"}, "ivo": {"name": "Ivo Berg", "role": "Author"},
         "site-agent": {"name": "MCP agent", "role": "Agent"}, "nadia": {"name": "Nadia Sato", "role": "Admin"}}
PERMISSIONS = {
    "changeset.apply": ["Editor", "Author"], "changeset.rollback": ["Editor"], "release.now": ["Editor"], "release.cancel": ["Editor", "Admin"], "audit.run": ["Editor", "Admin"],
    "review": ["Editor", "Author", "Admin"], "policy.edit": ["Editor", "Admin"],
    "errors.manage": ["Admin"], "settings.edit": ["Admin"], "worker.run": ["Editor", "Admin"],
    "records.read": ["Editor", "Admin"], "read": ["Editor", "Author", "Agent", "Admin"],
}
DEFAULT_SETTINGS = {"write_window": [19, 23], "wave_size": 3, "verify": True, "max_attempts": 4, "notify_channel": "#web-content"}
ENV = {"WordPress REST": ["WP_URL", "WP_USER", "WP_APP_PASSWORD"], "Slack": ["SLACK_WEBHOOK_URL"], "MCP client": ["(connects over stdio)"]}


def _int(lo, hi):
    return lambda v: isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi


VALID = {
    "write_window": (lambda v: isinstance(v, list) and len(v) == 2 and all(_int(0, 24)(x) for x in v) and v[0] < v[1], "two hours like [19, 23], the first earlier"),
    "wave_size": (_int(1, 25), "a whole number from 1 to 25"),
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
                         "MCP client": Mock("MCP client")}
        for k, v in DEFAULT_SETTINGS.items():
            if self.s.setting(k) is None:
                self.s.set_setting(k, v)
        self.jobs.on_dead = self._on_dead
        self._night = None
        self._open = {}  # path -> (opens, when it was asked)
        self.jobs.handler("release.start")(lambda p, j: self._start(p))
        self.jobs.handler("release.check")(lambda p, j: self._check(p))
        self.jobs.handler("release.undo")(lambda p, j: self._undo(p))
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

    def apply(self, user, cs_id, now=False):
        """Release one change set."""
        return self.release(user, [cs_id], now)

    def preview(self, wp, cs_ids):
        """The waves, and what the whole bundle does to the site. Writes nothing."""
        edits = [dict(it, cs=c) for c in cs_ids for it in C.accepted(self.cs.get(c)) if not it.get("conflict")]
        posts, pages, media = wp.list("posts"), wp.list("pages"), wp.media()
        live = self.open_paths(wp, posts, pages, edits)
        return {"waves": R.plan(edits, posts, pages, self.s.setting("wave_size")),
                "impact": I.impact(posts, pages, media, edits, self.redirects, time.gmtime(self.s.clock()).tm_year, live)}

    def open_paths(self, wp, posts, pages, edits=()):
        """Linked addresses that are not posts or pages but do open. Asked at most every ten minutes."""
        home = {i["id"]: i["link"] for i in posts + pages}
        more = [(e["after"], home[e["target"]["id"]]) for e in edits if e["field"] == "content" and e["target"]["id"] in home]
        return A.open_paths(wp, A.unlisted(posts, pages, more), self._open, self.s.clock())

    def release(self, user, cs_ids, now=False):
        """Queue approved change sets as one release. Checks first: approved, by this person, no two
        change sets writing the same field, and nothing edited since the review; otherwise nothing is queued."""
        self._require(user, "changeset.apply")
        if now:
            self._require(user, "release.now")
        if not cs_ids or len(set(cs_ids)) != len(cs_ids):
            raise ValueError("name one or more different change sets")

        def refuse(why):
            self.audit.record(user, "refused", "changeset.apply", {"why": why}, self._role(user))
            raise C.Refused(why)

        seen = {}
        for c in cs_ids:
            cs = self.cs.get(c)
            if cs["status"] != "approved":
                refuse(f"{c} is {cs['status']}; it must be approved first")
            if not any(a["by"] == user for a in cs["approvals"]):
                refuse("only the person who approved it can apply it")
            for it in C.accepted(cs):
                k = (it["target"]["type"], it["target"]["id"], it["field"])
                if k in seen:
                    refuse(f"{seen[k]} and {c} both change the {it['field'].split('_')[-1]} of {it['target']['title']}; release one, then merge the other")
                seen[k] = c
        wp = self.wp(user)
        for c in cs_ids:
            for it in C.accepted(self.cs.get(c)):
                if C.changed_since(wp, it):
                    self.audit.record(user, "changeset.stale", f"changeset:{c}", {"item": it["n"]}, self._role(user))
                    C.mark_stale(self.cs, c, it, user, "queued")
        plan = self.preview(wp, cs_ids)
        delay = 0.0 if now else self.delay_to_window()
        with self.cs.tx():
            for c in cs_ids:
                if self.cs.get(c)["status"] != "approved":
                    raise C.Refused(f"{c} is {self.cs.get(c)['status']}; it must be approved first")
            # A release that was recorded but never marked on its change sets (the process died here) is reused.
            old = self.s.list("releases", "scheduled")
            rid = next((x["id"] for x in old if x["sets"] == cs_ids), None) or f"R-{sum(self.s.counts('releases').values()) + 1}"
            total = 0
            self.s.put("releases", rid, {"id": rid, "by": user, "sets": cs_ids, "waves": plan["waves"], "impact": plan["impact"], "wave": 0, "delay": delay, "now": bool(now),
                                         "due": self.s.clock() + delay, "baseline": {}, "events": [], "why": None}, "scheduled")
            for c in cs_ids:
                cs = self.cs.get(c)
                n = [it["n"] for it in C.accepted(cs)]
                total += len(n)
                cs.update(status="scheduled", release=rid, queued={"by": user, "items": n, "delay": delay}, verify={}, stored={}, applied=[])
            self.cs.save()
            self._enqueue("release.start", {"rel": rid}, f"start:{rid}", delay)
        for c in cs_ids:
            self.audit.record(user, "changeset.scheduled", f"changeset:{c}", {"items": len(self.cs.get(c)["queued"]["items"]), "release": rid, "wait_s": delay}, self._role(user))
        return {"release": rid, "queued": total, "wait_s": delay, "waves": len(plan["waves"])}

    def cancel(self, user, rid):
        """Call off a release that has not started. Its change sets stay approved."""
        self._require(user, "release.cancel")
        with self.cs.tx():
            rel = self._rel(rid)
            if rel["_status"] != "scheduled":
                raise C.Refused(f"{rid} is {rel['_status'].replace('_', ' ')}; only a waiting release can be cancelled")
            self._save_rel(rel, "cancelled")
            for c in rel["sets"]:
                cs = self.cs.get(c)
                if cs.get("release") == rid:
                    cs["status"] = "approved"
                    for k in ("queued", "release", "verify", "stored"):
                        cs.pop(k, None)
            self.cs.log(user, "release cancelled", release=rid)
            self.cs.save()
        self.audit.record(user, "release.cancelled", f"release:{rid}", None, self._role(user))
        return self._rel(rid)

    # ---------------------------------------------------------------- one release, wave by wave
    def _rel(self, rid):
        rel = self.s.get("releases", rid)
        if rel is None:
            raise KeyError(rid)
        return rel

    def _save_rel(self, rel, status=None):
        status = status or rel["_status"]
        self.s.put("releases", rel["id"], {k: v for k, v in rel.items() if not k.startswith("_")}, status, expect_version=rel["_version"])
        rel["_status"], rel["_version"] = status, rel["_version"] + 1

    def _event(self, rid, what, status=None, **kw):
        """Add a line to the release's record. All release state changes happen under the store lock."""
        with self.cs.tx():
            rel = self._rel(rid)
            rel["events"].append({"at": self.s.clock(), "wave": rel["wave"], "what": what, **kw})
            self._save_rel(rel, status)
            return rel

    def _pages(self, rel, upto):
        return sorted({n["page"] for w in rel["waves"][:upto + 1] for n in w})

    def _probe(self, wp, page):
        for kind in ("posts", "pages"):
            try:
                return R.read_page(*wp.public(A.path_of(wp.get(kind, page))))
            except WPError as e:
                if e.status != 404:
                    raise ConnectionError(str(e))
        return {"status": 404, "h1": 0, "noindex": False, "words": 0, "error": False}

    def _start(self, p):
        rel = self._rel(p["rel"])
        if rel["_status"] not in ("scheduled", "running"):
            return {"skipped": rel["_status"]}
        late = 0.0 if rel.get("now") or rel["_status"] == "running" else self.delay_to_window()
        if late:  # the service was down when the window was open
            with self.cs.tx():
                rel = self._rel(p["rel"])
                rel["due"] = self.s.clock() + late
                self._save_rel(rel)
            self._enqueue("release.start", p, f"start:{p['rel']}:{int(rel['due'])}", late)
            return {"waits": late}
        wp = self.wp(rel["by"])
        base = {str(x): self._probe(wp, x) for x in self._pages(rel, len(rel["waves"]))}
        with self.cs.tx():
            rel = self._rel(p["rel"])
            if rel["_status"] == "scheduled":
                rel["baseline"] = base
                self._save_rel(rel, "running")
                for c in rel["sets"]:
                    self.cs.get(c)["status"] = "applying"
                self.cs.save()
        return self._wave(p["rel"])

    def _wave(self, rid):
        """Queue the writes of the current wave."""
        rel = self._rel(rid)
        lost = {n["key"]: n["title"] for w in rel["waves"][:rel["wave"]] for n in w
                if any(not self.cs.get(c)["verify"].get(str(i), {"ok": True})["ok"] and self._item(self.cs.get(c), i)["field"] in ("content", "meta._seo_noindex")
                       for c, i in n["edits"])}
        for node in rel["waves"][rel["wave"]]:
            waits_on = next((lost[k] for k in node["after"] if k in lost), None)
            for c, n in node["edits"]:
                p = {"rel": rid, "cs": c, "n": n, "user": rel["by"]}
                if waits_on:
                    self._hold(p, self._item(self.cs.get(c), n), f"It links to {waits_on}, which was not released")
                else:
                    self._enqueue("edit.write", p, f"write:{rid}:{c}:{n}:{h(self._item(self.cs.get(c), n)['after'])}")
        self._settle(rid)
        return {"wave": rel["wave"]}

    def _settle(self, rid):
        """When every edit of the wave is written and read back, or held, check the pages."""
        rel = self._rel(rid)
        if rel["_status"] != "running":
            return
        for node in rel["waves"][rel["wave"]]:
            for c, n in node["edits"]:
                if str(n) not in self.cs.get(c)["verify"]:
                    return
        self._enqueue("release.check", {"rel": rid, "wave": rel["wave"]}, f"check:{rid}:{rel['wave']}")

    def _check(self, p):
        rel = self._rel(p["rel"])
        if rel["_status"] == "running" and rel["wave"] == p["wave"] + 1:
            return self._wave(p["rel"])  # the worker died after moving on; queue the next wave again
        if rel["_status"] != "running" or rel["wave"] != p["wave"]:
            return self._stopped(rel)
        wp, grown = self.wp(rel["by"]), {}
        for node in (n for w in rel["waves"][:rel["wave"] + 1] for n in w):
            for c, n in node["edits"]:
                it = self._item(self.cs.get(c), n)
                if it["field"] == "content" and n in self.cs.get(c)["applied"]:
                    grown[node["page"]] = A.word_count(it["after"]) - A.word_count(it["before"])
        for x in self._pages(rel, rel["wave"]):
            why = R.gate(rel["baseline"][str(x)], self._probe(wp, x), grown.get(x, 0))
            if why:
                title = next(n["title"] for w in rel["waves"] for n in w if n["page"] == x)
                self._event(p["rel"], "check_failed", page=x, why=why)
                self._abort(p["rel"], f"{title} {why}")
                return {"failed": x, "why": why}
        with self.cs.tx():
            rel = self._event(p["rel"], "check_ok")
            last = rel["wave"] + 1 == len(rel["waves"])
            if not last:
                rel["wave"] += 1
                self._save_rel(rel)
        if last:
            self._finish(p["rel"])
        else:
            self._wave(p["rel"])
        return {"ok": True}

    def _finish(self, rid):
        rel = self._rel(rid)
        with self.cs.tx():
            for c in rel["sets"]:
                cs = self.cs.get(c)
                cs["status"] = "applied"
                self.cs.log(rel["by"], "applied", set=c, items=len(cs["applied"]))
            self.cs.save()
        self._event(rid, "live", "live")
        for c in rel["sets"]:
            cs = self.cs.get(c)
            self.audit.record(rel["by"], "changeset.applied", f"changeset:{c}", {"applied": len(cs["applied"]),
                              "reverted": [n for n, v in cs["verify"].items() if not v["ok"]]}, self._role(rel["by"]))

    def _abort(self, rid, why):
        with self.cs.tx():
            rel = self._rel(rid)
            if rel["_status"] not in ("scheduled", "running"):
                return self._stopped(rel)
            rel["why"] = why
            self._save_rel(rel, "rolling_back")
        self.audit.record("system", "release.stopped", f"release:{rid}", {"why": why})
        self._enqueue("release.undo", {"rel": rid}, f"undo:{rid}")

    def _stopped(self, rel):
        """A late job of a release that has moved on. If a rollback is due, make sure it is queued."""
        if rel["_status"] == "rolling_back":
            self._enqueue("release.undo", {"rel": rel["id"]}, f"undo:{rel['id']}")
        return {"skipped": rel["_status"]}

    def _undo(self, p):
        """Put every written edit back, newest first. Text a person has edited since stays."""
        rel = self._rel(p["rel"])
        if rel["_status"] != "rolling_back":
            return {"skipped": rel["_status"]}
        wp, back = self.wp(rel["by"]), 0
        for c, n in reversed([(c, n) for w in rel["waves"] for node in w for c, n in node["edits"]]):
            cs = self.cs.get(c)
            it = self._item(cs, n)
            try:
                cur, _ = C._current(wp, it)
                mine = cur in (it["after"], cs["stored"].get(str(n), it["after"])) and cur != it["before"]
                if mine:
                    C._write(wp, it, it["before"])
            except WPError as e:
                raise ConnectionError(str(e))
            if n in cs["applied"]:
                with self.cs.tx():
                    self.cs.get(c)["applied"].remove(n)
                    self.cs.save()
                back += mine
                self._event(p["rel"], "put_back" if mine or cur == it["before"] else "kept", cs=c, n=n)
        rel = self._event(p["rel"], "rolled_back", "rolled_back")
        with self.cs.tx():
            for c in rel["sets"]:
                self.cs.get(c)["status"] = "rolled_back"
                self.cs.log("system", "rolled back", set=c)
            self.cs.save()
        self.audit.record("system", "release.rolled_back", f"release:{p['rel']}", {"why": rel["why"], "items": back})
        self.notify(f"{p['rel']} was rolled back: {rel['why']}. {back} edits were put back.", f"notify:undo:{p['rel']}")
        return {"put_back": back}

    def _on_dead(self, job, error):
        if job["kind"] in ("release.start", "edit.write", "edit.verify", "release.check"):
            self._abort(job["payload"]["rel"], f"{job['kind']} failed: {error}")

    def _item(self, cs, n):
        return next(x for x in cs["items"] if x["n"] == n)

    def _write(self, p):
        cs = self.cs.get(p["cs"])
        it = self._item(cs, p["n"])
        rel = self._rel(p["rel"])
        if rel["_status"] != "running":
            return self._stopped(rel)
        if str(it["n"]) in cs["verify"]:
            self._settle(p["rel"])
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
            if it["n"] not in cs["applied"]:
                cs["applied"].append(it["n"])
            cs.setdefault("stored", {})[str(it["n"])] = stored
            self.cs.log(p["user"], "item applied", set=p["cs"], item=it["n"])
            self.cs.save()
        if self.s.setting("verify"):
            self._enqueue("edit.verify", p, f"verify:{p['rel']}:{p['cs']}:{it['n']}")
        else:
            self._record(p, it, {"ok": True, "unchecked": True})
            self._settle(p["rel"])
        return {"written": it["n"]}

    def _hold(self, p, it, why):
        self._record(p, it, {"ok": False, "held": True, "why": why})
        self.audit.record("system", "edit.held", f"changeset:{p['cs']}", {"item": it["n"]})
        self.notify(f"{p['cs']} item {it['n']} ({it['target']['title']}) was not written. {why}.", f"notify:held:{p['rel']}:{p['cs']}:{it['n']}")
        self._settle(p["rel"])
        return {"held": it["n"]}

    def _record(self, p, it, result, undone=False):
        with self.cs.tx():
            cs = self.cs.get(p["cs"])
            cs["verify"][str(it["n"])] = result
            if undone and it["n"] in cs["applied"]:
                cs["applied"].remove(it["n"])
                self.cs.log("system", "item reverted", set=p["cs"], item=it["n"])
            self.cs.save()
            self._event(p["rel"], "held" if result.get("held") else "written" if result["ok"] else "reverted", cs=p["cs"], n=it["n"])

    def _verify(self, p):
        rel = self._rel(p["rel"])
        if rel["_status"] != "running":
            return self._stopped(rel)
        cs = self.cs.get(p["cs"])
        it = self._item(cs, p["n"])
        if str(it["n"]) in cs["verify"]:
            self._settle(p["rel"])
            return cs["verify"][str(it["n"])]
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
                        f"notify:revert:{p['rel']}:{p['cs']}:{it['n']}")
        self._settle(p["rel"])
        return result

    def rollback(self, user, cs_id):
        self._require(user, "changeset.rollback")
        C.to_put_back(self.cs, cs_id, self.wp(user))  # say now what would stop it
        job, key = {"cs": cs_id, "user": user}, f"rollback:{cs_id}:{self.cs.get(cs_id).get('release', '')}"
        r = self._enqueue("changeset.rollback", job, key)
        if r["duplicate"] and r["status"] not in ("queued", "retry", "running"):  # an earlier try failed for good
            r = self._enqueue("changeset.rollback", job, f"{key}:{r['id']}:{self.s.clock()}")
        return r

    def _rollback(self, p):
        try:
            C.rollback(self.cs, p["cs"], self.wp(p["user"]), {"login": p["user"]})
        except C.Refused as e:
            raise Permanent(str(e))
        except WPError as e:
            raise ConnectionError(str(e))
        self.audit.record(p["user"], "changeset.rolled_back", f"changeset:{p['cs']}", None, self._role(p["user"]))
        return {"rolled_back": p["cs"]}

    # ---------------------------------------------------------------- review, as this service's users
    def person(self, user):
        """The reviewer as WordPress knows them, so its roles decide what they may approve."""
        me = self.wp(user).me()
        return {"id": me["id"], "name": me["name"], "roles": me["roles"], "capabilities": me["capabilities"], "login": user}

    def review(self, user, what, cs_id, *a):
        """decide, revise, approve, reject, merge, settle, follow_up or reopen; refusals are audited."""
        self._require(user, "review")
        fn = {"decide": lambda p: C.decide_item(self.cs, cs_id, a[0], p, *a[1:]),
              "revise": lambda p: C.revise_item(self.cs, self.wp(user), cs_id, a[0], p, *a[1:]),
              "approve": lambda p: C.approve(self.cs, cs_id, p, *a), "reject": lambda p: C.reject(self.cs, cs_id, p, *a),
              "merge": lambda p: C.merge_live(self.cs, self.wp(user), cs_id, p),
              "settle": lambda p: C.settle_conflict(self.cs, self.wp(user), cs_id, a[0], p, a[1]),
              "follow_up": lambda p: C.follow_up(self.cs, self.wp(user), cs_id, p), "reopen": lambda p: C.reopen(self.cs, cs_id, p)}[what]
        try:
            out = fn(self.person(user))
        except C.Refused as e:
            self.audit.record(user, "refused", f"changeset.{what}", {"why": str(e)}, self._role(user))
            raise
        self.audit.record(user, f"changeset.{what}", f"changeset:{cs_id}", {"item": a[0]} if what in ("decide", "revise", "settle") else None, self._role(user))
        return out

    def set_policy(self, user, **kw):
        self._require(user, "policy.edit")
        out = C.set_policy(self.cs, self.person(user), **kw)
        self.audit.record(user, "policy.changed", "policy", {k: v for k, v in kw.items() if v is not None}, self._role(user))
        return out

    def add_rule(self, user, rule):
        self._require(user, "policy.edit")
        title, page = "", rule.get("page") if isinstance(rule, dict) else None
        if page is not None:
            wp = self.wp(user)
            title = next((x["title"]["raw"] for x in wp.list("posts") + wp.list("pages") if x["id"] == page), None)
            if title is None:
                raise C.Refused("that page is not published")
        out = C.add_rule(self.cs, self.person(user), rule, title)
        self.audit.record(user, "house_rule.added", f"rule:{out['id']}", {k: out[k] for k in ("kind", "value", "field", "page")}, self._role(user))
        return out

    def drop_rule(self, user, rid):
        self._require(user, "policy.edit")
        out = C.drop_rule(self.cs, self.person(user), rid)
        self.audit.record(user, "house_rule.removed", f"rule:{rid}", None, self._role(user))
        return out

    def quarantine(self, user, qid, what):
        self._require(user, "policy.edit")
        out = C.release_text(self.cs, qid, self.person(user)) if what == "release" else C.remove_text(self.cs, self.wp(user), qid, self.person(user))
        self.audit.record(user, f"quarantine.{what}", f"quarantine:{qid}", None, self._role(user))
        return out

    def replay(self, user, seq):
        """Run a logged tool call again, reading with this person's account. Stores nothing."""
        from .server import Server
        self._require(user, "records.read")
        return Server(self.wp(user), self.cs, redirects=self.redirects, clock=self.s.clock).replay(seq)

    def state(self, user):
        """Everything the console shows this person, in one answer."""
        from .server import TOOLS
        self._require(user, "review")
        wp, d, open_ = self.wp(user), self.cs.refresh(), self.roles.can(user, "records.read")
        strip = lambda x: dict(x, title={"raw": x["title"]["raw"]}, content={"raw": x["content"]["raw"]})  # noqa: E731
        posts, pages = [strip(x) for x in wp.list("posts")], [strip(x) for x in wp.list("pages")]
        waiting = [it for s in d["sets"] if s["status"] in ("proposed", "approved", "stale", "scheduled") for it in s["items"]]
        out = {"site": {"name": self.s.setting("site_name") or self.url.split("//")[1], "url": self.url}, "me": user, "now": self.s.clock(),
               "users": {**{k: {"name": u["name"], "role": u["role"]} for k, u in self.users.items()}, user: dict(self.person(user), role=self._role(user))},
               "posts": posts, "pages": pages, "live": self.open_paths(wp, posts, pages, waiting), "media": wp.media(),
               "redirects": self.redirects, "sets": d["sets"], "policy": d["policy"], "releases": self.s.list("releases"),
               "settings": {k: self.s.setting(k) for k in DEFAULT_SETTINGS}, "log": d["log"][-300:],
               "tools": [{k: t[k] for k in ("name", "title", "description", "read")} for t in TOOLS],
               "can": {p: self.roles.can(user, p) for p in PERMISSIONS}, "roles": self.roles.matrix(), "health": self.s.list("health", limit=60)}
        if open_:
            out.update(calls=d["calls"][-300:], quarantine=d["quarantine"], jobs=self.jobs.list(limit=100), counts=self.jobs.counts(),
                       audit=self.audit.entries(limit=100), chain=self.audit.verify(), integrations=self.integrations())
        return out

    # ---------------------------------------------------------------- nightly audit
    def run_audit(self, user, day):
        self._require(user, "audit.run")
        return self._enqueue("site.audit", {"day": day, "user": user}, f"audit:{day}")

    def nightly(self):
        """Queue tonight's audit once, from 02:00 UTC on."""
        now = time.gmtime(self.s.clock())
        day = time.strftime("%Y-%m-%d", now)
        if now.tm_hour >= 2 and day != self._night and self.creds:
            self._enqueue("site.audit", {"day": day, "user": None}, f"audit:{day}")
            self._night = day

    def _audit(self, p):
        login = p.get("user")
        if not self.creds.get(login):  # an admin of this service may have no WordPress login of their own
            login = next((u for u in self.users if self._role(u) == "Editor" and self.creds.get(u)), login)
        wp = self.wp(login)
        try:
            posts, pages, media = wp.list("posts"), wp.list("pages"), wp.media()
        except WPError as e:
            raise ConnectionError(str(e))
        found = A.audit(posts, pages, media, self.redirects, time.gmtime(self.s.clock()).tm_year, self.open_paths(wp, posts, pages))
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

    def tick(self):
        self.svc.nightly()

    def _loop(self):
        while not self._stop.is_set():
            try:
                self.tick()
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


FAULTS = {
    "none": "Nothing goes wrong", "outage": "WordPress is down for a minute", "error": "A page shows an error after it is saved",
    "noindex": "A plugin hides a page from search", "plugin": "A plugin shortens a description", "edited": "A colleague edits a page while the release waits",
}
FAULT_PAGE = 103


def rehearse(fault="none", reject=(), page=FAULT_PAGE):
    """Release the sample change set on the demo site with something going wrong. Returns (service,
    changes, site); the release record has the story."""
    from .__main__ import session as run_session
    from .fixture import REDIRECTS, USERS as WPUSERS
    if fault not in FAULTS:
        raise ValueError(f"fault must be one of {', '.join(FAULTS)}")
    s = run_session()
    try:
        site, store, clock = s["site"], C.Store(s["store"]), [1795719600.0]  # 19:00 UTC, the window is open
        svc = Service(s["url"], {k: v[0] for k, v in WPUSERS.items()}, store, Store(clock=lambda: clock[0]), REDIRECTS)
        mara, cs = svc.person("mara"), store.data["sets"][0]["id"]
        for n in reject:
            C.decide_item(store, cs, n, mara, "rejected")
        C.approve(store, cs, mara)
        svc.apply("mara", cs)
        if fault == "outage":
            svc.adapters["WordPress REST"].fail_next(2, ConnectionError("503"))
        elif fault in ("error", "noindex"):
            site.break_on_save[page] = fault
        elif fault == "edited":
            site.posts[page]["content"] += "<p>Edited by hand.</p>"
        elif fault == "plugin":
            save = site.update
            site.update = lambda pid, body, user: save(pid, dict(body, meta={k: v[:80] if isinstance(v, str) else v for k, v in body["meta"].items()}) if "meta" in body else body, user)
        for _ in range(12):
            svc.jobs.run_due()
            clock[0] += 120
        return svc, store, site
    finally:
        s["server"].shutdown()


def demo_run(session=None):
    """After the sample session: the nightly audit, Mara's review (eight accepted, one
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
    attempt(svc.apply, "site-agent", cs)                             # the agent never applies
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
