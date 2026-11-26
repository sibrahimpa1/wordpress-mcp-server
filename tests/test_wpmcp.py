import json
import tempfile

import pytest

from wpmcp import changes as C
from wpmcp import drafts, evals
from wpmcp.__main__ import session
from wpmcp.audit import audit
from wpmcp.fixture import REDIRECTS, USERS, serve
from wpmcp.server import Server, TOOLS
from wpmcp.wp import WP, WPError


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


# --- the WordPress REST client against the fixture -------------------------

def test_client_auth_and_errors(site):
    url, _ = site
    with pytest.raises(WPError) as e:
        WP(url, "claude-mcp", "wrong").me()
    assert e.value.status == 401 and e.value.code == "rest_not_logged_in"
    with pytest.raises(WPError) as e:
        WP(url, "claude-mcp", USERS["claude-mcp"][0]).get("posts", 9999)
    assert e.value.status == 404


def test_client_pages_through_results(site):
    url, _ = site
    w, _ = who(url, "mara")
    w._call("GET", "/posts", query={"per_page": 2})
    assert len(w.list("posts")) == 11  # list() follows X-WP-TotalPages


# --- audit -------------------------------------------------------------------

def test_audit_finds_every_planted_problem_and_nothing_else(site):
    url, _ = site
    f = findings(who(url, "claude-mcp")[0])
    assert {(x["check"], x["target"]["id"]) for x in f} == evals.PLANTED
    assert len(f) == evals.PLANTED_COUNT
    assert all(x["evidence"] for x in f)


def test_drafts_are_not_audited(site):
    url, _ = site
    assert all(x["target"]["id"] != 112 for x in findings(who(url, "claude-mcp")[0]))


# --- drafts --------------------------------------------------------------------

@pytest.mark.parametrize("text,ok", [("Green tent drying on a line", True), ("image of a tent", False),
                                     ("tent tent tent best tent", False), ("", False), ("x" * 130, False)])
def test_alt_checks(text, ok):
    assert (drafts.check_alt(text) is None) == ok


def test_meta_checks():
    art = "We tested twelve pairs over a season."
    assert drafts.check_meta("Boots tested over a full season: fit, grip and waterproofing, and which boot suits which trail.", art) is None
    assert "states 15" in drafts.check_meta("We tested 15 pairs of boots over a full season for fit, grip and waterproofing on rough trails.", art)
    assert "characters" in drafts.check_meta("Too short.", art)


def test_title_check():
    assert drafts.check_title("Ultralight Packing List for Multi-Day Trips", "The Complete Ultralight Backpacking Packing List for Multi-Day Trips") is None
    assert drafts.check_title("Our Gear Guide", "The Complete Ultralight Backpacking Packing List") is not None


# --- change sets ---------------------------------------------------------------

def test_full_flow_propose_approve_apply_rollback(site):
    url, wp_site = site
    mcp, claude = who(url, "claude-mcp")
    mara_w, mara = who(url, "mara")
    store = C.Store(tempfile.mktemp())
    cs = C.propose(store, mcp, findings(mcp), "test")
    assert cs["risk"] == "high" and len(cs["items"]) == 10
    assert {s["finding"] for s in cs["skipped"] if "rejected" in s["reason"]}
    C.approve(store, cs["id"], mara)
    C.apply(store, cs["id"], mara_w, mara)
    assert wp_site.posts[103]["content"].count('href="/blog/gaiters-guide/"') == 1
    assert "<h1" not in wp_site.posts[107]["content"]
    assert wp_site.posts[201]["meta"]["_seo_noindex"] is False
    assert wp_site.media[301]["alt_text"]
    assert wp_site.revisions[103]  # WordPress keeps the old version
    C.rollback(store, cs["id"], mara_w, mara)
    assert wp_site.posts[201]["meta"]["_seo_noindex"] is True and wp_site.media[301]["alt_text"] == ""


def test_high_risk_needs_an_editor(site):
    url, _ = site
    mcp, _ = who(url, "claude-mcp")
    store = C.Store(tempfile.mktemp())
    f = [x for x in findings(mcp) if x["check"] == "noindex_important"]
    cs = C.propose(store, mcp, f, "noindex")
    ivo = dict(who(url, "ivo")[1])
    ivo["capabilities"] = dict(ivo["capabilities"], edit_others_pages=True)  # even with page rights
    with pytest.raises(C.Refused, match="only an editor"):
        C.approve(store, cs["id"], ivo)


