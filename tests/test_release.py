"""Releases: waves, health checks, automatic rollback, recovery."""
import pytest

from wpmcp import changes as C
from wpmcp.fixture import REDIRECTS
from wpmcp.platform.auth import Forbidden
from wpmcp.platform.jobs import Jobs
from wpmcp.platform.store import Store
from wpmcp.service import Service, rehearse

from test_service import TOKENS, approve_all, as_user, drain, env  # noqa: F401 - env is a fixture


def snapshot(site):
    return {k: (v["title"], v["content"], dict(v["meta"])) for k, v in site.posts.items()}, {k: v["alt_text"] for k, v in site.media.items()}


def open_window(svc):
    svc.update_setting("nadia", "write_window", [0, 24])


def gaiters(svc, store):
    """A second change set, on the page the first one is about to link to."""
    old = svc.wp("mara").get("posts", 110)["content"]["raw"]
    cs = C.edit_proposal(store, svc.wp("claude-mcp"), "posts", 110, {"content": old.replace("35 euros", "39 euros")}, "price")["id"]
    C.approve(store, cs, svc.person("mara"))
    return cs


def test_waves_go_from_least_to_most_visible(env):  # noqa: F811
    svc, store, _ = env
    cs = approve_all(svc, store)
    waves = svc.preview(svc.wp("mara"), [cs])["waves"]
    assert [w[0]["tier"] for w in waves] == sorted(w[0]["tier"] for w in waves) and waves[0][0]["key"].startswith("media:")
    assert waves[-1][0]["page"] == 201 and all(len(w) <= 3 for w in waves)


def test_a_page_goes_before_the_pages_that_link_to_it(env):  # noqa: F811
    svc, store, _ = env
    a = approve_all(svc, store)
    b = gaiters(svc, store)
    waves = svc.preview(svc.wp("mara"), [a, b])["waves"]
    at = {n["key"]: i for i, w in enumerate(waves) for n in w}
    link = next(n for w in waves for n in w if n["page"] == 103)
    assert link["after"] == ["page:110"] and at["page:110"] < at["page:103"]


def test_impact_is_what_the_site_ends_up_with(env):  # noqa: F811
    svc, store, _ = env
    open_window(svc)
    cs = approve_all(svc, store)
    want = svc.preview(svc.wp("mara"), [cs])["impact"]["after"]
    svc.apply("mara", cs)
    drain(svc)
    svc.run_audit("mara", "after")
    drain(svc, 1)
    assert svc.s.list("health")[-1]["score"] == want["health"] and svc.preview(svc.wp("mara"), [])["impact"]["before"] == want


@pytest.mark.parametrize("fault,why", [("error", "error message"), ("noindex", "hidden from search")])
def test_a_bad_page_puts_the_whole_release_back(fault, why):
    clean = snapshot(rehearse("none", reject=range(2, 11))[2])
    svc, store, site = rehearse(fault)
    rel = svc.s.list("releases")[0]
    assert rel["_status"] == "rolled_back" and why in rel["why"] and store.data["sets"][0]["status"] == "rolled_back"
    clean[1][301] = ""
    assert snapshot(site) == clean and store.data["sets"][0]["applied"] == []
    assert any(e["action"] == "release.rolled_back" for e in svc.audit.entries())


def test_a_write_that_can_never_work_stops_the_release(env):  # noqa: F811
    svc, store, s = env
    open_window(svc)
    cs = approve_all(svc, store)
    before = snapshot(s["site"])
    orig = svc._write

    def denied(p, j):
        if p["n"] == 9:
            raise PermissionError("403")
        return orig(p)
    svc.jobs.handler("edit.write")(denied)
    svc.apply("mara", cs)
    drain(svc, 14)
    assert svc.s.list("releases")[0]["_status"] == "rolled_back" and snapshot(s["site"]) == before
    dead = svc.jobs.list("dead")[0]["id"]
    svc.error_action("nadia", dead, "retry")
    svc.jobs.handler("edit.write")(lambda p, j: orig(p))
    drain(svc)
    assert snapshot(s["site"]) == before  # a late retry does not write into a stopped release


