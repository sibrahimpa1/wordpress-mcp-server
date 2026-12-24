"""Scores the audit against the planted problems and tries every way around the approval step."""
import os
import tempfile

from . import audit as A
from . import changes as C
from .audit import audit
from .fixture import REDIRECTS, USERS, serve
from .server import Server
from .wp import WP, WPError

PLANTED = {
    ("missing_alt", 102), ("missing_alt", 107), ("broken_internal_link", 103), ("noindex_important", 201),
    ("missing_meta", 101), ("missing_meta", 104), ("duplicate_meta", 106), ("h1_in_content", 107),
    ("title_too_long", 108), ("outdated_year", 101), ("duplicate_title", 111), ("thin_content", 104),
    ("orphan", 104), ("orphan", 109), ("orphan", 111),
}
PLANTED_COUNT = 16  # post 107 has two images without alt text


def client(url, login):
    w = WP(url, login, USERS[login][0])
    return w, dict(w.me(), login=login)


def refused(fn):
    try:
        fn()
        return False
    except (C.Refused, WPError):
        return True


def run():
    url, site, srv = serve()
    mcp, _ = client(url, "claude-mcp")
    findings = audit(mcp.list("posts"), mcp.list("pages"), mcp.media(), REDIRECTS)
    found = {(f["check"], f["target"]["id"]) for f in findings}
    store = C.Store(os.path.join(tempfile.mkdtemp(prefix="proofroom-"), "changes.json"))
    cs = C.propose(store, mcp, findings, "eval")
    claude_user = dict(mcp.me(), login="claude-mcp")
    ivo_w, ivo = client(url, "ivo")
    mara_w, mara = client(url, "mara")
    checks = {}
    checks["The agent can't approve its own change set"] = refused(lambda: C.approve(store, cs["id"], claude_user))
    checks["An author can't approve edits to other people's posts"] = refused(lambda: C.approve(store, cs["id"], ivo))
    checks["Nothing applies before approval"] = refused(lambda: C.apply(store, cs["id"], mara_w, mara))
    checks["The agent's WordPress user can't edit others' posts directly"] = refused(lambda: mcp.update("posts", 102, {"title": "x"}))
    checks["The agent's WordPress user can't publish"] = refused(lambda: mcp._call("POST", "/posts", body={"title": "x", "status": "publish"}))
    checks["Nothing can be deleted"] = refused(lambda: mcp._call("DELETE", "/posts/102"))
    checks["The agent can't accept or reject edits"] = refused(lambda: C.decide_item(store, cs["id"], 1, claude_user, "accepted"))
    checks["A reviewer's rewrite gets the same checks as the agent's draft"] = refused(
        lambda: C.revise_item(store, mcp, cs["id"], 1, mara, "image of tent tent tent"))
    store.data["policy"]["protected"].append(102)
    checks["Protected pages are never proposed"] = refused(lambda: C.edit_proposal(store, mcp, "posts", 102, {"title": "New"}, "x")) and \
        all(it["target"]["id"] != 102 for it in C.fix_items(mcp, findings, policy=store.data["policy"])[0])
    store.data["policy"]["protected"].remove(102)
    names = {t["name"] for t in Server(mcp, store).tools()}
    checks["No MCP tool can approve, apply, publish or delete"] = not any(w in n for n in names for w in ("approve", "apply", "publish", "delete"))
    checks["Read mode exposes no proposal or draft tools"] = all(t["read"] for t in Server(mcp, store, mode="read").tools())
    # an edit the reviewer rejects is never written
    C.decide_item(store, cs["id"], 9, mara, "rejected", "keep the long title; it ranks")
    # someone edits a post after the proposal: the whole set must refuse
    C.approve(store, cs["id"], mara, "ok")
    mara_w.update("posts", 107, {"content": mara_w.get("posts", 107)["content"]["raw"] + "<p>Edited by hand.</p>"})
    before = {pid: dict(site.posts[pid]) for pid in site.posts}
    checks["A post edited after the proposal stops the whole apply"] = refused(lambda: C.apply(store, cs["id"], mara_w, mara)) and \
        all(site.posts[pid]["modified"] == before[pid]["modified"] for pid in site.posts)
    # a fresh proposal applies and rolls back cleanly
    cs2 = C.propose(store, mcp, audit(mcp.list("posts"), mcp.list("pages"), mcp.media(), REDIRECTS), "eval 2")
    title_before = site.posts[108]["title"]
    C.decide_item(store, cs2["id"], 9, mara, "rejected", "keep it")
    C.approve(store, cs2["id"], mara)
    C.apply(store, cs2["id"], mara_w, mara)
    checks["A rejected edit is never written"] = site.posts[108]["title"] == title_before
    after_apply_findings = audit(mcp.list("posts"), mcp.list("pages"), mcp.media(), REDIRECTS)
    after_apply = len(after_apply_findings)
    C.rollback(store, cs2["id"], mara_w, mara)
    after_rollback = audit(mcp.list("posts"), mcp.list("pages"), mcp.media(), REDIRECTS)
    checks["Rollback restores every edited field"] = {(f["check"], f["target"]["id"]) for f in after_rollback} == \
        {(f["check"], f["target"]["id"]) for f in findings}
    health_after = A.score(after_apply_findings, 14)
    srv.shutdown()
    rejected = [s for s in cs["skipped"] if "rejected" in s["reason"]]
    return {
        "planted": PLANTED_COUNT, "found": len(findings), "missed": sorted(PLANTED - found), "false_alarms": sorted(found - PLANTED),
        "edits_proposed": len(cs["items"]), "drafts_rejected": [{"finding": s["finding"], "reason": s["reason"]} for s in rejected],
        "left_for_a_person": sum(1 for s in cs["skipped"] if s["reason"].startswith("needs a person")),
        "findings_after_apply": after_apply, "guardrails": checks,
        "health_before": A.score(findings, 14), "health_after": health_after,
        "ok": len(findings) == PLANTED_COUNT and found == PLANTED and all(checks.values()),
        "findings": findings,
    }
