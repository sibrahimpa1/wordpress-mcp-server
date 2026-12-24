"""web/rules.js is a port of the Python rules. Both get the same input and must give the same answer."""
import copy
import json
import random
import shutil
import subprocess
from pathlib import Path

import pytest

from wpmcp import audit as A
from wpmcp import changes as C
from wpmcp import drafts, guard
from wpmcp import impact as I
from wpmcp import merge as M
from wpmcp import release as R
from wpmcp.fixture import MEDIA, POSTS, REDIRECTS, Store
from wpmcp.service import FAULTS, rehearse

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
RULES = Path(__file__).resolve().parent.parent / "web" / "rules.js"


def js(body, data):
    code = f"const R=require({json.dumps(str(RULES))});const D=JSON.parse(require('fs').readFileSync(0,'utf8'));process.stdout.write(JSON.stringify((function(){{{body}}})()))"
    r = subprocess.run(["node", "-e", code], input=json.dumps(data), capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def same(a, b):
    assert json.loads(json.dumps(a)) == b


def shuffled(rng, html):
    """A copy of a page with a few sentences or blocks changed, added or removed."""
    bs = M.blocks(html)
    for _ in range(rng.randint(0, 4)):
        i = rng.randrange(len(bs) + 1)
        op = rng.randrange(4)
        if op == 0 and i < len(bs):
            del bs[i]
        elif op == 1:
            bs.insert(i, f"<p>New {rng.randrange(3)}. More text!</p>")
        elif i < len(bs):
            ss = M.sentences(bs[i])
            j = rng.randrange(len(ss))
            ss[j] = ss[j].replace("the", rng.choice(["a", "our"])) if op == 2 else ss[j] + f"Extra {rng.randrange(3)}. "
            bs[i] = "".join(ss)
    return "".join(bs)


def cases(seed, n):
    rng = random.Random(seed)
    pages = [p["content"] for p in POSTS if p["id"] != 112]
    out = []
    for _ in range(n):
        base = rng.choice(pages)
        out.append([base, shuffled(rng, base), shuffled(rng, base)])
    return out


def site():
    st = Store()
    items = [st.rendered(x) for x in st.posts.values() if x["status"] == "publish"]
    return {"posts": [i for i in items if i["type"] == "post"], "pages": [i for i in items if i["type"] == "page"], "media": copy.deepcopy(MEDIA)}


def test_merge():
    cs = cases(1, 120)
    got = js("return D.map(c=>{const s=R.merge(...c);return [s,R.resolve(s,Object.fromEntries(R.conflicts(s).map(x=>[x.n,x.n%2?'live':'both']))),R.rewrite(c[0],c[1])]})", cs)
    n = 0
    for c, g in zip(cs, got):
        s = M.merge(*c)
        n += bool(M.conflicts(s))
        same([s, M.resolve(s, {x["n"]: "live" if x["n"] % 2 else "both" for x in M.conflicts(s)}), M.rewrite(c[0], c[1])], g)
    assert 10 < n < 110  # both outcomes are covered


def test_audit_impact_and_plan():
    s, rng, data = site(), random.Random(2), []
    items = s["posts"] + s["pages"]
    for _ in range(40):
        edits = []
        for n in range(1, rng.randint(2, 9)):
            i = rng.choice(items)
            f = rng.choice(["title", "content", "content", "meta._seo_description", "meta._seo_noindex", "alt_text"])
            t = {"type": i["type"], "id": i["id"], "title": i["title"]["raw"]}
            before, after = i["title"]["raw"], rng.choice(["Short", "A 2019 title that goes on and on and on until nobody reads the end of it"])
            if f == "content":
                before = i["content"]["raw"]
                to = rng.choice(items)["link"].replace("https://kestrel-outdoor.example", rng.choice(["", "https://kestrel-outdoor.example"]))
                after = shuffled(rng, before) + f'<p><a href="{to}">x</a> <a href="/nope/#a">y &amp; z</a></p>'
            elif f == "meta._seo_description":
                before, after = "", rng.choice(["", "Same words", "Clean, dry and store your tent so the coating and seams last for years."])
            elif f == "meta._seo_noindex":
                before, after = False, rng.choice([True, False])
            elif f == "alt_text":
                m = rng.choice(MEDIA)
                t, before, after = {"type": "media", "id": m["id"], "title": m["file"], "on": m["post"]}, "", rng.choice(["", "A tent"])
            edits.append({"cs": f"CS-{rng.randint(1, 2)}", "n": n, "target": t, "field": f, "before": before, "after": after, "risk": rng.choice(["normal", "normal", "high"])})
        data.append({"edits": edits, "size": rng.randint(1, 4)})
    got = js("return D.c.map(c=>[R.impact(D.s,c.edits,D.r,2026),R.plan(c.edits,D.s.posts,D.s.pages,c.size),R.facts(c.edits)])", {"s": s, "c": data, "r": REDIRECTS})
    for c, g in zip(data, got):
        same([I.impact(s["posts"], s["pages"], s["media"], c["edits"], REDIRECTS, 2026), R.plan(c["edits"], s["posts"], s["pages"], c["size"]), guard.facts(c["edits"])], g)
    f = A.audit(s["posts"], s["pages"], s["media"], REDIRECTS, 2026)
    same([[x["check"], x["severity"], x["target"]["id"]] for x in f], js("return R.audit(D.s.posts,D.s.pages,D.s.media,D.r,2026).map(x=>[x.check,x.severity,x.target.id])", {"s": s, "r": REDIRECTS}))


def test_links():
    hrefs = ["/a", "/a/", "/a/#x", "/a?b=1", "https://h.example/a", "HTTPS://H.example/a/", "https://other.example/a", "//h.example/a", "mailto:x@y.z", "tel:1", "#top", "a/b", "",
             "/wp-content/x.pdf", "/file.zip", "/wp-admin/x", " /a ", "/", "https://h.example"]
    same([A.local_path(h, "h.example") for h in hrefs], js("return D.map(h=>R.localPath(h,'h.example'))", hrefs))


def test_policy():
    rng, data = random.Random(3), []
    tools = list(guard.DEFAULT["tools"])
    for _ in range(60):
        agent = copy.deepcopy(guard.DEFAULT)
        for t in tools:
            agent["tools"][t] = {"on": rng.random() > 0.1, "per_hour": rng.randint(1, 6)}
        agent.update(pages_per_set=rng.randint(1, 8), pages_per_day=rng.randint(3, 20), max_rewrite=rng.randint(5, 90), fields=rng.sample(guard.FIELDS, 4))
        agent["two_person"] = {"pages": rng.randint(1, 9), "rewrite": rng.randint(1, 90), "exposed": rng.random() > 0.5}
        t, calls = 1000.0, []
        for seq in range(40):
            t += rng.choice([1.5, 60, 700.25, 9000])
            c = {"seq": seq, "t": t, "tool": rng.choice(tools)}
            if c["tool"].startswith("propose"):
                c["facts"] = {"pages": sorted(rng.sample(range(100, 125), rng.randint(1, 9))), "fields": rng.sample(guard.FIELDS, 1), "rewrite": rng.randint(0, 95)}
            calls.append(c)
        data.append([agent, calls])
    got = js("return D.map(([a,c])=>[R.replay(a,c),c.filter(x=>x.facts).map(x=>R.secondPerson(a,x.facts,x.seq%2?['Q-1']:[]))])", data)
    rules = set()
    for (agent, calls), g in zip(data, got):
        mine = guard.replay(agent, calls)
        rules |= {v["rule"] for v in mine.values() if v}
        same([mine, [guard.second_person(agent, c["facts"], ["Q-1"] if c["seq"] % 2 else []) for c in calls if "facts" in c]], g)
    assert rules == {"off", "rate", "field", "pages", "day", "rewrite"}


def test_draft_checks():
    art = "We tested twelve pairs in 2023."
    vals = ["", "  ", "Green tent on a line", "image of a tent", "tent tent tent", "x" * 126, "x" * 70, "x" * 161, "In 2023 " + "we wore them on wet rock and wrote down what happened to us, " * 2,
            "In 2024 " + "we wore them on wet rock and wrote down what happened to us. ", "Guaranteed dry feet on every single walk you will ever take in this life.", "Complete Backpacking Guide"]
    it = {"before": "The Complete Backpacking List"}
    got = js("return D.v.map(v=>['alt_text','meta._seo_description','title'].map(f=>R.DRAFT[f](v,D.it,D.art).every(x=>x[1])))", {"v": vals, "it": it, "art": art})
    assert [[drafts.check_alt(v) is None, drafts.check_meta(v, art) is None, drafts.check_title(v, it["before"]) is None] for v in vals] == got


def test_gate():
    pages = [{"status": s, "h1": h, "noindex": n, "words": w, "error": e} for s in (200, 500) for h in (0, 1) for n in (True, False) for w in (60, 70, 100) for e in (True, False)]
    pairs = [[a, b, d] for a in pages for b in pages for d in (0, -20)]
    same([R.gate(*p) for p in pairs], js("return D.map(p=>R.gate(...p))", pairs))


@pytest.mark.parametrize("fault", list(FAULTS))
def test_rehearsal_tells_what_the_service_does(fault):
    """The console's rehearsal against the real service releasing to the demo site over HTTP."""
    svc, store, _ = rehearse(fault, reject=(4,))
    rel, cs = svc.s.list("releases")[0], store.data["sets"][0]
    want = [{k: e[k] for k in ("wave", "what", "cs", "n", "page", "why") if k in e} for e in rel["events"]]
    s = site()
    edits = [dict(it, cs=cs["id"]) for it in C.accepted(cs)]
    got = js("const m=new Map(D.e.map(e=>[e.cs+':'+e.n,e]));const w=R.plan(D.e,D.s.posts,D.s.pages,3);return [w,R.simulate(w,m,D.f,103)]", {"e": edits, "s": s, "f": fault})
    assert got[0] == rel["waves"] and got[1] == want
