"""House rules: an editor turns an edit down once, and the agent cannot propose it again."""
import json
import random

import pytest
from fastapi.testclient import TestClient

from wpmcp import changes as C
from wpmcp import house as H
from wpmcp.api import make_app

from test_parity import cases, js
from test_second_pass import agent
from test_service import TOKENS, as_user, env  # noqa: F401 - env is a fixture


def edit(before, after, field="content", pid=1, **kw):
    return {"target": dict({"type": "post", "id": pid}, **kw), "field": field, "before": before, "after": after}


def rule(kind, value=None, page=None, field=None, why=""):
    return {"id": "R-1", "kind": kind, "value": value, "page": page, "page_title": "A page" if page else None, "field": field, "why": why}


SEEN = [
    (rule("phrase", "cheap"), edit("<p>Boots</p>", "<p>CHEAP boots</p>"), True),
    (rule("phrase", "cheap"), edit("<p>Cheap boots</p>", "<p>Cheap, good boots</p>"), False),     # it was there already
    (rule("phrase", "cheap"), edit("<p>Boots</p>", "<p>Cheaper boots</p>"), False),               # another word
    (rule("phrase", "cheap"), edit("<p>Boots</p>", "<p>c<b>he</b>\u200bap boots</p>"), True),     # hidden in markup
    (rule("phrase", "cheap"), edit("<p>Boots</p>", '<p>Boots</p><img src="a.jpg" alt="cheap boots">'), True),
    (rule("phrase", "for ever"), edit("<p>x</p>", "<p>for</p>\n<p>ever</p>"), True),
    (rule("phrase", "forever"), edit("<p>x</p>", "<p>for</p><p>ever</p>"), False),
    (rule("phrase", "Don't wait"), edit("a", "Don\u2019t  wait", "title"), True),
    (rule("phrase", "\u010de\u0161alj"), edit("a", "\u010ce\u0161alj i \u0161ampon", "title"), True),
    (rule("keep", "35 euros"), edit("<p>Ours cost 35 euros.</p>", "<p>Ours cost 39 euros.</p>"), True),
    (rule("keep", "35 euros"), edit("<p>Ours cost 35 euros.</p>", "<p>About 35&nbsp;<i>euros</i> now.</p>"), False),
    (rule("keep", "35 euros"), edit("<p>Nothing.</p>", "<p>Else.</p>"), False),
    (rule("keep", "35 euros", page=2), edit("<p>35 euros</p>", "<p>x</p>"), False),
    (rule("lock", page=1, field="title"), edit("a", "b", "title"), True),
    (rule("lock", page=1, field="title"), edit("a", "b"), False),
    (rule("lock", page=7, field="alt_text"), edit("", "b", "alt_text", 301, on=7), True),
    (rule("lock", page=1, field="meta._seo_noindex"), edit(True, False, "meta._seo_noindex"), True),
    (rule("phrase", "x"), edit(True, False, "meta._seo_noindex"), False),
]


@pytest.mark.parametrize("r,it,want", SEEN)
def test_what_a_rule_stops(r, it, want):
    assert H.breaks(r, it) is want


def test_the_page_reads_rules_the_same_way():
    pairs = [[r, it] for r, it, _ in SEEN]
    rng = random.Random(4)
    for base, a, b in cases(11, 60):
        words = H.plain(base).split()
        i = rng.randrange(len(words) - 4)
        for kind in ("phrase", "keep"):
            pairs += [[rule(kind, " ".join(words[i:i + rng.randint(1, 4)]), why="Because"), edit(a, b)]]
    want = [[H.breaks(r, it), H.say(r)] for r, it in pairs]
    assert want == js("return D.map(([r,it])=>[R.breaks(r,it),R.say(r)])", pairs)
    assert {w[0] for w in want} == {True, False}


def test_a_rule_offered_for_an_edit_stops_that_edit():
    its = [edit(a, b) for _, a, b in cases(5, 40)] + [edit("Boots 2023", "Best boots ever", "title")]
    out = js("return D.map(it=>R.offers(it))", its)
    offered = [(k, v, it) for it, o in zip(its, out) for k in o for v in o[k]]
    assert len(offered) > 40
    assert all(H.breaks(rule(k, v), it) for k, v, it in offered)
    assert {k for k, _, _ in offered} == {"phrase", "keep"}


