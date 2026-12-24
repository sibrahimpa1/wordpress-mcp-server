/* The rules of wpmcp/*.py, for the console: merging, the audit, site impact, release waves, the
   health gate, the agent policy and draft checks. tests/test_parity.py runs both on the same input. */
(function (root) {
  "use strict";

  // ---------- merge.py ----------
  const MAX_CELLS = 4000000;
  function blocks(html) {
    const parts = html.split(/(<\/(?:p|h[1-6]|figure|ul|ol|blockquote|table|pre)>)/i), out = [];
    for (let i = 0; i < parts.length; i += 2) { const b = parts[i] + (parts[i + 1] || ""); if (b) out.push(b); }
    return out;
  }
  const sentences = (b) => (b.match(/[^]*?[.!?]["”')]*(?:[ \n\t\r]+|(?=<)|$)|[^]+$/g) || []).filter(Boolean);
  const words = (html) => html.replace(/<[^>]*>/g, " ").match(/[^ \n\t\r<>]+/g) || [];
  function lcs(a, b) {
    let pre = 0, suf = 0;
    while (pre < a.length && pre < b.length && a[pre] === b[pre]) pre++;
    while (suf < a.length - pre && suf < b.length - pre && a[a.length - 1 - suf] === b[b.length - 1 - suf]) suf++;
    const n = a.length - pre - suf, m = b.length - pre - suf, pairs = [];
    for (let i = 0; i < pre; i++) pairs.push([i, i]);
    if (n && m && n * m <= MAX_CELLS) {
      const dp = Array.from({ length: n + 1 }, () => new Uint32Array(m + 1));
      for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) dp[i][j] = a[pre + i] === b[pre + j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
      let i = 0, j = 0;
      while (i < n && j < m) {
        if (a[pre + i] === b[pre + j]) { pairs.push([pre + i, pre + j]); i++; j++; }
        else if (dp[i][j + 1] >= dp[i + 1][j]) j++;
        else i++;
      }
    }
    for (let k = 0; k < suf; k++) pairs.push([a.length - suf + k, b.length - suf + k]);
    return pairs;
  }
  function rewrite(before, after) {
    const a = words(before), b = words(after), n = Math.max(a.length, b.length);
    return n ? Math.floor((200 * (n - lcs(a, b).length) + n) / (2 * n)) : 0;
  }
  function chunks(base, prop, live) {
    const p = new Map(lcs(base, prop)), q = new Map(lcs(base, live)), out = [];
    let i = 0, j = 0, k = 0;
    base.forEach((x, n) => {
      if (!p.has(n) || !q.has(n)) return;
      if (i !== n || j !== p.get(n) || k !== q.get(n)) out.push([false, base.slice(i, n), prop.slice(j, p.get(n)), live.slice(k, q.get(n))]);
      out.push([true, [x], [x], [x]]);
      i = n + 1; j = p.get(n) + 1; k = q.get(n) + 1;
    });
    if (i < base.length || j < prop.length || k < live.length) out.push([false, base.slice(i), prop.slice(j), live.slice(k)]);
    return out;
  }
  function classify(c) {
    const same = (x, y) => x.length === y.length && x.every((v, i) => v === y[i]), s = (x) => x.join("");
    const [stable, b, p, t] = c;
    if (stable || (same(p, b) && same(t, b))) return { k: "same", t: s(b) };
    if (same(t, b)) return { k: "proposed", b: s(b), t: s(p) };
    if (same(p, b)) return { k: "live", b: s(b), t: s(t) };
    if (same(p, t)) return { k: "agreed", b: s(b), t: s(p) };
    return { k: "conflict", b: s(b), proposed: s(p), live: s(t) };
  }
  function merge(base, proposed, live) {
    const out = [];
    const add = (g) => { const l = out[out.length - 1]; if (g.k === "same" && l && l.k === "same") l.t += g.t; else out.push(g); };
    chunks(blocks(base), blocks(proposed), blocks(live)).forEach((c) => {
      const g = classify(c);
      if (g.k !== "conflict" || c[1].length !== c[2].length || c[2].length !== c[3].length) return add(g);
      c[1].forEach((b, i) => chunks(sentences(b), sentences(c[2][i]), sentences(c[3][i])).forEach((x) => add(classify(x))));
    });
    out.filter((g) => g.k === "conflict").forEach((g, n) => { g.n = n; });
    return out;
  }
  const conflicts = (segs) => segs.filter((g) => g.k === "conflict");
  /* null while a conflict is still open */
  function resolve(segs, choices) {
    let out = "";
    for (const g of segs) {
      if (g.k !== "conflict") { out += g.t; continue; }
      const c = choices[g.n];
      if (c === "live" || c === "proposed") out += g[c];
      else if (c === "both") out += g.live + g.proposed;
      else if (c && typeof c.text === "string") out += c.text;
      else return null;
    }
    return out;
  }

  // ---------- audit.py ----------
  const CHECKS = {
    missing_alt: ["high", "fix"], broken_internal_link: ["high", "fix"], noindex_important: ["high", "fix"], missing_meta: ["medium", "fix"],
    duplicate_meta: ["medium", "fix"], h1_in_content: ["medium", "fix"], title_too_long: ["low", "fix"], outdated_year: ["medium", "person"],
    duplicate_title: ["medium", "person"], thin_content: ["low", "person"], orphan: ["low", "person"],
  };
  const ENT = { amp: "&", lt: "<", gt: ">", quot: '"', apos: "'", nbsp: "\u00a0" };
  const point = (n) => n > 0 && n <= 0x10ffff && (n < 0xd800 || n > 0xdfff) ? String.fromCodePoint(n) : "\ufffd";
  const unescape = (s) => s.replace(/&(#x[0-9a-f]+|#\d+|amp|lt|gt|quot|apos|nbsp);/gi, (m, e) => e[0] === "#" ? point(e[1].toLowerCase() === "x" ? parseInt(e.slice(2), 16) : +e.slice(1)) : ENT[e] || m);
  const textOf = (html) => unescape(html.replace(/<[^>]+>/g, " "));
  const wordCount = (html) => (textOf(html).match(/\S+/g) || []).length;
  const links = (html) => [...html.matchAll(/<a\s(?:[^>]*?\s)?href\s*=\s*(?:"([^"]+)"|'([^']+)')[^>]*>([^]*?)<\/a>/gi)].map((m) => [m[1] || m[2], m[3]]);
  const images = (html) => [...html.matchAll(/<img\s[^>]*class=["'][^"']*\bwp-image-(\d+)\b[^"']*["'][^>]*>/gi)].map((m) => +m[1]);
  const readable = (path) => path.replace(/(?:%[0-9a-f]{2})+/gi, (m) => { try { return decodeURIComponent(m); } catch (e) { return m; } });
  const pathOf = (i) => readable(i.link.replace(/^https?:\/\/[^/]+/, "")).replace(/\/?$/, "/");
  const hostOf = (link) => (link.match(/^https?:\/\/([^/?#]*)/i) || ["", ""])[1].toLowerCase();
  function localPath(href, host) {
    const m = href.trim().match(/^(?:([a-z][a-z0-9+.-]*):)?(?:\/\/([^/?#]*))?([^?#]*)/i);
    const scheme = (m[1] || "").toLowerCase(), path = readable(m[3]);
    if (["", "http", "https"].indexOf(scheme) < 0 || (m[2] && m[2].toLowerCase() !== host) || path[0] !== "/") return null;
    if (/^\/(wp-content\/|wp-admin|wp-json\/)/.test(path) || path.split("/").pop().indexOf(".") >= 0) return null;
    return path.slice(-1) === "/" ? path : path + "/";
  }
  /* Tags with attributes that differ between two versions, links aside: what the page preview does not show. */
  function markup(before, after) {
    const tags = (h) => (h.match(/<[a-z!][^>]*>/gi) || []).filter((t) => !/^<a\s/i.test(t) && /\s\S|^<!--/.test(t));
    const less = (x, y) => { const rest = y.slice(); return x.filter((t) => { const i = rest.indexOf(t); if (i >= 0) rest.splice(i, 1); return i < 0; }); };
    return { gone: less(tags(before), tags(after)), added: less(tags(after), tags(before)) };
  }
  /* House rules: wpmcp/house.py. */
  const LABEL = { title: "title", content: "text", "meta._seo_description": "meta description", "meta._seo_noindex": "search visibility", alt_text: "image descriptions" };
  const alnum = (c) => !!c && /[\p{L}\p{N}]/u.test(c);
  function plain(s) {
    const shown = [...s.matchAll(/\s(?:alt|title)\s*=\s*(?:"([^"]*)"|'([^']*)')/gi)].map((m) => " " + (m[1] || m[2] || "")).join(" ");
    return unescape(s.replace(/<\/?(?:a|abbr|b|code|em|font|i|mark|s|small|span|strong|sub|sup|u|wbr)(?:\s[^>]*)?\/?>|<!--[^]*?-->/gi, "").replace(/<[^>]+>/g, " ") + shown)
      .replace(/[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]/g, "").replace(/\u2019/g, "'").replace(/[ \t\n\r\f\v\u00a0\u2009\u202f]+/g, " ").replace(/^ | $/g, "").toLowerCase();
  }
  function count(text, value) {
    const first = [...value][0], last = [...value].pop();
    let n = 0;
    for (let i = value ? text.indexOf(value) : -1; i >= 0; i = text.indexOf(value, i + 1)) {
      const end = i + value.length;
      if (!(alnum(first) && alnum([...text.slice(Math.max(0, i - 2), i)].pop())) && !(alnum(last) && alnum([...text.slice(end, end + 2)][0]))) n++;
    }
    return n;
  }
  function breaks(rule, it) {
    if (rule.page != null && rule.page !== (it.target.on || it.target.id)) return false;
    if (rule.kind === "lock") return it.field === rule.field;
    if (typeof it.after !== "string" || typeof it.before !== "string") return false;
    const v = plain(rule.value), was = count(plain(it.before), v), now = count(plain(it.after), v);
    return rule.kind === "phrase" ? now > was : now < was;
  }
  const broken = (rules, it) => rules.find((r) => breaks(r, it)) || null;
  function say(r) {
    const where = r.page != null ? ` on "${r.page_title}"` : "";
    return `${r.id}: ` + (r.kind === "phrase" ? `never write "${r.value}"${where}` : r.kind === "keep" ? `keep "${r.value}"${where}` : `leave the ${LABEL[r.field]}${where} alone`) + (r.why ? ". " + r.why : "");
  }
  /* Words worth a rule when this edit is turned down: what it adds, and the figures and sentences it takes out. */
  function offers(it) {
    if (typeof it.after !== "string" || !it.before) return { phrase: [], keep: [] };
    const a = words(it.before), b = words(it.after), kept = new Set(lcs(a, b).map((p) => p[1])), runs = [[]];
    b.forEach((w, n) => { if (kept.has(n)) runs.push([]); else runs[runs.length - 1].push(w); });
    const trim = (s) => unescape(s).replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu, ""), after = plain(it.after);
    const lost = blocks(it.before).flatMap((x) => sentences(x)).map((s) => trim(s.replace(/<[^>]+>/g, " ").replace(/\s+/g, " "))).filter((s) => s && after.indexOf(plain(s)) < 0);
    const figures = lost.flatMap((s) => s.match(/\d[\d.,]*(?:\s?[%€$£]|\s\p{L}+)?/gu) || []).map(trim);
    const some = (kind, l) => [...new Set(l)].filter((s) => s.length > 2 && s.length <= 120 && breaks({ kind, value: s }, it)).slice(0, 3);
    return { phrase: some("phrase", runs.filter((r) => r.length && r.length <= 8).map((r) => trim(r.join(" ")))), keep: some("keep", figures.slice(0, 2).concat(lost)) };
  }
  const byId = (items) => new Map(items.map((i) => [i.id, i]));
  const byPath = (items) => new Map(items.map((i) => [pathOf(i), i]));
  function audit(posts, pages, media, redirects, year, open) {
    const items = posts.concat(pages), paths = byPath(items), pics = byId(media), out = [], inbound = new Map(items.map((i) => [i.id, 0]));
    const add = (check, i, extra) => out.push(Object.assign({ check, severity: CHECKS[check][0], fix: CHECKS[check][1], target: { type: i.type, id: i.id, title: i.title.raw } }, extra));
    items.forEach((i) => {
      const html = i.content.raw, title = i.title.raw, host = hostOf(i.link);
      images(html).forEach((id) => { const m = pics.get(id); if (m && !m.alt_text.trim()) add("missing_alt", i, { media_id: id }); });
      links(html).forEach(([href]) => {
        const p = localPath(href, host);
        if (!p) return;
        if (paths.has(p)) { if (paths.get(p).id !== i.id) inbound.set(paths.get(p).id, inbound.get(paths.get(p).id) + 1); }
        else if (p !== "/" && (open || []).indexOf(p) < 0) add("broken_internal_link", i, { href, redirect: (redirects || {})[p] || null });
      });
      const meta = (i.meta._seo_description || "").trim();
      if (i.type === "page" && i.menu_order === 0 && i.meta._seo_noindex) add("noindex_important", i);
      if (!meta) add("missing_meta", i);
      if (/<h1[\s>]/i.test(html)) add("h1_in_content", i);
      if ([...title].length > 60) add("title_too_long", i);
      const yr = (title.match(/\b20\d\d\b/g) || []).map(Number);
      if (yr.length && Math.max(...yr) < year) add("outdated_year", i);
      if (i.type === "post" && wordCount(html) < 300) add("thin_content", i);
    });
    const dup = (check, key) => {
      const g = new Map();
      items.forEach((i) => { const k = key(i); if (k) g.set(k, (g.get(k) || []).concat(i)); });
      g.forEach((l) => l.slice(1).forEach((i) => add(check, i, { same_as: l[0].id })));
    };
    dup("duplicate_meta", (i) => (i.meta._seo_description || "").trim());
    dup("duplicate_title", (i) => i.title.raw.trim().toLowerCase());
    posts.forEach((i) => { if (!inbound.get(i.id)) add("orphan", i); });
    const o = { high: 0, medium: 1, low: 2 };
    return out.sort((a, b) => o[a.severity] - o[b.severity] || a.target.id - b.target.id || (a.check < b.check ? -1 : a.check > b.check ? 1 : 0));
  }
  const W = { high: 3, medium: 2, low: 1 };
  function score(findings, count) {
    const cap = Math.max(1, count) * 6, pen = findings.reduce((s, f) => s + W[f.severity], 0);
    return Math.max(0, Math.floor((200 * (cap - pen) + cap) / (2 * cap)));
  }

  // ---------- impact.py ----------
  function withEdits(site, edits) {
    const c = (x) => Object.assign({}, x, { title: { raw: x.title.raw }, content: { raw: x.content.raw }, meta: Object.assign({}, x.meta) });
    const out = { posts: site.posts.map(c), pages: site.pages.map(c), media: site.media.map((m) => Object.assign({}, m)) };
    const items = byId(out.posts.concat(out.pages)), pics = byId(out.media);
    edits.forEach((e) => {
      const t = e.target, f = e.field;
      if (t.type === "media") { if (pics.has(t.id)) pics.get(t.id).alt_text = e.after; return; }
      const i = items.get(t.id);
      if (!i) return;
      if (f === "title" || f === "content") i[f].raw = e.after; else i.meta[f.split(".")[1]] = e.after;
    });
    return out;
  }
  function targets(html, paths, host) {
    const out = [];
    links(html).forEach(([href]) => { const p = paths.get(localPath(href, host) || ""); if (p && out.indexOf(p.id) < 0) out.push(p.id); });
    return out;
  }
  function graph(posts, pages) {
    const items = posts.concat(pages), paths = byPath(items), out = new Map(), inbound = new Map(items.map((i) => [i.id, 0]));
    items.forEach((i) => out.set(i.id, targets(i.content.raw, paths, hostOf(i.link)).filter((t) => t !== i.id)));
    out.forEach((ts) => ts.forEach((t) => inbound.set(t, inbound.get(t) + 1)));
    const depth = new Map(pages.filter((i) => i.menu_order === 0).map((i) => [i.id, 1]));
    const queue = [...depth.keys()].sort((a, b) => a - b);
    while (queue.length) { const x = queue.shift(); out.get(x).forEach((t) => { if (!depth.has(t)) { depth.set(t, depth.get(x) + 1); queue.push(t); } }); }
    return { out, inbound, depth };
  }
  function measure(site, redirects, year, open) {
    const f = audit(site.posts, site.pages, site.media, redirects, year, open), g = graph(site.posts, site.pages), items = site.posts.concat(site.pages);
    const sev = (s) => f.filter((x) => x.severity === s).length;
    let n = 0; g.out.forEach((v) => { n += v.length; });
    return { findings: f, graph: g, summary: { health: score(f, items.length), high: sev("high"), medium: sev("medium"), low: sev("low"), indexable: items.filter((i) => !i.meta._seo_noindex).length, links: n, reachable: g.depth.size } };
  }
  const key = (f) => f.check + ":" + f.target.id + ":" + (f.media_id || f.href || "");
  function impact(site, edits, redirects, year) {
    const a = measure(site, redirects, year, site.live), after = withEdits(site, edits), b = measure(after, redirects, year, site.live);
    const ka = [...new Set(a.findings.map(key))], kb = [...new Set(b.findings.map(key))], touched = new Set(edits.map((e) => e.target.on || e.target.id));
    const was = byId(site.posts.concat(site.pages)), nul = (v) => v === undefined ? null : v, rows = [];
    after.posts.concat(after.pages).forEach((i) => {
      const x = i.id, r = { id: x, edited: touched.has(x), inbound: [a.graph.inbound.get(x), b.graph.inbound.get(x)], clicks: [nul(a.graph.depth.get(x)), nul(b.graph.depth.get(x))], indexable: [!was.get(x).meta._seo_noindex, !i.meta._seo_noindex] };
      if (r.edited || ["inbound", "clicks", "indexable"].some((k) => r[k][0] !== r[k][1])) rows.push(r);
    });
    return { before: a.summary, after: b.summary, resolved: ka.filter((k) => kb.indexOf(k) < 0).sort(), introduced: kb.filter((k) => ka.indexOf(k) < 0).sort(), pages: rows };
  }

  // ---------- release.py ----------
  const TIER = { alt_text: 0, "meta._seo_description": 1, title: 2, content: 2, "meta._seo_noindex": 3 };
  const nodeKey = (t) => (t.type === "media" ? "media:" : "page:") + t.id;
  function plan(edits, posts, pages, size) {
    const list = posts.concat(pages), items = byId(list), paths = byPath(list), inbound = graph(posts, pages).inbound, nodes = new Map();
    edits.forEach((e) => {
      const t = e.target, k = nodeKey(t), page = t.on || t.id, pg = items.get(page);
      if (!nodes.has(k)) nodes.set(k, { key: k, page, title: t.title, tier: 0, edits: [], after: [], reach: (inbound.get(page) || 0) + (pg && pg.menu_order === 0 ? 100 : 0) });
      const n = nodes.get(k);
      n.tier = Math.max(n.tier, TIER[e.field], e.risk === "high" ? 3 : 0);
      n.edits.push([e.cs, e.n]);
    });
    edits.forEach((e) => {
      if (e.field !== "content" || !items.has(e.target.id)) return;
      const host = hostOf(items.get(e.target.id).link), old = targets(e.before, paths, host), me = nodeKey(e.target);
      targets(e.after, paths, host).forEach((t) => { const k = "page:" + t, a = nodes.get(me).after; if (old.indexOf(t) < 0 && nodes.has(k) && k !== me && a.indexOf(k) < 0) a.push(k); });
    });
    let left = [...nodes.values()].sort((a, b) => a.tier - b.tier || a.reach - b.reach || (a.key < b.key ? -1 : a.key > b.key ? 1 : 0));
    const placed = new Set(), waves = [];
    while (left.length) {
      let ready = left.filter((n) => n.after.every((k) => placed.has(k)));
      if (!ready.length) ready = left.slice(0, 1);
      const wave = ready.filter((n) => n.tier === ready[0].tier).slice(0, size);
      waves.push(wave);
      wave.forEach((n) => placed.add(n.key));
      left = left.filter((n) => !placed.has(n.key));
    }
    return waves;
  }
  function gate(before, now, delta) {
    if (now.status !== 200) return now.status !== before.status ? "answers " + now.status : null;
    if (now.error && !before.error) return "shows an error message";
    if (now.h1 === 0 && before.h1 > 0) return "lost its heading";
    if (now.noindex && !before.noindex) return "became hidden from search";
    if (now.words * 10 < (before.words + delta) * 7) return "lost part of its text";
    return null;
  }
  /* What service.py records for a release when something goes wrong. edits: Map "cs:n" -> edit. */
  function simulate(waves, edits, fault, page) {
    const ev = [], bad = new Map(), get = (e) => edits.get(e[0] + ":" + e[1]);
    let broken = false;
    for (let w = 0; w < waves.length; w++) {
      for (const node of waves[w]) {
        const lost = node.after.find((k) => bad.get(k));
        for (const ref of node.edits) {
          const it = get(ref), mine = node.page === page;
          let what = "written";
          if (lost || (fault === "edited" && mine && it.field === "content")) what = "held";
          else if (fault === "plugin" && it.field === "meta._seo_description" && it.after.length > 80) what = "reverted";
          if (what !== "written" && (it.field === "content" || it.field === "meta._seo_noindex")) bad.set(node.key, true);
          if (what !== "held" && mine && it.target.type !== "media" && (fault === "error" || fault === "noindex")) broken = true;
          ev.push({ wave: w, what, cs: ref[0], n: ref[1] });
        }
      }
      if (broken) {
        ev.push({ wave: w, what: "check_failed", page, why: fault === "error" ? "shows an error message" : "became hidden from search" });
        ev.slice().reverse().filter((e) => e.what === "written").forEach((e) => ev.push({ wave: w, what: "put_back", cs: e.cs, n: e.n }));
        ev.push({ wave: w, what: "rolled_back" });
        return ev;
      }
      ev.push({ wave: w, what: "check_ok" });
    }
    ev.push({ wave: waves.length - 1, what: "live" });
    return ev;
  }

  // ---------- guard.py ----------
  function facts(items) {
    return {
      pages: [...new Set(items.map((i) => i.target.on || i.target.id))].sort((a, b) => a - b), fields: [...new Set(items.map((i) => i.field))].sort(),
      rewrite: Math.max(0, ...items.filter((i) => i.field === "content").map((i) => rewrite(i.before, i.after))),
    };
  }
  function decide(agent, history, call) {
    const tool = agent.tools[call.tool];
    if (!tool || !tool.on) return { rule: "off", why: call.tool + " is turned off" };
    const past = history.filter((c) => !c.blocked), recent = past.filter((c) => c.tool === call.tool && call.t - c.t < 3600);
    if (recent.length >= tool.per_hour) {
      const wait = Math.floor(Math.trunc(recent[recent.length - tool.per_hour].t + 3600 - call.t) / 60) + 1;
      return { rule: "rate", why: `${call.tool} is limited to ${tool.per_hour} an hour; try again in ${wait} min` };
    }
    const f = call.facts;
    if (!f) return null;
    const closed = f.fields.filter((x) => agent.fields.indexOf(x) < 0);
    if (closed.length) return { rule: "field", why: "the agent may not change " + closed[0] };
    if (f.pages.length > agent.pages_per_set) return { rule: "pages", why: `${f.pages.length} pages in one change set; the limit is ${agent.pages_per_set}` };
    const day = new Set(f.pages);
    past.forEach((c) => { if (c.facts && call.t - c.t < 86400) c.facts.pages.forEach((p) => day.add(p)); });
    if (day.size > agent.pages_per_day) return { rule: "day", why: `${day.size} different pages in 24 hours; the limit is ${agent.pages_per_day}` };
    if (f.rewrite > agent.max_rewrite) return { rule: "rewrite", why: `an edit changes ${f.rewrite}% of a page; the limit is ${agent.max_rewrite}%` };
    return null;
  }
  function replay(agent, calls) {
    const past = [], out = {};
    calls.forEach((c) => { const v = decide(agent, past, c); out[c.seq] = v; past.push({ t: c.t, tool: c.tool, facts: c.facts, blocked: !!v }); });
    return out;
  }
  function secondPerson(agent, f, exposed) {
    const two = agent.two_person;
    if (f.pages.length >= two.pages) return `touches ${f.pages.length} pages`;
    if (f.rewrite >= two.rewrite) return `changes ${f.rewrite}% of a page`;
    if (two.exposed && exposed && exposed.length) return "the agent had just read a page with planted instructions";
    return null;
  }

  // ---------- drafts.py ----------
  const lower = (t) => t.toLowerCase().match(/[a-z]+/g) || [];
  const len = (t) => [...t].length;
  /* [label, passes] pairs, in the order drafts.py checks them */
  const DRAFT = {
    alt_text: (v) => {
      const t = v.trim(), w = lower(t).filter((x) => x.length > 3), most = Math.max(0, ...w.map((x) => w.filter((y) => y === x).length));
      return [["Not empty", !!t], ["125 characters at most", len(t) <= 125], ["No “image of”", !/^(image|picture|photo) of\b/i.test(t)], ["No repeated keywords", most < 3]];
    },
    "meta._seo_description": (v, it, article) => {
      const t = v.trim(), known = new Set(article.match(/\d+/g) || []);
      return [["70 to 160 characters", len(t) >= 70 && len(t) <= 160], ["Numbers are in the article", (t.match(/\d+/g) || []).every((n) => known.has(n))], ["No unproven claims", !/\b(best ever|guaranteed|#1|number one)\b/i.test(t)]];
    },
    title: (v, it) => {
      const t = v.trim(), keep = lower(it.before).filter((w) => w.length > 5), now = lower(t);
      return [["60 characters at most", !!t && len(t) <= 60], ["Keeps the main words", !keep.length || keep.some((w) => now.indexOf(w) >= 0)]];
    },
  };

  // ---------- changes.py ----------
  const accepted = (cs) => cs.items.filter((it) => it.decision !== "rejected");
  function itemBlock(user, cs, it) {
    if (user.login === cs.created_by) return "the account that proposed a change can't review it";
    const c = user.capabilities || {}, t = it.target, editor = (user.roles || []).some((r) => r === "editor" || r === "administrator");
    if (it.risk === "high" && !editor) return `item ${it.n} changes search visibility; only an editor can approve it`;
    if (t.type === "page" && !c.edit_others_pages) return `item ${it.n} edits a page; you can't edit pages`;
    if ((t.type === "post" || t.type === "media") && !c.edit_others_posts && t.author !== user.id) return `item ${it.n} edits someone else's post`;
    return null;
  }

  const R = { accepted, itemBlock, blocks, sentences, words, lcs, rewrite, merge, conflicts, resolve, audit, score, textOf, wordCount, links, images, markup, plain, breaks, broken, say, offers, pathOf, hostOf, localPath, withEdits, graph, measure, key, impact, plan, gate, simulate, facts, decide, replay, secondPerson, DRAFT };
  if (typeof module !== "undefined" && module.exports) module.exports = R; else root.Rules = R;
})(this);
