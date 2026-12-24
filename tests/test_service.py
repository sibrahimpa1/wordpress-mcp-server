import pytest

from wpmcp import changes as C
from wpmcp.__main__ import session
from wpmcp.fixture import REDIRECTS, USERS as WPUSERS
from wpmcp.platform.auth import Forbidden
from wpmcp.platform.store import Store
from wpmcp.service import Service, demo_run

TOKENS = {u: f"test-token-for-{u}-0123456789" for u in ("mara", "ivo", "claude-mcp", "nadia")}


def as_user(login):
    return {"Authorization": "Bearer " + TOKENS[login]}


T0 = 1795665000.0   # 2026-11-26 14:10 UTC


@pytest.fixture
def env():
    s = session()
    store = C.Store(s["store"])
    clock = [T0]
    svc = Service(s["url"], {k: v[0] for k, v in WPUSERS.items()}, store, Store(clock=lambda: clock[0]), REDIRECTS)
    svc.tick = lambda sec: clock.__setitem__(0, clock[0] + sec)
    yield svc, store, s
    s["server"].shutdown()


def approve_all(svc, store, reject=()):
    mara = dict(svc.wp("mara").me(), login="mara")
    cs = store.data["sets"][0]
    for it in cs["items"]:
        C.decide_item(store, cs["id"], it["n"], mara, "rejected" if it["n"] in reject else "accepted")
    C.approve(store, cs["id"], mara)
    return cs["id"]


def drain(svc, n=8):
    for _ in range(n):
        svc.jobs.run_due()
        svc.tick(600)


def test_writes_wait_for_the_window_then_verify(env):
    svc, store, _ = env
    cs = approve_all(svc, store, reject=(4,))
    r = svc.apply("mara", cs)
    assert r["queued"] == 9 and r["wait_s"] > 4 * 3600          # 14:10 -> 19:00
    svc.jobs.run_due()
    assert store.get(cs)["applied"] == []                      # nothing written before the window
    svc.tick(r["wait_s"])
    drain(svc)
    got = store.get(cs)
    assert got["status"] == "applied" and sorted(got["applied"]) == [1, 2, 3, 5, 6, 7, 8, 9, 10]
    assert all(v["ok"] for v in got["verify"].values())


def test_wordpress_outage_retries_without_double_writes(env):
    svc, store, s = env
    svc.update_setting("nadia", "write_window", [0, 24])
    cs = approve_all(svc, store, reject=(4,))
    svc.adapters["WordPress REST"].fail_next(2, ConnectionError("503"))
    svc.apply("mara", cs)
    before = len(s["site"].requests)
    drain(svc)
    assert store.get(cs)["status"] == "applied"
    writes = [j for j in svc.jobs.list() if j["kind"] == "edit.write"]
    assert len(writes) == 9 and max(j["attempts"] for j in writes) == 2
    assert sum(1 for x in s["site"].revisions.values() for _ in x) <= 9   # one revision per written post edit


def test_verify_reverts_what_wordpress_changed(env):
    svc, store, s = env
    svc.update_setting("nadia", "write_window", [0, 24])
    cs = approve_all(svc, store, reject=(4,))
    orig = s["site"].update
    def plugin(pid, body, user):
        if pid == 101 and "meta" in body and body["meta"].get("_seo_description"):
            body = dict(body, meta={"_seo_description": body["meta"]["_seo_description"][:50] + "..."})
        return orig(pid, body, user)
    s["site"].update = plugin
    svc.apply("mara", cs)
    drain(svc)
    got = store.get(cs)
    assert got["verify"]["5"]["ok"] is False and 5 not in got["applied"]
    assert svc.wp("mara").get("posts", 101)["meta"].get("_seo_description", "") == ""
    assert got["status"] == "applied" and len(got["applied"]) == 8
    assert any(j["kind"] == "notify" for j in svc.jobs.list())


def test_apply_rules(env):
    svc, store, _ = env
    cs = store.data["sets"][0]["id"]
    with pytest.raises(C.Refused):
        svc.apply("mara", cs)                                  # not approved
    approve_all(svc, store)
    with pytest.raises(Forbidden):
        svc.apply("claude-mcp", cs)
    with pytest.raises(C.Refused):
        svc.apply("ivo", cs)                                   # not the approver
    svc.apply("mara", cs)
    with pytest.raises(C.Refused):
        svc.apply("mara", cs)                                  # already scheduled
    assert sum(e["action"] == "refused" for e in svc.audit.entries()) == 4


def test_stale_target_queues_nothing(env):
    svc, store, _ = env
    cs = approve_all(svc, store, reject=(4,))
    svc.wp("mara").update("posts", 103, {"content": "Someone rewrote this post."})
    with pytest.raises(C.Refused):
        svc.apply("mara", cs)
    assert store.get(cs)["status"] == "stale" and not svc.jobs.list()


def test_nightly_audit_tracks_health(env):
    svc, store, _ = env
    svc.run_audit("mara", "d1")
    svc.run_audit("nadia", "d1")
    drain(svc)
    assert len(svc.s.list("health")) == 1
    with pytest.raises(Forbidden):
        svc.run_audit("ivo", "d2")


def test_demo_is_deterministic():
    a, _ = demo_run()
    b, _ = demo_run()
    assert [e["hash"] for e in a.audit.entries(limit=500)] == [e["hash"] for e in b.audit.entries(limit=500)]
    assert a.audit.verify()["ok"]


def test_api(env):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from wpmcp.api import make_app
    svc, store, _ = env
    svc.update_setting("nadia", "write_window", [0, 24])
    cs = approve_all(svc, store, reject=(4,))
    c = TestClient(make_app(svc, TOKENS))
    assert c.post(f"/api/changesets/{cs}/apply", headers=as_user("claude-mcp")).status_code == 403
    assert c.post(f"/api/changesets/{cs}/apply", headers=as_user("ivo")).status_code == 409
    assert c.post(f"/api/changesets/{cs}/apply", headers=as_user("mara")).status_code == 202
    for _ in range(4):
        c.post("/api/worker/run", headers=as_user("mara"))
    assert c.get("/api/changesets", headers=as_user("ivo")).json()[0]["status"] == "applied"
    assert c.get("/api/audit", headers=as_user("mara")).json()["verify"]["ok"]
