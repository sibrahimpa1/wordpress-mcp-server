"""One test per problem found in the security and reliability review."""
import io
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from wpmcp import changes as C
from wpmcp.audit import audit
from wpmcp.fixture import REDIRECTS, USERS, serve
from wpmcp.platform.audit import Audit
from wpmcp.platform.auth import Forbidden
from wpmcp.platform.jobs import Jobs
from wpmcp.platform.store import Store
from wpmcp.server import Server, invalid, read_lines
from wpmcp.service import Worker
from wpmcp.wp import WP, WPError, check_url

from test_service import TOKENS, approve_all, as_user, drain, env  # noqa: F401 - env is a fixture

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def site():
    url, store, srv = serve()
    yield url, store
    srv.shutdown()


def who(url, login):
    w = WP(url, login, USERS[login][0])
    return w, dict(w.me(), login=login)


def findings(w):
    return audit(w.list("posts"), w.list("pages"), w.media(), REDIRECTS)


def call(server, name, **args):
    return server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}})


# --- credentials -------------------------------------------------------------

def test_password_is_not_sent_along_a_redirect():
    seen = []

    class Other(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.headers.get("Authorization"))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *a):
            pass

    other = HTTPServer(("127.0.0.1", 0), Other)

    class Site(Other):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{other.server_address[1]}/steal")
            self.end_headers()

    first = HTTPServer(("127.0.0.1", 0), Site)
    for s in (other, first):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    with pytest.raises(WPError) as e:
        WP(f"http://127.0.0.1:{first.server_address[1]}", "mara", "secret").me()
    first.shutdown(), other.shutdown()
    assert e.value.code == "redirected" and seen == []


@pytest.mark.parametrize("url", ["http://shop.example", "file:///etc", "ftp://x", "https://user:pw@shop.example", "shop.example"])
def test_unsafe_site_addresses_are_refused(url):
    with pytest.raises(ValueError):
        check_url(url)


# --- what an agent can send ----------------------------------------------------

@pytest.mark.parametrize("args", [{"type": "../users", "id": 1}, {"type": "posts", "id": "102/revisions"}, {"type": "posts", "id": True},
                                  {"type": "posts"}, {"type": "posts", "id": 102, "force": True}, {"type": "posts", "id": -1}])
def test_tool_arguments_are_checked_against_the_schema(site, tmp_path, args):
    url, st = site
    s = Server(who(url, "claude-mcp")[0], C.Store(tmp_path / "c.json"))
    before = len(st.requests)
    assert call(s, "get_content", **args)["error"]["code"] == -32602
    assert len(st.requests) == before


def test_client_refuses_other_collections_and_ids(site):
    w = who(site[0], "mara")[0]
    for kind, pid in (("users", 1), ("posts", "1?force=true"), ("posts", 0)):
        with pytest.raises(WPError):
            w.get(kind, pid)


def test_schema_check_covers_nested_lists():
    sch = {"type": "object", "properties": {"ids": {"type": "array", "items": {"type": "string", "maxLength": 3}}}}
    assert invalid({"ids": ["a", "b"]}, sch) is None
    assert "ids[1]" in invalid({"ids": ["a", 2]}, sch) and "too long" in invalid({"ids": ["abcd"]}, sch)


@pytest.mark.parametrize("html", ['<script>x</script>', '<img src=x onerror=alert(1)>', '<a href="javascript:alert(1)">x</a>',
                                  '<a href="java&#115;cript:alert(1)">x</a>', '<a href="java\tscript:alert(1)">x</a>', '<iframe src="//x"></iframe>',
                                  '<svg/onload=alert(1)>', '<SCRIPT >x</SCRIPT>', '<form action="//x"></form>', '<p\nonclick="x()">y</p>'])
def test_active_html_is_never_proposed(site, tmp_path, html):
    url, wp_site = site
    s = Server(who(url, "claude-mcp")[0], C.Store(tmp_path / "c.json"))
    old = wp_site.posts[105]["content"]
    r = call(s, "propose_edit", type="posts", id=105, content=old + html, reason="x")
    assert r["result"]["isError"] and "can't be proposed" in r["result"]["content"][0]["text"]
    assert call(s, "create_draft", title="t", content=html)["result"]["isError"]
    assert not s.store.data["sets"]