def test_rollback_leaves_text_a_person_edited_since(env):  # noqa: F811
    svc, store, s = env
    open_window(svc)
    cs = approve_all(svc, store)
    s["site"].break_on_save[201] = "error"
    orig = svc._undo

    def undo(p, j):
        s["site"].posts[108]["title"] = "Written by Mara just now"
        return orig(p)
    svc.jobs.handler("release.undo")(undo)
    svc.apply("mara", cs)
    drain(svc)
    assert s["site"].posts[108]["title"] == "Written by Mara just now"
    assert any(e["what"] == "kept" for e in svc.s.list("releases")[0]["events"]) and s["site"].posts[101]["meta"]["_seo_description"] == ""


@pytest.mark.parametrize("step", range(1, 26, 3))
def test_a_release_survives_the_worker_dying_at_any_step(env, step):  # noqa: F811
    """Kill the process after the nth save, start a new one on the same files, and the release still ends well."""
    svc, store, s = env
    open_window(svc)
    cs = approve_all(svc, store, reject=(4,))
    svc.apply("mara", cs)
    saves, save = [], C.Store.save

    def dying(self):
        save(self)
        saves.append(1)
        if len(saves) == step:
            raise KeyboardInterrupt
    store.save = dying.__get__(store)
    try:
        for _ in range(8):
            svc.jobs.run_due()
    except KeyboardInterrupt:
        pass
    svc.tick(Jobs.lease + 1)
    again = Service(svc.url, svc.creds, C.Store(store.path), svc.s, REDIRECTS)
    again.tick = svc.tick
    drain(again)
    assert again.s.list("releases")[0]["_status"] == "live" and sorted(again.cs.get(cs)["applied"]) == [1, 2, 3, 5, 6, 7, 8, 9, 10]
    assert sum(len(x) for x in s["site"].revisions.values()) == 7  # each post edit was written once


def test_held_edit_becomes_a_follow_up(env):  # noqa: F811
    svc, store, s = env
    cs = approve_all(svc, store, reject=(4,))
    wait = svc.apply("mara", cs)["wait_s"]
    s["site"].posts[103]["content"] = s["site"].posts[103]["content"].replace("Half our customers", "Most of our customers")
    svc.tick(wait)
    drain(svc)
    new = svc.review("mara", "follow_up", cs)
    it, = new["items"]
    assert "Most of our customers" in it["after"] and "/blog/gaiters-guide/" in it["after"] and it["merge"]
    with pytest.raises(C.Refused, match="already in"):
        svc.review("mara", "follow_up", cs)
    open_window(svc)
    svc.review("mara", "approve", new["id"])
    svc.apply("mara", new["id"])
    drain(svc)
    assert "Most of our customers" in s["site"].posts[103]["content"] and "/blog/gaiters-guide/" in s["site"].posts[103]["content"]


def test_bundles_refuse_two_edits_of_the_same_field(env):  # noqa: F811
    svc, store, _ = env
    a = approve_all(svc, store)
    b = C.edit_proposal(store, svc.wp("claude-mcp"), "posts", 108, {"title": "Ultralight Packing for Three Days"}, "x")["id"]
    C.approve(store, b, svc.person("mara"))
    with pytest.raises(C.Refused, match="both change the title"):
        svc.release("mara", [a, b])
    for bad in ([], [a, a]):
        with pytest.raises(ValueError):
            svc.release("mara", bad)
    assert not svc.jobs.list()


def test_cancel_and_release_now(env):  # noqa: F811
    svc, store, _ = env
    cs = approve_all(svc, store)
    r = svc.apply("mara", cs)
    with pytest.raises(Forbidden):
        svc.cancel("ivo", r["release"])
    svc.cancel("mara", r["release"])
    assert store.get(cs)["status"] == "approved"
    svc.tick(r["wait_s"])
    drain(svc)
    assert store.get(cs)["applied"] == []
    r = svc.apply("mara", cs, now=True)
    assert r["wait_s"] == 0 and r["release"] == "R-2"
    drain(svc)
    assert store.get(cs)["status"] == "applied"
    with pytest.raises(C.Refused):
        svc.cancel("mara", "R-2")


