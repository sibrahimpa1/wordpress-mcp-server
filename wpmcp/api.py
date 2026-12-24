"""The service API (FastAPI) behind the review console.

    pip install -r requirements.txt
    WPMCP_SERVICE=1 WP_URL=https://your-site WP_APP_PASSWORDS='{"mara": "xxxx"}' \\
      WPMCP_API_TOKENS='{"mara": "a long random token"}' uvicorn wpmcp.api:app --port 8000

Every request except the health checks needs `Authorization: Bearer <token>`. A token belongs to one
WordPress login, and that login's application password does the writing. The service refuses to
start without tokens. A background worker runs the queued jobs.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from contextlib import asynccontextmanager

try:
    from fastapi import Body, Depends, FastAPI, Header, HTTPException
    from fastapi.responses import HTMLResponse, JSONResponse
except ImportError:  # pragma: no cover
    FastAPI = None

from . import changes as C
from .page import page
from .platform.auth import Forbidden
from .platform.jobs import Permanent
from .service import Service, Worker
from .wp import WPError

MAX_BODY = 1024 * 1024
HEADERS = [(b"x-content-type-options", b"nosniff"), (b"x-frame-options", b"DENY"), (b"referrer-policy", b"no-referrer"),
           (b"cache-control", b"no-store"), (b"content-security-policy", b"default-src 'none'; frame-ancestors 'none'")]


class Guard:
    """Adds security headers to every answer and stops bodies over 1 MB, declared or streamed."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        seen, started = 0, False

        async def counted():
            nonlocal seen
            m = await receive()
            seen += len(m.get("body", b""))
            if seen > MAX_BODY:
                raise _TooLarge
            return m

        async def secured(m):
            nonlocal started
            if m["type"] == "http.response.start":
                started = True
                have = {k.lower() for k, _ in m["headers"]}
                m["headers"] = list(m["headers"]) + [(k, v) for k, v in HEADERS if k not in have]
            await send(m)

        try:
            size = dict(scope["headers"]).get(b"content-length", b"0")
            if not size.isdigit() or int(size) > MAX_BODY:
                raise _TooLarge
            await self.app(scope, counted, secured)
        except _TooLarge:
            if not started:
                await JSONResponse({"detail": "The request is larger than 1 MB."}, 413)(scope, receive, secured)