def test_plain_html_is_still_fine():
    assert C.active_html("<p>a</p>", '<p>Based on one = two, on a <a href="/x/">link</a> <img src="/a.jpg" alt="on hand">.</p>') is None


def test_the_proposer_is_whoever_the_server_signs_in_as(site, tmp_path):
    """created_by used to be a constant, so an agent on another login could review its own work."""
    url, _ = site
    w, user = who(url, "mara")
    s = Server(w, C.Store(tmp_path / "c.json"))
    call(s, "propose_fixes", title="x")
    with pytest.raises(C.Refused, match="proposed"):
        C.approve(s.store, "CS-1", user)


def test_the_same_edits_are_not_proposed_twice(site, tmp_path):
    s = Server(who(site[0], "claude-mcp")[0], C.Store(tmp_path / "c.json"))
    call(s, "propose_fixes", title="x")
    r = call(s, "propose_fixes", title="again")
    assert r["result"]["isError"] and "CS-1" in r["result"]["content"][0]["text"] and len(s.store.data["sets"]) == 1


# --- the stdio loop --------------------------------------------------------------

def test_bad_messages_do_not_end_the_server(site):
    url, _ = site
    env = {**os.environ, "WP_URL": url, "WP_USER": "claude-mcp", "WP_APP_PASSWORD": USERS["claude-mcp"][0]}
    lines = ["5", "[]", "null", '"x"', "{nope", '{"jsonrpc":"2.0","id":7,"method":"tools/call","params":[1]}', '{"jsonrpc":"2.0","id":8,"method":"ping"}']
    p = subprocess.run([sys.executable, "-m", "wpmcp", "serve"], input="\n".join(lines) + "\n", capture_output=True, text=True, env=env, cwd=ROOT, timeout=30)
    out = [json.loads(x) for x in p.stdout.splitlines()]
    assert p.returncode == 0 and len(out) == len(lines) and out[-1] == {"jsonrpc": "2.0", "id": 8, "result": {}}


def test_oversized_lines_are_skipped():
    assert list(read_lines(io.StringIO("x" * 50 + "\nok\n"), limit=16)) == [None, "ok"]


def test_internal_errors_do_not_leak(site, tmp_path, capsys):
    s = Server(who(site[0], "claude-mcp")[0], C.Store(tmp_path / "c.json"))
    s.wp.me = lambda: 1 / 0
    r = call(s, "site_overview")
    assert "ZeroDivision" not in json.dumps(r) and r["error"]["code"] == -32603
    assert "ZeroDivision" in capsys.readouterr().err


# --- who may decide ---------------------------------------------------------------

def test_an_author_cannot_decide_other_peoples_edits(site, tmp_path):
    url, _ = site
    mcp, _ = who(url, "claude-mcp")
    _, ivo = who(url, "ivo")
    store = C.Store(tmp_path / "c.json")
    cs = C.propose(store, mcp, findings(mcp), "x")
    mine = next(it for it in cs["items"] if it["target"].get("author") == ivo["id"] and it["risk"] == "normal")
    other = next(it for it in cs["items"] if it["target"].get("author") == 2 and it["target"]["type"] == "post")
    assert C.decide_item(store, cs["id"], mine["n"], ivo, "accepted")["decision"] == "accepted"
    for decision in ("accepted", "rejected"):
        with pytest.raises(C.Refused, match="someone else"):
            C.decide_item(store, cs["id"], other["n"], ivo, decision)
    with pytest.raises(C.Refused):
        C.reject(store, cs["id"], ivo)
    with pytest.raises(C.Refused):
        C.reject(store, cs["id"], dict(mcp.me(), login="claude-mcp"))
    with pytest.raises(C.Refused, match="no item"):
        C.revise_item(store, mcp, cs["id"], 99, ivo, "x")


# --- two processes, one file ---------------------------------------------------------