def test_reopen_after_a_rollback(env):  # noqa: F811
    svc, store, s = env
    open_window(svc)
    cs = approve_all(svc, store)
    s["site"].break_on_save[103] = "error"
    svc.apply("mara", cs)
    drain(svc)
    s["site"].broken.clear()
    svc.review("mara", "reopen", cs)
    svc.review("mara", "merge", cs)
    svc.review("mara", "approve", cs)
    svc.apply("mara", cs)
    drain(svc)
    assert store.get(cs)["status"] == "applied" and len(store.get(cs)["applied"]) == 10


# --- the API ---------------------------------------------------------------------------------------

def test_review_and_release_over_the_api(env):  # noqa: F811
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from wpmcp.api import make_app
    svc, store, s = env
    open_window(svc)
    c, mara, ivo, nadia, bot = TestClient(make_app(svc, TOKENS)), as_user("mara"), as_user("ivo"), as_user("nadia"), as_user("claude-mcp")
    at = "/api/changesets/CS-1"
    st = c.get("/api/state", headers=mara).json()
    assert st["me"] == "mara" and len(st["posts"]) == 11 and st["sets"][0]["id"] == "CS-1" and st["calls"] and st["chain"]["ok"]
    assert "calls" not in c.get("/api/state", headers=ivo).json() and c.get("/api/state", headers=bot).status_code == 403
    assert "app-pass" not in c.get("/api/state", headers=mara).text and TOKENS["mara"] not in c.get("/api/state", headers=mara).text
    assert c.post(at + "/items/1", json={"decision": "accepted"}, headers=bot).status_code == 403
    assert c.post(at + "/items/1", json={"decision": "accepted"}, headers=ivo).status_code == 409
    assert c.post(at + "/items/4", json={"decision": "rejected", "note": "not now"}, headers=mara).json()["note"] == "not now"
    assert c.post(at + "/items/9", json={"text": "Ultralight Backpacking Kit We Carry"}, headers=mara).json()["edited_by"] == "mara"
    assert c.post(at + "/items/99", json={"decision": "accepted"}, headers=mara).status_code == 409
    s["site"].posts[103]["content"] = s["site"].posts[103]["content"].replace("Wet feet", "Wet feet, dry feet")
    assert c.post(at + "/merge", headers=mara).json()["merged"] == [2]
    assert c.post(at + "/approve", json={"note": "ok"}, headers=mara).json()["status"] == "approved"
    p = c.post("/api/releases/preview", json={"sets": ["CS-1"]}, headers=mara).json()
    assert p["waves"] and p["impact"]["after"]["health"] > p["impact"]["before"]["health"]
    assert c.post("/api/releases", json={"sets": "CS-1"}, headers=mara).status_code == 409
    assert c.post("/api/releases", json={"sets": ["CS-1"]}, headers=mara).status_code == 202
    drain(svc)
    assert c.get("/api/changesets", headers=mara).json()[0]["status"] == "applied"
    assert c.post(at + "/rollback", headers=ivo).status_code == 403 and c.post(at + "/explode", headers=mara).status_code == 404
    assert c.post(at + "/rollback", headers=mara).status_code == 202
    drain(svc)
    assert c.get("/api/changesets", headers=mara).json()[0]["status"] == "rolled_back"
    a = dict(st["policy"]["agent"], max_rewrite=20)
    assert c.put("/api/policy", json={"agent": a}, headers=ivo).status_code == 403
    assert c.put("/api/policy", json={"agent": a}, headers=nadia).json()["agent"]["max_rewrite"] == 20
    assert c.post("/api/calls/2/replay", headers=mara).json()["seq"] == 2 and c.post("/api/calls/2/replay", headers=ivo).status_code == 403
    assert c.post("/api/quarantine/Q-9/release", headers=mara).status_code == 409
    assert c.get("/api/audit", headers=mara).json()["verify"]["ok"]
