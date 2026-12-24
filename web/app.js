/* The console. Desk (demo.js or live.js) holds the data and the operations, Rules the logic. */
(function () {
  "use strict";
  const R = Rules, app = document.getElementById("app"), toastBox = document.getElementById("toast");
  const REPO = "https://github.com/sibrahimpa1/wordpress-mcp-server";
  let S = null, route = [], busy = false, lastPlace = "";
  /* what a person has typed or picked but not saved */
  const ui = { edit: null, choices: {}, pick: null, fault: "none", run: null, step: 0, limits: null, check: "", session: "", replay: {}, listOpen: false };

  // ---------- small helpers ----------
  function h(tag, attrs, ...kids) {
    const e = document.createElement(tag);
    Object.entries(attrs || {}).forEach(([k, v]) => {
      if (v === null || v === undefined || v === false) return;
      if (k.slice(0, 2) === "on") e.addEventListener(k.slice(2), v);
      else if (k === "class") e.className = v;
      else if (k === "value" || k === "checked" || k === "disabled") e[k] = v;
      else e.setAttribute(k, v === true ? "" : v);
    });
    kids.flat(9).forEach((c) => { if (c !== null && c !== undefined && c !== false) e.append(c.nodeType ? c : String(c)); });
    return e;
  }
  const plural = (n, one, many) => `${n} ${n === 1 ? one : many || one + "s"}`;
  const cap = (s) => !s ? "" : /^[a-z]+_/.test(s) ? s : s[0].toUpperCase() + s.slice(1);
  const clock = (t) => new Date(t * 1000).toISOString().slice(11, 16);
  const day = (t) => new Date(t * 1000).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });
  const when = (t) => typeof t === "number" ? `${day(t)}, ${clock(t)}` : String(t || "").slice(0, 16).replace("T", " ");
  const person = (l) => l === "proofroom" ? "Proofroom" : l === "system" ? "System" : (S.users[l] || { name: l }).name;
  const pages = () => S.posts.concat(S.pages);
  const pageOf = (id) => pages().find((p) => p.id === id);
  const setOf = (id) => S.sets.find((s) => s.id === id);
  const go = (to) => { location.hash = "#" + to; };
  const can = (p) => Desk.can(p);
  const me = () => Object.assign({ login: S.me }, S.users[S.me]);
  const pid = (it) => it.target.on || it.target.id;
  const btn = (label, fn, o) => h("button", Object.assign({ type: "button", class: "btn", onclick: fn }, o), label);
  const kbd = (k) => h("kbd", { "aria-hidden": "true" }, k);

  let toastTimer = 0;
  function toast(msg, undo, bad) {
    clearTimeout(toastTimer);
    toastBox.replaceChildren(h("div", { class: bad ? "bad" : "" }, h("span", {}, msg), undo && btn("Undo", () => { toastBox.replaceChildren(); undo(); }, { class: "link" })));
    toastTimer = setTimeout(() => toastBox.replaceChildren(), bad ? 8000 : 6000);
  }
  async function act(name, args, done) {
    if (busy) return;
    busy = true;
    try {
      const out = await Desk.act(name, ...args);
      S = await Desk.load();
      busy = false;
      if (done) done(out);
      render();
    } catch (e) {
      busy = false;
      if (e.auth) return signIn();
      try { S = await Desk.load(); } catch (x) { if (x.auth) return signIn(); }
      render();
      toast(cap(e.message), null, true);
    }
  }

  // ---------- words for things ----------
  const CHECK = {
    missing_alt: "Missing alt text", broken_internal_link: "Broken link", noindex_important: "Hidden from search", missing_meta: "No meta description", duplicate_meta: "Repeated meta description",
    h1_in_content: "Second page heading", title_too_long: "Long title", outdated_year: "Old year in title", duplicate_title: "Repeated title", thin_content: "Thin content", orphan: "No links to this post",
  };
  const FIELD = { alt_text: "Alt text", title: "Title", content: "Text", "meta._seo_description": "Meta description", "meta._seo_noindex": "Search visibility" };
  const TIER = ["Alt text", "Meta descriptions", "Titles and text", "Search visibility"];
  const FAULTS = {
    none: "Nothing goes wrong", outage: "WordPress is down for a minute", error: "A page shows an error after saving", noindex: "A plugin hides a page from search",
    plugin: "A plugin shortens a description", edited: "A colleague edits a page while it waits",
  };
  const STATUS = { proposed: "In review", approved: "Approved", scheduled: "Scheduled", running: "Releasing", applied: "Live", rolled_back: "Rolled back", rejected: "Rejected", stale: "Page changed", live: "Live", rolling_back: "Rolling back", cancelled: "Cancelled", partial: "Partly live" };
  const status = (s) => STATUS[s] || cap(String(s).replace(/_/g, " "));
  function linkChange(it) {
    const a = R.links(it.before), b = R.links(it.after);
    const gone = a.filter((x) => !b.some((y) => y[0] === x[0] && y[1] === x[1])), added = b.filter((x) => !a.some((y) => y[0] === x[0] && y[1] === x[1]));
    return { gone, added };
  }
  function kind(it) {
    if (it.field !== "content") return FIELD[it.field];
    if (it.conflict) return "Text";
    const h1 = (s) => (s.match(/<h1[\s>]/gi) || []).length, l = linkChange(it);
    if (h1(it.after) < h1(it.before)) return "Heading level";
    if (l.added.length && l.gone.length) return "Link address";
    if (l.added.length) return "New link";
    return "Text";
  }

  // ---------- marks on the page ----------
  const TOK = /<!--[^]*?-->|<a\s[^>]*>[^]*?<\/a>\s*|<[^>]+>|[^<\s]+\s*|\s+|</g;
  const bare = (x) => R.textOf(x.replace(/<!--[^]*?-->/g, "")).replace(/\s+/g, " ").trim();
  const isTag = (t) => t[0] === "<" && !/^<a\s/i.test(t) && t.slice(0, 4) !== "<!--";
  function wrap(tokens, tag, dropTags) {
    let out = "", run = "";
    const flush = () => { const t = run.trimEnd(); if (run) out += t ? `<${tag}>${t}</${tag}>` + run.slice(t.length) : run; run = ""; };
    tokens.forEach((t) => { if (isTag(t)) { flush(); if (!dropTags) out += t; } else run += t; });
    flush();
    return out;
  }
  /* before and after as one piece of html, with pr-del and pr-ins around what differs */
  function redline(before, after) {
    const a = before.match(TOK) || [], b = after.match(TOK) || [], ops = [];
    let i = 0, j = 0;
    const push = (k, x, y) => { const l = ops[ops.length - 1]; if (l && l.k === k) { l.a.push(...x); l.b.push(...y); } else ops.push({ k, a: x, b: y }); };
    R.lcs(a, b).concat([[a.length, b.length]]).forEach(([x, y]) => {
      if (i < x || j < y) push("diff", a.slice(i, x), b.slice(j, y));
      if (x < a.length) push("same", [a[x]], [a[x]]);
      i = x + 1; j = y + 1;
    });
    /* two changes with a word or two between them read better as one */
    const joined = [];
    ops.forEach((o, n) => {
      const l = joined[joined.length - 1];
      if (o.k === "same" && l && n < ops.length - 1 && o.a.length <= 2 && !o.a.some(isTag)) o = { k: "diff", a: o.a, b: o.b };
      const p = joined[joined.length - 1];
      if (p && p.k === o.k) { p.a = p.a.concat(o.a); p.b = p.b.concat(o.b); } else joined.push(o);
    });
    return joined.map((o) => {
      if (o.k === "same") return o.a.join("");
      const x = o.a.join(""), y = o.b.join(""), was = x.match(/^<(h[1-6])[\s>]/i), now = y.match(/^<(h[1-6])[\s>]/i);
      if (was && now && o.a.length === 1 && o.b.length === 1) return y.replace(/^<(h[1-6])/i, `<$1 data-was="${was[1]}"`);
      if (bare(x) === bare(y)) return x.indexOf("<!--") >= 0 ? wrap(o.a, "pr-del", true) + wrap(o.b, "pr-ins") : wrap(o.b, "pr-ins");
      const whole = !o.b.length && /^<(p|h[1-6]|ul|ol|blockquote)[\s>]/i.test(x) && /<\/(p|h[1-6]|ul|ol|blockquote)>\s*$/i.test(x);
      return wrap(o.a, "pr-del", !whole) + wrap(o.b, "pr-ins");
    }).join("");
  }
  const ALLOWED = new Set("p h1 h2 h3 h4 h5 h6 ul ol li strong em b i blockquote figure figcaption table thead tbody tr td th code pre br hr sup sub span div section".split(" "));
  /* Page html comes from the site, so it is rebuilt from a short list of tags with no attributes. */
  function paper(html, n) {
    const doc = new DOMParser().parseFromString("<body>" + html, "text/html"), out = document.createDocumentFragment();
    const mark = (tag, cls) => h(tag, { class: cls, "data-item": n });
    (function walk(from, to) {
      from.childNodes.forEach((c) => {
        if (c.nodeType === 3) { to.append(c.data); return; }
        if (c.nodeType === 8) { if (!/^\s*\/?wp:/.test(c.data)) to.append(h("span", { class: "hidden-text", title: "Hidden comment in the page" }, c.data.trim())); return; }
        if (c.nodeType !== 1) return;
        const t = c.tagName.toLowerCase();
        let e = null;
        if (t === "pr-ins") e = mark("ins", "m");
        else if (t === "pr-del") e = mark("del", "m");
        else if (t === "pr-live") e = h("span", { class: "theirs", title: "Changed on the live page" });
        else if (t === "pr-conf") { e = mark("span", "conf"); e.dataset.conf = c.getAttribute("n"); }
        else if (t === "a") e = h("span", { class: "a", title: c.getAttribute("href") || "" });
        else if (t === "img") {
          const id = +((c.getAttribute("class") || "").match(/\bwp-image-(\d+)/) || [])[1], m = S.media.find((x) => x.id === id);
          to.append(h("span", { class: "photo", "data-media": id || "" }, h("span", { class: "file" }, m ? m.file || (m.source_url || "").split("/").pop() || "Image " + id : "Image")));
          return;
        } else if (ALLOWED.has(t)) { e = h(t); if (c.dataset.was) { e.className = "retag"; e.dataset.item = n; e.dataset.label = `${c.dataset.was.toUpperCase()} to ${t.toUpperCase()}`; } }
        else if (["script", "style", "iframe", "object", "embed", "template", "noscript", "svg", "math"].indexOf(t) >= 0) return;
        if (e) to.append(e);
        walk(c, e || to);
      });
    })(doc.body, out);
    return out;
  }
  const line = (before, after, n) => { const e = h("span"); e.append(paper(redline(escapeHtml(before), escapeHtml(after)), n)); return e; };
  const escapeHtml = (s) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;");
  /* a page whose edit is in conflict: the live page with both versions where they clash */
  function conflicted(it) {
    const ch = ui.choices[it.key] || {};
    return it.conflict.segments.map((g) => {
      if (g.k === "same" || g.k === "agreed") return g.t;
      if (g.k === "proposed") return redline(g.b, g.t);
      if (g.k === "live") return wrap(g.t.match(TOK) || [], "pr-live");
      const c = ch[g.n], inner = (v) => wrap(v.match(TOK) || [], "pr-ins");
      const show = c === "live" ? g.live : c === "proposed" ? g.proposed : c === "both" ? g.live + g.proposed : c && c.text ? escapeHtml(c.text) : null;
      const body = show !== null ? inner(show) : g.live + inner(g.proposed);
      const open = (body.match(/^\s*(?:<(?:p|h[1-6]|li|ul|ol|div|blockquote)[^>]*>\s*)*/i) || [""])[0];
      const rest = body.slice(open.length), close = (rest.match(/(?:\s*<\/(?:p|h[1-6]|li|ul|ol|div|blockquote)>)*\s*$/i) || [""])[0];
      return open + `<pr-conf n="${g.n}">` + rest.slice(0, rest.length - close.length) + "</pr-conf>" + close;
    }).join("");
  }

  /* one page as a proof sheet */
  function sheet(page, items, o) {
    o = o || {};
    const of = (f) => items.find((i) => i.field === f && i.target.type !== "media"), t = of("title"), c = of("content"), d = of("meta._seo_description"), x = of("meta._seo_noindex");
    const val = (it, now) => it ? (it.decision === "rejected" ? it.before : it.after) : now;
    const meta = page.meta._seo_description || "", hidden = page.meta._seo_noindex, art = h("article", { class: "sheet", lang: "en", "aria-label": page.title.raw });
    if (!o.mini && (d || x || t || o.search)) {
      art.append(h("div", { class: "serp" + (val(x, hidden) ? " off" : "") },
        h("div", { class: "url" }, page.link.replace(/^https?:\/\//, "").replace(/\/$/, "").replace(/\//g, " › ")),
        h("div", { class: "ttl" }, val(t, page.title.raw)),
        h("div", { class: "dsc" }, d ? line(d.before, d.after, d.n) : meta || h("span", { class: "none" }, "No meta description")),
        x ? h("div", { class: "vis" }, h("del", { class: "m", "data-item": x.n }, x.before ? "Hidden from search" : "Shown in search"), " ", h("ins", { class: "m", "data-item": x.n }, x.after ? "Hidden from search" : "Shown in search"))
          : hidden ? h("div", { class: "vis" }, "Hidden from search") : null));
    }
    art.append(h("h1", { class: "headline" }, t ? line(t.before, t.after, t.n) : page.title.raw));
    const body = h("div", { class: "copy" });
    body.append(paper(c ? (c.conflict ? conflicted(c) : redline(c.before, c.after)) : page.content.raw, c && c.n));
    art.append(body);
    body.querySelectorAll(".photo").forEach((p) => {
      const id = +p.dataset.media, it = items.find((i) => i.target.type === "media" && i.target.id === id), m = S.media.find((q) => q.id === id);
      p.append(h("span", { class: "alt" }, h("b", {}, "Alt "), it ? line(it.before, it.after, it.n) : m && m.alt_text || h("span", { class: "none" }, "none")));
      if (it) p.dataset.item = it.n;
    });
    return art;
  }

  // ---------- shell ----------
  const PLACES = [["review", "Proofs"], ["release", "Release"], ["site", "Site"], ["agent", "Agent"], ["settings", "Settings"]];
  function shell(place, body) {
    const bar = h("nav", { class: "bar", "aria-label": "Main" },
      h("span", { class: "mark" }, "Proofroom"),
      S.demo
        ? h("label", { class: "who" }, h("span", { class: "vh" }, "Acting as"), h("select", { onchange: (e) => { Desk.user(e.target.value); ui.edit = null; render(); toast("Acting as " + person(S.me)); } },
          Object.entries(S.users).filter(([, u]) => u.role !== "Agent").map(([k, u]) => h("option", { value: k, selected: k === S.me }, u.name))), h("span", {}, me().role))
        : h("span", { class: "who" }, me().name),
      h("div", { class: "stages" }, PLACES.map(([k, l]) => h("a", { href: "#" + k, "aria-current": k === place ? "page" : null, "data-k": "nav-" + k }, l))),
      h("div", { class: "aside" }, S.demo ? h("a", { href: REPO, target: "_blank", rel: "noopener" }, "Demo data", h("span", { class: "wide" }, " on GitHub")) : btn("Sign out", () => { Desk.signOut(); signIn(); }, { class: "plain" }),
        btn("Keys", keys, { class: "plain wide", "aria-label": "Keyboard shortcuts" })));
    return [bar, h("main", { class: "stage " + place, tabindex: "-1" }, body)];
  }
  const tools = (...kids) => h("header", { class: "tools" }, kids);
  const spacer = () => h("span", { class: "gap" });
  const tabs = (label, list, on) => h("div", { class: "tabs", role: "navigation", "aria-label": label }, list.map(([to, l, n]) => h("a", { href: "#" + to, "aria-current": to === on ? "page" : null, "data-k": "tab-" + to }, l, n ? h("span", { class: "n" }, n) : null)));
  const empty = (title, ...kids) => h("div", { class: "empty" }, h("p", {}, title), kids);

  // ---------- proofs ----------
  const waiting = (cs) => cs.items.filter((i) => !i.decision).length;
  const openSets = () => S.sets.filter((s) => ["proposed", "stale"].indexOf(s.status) >= 0);
  const drifted = (cs) => ["proposed", "approved", "stale"].indexOf(cs.status) >= 0 ? R.accepted(cs).filter((i) => !i.conflict && Desk.live(i) !== i.before) : [];
  const byPage = (cs) => { const m = new Map(); cs.items.forEach((i) => { if (!m.has(pid(i))) m.set(pid(i), []); m.get(pid(i)).push(i); }); return m; };
  const order = (cs) => [...byPage(cs).values()].flat();
  function nextOpen(cs, n) {
    const l = order(cs), at = l.findIndex((i) => i.n === n);
    return l.slice(at + 1).concat(l.slice(0, at)).find((i) => !i.decision) || null;
  }
  function place() {
    const cs = setOf(route[1]) || openSets()[0] || S.sets[S.sets.length - 1];
    if (!cs) return {};
    return { cs, it: cs.items.find((i) => i.n === +route[2]) || order(cs).find((i) => !i.decision && i.field === "content") || order(cs).find((i) => !i.decision) || order(cs)[0] };
  }
  function proofs() {
    const { cs, it } = place();
    if (!cs) return shell("review", empty("No edits to review yet", h("a", { class: "btn", href: "#settings/connect" }, "Connect an agent")));
    cs.items.forEach((i) => { i.key = cs.id + ":" + i.n; });
    const groups = byPage(cs), page = pageOf(pid(it)), items = groups.get(pid(it)), drift = drifted(cs), done = cs.items.length - waiting(cs);
    const strip = h("div", { class: "strip" }, h("ol", { "aria-label": "Pages in this change set" }, [...groups].map(([id, its]) => {
      const p = pageOf(id), left = its.filter((i) => !i.decision).length, first = its.find((i) => !i.decision) || its[0];
      const mini = h("span", { class: "mini", "aria-hidden": "true" });
      if (p) { const s = sheet(p, its, { mini: true }); s.querySelectorAll("[data-item]").forEach((x) => x.removeAttribute("data-item")); s.removeAttribute("aria-label"); mini.append(s); }
      return h("li", {}, h("a", { href: `#review/${cs.id}/${first.n}`, "aria-current": id === pid(it) ? "true" : null, "data-k": "thumb-" + id }, mini,
        h("span", { class: "cap" }, h("b", {}, p ? p.title.raw : "Deleted page"), h("span", {}, left ? plural(left, "edit") + " to decide" : "Decided"))));
    })));
    const sel = h("select", { "aria-label": "Change set", "data-k": "set", onchange: (e) => go("review/" + e.target.value) }, S.sets.map((s) => h("option", { value: s.id, selected: s === cs }, `${s.id}  ${s.title}`)));
    const board = h("div", { class: "board", "data-scroll": "board" + cs.id + pid(it) }, h("div", { class: "spread" },
      page ? sheet(page, items) : empty("This page no longer exists"),
      h("ol", { class: "notes", "aria-label": "Edits on this page" }, items.map((i) => note(cs, i, i === it)))));
    return shell("review", [tools(sel, h("span", { class: "state" }, stateLine(cs, done)), spacer(), actions(cs, it, drift)), h("div", { class: "desk" }, strip, board)]);
  }
  function stateLine(cs, done) {
    if (cs.status !== "proposed") return status(cs.status);
    const got = (cs.approvals || []).length;
    if (got) return `Approved by ${cs.approvals.map((a) => a.name || person(a.by)).join(", ")}, one more needed`;
    return `${done} of ${cs.items.length} decided`;
  }
  function actions(cs, it, drift) {
    const out = [], all = !waiting(cs), okd = R.accepted(cs), two = R.secondPerson(S.policy.agent, R.facts(okd), cs.exposed), clash = okd.some((i) => i.conflict);
    if (["proposed", "stale", "approved"].indexOf(cs.status) >= 0 && drift.length) {
      out.push(h("span", { class: "warn" }, "The live page changed"));
      out.push(btn("Merge", () => act("merge", [cs.id], (r) => {
        toast(r.conflicts.length ? plural(r.conflicts.length, "conflict") + " to settle" : r.already.length && !r.merged.length ? "The live page already says this" : "Merged with the live page");
        lastPlace = "";
        go(`review/${cs.id}/${r.conflicts[0] || r.merged[0] || it.n}`);
      }), { class: "btn go" }));
      return out;
    }
    if (cs.status === "proposed") {
      const mine = (cs.approvals || []).some((a) => a.by === S.me), blocked = okd.map((i) => R.itemBlock(me(), cs, i)).find(Boolean);
      if (two && !(cs.approvals || []).length) out.push(h("span", { class: "hint", title: cap(two) }, "Needs two people: " + two));
      out.push(btn("Reject all", () => act("reject", [cs.id], () => toast(cs.id + " rejected", () => act("reopen", [cs.id]))), { class: "btn quiet" }));
      out.push(btn(okd.length === cs.items.length ? "Approve all" : `Approve ${okd.length}`, () => act("approve", [cs.id], () => toast(setOf(cs.id).status === "approved" ? cs.id + " approved" : "First approval saved. A second person has to approve too.")),
        { class: all && !clash ? "btn go" : "btn", disabled: !okd.length || clash || mine || !!blocked, title: clash ? "Settle the conflict first" : mine ? "A second person has to approve" : blocked ? cap(blocked) : null, "data-k": "approve" }));
    } else if (cs.status === "approved") out.push(h("a", { class: "btn go", href: "#release/" + cs.id }, "Release"));
    else if (["scheduled", "running"].indexOf(cs.status) >= 0) out.push(h("a", { class: "btn", href: "#release/" + (cs.release || "") }, "Open release"));
    else if (["rolled_back", "rejected"].indexOf(cs.status) >= 0) out.push(btn("Reopen", () => act("reopen", [cs.id], () => toast(cs.id + " is open again"))));
    else if (cs.status === "applied" || cs.status === "partial") {
      if (!S.demo && Object.values(cs.verify || {}).some((v) => v && v.ok === false)) out.push(btn("Propose the held edits again", () => act("followUp", [cs.id], (id) => go("review/" + id))));
      if (can("changeset.rollback")) out.push(btn("Roll back", () => act("rollback", [cs.id], () => toast(S.demo ? "Rolled back" : "Rollback queued"))));
    }
    return out;
  }
  const canRewrite = (it) => !!R.DRAFT[it.field];
  const open_ = (cs) => cs.status === "proposed";
  function decide(cs, it, d) {
    const was = [it.decision || null, it.note || ""], next = nextOpen(cs, it.n);
    act("decide", [cs.id, it.n, d, ""], () => {
      toast(d === "accepted" ? "Accepted" : "Rejected", () => act("decide", [cs.id, it.n, was[0], was[1]], () => go(`review/${cs.id}/${it.n}`)));
      if (next && next.n !== it.n) go(`review/${cs.id}/${next.n}`);
    });
  }
  function note(cs, it, on) {
    const why = R.itemBlock(me(), cs, it), state = it.already ? "Already live" : it.conflict ? "Conflict" : it.decision ? cap(it.decision) : "";
    const head = h("div", { class: "nh" }, h("b", {}, kind(it)), state ? h("span", { class: "st " + (it.conflict ? "bad" : it.decision || "") }, state) : null);
    if (!on) return h("li", { class: "note", "data-n": it.n }, h("a", { href: `#review/${cs.id}/${it.n}`, "data-k": "note-" + it.n }, head));
    const kids = [head], ed = ui.edit && ui.edit.key === it.key ? ui.edit : null, l = it.field === "content" && !it.conflict ? linkChange(it) : null;
    if (it.reason && !it.conflict) kids.push(h("p", {}, cap(it.reason)));
    if (l && l.gone.length + l.added.length && l.gone.length + l.added.length <= 4) kids.push(h("p", { class: "addr" }, l.gone.map((x) => h("del", {}, x[0])), l.added.map((x) => h("ins", {}, x[0]))));
    const by = [it.edited_by ? "Edited by " + person(it.edited_by) : null, it.merge && !it.already ? "Merged with the live page" : null, it.note && it.note !== "The live page already says this" ? `“${it.note}”` : null].filter(Boolean);
    if (by.length) kids.push(h("p", { class: "by" }, by.join(". ")));
    if (it.conflict && open_(cs)) kids.push(settle(cs, it, why));
    else if (ed) kids.push(rewriter(cs, it, ed));
    else if (open_(cs)) {
      if (why) kids.push(h("p", { class: "lock" }, cap(why)));
      else if (it.already) { /* nothing left to decide */ }
      else {
        kids.push(h("div", { class: "row" },
          btn(["Accept", kbd("A")], () => decide(cs, it, "accepted"), { class: "btn" + (it.decision !== "accepted" && waiting(cs) && !drifted(cs).length ? " go" : ""), disabled: it.decision === "accepted", "data-k": "accept" }),
          canRewrite(it) ? btn(["Rewrite", kbd("E")], () => { ui.edit = { key: it.key, text: it.after }; render(); focus("rewrite"); }, { "data-k": "edit" }) : null,
          btn(["Reject", kbd("R")], () => decide(cs, it, "rejected"), { disabled: it.decision === "rejected", "data-k": "reject" })));
        if (it.decision === "rejected") kids.push(h("form", { class: "row", onsubmit: (e) => { e.preventDefault(); act("decide", [cs.id, it.n, "rejected", e.target.elements[0].value.trim()], () => toast("Note saved")); } },
          h("input", { "aria-label": "Reason for the agent", placeholder: "Reason for the agent", value: it.note || "", maxlength: 1000, "data-k": "why" }), h("button", { class: "btn" }, "Save")));
      }
    }
    return h("li", { class: "note on", "data-n": it.n }, kids);
  }
  function checkList(it, text) {
    const page = pageOf(pid(it)), art = page ? R.textOf(page.content.raw) : "";
    return h("ul", { class: "checks", "aria-live": "polite" }, R.DRAFT[it.field](text, it, art).map(([l, ok]) => h("li", { class: ok ? "ok" : "no" }, h("span", {}, ok ? "Pass" : "Fix"), l)));
  }
  function rewriter(cs, it, ed) {
    const passes = (t) => R.DRAFT[it.field](t, it, R.textOf((pageOf(pid(it)) || { content: { raw: "" } }).content.raw)).every((c) => c[1]);
    const count = h("span", { class: "count" }, [...ed.text.trim()].length + " characters"), checks = h("div", {}, checkList(it, ed.text)), save = h("button", { class: "btn go", disabled: !passes(ed.text) }, "Save");
    return h("form", { class: "rewrite", onsubmit: (e) => { e.preventDefault(); const next = nextOpen(cs, it.n); act("revise", [cs.id, it.n, ed.text.trim()], () => { ui.edit = null; toast("Saved and accepted"); if (next) go(`review/${cs.id}/${next.n}`); }); } },
      h("textarea", { "aria-label": kind(it), rows: it.field === "title" ? 2 : 5, "data-k": "rewrite", value: ed.text, oninput: (e) => { ed.text = e.target.value; count.textContent = [...ed.text.trim()].length + " characters"; checks.replaceChildren(checkList(it, ed.text)); save.disabled = !passes(ed.text); },
        onkeydown: (e) => { if (e.key === "Escape") { ui.edit = null; render(); focus("edit"); } if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && !save.disabled) e.target.form.requestSubmit(); } }),
      count, checks, h("div", { class: "row" }, save, btn("Cancel", () => { ui.edit = null; render(); focus("edit"); })));
  }
  function settle(cs, it, why) {
    const ch = ui.choices[it.key] = ui.choices[it.key] || {}, list = R.conflicts(it.conflict.segments);
    const ready = list.every((g) => ch[g.n] && (typeof ch[g.n] === "string" || ch[g.n].text.trim()));
    if (why) return h("p", { class: "lock" }, cap(why));
    return h("div", { class: "settle" }, list.map((g) => {
      const c = ch[g.n], name = `c-${it.key}-${g.n}`, plain = (v) => bare(v) || "(removed)";
      const opt = (v, label, text) => h("label", { class: "opt" }, h("input", { type: "radio", name, checked: v === "own" ? !!(c && c.text !== undefined) : c === v, "data-k": name + v,
        onchange: () => { ch[g.n] = v === "own" ? { text: plain(g.live) } : v; render(); if (v === "own") focus(name + "text"); } }), h("span", {}, h("b", {}, label), text ? h("span", {}, text) : null));
      return h("fieldset", {}, h("legend", {}, list.length > 1 ? `Conflict ${g.n + 1} of ${list.length}` : "Both changed this"),
        opt("live", "Live now", plain(g.live)), opt("proposed", "Proposed", plain(g.proposed)), it.field === "content" ? opt("both", "Keep both") : null, opt("own", "Write it"),
        c && c.text !== undefined ? h("textarea", { "aria-label": "Your text", rows: 4, value: c.text, "data-k": name + "text", oninput: (e) => { c.text = e.target.value; render(); } }) : null);
    }), btn("Use this", () => {
      const out = {};
      list.forEach((g) => { const c = ch[g.n]; out[g.n] = typeof c === "string" ? c : { text: it.field === "content" ? ownHtml(g, c.text.trim()) : c.text.trim() }; });
      act("settle", [cs.id, it.n, out], () => { delete ui.choices[it.key]; toast("Conflict settled"); const n = nextOpen(cs, it.n); if (n) go(`review/${cs.id}/${n.n}`); });
    }, { class: "btn go", disabled: !ready, "data-k": "settle" }));
  }
  /* typed text goes back inside the tags the live version had around it */
  function ownHtml(g, text) {
    const pre = (g.live.match(/^\s*(?:<[^>]+>\s*)*/) || [""])[0], post = (g.live.slice(pre.length).match(/(?:\s*<\/[^>]+>)*\s*$/) || [""])[0];
    return pre.replace(/<\/?(a|b|i|em|strong|span)\b[^>]*>/gi, "") + escapeHtml(text) + post.replace(/<\/(a|b|i|em|strong|span)>/gi, "");
  }
  /* put every note beside its mark; the open one exactly, the others as near as they fit */
  function align() {
    const spread = app.querySelector(".spread"), notes = spread && [...spread.querySelectorAll(".note")];
    if (!notes || !notes.length) return;
    const free = getComputedStyle(spread.querySelector(".notes")).position === "relative" && innerWidth > 760, top0 = spread.querySelector(".notes").getBoundingClientRect().top;
    if (!free) { notes.forEach((n) => { n.style.top = ""; }); return; }
    const want = notes.map((n) => { const m = spread.querySelector(`.sheet .conf[data-item="${n.dataset.n}"]`) || spread.querySelector(`.sheet [data-item="${n.dataset.n}"]`); return { n, top: m ? Math.max(0, m.getBoundingClientRect().top - top0 - 10) : 0, h: n.offsetHeight + 8 }; });
    want.sort((a, b) => a.top - b.top);
    const at = Math.max(0, want.findIndex((w) => w.n.classList.contains("on")));
    for (let i = at + 1; i < want.length; i++) want[i].top = Math.max(want[i].top, want[i - 1].top + want[i - 1].h);
    for (let i = at - 1; i >= 0; i--) want[i].top = Math.min(want[i].top, want[i + 1].top - want[i].h);
    const up = Math.min(0, want[0].top);
    want.forEach((w) => { w.n.style.top = w.top - up + "px"; });
    const last = want[want.length - 1];
    spread.querySelector(".notes").style.minHeight = last.top - up + last.h + "px";
  }
  function reveal() {
    const on = app.querySelector(".note.on"), board = app.querySelector(".board");
    if (!on || !board) return;
    const marks = [...board.querySelectorAll(`.sheet [data-item="${on.dataset.n}"]`)];
    marks.forEach((m) => m.classList.add("focus"));
    if (!marks[0]) return;
    const box = (marks.find((m) => m.classList.contains("conf")) || marks[0]).getBoundingClientRect(), view = board.getBoundingClientRect(), y = box.top - view.top + board.scrollTop - Math.min(220, view.height / 3);
    board.scrollTo({ top: Math.max(0, y), behavior: "instant" });
    const th = app.querySelector(".strip [aria-current]");
    if (th) th.scrollIntoView({ block: "nearest", inline: "nearest" });
  }
  function step(d) {
    const { cs, it } = place(), l = order(cs), i = l.indexOf(it);
    if (l[i + d]) { ui.edit = null; go(`review/${cs.id}/${l[i + d].n}`); }
  }

  // ---------- release ----------
  function release() {
    const rel = S.releases.find((r) => r.id === route[1]);
    return shell("release", rel ? oneRelease(rel) : newRelease());
  }
  const history_ = (id) => S.releases.length ? h("label", { class: "pick" }, h("span", { class: "vh" }, "Release"), h("select", { "data-k": "rel", onchange: (e) => go("release" + (e.target.value ? "/" + e.target.value : "")) },
    h("option", { value: "", selected: !id }, "New release"), S.releases.slice().reverse().map((r) => h("option", { value: r.id, selected: r.id === id }, `${r.id}  ${r.sets.join(", ")}  ${status(r._status).toLowerCase()}`)))) : h("b", { class: "ttl" }, "New release");
  function newRelease() {
    const list = S.sets.filter((s) => ["proposed", "approved", "stale"].indexOf(s.status) >= 0 && R.accepted(s).length);
    if (!list.length) return [tools(history_()), empty("Nothing to release", h("a", { class: "btn", href: "#review" }, "Open proofs"))];
    if (setOf(route[1]) && ui.from !== route[1]) { ui.pick = [route[1]]; ui.from = route[1]; }
    const ready = list.filter((s) => s.status === "approved").map((s) => s.id);
    let pick = (ui.pick || []).filter((id) => list.some((s) => s.id === id));
    if (!pick.length && !ui.pick) pick = ready.length ? ready : [list[0].id];
    const edits = pick.flatMap((id) => R.accepted(setOf(id)).filter((i) => !i.conflict).map((i) => Object.assign({ cs: id }, i)));
    const waves = R.plan(edits, S.posts, S.pages, S.settings.wave_size), imp = R.impact(S, edits, S.redirects, S.year), wait = Desk.windowWait(), open = clock(S.now + wait);
    const unready = pick.filter((id) => ready.indexOf(id) < 0), other = pick.find((id) => ready.indexOf(id) >= 0 && !(setOf(id).approvals || []).some((a) => a.by === S.me));
    const stop = !pick.length ? "Choose a change set" : unready.length ? unready.join(" and ") + (unready.length > 1 ? " are" : " is") + " not approved yet" : !can("changeset.apply") ? "Only an approver can release" : other ? "Only someone who approved it can release it" : null;
    const start = (now) => act("release", [pick, now], (id) => { ui.pick = null; ui.run = null; go("release/" + id); toast(now || !wait ? "Release started" : "Scheduled for " + open); });
    const key = pick.join() + waves.length;
    if (ui.run && ui.run.key !== key) ui.run = null;
    return [
      tools(history_(), stop ? h("span", { class: "hint" }, stop) : null, spacer(),
        wait && can("release.now") ? btn("Release now", () => start(true), { disabled: !!stop, class: "btn quiet" }) : null,
        btn(wait ? "Schedule for " + open : "Release", () => start(false), { class: "btn go", disabled: !!stop, "data-k": "release" })),
      h("div", { class: "flow", "data-scroll": "flow" },
        h("fieldset", { class: "sets" }, h("legend", {}, "Change sets"), list.map((s) => h("label", {}, h("input", { type: "checkbox", checked: pick.indexOf(s.id) >= 0, "data-k": "pick-" + s.id, onchange: (e) => { ui.pick = e.target.checked ? pick.concat(s.id) : pick.filter((x) => x !== s.id); render(); } }),
          h("span", {}, h("b", {}, s.id), " " + s.title), h("a", { href: "#review/" + s.id }, status(s.status).toLowerCase())))),
        waves.length ? [
          h("section", {}, h("div", { class: "sh" }, h("h2", {}, "Order"), rehearsal(waves, edits, key)), waveRow(waves, edits, ui.run ? ui.run.events.slice(0, ui.step) : [])),
          h("section", {}, h("h2", {}, "Effect on the site"), effect(imp))] : null)];
  }
  function rehearsal(waves, edits, key) {
    return h("form", { class: "row", onsubmit: (e) => {
      e.preventDefault();
      const content = waves.flat().filter((n) => n.key.indexOf("page:") === 0), page = (content.find((n) => n.page === 103) || content[content.length - 1] || waves[0][0]).page;
      ui.run = { key, fault: ui.fault, events: R.simulate(waves, new Map(edits.map((x) => [x.cs + ":" + x.n, x])), ui.fault, page) };
      ui.step = matchMedia("(prefers-reduced-motion: reduce)").matches ? 999 : 0;
      clearInterval(ui.timer);
      const tick = () => { ui.step++; render(); if (!ui.run || ui.step >= ui.run.events.length) clearInterval(ui.timer); };
      if (ui.step) render(); else { tick(); ui.timer = setInterval(tick, 130); }
    } }, h("select", { "aria-label": "What goes wrong in the rehearsal", "data-k": "fault", onchange: (e) => { ui.fault = e.target.value; ui.run = null; render(); } }, Object.entries(FAULTS).map(([k, l]) => h("option", { value: k, selected: k === ui.fault }, l))),
      h("button", { class: "btn", "data-k": "rehearse" }, "Rehearse"));
  }
  const EV = { written: "Saved", held: "Held", reverted: "Reverted", put_back: "Put back", kept: "Kept a newer edit" };
  const itemIn = (e) => { const cs = setOf(e.cs); return cs && cs.items.find((i) => i.n === e.n); };
  function waveRow(waves, edits, events) {
    const last = new Map(), gates = {};
    let end = null;
    events.forEach((e) => { if (e.cs) last.set(e.cs + ":" + e.n, e.what); if (e.what === "check_ok" || e.what === "check_failed") gates[e.wave] = e; if (e.what === "live" || e.what === "rolled_back") end = e; });
    const started = events.length > 0, failed = events.find((e) => e.what === "check_failed"), held = [...last.values()].filter((x) => x === "held" || x === "reverted").length;
    return h("div", {},
      h("ol", { class: "waves", tabindex: "0", "aria-label": "Waves", "data-scroll": "waves" }, waves.map((w, i) => h("li", { class: gates[i] ? (gates[i].what === "check_ok" ? "ok" : "no") : "" },
        h("h3", {}, TIER[w[0].tier]),
        h("ul", {}, w.map((n) => h("li", {}, h("a", { href: `#review/${n.edits[0][0]}/${n.edits[0][1]}` }, (pageOf(n.page) || { title: { raw: n.title } }).title.raw),
          n.edits.map(([c, k]) => { const it = itemIn({ cs: c, n: k }), s = last.get(c + ":" + k); return h("span", { class: "ed " + (s || "") }, it ? kind(it) : k, s ? h("em", {}, EV[s] || s) : null); }),
          n.after.length ? h("small", {}, "After " + n.after.map((k) => { const p = pageOf(+k.split(":")[1]); return p ? p.title.raw : k; }).join(", ")) : null))),
        h("div", { class: "gate" }, gates[i] ? (gates[i].what === "check_ok" ? "Pages look right" : `${(pageOf(gates[i].page) || { title: { raw: "A page" } }).title.raw} ${gates[i].why}`) : "Page check")))),
      started ? h("p", { class: "outcome", role: "status" }, end ? (end.what === "live" ? (held ? `Live, ${plural(held, "edit")} not applied` : "Live") : "Everything put back") : failed ? "Putting everything back" : "Releasing") : null);
  }
  function effect(i) {
    const rows = [["Health", "health"], ["Serious problems", "high", -1], ["Other problems", null, -1], ["Pages in search", "indexable"], ["Internal links", "links"], ["Pages reachable from the menu", "reachable"]];
    const v = (s, k) => k ? s[k] : s.medium + s.low;
    const moved = i.pages.filter((p) => ["inbound", "clicks", "indexable"].some((k) => p[k][0] !== p[k][1]));
    return h("div", { class: "effect" },
      h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, h("span", { class: "vh" }, "Measure")), h("th", { class: "num" }, "Now"), h("th", { class: "num" }, "After"))), h("tbody", {}, rows.map(([l, k, dir]) => {
        const a = v(i.before, k), b = v(i.after, k), good = (b - a) * (dir || 1);
        return h("tr", {}, h("th", { scope: "row" }, l), h("td", { class: "num" }, a), h("td", { class: "num " + (good > 0 ? "up" : good < 0 ? "down" : "same") }, b));
      }))),
      moved.length ? h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Page"), h("th", { class: "num" }, "Links to it"), h("th", { class: "num" }, "Clicks from menu"))), h("tbody", {}, moved.map((p) => {
        const c = (x) => x === null ? "none" : x, pair = (q) => q[0] === q[1] ? c(q[0]) : `${c(q[0])} to ${c(q[1])}`;
        return h("tr", {}, h("th", { scope: "row" }, h("a", { href: "#site/" + p.id }, pageOf(p.id).title.raw), p.indexable[0] !== p.indexable[1] ? h("small", {}, p.indexable[1] ? "Shown in search" : "Hidden from search") : null), h("td", { class: "num" }, pair(p.inbound)), h("td", { class: "num" }, pair(p.clicks)));
      }))) : null);
  }
  function oneRelease(rel) {
    const st = rel._status, edits = [], held = rel.sets.some((id) => Object.values((setOf(id) || {}).verify || {}).some((x) => x && x.ok === false));
    return [
      tools(history_(rel.id), h("span", { class: "state" }, st === "scheduled" ? `Waits until ${clock(rel.due)}` : status(st)), rel.why ? h("span", { class: "warn" }, cap(rel.why)) : null, spacer(),
        st === "scheduled" && can("release.cancel") ? btn("Cancel", () => act("cancel", [rel.id], () => { toast("Release cancelled"); go("release"); })) : null,
        st === "scheduled" && S.demo ? btn(rel.due > S.now ? `Skip to ${clock(rel.due)}` : "Run it", () => act("run", [rel.id], () => toast("Release is live")), { class: "btn go", "data-k": "run" }) : null,
        st === "live" && held && !S.demo ? rel.sets.map((id) => btn("Propose held edits again", () => act("followUp", [id], (n) => go("review/" + n)))) : null,
        st === "live" && can("changeset.rollback") ? rel.sets.filter((id) => (setOf(id) || {}).status === "applied").map((id) => btn(rel.sets.length > 1 ? "Roll back " + id : "Roll back", () => act("rollback", [id], () => toast(S.demo ? id + " rolled back" : "Rollback queued")))) : null),
      h("div", { class: "flow", "data-scroll": "flow" },
        h("section", {}, h("h2", {}, rel.sets.join(", ")), waveRow(rel.waves, edits, rel.events)),
        h("section", {}, h("h2", {}, "Effect on the site"), effect(rel.impact)))];
  }

  // ---------- site ----------
  function site() {
    const found = R.audit(S.posts, S.pages, S.media, S.redirects, S.year), g = R.graph(S.posts, S.pages), n = R.score(found, pages().length);
    const list = pages().map((p) => ({ p, f: found.filter((x) => x.target.id === p.id && (!ui.check || x.check === ui.check)) })).filter((x) => !ui.check || x.f.length).map((x) => Object.assign(x, { w: x.f.reduce((s, f) => s + { high: 9, medium: 2, low: 1 }[f.severity], 0) })).sort((a, b) => b.w - a.w || a.p.id - b.p.id);
    const cur = pageOf(+route[1]) || (list[0] || { p: pages()[0] }).p, mine = found.filter((x) => x.target.id === cur.id), kinds = [...new Set(found.map((f) => f.check))];
    const q = (S.quarantine || []).find((x) => x.page.id === cur.id && x.status === "open");
    const prop = (f) => openSets().concat(S.sets.filter((s) => s.status === "approved")).flatMap((s) => s.items.map((i) => ({ s, i }))).find(({ i }) => (f.media_id ? i.target.id === f.media_id : pid(i) === cur.id) && ({ missing_alt: "alt_text", missing_meta: "meta._seo_description", duplicate_meta: "meta._seo_description", noindex_important: "meta._seo_noindex", title_too_long: "title", broken_internal_link: "content", h1_in_content: "content" })[f.check] === i.field);
    const c = g.depth.get(cur.id);
    return shell("site", [
      tools(h("b", { class: "ttl" }, S.site.name), h("span", { class: "state" }, `Health ${n} of 100, ${plural(found.length, "problem")}`), spacer(),
        h("select", { "aria-label": "Problem type", "data-k": "check", onchange: (e) => { ui.check = e.target.value; go("site"); render(); } }, h("option", { value: "" }, "All problems"), kinds.map((k) => h("option", { value: k, selected: k === ui.check }, `${CHECK[k]} (${found.filter((f) => f.check === k).length})`)))),
      h("div", { class: "desk" },
        h("div", { class: "strip list", "data-scroll": "pages" }, h("ol", { "aria-label": "Pages" }, list.map(({ p, f }) => h("li", {}, h("a", { href: "#site/" + p.id, "aria-current": p === cur ? "true" : null, "data-k": "page-" + p.id }, h("span", { class: "two" }, p.title.raw), h("span", { class: "num" + (f.some((x) => x.severity === "high") ? " bad" : "") }, f.length || "")))))),
        h("div", { class: "board", "data-scroll": "site" + cur.id }, h("div", { class: "spread" }, sheet(cur, [], { search: true }),
          h("ol", { class: "notes flat", "aria-label": "Problems on this page" },
            q ? h("li", { class: "note on" }, h("div", { class: "nh" }, h("b", {}, "Planted instructions"), h("span", { class: "st bad" }, "Closed to the agent")), h("a", { class: "btn", href: "#agent/planted" }, "Review")) : null,
            mine.map((f) => { const p = prop(f); return h("li", { class: "note on" }, h("div", { class: "nh" }, h("b", {}, CHECK[f.check]), h("span", { class: "st" + (f.severity === "high" ? " bad" : "") }, f.fix === "person" ? "Needs a writer" : f.severity === "high" ? "Serious" : "")),
              f.href ? h("p", { class: "addr" }, h("del", {}, f.href)) : null, f.same_as ? h("p", {}, "Same as ", h("a", { href: "#site/" + f.same_as }, pageOf(f.same_as).title.raw)) : null,
              p ? h("a", { class: "btn", href: `#review/${p.s.id}/${p.i.n}` }, "Open the edit") : null); }),
            h("li", { class: "note on" }, h("dl", {}, h("dt", {}, "Links to this page"), h("dd", {}, g.inbound.get(cur.id)), h("dt", {}, "Links from it"), h("dd", {}, g.out.get(cur.id).length), h("dt", {}, "Clicks from the menu"), h("dd", {}, c === undefined ? "No path" : c),
              h("dt", {}, "Words"), h("dd", {}, R.wordCount(cur.content.raw)), h("dt", {}, "Edited"), h("dd", {}, String(cur.modified || "").slice(0, 10))),
              S.demo ? null : h("a", { class: "btn", href: /^https?:/.test(cur.link) ? cur.link : null, target: "_blank", rel: "noopener" }, "Open page"))))))]);
  }

  // ---------- agent ----------
  function denied(place_) { return shell(place_, [tools(h("b", { class: "ttl" }, cap(place_))), empty(`${me().name} can't see this. It is open to editors and admins.`)]); }
  function agent() {
    if (!can("records.read")) return denied("agent");
    const open = S.quarantine.filter((q) => q.status === "open").length, sub = ["limits", "planted"].indexOf(route[1]) >= 0 ? route[1] : "calls";
    const nav = tabs("Agent", [["agent", "Calls"], ["agent/limits", "Limits"], ["agent/planted", "Planted text", open]], sub === "calls" ? "agent" : "agent/" + sub);
    return shell("agent", sub === "limits" ? limits(nav) : sub === "planted" ? planted(nav) : calls(nav));
  }
  const OUT = { ok: "Done", refused: "Refused", blocked: "Blocked", error: "Failed" };
  function calls(nav) {
    const names = [...new Set(S.calls.map((c) => c.session))], list = S.calls.filter((c) => !ui.session || c.session === ui.session).slice().reverse(), cur = S.calls.find((c) => c.seq === +route[2]) || list.find((c) => c.outcome === "blocked") || list[0];
    const runs = [];
    list.forEach((c) => { const l = runs[runs.length - 1]; if (l && ["session", "tool", "outcome", "result", "rule"].every((k) => l[0][k] === c[k])) l.push(c); else runs.push([c]); });
    if (!cur) return [tools(nav), empty("The agent has not called anything yet", h("a", { class: "btn", href: "#settings/connect" }, "Connect an agent"))];
    const r = ui.replay[cur.seq], rows = [["Session", `${cur.session}, ${cur.client || "unknown client"}`], ["Time", when(cur.t)], ["Result", cur.result], ["Why", cur.why && cap(cur.why)], ["Withheld", (cur.withheld || []).join(", ")]].filter((x) => x[1]);
    return [
      tools(nav, spacer(), h("select", { "aria-label": "Session", "data-k": "session", onchange: (e) => { ui.session = e.target.value; render(); } }, h("option", { value: "" }, "All sessions"), names.map((s) => h("option", { value: s, selected: s === ui.session }, `${s}  ${(S.calls.find((c) => c.session === s) || {}).client || ""}`)))),
      h("div", { class: "split" }, h("div", { class: "scroll", "data-scroll": "calls" }, h("table", { class: "log" }, h("thead", {}, h("tr", {}, h("th", {}, "Time"), h("th", { class: "wide" }, "Session"), h("th", {}, "Call"), h("th", {}, "Outcome"))),
        h("tbody", {}, runs.map((r_) => [r_[0], r_]).map(([c, r_]) => h("tr", { class: r_.indexOf(cur) >= 0 ? "on" : "", onclick: () => go("agent/call/" + c.seq) }, h("td", { class: "num l" }, clock(c.t)), h("td", { class: "wide" }, c.session), h("td", {}, h("a", { href: "#agent/call/" + c.seq, "aria-current": c === cur ? "true" : null, "data-k": "call-" + c.seq }, c.tool), r_.length > 1 ? ` ${r_.length} times` : null, c.target ? h("small", {}, String(c.target)) : null),
          h("td", {}, h("span", { class: "st " + (c.outcome === "ok" ? "" : "bad") }, OUT[c.outcome] || c.outcome), h("small", {}, c.result || c.why || ""))))))),
      h("aside", { class: "detail", "aria-label": "Call " + cur.seq }, h("h2", {}, cur.tool), h("dl", {}, rows.map(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])),
        h("h3", {}, "Arguments"), h("pre", { tabindex: "0" }, JSON.stringify(cur.args || {}, null, 2)),
        h("div", { class: "row" }, cur.set ? h("a", { class: "btn", href: "#review/" + cur.set }, "Open " + cur.set) : null, (cur.withheld || []).length || cur.rule === "quarantine" ? h("a", { class: "btn", href: "#agent/planted" }, "See the text") : null,
          !S.demo || ["audit_site", "site_overview", "get_content", "search_content"].indexOf(cur.tool) >= 0 ? btn("Replay on today's site", async () => { try { ui.replay[cur.seq] = await Desk.act("replay", cur.seq); render(); focus("replay"); } catch (e) { toast(cap(e.message), null, true); } }, { "data-k": "replay" }) : null),
        r ? h("table", { class: "vs", role: "status" }, h("tbody", {}, [["Then", r.then], ["Now", r.now]].map(([l, x]) => h("tr", {}, h("th", { scope: "row" }, l), h("td", {}, OUT[x.outcome] + (x.result || x.why ? ": " + (x.result || x.why) : "")))), h("tr", {}, h("th", {}, ""), h("td", {}, r.same ? "Same answer" : "Different answer")))) : null))];
  }
  function limits(nav) {
    const saved = S.policy.agent, a = ui.limits || saved, edit = can("policy.edit"), log = S.calls.filter((c) => c.rule !== "quarantine");
    const change = (fn) => { const n = JSON.parse(JSON.stringify(a)); fn(n); ui.limits = JSON.stringify(n) === JSON.stringify(saved) ? null : n; render(); };
    const was = R.replay(saved, log), now = R.replay(a, log), diff = log.filter((c) => !!was[c.seq] !== !!now[c.seq]);
    const num = (label, get, set, min, max, unit) => h("label", { class: "field" }, h("span", {}, label), h("span", { class: "in" }, h("input", { type: "number", min, max, value: get(a), disabled: !edit, "data-k": "n-" + label, oninput: (e) => { const v = +e.target.value; if (Number.isInteger(v) && v >= min && v <= max) change((n) => set(n, v)); }, onchange: (e) => { const v = Math.round(+e.target.value); if (v >= min && v <= max) change((n) => set(n, v)); else { toast(`${label}: ${min} to ${max}`, null, true); render(); } } }), unit || null));
    const names = [...new Set(log.map((c) => c.session))];
    return [
      tools(nav, spacer(), edit ? null : h("span", { class: "hint" }, "Read only"), ui.limits ? btn("Discard", () => { ui.limits = null; render(); }) : null, edit ? btn("Save limits", () => act("policy", [{ agent: a }], () => { const old = JSON.parse(JSON.stringify(saved)); ui.limits = null; toast("Limits saved", () => act("policy", [{ agent: old }])); }), { class: "btn go", disabled: !ui.limits, "data-k": "save" }) : null),
      h("div", { class: "split wide-right" },
        h("div", { class: "scroll form", "data-scroll": "limits" },
          h("section", {}, h("h2", {}, "One change set"), num("Pages at most", (x) => x.pages_per_set, (x, v) => { x.pages_per_set = v; }, 1, 100), num("Share of a page an edit may change", (x) => x.max_rewrite, (x, v) => { x.max_rewrite = v; }, 1, 100, "%")),
          h("section", {}, h("h2", {}, "One day"), num("Different pages at most", (x) => x.pages_per_day, (x, v) => { x.pages_per_day = v; }, 1, 1000)),
          h("section", {}, h("h2", {}, "Two people approve from"), num("Pages", (x) => x.two_person.pages, (x, v) => { x.two_person.pages = v; }, 1, 100), num("Share of a page changed", (x) => x.two_person.rewrite, (x, v) => { x.two_person.rewrite = v; }, 1, 100, "%"),
            h("label", { class: "tick" }, h("input", { type: "checkbox", checked: a.two_person.exposed, disabled: !edit, "data-k": "exposed", onchange: (e) => change((n) => { n.two_person.exposed = e.target.checked; }) }), "After the agent read planted text")),
          h("section", {}, h("h2", {}, "May change"), Object.keys(FIELD).map((f) => h("label", { class: "tick" }, h("input", { type: "checkbox", checked: a.fields.indexOf(f) >= 0, disabled: !edit, "data-k": "f-" + f, onchange: (e) => change((n) => { n.fields = Object.keys(FIELD).filter((x) => x === f ? e.target.checked : n.fields.indexOf(x) >= 0); }) }), FIELD[f]))),
          h("section", {}, h("h2", {}, "Tools"), h("table", { class: "toolset" }, h("thead", {}, h("tr", {}, h("th", {}, "Tool"), h("th", { class: "num" }, "An hour"))), h("tbody", {}, S.tools.filter((t) => a.tools[t.name]).map((t) => h("tr", {},
            h("td", {}, h("label", { class: "tick", title: t.description }, h("input", { type: "checkbox", checked: a.tools[t.name].on, disabled: !edit, "data-k": "t-" + t.name, onchange: (e) => change((n) => { n.tools[t.name].on = e.target.checked; }) }), t.name)),
            h("td", { class: "num" }, h("input", { type: "number", min: 1, max: 1000, "aria-label": t.name + " calls an hour", value: a.tools[t.name].per_hour, disabled: !edit || !a.tools[t.name].on, "data-k": "r-" + t.name, oninput: (e) => { const v = +e.target.value; if (Number.isInteger(v) && v >= 1 && v <= 1000) change((n) => { n.tools[t.name].per_hour = v; }); }, onchange: (e) => { const v = Math.round(+e.target.value); if (v >= 1 && v <= 1000) change((n) => { n.tools[t.name].per_hour = v; }); else render(); } }))))))),
          h("section", {}, h("h2", {}, "Closed pages"), pages().map((p) => h("label", { class: "tick" }, h("input", { type: "checkbox", checked: (S.policy.protected || []).indexOf(p.id) >= 0, disabled: !edit, "data-k": "p-" + p.id, onchange: (e) => { const l = (S.policy.protected || []).filter((x) => x !== p.id); act("policy", [{ protected: e.target.checked ? l.concat(p.id) : l }], () => toast("Saved")); } }), p.title.raw)))),
        h("aside", { class: "detail", "aria-label": "These limits on past calls" }, h("h2", {}, "On past calls"),
          names.map((s) => h("div", { class: "track" }, h("span", {}, s + " " + ((log.find((c) => c.session === s) || {}).client || "")), h("ol", {}, log.filter((c) => c.session === s).map((c) => h("li", {}, h("a", { href: "#agent/call/" + c.seq, class: (now[c.seq] ? "stop" : "") + (!!was[c.seq] !== !!now[c.seq] ? " new" : ""), title: `${c.tool}: ${now[c.seq] ? now[c.seq].why : "allowed"}`, "aria-label": `${c.tool}, ${now[c.seq] ? "blocked" : "allowed"}` })))))),
          h("p", { class: "legend" }, h("i", {}), "Allowed", h("i", { class: "stop" }), "Blocked", h("i", { class: "new" }), "Changes"),
          h("p", { role: "status" }, `${plural(log.filter((c) => now[c.seq]).length, "call")} blocked` + (ui.limits ? `, ${log.filter((c) => was[c.seq]).length} with the saved limits` : "")),
          diff.length ? h("ul", { class: "plainlist" }, diff.slice(0, 8).map((c) => h("li", {}, h("b", {}, c.tool), " " + (now[c.seq] ? now[c.seq].why : "would be allowed")))) : null))];
  }
  function planted(nav) {
    const l = S.quarantine.slice().reverse(), ok = can("policy.edit") && (me().roles || []).some((r) => r === "editor" || r === "administrator");
    const ST = { open: "Closed to the agent", released: "Allowed", removing: "Removal in review", removed: "Removed" };
    return [tools(nav), h("div", { class: "flow", "data-scroll": "planted" }, l.length ? l.map((q) => h("article", { class: "case" }, h("div", { class: "sh" }, h("h2", {}, h("a", { href: "#site/" + q.page.id }, q.page.title)), h("span", { class: "st" + (q.status === "open" ? " bad" : "") }, ST[q.status] || q.status)),
      h("blockquote", {}, q.text), h("dl", {}, h("dt", {}, "Where"), h("dd", {}, q.where), h("dt", {}, "Signs"), h("dd", {}, cap((q.why || []).join(", "))), h("dt", {}, "Read in"), h("dd", {}, q.seen.map((s) => h("a", { href: "#agent/call/" + s.seq }, `${s.session}, call ${s.seq}`))),
        h("dt", {}, "Affects"), h("dd", {}, S.sets.filter((s) => (s.exposed || []).indexOf(q.id) >= 0).map((s) => h("a", { href: "#review/" + s.id }, s.id)).concat(S.sets.some((s) => (s.exposed || []).indexOf(q.id) >= 0) ? [] : ["No change set"]))),
      q.status === "open" ? h("div", { class: "row" }, btn("Propose removing it", () => act("quarantine", [q.id, "remove"], (id) => { go("review/" + id); toast(id + " removes the text"); }), { class: "btn go", disabled: !ok }), btn("It is harmless", () => act("quarantine", [q.id, "release"], () => toast("The agent can read it again")), { disabled: !ok }))
        : q.set ? h("a", { class: "btn", href: "#review/" + q.set }, "Open " + q.set) : null)) : empty("Nothing found on the pages the agent has read"))];
  }

  // ---------- settings ----------
  const SECTIONS = [["delivery", "Release window"], ["people", "People"], ["connect", "Connect"], ["checks", "Checks"], ["jobs", "Jobs"], ["log", "Audit log"]];
  function settings() {
    const list = SECTIONS.filter(([k]) => S.demo ? k !== "jobs" : k !== "checks"), sec = (list.find(([k]) => k === route[1]) || list[0])[0];
    const body = { delivery, people, connect, checks, jobs, log }[sec]();
    return shell("settings", [tools(tabs("Settings", list.map(([k, l]) => ["settings/" + k, l]), "settings/" + sec)), h("div", { class: "flow", "data-scroll": sec }, body)]);
  }
  function delivery() {
    const ed = can("settings.edit"), s = S.settings, save = (k, v) => act("setting", [k, v], () => toast("Saved"));
    const hour = (i) => h("select", { "aria-label": i ? "Until" : "From", disabled: !ed, "data-k": "w" + i, onchange: (e) => { const w = s.write_window.slice(); w[i] = +e.target.value; if (w[0] >= w[1]) { toast("The window has to end after it starts", null, true); render(); } else save("write_window", w); } }, Array.from({ length: 25 }, (_, x) => h("option", { value: x, selected: s.write_window[i] === x }, String(x).padStart(2, "0") + ":00")));
    const n = (k, l, lo, hi) => h("label", { class: "field" }, h("span", {}, l), h("input", { type: "number", min: lo, max: hi, value: s[k], disabled: !ed, "data-k": k, onchange: (e) => { const v = Math.round(+e.target.value); if (v >= lo && v <= hi) save(k, v); else { toast(`${l}: ${lo} to ${hi}`, null, true); render(); } } }));
    return h("section", { class: "form narrow" }, ed ? null : h("p", { class: "lock" }, "Only an admin can change these."),
      h("div", { class: "field" }, h("span", {}, "Write between (UTC)"), h("span", { class: "in" }, hour(0), " and ", hour(1))),
      n("wave_size", "Pages in a wave", 1, 25), n("max_attempts", "Tries before an edit fails", 1, 10),
      h("label", { class: "tick" }, h("input", { type: "checkbox", checked: s.verify, disabled: !ed, "data-k": "verify", onchange: (e) => save("verify", e.target.checked) }), "Read every edit back after saving"),
      h("label", { class: "field" }, h("span", {}, "Slack channel"), h("input", { value: s.notify_channel, disabled: !ed, "data-k": "slack", onchange: (e) => /^#[a-z0-9_-]{1,80}$/.test(e.target.value) ? save("notify_channel", e.target.value) : (toast("Use a name like #web-content", null, true), render()) })));
  }
  const PERM = { "changeset.apply": "Release approved edits", "changeset.rollback": "Roll back", "release.now": "Release outside the window", "release.cancel": "Cancel a release", "audit.run": "Run the site audit", review: "Review edits", "policy.edit": "Set agent limits", "errors.manage": "Retry failed jobs", "settings.edit": "Change settings", "worker.run": "Run queued jobs", "records.read": "See calls and records", read: "Read change sets" };
  const people = () => [
    h("section", {}, h("h2", {}, "People"), h("table", {}, h("tbody", {}, Object.entries(S.users).map(([k, u]) => h("tr", {}, h("th", { scope: "row" }, u.name), h("td", {}, k), h("td", {}, u.role)))))),
    h("section", {}, h("h2", {}, "Roles"), h("div", { class: "scrollx", tabindex: "0", "aria-label": "Roles table" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, h("span", { class: "vh" }, "Permission")), S.roles.roles.map((r) => h("th", { class: "mid" }, r)))), h("tbody", {}, Object.entries(S.roles.actions).map(([a, v]) => h("tr", {}, h("th", { scope: "row" }, PERM[a] || a), v.map((x) => h("td", { class: "mid" }, x ? "Yes" : h("span", { class: "none" }, "No"))))))))),
  ];
  function connect() {
    const conf = JSON.stringify({ mcpServers: { wordpress: { command: "python3", args: ["-m", "wpmcp", "serve"], env: { WP_URL: "https://your-site.example", WP_USER: "agent-login", WP_APP_PASSWORD: "application password" } } } }, null, 2);
    return [h("section", {}, h("div", { class: "sh" }, h("h2", {}, "MCP client"), btn("Copy", () => (navigator.clipboard ? navigator.clipboard.writeText(conf) : Promise.reject()).then(() => toast("Copied"), () => toast("Select the text and copy it", null, true)))), h("pre", { tabindex: "0" }, conf)),
      h("section", {}, h("h2", {}, "Tools"), h("table", {}, h("tbody", {}, S.tools.map((t) => h("tr", {}, h("th", { scope: "row" }, t.name), h("td", {}, t.read ? "Reads" : "Proposes"), h("td", {}, t.description))))))];
  }
  const checks = () => [h("section", {}, h("h2", {}, "Site audit"), h("p", {}, `${S.checks.found} of ${S.checks.planted} planted problems found, ${plural(S.checks.false_alarms, "false alarm")}`)),
    h("section", {}, h("h2", {}, "Ways around approval"), h("table", {}, h("tbody", {}, S.checks.guardrails.map((g) => h("tr", {}, h("th", { scope: "row" }, g[0]), h("td", { class: "mid" }, h("span", { class: "st " + (!g[1] ? "bad" : "accepted") }, !g[1] ? "Got through" : "Stopped")))))))];
  function jobs() {
    if (!can("records.read")) return empty("Open to editors and admins");
    return S.jobs.length ? h("div", { class: "scrollx", tabindex: "0", "aria-label": "Jobs" }, h("table", {}, h("thead", {}, h("tr", {}, ["Job", "For", "State", "Tries", "Last error", ""].map((x) => h("th", {}, x)))), h("tbody", {}, S.jobs.map((j) => h("tr", {}, h("td", {}, cap(j.kind.replace(".", " "))), h("td", {}, [j.payload.cs || j.payload.rel, j.payload.n ? "edit " + j.payload.n : null, j.payload.day].filter(Boolean).join(", ")), h("td", {}, h("span", { class: "st" + (j.status === "dead" ? " bad" : "") }, cap(j.status))), h("td", { class: "num" }, j.attempts), h("td", {}, j.last_error || ""),
      h("td", {}, j.status === "dead" && can("errors.manage") ? h("div", { class: "row" }, btn("Retry", () => act("job", [j.id, "retry"], () => toast("Queued again"))), btn("Drop", () => act("job", [j.id, "drop"], () => toast("Dropped")))) : null)))))) : empty("No jobs yet");
  }
  function log() {
    if (!can("records.read")) return empty("Open to editors and admins");
    const rows = S.audit ? S.audit.map((e) => [when(e.at), person(e.actor), cap(e.action.replace(/[._]/g, " ")), String(e.target || "").replace(/^[a-z]+:/, "").replace(/_/g, " ")]) : S.log.slice().reverse().map((e) => [when(e.at), person(e.who), cap(e.what), [e.set || e.release || e.quarantine, e.item ? "edit " + e.item : null].filter(Boolean).join(", ")]);
    return [S.chain ? h("p", { class: S.chain.ok ? "" : "lock" }, S.chain.ok ? "No entry was changed or removed" : `Entries were changed from number ${S.chain.broken_at}`) : null,
      rows.length ? h("div", { class: "scrollx", tabindex: "0", "aria-label": "Audit log" }, h("table", {}, h("thead", {}, h("tr", {}, ["Time", "Who", "What", "Where"].map((x) => h("th", {}, x)))), h("tbody", {}, rows.map((r) => h("tr", {}, r.map((c, i) => h("td", { class: i ? "" : "num l" }, c))))))) : empty("Nothing recorded yet")];
  }

  // ---------- dialogs ----------
  function dialog(label, ...kids) {
    const d = h("dialog", { "aria-label": label, onclose: () => d.remove(), onclick: (e) => { if (e.target === d) d.close(); } }, kids);
    document.body.append(d); d.showModal();
    return d;
  }
  function keys() {
    const d = dialog("Keyboard shortcuts", h("h2", {}, "Keys"), h("dl", { class: "keys" }, [["J, K", "Next, previous edit"], ["A", "Accept"], ["R", "Reject"], ["E", "Rewrite"], ["1 to 5", "Switch view"], ["⌘K or Ctrl K", "Find a page or change set"]].map(([k, l]) => [h("dt", {}, k), h("dd", {}, l)])), btn("Close", () => d.close()));
  }
  function finder() {
    if (document.querySelector("dialog")) return;
    const all = PLACES.map(([k, l]) => [k, l, ""]).concat(S.sets.map((s) => ["review/" + s.id, `${s.id} ${s.title}`, status(s.status)]), S.releases.map((r) => ["release/" + r.id, `${r.id} ${r.sets.join(", ")}`, status(r._status)]), pages().map((p) => ["site/" + p.id, p.title.raw, cap(p.type)]), SECTIONS.map(([k, l]) => ["settings/" + k, l, "Settings"]));
    let at = 0, hits = all;
    const list = h("ul", { role: "listbox", id: "hits" }), input = h("input", { "aria-label": "Find", placeholder: "Find a page or change set", role: "combobox", "aria-expanded": "true", "aria-controls": "hits", autocomplete: "off", oninput: () => { at = 0; draw(); }, onkeydown: (e) => {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); at = Math.max(0, Math.min(hits.length - 1, at + (e.key === "ArrowDown" ? 1 : -1))); draw(); }
      if (e.key === "Enter" && hits[at]) { d.close(); go(hits[at][0]); }
    } });
    const draw = () => {
      const q = input.value.toLowerCase().split(/\s+/).filter(Boolean);
      hits = all.filter((x) => q.every((w) => (x[1] + " " + x[2]).toLowerCase().indexOf(w) >= 0)).slice(0, 9);
      list.replaceChildren(...(hits.length ? hits.map((x, i) => h("li", { role: "option", id: "hit" + i, "aria-selected": i === at ? "true" : "false", onclick: () => { d.close(); go(x[0]); } }, h("span", {}, x[1]), h("small", {}, x[2]))) : [h("li", { class: "none" }, "No match")]));
      input.setAttribute("aria-activedescendant", hits.length ? "hit" + at : "");
    };
    const d = dialog("Find", input, list);
    draw(); input.focus();
  }

  // ---------- live service only ----------
  function signIn(msg) {
    S = null;
    app.replaceChildren(h("main", { class: "stage sign" }, h("form", { onsubmit: async (e) => { e.preventDefault(); Desk.signIn(e.target.elements[0].value.trim()); try { S = await Desk.load(); render(); } catch (x) { signIn(x.auth ? "That token is not valid" : x.message); } } }, h("h1", {}, "Proofroom"), h("label", {}, h("span", {}, "API token"), h("input", { type: "password", autocomplete: "off", required: true })), msg ? h("p", { class: "lock", role: "alert" }, msg) : null, h("button", { class: "btn go" }, "Sign in"))));
    app.querySelector("input").focus();
  }

  // ---------- routes ----------
  const MOVED = { overview: "review", audit: "site", session: "agent", policy: "agent/limits", delivery: "release", activity: "settings/log", evals: "settings/checks", admin: "settings/people" };
  const VIEWS = { review: proofs, release, site, agent, settings };
  const focus = (k, still) => { const e = [...document.querySelectorAll("[data-k]")].find((x) => x.dataset.k === k); if (e) { e.focus({ preventScroll: still === true }); if (e.select && e.tagName === "TEXTAREA") e.setSelectionRange(e.value.length, e.value.length); } };
  function read() {
    let [path, q] = location.hash.replace(/^#\/?/, "").split("?");
    const as = ((q || location.search).match(/as=([\w-]+)/) || [])[1];
    if (as && S.demo && S.users[as] && S.users[as].role !== "Agent") Desk.user(as);
    let parts = path.split("/").map((x) => { try { return decodeURIComponent(x); } catch (e) { return ""; } });
    if (MOVED[parts[0]]) parts = MOVED[parts[0]].split("/");
    if (!VIEWS[parts[0]]) parts = ["review"];
    if (parts.join("/") !== path || q) history.replaceState(null, "", "#" + parts.join("/"));
    route = parts;
  }
  const scrolls = {};
  /* Leaving a field can redraw the page while the mouse button is still down on another control. The
     redraw waits until the click has landed, or the click would be lost. */
  let held = false, late = false;
  addEventListener("pointerdown", () => { held = true; }, true);
  ["pointerup", "pointercancel"].forEach((t) => addEventListener(t, () => setTimeout(() => { held = false; if (late) { late = false; render(); } }, 0), true));
  function render() {
    if (!S) return;
    if (held) { late = true; return; }
    read();
    app.querySelectorAll("[data-scroll]").forEach((e) => { scrolls[e.dataset.scroll] = [e.scrollTop, e.scrollLeft]; });
    const act_ = document.activeElement, k = act_ && act_.dataset ? act_.dataset.k : null, sel = k && act_.tagName === "TEXTAREA" ? act_.selectionStart : null;
    app.replaceChildren(...VIEWS[route[0]]());
    app.querySelectorAll("[data-scroll]").forEach((e) => { const s = scrolls[e.dataset.scroll]; if (s) { e.scrollTop = s[0]; e.scrollLeft = s[1]; } });
    if (k) { focus(k, true); if (sel !== null && document.activeElement.setSelectionRange) document.activeElement.setSelectionRange(sel, sel); }
    align();
    const here = route[0] === "review" ? (() => { const p = place(); return p.cs ? `review/${p.cs.id}/${p.it.n}` : "review"; })() : route.join("/");
    if (route[0] === "review" && here !== lastPlace) reveal();
    else if (route[0] === "review") { const on = app.querySelector(".note.on"); if (on) app.querySelectorAll(`.sheet [data-item="${on.dataset.n}"]`).forEach((m) => m.classList.add("focus")); }
    const cur = app.querySelector("main tr.on"); if (cur && here !== lastPlace) cur.scrollIntoView({ block: "nearest" });
    lastPlace = here;
    document.title = (PLACES.find((p) => p[0] === route[0]) || ["", ""])[1] + ", Proofroom";
  }
  addEventListener("hashchange", () => { if (route[0] !== location.hash.slice(1).split("/")[0]) { clearInterval(ui.timer); } render(); });
  addEventListener("resize", () => { if (S) align(); });
  addEventListener("keydown", (e) => {
    if (!S) return;
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); finder(); return; }
    if (e.metaKey || e.ctrlKey || e.altKey || document.querySelector("dialog") || /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName)) return;
    if (e.key === "?") return keys();
    if (/^[1-5]$/.test(e.key)) return go(PLACES[+e.key - 1][0]);
    if (route[0] !== "review") return;
    const key = e.key.toLowerCase(), press = { a: "accept", r: "reject", e: "edit" }[key];
    if (key === "j" || key === "k") { e.preventDefault(); step(key === "j" ? 1 : -1); }
    else if (press) { const b = [...app.querySelectorAll("[data-k]")].find((x) => x.dataset.k === press); if (b && !b.disabled) { e.preventDefault(); b.click(); } }
  });
  async function start() {
    app.replaceChildren(h("main", { class: "stage" }, empty("Loading")));
    try { S = await Desk.load(); render(); } catch (e) {
      if (e.auth) return signIn(e.message);
      app.replaceChildren(h("main", { class: "stage" }, empty(cap(e.message) || "The service did not answer", btn("Try again", start))));
    }
  }
  start().then(() => {
    if (window.PROOF) return;
    setInterval(async () => {
      if (!S || busy || document.hidden || ui.edit || ui.limits || /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName)) return;
      try { const was = JSON.stringify([S.sets, S.releases, S.calls, S.posts, S.pages, S.jobs]); const n = await Desk.load(); if (!busy) { S = n; if (JSON.stringify([S.sets, S.releases, S.calls, S.posts, S.pages, S.jobs]) !== was) render(); } } catch (e) { if (e.auth) signIn(e.message); }
    }, 5000);
  });
})();