class _TooLarge(BaseException):
    """BaseException, so no handler between the body and Guard turns it into something else."""


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def make_app(svc, tokens, worker=None):
    """tokens: WordPress login -> API token."""
    from .platform.logs import RECENT

    if not tokens or any(len(t) < 20 for t in tokens.values()):
        raise ValueError("WPMCP_API_TOKENS must give every reviewer a token of at least 20 characters")
    if len(set(tokens.values())) != len(tokens):
        raise ValueError("WPMCP_API_TOKENS: two people share a token")
    known = {login: digest(t) for login, t in tokens.items()}

    @asynccontextmanager
    async def life(app):
        if worker:
            worker.start()
        yield
        if worker:
            worker.stop()

    app = FastAPI(title="Proofroom", version="2.0", docs_url=None, redoc_url=None, openapi_url=None, lifespan=life)
    app.add_middleware(Guard)

    @app.exception_handler(Exception)
    async def crashed(request, exc):
        return JSONResponse({"detail": "Something went wrong. The details are in the service log."}, 500)

    def guard(fn, *a, **kw):
        try:
            return fn(*a, **kw)
        except Forbidden as e:
            raise HTTPException(403, str(e))
        except KeyError:
            raise HTTPException(404, "Not found.")
        except WPError as e:
            raise HTTPException(502, f"WordPress: {e.message}")
        except (C.Refused, ValueError, Permanent) as e:
            raise HTTPException(409, str(e))

    def who(authorization: str = Header("")):
        kind, _, token = authorization.partition(" ")
        given, found = digest(token), None
        for login, d in known.items():  # always looks at every token
            if hmac.compare_digest(d, given):
                found = login
        if kind.lower() != "bearer" or not token or found is None:
            raise HTTPException(401, "Sign in with your API token.", headers={"WWW-Authenticate": "Bearer"})
        return found

    def may(perm):
        def check(user: str = Depends(who)):
            guard(svc.roles.require, user, perm)
            return user
        return check

    reader, records = Depends(may("read")), Depends(may("records.read"))

    html, page_policy = page()

    @app.get("/")
    def console():
        return HTMLResponse(html, headers={"Content-Security-Policy": page_policy + "; frame-ancestors 'none'"})

    @app.get("/api/changesets")
    def changesets(user: str = reader):
        return svc.cs.refresh()["sets"]

    @app.get("/api/state")
    def state(user: str = reader):
        return guard(svc.state, user)

    @app.post("/api/changesets/{cs_id}/items/{n}")
    def item(cs_id: str, n: int, body: dict = Body(...), user: str = reader):
        """{"decision": "accepted" | "rejected" | null, "note": ""} or {"text": "..."} or {"choices": {"0": "live"}}"""
        if "choices" in body:
            return guard(svc.review, user, "settle", cs_id, n, body["choices"])
        if "text" in body:
            return guard(svc.review, user, "revise", cs_id, n, str(body["text"]), _rev(body))
        return guard(svc.review, user, "decide", cs_id, n, body.get("decision"), str(body.get("note") or "")[:1000], _rev(body))

    @app.post("/api/changesets/{cs_id}/{what}")
    def review(cs_id: str, what: str, body: dict = Body(default={}), user: str = reader):
        note = [str(body.get("note") or "")[:1000]] if what in ("approve", "reject") else []
        if what == "approve":
            note.append(_rev(body))
        if what == "apply":
            return JSONResponse(guard(svc.apply, user, cs_id), 202)
        if what == "rollback":
            return JSONResponse(guard(svc.rollback, user, cs_id), 202)
        if what not in ("approve", "reject", "merge", "follow_up", "reopen"):
            raise HTTPException(404, "Not found.")
        return guard(svc.review, user, what, cs_id, *note)

    @app.post("/api/releases/preview")
    def preview(body: dict = Body(...), user: str = Depends(may("review"))):
        return guard(lambda: svc.preview(svc.wp(user), _ids(body)))

    @app.post("/api/releases", status_code=202)
    def release(body: dict = Body(...), user: str = reader):
        return guard(lambda: svc.release(user, _ids(body), body.get("now") is True))

    @app.post("/api/releases/{rid}/cancel")
    def cancel(rid: str, user: str = reader):
        return guard(svc.cancel, user, rid)

    @app.put("/api/policy")
    def policy(body: dict = Body(...), user: str = reader):
        return guard(lambda: svc.set_policy(user, **{k: body.get(k) for k in ("protected", "max_items", "agent")}))

    @app.post("/api/rules")
    def add_rule(body: dict = Body(...), user: str = reader):
        """{"kind": "phrase" | "keep", "value": "...", "page": id or null} or {"kind": "lock", "page": id, "field": "title"}, with "why" and "from"."""
        return guard(svc.add_rule, user, body)

    @app.delete("/api/rules/{rid}")
    def drop_rule(rid: str, user: str = reader):
        return guard(svc.drop_rule, user, rid)

    @app.post("/api/quarantine/{qid}/{what}")
    def quarantine(qid: str, what: str, user: str = reader):
        if what not in ("release", "remove"):
            raise HTTPException(404, "Not found.")
        return guard(svc.quarantine, user, qid, what)

    @app.get("/api/calls")
    def calls(user: str = records):
        return svc.cs.refresh()["calls"]

    @app.post("/api/calls/{seq}/replay")
    def replay(seq: int, user: str = reader):
        return guard(svc.replay, user, seq)

    @app.post("/api/audit/run", status_code=202)
    def run_audit(user: str = reader):
        return guard(svc.run_audit, user, time.strftime("%Y-%m-%d", time.gmtime(svc.s.clock())))

    @app.get("/api/health-history")
    def health_history(user: str = reader):
        return svc.s.list("health", limit=1000)

    @app.post("/api/worker/run")
    def run_worker(user: str = Depends(may("worker.run"))):
        return svc.jobs.run_due()

    @app.get("/api/jobs")
    def jobs(user: str = records):
        return svc.jobs.list(limit=200)

    @app.get("/api/errors")
    def errors(user: str = records):
        return svc.jobs.list("dead")

    @app.post("/api/errors/{job_id}/{what}")
    def error_action(job_id: int, what: str, user: str = reader):
        if what not in ("retry", "drop") or svc.jobs.get(job_id) is None:
            raise HTTPException(404, "Not found.")
        guard(svc.error_action, user, job_id, what)
        return svc.jobs.get(job_id)

    @app.put("/api/settings/{k}")
    def setting(k: str, body: dict = Body(...), user: str = reader):
        guard(svc.update_setting, user, k, body.get("value"))
        return {"key": k, "value": svc.s.setting(k)}

    @app.get("/api/audit")
    def audit(user: str = records):
        return {"entries": svc.audit.entries(limit=200), "verify": svc.audit.verify()}

    @app.get("/api/logs")
    def logs(user: str = records):
        return list(RECENT)

    @app.get("/api/health")
    def health():
        return {"ok": True}

    @app.get("/api/ready")
    def ready():
        try:
            svc.s.x("SELECT 1").fetchone()
            svc.cs.refresh()
            ok = worker is None or worker.alive()
        except Exception:  # noqa: BLE001
            ok = False
        return JSONResponse({"ok": ok}, 200 if ok else 503)

    return app


def _rev(body):
    """How often the text had been changed when the page was drawn, so nobody decides on text they have not seen."""
    r = body.get("rev")
    return r if isinstance(r, int) and not isinstance(r, bool) else None


def _ids(body):
    ids = body.get("sets")
    if not isinstance(ids, list) or not all(isinstance(x, str) for x in ids):
        raise ValueError("sets must be a list of change set ids")
    return ids


def _json_env(name, default="{}"):
    try:
        v = json.loads(os.environ.get(name) or default)
    except ValueError:
        raise SystemExit(f"{name} is not valid JSON") from None
    if not isinstance(v, dict):
        raise SystemExit(f"{name} must be a JSON object")
    return v


def _service():
    from .platform.logs import setup
    from .platform.store import Store
    from .server import read_redirects
    setup()
    users = _json_env("WPMCP_USERS") or None
    svc = Service(os.environ["WP_URL"], _json_env("WP_APP_PASSWORDS"), C.Store(os.environ.get("WPMCP_STORE", "var/changes.json")),
                  Store(os.environ.get("WPMCP_DB", "var/service.db")), read_redirects(), users)
    return make_app(svc, _json_env("WPMCP_API_TOKENS"), Worker(svc))


app = _service() if FastAPI and os.environ.get("WPMCP_SERVICE") == "1" else None
