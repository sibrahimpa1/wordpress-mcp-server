"""Merging a proposal with a page that changed during the review."""
import pytest

from wpmcp import changes as C
from wpmcp import merge as M
from wpmcp.audit import audit
from wpmcp.fixture import REDIRECTS, USERS, serve
from wpmcp.wp import WP

BASE = "<h2>Fit</h2><p>One is first. Two is second. Three is third.</p><p>Last words.</p>"


def who(url, login):
    w = WP(url, login, USERS[login][0])
    return w, dict(w.me(), login=login)


@pytest.fixture
def desk(tmp_path):
    url, site, srv = serve()
    mcp, _ = who(url, "claude-mcp")
    w, mara = who(url, "mara")
    yield site, C.Store(tmp_path / "c.json"), mcp, w, mara, url
    srv.shutdown()


def test_far_apart_changes_merge():
    s = M.merge(BASE, BASE.replace("One is first", "One leads"), BASE.replace("Three is third", "Three trails").replace("Last", "Final"))
    assert not M.conflicts(s)
    assert M.resolve(s, {}) == "<h2>Fit</h2><p>One leads. Two is second. Three trails.</p><p>Final words.</p>"


def test_neighbouring_sentences_are_a_conflict():
    """Two people rewriting text side by side may contradict each other, so a person looks."""
    s = M.merge(BASE, BASE.replace("One is first", "One leads"), BASE.replace("Two is second", "Two leads"))
    c, = M.conflicts(s)
    assert c["proposed"].startswith("<p>One leads. Two is second") and c["live"].startswith("<p>One is first. Two leads")
    assert "One is first. Two leads." in M.resolve(s, {0: "live"})
    assert "Written by hand." in M.resolve(s, {"0": {"text": "<p>Written by hand. "}})
    with pytest.raises(ValueError):
        M.resolve(s, {})


def test_merge_laws():
    x, y = BASE.replace("Two", "2"), BASE + "<p>More.</p>"
    assert M.resolve(M.merge(BASE, x, BASE), {}) == x and M.resolve(M.merge(BASE, BASE, y), {}) == y
    assert M.resolve(M.merge(BASE, x, x), {}) == x


def test_deleted_against_edited_is_a_conflict():
    assert M.conflicts(M.merge(BASE, BASE.replace("<p>Last words.</p>", ""), BASE.replace("Last", "Final")))


def test_clean_merge_keeps_both_and_needs_a_new_approval(desk):
    site, store, mcp, w, mara, _ = desk
    f = [x for x in audit(w.list("posts"), w.list("pages"), w.media(), REDIRECTS) if x["check"] == "broken_internal_link"]
    cs = C.propose(store, mcp, f, "link")["id"]
    C.approve(store, cs, mara)
    w.update("posts", 103, {"content": site.posts[103]["content"].replace("Wet feet", "Wet feet and what to do")})
    with pytest.raises(C.Refused, match="changed after the proposal"):
        C.apply(store, cs, w, mara)
    assert C.merge_live(store, w, cs, mara) == {"merged": [1], "conflicts": [], "already": []}
    got = store.get(cs)
    assert got["status"] == "proposed" and got["approvals"] == [] and got["items"][0]["decision"] is None
    C.approve(store, cs, mara)
    C.apply(store, cs, w, mara)
    assert "Wet feet and what to do" in site.posts[103]["content"] and "/blog/gaiters-guide/" in site.posts[103]["content"]
    C.rollback(store, cs, w, mara)
    assert "Wet feet and what to do" in site.posts[103]["content"] and "old-gaiter-guide" in site.posts[103]["content"]


def test_conflict_blocks_approval_until_settled(desk):
    site, store, mcp, w, mara, _ = desk
    old = site.posts[110]["content"]
    cs = C.edit_proposal(store, mcp, "posts", 110, {"content": old.replace("Ours cost 35 euros", "Ours cost about as much as good socks")}, "x")["id"]
    w.update("posts", 110, {"content": old.replace("Ours cost 35 euros", "Ours cost 39 euros")})
    assert C.merge_live(store, w, cs, mara)["conflicts"] == [1]
    for fn in (lambda: C.approve(store, cs, mara), lambda: C.decide_item(store, cs, 1, mara, "accepted")):
        with pytest.raises(C.Refused, match="conflict"):
            fn()
    with pytest.raises(ValueError):
        C.settle_conflict(store, w, cs, 1, mara, {})
    with pytest.raises(C.Refused, match="a script"):
        C.settle_conflict(store, w, cs, 1, mara, {"0": {"text": "<script>x</script>"}})
    C.settle_conflict(store, w, cs, 1, mara, {"0": {"text": "Ours cost 39 euros, about as much as good socks, and last three winters. "}})
    C.approve(store, cs, mara)
    C.apply(store, cs, w, mara)
    assert "39 euros, about as much as good socks" in site.posts[110]["content"]


def test_keeping_the_live_text_drops_the_edit(desk):
    site, store, mcp, w, mara, _ = desk
    cs = C.edit_proposal(store, mcp, "posts", 105, {"title": "Which Water Filter?"}, "x")["id"]
    w.update("posts", 105, {"title": "Water Filters, Tested"})
    C.merge_live(store, w, cs, mara)
    it = C.settle_conflict(store, w, cs, 1, mara, {"0": "live"})
    assert it["already"] and it["decision"] == "rejected"


def test_same_change_made_by_hand_is_recognised(desk):
    site, store, mcp, w, mara, _ = desk
    cs = C.edit_proposal(store, mcp, "posts", 105, {"title": "Which Water Filter?"}, "x")["id"]
    w.update("posts", 105, {"title": "Which Water Filter?"})
    assert C.merge_live(store, w, cs, mara)["already"] == [1]


def test_agent_and_authors_without_rights_cannot_merge(desk):
    site, store, mcp, w, mara, url = desk
    cs = C.edit_proposal(store, mcp, "posts", 105, {"title": "Which Water Filter?"}, "x")["id"]
    ivo_w, ivo = who(url, "ivo")
    for ww, u in ((mcp, dict(mcp.me(), login="claude-mcp")), (ivo_w, ivo)):
        with pytest.raises(C.Refused):
            C.merge_live(store, ww, cs, u)