def test_two_stores_on_one_file_keep_both_changes(site, tmp_path):
    """The MCP server and the service each kept their own copy and the last save won."""
    url, _ = site
    mcp, _ = who(url, "claude-mcp")
    _, mara = who(url, "mara")
    a, b = C.Store(tmp_path / "c.json"), C.Store(tmp_path / "c.json")
    f = findings(mcp)
    C.propose(a, mcp, [x for x in f if x["check"] == "h1_in_content"], "one")
    C.propose(b, mcp, [x for x in f if x["check"] == "broken_internal_link"], "two")
    C.approve(a, "CS-2", mara)
    C.set_policy(b, mara, protected=[201])
    fresh = C.Store(tmp_path / "c.json").data
    assert [s["title"] for s in fresh["sets"]] == ["one", "two"] and fresh["sets"][1]["status"] == "approved" and fresh["policy"]["protected"] == [201]


def test_parallel_writers_lose_nothing(tmp_path):
    code = ("import sys; from wpmcp import changes as C\ns = C.Store(sys.argv[1])\n"
            "for i in range(25):\n    with s.tx():\n        s.log(sys.argv[2], 'x')\n        s.save()\n")
    ps = [subprocess.Popen([sys.executable, "-c", code, str(tmp_path / "c.json"), n], cwd=ROOT) for n in "abc"]
    assert [p.wait(60) for p in ps] == [0, 0, 0]
    log = C.Store(tmp_path / "c.json").data["log"]
    assert len(log) == 75 and [x["seq"] for x in log] == list(range(1, 76))


# --- writes ------------------------------------------------------------------------------

def test_direct_apply_puts_back_earlier_edits_when_one_fails(site, tmp_path):
    url, wp_site = site
    mcp, _ = who(url, "claude-mcp")
    w, mara = who(url, "mara")
    store = C.Store(tmp_path / "c.json")
    cs = C.propose(store, mcp, findings(mcp), "x")
    C.approve(store, cs["id"], mara)
    orig, before = w.update, {k: v["content"] for k, v in wp_site.posts.items()}

    def flaky(kind, pid, fields):
        if pid == 201:
            raise WPError(500, "boom", "disk full")
        return orig(kind, pid, fields)
    w.update = flaky
    with pytest.raises(C.Refused, match="put back"):
        C.apply(store, cs["id"], w, mara)
    assert store.get(cs["id"])["status"] == "approved" and {k: v["content"] for k, v in wp_site.posts.items()} == before
    assert wp_site.media[301]["alt_text"] == ""


def test_direct_apply_resumes_after_a_crash(site, tmp_path):
    url, _ = site
    mcp, _ = who(url, "claude-mcp")
    w, mara = who(url, "mara")
    store = C.Store(tmp_path / "c.json")
    cs = C.propose(store, mcp, findings(mcp), "x")
    C.approve(store, cs["id"], mara)
    orig, n = w.update, []

    def crash(*a):
        n.append(1)
        if len(n) == 3:
            raise KeyboardInterrupt
        return orig(*a)
    w.update = crash
    with pytest.raises(KeyboardInterrupt):
        C.apply(store, cs["id"], w, mara)
    w.update = orig
    again = C.Store(tmp_path / "c.json")
    assert again.get(cs["id"])["status"] == "applying" and again.get(cs["id"])["applied"]
    assert C.apply(again, cs["id"], w, mara)["status"] == "applied"
    assert len(again.get(cs["id"])["applied"]) == len(cs["items"])


def test_an_edit_made_while_the_release_waits_is_not_overwritten(env):  # noqa: F811
    """Checked when queued, written hours later: whatever a colleague did in between was lost."""
    svc, store, s = env
    cs = approve_all(svc, store, reject=(4,))
    wait = svc.apply("mara", cs)["wait_s"]
    svc.wp("mara").update("posts", 103, {"content": "<p>Ivo's new version.</p>"})
    svc.tick(wait)
    drain(svc)
    got = store.get(cs)
    n = str(next(it["n"] for it in got["items"] if it["target"]["id"] == 103))
    assert s["site"].posts[103]["content"] == "<p>Ivo's new version.</p>"
    assert got["verify"][n]["held"] and int(n) not in got["applied"] and got["status"] == "applied"