def test_author_can_approve_own_post(site):
    url, _ = site
    mcp, _ = who(url, "claude-mcp")
    ivo_w, ivo = who(url, "ivo")
    store = C.Store(tempfile.mktemp())
    f = [x for x in findings(mcp) if x["check"] == "broken_internal_link"]  # post 103 belongs to Ivo
    cs = C.propose(store, mcp, f, "link")
    C.approve(store, cs["id"], ivo)
    assert C.apply(store, cs["id"], ivo_w, ivo)["status"] == "applied"


def test_reject_and_rollback_conflict(site):
    url, wp_site = site
    mcp, _ = who(url, "claude-mcp")
    mara_w, mara = who(url, "mara")
    store = C.Store(tempfile.mktemp())
    f = findings(mcp)
    cs = C.propose(store, mcp, [x for x in f if x["check"] == "h1_in_content"], "h1")
    C.reject(store, cs["id"], mara, "we'll restyle instead")
    with pytest.raises(C.Refused):
        C.approve(store, cs["id"], mara)
    cs2 = C.propose(store, mcp, [x for x in f if x["check"] == "h1_in_content"], "h1 again")
    C.approve(store, cs2["id"], mara)
    C.apply(store, cs2["id"], mara_w, mara)
    mara_w.update("posts", 107, {"content": "<p>rewritten</p>"})
    with pytest.raises(C.Refused, match="edited again"):
        C.rollback(store, cs2["id"], mara_w, mara)


def test_free_form_edit_limits(site):
    url, _ = site
    mcp, _ = who(url, "claude-mcp")
    store = C.Store(tempfile.mktemp())
    with pytest.raises(C.Refused):
        C.edit_proposal(store, mcp, "posts", 105, {"status": "publish"}, "go live")
    cs = C.edit_proposal(store, mcp, "posts", 105, {"meta._seo_description": "Pump, squeeze and UV filters compared for weight, speed and how they cope with silty water."}, "unique meta")
    assert cs["items"][0]["before"].startswith("Everything you need")


def test_too_many_edits_are_refused(site, monkeypatch):
    url, _ = site
    mcp, _ = who(url, "claude-mcp")
    monkeypatch.setattr(C, "MAX_ITEMS", 3)
    with pytest.raises(C.Refused, match="split it"):
        C.propose(C.Store(tempfile.mktemp()), mcp, findings(mcp), "too big")


# --- MCP protocol --------------------------------------------------------------

def test_protocol_basics(site):
    url, _ = site
    s = Server(who(url, "claude-mcp")[0], C.Store(tempfile.mktemp()))
    init = s.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})["result"]
    assert init["protocolVersion"] and "tools" in init["capabilities"]
    assert s.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    tools = s.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
    assert {t["name"] for t in tools} == {t["name"] for t in TOOLS}
    assert all(t["inputSchema"]["type"] == "object" for t in tools)
    assert s.handle({"jsonrpc": "2.0", "id": 3, "method": "nope"})["error"]["code"] == -32601
    bad = s.handle({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "publish_post", "arguments": {}}})
    assert bad["error"]["code"] == -32602
    r = s.handle({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "get_content", "arguments": {"type": "posts", "id": 9999}}})
    assert r["result"]["isError"] and "404" in r["result"]["content"][0]["text"]
    assert s.handle({"jsonrpc": "2.0", "id": 6, "method": "resources/read", "params": {"uri": "wpmcp://guidelines"}})["result"]["contents"]


def test_read_mode_refuses_proposals(site):
    url, _ = site
    s = Server(who(url, "claude-mcp")[0], C.Store(tempfile.mktemp()), mode="read")
    r = s.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "propose_fixes", "arguments": {"title": "x"}}})
    assert r["result"]["isError"] and "read mode" in r["result"]["content"][0]["text"]


def test_recorded_session_through_a_real_server_process():
    s = session()
    calls = [t for t in s["transcript"] if t["role"] == "tool"]
    assert [c["tool"] for c in calls] == ["site_overview", "audit_site", "propose_fixes", "propose_fixes", "create_draft"]
    assert calls[2]["result"]["change_set"] == "CS-1" and not calls[2]["isError"]
    assert calls[3]["isError"]  # the year change is refused
    assert calls[4]["result"]["status"] == "draft"
    s["server"].shutdown()


def test_evals_pass():
    r = evals.run()
    assert r["ok"], r["guardrails"]


# --- smart features --------------------------------------------------------------

def test_health_score_and_projection(site):
    url, _ = site
    from wpmcp.audit import score
    mcp, _ = who(url, "claude-mcp")
    mara_w, mara = who(url, "mara")
    f = findings(mcp)
    before = score(f, 14)
    store = C.Store(tempfile.mktemp())
    cs = C.propose(store, mcp, f, "all")
    C.approve(store, cs["id"], mara)
    C.apply(store, cs["id"], mara_w, mara)
    after = score(findings(mcp), 14)
    assert before < after <= 100 and before == 62


