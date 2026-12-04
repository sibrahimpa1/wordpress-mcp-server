"""The service API (FastAPI) behind the review console. X-User stands in for your SSO and must be
the WordPress login whose application password the service holds.

    pip install "fastapi<0.130" "uvicorn<0.40"
    WPMCP_SERVICE=1 WP_URL=https://your-site WP_APP_PASSWORDS='{"mara": "xxxx"}' \\
      WPMCP_STORE=var/changes.json WPMCP_DB=var/service.db uvicorn wpmcp.api:app --port 8000

    GET  /api/changesets                       change sets with their edits, decisions and verify results
    POST /api/changesets/{id}/apply            queue the approved edits for the write window
    POST /api/changesets/{id}/rollback         queue a rollback
    POST /api/audit/run, GET /api/health-history
    GET  /api/jobs, /api/errors, /api/audit, /api/logs, /api/health
    POST /api/errors/{job}/retry|drop, PUT /api/settings/{key}, POST /api/worker/run
"""
from __future__ import annotations

import json
import os
import time

try:
    from fastapi import Body, FastAPI, Header, HTTPException
except ImportError:  # pragma: no cover
    FastAPI = None

from . import changes as C
from .platform.auth import Forbidden
from .service import Service


def make_app(svc):
    from .platform.logs import RECENT

    app = FastAPI(title="Proofroom", version="2.0")

    def guard(fn, *a):
        try:
            return fn(*a)
        except Forbidden as e:
            raise HTTPException(403, str(e))
        except C.Refused as e:
            raise HTTPException(409, str(e))
        except KeyError:
            raise HTTPException(404, "Not found.")
        except ValueError as e:
            raise HTTPException(409, str(e))

    def read(who):
        guard(svc.roles.require, who, "read")

    @app.get("/api/changesets")
    def changesets(x_user: str = Header(...)):
        read(x_user)
        return svc.cs.data["sets"]

    @app.post("/api/changesets/{cs_id}/apply", status_code=202)
    def apply(cs_id: str, x_user: str = Header(...)):
        return guard(svc.apply, x_user, cs_id)

    @app.post("/api/changesets/{cs_id}/rollback", status_code=202)
    def rollback(cs_id: str, x_user: str = Header(...)):
        return guard(svc.rollback, x_user, cs_id)

    @app.post("/api/audit/run", status_code=202)
    def run_audit(x_user: str = Header(...)):
        return guard(svc.run_audit, x_user, time.strftime("%Y-%m-%d", time.gmtime(svc.s.clock())))

    @app.get("/api/health-history")
    def health_history(x_user: str = Header(...)):
        read(x_user)
        return svc.s.list("health", limit=1000)

    @app.post("/api/worker/run")
    def worker(x_user: str = Header(...)):
        read(x_user)
        return svc.jobs.run_due()

    @app.get("/api/jobs")
    def jobs(x_user: str = Header(...)):
        read(x_user)
        return svc.jobs.list(limit=200)

    @app.get("/api/errors")
    def errors(x_user: str = Header(...)):
        read(x_user)
        return svc.jobs.list("dead")

    @app.post("/api/errors/{job_id}/{what}")
    def error_action(job_id: int, what: str, x_user: str = Header(...)):
        if what not in ("retry", "drop"):
            raise HTTPException(404, "Use retry or drop.")
        guard(svc.error_action, x_user, job_id, what)
        return svc.jobs.get(job_id)

    @app.put("/api/settings/{k}")
    def setting(k: str, body: dict = Body(...), x_user: str = Header(...)):
        guard(svc.update_setting, x_user, k, body.get("value"))
        return {"key": k, "value": svc.s.setting(k)}

    @app.get("/api/audit")
    def audit(x_user: str = Header(...)):
        read(x_user)
        return {"entries": svc.audit.entries(limit=200), "verify": svc.audit.verify()}

    @app.get("/api/logs")
    def logs(x_user: str = Header(...)):
        read(x_user)
        return list(RECENT)

    @app.get("/api/health")
    def health():
        return {"ok": True, "jobs": svc.jobs.counts(), "audit": svc.audit.verify(), "integrations": svc.integrations()}

    return app


def _service():
    from .platform.logs import setup
    from .platform.store import Store
    setup()
    os.makedirs("var", exist_ok=True)
    return make_app(Service(os.environ["WP_URL"], json.loads(os.environ.get("WP_APP_PASSWORDS", "{}")),
                            C.Store(os.environ.get("WPMCP_STORE", "var/changes.json")), Store(os.environ.get("WPMCP_DB", "var/service.db"))))


app = _service() if FastAPI and os.environ.get("WPMCP_SERVICE") == "1" else None
