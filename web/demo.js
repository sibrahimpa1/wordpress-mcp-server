/* The desk for the public demo: the same operations as the service API, on data held in the page.
   Refusals throw an Error with the message a person sees. */
const Desk = (function () {
  "use strict";
  const R = Rules, S = window.PROOF, DECIDABLE = ["proposed"];
  S.demo = true;
  const no = (m) => { throw new Error(m); };
  const me = () => Object.assign({ login: S.me }, S.users[S.me]);
  const can = (p) => (S.permissions[p] || []).indexOf(S.users[S.me].role) >= 0;
  const need = (p) => can(p) || no(`${S.users[S.me].name} (${S.users[S.me].role}) can't do this`);
  const set = (id) => S.sets.find((s) => s.id === id) || no("no change set " + id);
  const item = (cs, n) => cs.items.find((i) => i.n === n) || no(`${cs.id} has no item ${n}`);
  const record = (id) => S.posts.concat(S.pages).find((p) => p.id === id);
  const log = (what, extra, who) => S.log.push(Object.assign({ seq: S.log.length + 1, at: S.now, who: who || S.me, what }, extra));
  const editor = () => me().roles.some((r) => r === "editor" || r === "administrator");

  function live(it) {
    if (it.target.type === "media") return S.media.find((m) => m.id === it.target.id).alt_text;
    const p = record(it.target.id), f = it.field;
    return f === "title" || f === "content" ? p[f].raw : p.meta[f.split(".")[1]];
  }
  function write(it, v) {
    if (it.target.type === "media") { S.media.find((m) => m.id === it.target.id).alt_text = v; return; }
    const p = record(it.target.id), f = it.field;
    if (f === "title" || f === "content") p[f].raw = v; else p.meta[f.split(".")[1]] = v;
  }
  function reviewable(cs, n) {
    const it = item(cs, n), why = R.itemBlock(me(), cs, it);
    if (why) no(why);
    if (DECIDABLE.indexOf(cs.status) < 0) no(`${cs.id} is ${cs.status}; decisions are made before approval`);
    return it;
  }
  const open = (it) => it.conflict && no(`item ${it.n} conflicts with a change on the live page; settle that first`);
  const article = (it) => it.field === "meta._seo_description" ? R.textOf(record(it.target.id).content.raw) : "";
  function checked(it, text) {
    const bad = R.DRAFT[it.field] && R.DRAFT[it.field](text, it, article(it)).find((c) => !c[1]);
    if (bad) no("not saved: " + bad[0].toLowerCase());
  }
  function merged(it, text, now, segs) {
    it.merge = { base: it.before, proposed: it.after, segments: segs };
    it.before = now; it.after = text; delete it.conflict;
  }
  function already(it) { it.decision = "rejected"; it.note = "The live page already says this"; it.already = true; }

  const act = {
    decide(id, n, decision, note) {
      const cs = set(id), it = reviewable(cs, n);
      if (decision === "accepted") open(it);
      cs.approvals = []; it.decision = decision; it.note = note || "";
      log(decision ? "item " + decision : "item reset", { set: id, item: n });
    },
    revise(id, n, text) {
      const cs = set(id), it = reviewable(cs, n);
      open(it); checked(it, text);
      cs.approvals = []; it.claude_draft = it.claude_draft || it.after; it.after = text; it.edited_by = S.me; it.decision = "accepted";
      log("item rewritten", { set: id, item: n });
    },
    approve(id) {
      const cs = set(id), acc = R.accepted(cs);
      if (cs.status !== "proposed") no(`${id} is ${cs.status}, not waiting for approval`);
      if (!acc.length) no("every edit is rejected; reject the change set instead");
      const why = acc.map((i) => R.itemBlock(me(), cs, i)).find(Boolean);
      if (why) no(why);
      acc.forEach(open);
      if (cs.approvals.some((a) => a.by === S.me)) no("you already approved this; it needs a second person");
      acc.forEach((i) => { i.decision = "accepted"; });
      cs.approvals.push({ by: S.me, name: me().name });
      const two = R.secondPerson(S.policy.agent, R.facts(acc), cs.exposed);
      cs.status = cs.approvals.length >= (two ? 2 : 1) ? "approved" : "proposed";
      log(cs.status === "approved" ? "approved" : "gave the first approval", { set: id });
    },
    reject(id) {
      const cs = set(id), why = cs.items.map((i) => R.itemBlock(me(), cs, i)).find(Boolean);
      if (why) no(why);
      if (["proposed", "approved"].indexOf(cs.status) < 0) no(`${id} is ${cs.status}`);
      cs.status = "rejected"; log("rejected", { set: id });
    },
    reopen(id) {
      const cs = set(id);
      if (["rolled_back", "rejected"].indexOf(cs.status) < 0) no(`${id} is ${cs.status}`);
      const why = cs.items.map((i) => R.itemBlock(me(), cs, i)).find(Boolean);
      if (why) no(why);
      cs.status = "proposed"; cs.approvals = []; cs.applied = []; delete cs.release; delete cs.verify;
      log("reopened", { set: id });
    },
    merge(id) {
      const cs = set(id), why = R.accepted(cs).map((i) => R.itemBlock(me(), cs, i)).find(Boolean);
      if (["proposed", "approved", "stale"].indexOf(cs.status) < 0) no(`${id} is ${cs.status}; only an open change set can be merged`);
      if (why) no(why);
      const out = { merged: [], conflicts: [], already: [] };
      R.accepted(cs).forEach((it) => {
        const now = live(it);
        if (it.conflict || now === it.before) return;
        if (now === it.after) { already(it); out.already.push(it.n); return; }
        const segs = it.field === "content" ? R.merge(it.before, it.after, now) : [{ k: "conflict", n: 0, b: it.before, proposed: it.after, live: now }];
        it.decision = null;
        if (R.conflicts(segs).length) { it.conflict = { live: now, segments: segs }; out.conflicts.push(it.n); }
        else { merged(it, R.resolve(segs, {}), now, segs); out.merged.push(it.n); }
      });
      cs.approvals = []; cs.status = "proposed"; cs.facts = R.facts(cs.items);
      log("merged with the live page", Object.assign({ set: id }, out));
      return out;
    },
    settle(id, n, choices) {
      const cs = set(id), it = reviewable(cs, n), c = it.conflict || no(`item ${n} has no conflict`), text = R.resolve(c.segments, choices);
      if (text === null) no("every conflict needs a decision");
      if (it.field !== "content" && text !== c.live) checked(it, text);
      merged(it, text, c.live, c.segments);
      it.merge.choices = choices; it.decision = "accepted"; it.edited_by = S.me;
      if (text === c.live) already(it);
      cs.approvals = []; cs.facts = R.facts(cs.items);
      log("settled a conflict", { set: id, item: n });
    },
    release(ids, now) {
      need("changeset.apply");
      if (!ids.length) no("choose a change set");
      const seen = {}, edits = [];
      ids.forEach((id) => {
        const cs = set(id);
        if (cs.status !== "approved") no(`${id} is ${cs.status}; it must be approved first`);
        if (!cs.approvals.some((a) => a.by === S.me)) no("only the person who approved it can apply it");
        R.accepted(cs).forEach((it) => {
          const k = it.target.type + it.target.id + it.field;
          if (seen[k]) no(`${seen[k]} and ${id} both change the same field of ${it.target.title}; release one, then merge the other`);
          seen[k] = id;
          if (live(it) !== it.before) { cs.status = "stale"; log("stale", { set: id, item: it.n }); no(`${it.target.title} changed after the proposal; nothing was queued`); }
          edits.push(Object.assign({ cs: id }, it));
        });
      });
      const waves = R.plan(edits, S.posts, S.pages, S.settings.wave_size), rid = "R-" + (S.releases.length + 1);
      S.releases.push({ id: rid, by: S.me, sets: ids, waves, impact: R.impact(S, edits, S.redirects, S.year), events: [], why: null, _status: "scheduled", due: now ? S.now : S.now + windowWait() });
      ids.forEach((id) => { const cs = set(id); cs.status = "scheduled"; cs.release = rid; cs.verify = {}; });
      log("release scheduled", { release: rid });
      return rid;
    },
    /* demo only: the write window opens */
    run(rid) {
      const rel = S.releases.find((r) => r.id === rid), edits = new Map();
      rel.sets.forEach((id) => set(id).items.forEach((it) => edits.set(id + ":" + it.n, it)));
      rel.events = R.simulate(rel.waves, edits, "none");
      rel.events.filter((e) => e.what === "written").forEach((e) => { const cs = set(e.cs); write(item(cs, e.n), item(cs, e.n).after); cs.applied.push(e.n); cs.verify[e.n] = { ok: true }; });
      rel._status = "live"; S.now = Math.max(S.now, rel.due) + 240;
      rel.sets.forEach((id) => { set(id).status = "applied"; log("applied", { set: id }); });
      S.quarantine.forEach((q) => { if (q.status === "removing" && rel.sets.indexOf(q.set) >= 0) q.status = "removed"; });
    },
    cancel(rid) {
      need("release.cancel");
      const rel = S.releases.find((r) => r.id === rid);
      if (rel._status !== "scheduled") no("only a waiting release can be cancelled");
      rel._status = "cancelled";
      rel.sets.forEach((id) => { const cs = set(id); cs.status = "approved"; delete cs.release; });
      log("release cancelled", { release: rid });
    },
    rollback(id) {
      need("changeset.rollback");
      const cs = set(id), done = cs.items.filter((i) => cs.applied.indexOf(i.n) >= 0);
      if (cs.status !== "applied") no(`${id} is ${cs.status}; only applied change sets can be rolled back`);
      const late = done.find((i) => live(i) !== i.after);
      if (late) no(`${late.target.title} was edited again since; restore it from its WordPress revisions`);
      done.forEach((i) => write(i, i.before));
      cs.status = "rolled_back"; log("rolled back", { set: id });
    },
    policy(p) {
      need("policy.edit");
      if (p.agent) S.policy.agent = JSON.parse(JSON.stringify(p.agent));
      if (p.protected) S.policy.protected = p.protected.slice().sort((a, b) => a - b);
      if (p.max_items) S.policy.max_items = p.max_items;
      log("changed the agent policy", {});
    },
    quarantine(id, what) {
      need("policy.edit");
      if (!editor()) no("only an editor can clear planted instructions");
      const q = S.quarantine.find((x) => x.id === id);
      if (q.status !== "open") no(id + " is already settled");
      if (what === "release") { q.status = "released"; q.by = S.me; log("released withheld text", { quarantine: id }); return null; }
      const p = record(q.page.id), before = p.content.raw;
      const cs = {
        id: "CS-" + (S.sets.length + 1), title: "Remove planted text: " + p.title.raw, status: "proposed", created_by: "proofroom", skipped: [], approvals: [], applied: [], exposed: [], risk: "normal",
        items: [{ n: 1, target: { type: p.type, id: p.id, title: p.title.raw, link: p.link, author: p.author }, field: "content", before, after: before.replace(q.text, ""), source: "code", risk: "normal", finding: null, reason: "remove hidden text that gives orders to assistants" }],
      };
      cs.facts = R.facts(cs.items); S.sets.push(cs);
      q.status = "removing"; q.by = S.me; q.set = cs.id; log("proposed", { set: cs.id }, "proofroom");
      return cs.id;
    },
    replay(seq) {
      need("records.read");
      const c = S.calls.find((x) => x.seq === seq), then = { outcome: c.outcome, result: c.result || null, why: c.why || null };
      let now = then;
      if (c.tool === "audit_site") { const m = R.measure(S, S.redirects, S.year); now = { outcome: "ok", result: `${m.findings.length} findings, health ${m.summary.health}`, why: null }; }
      else if (c.tool === "site_overview") now = { outcome: "ok", result: `${S.posts.length} posts, ${S.pages.length} pages`, why: null };
      else if (c.tool === "get_content") now = { outcome: "ok", result: R.wordCount(record(c.args.id).content.raw) + " words", why: null };
      else if (c.tool === "search_content") { const q = c.args.query.toLowerCase(); now = { outcome: "ok", result: S.posts.concat(S.pages).filter((p) => (p.title.raw + p.content.raw).toLowerCase().indexOf(q) >= 0).length + " results", why: null }; }
      else no("Proposals are replayed by the service, not in this demo");
      return { seq, then, now, same: now.outcome === then.outcome && now.result === then.result };
    },
    setting(k, v) { need("settings.edit"); S.settings[k] = v; log("changed " + k.replace(/_/g, " "), {}); },
  };
  function windowWait() {
    const h = (S.now % 86400) / 3600, w = S.settings.write_window;
    return h >= w[0] && h < w[1] ? 0 : ((w[0] - h + 24) % 24) * 3600;
  }
  return {
    load: async () => S, can, live, windowWait,
    act: async (name, ...a) => act[name](...a),
    user: (login) => { S.me = login; },
  };
})();
