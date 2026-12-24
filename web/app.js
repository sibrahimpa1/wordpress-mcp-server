/* The console. Desk (demo.js or live.js) holds the data and the operations, Rules the logic. */
(function () {
  "use strict";
  const R = Rules, app = document.getElementById("app"), toastBox = document.getElementById("toast");
  const REPO = "https://github.com/sibrahimpa1/wordpress-mcp-server";
  let S = null, route = [], busy = false, lastPlace = "";
  /* what a person has typed or picked but not saved */
  const ui = { edit: null, choices: {}, pick: null, fault: "none", run: null, step: 0, limits: null, check: "", find: "", session: "", replay: {}, view: "changes", width: "wide" };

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
  const markup = (html) => { const t = document.createElement("template"); t.innerHTML = html; return t.content.firstChild; };
  const icon = (n) => markup(`<svg class="i" viewBox="0 0 24 24" aria-hidden="true">${ICONS[n]}</svg>`);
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
  const utc = (t) => clock(t) + " UTC";
  const initials = (n) => n.split(/\s+/).map((x) => x[0]).slice(0, 2).join("").toUpperCase();
  let toastTimer = 0;
  function toast(msg, undo, bad) {
    clearTimeout(toastTimer);
    toastBox.replaceChildren(h("div", { class: bad ? "bad" : "" }, icon(bad ? "alert" : "ok"), h("span", {}, msg), undo && btn("Undo", () => { toastBox.replaceChildren(); undo(); }, { class: "link" })));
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

  // ---------- pieces ----------
  const badge = (text, tone, ic) => h("span", { class: "badge " + (tone || "") }, ic && icon(ic), text);
  const tile = (ic, tone) => h("span", { class: "ico " + (tone || "") }, icon(ic));
  const chip = (ic, text) => h("h2", { class: "chip" }, h("span", { class: "coin" }, icon(ic)), text);
  const link = (label, href, o) => h("a", Object.assign({ class: "btn", href }, o), label);
  const card = (ic, title, extra, ...kids) => h("section", { class: "card" }, h("div", { class: "card-head" }, chip(ic, title), extra), kids);
  const flush = (ic, title, extra, ...kids) => h("section", { class: "card flush" }, h("div", { class: "card-head" }, chip(ic, title), extra), kids);
  const head = (title, sub, ...kids) => h("header", { class: "head" }, h("div", { class: "grow" }, h("h1", {}, title), sub ? h("p", {}, sub) : null), kids);
  const seg = (label, list, on) => h("nav", { class: "seg", "aria-label": label }, list.map(([to, l, n]) => h("a", { href: "#" + to, "aria-current": to === on ? "page" : null, "data-k": "tab-" + to }, l, n ? h("span", { class: "n" }, n) : null)));
  const toggle = (label, list, on, pick) => h("div", { class: "seg " + (label === "Width" ? "device" : ""), role: "group", "aria-label": label }, list.map(([k, l, cls]) => h("button", { type: "button", class: cls, "aria-pressed": String(k === on), "aria-label": typeof l === "string" ? null : cap(k), title: typeof l === "string" ? null : cap(k), "data-k": label + k, onclick: () => pick(k) }, l)));
  const empty = (title, ic, ...kids) => h("div", { class: "empty" }, tile(ic || "ok"), h("p", {}, title), kids);
  const kpi = (label, value, unit, note, color) => h("div", { class: "card kpi" }, h("div", { class: "label" }, h("span", { class: "dot", style: `--c:${color || "var(--a1)"}` }), label), h("div", { class: "line" }, h("div", { class: "value" }, value, unit ? h("small", { class: "muted" }, unit) : null), note));
  const person_ = (l) => h("span", { class: "row" }, h("span", { class: "avatar", "aria-hidden": "true" }, initials(person(l))), h("span", {}, h("b", {}, person(l)), h("small", {}, (S.users[l] || {}).role || "")));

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
  const TONE = { proposed: "accent", approved: "good", scheduled: "warn", running: "warn", applying: "warn", rolling_back: "warn", applied: "good", live: "good", rejected: "", cancelled: "", rolled_back: "bad", stale: "warn", partial: "bad" };
  const statusBadge = (s) => badge(status(s), TONE[s]);
  const FIELD_ICON = { alt_text: "image", title: "type", content: "text", "meta._seo_description": "tag", "meta._seo_noindex": "eye" };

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
  const picture = (m) => h("span", { class: "pic" }, m && Desk.picture && Desk.picture(m.id) ? markup(Desk.picture(m.id)) : h("span", { class: "none-pic" }, icon("image")));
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
          to.append(h("span", { class: "photo", "data-media": id || "" }, picture(m)));
          return;
        } else if (ALLOWED.has(t)) { e = h(t); if (c.dataset.was) { e.className = "retag"; e.dataset.item = n; e.dataset.was = c.dataset.was.toUpperCase(); e.dataset.now = t.toUpperCase(); e.dataset.label = `${e.dataset.was} to ${e.dataset.now}`; } }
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

  /* one page as a visitor sees it, with its edits marked. o.view: changes, before or after */
  function sheet(page, items, o) {
    o = o || {};
    if (o.view === "after") items = items.filter((i) => i.decision !== "rejected");
    const of = (f) => items.find((i) => i.field === f && i.target.type !== "media"), t = of("title"), c = of("content"), d = of("meta._seo_description"), x = of("meta._seo_noindex");
    const val = (it, now) => it ? (it.decision === "rejected" || o.view === "before" ? it.before : it.after) : now;
    const meta = page.meta._seo_description || "", hidden = page.meta._seo_noindex, art = h("article", { class: "sheet v-" + (o.view || "changes"), lang: "en", "aria-label": page.title.raw });
    if (!o.mini && (d || x || t || o.search)) {
      art.append(h("div", { class: "serp" + (val(x, hidden) ? " off" : "") },
        h("div", { class: "path" }, page.link.replace(/^https?:\/\//, "").replace(/\/$/, "").replace(/\//g, " › ")),
        h("div", { class: "ttl" }, val(t, page.title.raw)),
        h("div", { class: "dsc" }, d ? line(d.before, d.after, d.n) : meta || h("span", { class: "none" }, "No meta description")),
        x ? h("div", { class: "vis" }, h("del", { class: "m", "data-item": x.n }, x.before ? "Hidden from search" : "Shown in search"), h("ins", { class: "m", "data-item": x.n }, x.after ? "Hidden from search" : "Shown in search"))
          : hidden ? h("div", { class: "vis" }, badge("Hidden from search", "warn", "eyeoff")) : null));
    }
    art.append(h("h1", { class: "headline" }, t ? line(t.before, t.after, t.n) : page.title.raw));
    const body = h("div", { class: "copy" });
    body.append(paper(c ? (c.conflict ? (o.view === "before" ? c.conflict.live : conflicted(c)) : redline(c.before, c.after)) : page.content.raw, c && c.n));
    art.append(body);
    body.querySelectorAll(".photo").forEach((p) => {
      const id = +p.dataset.media, it = items.find((i) => i.target.type === "media" && i.target.id === id), m = S.media.find((q) => q.id === id);
      p.append(h("span", { class: "alt" }, h("b", {}, "Alt"), it ? line(it.before, it.after, it.n) : m && m.alt_text || h("span", { class: "none" }, "none")));
      if (it) p.dataset.item = it.n;
    });
    if (o.mini) { art.removeAttribute("aria-label"); art.querySelectorAll("[data-item]").forEach((e) => e.removeAttribute("data-item")); return art; }
    if (o.pins) items.forEach((i) => { const m = [...art.querySelectorAll(`[data-item="${i.n}"]:not(.photo)`)], at = m[m.length > 1 && m[0].tagName === "DEL" && m[0].nextSibling === m[1] ? 1 : 0]; if (at) at[at.classList.contains("retag") ? "append" : "after"](h("span", { class: "pin", "aria-hidden": "true" }, i.n)); });
    return art;
  }
  const mini = (p, its) => h("span", { class: "mini", "aria-hidden": "true" }, p ? sheet(p, its || [], { mini: true }) : null);

  // ---------- shell ----------
  const PLACES = [["overview", "Overview"], ["review", "Review"], ["release", "Release"], ["site", "Site"], ["agent", "Agent"], ["settings", "Settings"]];
  const openHeld = (q) => q.status === "open" || (q.status === "removing" && S.sets.some((s) => s.id === q.set && ["rejected", "rolled_back"].indexOf(s.status) >= 0));
  function account() {
    return h("div", { class: "who" }, h("span", { class: "avatar", "aria-hidden": "true" }, initials(me().name)), h("span", {}, S.demo
      ? h("select", { "aria-label": "Acting as", onchange: (e) => { Desk.user(e.target.value); ui.edit = null; ui.limits = null; render(); toast("Acting as " + person(S.me)); } }, Object.entries(S.users).filter(([, u]) => u.role !== "Agent").map(([k, u]) => h("option", { value: k, selected: k === S.me }, u.name)))
      : h("b", {}, me().name), h("small", {}, me().role)));
  }
  function shell(place, ...body) {
    const n = { review: openSets().reduce((s, c) => s + waiting(c), 0), agent: (S.quarantine || []).filter(openHeld).length };
    const out = S.demo ? h("a", { href: REPO, target: "_blank", rel: "noopener" }, "Demo data") : btn("Sign out", () => { Desk.signOut(); signIn(); }, { class: "" });
    return [
      h("header", { class: "phone" }, h("span", { class: "mark" }, icon("mark")), h("b", {}, "Proofroom"), account(), btn(icon("search"), finder, { class: "btn icon", "aria-label": "Find" }), S.demo ? null : btn(icon("out"), () => { Desk.signOut(); signIn(); }, { class: "btn icon", "aria-label": "Sign out" })),
      h("aside", { class: "side" }, h("div", { class: "logo" }, h("span", { class: "mark" }, icon("mark")), "Proofroom"),
        h("nav", { class: "nav", "aria-label": "Main" }, PLACES.map(([k, l]) => h("a", { href: "#" + k, "aria-current": k === place ? "page" : null, "data-k": "nav-" + k }, tile(k), l, n[k] ? h("span", { class: "count" }, n[k]) : null))),
        h("button", { type: "button", class: "find", onclick: finder }, tile("search"), "Find", h("kbd", {}, "⌘K")),
        h("div", { class: "foot" }, account(), h("div", { class: "links" }, out, btn("Shortcuts", keys, { class: "" })))),
      h("main", { class: place, tabindex: "-1" }, body)];
  }

  // ---------- overview ----------
  const ring = (now, then) => {
    const C = 2 * Math.PI * 66, arc = (v, c, w) => `<circle cx="84" cy="84" r="66" fill="none" stroke="${c}" stroke-width="${w}" stroke-linecap="round" stroke-dasharray="${C * v / 100} ${C}" transform="rotate(-90 84 84)"/>`;
    return markup(`<svg class="ring" viewBox="0 0 168 168" role="img" aria-label="Health ${now} of 100, ${then} once the open edits are live"><defs><linearGradient id="rg" x1="0" x2="1" y1="0" y2="1"><stop stop-color="#be123c"/><stop offset="1" stop-color="#ea5478"/></linearGradient></defs><circle cx="84" cy="84" r="66" fill="none" stroke="#f6eaec" stroke-width="16"/>${arc(then, "#fbc9d2", 16)}${arc(now, "url(#rg)", 16)}<text x="84" y="92" font-size="42" font-weight="600">${now}</text><text x="84" y="114" class="sub">${then > now ? then + " with the edits" : "of 100"}</text></svg>`);
  };
  function activity() {
    const end = Math.floor(S.now / 3600), hours = Array.from({ length: 8 }, (_, i) => end - 7 + i), bins = hours.map((x) => { const l = S.calls.filter((c) => Math.floor(c.t / 3600) === x); return [l.filter((c) => !c.blocked).length, l.filter((c) => c.blocked).length]; });
    const max = Math.max(4, ...bins.map((b) => b[0] + b[1])), pct = (v) => v / max * 100, best = bins.findIndex((b) => b[0] + b[1] === max);
    return h("div", {}, h("div", { class: "cols", role: "img", "aria-label": "Agent calls an hour: " + bins.map((b, i) => `${clock(hours[i] * 3600)} ${b[0] + b[1]}`).join(", ") }, bins.map((b, i) => h("div", { class: i === best ? "top" : "", style: `--h:${pct(b[0] + b[1]) * .85}%` }, b[0] + b[1] ? h("span", { class: "tip" }, `${b[0] + b[1]} calls` + (b[1] ? `, ${b[1]} blocked` : "")) : null,
      b[1] ? h("i", { class: "stop", style: `height:${pct(b[1]) * .85}%` }) : null, b[0] ? h("i", { style: `height:${pct(b[0]) * .85}%` }) : null))), h("div", { class: "axis num", "aria-hidden": "true" }, hours.map((x) => h("span", {}, clock(x * 3600).slice(0, 2)))));
  }
  function overview() {
    const open = openSets(), edits = open.concat(S.sets.filter((s) => s.status === "approved")).flatMap((s) => R.accepted(s).filter((i) => !i.conflict).map((i) => Object.assign({ cs: s.id }, i)));
    const imp = R.impact(S, edits, S.redirects, S.year), a = imp.before, b = imp.after, found = R.audit(S.posts, S.pages, S.media, S.redirects, S.year, S.live), left = open.reduce((s, c) => s + waiting(c), 0), records = can("records.read");
    const kinds = Object.keys(CHECK).map((k) => { const n = found.filter((f) => f.check === k).length, gone = imp.resolved.filter((x) => x.indexOf(k + ":") === 0).length; return [k, n, Math.min(n, gone)]; }).filter((x) => x[1]).sort((x, y) => y[1] - x[1]), max = Math.max(1, ...kinds.map((k) => k[1]));
    const blocked = records ? S.calls.filter((c) => c.blocked).length : 0, up = (x, y) => y > x ? h("span", { title: "Once the open edits are live" }, badge(`+${y - x}`, "good", "up")) : null;
    const first = open.find((s) => !s.items.some((i) => i.conflict) && waiting(s)) || open[0], it = first && (order(first).find((i) => !i.decision && i.field === "content") || order(first)[0]), ready = S.sets.filter((s) => s.status === "approved"), going = S.releases.find((r) => ["scheduled", "running", "rolling_back"].indexOf(r._status) >= 0);
    const hero = (tag, title, sub, label, to, peek) => h("section", { class: "card hero next" }, badge(tag), h("h2", {}, title), h("p", { class: "muted" }, sub), peek, h("div", { class: "row" }, link([label, icon("right")], "#" + to)));
    const gain = first ? R.impact(S, R.accepted(first).filter((i) => !i.conflict).map((i) => Object.assign({ cs: first.id }, i)), S.redirects, S.year).after.health - a.health : 0;
    const main = going ? hero(status(going._status), going.sets.join(" and "), going._status === "scheduled" ? "Goes out at " + utc(going.due) : "Wave " + (going.wave + 1) + " of " + going.waves.length, "Open release", "release/" + going.id)
      : ready.length && !left ? hero("Ready to release", ready.map((s) => s.title).join(", "), plural(ready.reduce((n, s) => n + R.accepted(s).length, 0), "approved edit"), "Release", "release/" + ready[0].id)
      : first ? hero(first.id, first.title, `${plural(first.items.length, "edit")} on ${plural(byPage(first).size, "page")}` + (gain > 0 ? `, health +${gain}` : ""), waiting(first) ? "Review the edits" : "Approve", "review/" + first.id, h("span", { class: "peek", "aria-hidden": "true" }, mini(pageOf(pid(it)), byPage(first).get(pid(it)))))
      : hero("All clear", "Nothing waits for you", "New edits from the agent show up here", "Open the site", "site");
    const todo = [];
    S.sets.forEach((s) => {
      const clash = s.items.filter((i) => i.conflict).length, dr = drifted(s).length;
      if (clash) todo.push(["merge", "warn", "Settle " + plural(clash, "conflict"), s.title, "Settle", `review/${s.id}/${s.items.find((i) => i.conflict).n}`]);
      else if (dr || s.status === "stale") todo.push(["merge", "warn", "The live page changed", s.title, "Compare", `review/${s.id}`]);
      else if (s.status === "proposed") todo.push(["review", "accent", waiting(s) ? plural(waiting(s), "edit") + " to decide" : (s.approvals || []).length ? "Needs a second approval" : "Ready to approve", s.title, "Review", "review/" + s.id]);
      else if (s.status === "approved") todo.push(["release", "good", "Approved", s.title, "Release", "release/" + s.id]);
    });
    (S.quarantine || []).filter(openHeld).forEach((q) => todo.push(["shield", "bad", "Planted instructions", q.page.title, "Check", "agent/planted"]));
    const dead = (S.jobs || []).filter((j) => j.status === "dead").length;
    if (dead) todo.push(["jobs", "bad", plural(dead, "job") + " failed", "", "Open", "settings/jobs"]);
    const writer = found.filter((f) => f.fix === "person");
    if (writer.length) todo.push(["pen", "", plural(writer.length, "problem") + " need a writer", [...new Set(writer.map((f) => CHECK[f.check]))].slice(0, 2).join(", "), "See", "site"]);
    return shell("overview", head("Overview", S.site.name),
      h("div", { class: "grid g4" }, kpi("Site health", a.health, "of 100", up(a.health, b.health)), kpi("Edits to decide", left, null, open.length ? badge(plural(open.length, "change set")) : null, "var(--warn)"),
        kpi("Pages in search", a.indexable, "of " + pages().length, up(a.indexable, b.indexable), "var(--good)"),
        records ? kpi("Agent calls", S.calls.length, null, blocked ? badge(blocked + " blocked", "bad", "ban") : null, "#4a1828") : kpi("Internal links", a.links, null, up(a.links, b.links), "#4a1828")),
      h("div", { class: "grid g-side stretch" }, card("chart", "Site problems", h("span", { class: "legend end" }, h("i", { class: "fix" }), "Fixed by open edits", h("i", {}), "Stays"),
        h("div", { class: "health" }, ring(a.health, b.health), h("div", { class: "kinds" }, kinds.map(([k, n, gone]) => h("a", { href: "#site", onclick: () => { ui.check = k; }, title: `${n}, ${gone} fixed by open edits` }, h("span", { class: "nm cut" }, CHECK[k]), h("span", { class: "tr", "aria-hidden": "true" }, n - gone ? h("i", { style: `width:${(n - gone) / max * 100}%` }) : null, gone ? h("i", { class: "fix", style: `width:${gone / max * 100}%` }) : null), h("b", { class: "r" }, n)))))), main),
      h("div", { class: "grid g2" }, flush("list", "Needs you", todo.length ? badge(todo.length, "accent") : null, todo.length ? h("div", { class: "list" }, todo.map(([ic, tone, t, sub, label, to]) => h("div", {}, tile(ic, tone), h("div", { class: "grow" }, h("b", {}, t), h("small", { class: "cut" }, sub)), link(label, "#" + to, { class: "btn sm" })))) : empty("All done")),
        records ? card("agent", "Agent calls", h("span", { class: "legend end" }, h("i", { style: "background:#ea5478" }), "Allowed", h("i", { style: "background:#4a1828" }), "Blocked"), activity(), h("div", { class: "row", style: "margin-top:16px" }, [...new Set(S.calls.map((c) => c.session))].slice(-3).map((s) => badge(`${(S.calls.find((c) => c.session === s) || {}).client || s} ${S.calls.filter((c) => c.session === s).length}`)), link("Open", "#agent", { class: "btn sm end" })))
          : flush("log", "Latest", null, h("div", { class: "list" }, S.log.slice(-5).reverse().map((e) => h("div", {}, h("span", { class: "avatar", "aria-hidden": "true" }, initials(person(e.who))), h("div", { class: "grow" }, h("b", {}, cap(e.what)), h("small", {}, person(e.who))), h("span", { class: "muted small num" }, when(e.at))))))));
  }

  // ---------- review ----------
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
    if (!cs) return shell("review", head("Review"), h("section", { class: "card" }, empty("No edits to review yet", "review", link("Connect an agent", "#settings/connect"))));
    S.sets.forEach((s) => s.items.forEach((i) => { i.key = s.id + ":" + i.n; }));
    const groups = byPage(cs), page = pageOf(pid(it)), items = groups.get(pid(it)), drift = drifted(cs), done = cs.items.length - waiting(cs);
    const strip = h("div", { class: "strip" }, h("ol", { "aria-label": "Pages in this change set", "data-scroll": "strip" + cs.id }, [...groups].map(([id, its]) => {
      const p = pageOf(id), left = its.filter((i) => !i.decision).length, first = its.find((i) => !i.decision) || its[0], clash = its.some((i) => i.conflict);
      return h("li", {}, h("a", { href: `#review/${cs.id}/${first.n}`, "aria-current": id === pid(it) ? "true" : null, "data-k": "thumb-" + id }, mini(p, its), h("span", {}, h("b", { class: "cut" }, p ? p.title.raw : "Deleted page"), clash ? badge("Conflict", "warn") : left ? badge(plural(left, "edit"), "accent") : badge("Decided", "good", "check"))));
    })));
    const sel = h("select", { class: "input auto", "aria-label": "Change set", "data-k": "set", onchange: (e) => go("review/" + e.target.value) }, S.sets.map((s) => h("option", { value: s.id, selected: s === cs }, `${s.id}  ${s.title}`)));
    const view = ui.view === "side" && innerWidth <= 760 ? "changes" : ui.view, frame = (v, pins) => h("div", { class: "frame" + (ui.width === "phone" ? " phone-w" : "") }, h("div", { class: "sitebar", "aria-hidden": "true" }, h("b", {}, S.site.name), S.pages.filter((p) => p.menu_order === 0).slice(0, 2).map((p) => h("span", {}, p.title.raw))), sheet(page, items, { view: v, pins }));
    return shell("review", head("Review", null, actions(cs, it, drift)),
      h("section", { class: "card setbar", "aria-label": "Change set" }, sel, h("div", { class: "prog" }, h("span", { class: "bar", "aria-hidden": "true" }, h("i", { style: `width:${done / cs.items.length * 100}%` })), h("span", { role: "status" }, stateLine(cs, done))), statusBadge(cs.status)), strip,
      h("div", { class: "work" }, h("section", { class: "card flush view", "aria-label": "Page preview" }, h("div", { class: "chrome" }, h("span", { class: "url" }, icon("lock"), h("span", { class: "cut" }, page ? page.link.replace(/^https?:\/\//, "") : "")),
        toggle("View", [["changes", "Changes"], ["before", "Before"], ["after", "After"], ["side", "Side by side", "side-by"]], view, (v) => { ui.view = v; render(); reveal(); }), toggle("Width", [["wide", icon("monitor")], ["phone", icon("phone")]], ui.width, (v) => { ui.width = v; render(); reveal(); })),
        h("div", { class: "stage", tabindex: "0", "aria-label": "Page", "data-scroll": "board" + cs.id + pid(it), onclick: (e) => { const m = e.target.closest("[data-item]"); if (m && +m.dataset.item !== it.n) go(`review/${cs.id}/${m.dataset.item}`); } },
          !page ? empty("This page no longer exists", "alert") : view === "side" ? h("div", { class: "pair" }, h("div", {}, h("h3", {}, "Before"), frame("before")), h("div", {}, h("h3", {}, "After"), frame("after"))) : frame(view, view === "changes"))),
        h("section", { class: "card flush panel" }, h("div", { class: "card-head" }, chip("review", "Edits"), h("span", { class: "end muted small num" }, `${order(cs).indexOf(it) + 1} of ${cs.items.length}`), h("span", { class: "row" }, btn(icon("left"), () => step(-1), { class: "btn sm icon", style: "width:34px", "aria-label": "Previous edit", "data-k": "prev", disabled: order(cs)[0] === it }), btn(icon("right"), () => step(1), { class: "btn sm icon", style: "width:34px", "aria-label": "Next edit", "data-k": "next", disabled: order(cs)[cs.items.length - 1] === it }))),
          h("ol", { class: "body", "aria-label": "Edits on this page", "data-scroll": "edits" + cs.id + pid(it) }, items.map((i) => note(cs, i, i === it))))));
  }
  function stateLine(cs, done) {
    if (cs.status !== "proposed") return status(cs.status);
    const got = (cs.approvals || []).length;
    if (got) return `Approved by ${cs.approvals.map((a) => a.name || person(a.by)).join(", ")}, one more needed`;
    return `${done} of ${cs.items.length} decided`;
  }
  function actions(cs, it, drift) {
    const out = [], all = !waiting(cs), okd = R.accepted(cs), two = R.secondPerson(S.policy.agent, R.facts(okd), cs.exposed), clash = okd.some((i) => i.conflict);
    if (["proposed", "stale", "approved"].indexOf(cs.status) >= 0 && (drift.length || cs.status === "stale")) {
      out.push(badge("The live page changed", "warn", "alert"));
      out.push(btn([icon("merge"), "Merge"], () => act("merge", [cs.id], (r) => {
        toast(r.conflicts.length ? plural(r.conflicts.length, "conflict") + " to settle" : r.already.length && !r.merged.length ? "The live page already says this" : "Merged with the live page");
        lastPlace = "";
        go(`review/${cs.id}/${r.conflicts[0] || r.merged[0] || it.n}`);
      }), { class: "btn primary" }));
      return out;
    }
    if (cs.status === "proposed") {
      const mine = (cs.approvals || []).some((a) => a.by === S.me), blocked = okd.map((i) => R.itemBlock(me(), cs, i)).find(Boolean);
      if (two && !(cs.approvals || []).length) out.push(h("span", { title: cap(two) }, badge("Needs two people", "warn", "users")));
      out.push(btn("Reject all", () => act("reject", [cs.id], () => toast(cs.id + " rejected", () => act("reopen", [cs.id])))));
      out.push(btn([icon("check"), okd.length === cs.items.length ? "Approve all" : `Approve ${okd.length}`], () => act("approve", [cs.id], () => toast(setOf(cs.id).status === "approved" ? cs.id + " approved" : "First approval saved. A second person has to approve too.")),
        { class: "btn primary", disabled: !okd.length || clash || mine || !!blocked, title: clash ? "Settle the conflict first" : mine ? "A second person has to approve" : blocked ? cap(blocked) : null, "data-k": "approve" }));
    } else if (cs.status === "approved") out.push(btn([icon("undo"), "Take back"], () => act("reopen", [cs.id], () => toast(cs.id + " is open again"))), link([icon("release"), "Release"], "#release/" + cs.id, { class: "btn primary" }));
    else if (["scheduled", "running", "applying"].indexOf(cs.status) >= 0) out.push(link("Open release", "#release/" + (cs.release || "")));
    else if (["rolled_back", "rejected"].indexOf(cs.status) >= 0) out.push(btn([icon("undo"), "Reopen"], () => act("reopen", [cs.id], () => toast(cs.id + " is open again"))));
    else if (cs.status === "applied" || cs.status === "partial") {
      if (!S.demo && Object.values(cs.verify || {}).some((v) => v && v.ok === false)) out.push(btn("Propose the held edits again", () => act("followUp", [cs.id], (id) => go("review/" + id))));
      if (can("changeset.rollback")) out.push(btn([icon("undo"), "Roll back"], () => act("rollback", [cs.id], () => toast(S.demo ? "Rolled back" : "Rollback queued"))));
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
    const why = R.itemBlock(me(), cs, it), state = it.already ? badge("Already live") : it.conflict ? badge("Conflict", "warn") : it.decision ? badge(cap(it.decision), it.decision === "accepted" ? "good" : "bad", it.decision === "accepted" ? "check" : "x") : null;
    const top = [h("span", { class: "pin" }, it.n), h("span", { class: "nm" }, kind(it)), state];
    if (!on) return h("li", { class: "edit", "data-n": it.n }, h("a", { href: `#review/${cs.id}/${it.n}`, "data-k": "note-" + it.n }, top));
    const kids = [], ed = ui.edit && ui.edit.key === it.key ? ui.edit : null, l = it.field === "content" && !it.conflict ? linkChange(it) : null;
    if (it.reason && !it.conflict) kids.push(h("p", {}, cap(it.reason)));
    if (l && l.gone.length + l.added.length && l.gone.length + l.added.length <= 4) kids.push(h("p", { class: "addr" }, l.gone.map((x) => h("del", { class: "m" }, x[0])), l.added.map((x) => h("ins", { class: "m", style: "margin:0" }, x[0]))));
    const code = it.field === "content" && !it.conflict ? R.markup(it.before, it.after) : null;
    if (code && code.gone.length + code.added.length) kids.push(h("details", { open: code.gone.length + code.added.length < 4 }, h("summary", { class: "small muted" }, "Markup"), h("p", { class: "addr", style: "margin-top:6px" }, code.gone.slice(0, 20).map((x) => h("del", { class: "m" }, x)), code.added.slice(0, 20).map((x) => h("ins", { class: "m", style: "margin:0" }, x)))));
    const by = [it.edited_by ? "Edited by " + person(it.edited_by) : null, it.merge && !it.already ? "Merged with the live page" : null].filter(Boolean);
    if (by.length) kids.push(h("p", { class: "muted small" }, by.join(". ")));
    if (it.note && it.note !== "The live page already says this" && it.decision !== "rejected") kids.push(h("p", { class: "said" }, it.note));
    const clash = open_(cs) && it.decision !== "rejected" && cs.created_by !== "proofroom" ? R.broken(S.policy.house || [], it) : null;
    if (clash) kids.push(h("p", { class: "lock" }, icon("shield"), h("span", {}, "House rule " + R.say(clash))));
    if (it.conflict && open_(cs)) kids.push(settle(cs, it, why));
    else if (ed) kids.push(rewriter(cs, it, ed));
    else if (open_(cs)) {
      if (why) kids.push(h("p", { class: "lock" }, icon("lock"), h("span", {}, cap(why))));
      else if (it.already) { /* nothing left to decide */ }
      else {
        kids.push(h("div", { class: "row" },
          btn([icon("check"), it.decision === "accepted" ? "Accepted" : "Accept", it.decision ? null : kbd("A")], () => decide(cs, it, "accepted"), { class: "btn yes" + (!it.decision && !drifted(cs).length ? " primary" : ""), disabled: it.decision === "accepted", "data-k": "accept" }),
          btn([icon("x"), it.decision === "rejected" ? "Rejected" : "Reject", it.decision ? null : kbd("R")], () => decide(cs, it, "rejected"), { class: "btn no", disabled: it.decision === "rejected", "data-k": "reject" })));
        if (canRewrite(it)) kids.push(btn([icon("pen"), "Rewrite", kbd("E")], () => { ui.edit = { key: it.key, text: it.after, rev: it.rev || 0 }; render(); focus("rewrite"); }, { "data-k": "edit" }));
        if (it.decision === "rejected") kids.push(h("form", { class: "row", onsubmit: (e) => { e.preventDefault(); act("decide", [cs.id, it.n, "rejected", e.target.elements[0].value.trim()], () => toast("Note saved")); } },
          h("input", { class: "input fill", "aria-label": "Reason for the agent", placeholder: "Reason for the agent", value: it.note || "", maxlength: 1000, "data-k": "why" }), h("button", { class: "btn", style: "flex:none" }, "Save")));
        if (it.decision === "rejected" && can("policy.edit") && editorish() && cs.created_by !== "proofroom") {
          const mine = (S.policy.house || []).find((r) => r.from && r.from.set === cs.id && r.from.n === it.n && R.breaks(r, it));
          if (ui.rule && ui.rule.key === it.key) kids.push(ruleForm(ui.rule, { cs, it }));
          else if (mine) kids.push(h("a", { class: "small", href: "#agent/rules" }, `${mine.id} stops this from now on`));
          else kids.push(btn([icon("shield"), "Don't propose this again"], () => { const o = R.offers(it), k = o.phrase.length ? "phrase" : "lock"; ui.rule = { key: it.key, kind: k, value: k === "phrase" ? o.phrase[0] : "", page: k === "lock" ? pid(it) : null, field: k === "lock" ? it.field : null }; render(); focus("rule-kind"); inView(); }, { "data-k": "rule" }));
        }
      }
    } else if (it.note && it.decision === "rejected") kids.push(h("p", { class: "said" }, it.note));
    return h("li", { class: "edit on", "data-n": it.n }, h("div", { class: "top" }, top), kids.length ? h("div", { class: "in-body" }, kids) : null);
  }
  function checkList(it, text) {
    const page = pageOf(pid(it)), art = page ? R.textOf(page.content.raw) : "";
    return h("ul", { class: "checks", "aria-live": "polite" }, R.DRAFT[it.field](text, it, art).map(([l, ok]) => h("li", { class: ok ? "ok" : "no" }, icon(ok ? "ok" : "no"), h("span", {}, l, h("span", { class: "vh" }, ok ? ": pass" : ": fix")))));
  }
  function rewriter(cs, it, ed) {
    const passes = (t) => R.DRAFT[it.field](t, it, R.textOf((pageOf(pid(it)) || { content: { raw: "" } }).content.raw)).every((c) => c[1]);
    const count = h("span", { class: "muted small num" }, [...ed.text.trim()].length + " characters"), checks = h("div", {}, checkList(it, ed.text)), save = h("button", { class: "btn primary", disabled: !passes(ed.text) }, "Save");
    return h("form", { class: "stack", onsubmit: (e) => { e.preventDefault(); const next = nextOpen(cs, it.n); act("revise", [cs.id, it.n, ed.text.trim(), ed.rev], () => { ui.edit = null; toast("Saved and accepted"); if (next) go(`review/${cs.id}/${next.n}`); }); } },
      h("textarea", { class: "input", "aria-label": kind(it), rows: it.field === "title" ? 2 : 5, "data-k": "rewrite", value: ed.text, oninput: (e) => { ed.text = e.target.value; count.textContent = [...ed.text.trim()].length + " characters"; checks.replaceChildren(checkList(it, ed.text)); save.disabled = !passes(ed.text); },
        onkeydown: (e) => { if (e.key === "Escape") { ui.edit = null; render(); focus("edit"); } if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && !save.disabled) e.target.form.requestSubmit(); } }),
      count, checks, h("div", { class: "row" }, save, btn("Cancel", () => { ui.edit = null; render(); focus("edit"); })));
  }
  function settle(cs, it, why) {
    const ch = ui.choices[it.key] = ui.choices[it.key] || {}, list = R.conflicts(it.conflict.segments);
    const ready = list.every((g) => ch[g.n] && (typeof ch[g.n] === "string" || ch[g.n].text.trim()));
    if (why) return h("p", { class: "lock" }, icon("lock"), h("span", {}, cap(why)));
    return h("div", { class: "settle" }, list.map((g) => {
      const c = ch[g.n], name = `c-${it.key}-${g.n}`, plain = (v) => bare(v) || "(removed)";
      const opt = (v, label, text) => h("label", { class: "opt" }, h("input", { type: "radio", name, checked: v === "own" ? !!(c && c.text !== undefined) : c === v, "data-k": name + v,
        onchange: () => { ch[g.n] = v === "own" ? { text: plain(g.live) } : v; render(); if (v === "own") focus(name + "text"); } }), h("span", {}, h("b", {}, label), text ? h("span", {}, text) : null));
      return h("fieldset", {}, h("legend", {}, list.length > 1 ? `Conflict ${g.n + 1} of ${list.length}` : "Both changed this"),
        opt("live", "Live now", plain(g.live)), opt("proposed", "Proposed", plain(g.proposed)), it.field === "content" ? opt("both", "Keep both") : null, opt("own", "Write it"),
        c && c.text !== undefined ? h("textarea", { class: "input", "aria-label": "Your text", rows: 4, value: c.text, "data-k": name + "text", oninput: (e) => { c.text = e.target.value; render(); } }) : null);
    }), btn("Use this", () => {
      const out = {};
      list.forEach((g) => { const c = ch[g.n]; out[g.n] = typeof c === "string" ? c : { text: it.field === "content" ? ownHtml(g, c.text.trim()) : c.text.trim() }; });
      act("settle", [cs.id, it.n, out], () => { delete ui.choices[it.key]; toast("Conflict settled"); const n = nextOpen(cs, it.n); if (n) go(`review/${cs.id}/${n.n}`); });
    }, { class: "btn primary", disabled: !ready, "data-k": "settle" }));
  }
  /* typed text goes back inside the tags the live version had around it */
  function ownHtml(g, text) {
    const pre = (g.live.match(/^\s*(?:<[^>]+>\s*)*/) || [""])[0], post = (g.live.slice(pre.length).match(/(?:\s*<\/[^>]+>)*\s*$/) || [""])[0];
    return pre.replace(/<\/?(a|b|i|em|strong|span)\b[^>]*>/gi, "") + escapeHtml(text) + post.replace(/<\/(a|b|i|em|strong|span)>/gi, "");
  }
  /* bring the open edit's mark into view, inside the preview only */
  function reveal() {
    const cur = app.querySelector(".edit.on"), stage = app.querySelector(".stage");
    if (!cur || !stage) return;
    const marks = [...stage.querySelectorAll(`[data-item="${cur.dataset.n}"]`)], shown = stage.querySelector(".conf") || marks.find((m) => m.offsetParent !== null) || marks[0];
    marks.forEach((m) => m.classList.add("focus"));
    if (shown) stage.scrollTop += shown.getBoundingClientRect().top - stage.getBoundingClientRect().top - Math.min(150, stage.clientHeight / 3);
    [[".strip ol", ".strip [aria-current]"], [".panel .body", ".edit.on"]].forEach(([box, el]) => { const b = app.querySelector(box), e = app.querySelector(el); if (!b || !e) return; const x = b.getBoundingClientRect(), y = e.getBoundingClientRect(); if (y.left < x.left || y.right > x.right) b.scrollLeft += y.left - x.left - 40; if (y.top < x.top || y.bottom > x.bottom) b.scrollTop += y.top - x.top; });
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
  const history_ = (id) => S.releases.length ? h("select", { class: "input auto", "aria-label": "Release", "data-k": "rel", onchange: (e) => go("release" + (e.target.value ? "/" + e.target.value : "")) },
    h("option", { value: "", selected: !id }, "New release"), S.releases.slice().reverse().map((r) => h("option", { value: r.id, selected: r.id === id }, `${r.id}  ${r.sets.join(", ")}  ${status(r._status).toLowerCase()}`))) : null;
  function newRelease() {
    const list = S.sets.filter((s) => ["proposed", "approved", "stale"].indexOf(s.status) >= 0 && R.accepted(s).length);
    if (!list.length) return [head("Release", null, history_()), h("section", { class: "card" }, empty("Nothing to release", "release", link("Open review", "#review")))];
    if (setOf(route[1]) && ui.from !== route[1]) { ui.pick = [route[1]]; ui.from = route[1]; }
    const ready = list.filter((s) => s.status === "approved").map((s) => s.id);
    let pick = (ui.pick || []).filter((id) => list.some((s) => s.id === id));
    if (!pick.length && !ui.pick) pick = ready.length ? ready : [list[0].id];
    const edits = pick.flatMap((id) => R.accepted(setOf(id)).filter((i) => !i.conflict).map((i) => Object.assign({ cs: id }, i)));
    const waves = R.plan(edits, S.posts, S.pages, S.settings.wave_size), imp = R.impact(S, edits, S.redirects, S.year), wait = Desk.windowWait(), open = clock(S.now + wait);
    const unready = pick.filter((id) => ready.indexOf(id) < 0), other = pick.find((id) => ready.indexOf(id) >= 0 && !(setOf(id).approvals || []).some((a) => a.by === S.me));
    const stop = !pick.length ? "Choose a change set" : unready.length ? unready.join(" and ") + (unready.length > 1 ? " are" : " is") + " not approved yet" : !can("changeset.apply") ? "Only an approver can release" : other ? "Only someone who approved it can release it" : null;
    const start = (now) => act("release", [pick, now], (id) => { ui.pick = null; ui.run = null; go("release/" + id); toast(now || !wait ? "Release started" : "Scheduled for " + open + " UTC"); });
    const key = pick.join() + waves.length;
    if (ui.run && ui.run.key !== key) ui.run = null;
    return [
      head("Release", null, history_()),
      h("div", { class: "grid g-side stretch" },
        h("fieldset", { class: "card flush" }, h("legend", { class: "vh" }, "Change sets"), h("div", { class: "card-head" }, chip("pages", "Change sets"), badge(pick.length + " chosen", pick.length ? "accent" : "")), h("div", { class: "list" }, list.map((s) => h("label", { class: "pickrow" }, h("input", { type: "checkbox", checked: pick.indexOf(s.id) >= 0, "data-k": "pick-" + s.id, onchange: (e) => { ui.pick = e.target.checked ? pick.concat(s.id) : pick.filter((x) => x !== s.id); render(); } }),
          h("span", { class: "grow" }, h("b", {}, s.title), h("small", {}, `${s.id}, ${plural(R.accepted(s).length, "edit")} on ${plural(byPage(s).size, "page")}`)), statusBadge(s.status), s.status === "approved" ? null : link("Review", "#review/" + s.id, { class: "btn sm" }))))),
        h("section", { class: "card hero" }, badge(stop ? "Not ready" : wait ? "Next window" : "Window is open"), h("p", { class: "big num", style: "margin-top:14px" }, wait ? utc(S.now + wait) : "Now"), h("p", { class: "muted" }, stop || `${plural(edits.length, "edit")} in ${plural(waves.length, "wave")}`),
          h("div", { class: "row" }, btn(wait ? "Schedule" : "Release", () => start(false), { disabled: !!stop, "data-k": "release" }), wait && can("release.now") ? btn("Release now", () => start(true), { disabled: !!stop, class: "btn ghost" }) : null))),
      waves.length ? [h("section", { class: "card" }, h("div", { class: "card-head" }, chip("list", "Waves"), rehearsal(waves, edits, key)), waveRow(waves, edits, ui.run ? ui.run.events.slice(0, ui.step) : [])), effect(imp)] : null];
  }
  function rehearsal(waves, edits, key) {
    return h("form", { class: "row end", onsubmit: (e) => {
      e.preventDefault();
      const content = waves.flat().filter((n) => n.key.indexOf("page:") === 0), page = (content.find((n) => n.page === 103) || content[content.length - 1] || waves[0][0]).page;
      ui.run = { key, fault: ui.fault, events: R.simulate(waves, new Map(edits.map((x) => [x.cs + ":" + x.n, x])), ui.fault, page) };
      ui.step = matchMedia("(prefers-reduced-motion: reduce)").matches ? 999 : 0;
      clearInterval(ui.timer);
      const tick = () => { ui.step++; render(); if (!ui.run || ui.step >= ui.run.events.length) clearInterval(ui.timer); };
      if (ui.step) render(); else { tick(); ui.timer = setInterval(tick, 130); }
    } }, h("select", { class: "input auto", "aria-label": "What goes wrong in the rehearsal", "data-k": "fault", onchange: (e) => { ui.fault = e.target.value; ui.run = null; render(); } }, Object.entries(FAULTS).map(([k, l]) => h("option", { value: k, selected: k === ui.fault }, l))),
      h("button", { class: "btn", "data-k": "rehearse" }, icon("play"), "Rehearse"));
  }
  const EV = { written: "Saved", held: "Held", reverted: "Reverted", put_back: "Put back", kept: "Kept a newer edit" }, EVT = { written: "good", held: "warn", reverted: "bad", put_back: "bad", kept: "warn" };
  const itemIn = (e) => { const cs = setOf(e.cs); return cs && cs.items.find((i) => i.n === e.n); };
  function waveRow(waves, edits, events) {
    const last = new Map(), gates = {};
    let end = null;
    events.forEach((e) => { if (e.cs) last.set(e.cs + ":" + e.n, e.what); if (e.what === "check_ok" || e.what === "check_failed") gates[e.wave] = e; if (e.what === "live" || e.what === "rolled_back") end = e; });
    const started = events.length > 0, failed = events.find((e) => e.what === "check_failed"), held = [...last.values()].filter((x) => x === "held" || x === "reverted").length;
    return [
      h("ol", { class: "waves", tabindex: "0", "aria-label": "Waves", "data-scroll": "waves" }, waves.map((w, i) => h("li", { class: gates[i] ? (gates[i].what === "check_ok" ? "ok" : "no") : "" },
        h("h3", {}, h("span", { class: "coin num" }, gates[i] ? icon(gates[i].what === "check_ok" ? "check" : "x") : i + 1), TIER[w[0].tier]),
        h("ul", {}, w.map((n) => h("li", {}, h("a", { href: `#review/${n.edits[0][0]}/${n.edits[0][1]}` }, (pageOf(n.page) || { title: { raw: n.title } }).title.raw),
          n.edits.map(([c, k]) => { const it = itemIn({ cs: c, n: k }), s = last.get(c + ":" + k); return h("span", { class: "ed" }, it ? kind(it) : k, s ? badge(EV[s] || s, EVT[s]) : null); }),
          n.after.length ? h("small", {}, "After " + n.after.map((k) => { const p = pageOf(+k.split(":")[1]); return p ? p.title.raw : k; }).join(", ")) : null))),
        gates[i] ? badge(gates[i].what === "check_ok" ? "Pages look right" : `${(pageOf(gates[i].page) || { title: { raw: "A page" } }).title.raw} ${gates[i].why}`, "gate " + (gates[i].what === "check_ok" ? "good" : "bad")) : badge("Page check", "gate", "eye")))),
      started ? h("p", { style: "margin-top:14px", role: "status" }, end ? (end.what === "live" ? badge(held ? `Live, ${plural(held, "edit")} not applied` : "Live", held ? "warn" : "good", "check") : badge("Everything put back", "bad", "undo")) : failed ? badge("Putting everything back", "bad", "undo") : badge("Releasing", "accent", "clock")) : null];
  }
  function effect(i) {
    const rows = [["Health", "health"], ["Serious problems", "high", -1], ["Other problems", null, -1], ["Pages in search", "indexable"], ["Internal links", "links"], ["Reachable from the menu", "reachable"]];
    const v = (s, k) => k ? s[k] : s.medium + s.low;
    const moved = i.pages.filter((p) => ["inbound", "clicks", "indexable"].some((k) => p[k][0] !== p[k][1]));
    const c = (x) => x === null ? "none" : x, pair = (q) => q[0] === q[1] ? c(q[0]) : [h("span", { class: "muted" }, c(q[0]), " to "), h("b", {}, c(q[1]))];
    return [h("div", { class: "grid g3 eff" }, rows.map(([l, k, dir]) => {
      const a = v(i.before, k), b = v(i.after, k), good = (b - a) * (dir || 1);
      return h("div", { class: "card kpi" }, h("div", { class: "label" }, l), h("div", { class: "ba" }, a !== b ? [h("span", { class: "was" }, a), icon("right")] : null, h("span", { class: good > 0 ? "up" : good < 0 ? "down" : "" }, b)));
    })),
      moved.length ? flush("link", "Pages that change", null, h("div", { class: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Page"), h("th", { class: "r" }, "Links to it"), h("th", { class: "r" }, "Clicks from menu"))), h("tbody", {}, moved.map((p) => h("tr", {}, h("td", {}, h("a", { class: "t", href: "#site/" + p.id }, pageOf(p.id) ? pageOf(p.id).title.raw : "Page " + p.id), p.indexable[0] !== p.indexable[1] ? h("small", {}, p.indexable[1] ? "Shown in search" : "Hidden from search") : null), h("td", { class: "r" }, pair(p.inbound)), h("td", { class: "r" }, pair(p.clicks)))))))) : null];
  }
  function oneRelease(rel) {
    const st = rel._status, held = rel.sets.some((id) => Object.values((setOf(id) || {}).verify || {}).some((x) => x && x.ok === false));
    const buttons = [
      st === "scheduled" && S.demo ? btn(rel.due > S.now ? `Skip to ${clock(rel.due)}` : "Run it", () => act("run", [rel.id], () => toast("Release is live")), { "data-k": "run" }) : null,
      st === "scheduled" && can("release.cancel") ? btn("Cancel", () => act("cancel", [rel.id], () => { toast("Release cancelled"); go("release"); }), { class: "btn ghost" }) : null,
      st === "live" && held && !S.demo ? rel.sets.map((id) => btn("Propose held edits again", () => act("followUp", [id], (n) => go("review/" + n)))) : null,
      st === "live" && can("changeset.rollback") ? rel.sets.filter((id) => (setOf(id) || {}).status === "applied").map((id) => btn([icon("undo"), rel.sets.length > 1 ? "Roll back " + id : "Roll back"], () => act("rollback", [id], () => toast(S.demo ? id + " rolled back" : "Rollback queued")))) : null].flat().filter(Boolean);
    return [
      head("Release", null, history_(rel.id)),
      h("div", { class: "grid g-side stretch" }, flush("pages", "Change sets", null, h("div", { class: "list" }, rel.sets.map((id) => setOf(id)).filter(Boolean).map((s) => h("div", {}, tile("review", "accent"), h("div", { class: "grow" }, h("b", {}, s.title), h("small", {}, `${s.id}, ${plural(R.accepted(s).length, "edit")}`)), statusBadge(s.status), link("Open", "#review/" + s.id, { class: "btn sm" }))))),
        h("section", { class: "card hero" }, badge(rel.id), h("p", { class: "big", style: "margin-top:14px" }, status(st)), h("p", { class: "muted" }, rel.why ? cap(rel.why) : st === "scheduled" ? "Goes out at " + utc(rel.due) : `${plural(rel.waves.flat().reduce((n, x) => n + x.edits.length, 0), "edit")} in ${plural(rel.waves.length, "wave")}`), buttons.length ? h("div", { class: "row" }, buttons) : null)),
      card("list", "Waves", null, waveRow(rel.waves, [], rel.events)), effect(rel.impact)];
  }

  // ---------- site ----------
  const FIXES = { missing_alt: "alt_text", missing_meta: "meta._seo_description", duplicate_meta: "meta._seo_description", noindex_important: "meta._seo_noindex", title_too_long: "title", broken_internal_link: "content", h1_in_content: "content" };
  function site() {
    const found = R.audit(S.posts, S.pages, S.media, S.redirects, S.year, S.live), g = R.graph(S.posts, S.pages), n = R.score(found, pages().length), cur = pageOf(+route[1]);
    if (cur) return onePage(cur, found.filter((x) => x.target.id === cur.id), g);
    const kinds = [...new Set(found.map((f) => f.check))], q = ui.find.trim().toLowerCase();
    const list = pages().map((p) => ({ p, f: found.filter((x) => x.target.id === p.id && (!ui.check || x.check === ui.check)) })).filter((x) => (!ui.check || x.f.length) && (!q || (x.p.title.raw + " " + x.p.link).toLowerCase().indexOf(q) >= 0)).map((x) => Object.assign(x, { w: x.f.reduce((s, f) => s + { high: 9, medium: 2, low: 1 }[f.severity], 0) })).sort((a, b) => b.w - a.w || a.p.id - b.p.id);
    return shell("site", head("Site", `Health ${n} of 100, ${plural(found.length, "problem")}`,
      h("div", { class: "search" }, icon("search"), h("input", { class: "input", type: "search", placeholder: "Find a page", "aria-label": "Find a page", value: ui.find, "data-k": "sitefind", oninput: (e) => { ui.find = e.target.value; render(); } })),
      h("select", { class: "input auto", "aria-label": "Problem type", "data-k": "check", onchange: (e) => { ui.check = e.target.value; render(); } }, h("option", { value: "" }, "All pages"), kinds.map((k) => h("option", { value: k, selected: k === ui.check }, `${CHECK[k]} (${found.filter((f) => f.check === k).length})`)))),
      list.length ? h("div", { class: "gallery" }, list.map(({ p, f }) => h("a", { class: "card", href: "#site/" + p.id, "data-k": "page-" + p.id }, mini(p), h("div", { class: "cap" }, h("b", {}, p.title.raw), h("div", { class: "meta" }, f.length ? badge(plural(f.length, "problem"), f.some((x) => x.severity === "high") ? "bad" : "warn") : badge("Healthy", "good", "check"), h("span", { title: "Links to this page" }, icon("link"), g.inbound.get(p.id), h("span", { class: "vh" }, " links to it")), p.meta._seo_noindex ? h("span", { title: "Hidden from search" }, icon("eyeoff"), h("span", { class: "vh" }, "Hidden from search")) : null)))))
        : h("section", { class: "card" }, empty("No page matches", "search", btn("Show all pages", () => { ui.find = ""; ui.check = ""; render(); }))));
  }
  function onePage(cur, mine, g) {
    const c = g.depth.get(cur.id), q = (S.quarantine || []).find((x) => x.page.id === cur.id && openHeld(x)), open = openSets().concat(S.sets.filter((s) => s.status === "approved")).flatMap((s) => s.items.map((i) => ({ s, i })));
    const prop = (f) => open.find(({ i }) => (f.media_id ? i.target.id === f.media_id : pid(i) === cur.id) && FIXES[f.check] === i.field);
    const fact = (k, v) => [h("dt", {}, k), h("dd", {}, v)];
    return shell("site", head(cur.title.raw, cur.link.replace(/^https?:\/\//, ""), link([icon("left"), "All pages"], "#site"), S.demo || !/^https?:/.test(cur.link) ? null : link([icon("external"), "Open page"], cur.link, { target: "_blank", rel: "noopener" })),
      h("div", { class: "split" }, h("section", { class: "card flush" }, h("div", { class: "stage", style: "overflow:visible" }, h("div", { class: "frame" }, sheet(cur, [], { search: true })))),
        h("div", { class: "stack sticky" }, flush("alert", "Problems", mine.length ? badge(mine.length, "accent") : null, q || mine.length ? h("div", { class: "list" }, q ? h("div", {}, tile("shield", "bad"), h("div", { class: "grow" }, h("b", {}, "Planted instructions"), h("small", {}, "Closed to the agent")), link("Check", "#agent/planted", { class: "btn sm" })) : null,
          mine.map((f) => { const p = prop(f); return h("div", {}, tile(f.fix === "person" ? "pen" : FIELD_ICON[FIXES[f.check]] || "alert", f.severity === "high" ? "bad" : f.severity === "medium" ? "warn" : ""), h("div", { class: "grow" }, h("b", {}, CHECK[f.check]), h("small", {}, f.href || (f.same_as && pageOf(f.same_as) ? ["Same as ", h("a", { href: "#site/" + f.same_as }, pageOf(f.same_as).title.raw)] : f.fix === "person" ? "Needs a writer" : ""))), p ? link("Open edit", `#review/${p.s.id}/${p.i.n}`, { class: "btn sm" }) : null); })) : empty("No problems")),
          card("link", "Page", null, h("dl", { class: "facts" }, fact("Links to it", g.inbound.get(cur.id)), fact("Links from it", g.out.get(cur.id).length), fact("Clicks from the menu", c === undefined ? "No path" : c), fact("Words", R.wordCount(cur.content.raw)), fact("Edited", String(cur.modified || "").slice(0, 10)))))));
  }

  // ---------- agent ----------
  const denied = (place_) => shell(place_, head(cap(place_)), h("section", { class: "card" }, empty("Open to editors and admins", "lock")));
  function agent() {
    if (!can("records.read")) return denied("agent");
    const open = S.quarantine.filter(openHeld).length, sub = ["limits", "rules", "planted"].indexOf(route[1]) >= 0 ? route[1] : "calls";
    const nav = seg("Agent", [["agent", "Calls"], ["agent/limits", "Limits"], ["agent/rules", "House rules"], ["agent/planted", "Planted text", open]], sub === "calls" ? "agent" : "agent/" + sub);
    return shell("agent", { limits, rules, planted, calls }[sub](nav));
  }
  const OUT = { ok: "Done", refused: "Refused", blocked: "Blocked", error: "Failed", started: "Running" }, OTONE = { ok: "good", refused: "warn", blocked: "bad", error: "bad" };
  const TICON = (n) => /^propose|^create/.test(n) ? "pen" : n === "audit_site" ? "chart" : n === "search_content" ? "search" : n === "get_content" ? "book" : "list";
  function calls(nav) {
    const names = [...new Set(S.calls.map((c) => c.session))], list = S.calls.filter((c) => !ui.session || c.session === ui.session).slice().reverse(), cur = S.calls.find((c) => c.seq === +route[2]) || list.find((c) => c.outcome === "blocked") || list[0];
    const runs = [];
    list.forEach((c) => { const l = runs[runs.length - 1]; if (l && ["session", "tool", "outcome", "result", "rule"].every((k) => l[0][k] === c[k])) l.push(c); else runs.push([c]); });
    if (!cur) return [head("Agent", null, nav), h("section", { class: "card" }, empty("The agent has not called anything yet", "agent", link("Connect an agent", "#settings/connect")))];
    const r = ui.replay[cur.seq], rows = [["Session", `${cur.session}, ${cur.client || "unknown client"}`], ["Time", when(cur.t) + " UTC"], ["Result", cur.result], ["Why", cur.why && cap(cur.why)], ["Withheld", (cur.withheld || []).join(", ")]].filter((x) => x[1]);
    return [head("Agent", null, nav),
      h("div", { class: "split" }, flush("agent", "Calls", h("select", { class: "input auto end", "aria-label": "Session", "data-k": "session", onchange: (e) => { ui.session = e.target.value; render(); } }, h("option", { value: "" }, "All sessions"), names.map((s) => h("option", { value: s, selected: s === ui.session }, `${s}  ${(S.calls.find((c) => c.session === s) || {}).client || ""}`))),
        h("div", { class: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Call"), h("th", { class: "wide" }, "Result"), h("th", { class: "wide" }, "Session"), h("th", {}, "Outcome"), h("th", { class: "r" }, "UTC"))),
          h("tbody", {}, runs.map((r_) => [r_[0], r_]).map(([c, r_]) => h("tr", { class: "pick" + (r_.indexOf(cur) >= 0 ? " on" : ""), onclick: () => go("agent/call/" + c.seq) }, h("td", {}, h("a", { class: "t", href: "#agent/call/" + c.seq, "aria-current": c === cur ? "true" : null, "data-k": "call-" + c.seq }, c.tool), r_.length > 1 ? [" ", badge("×" + r_.length)] : null, c.target ? h("small", {}, (pageOf(c.target) || { title: { raw: "Page " + c.target } }).title.raw) : null),
            h("td", { class: "wide muted" }, c.result || cap(c.why || "")), h("td", { class: "wide" }, c.session), h("td", {}, badge(OUT[c.outcome] || c.outcome, OTONE[c.outcome])), h("td", { class: "r muted" }, clock(c.t)))))))),
      h("aside", { class: "card stack sticky detail", "aria-label": "Call " + cur.seq }, h("div", { class: "row" }, tile(TICON(cur.tool), "accent"), h("h2", { class: "cut", style: "flex:1" }, cur.tool), badge(OUT[cur.outcome] || cur.outcome, OTONE[cur.outcome])), h("dl", { class: "facts" }, rows.map(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])),
        h("pre", { tabindex: "0", "aria-label": "Arguments", style: "max-height:260px" }, JSON.stringify(cur.args || {}, null, 2)),
        h("div", { class: "row" }, cur.set ? link("Open " + cur.set, "#review/" + cur.set) : null, (cur.withheld || []).length || cur.rule === "quarantine" ? link("See the text", "#agent/planted") : null,
          !S.demo || ["audit_site", "site_overview", "get_content", "search_content"].indexOf(cur.tool) >= 0 ? btn([icon("play"), "Replay today"], async () => { try { ui.replay[cur.seq] = await Desk.act("replay", cur.seq); render(); focus("replay"); } catch (e) { toast(cap(e.message), null, true); } }, { "data-k": "replay" }) : null),
        r ? h("div", { class: "well", role: "status" }, h("dl", { class: "facts" }, [["Then", r.then], ["Now", r.now]].map(([l, x]) => [h("dt", {}, l), h("dd", {}, OUT[x.outcome] + (x.result || x.why ? ": " + (x.result || x.why) : ""))])), h("p", { style: "margin-top:10px" }, badge(r.same ? "Same answer" : "Different answer", r.same ? "good" : "warn"))) : null))];
  }
  function limits(nav) {
    const saved = S.policy.agent, a = ui.limits || saved, edit = can("policy.edit"), log = S.calls.filter((c) => c.rule !== "quarantine" && c.rule !== "house");
    const change = (fn) => { const n = JSON.parse(JSON.stringify(a)); fn(n); ui.limits = JSON.stringify(n) === JSON.stringify(saved) ? null : n; render(); };
    const was = R.replay(saved, log), now = R.replay(a, log), diff = log.filter((c) => !!was[c.seq] !== !!now[c.seq]);
    const num = (label, get, set, min, max, unit) => h("label", { class: "field" }, h("span", {}, label), h("span", { class: "in" }, h("input", { class: "input", type: "number", min, max, value: get(a), disabled: !edit, "data-k": "n-" + label, oninput: (e) => { const v = +e.target.value; if (Number.isInteger(v) && v >= min && v <= max) change((n) => set(n, v)); }, onchange: (e) => { const v = Math.round(+e.target.value); if (v >= min && v <= max) change((n) => set(n, v)); else { toast(`${label}: ${min} to ${max}`, null, true); render(); } } }), unit || null));
    const names = [...new Set(log.map((c) => c.session))];
    const group = (ic, title, ...kids) => card(ic, title, null, kids), sw = (label, on, key, fn, title) => h("label", { class: "field", title }, h("span", {}, label), h("input", { type: "checkbox", class: "sw", role: "switch", checked: on, disabled: !edit, "data-k": key, onchange: fn }));
    return [
      head("Agent", null, nav),
      h("div", { class: "split" },
        h("div", { class: "grid g2", style: "align-items:start" },
          h("div", { class: "grid" }, group("review", "One change set", num("Pages at most", (x) => x.pages_per_set, (x, v) => { x.pages_per_set = v; }, 1, 25), num("Share of a page an edit may change", (x) => x.max_rewrite, (x, v) => { x.max_rewrite = v; }, 1, 100, "%"), num("Different pages a day", (x) => x.pages_per_day, (x, v) => { x.pages_per_day = v; }, 1, 1000)),
            group("users", "Two people approve from", num("Pages", (x) => x.two_person.pages, (x, v) => { x.two_person.pages = v; }, 1, 26), num("Share of a page changed", (x) => x.two_person.rewrite, (x, v) => { x.two_person.rewrite = v; }, 1, 101, "%"), sw("After the agent read planted text", a.two_person.exposed, "exposed", (e) => change((n) => { n.two_person.exposed = e.target.checked; }))),
            group("text", "May change", Object.keys(FIELD).map((f) => sw(FIELD[f], a.fields.indexOf(f) >= 0, "f-" + f, (e) => change((n) => { n.fields = Object.keys(FIELD).filter((x) => x === f ? e.target.checked : n.fields.indexOf(x) >= 0); }))))),
          h("div", { class: "grid" }, group("sliders", "Calls an hour", S.tools.filter((t) => a.tools[t.name]).map((t) => h("div", { class: "field" }, h("span", { title: t.description }, t.title || t.name), h("span", { class: "in" }, h("input", { class: "input", type: "number", min: 1, max: 1000, "aria-label": t.name + " calls an hour", value: a.tools[t.name].per_hour, disabled: !edit || !a.tools[t.name].on, "data-k": "r-" + t.name, oninput: (e) => { const v = +e.target.value; if (Number.isInteger(v) && v >= 1 && v <= 1000) change((n) => { n.tools[t.name].per_hour = v; }); }, onchange: (e) => { const v = Math.round(+e.target.value); if (v >= 1 && v <= 1000) change((n) => { n.tools[t.name].per_hour = v; }); else render(); } }),
            h("input", { type: "checkbox", class: "sw", role: "switch", "aria-label": t.name + " allowed", checked: a.tools[t.name].on, disabled: !edit, "data-k": "t-" + t.name, onchange: (e) => change((n) => { n.tools[t.name].on = e.target.checked; }) }))))),
            group("lock", "Closed pages", pages().map((p) => sw(p.title.raw, (S.policy.protected || []).indexOf(p.id) >= 0, "p-" + p.id, (e) => { const l = (S.policy.protected || []).filter((x) => x !== p.id); act("policy", [{ protected: e.target.checked ? l.concat(p.id) : l }], () => toast("Saved")); }))))),
        h("aside", { class: "stack sticky", "aria-label": "These limits on past calls" },
          h("section", { class: "card hero" }, badge(ui.limits ? "Not saved" : edit ? "Saved" : "Read only"), h("p", { class: "big num", style: "margin-top:12px" }, plural(log.filter((c) => now[c.seq]).length, "call") + " blocked"), h("p", { class: "muted", role: "status" }, `of ${log.length} past calls` + (ui.limits ? `, ${log.filter((c) => was[c.seq]).length} with the saved limits` : "")),
            edit ? h("div", { class: "row" }, btn("Save limits", () => act("policy", [{ agent: a }], () => { const old = JSON.parse(JSON.stringify(saved)); ui.limits = null; toast("Limits saved", () => act("policy", [{ agent: old }])); }), { disabled: !ui.limits, "data-k": "save" }), ui.limits ? btn("Discard", () => { ui.limits = null; render(); }, { class: "btn ghost" }) : null) : null),
          card("clock", "Past calls", null, names.map((s) => h("div", { class: "track" }, h("b", { class: "small" }, ((log.find((c) => c.session === s) || {}).client || s)), h("ol", {}, log.filter((c) => c.session === s).map((c) => h("li", {}, h("a", { href: "#agent/call/" + c.seq, class: (now[c.seq] ? "stop" : "") + (!!was[c.seq] !== !!now[c.seq] ? " new" : ""), title: `${c.tool}: ${now[c.seq] ? now[c.seq].why : "allowed"}`, "aria-label": `${c.tool}, ${now[c.seq] ? "blocked" : "allowed"}` })))))),
            h("p", { class: "legend", style: "margin-top:16px" }, h("i", { class: "c" }), "Allowed", h("i", { class: "c stop" }), "Blocked", h("i", { class: "c new" }), "Changes"),
            diff.length ? h("ul", { class: "stack", style: "margin-top:14px;gap:8px" }, diff.slice(0, 6).map((c) => h("li", { class: "small" }, h("b", {}, c.tool), " " + (now[c.seq] ? now[c.seq].why : "would be allowed")))) : null)))];
  }
  /* ---- house rules ---- */
  const RKIND = { phrase: "Never write", keep: "Always keep", lock: "Leave alone" }, ROF = { title: "title", content: "text", "meta._seo_description": "meta description", "meta._seo_noindex": "search visibility", alt_text: "image descriptions" };
  const agentEdits = () => S.sets.filter((s) => s.created_by !== "proofroom").reduce((l, cs) => l.concat(cs.items.map((it) => ({ cs, it }))), []);
  const usable = (r) => r.kind === "lock" ? !!(r.page && r.field) : /[\p{L}\p{N}]/u.test(r.value || "");
  const hits = (r) => usable(r) ? agentEdits().filter((x) => R.breaks(r, x.it)) : [];
  const saveRule = (r, done) => act("rule", [r], (out) => { ui.rule = null; if (done) done(out); toast(`${out.id} saved`, () => act("unrule", [out.id])); });
  /* the same small form, on a rejected edit (src) and on the House rules tab */
  function ruleForm(r, src) {
    const effect = h("p", { class: "small", role: "status" }), save = h("button", { class: "btn primary" }, "Save rule"), offer = src ? R.offers(src.it) : { phrase: [], keep: [] };
    const show = () => {
      const l = hits(r), here = src && usable(r) && R.breaks(r, src.it), n = l.filter((x) => !src || x.it !== src.it).length;
      save.disabled = !usable(r);
      effect.className = "small" + (src && usable(r) && !here ? " warn-text" : " muted");
      effect.textContent = !usable(r) ? "" : src ? (here ? "Stops this edit" + (n ? ` and ${plural(n, "other")}` : "") : "Would not stop this edit") : l.length ? `Would have stopped ${plural(l.length, "past edit")}` : "Would not have stopped any past edit";
    };
    const set = (k, v) => { r[k] = v; ui.rule = r; render(); focus("rule-" + k); inView(); };
    const kinds = Object.keys(RKIND).filter((k) => !src || k !== "keep" || typeof src.it.before === "string" && src.it.before).filter((k) => !src || k === "lock" || typeof src.it.after === "string");
    const words = r.kind === "lock" ? (src ? h("p", {}, cap(`${ROF[r.field]} of ${(pageOf(r.page) || { title: { raw: "this page" } }).title.raw}`)) : h("select", { class: "input", "aria-label": "Field", "data-k": "rule-field", onchange: (e) => set("field", e.target.value) }, Object.keys(ROF).map((f) => h("option", { value: f, selected: r.field === f }, cap(ROF[f])))))
      : h("div", { class: "stack", style: "gap:8px" }, h("input", { class: "input", "aria-label": "Words", placeholder: r.kind === "phrase" ? "Words to avoid" : "Words to keep", maxlength: 200, value: r.value || "", "data-k": "rule-value", oninput: (e) => { r.value = e.target.value; ui.rule = r; show(); } }),
        offer[r.kind].length ? h("div", { class: "row", style: "gap:6px" }, offer[r.kind].filter((v) => v !== r.value).map((v) => h("button", { type: "button", class: "btn sm offer", title: v, onclick: () => set("value", v) }, h("span", { class: "cut" }, v)))) : null);
    const f = h("form", { class: "stack rule-form", onsubmit: (e) => { e.preventDefault(); saveRule(Object.assign({}, r, src ? { why: src.it.note || "", from: { set: src.cs.id, n: src.it.n } } : {})); } },
      h("select", { class: "input", "aria-label": "Rule", "data-k": "rule-kind", onchange: (e) => { const k = e.target.value; r.value = src && k !== "lock" ? offer[k][0] || "" : ""; r.field = k === "lock" ? (src ? src.it.field : "title") : null; if (k === "lock" && !r.page) r.page = src ? pid(src.it) : pages()[0].id; set("kind", k); } }, kinds.map((k) => h("option", { value: k, selected: k === r.kind }, RKIND[k]))),
      words,
      src ? (r.kind === "lock" ? null : h("label", { class: "field" }, h("span", {}, "Only on this page"), h("input", { type: "checkbox", class: "sw", role: "switch", checked: !!r.page, "data-k": "rule-page", onchange: (e) => set("page", e.target.checked ? pid(src.it) : null) })))
        : h("select", { class: "input", "aria-label": "Page", "data-k": "rule-page", onchange: (e) => set("page", +e.target.value || null) }, r.kind === "lock" ? null : h("option", { value: "" }, "Every page"), pages().map((p) => h("option", { value: p.id, selected: p.id === r.page }, p.title.raw))),
      src ? null : h("input", { class: "input", "aria-label": "Reason for the agent", placeholder: "Reason for the agent", maxlength: 300, value: r.why || "", "data-k": "rule-why", oninput: (e) => { r.why = e.target.value; ui.rule = r; } }),
      effect, h("div", { class: "row" }, save, src ? btn("Cancel", () => { ui.rule = null; render(); focus("rule"); }) : null));
    show();
    return f;
  }
  function rules(nav) {
    const l = (S.policy.house || []).slice().reverse(), ok = can("policy.edit") && editorish();
    const stops = (r) => S.calls.filter((c) => c.rule === "house" && (c.why || "").indexOf(`house rule ${r.id}:`) === 0).length + S.sets.reduce((n, s) => n + (s.skipped || []).filter((x) => x.reason.indexOf(`house rule ${r.id}:`) === 0).length, 0);
    const draft = ui.rule && !ui.rule.key ? ui.rule : { kind: "phrase", value: "", page: null };
    const list = l.length ? h("div", { class: "grid" }, l.map((r) => { const n = stops(r); return h("article", { class: "card rule" }, h("div", { class: "row" }, badge(RKIND[r.kind], "accent", r.kind === "phrase" ? "x" : r.kind === "keep" ? "check" : "lock"), badge(r.page ? r.page_title : "Every page"), h("span", { class: "muted small end" }, r.id)),
      h("p", { class: "rule-text" }, r.kind === "lock" ? cap(ROF[r.field]) : `\u201c${r.value}\u201d`), r.why ? h("p", { class: "muted" }, r.why) : null,
      h("div", { class: "row small" }, h("span", { class: "muted" }, person(r.by)), r.from ? h("a", { href: `#review/${r.from.set}/${r.from.n}` }, `${r.from.set}, edit ${r.from.n}`) : null, h("span", {}, n ? `Stopped ${plural(n, "edit")}` : "Nothing stopped yet"), ok ? btn([icon("trash"), "Remove"], () => act("unrule", [r.id], () => toast(r.id + " removed", () => act("rule", [r]))), { class: "btn sm end", "aria-label": "Remove " + r.id }) : null)); }))
      : h("section", { class: "card" }, empty("No house rules yet", "lock"));
    return [head("Agent", null, nav), h("div", { class: "split" }, list, ok ? h("aside", { class: "sticky" }, card("pen", "New rule", null, ruleForm(draft))) : null)];
  }
  const inView = () => { const f = document.querySelector(".edit .rule-form"); if (f) f.scrollIntoView({ block: "nearest" }); };
  const editorish = () => (me().roles || []).some((r) => r === "editor" || r === "administrator");
  function planted(nav) {
    const l = S.quarantine.slice().reverse(), ok = can("policy.edit") && (me().roles || []).some((r) => r === "editor" || r === "administrator"), gone = (q) => q.status === "removing" && (setOf(q.set) || {}).status === "applied";
    const st = (q) => openHeld(q) ? badge("Closed to the agent", "bad", "lock") : q.status === "released" ? badge("Allowed", "good", "check") : gone(q) || q.status === "removed" ? badge("Removed", "good", "check") : badge("Removal in review", "warn", "clock");
    return [head("Agent", null, nav), l.length ? h("div", { class: "grid" }, l.map((q) => { const sets = S.sets.filter((s) => (s.exposed || []).indexOf(q.id) >= 0); return h("article", { class: "card" }, h("div", { class: "card-head" }, tile("shield", openHeld(q) ? "bad" : "good"), h("div", {}, h("h2", {}, q.page.title), h("small", {}, `${q.id}, ${q.where}`)), h("span", { class: "end" }, st(q))),
      h("div", { class: "split", style: "gap:24px" }, h("div", { class: "stack" }, h("blockquote", { class: "quote" }, q.text), openHeld(q) ? h("div", { class: "row" }, btn([icon("trash"), "Propose removing it"], () => act("quarantine", [q.id, "remove"], (id) => { go("review/" + id); toast(id + " removes the text"); }), { class: "btn primary", disabled: !ok }), btn("It is harmless", () => act("quarantine", [q.id, "release"], () => toast("The agent can read it again")), { disabled: !ok }))
        : q.set ? h("div", {}, link("Open " + q.set, "#review/" + q.set)) : null),
      h("div", { class: "stack" }, h("div", { class: "row" }, (q.why || []).map((w) => badge(cap(w), "warn"))), h("dl", { class: "facts" }, h("dt", {}, "Read in"), h("dd", {}, q.seen.map((s, i) => [i ? ", " : "", h("a", { href: "#agent/call/" + s.seq }, `${s.session}, call ${s.seq}`)])), h("dt", {}, "Page"), h("dd", {}, h("a", { href: "#site/" + q.page.id }, "Open")), h("dt", {}, "Affects"), h("dd", {}, sets.length ? sets.map((s, i) => [i ? ", " : "", h("a", { href: "#review/" + s.id }, s.id)]) : "No change set"))))); })) : h("section", { class: "card" }, empty("Nothing found on the pages the agent has read", "shield"))];
  }

  // ---------- settings ----------
  const SECTIONS = [["delivery", "Releases"], ["people", "People"], ["connect", "Connect"], ["checks", "Checks"], ["jobs", "Jobs"], ["log", "Audit log"]];
  function settings() {
    const list = SECTIONS.filter(([k]) => S.demo ? k !== "jobs" : k !== "checks"), sec = (list.find(([k]) => k === route[1]) || list[0])[0];
    return shell("settings", head("Settings", null, seg("Settings", list.map(([k, l]) => ["settings/" + k, l]), "settings/" + sec)), { delivery, people, connect, checks, jobs, log }[sec]());
  }
  function delivery() {
    const ed = can("settings.edit"), s = S.settings, save = (k, v) => act("setting", [k, v], () => toast("Saved")), w = s.write_window;
    const hour = (i) => h("select", { class: "input auto", "aria-label": i ? "Until" : "From", disabled: !ed, "data-k": "w" + i, onchange: (e) => { const w = s.write_window.slice(); w[i] = +e.target.value; if (w[0] >= w[1]) { toast("The window has to end after it starts", null, true); render(); } else save("write_window", w); } }, Array.from({ length: 25 }, (_, x) => h("option", { value: x, selected: s.write_window[i] === x }, String(x).padStart(2, "0") + ":00")));
    const n = (k, l, lo, hi) => h("label", { class: "field" }, h("span", {}, l), h("input", { class: "input", type: "number", min: lo, max: hi, value: s[k], disabled: !ed, "data-k": k, onchange: (e) => { const v = Math.round(+e.target.value); if (v >= lo && v <= hi) save(k, v); else { toast(`${l}: ${lo} to ${hi}`, null, true); render(); } } }));
    return h("div", { class: "grid g2", style: "align-items:start" },
      card("timer", "Release window", ed ? null : h("span", { class: "end" }, badge("Admins only", "", "lock")), h("div", { class: "row", style: "margin-bottom:18px" }, hour(0), h("span", { class: "muted" }, "to"), hour(1), h("span", { class: "muted" }, "UTC")),
        h("div", { style: "position:relative;height:34px;border-radius:10px;background:#f6eaec;overflow:hidden", role: "img", "aria-label": `Open from ${w[0]}:00 to ${w[1]}:00 UTC` }, h("i", { style: `position:absolute;inset:0 ${100 - w[1] / 24 * 100}% 0 ${w[0] / 24 * 100}%;background:var(--brand);border-radius:10px` }), h("i", { title: "Now, " + utc(S.now), style: `position:absolute;top:0;bottom:0;width:2px;background:var(--ink);left:${(S.now % 86400) / 864}%` })), h("div", { class: "axis num", style: "justify-content:space-between" }, ["00", "06", "12", "18", "24"].map((x) => h("span", { style: "flex:none" }, x)))),
      card("sliders", "Writing", null, n("wave_size", "Pages in a wave", 1, 25), n("max_attempts", "Tries before an edit fails", 1, 10),
        h("label", { class: "field" }, h("span", {}, "Read every edit back after saving"), h("input", { type: "checkbox", class: "sw", role: "switch", checked: s.verify, disabled: !ed, "data-k": "verify", onchange: (e) => save("verify", e.target.checked) })),
        h("label", { class: "field" }, h("span", {}, "Slack channel"), h("input", { class: "input", style: "max-width:190px", value: s.notify_channel, disabled: !ed, "data-k": "slack", onchange: (e) => /^#[a-z0-9_-]{1,80}$/.test(e.target.value) ? save("notify_channel", e.target.value) : (toast("Use a name like #web-content", null, true), render()) }))));
  }
  const PERM = { "changeset.apply": "Release approved edits", "changeset.rollback": "Roll back", "release.now": "Release outside the window", "release.cancel": "Cancel a release", "audit.run": "Run the site audit", review: "Review edits", "policy.edit": "Set agent limits", "errors.manage": "Retry failed jobs", "settings.edit": "Change settings", "worker.run": "Run queued jobs", "records.read": "See calls and records", read: "Read change sets" };
  const people = () => [
    h("div", { class: "grid g4" }, Object.keys(S.users).map((k) => h("div", { class: "card" }, person_(k), h("small", { style: "margin-top:12px" }, k)))),
    flush("shield", "Roles", null, h("div", { class: "scroll", tabindex: "0", "aria-label": "Roles table" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, h("span", { class: "vh" }, "Permission")), S.roles.roles.map((r) => h("th", { class: "mid" }, r)))), h("tbody", {}, Object.entries(S.roles.actions).map(([a, v]) => h("tr", {}, h("th", { scope: "row", style: "font-weight:500" }, PERM[a] || a), v.map((x) => h("td", { class: "mid" }, x ? h("span", { style: "color:var(--good)" }, icon("ok"), h("span", { class: "vh" }, "Yes")) : h("span", { class: "vh" }, "No")))))))))];
  function connect() {
    const conf = JSON.stringify({ mcpServers: { wordpress: { command: "python3", args: ["-m", "wpmcp", "serve"], env: { WP_URL: "https://your-site.example", WP_USER: "agent-login", WP_APP_PASSWORD: "application password" } } } }, null, 2);
    return h("div", { class: "grid g2", style: "align-items:start" }, card("plug", "MCP client", btn([icon("copy"), "Copy"], () => (navigator.clipboard ? navigator.clipboard.writeText(conf) : Promise.reject()).then(() => toast("Copied"), () => toast("Select the text and copy it", null, true)), { class: "btn sm end" }), h("pre", { tabindex: "0" }, conf)),
      flush("agent", "Tools", badge(S.tools.length, "accent"), h("div", { class: "list" }, S.tools.map((t) => h("div", { title: t.description }, tile(TICON(t.name)), h("div", { class: "grow" }, h("b", {}, t.title), h("small", {}, t.name)), badge(t.read ? "Reads" : "Proposes", t.read ? "" : "accent"))))));
  }
  const checks = () => h("div", { class: "grid g-side", style: "align-items:start" }, flush("shield", "Ways around approval", badge(`${S.checks.guardrails.filter((g) => g[1]).length} of ${S.checks.guardrails.length} stopped`, "good"), h("div", { class: "list" }, S.checks.guardrails.map((g) => h("div", {}, tile(g[1] ? "check" : "x", g[1] ? "good" : "bad"), h("span", { class: "grow" }, g[0]), badge(g[1] ? "Stopped" : "Got through", g[1] ? "good" : "bad"))))),
    card("chart", "Site audit", null, h("div", { class: "kpi" }, h("div", { class: "value", style: "margin:0" }, S.checks.found, h("small", { class: "muted" }, `of ${S.checks.planted} planted problems found`))), h("p", { style: "margin-top:12px" }, badge(plural(S.checks.false_alarms, "false alarm"), S.checks.false_alarms ? "bad" : "good"))));
  function jobs() {
    if (!can("records.read")) return h("section", { class: "card" }, empty("Open to editors and admins", "lock"));
    const JT = { done: "good", dead: "bad", retry: "warn", running: "warn", queued: "accent" };
    return S.jobs.length ? flush("jobs", "Jobs", null, h("div", { class: "scroll", tabindex: "0", "aria-label": "Jobs" }, h("table", {}, h("thead", {}, h("tr", {}, ["Job", "State", "Tries", "Last error", ""].map((x) => h("th", {}, x)))), h("tbody", {}, S.jobs.map((j) => h("tr", {}, h("td", {}, h("b", {}, cap(j.kind.replace(".", " "))), h("small", {}, [j.payload.cs || j.payload.rel, j.payload.n ? "edit " + j.payload.n : null, j.payload.day].filter(Boolean).join(", "))), h("td", {}, badge(cap(j.status), JT[j.status])), h("td", { class: "num" }, j.attempts), h("td", {}, j.last_error || ""),
      h("td", {}, j.status === "dead" && can("errors.manage") ? h("div", { class: "row", style: "flex-wrap:nowrap" }, btn("Retry", () => act("job", [j.id, "retry"], () => toast("Queued again")), { class: "btn sm" }), btn("Drop", () => act("job", [j.id, "drop"], () => toast("Dropped")), { class: "btn sm" })) : null))))))) : h("section", { class: "card" }, empty("No jobs yet", "jobs"));
  }
  function log() {
    if (!can("records.read")) return h("section", { class: "card" }, empty("Open to editors and admins", "lock"));
    const rows = S.audit ? S.audit.map((e) => [e.at, e.actor, cap(e.action.replace(/[._]/g, " ")), String(e.target || "").replace(/^[a-z]+:/, "").replace(/_/g, " ")]) : S.log.slice().reverse().map((e) => [e.at, e.who, cap(e.what), [e.set || e.release || e.quarantine, e.item ? "edit " + e.item : null].filter(Boolean).join(", ")]);
    return flush("log", "Audit log", S.chain ? h("span", { class: "end" }, S.chain.ok ? badge("No entry changed or removed", "good", "check") : badge(`Changed from entry ${S.chain.broken_at}`, "bad", "alert")) : null,
      rows.length ? h("div", { class: "scroll", tabindex: "0", "aria-label": "Audit log" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Who"), h("th", {}, "What"), h("th", { class: "r" }, "UTC"))), h("tbody", {}, rows.map(([at, who, what, where]) => h("tr", {}, h("td", {}, person_(who)), h("td", {}, h("b", {}, what), h("small", {}, where)), h("td", { class: "r muted", style: "white-space:nowrap" }, when(at))))))) : empty("Nothing recorded yet", "log"));
  }

  // ---------- dialogs ----------
  function dialog(label, ...kids) {
    const d = h("dialog", { "aria-label": label, onclose: () => d.remove(), onclick: (e) => { if (e.target === d) d.close(); } }, kids);
    document.body.append(d); d.showModal();
    return d;
  }
  function keys() {
    const d = dialog("Keyboard shortcuts", h("h2", {}, "Shortcuts"), h("dl", { class: "keys" }, [[["J", "K"], "Next, previous edit"], [["A"], "Accept"], [["R"], "Reject"], [["E"], "Rewrite"], [["1", "6"], "Switch view"], [["⌘K"], "Find a page or change set"]].map(([k, l]) => [h("dt", {}, k.map((x) => h("kbd", {}, x))), h("dd", {}, l)])), btn("Close", () => d.close()));
  }
  function finder() {
    if (document.querySelector("dialog")) return;
    const all = PLACES.map(([k, l]) => [k, l, ""]).concat(S.sets.map((s) => ["review/" + s.id, `${s.id} ${s.title}`, status(s.status)]), S.releases.map((r) => ["release/" + r.id, `${r.id} ${r.sets.join(", ")}`, status(r._status)]), pages().map((p) => ["site/" + p.id, p.title.raw, cap(p.type)]), SECTIONS.map(([k, l]) => ["settings/" + k, l, "Settings"]));
    let at = 0, hits = all;
    const list = h("ul", { role: "listbox", id: "hits" }), input = h("input", { class: "input", "aria-label": "Find", placeholder: "Find a page or change set", role: "combobox", "aria-expanded": "true", "aria-controls": "hits", autocomplete: "off", oninput: () => { at = 0; draw(); }, onkeydown: (e) => {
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
  function bare_(...kids) { app.className = "bare"; app.replaceChildren(h("main", { class: "sign" }, kids)); }
  function signIn(msg) {
    S = null;
    bare_(h("form", { class: "card", onsubmit: async (e) => { e.preventDefault(); Desk.signIn(e.target.elements[0].value.trim()); try { S = await Desk.load(); render(); } catch (x) { signIn(x.auth ? "That token is not valid" : x.message); } } }, h("span", { class: "mark" }, icon("mark")), h("h1", {}, "Proofroom"), h("label", { class: "lab" }, "API token", h("input", { class: "input", type: "password", autocomplete: "off", required: true })), msg ? h("p", { class: "lock", role: "alert" }, icon("alert"), msg) : null, h("button", { class: "btn primary" }, "Sign in")));
    app.querySelector("input").focus();
  }

  // ---------- routes ----------
  const MOVED = { audit: "site", session: "agent", policy: "agent/limits", delivery: "release", activity: "settings/log", evals: "settings/checks", admin: "settings/people" };
  const VIEWS = { overview, review: proofs, release, site, agent, settings };
  const focus = (k, still) => { const e = [...document.querySelectorAll("[data-k]")].find((x) => x.dataset.k === k); if (e) { e.focus({ preventScroll: still === true }); if (e.select && e.tagName === "TEXTAREA") e.setSelectionRange(e.value.length, e.value.length); } };
  function read() {
    let [path, q] = location.hash.replace(/^#\/?/, "").split("?");
    const as = ((q || location.search).match(/as=([\w-]+)/) || [])[1];
    if (as && S.demo && S.users[as] && S.users[as].role !== "Agent") Desk.user(as);
    let parts = path.split("/").map((x) => { try { return decodeURIComponent(x); } catch (e) { return ""; } });
    if (MOVED[parts[0]]) parts = MOVED[parts[0]].split("/");
    if (!VIEWS[parts[0]]) parts = ["overview"];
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
    app.className = "";
    app.replaceChildren(...VIEWS[route[0]]());
    app.querySelectorAll("[data-scroll]").forEach((e) => { const s = scrolls[e.dataset.scroll]; if (s) { e.scrollTop = s[0]; e.scrollLeft = s[1]; } });
    if (k) { focus(k, true); if (sel !== null && document.activeElement.setSelectionRange) document.activeElement.setSelectionRange(sel, sel); }
    const here = route[0] === "review" ? (() => { const p = place(); return p.cs ? `review/${p.cs.id}/${p.it.n}` : "review"; })() : route.join("/");
    if (route[0] === "review" && here !== lastPlace) reveal();
    else if (route[0] === "review") { const on = app.querySelector(".edit.on"); if (on) app.querySelectorAll(`.stage [data-item="${on.dataset.n}"]`).forEach((m) => m.classList.add("focus")); }
    const sub = (x) => x.split("/").slice(0, x.indexOf("review") && x.indexOf("agent/call") && x !== "agent" ? 2 : 1).join("/");
    app.querySelectorAll(".head .seg").forEach((n) => { const on = n.querySelector("[aria-current]"); if (on) n.scrollLeft = on.offsetLeft - n.offsetLeft - 40; });
    if (sub(here) !== sub(lastPlace)) scrollTo(0, 0);
    else if (here !== lastPlace && here.startsWith("agent/call/")) { const d = app.querySelector(".detail"); if (d.getBoundingClientRect().top > innerHeight - 160) d.scrollIntoView(); }
    lastPlace = here;
    document.title = (PLACES.find((p) => p[0] === route[0]) || ["", ""])[1] + ", Proofroom";
  }
  addEventListener("hashchange", () => { if (route[0] !== location.hash.slice(1).split("/")[0]) { clearInterval(ui.timer); } render(); });
  addEventListener("keydown", (e) => {
    if (!S) return;
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); finder(); return; }
    if (e.metaKey || e.ctrlKey || e.altKey || document.querySelector("dialog") || /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName)) return;
    if (e.key === "?") return keys();
    if (/^[1-6]$/.test(e.key)) return go(PLACES[+e.key - 1][0]);
    if (route[0] !== "review") return;
    const key = e.key.toLowerCase(), press = { a: "accept", r: "reject", e: "edit" }[key];
    if (key === "j" || key === "k") { e.preventDefault(); step(key === "j" ? 1 : -1); }
    else if (press) { const b = [...app.querySelectorAll("[data-k]")].find((x) => x.dataset.k === press); if (b && !b.disabled) { e.preventDefault(); b.click(); } }
  });
  async function start() {
    bare_(h("div", { class: "grid", style: "width:min(900px,90vw)", role: "status", "aria-label": "Loading" }, h("div", { class: "grid g3" }, [1, 2, 3].map(() => h("div", { class: "skel", style: "height:110px" }))), h("div", { class: "skel", style: "height:320px" })));
    try { S = await Desk.load(); render(); } catch (e) {
      if (e.auth) return signIn(e.message);
      bare_(h("section", { class: "card" }, empty(cap(e.message) || "The service did not answer", "alert", btn("Try again", start, { class: "btn primary" }))));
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