def test_reject_once_and_the_agent_hears_why(env):  # noqa: F811
    svc, store, _ = env
    api = TestClient(make_app(svc, TOKENS))
    cs = store.data["sets"][0]
    it = next(i for i in cs["items"] if i["field"] == "title")
    page = it["target"]["id"]
    r = api.post("/api/rules", json={"kind": "lock", "page": page, "field": "title", "why": "Readers link to it by name.", "from": {"set": cs["id"], "n": it["n"]}}, headers=as_user("mara"))
    assert r.status_code == 200 and r.json()["id"] == "R-1" and r.json()["page_title"] == it["target"]["title"]
    cs["status"] = "rejected"

    srv = agent(env)
    guide = srv.handle({"jsonrpc": "2.0", "id": 1, "method": "resources/read", "params": {"uri": "wpmcp://guidelines"}})["result"]["contents"][0]["text"]
    assert f'R-1: leave the title on "{it["target"]["title"]}" alone. Readers link to it by name.' in guide

    out = srv.run("propose_fixes", {"title": "Again"})
    new = store.get(out["change_set"])
    assert not [i for i in new["items"] if i["field"] == "title" and i["target"]["id"] == page]
    assert any("Readers link to it by name." in s["reason"] for s in out["skipped"])
    with pytest.raises(C.Blocked, match="Readers link to it"):
        srv.run("propose_edit", {"type": "posts", "id": page, "title": "Shorter", "reason": "SEO"})
    assert store.data["calls"][-1]["rule"] == "house" and store.data["calls"][-1]["outcome"] == "blocked"

    assert api.delete("/api/rules/R-1", headers=as_user("mara")).status_code == 200
    assert srv.run("propose_edit", {"type": "posts", "id": page, "title": "Shorter", "reason": "SEO"})["edits"] == 1


def test_drafts_follow_the_words_rules(env):  # noqa: F811
    svc, _, s = env
    svc.add_rule("nadia", {"kind": "phrase", "value": "cheap"})
    n = len(s["site"].posts)
    with pytest.raises(C.Blocked, match="cheap"):
        agent(env).run("create_draft", {"title": "Cheap tents", "content": "<p>x</p>"})
    assert len(s["site"].posts) == n


def test_people_are_not_bound_by_house_rules(env):  # noqa: F811
    svc, store, _ = env
    svc.add_rule("mara", {"kind": "phrase", "value": "bench"})
    it = next(i for i in store.data["sets"][0]["items"] if i["field"] == "alt_text")
    svc.review("mara", "revise", "CS-1", it["n"], "Three layers on a bench")
    assert it["after"] == "Three layers on a bench"


@pytest.mark.parametrize("bad", [
    {}, {"kind": "other"}, {"kind": "phrase"}, {"kind": "phrase", "value": " ... "}, {"kind": "phrase", "value": "x" * 201}, {"kind": "keep", "value": 5},
    {"kind": "lock", "field": "title"}, {"kind": "lock", "page": 101, "field": "slug"}, {"kind": "phrase", "value": "a", "page": True},
    {"kind": "phrase", "value": "a", "page": 9999}, {"kind": "phrase", "value": "a", "from": "CS-1"}, {"kind": "phrase", "value": "a", "from": {"set": "CS-1", "n": 99}}])
def test_a_bad_rule_is_refused_and_nothing_is_stored(env, bad):  # noqa: F811
    svc, store, _ = env
    api = TestClient(make_app(svc, TOKENS), raise_server_exceptions=False)
    assert 400 <= api.post("/api/rules", json=bad, headers=as_user("mara")).status_code < 500
    assert store.data["policy"]["house"] == []


def test_who_may_write_rules_and_no_doubles(env):  # noqa: F811
    svc, store, _ = env
    api = TestClient(make_app(svc, TOKENS))
    for who in ("ivo", "site-agent"):
        assert api.post("/api/rules", json={"kind": "phrase", "value": "cheap"}, headers=as_user(who)).status_code == 403
        assert api.delete("/api/rules/R-1", headers=as_user(who)).status_code == 403
    assert svc.add_rule("mara", {"kind": "phrase", "value": "cheap"})["id"] == "R-1"
    with pytest.raises(C.Refused, match="R-1 already"):
        svc.add_rule("nadia", {"kind": "phrase", "value": " CHEAP "})
    svc.drop_rule("mara", "R-1")
    assert svc.add_rule("mara", {"kind": "phrase", "value": "cheap"})["id"] == "R-2"
    assert C.Store(store.path).data["policy"]["house"][0]["id"] == "R-2"


def test_the_demo_writes_the_same_rule_as_the_service(env):  # noqa: F811
    import subprocess

    from wpmcp.page import WEB
    from wpmcp.sitebuild import payload
    ask = {"kind": "phrase", "value": "  Best  boots ", "page": 101, "why": " No superlatives. ", "from": {"set": "CS-1", "n": 1}}
    want = env[0].add_rule("mara", ask)
    code = "globalThis.window=globalThis;globalThis.PROOF=JSON.parse(require('fs').readFileSync(0,'utf8'));globalThis.Rules=require(%s);" % json.dumps(str(WEB / "rules.js"))
    code += (WEB / "demo.js").read_text(encoding="utf-8") + """
(async()=>{const S=await Desk.load(),ask=%s,out=await Desk.act('rule',ask);let twice='';try{await Desk.act('rule',ask);}catch(e){twice=e.message;}
Desk.user('ivo');let no='';try{await Desk.act('rule',{kind:'phrase',value:'z'});}catch(e){no=e.message;}
process.stdout.write(JSON.stringify([out,twice,no,S.policy.house.length]));})();""" % json.dumps(ask)
    r = subprocess.run(["node", "-e", code], input=json.dumps(payload()), capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    out, twice, no, n = json.loads(r.stdout)
    assert out == dict(want, id="R-2") and twice == "R-2 already says this" and no and n == 2
