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

  /* The demo site's pictures, drawn from their captions. */
  const pic = (body) => `<svg viewBox="0 0 640 300" aria-hidden="true">${body}</svg>`;
  const garment = (x, y, r, c, d, extra) => `<g transform="translate(${x} ${y}) rotate(${r})"><path d="M-58-70 -22-82Q0-66 22-82L58-70 88 0 62 14 52-14V84Q0 92-52 84V-14L-62 14-88 0Z" fill="${c}"/><path d="M-22-82Q0-52 22-82" fill="none" stroke="${d}" stroke-width="6"/>${extra || ""}</g>`;
  const PICS = {
    301: pic(`<path fill="#d9a873" d="M0 0h640v300H0z"/><g fill="none" stroke="#b9854f" stroke-width="3"><path d="M0 74h640M0 150h640M0 226h640"/><path d="M60 24q60 18 130 4M380 110q70 16 150 0M120 190q90-14 170 4M430 262q70 14 140 0" opacity=".5"/></g>` +
      garment(140, 146, -5, "#f4efe6", "#d8cfbf") + garment(322, 150, 3, "#4f7f8c", "#3a626d", `<path d="M0-62V86" stroke="#d8e8ec" stroke-width="5"/>`) + garment(506, 148, -2, "#d8434e", "#a82c37", `<path d="M0-62V86" stroke="#7c1b25" stroke-width="5"/><path d="M-30-82Q0-124 30-82Q0-62-30-82Z" fill="#b5303b"/>`)),
    303: pic(`<path fill="#cfe7f3" d="M0 0h640v300H0z"/><circle cx="540" cy="62" r="30" fill="#ffe08a"/><path fill="#a9cfa0" d="M0 190q110-60 230-20t220-14 190 14v130H0z"/><path fill="#7fb377" d="M0 232q160-34 330-8t310-10v86H0z"/><path d="M70 262V60M570 262V60" stroke="#8a5f3c" stroke-width="10" stroke-linecap="round"/><path d="M70 72Q320 104 570 72" fill="none" stroke="#5b5b5b" stroke-width="3"/>` +
      `<path d="M196 88Q320 104 444 88 470 170 452 232 320 262 188 232 170 170 196 88Z" fill="#3f8f5a"/><path d="M262 95Q236 170 250 246M378 95Q404 170 390 246" fill="none" stroke="#2c6c42" stroke-width="4"/><path d="M320 98Q288 170 292 250 320 254 348 250 352 170 320 98Z" fill="#2c6c42"/><g fill="#f2b84b"><path d="M208 78h9v24h-9zM300 86h9v24h-9zM424 78h9v24h-9z"/></g><g fill="#fff" opacity=".85"><ellipse cx="150" cy="46" rx="42" ry="13"/><ellipse cx="182" cy="38" rx="28" ry="13"/></g>`),
    304: pic(`<path fill="#4d9468" d="M0 0h640v300H0z"/><path fill="#3f8259" d="M0 176 640 84v216H0z"/><path d="M0 166 640 74M0 190 640 98" stroke="#2f6646" stroke-width="3"/><path d="M0 178 640 86" stroke="#e9f3ec" stroke-width="4" stroke-dasharray="14 10"/><path d="M0 178 330 131" stroke="#dff4ff" stroke-width="22" stroke-linecap="round" opacity=".62"/>` +
      `<g transform="translate(334 128) rotate(-36)"><path d="M0-7 30-13V13L0 7Z" fill="#c3ccd2"/><path d="M30-28H190L214-36V36L190 28H30Z" fill="#f5f2ea"/><path d="M60-28H150V28H60Z" fill="#e2574c"/><path d="M76-8h58M76 8h38" stroke="#fff" stroke-width="6" stroke-linecap="round"/></g>`),
    305: pic(`<path fill="#8aa07a" d="M0 0h640v300H0z"/><path fill="#e8a04c" d="M54 34 590 22 604 270 40 280Z"/><path fill="none" stroke="#c98235" stroke-width="3" d="M70 50 574 38 587 254 57 264Z"/><rect x="96" y="82" width="150" height="66" rx="33" fill="#3d5f8f"/><path d="M130 82v66M212 82v66" stroke="#223c61" stroke-width="7"/><g transform="translate(330 116)"><circle r="40" fill="#cdd3d8"/><circle r="26" fill="#939ca4"/><path d="M-52 0h104M0-52V52" stroke="#5c656d" stroke-width="7" stroke-linecap="round"/></g>` +
      `<g transform="translate(456 78)"><rect width="42" height="84" rx="12" fill="#5fb0d6"/><rect x="9" y="-15" width="24" height="18" rx="5" fill="#2f6f91"/><path d="M8 30h26" stroke="#fff" stroke-width="5"/></g><g stroke-linecap="round" stroke-width="8"><path d="M104 224 520 196M110 246 524 222" stroke="#3a3a3a"/><path d="M104 224l44-3M110 246l44-3" stroke="#d8434e" stroke-width="13"/></g>`),
  };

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
      if (["rolled_back", "rejected", "approved"].indexOf(cs.status) < 0) no(`${id} is ${cs.status}`);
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
    rule(r) {
      need("policy.edit");
      if (!editor()) no("only an editor can write house rules");
      const lock = r.kind === "lock", list = S.policy.house, value = lock ? null : (r.value || "").trim().replace(/\s+/g, " ");
      if (lock ? r.page == null || !r.field : !/[\p{L}\p{N}]/u.test(value) || value.length > 200) no(lock ? "choose the page and the field to leave alone" : "write the words the rule is about, 200 characters at most");
      const page = r.page == null ? null : r.page, twin = list.find((x) => x.kind === r.kind && x.page === page && (lock ? x.field === r.field : R.plain(x.value) === R.plain(value)));
      if (twin) no(twin.id + " already says this");
      S.policy.house_n = (S.policy.house_n || 0) + 1;
      const out = { id: "R-" + S.policy.house_n, kind: r.kind, value, field: lock ? r.field : null, page, page_title: page == null ? null : record(page).title.raw, why: (r.why || "").trim().slice(0, 300), by: S.me, from: r.from || null };
      list.push(out); log("added house rule", { rule: out.id });
      return out;
    },
    unrule(id) {
      need("policy.edit");
      S.policy.house = S.policy.house.filter((x) => x.id !== id); log("removed house rule", { rule: id });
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
      const gone = q.status === "removing" && ["rejected", "rolled_back"].indexOf(set(q.set).status) >= 0;
      if (q.status !== "open" && !gone) no(id + " is already settled");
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
      if (c.tool === "audit_site") { const m = R.measure(S, S.redirects, S.year, S.live); now = { outcome: "ok", result: `${m.findings.length} findings, health ${m.summary.health}`, why: null }; }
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
    load: async () => S, picture: (id) => PICS[id], can, live, windowWait,
    act: async (name, ...a) => act[name](...a),
    user: (login) => { S.me = login; },
  };
})();