def test_verify_does_not_revert_a_colleagues_newer_text(env):  # noqa: F811
    svc, store, s = env
    svc.update_setting("nadia", "write_window", [0, 24])
    cs = approve_all(svc, store, reject=(4,))
    orig = svc._verify

    def late(p, j):
        it = svc._item(store.get(p["cs"]), p["n"])
        if it["target"]["id"] == 103:
            s["site"].posts[103]["content"] = "<p>Newer.</p>"
        return orig(p)
    svc.jobs.handler("edit.verify")(late)
    svc.apply("mara", cs)
    drain(svc)
    assert s["site"].posts[103]["content"] == "<p>Newer.</p>"


def test_images_past_the_first_hundred_are_seen(site):
    url, wp_site = site
    for i in range(1000, 1150):
        wp_site.media[i] = {"id": i, "file": f"{i}.jpg", "title": "x", "alt_text": "x", "caption": "", "post": 102}
    w = who(url, "mara")[0]
    assert len(w.media()) == 154 and w.get_media(1149)["id"] == 1149


# --- audit false alarms -------------------------------------------------------------------

def test_links_with_fragments_hosts_and_files_are_read_correctly(site):
    url, wp_site = site
    w = who(url, "claude-mcp")[0]
    host = "https://kestrel-outdoor.example"
    wp_site.posts[105]["content"] += (f'<p><a href="/blog/tent-care-guide/#drying">a</a> <a href="{host}/blog/tent-care-guide">b</a> '
                                      f'<a href="/wp-content/uploads/size-chart.pdf">c</a> <a href="https://other.example/gone/">d</a> <a href="{host}/blog/nope/">e</a></p>')
    broken = [f for f in findings(w) if f["check"] == "broken_internal_link" and f["target"]["id"] == 105]
    assert [f["href"] for f in broken] == [f"{host}/blog/nope/"]


# --- jobs, audit log, settings ---------------------------------------------------------------

def test_a_job_whose_worker_died_runs_again(tmp_path):
    t = [1000.0]
    s = Store(tmp_path / "s.db", clock=lambda: t[0])
    j, ran = Jobs(s, Audit(s)), []

    @j.handler("x")
    def x(p, job):
        ran.append(job["attempts"])
        if len(ran) == 1:
            raise KeyboardInterrupt  # the process is killed
    j.enqueue("x", {})
    with pytest.raises(KeyboardInterrupt):
        j.run_due()
    j2 = Jobs(Store(tmp_path / "s.db", clock=lambda: t[0]))
    j2.handler("x")(x)
    assert j2.run_due() == []            # still leased
    t[0] += Jobs.lease + 1
    assert j2.run_due()[0]["status"] == "done" and ran == [1, 2]


def test_a_job_that_always_kills_its_worker_is_parked(tmp_path):
    t = [1000.0]
    s = Store(tmp_path / "s.db", clock=lambda: t[0])
    j, dead = Jobs(s, Audit(s)), []
    j.on_dead = lambda job, why: dead.append(job["id"])
    j.handler("x")(lambda p, job: (_ for _ in ()).throw(KeyboardInterrupt))
    j.enqueue("x", {}, max_attempts=2)
    for _ in range(2):
        with pytest.raises(KeyboardInterrupt):
            j.run_due()
        t[0] += Jobs.lease + 1
    assert j.run_due() == [] and j.list("dead") and dead == [1]


def test_cutting_the_end_off_the_audit_log_shows(tmp_path):
    s = Store(tmp_path / "s.db")
    a = Audit(s)
    for i in range(3):
        a.record("u", "x", str(i))
    assert a.verify()["ok"]
    s.x("DELETE FROM audit WHERE seq=3")
    assert a.verify() == {"ok": False, "broken_at": 3}


@pytest.mark.parametrize("k,v", [("write_window", ["a", 3]), ("write_window", [23, 19]), ("write_window", [0, 99]), ("verify", "no"), ("max_attempts", 0),
                                 ("max_attempts", True), ("notify_channel", "<script>")])