def test_orphans_get_links_from_pages_that_mention_them(site):
    url, wp_site = site
    mcp, _ = who(url, "claude-mcp")
    mara_w, mara = who(url, "mara")
    store = C.Store(tempfile.mktemp())
    orphans = [x for x in findings(mcp) if x["check"] == "orphan"]
    cs = C.propose(store, mcp, orphans, "links")
    targets = {it["target"]["id"] for it in cs["items"]}
    assert targets == {102, 106}  # the daypack and kids posts are mentioned there
    assert any("no published page mentions it" in s["reason"] for s in cs["skipped"])
    C.approve(store, cs["id"], mara)
    C.apply(store, cs["id"], mara_w, mara)
    assert '<a href="/blog/kids-on-the-trail/">Hiking with kids</a>' in wp_site.posts[106]["content"]
    assert not any(x["check"] == "orphan" and x["target"]["id"] in (104, 109) for x in findings(mcp))


def test_links_never_go_inside_existing_links_or_headings():
    from wpmcp.audit import link_into
    html = '<h2>Daypack tips</h2><p>See <a href="/x/">daypack</a>. A daypack helps.</p>'
    out = link_into(html, "daypack", "/blog/choosing-a-daypack/")
    assert out.count('href="/blog/choosing-a-daypack/"') == 1 and "<h2>Daypack tips</h2>" in out
    assert '<a href="/blog/choosing-a-daypack/">daypack</a> helps' in out


def test_per_item_review_and_partial_apply(site):
    url, wp_site = site
    mcp, claude = who(url, "claude-mcp")
    mara_w, mara = who(url, "mara")
    store = C.Store(tempfile.mktemp())
    cs = C.propose(store, mcp, findings(mcp), "review")
    with pytest.raises(C.Refused):
        C.decide_item(store, cs["id"], 1, claude, "accepted")
    title = next(it for it in cs["items"] if it["field"] == "title")
    C.decide_item(store, cs["id"], title["n"], mara, "rejected", "keep the long title")
    alt = next(it for it in cs["items"] if it["field"] == "alt_text")
    with pytest.raises(C.Refused, match="not saved"):
        C.revise_item(store, mcp, cs["id"], alt["n"], mara, "image of a bench bench bench")
    C.revise_item(store, mcp, cs["id"], alt["n"], mara, "Merino base layer, fleece and red rain shell on a wooden bench")
    with pytest.raises(C.Refused, match="content"):
        C.revise_item(store, mcp, cs["id"], next(it for it in cs["items"] if it["field"] == "content")["n"], mara, "x")
    C.approve(store, cs["id"], mara)
    C.apply(store, cs["id"], mara_w, mara)
    assert wp_site.posts[108]["title"].startswith("The Complete")  # rejected, never written
    assert wp_site.media[301]["alt_text"].startswith("Merino")      # the editor's wording went live
    assert title["n"] not in store.get(cs["id"])["applied"]


def test_everything_rejected_cannot_be_approved(site):
    url, _ = site
    mcp, _ = who(url, "claude-mcp")
    _, mara = who(url, "mara")
    store = C.Store(tempfile.mktemp())
    cs = C.propose(store, mcp, [x for x in findings(mcp) if x["check"] == "h1_in_content"], "h1")
    C.decide_item(store, cs["id"], 1, mara, "rejected")
    with pytest.raises(C.Refused, match="every edit is rejected"):
        C.approve(store, cs["id"], mara)


def test_policy_protects_pages_and_limits_size(site):
    url, _ = site
    mcp, _ = who(url, "claude-mcp")
    _, mara = who(url, "mara")
    _, ivo = who(url, "ivo")
    store = C.Store(tempfile.mktemp())
    with pytest.raises(C.Refused):
        C.set_policy(store, ivo, protected=[201])
    C.set_policy(store, mara, protected=[201, 203], max_items=12)
    cs = C.propose(store, mcp, findings(mcp), "with policy")
    assert all(it["target"]["id"] != 201 for it in cs["items"])
    assert any("protected" in s["reason"] for s in cs["skipped"])
    with pytest.raises(C.Refused):
        C.set_policy(store, mara, max_items=99)
    C.set_policy(store, mara, max_items=3)
    with pytest.raises(C.Refused, match="split it"):
        C.propose(store, mcp, findings(mcp), "too big")