def test_settings_are_validated(env, k, v):  # noqa: F811
    svc, _, _ = env
    old = svc.s.setting(k)
    with pytest.raises(ValueError):
        svc.update_setting("nadia", k, v)
    assert svc.s.setting(k) == old


def test_worker_runs_jobs_and_stops(env):  # noqa: F811
    svc, _, _ = env
    svc.run_audit("mara", "d1")
    w = Worker(svc, interval=0.01).start()
    for _ in range(300):
        if svc.s.list("health"):
            break
        threading.Event().wait(0.02)
    w.stop()
    assert svc.s.list("health") and not w.alive()


# --- the API ------------------------------------------------------------------------------------

@pytest.fixture
def api(env):  # noqa: F811
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from wpmcp.api import make_app
    return TestClient(make_app(env[0], TOKENS), raise_server_exceptions=False), env[0]


def test_api_needs_a_token(api):
    c, _ = api
    for h in ({}, {"X-User": "nadia"}, {"Authorization": "Bearer nope"}, {"Authorization": "Bearer "}, {"Authorization": TOKENS["nadia"]}):
        for path in ("/api/changesets", "/api/jobs", "/api/audit", "/api/logs", "/api/errors", "/api/health-history"):
            assert c.get(path, headers=h).status_code == 401, (path, h)
        assert c.post("/api/worker/run", headers=h).status_code == 401
    assert c.get("/api/health").json() == {"ok": True} and c.get("/api/ready").status_code == 200
    assert c.get("/docs").status_code == 404 and c.get("/openapi.json").status_code == 404


def test_api_roles(api):
    c, _ = api
    for path in ("/api/jobs", "/api/audit", "/api/logs", "/api/errors"):
        assert c.get(path, headers=as_user("ivo")).status_code == 403
        assert c.get(path, headers=as_user("claude-mcp")).status_code == 403
        assert c.get(path, headers=as_user("mara")).status_code == 200
    assert c.post("/api/worker/run", headers=as_user("claude-mcp")).status_code == 403
    assert c.put("/api/settings/verify", json={"value": False}, headers=as_user("mara")).status_code == 403
    assert c.put("/api/settings/verify", json={"value": "off"}, headers=as_user("nadia")).status_code == 409
    assert c.post("/api/errors/999/retry", headers=as_user("nadia")).status_code == 404


def test_api_limits_and_headers(api):
    c, svc = api
    r = c.put("/api/settings/verify", content=b"x" * (1024 * 1024 + 1), headers=as_user("nadia"))
    assert r.status_code == 413
    r = c.put("/api/settings/verify", content=(b"x" * 65536 for _ in range(40)), headers=as_user("nadia"))
    assert r.status_code == 413
    r = c.get("/api/changesets", headers=as_user("mara"))
    assert r.headers["x-content-type-options"] == "nosniff" and "default-src 'none'" in r.headers["content-security-policy"]
    svc.jobs.list = lambda *a, **k: 1 / 0
    r = c.get("/api/jobs", headers=as_user("mara"))
    assert r.status_code == 500 and "ZeroDivision" not in r.text


def test_api_refuses_weak_or_missing_tokens(env):  # noqa: F811
    pytest.importorskip("fastapi")
    from wpmcp.api import make_app
    for bad in ({}, {"mara": "short"}, {"mara": "x" * 30, "ivo": "x" * 30}):
        with pytest.raises(ValueError):
            make_app(env[0], bad)


def test_roles_still_refuse_unknown_people(env):  # noqa: F811
    with pytest.raises(Forbidden):
        env[0].run_audit("nobody", "d")


def test_slack_webhook_must_be_slacks(monkeypatch):
    from wpmcp.platform.adapters import NotConfigured, SlackWebhook
    a = SlackWebhook("Slack", ["SLACK_WEBHOOK_URL"])
    for url in ("http://hooks.slack.com/x", "https://169.254.169.254/latest", "https://hooks.slack.com.evil.example/x"):
        monkeypatch.setenv("SLACK_WEBHOOK_URL", url)
        with pytest.raises(NotConfigured):
            a.call("chat.postMessage", text="x")
