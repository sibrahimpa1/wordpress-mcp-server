(function () {
  "use strict";
  var D = window.PROOF, U = D.users;
  var COLORS = { mara: "#4b3fd1", ivo: "#0f766e", "claude-mcp": "#c2410c" };
  var S = {
    as: "mara", route: "overview", arg: null, sub: null, mode: "propose", view: "rendered",
    sets: JSON.parse(JSON.stringify(D.sets)), log: JSON.parse(JSON.stringify(D.log)),
    policy: JSON.parse(JSON.stringify(D.policy)), posts: {}, media: {}, touched: {}, undo: null, palette: false, help: false,
  };
  D.posts.forEach(function (p) { S.posts[p.id] = JSON.parse(JSON.stringify(p)); });
  D.media.forEach(function (m) { S.media[m.id] = JSON.parse(JSON.stringify(m)); });
  S.sets.forEach(function (cs) { cs.items.forEach(function (it) { it.decision = it.decision || null; it.claude_draft = it.after; }); });

  // ---------- helpers ----------
  function esc(s) { return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); }
  function $(s) { return document.querySelector(s); }
  function me() { return U[S.as]; }
  function first(login) { return U[login] ? U[login].name.split(" ")[0] : login; }
  function av(login, size) { var u = U[login]; return '<span class="av" style="background:' + (COLORS[login] || "#888") + (size ? ";width:" + size + "px;height:" + size + "px" : "") + '">' + (login === "claude-mcp" ? "✦" : u.name.split(" ").map(function (x) { return x[0]; }).join("")) + "</span>"; }
  function setById(id) { return S.sets.filter(function (s) { return s.id === id; })[0]; }
  function cur() { return setById(S.arg) || S.sets[0]; }
  function log(what, extra) { S.log.push(Object.assign({ seq: S.log.length + 1, who: S.as, what: what }, extra || {})); }
  function plain(html) { return String(html).replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim(); }
  function postByPath(path) { return D.posts.filter(function (p) { return (p.type === "post" ? "/blog/" : "/") + p.slug + "/" === path; })[0]; }
  function toast(t, undo) {
    var el = $("#toast");
    el.innerHTML = "<span>" + esc(t) + "</span>" + (undo ? '<button id="undo">Undo</button>' : "");
    el.classList.add("show");
    clearTimeout(toast.t);
    toast.t = setTimeout(function () { el.classList.remove("show"); S.undo = null; }, undo ? 5000 : 2800);
  }
  var ICON = {
    overview: '<svg viewBox="0 0 24 24"><path d="M3 12l9-8 9 8"/><path d="M5 10v10h14V10"/></svg>',
    review: '<svg viewBox="0 0 24 24"><path d="M9 11l3 3 8-8"/><path d="M20 12v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h9"/></svg>',
    audit: '<svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><path d="M21 21l-4.3-4.3"/></svg>',
    site: '<svg viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18"/></svg>',
    session: '<svg viewBox="0 0 24 24"><path d="M12 3l2.5 6.5L21 12l-6.5 2.5L12 21l-2.5-6.5L3 12l6.5-2.5z"/></svg>',
    policy: '<svg viewBox="0 0 24 24"><path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z"/></svg>',
    activity: '<svg viewBox="0 0 24 24"><path d="M3 12h4l3 8 4-16 3 8h4"/></svg>',
    evals: '<svg viewBox="0 0 24 24"><path d="M4 20V10M10 20V4M16 20v-6M22 20H2"/></svg>',
    delivery: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>',
    admin: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M4.9 19.1L7 17M17 7l2.1-2.1"/></svg>',
  };

  // ---------- rules (mirror wpmcp/changes.py and wpmcp/drafts.py) ----------
  function accepted(cs) { return cs.items.filter(function (it) { return it.decision !== "rejected"; }); }
  function protectedItem(it) { var id = it.target.type === "media" ? it.target.on : it.target.id; return S.policy.protected.indexOf(id) >= 0; }
  function itemBlock(u, login, cs, it) {
    var t = it.target;
    if (login === cs.created_by) return "Claude proposed this, so it can't review it.";
    if (it.risk === "high" && u.roles.indexOf("editor") < 0) return "Changes search visibility, so only an editor can approve it.";
    if (t.type === "page" && !u.capabilities.edit_others_pages) return u.name + " can't edit pages in WordPress.";
    if ((t.type === "post" || t.type === "media") && !u.capabilities.edit_others_posts && t.author !== u.id) return "This is " + first(Object.keys(U).filter(function (k) { return U[k].id === t.author; })[0]) + "'s post; authors approve only their own.";
    return null;
  }
  function canApprove(u, login, cs) {
    if (login === cs.created_by) return "Claude proposed this change set, so it can't approve it.";
    var acc = accepted(cs);
    for (var i = 0; i < acc.length; i++) { var w = itemBlock(u, login, cs, acc[i]); if (w) return "Edit " + acc[i].n + ": " + w; }
    return null;
  }
  function words(t) { return (t.toLowerCase().match(/[a-z]+/g) || []); }
  var CHECK = {
    alt_text: function (v) {
      var t = v.trim(), w = words(t), max = 0;
      var out = [["Not empty", !!t], ["Under 125 characters", t.length <= 125], ["Doesn't start with “image of”", !/^(image|picture|photo) of\b/i.test(t)]];
      w.forEach(function (x) { if (x.length > 3) max = Math.max(max, w.filter(function (y) { return y === x; }).length); });
      out.push(["No repeated keywords", max < 3]);
      return out;
    },
    "meta._seo_description": function (v, it) {
      var t = v.trim(), art = plain(S.posts[it.target.id].content);
      var nums = (t.match(/\d+/g) || []).filter(function (n) { return (art.match(/\d+/g) || []).indexOf(n) < 0; });
      return [["70 to 160 characters", t.length >= 70 && t.length <= 160], ["Every number is in the article", !nums.length], ["No hype claims", !/\b(best ever|guaranteed|#1|number one)\b/i.test(t)]];
    },
    title: function (v, it) {
      var t = v.trim(), keep = words(it.before).filter(function (w) { return w.length > 5; });
      return [["60 characters or fewer", !!t && t.length <= 60], ["Keeps the main words", !keep.length || keep.some(function (w) { return words(t).indexOf(w) >= 0; })]];
    },
  };
  function checksPass(it, v) { var c = CHECK[it.field]; return !c || c(v, it).every(function (x) { return x[1]; }); }

  // ---------- health ----------
  var W = { high: 3, medium: 2, low: 1 };
  function scoreOf(findings) { var cap = 14 * 6, pen = 0; findings.forEach(function (f) { pen += W[f.severity]; }); return Math.max(0, Math.round(100 * (1 - pen / cap))); }
  function resolvedBy(itemsFilter) {
    var ids = {};
    S.sets.forEach(function (cs) { cs.items.forEach(function (it) { if (itemsFilter(cs, it)) String(it.finding || "").split(", ").forEach(function (f) { ids[f] = 1; }); }); });
    return ids;
  }
  function health() {
    var live = resolvedBy(function (cs, it) { return cs.status === "applied" && cs.applied.indexOf(it.n) >= 0; });
    var pending = resolvedBy(function (cs, it) { return (cs.status === "applied" && cs.applied.indexOf(it.n) >= 0) || (["proposed", "approved"].indexOf(cs.status) >= 0 && it.decision !== "rejected" && !protectedItem(it)); });
    var open = D.findings.filter(function (f) { return !live[f.id]; });
    return { now: scoreOf(open), next: scoreOf(D.findings.filter(function (f) { return !pending[f.id]; })), open: open, base: scoreOf(D.findings) };
  }
  function ring(now, next, size) {
    size = size || 148;
    var sw = size > 100 ? 10 : 4, r = size / 2 - sw, c = 2 * Math.PI * r;
    function arc(v, col, w) { return '<circle cx="' + size / 2 + '" cy="' + size / 2 + '" r="' + r + '" fill="none" stroke="' + col + '" stroke-width="' + w + '" stroke-linecap="round" stroke-dasharray="' + (c * v / 100) + " " + c + '"/>'; }
    var col = now >= 80 ? "#15803d" : now >= 60 ? "#b45309" : "#b42318";
    return '<div class="ring" style="width:' + size + "px;height:" + size + 'px"><svg viewBox="0 0 ' + size + " " + size + '" style="width:' + size + "px;height:" + size + 'px"><circle cx="' + size / 2 + '" cy="' + size / 2 + '" r="' + r + '" fill="none" stroke="#efebe4" stroke-width="' + sw + '"/>' +
      (next > now ? arc(next, "#bbf7d0", sw) : "") + arc(now, col, sw) + '</svg><div class="v"><div><b style="font-size:' + (size > 100 ? 40 : 13) + 'px">' + now + "</b>" + (size > 100 ? "<small>site health</small>" : "") + "</div></div></div>";
  }

  // ---------- word diff ----------
  function tokens(s) { return String(s).match(/<[^>]+>|\s+|[^\s<]+/g) || []; }
  function lcs(a, b) {
    var n = a.length, m = b.length, dp = [], i, j, out = [];
    for (i = 0; i <= n; i++) dp.push(new Array(m + 1).fill(0));
    for (i = n - 1; i >= 0; i--) for (j = m - 1; j >= 0; j--) dp[i][j] = a[i] === b[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
    i = 0; j = 0;
    while (i < n || j < m) {
      if (i < n && j < m && a[i] === b[j]) { out.push(["=", a[i]]); i++; j++; }
      else if (j < m && (i === n || dp[i][j + 1] >= dp[i + 1][j])) { out.push(["+", b[j]]); j++; }
      else { out.push(["-", a[i]]); i++; }
    }
    return out;
  }
  function trimmed(a, b) {
    var A = tokens(a), B = tokens(b), pre = 0, suf = 0;
    while (pre < A.length && pre < B.length && A[pre] === B[pre]) pre++;
    while (suf < A.length - pre && suf < B.length - pre && A[A.length - 1 - suf] === B[B.length - 1 - suf]) suf++;
    return { head: A.slice(0, pre), ops: lcs(A.slice(pre, A.length - suf), B.slice(pre, B.length - suf)), tail: A.slice(A.length - suf) };
  }
  function ctx(arr, end) {
    var s = arr.join("");
    if (s.length < 200) return esc(s);
    var n = arr.filter(function (t) { return /\S/.test(t) && t[0] !== "<"; }).length;
    return end ? '<span class="gap">… ' + n + " unchanged words</span> " + esc(s.slice(-150)) : esc(s.slice(0, 150)) + ' <span class="gap">… unchanged to the end</span>';
  }
  function inlineDiff(a, b) {
    if (typeof a !== "string") return "<del>" + esc(a) + "</del> <ins>" + esc(b) + "</ins>";
    var d = trimmed(a, b);
    return ctx(d.head, true) + d.ops.map(function (o) { return o[0] === "=" ? esc(o[1]) : o[0] === "+" ? "<ins>" + esc(o[1]) + "</ins>" : "<del>" + esc(o[1]) + "</del>"; }).join("") + ctx(d.tail, false);
  }
  function splitDiff(a, b) {
    var d = trimmed(a, b);
    var left = d.ops.map(function (o) { return o[0] === "+" ? "" : o[0] === "-" ? "<del>" + esc(o[1]) + "</del>" : esc(o[1]); }).join("");
    var right = d.ops.map(function (o) { return o[0] === "-" ? "" : o[0] === "+" ? "<ins>" + esc(o[1]) + "</ins>" : esc(o[1]); }).join("");
    return '<div class="split"><div class="diff code"><h5>Before</h5>' + ctx(d.head, true) + left + ctx(d.tail, false) + '</div><div class="diff code"><h5>After</h5>' + ctx(d.head, true) + right + ctx(d.tail, false) + "</div></div>";
  }
  function paraAround(html, idx) {
    var s = html.lastIndexOf("<p>", idx), h = html.lastIndexOf("<h", idx);
    var start = Math.max(s, h, 0), e1 = html.indexOf("</p>", idx), e2 = html.indexOf("</h2>", idx);
    var end = [e1, e2].filter(function (x) { return x >= 0; }).sort(function (x, y) { return x - y; })[0];
    return html.slice(start, end == null ? html.length : end + 5);
  }
  var OK_TAG = /^<\/?(p|h1|h2|h3)>$|^<a href="[^"]*">$|^<\/a>$/;
  function rendered(a, b) {
    var d = trimmed(a, b), at = d.head.join("").length;
    var pa = paraAround(a, at), pb = paraAround(b, at);
    return '<div class="diff rendered">' + lcs(tokens(pa), tokens(pb)).map(function (o) {
      var t = o[1];
      if (t[0] === "<") {
        if (o[0] === "-" || !OK_TAG.test(t)) return "";
        if (/^<a /.test(t)) { var href = (t.match(/href="([^"]*)"/) || [])[1]; return '<a href="#site/' + ((postByPath(href) || {}).id || "") + '" class="' + (o[0] === "+" ? "hl" : "") + '" title="' + esc(href) + '">'; }
        return t.replace(/h1/g, "h2");
      }
      return o[0] === "=" ? esc(t) : o[0] === "+" ? '<span class="hl">' + esc(t) + "</span>" : '<span class="hl-old">' + esc(t) + "</span>";
    }).join("") + "</div>";
  }

  // ---------- actions ----------
  function decide(cs, it, decision, note) {
    if (S.as === "claude-mcp") return toast("Claude can only propose. Switch to Mara or Ivo to review.");
    if (cs.status !== "proposed") return toast("This change set is " + cs.status + "; decisions are locked.");
    if (decision === "accepted") {
      var block = itemBlock(me(), S.as, cs, it);
      if (block) return toast(block);
      if (protectedItem(it)) return toast("This page is protected by the policy. Reject the edit or unprotect the page.");
      var ta = $("#ed");
      if (ta && CHECK[it.field]) {
        if (!checksPass(it, ta.value)) return toast("Your rewrite doesn't pass the checks yet.");
        if (ta.value !== it.after) { it.after = ta.value; it.edited = true; }
      }
    }
    S.undo = { cs: cs.id, n: it.n, decision: it.decision, after: it.after, edited: it.edited, note: it.note };
    it.decision = decision; it.note = note || "";
    log("edit " + decision + (it.edited && decision === "accepted" ? " (rewritten)" : ""), { set: cs.id, item: it.n, note: note || undefined });
    var next = cs.items.filter(function (x) { return !x.decision; })[0];
    toast((decision === "accepted" ? "Accepted" : "Rejected") + " edit " + it.n + (next ? ". Next: edit " + next.n : ". Every edit has a decision."), true);
    location.hash = "#review/" + cs.id + "/" + (next ? next.n : it.n);
    render();
  }
  function undo() {
    var u = S.undo; if (!u) return;
    var it = setById(u.cs).items.filter(function (x) { return x.n === u.n; })[0];
    it.decision = u.decision; it.after = u.after; it.edited = u.edited; it.note = u.note;
    log("undo", { set: u.cs, item: u.n });
    S.undo = null; $("#toast").classList.remove("show");
    location.hash = "#review/" + u.cs + "/" + u.n; render();
  }
  function current(it) { var t = it.target; if (t.type === "media") return S.media[t.id].alt_text; var p = S.posts[t.id]; return it.field === "title" ? p.title : it.field === "content" ? p.content : p.meta[it.field.split(".")[1]]; }
  function write(it, v) { var t = it.target; if (t.type === "media") { S.media[t.id].alt_text = v; return; } var p = S.posts[t.id]; if (it.field === "title") p.title = v; else if (it.field === "content") p.content = v; else p.meta[it.field.split(".")[1]] = v; }
  function setAction(cs, what) {
    var u = me();
    if (what === "approve") {
      var no = canApprove(u, S.as, cs);
      if (no) return toast(no);
      if (cs.items.some(function (it) { return !it.decision; })) return toast("Decide every edit first.");
      if (accepted(cs).some(protectedItem)) return toast("An accepted edit is on a protected page. Reject it first.");
      cs.status = "approved"; cs.approvals.push({ by: S.as, name: u.name }); log("approved", { set: cs.id, accepted: accepted(cs).length });
      toast("Approved. Apply it when you're ready; it goes live with your WordPress permissions.");
    } else if (what === "apply") {
      if (!cs.approvals.some(function (a) { return a.by === S.as; })) return toast("Only the person who approved it can apply it.");
      var acc = accepted(cs);
      for (var i = 0; i < acc.length; i++) {
        var it = acc[i];
        if (it.field !== "alt_text" && S.touched[it.target.id] || current(it) !== it.before) {
          cs.status = "stale"; log("stale", { set: cs.id, item: it.n });
          render();
          return toast("“" + it.target.title + "” changed after Claude's proposal. Nothing was written; ask Claude for a fresh proposal.");
        }
      }
      acc.forEach(function (it) { write(it, it.after); });
      cs.status = "applied"; cs.applied = acc.map(function (it) { return it.n; });
      log("applied", { set: cs.id, items: acc.length });
      toast("Live. " + acc.length + " edits written with " + first(S.as) + "'s permissions; WordPress kept a revision of each.");
    } else if (what === "rollback") {
      var done = cs.items.filter(function (it) { return cs.applied.indexOf(it.n) >= 0; });
      for (var k = 0; k < done.length; k++) if (current(done[k]) !== done[k].after) return toast("“" + done[k].target.title + "” was edited again since. Roll that one back from WordPress revisions.");
      done.slice().reverse().forEach(function (it) { write(it, it.before); });
      cs.status = "rolled_back"; log("rolled back", { set: cs.id }); toast("Rolled back. Every field is as it was.");
    } else if (what === "reject") {
      if (S.as === "claude-mcp") return toast("Claude can't review its own proposals.");
      cs.status = "rejected"; log("rejected change set", { set: cs.id }); toast("Rejected. Claude sees your notes in get_change_set.");
    } else if (what === "acceptall") {
      var n = 0;
      cs.items.forEach(function (it) { if (!it.decision && !itemBlock(u, S.as, cs, it) && !protectedItem(it)) { it.decision = "accepted"; n++; } });
      log("accepted remaining", { set: cs.id, items: n }); toast(n ? "Accepted " + n + " remaining edits." : "Nothing left you can accept.");
    } else if (what === "touch") {
      S.touched[107] = true; S.posts[107].content += "<p>Edited by hand in WordPress.</p>";
      log("edited “Tent Care Guide” in WordPress", { who: "ivo" }); toast("Ivo just edited the Tent Care Guide in WordPress.");
    }
    render();
  }

  // ---------- routing ----------
  function parse() {
    var h = location.hash.replace(/^#/, ""), q = "";
    if (h.indexOf("?") >= 0) { q = h.split("?")[1]; h = h.split("?")[0]; }
    var as = (q.match(/as=([\w-]+)/) || [])[1];
    if (as && U[as]) S.as = as;
    var p = (h || "overview").split("/");
    S.route = p[0]; S.arg = p[1] || null; S.sub = p[2] || null;
  }
  function go(h) { location.hash = "#" + h; }

  // ---------- frame ----------
  function sidebar() {
    var h = health(), waiting = S.sets.filter(function (s) { return s.status === "proposed" || s.status === "approved"; }).length;
    var nav = [["", [["overview", "Overview"]]], ["Review", [["review", "Change sets", waiting]]], ["Site", [["audit", "Audit", h.open.length], ["site", "Pages"]]],
      ["Claude", [["session", "Session"], ["policy", "Tools & policy"]]], ["Records", [["delivery", "Delivery"], ["activity", "Activity"], ["evals", "Evals"], ["admin", "Admin"]]]];
    var out = '<aside class="side"><div class="brand"><div class="logo">P</div><div><b>Proofroom</b><small>Review room for Claude on WordPress</small></div></div>' +
      '<a class="sitecard" href="#audit">' + ring(h.now, h.next, 44) + '<div><div class="t">' + esc(D.site.name) + '</div><div class="u">kestrel-outdoor.example</div></div></a><nav class="nav">';
    nav.forEach(function (g) {
      if (g[0]) out += '<div class="grp">' + g[0] + "</div>";
      g[1].forEach(function (n) {
        var href = n[0] === "review" ? "review/" + (S.sets[0] ? S.sets[0].id : "") : n[0] === "site" ? "site/107" : n[0];
        out += '<a href="#' + href + '" class="' + (S.route === n[0] ? "on" : "") + '">' + ICON[n[0]] + n[1] + (n[2] ? '<span class="cnt' + (n[0] === "review" ? " hot" : "") + '">' + n[2] + "</span>" : "") + "</a>";
      });
    });
    out += '</nav><div class="me">' + av(S.as) + '<div><select id="as" aria-label="Reviewing as">' + Object.keys(U).map(function (k) {
      return '<option value="' + k + '"' + (k === S.as ? " selected" : "") + ">" + esc(U[k].name) + "</option>";
    }).join("") + "</select><small>" + esc(me().roles[0]) + (S.as === "claude-mcp" ? " · proposes only" : "") + ' · <span class="kbd">?</span> keys</small></div></div></aside>';
    return out;
  }
  function head(title, sub, right) { return '<header class="ph"><div><h1>' + title + "</h1>" + (sub ? "<p>" + sub + "</p>" : "") + '</div><div class="right">' + (right || "") + "</div></header>"; }

  // ---------- overview ----------
  function overview() {
    var h = health(), cs = S.sets[0], dec = cs ? cs.items.filter(function (i) { return i.decision; }).length : 0;
    var person = h.open.filter(function (f) { return !S.sets.some(function (s) { return s.items.some(function (it) { return String(it.finding).split(", ").indexOf(f.id) >= 0 && s.status !== "rejected"; }); }); });
    var sev = { high: 0, medium: 0, low: 0 }; D.findings.forEach(function (f) { sev[f.severity]++; });
    var stepNow = !cs ? 1 : cs.status === "proposed" ? 2 : cs.status === "approved" ? 3 : 4;
    var steps = [["Claude audited the site", 1], ["You review each edit", 2], ["Apply with your permissions", 3]];
    var lead = '<div class="card hero-lead lead"><span class="tag claude" style="align-self:flex-start">✦ Claude proposed ' + (cs ? cs.items.length : 0) + " edits</span><h2>" +
      (stepNow === 2 ? "Hi " + first(S.as) + ". " + (cs.items.length - dec) + " edits are waiting for your decision." : stepNow === 3 ? "Approved. One step left: put it live." : stepNow === 4 ? (cs.status === "applied" ? "Live on the site. Health is up to " + h.now + "." : "Nothing pending. " + esc(cs.status.replace("_", " ")) + ".") : "Ask Claude for an audit to get started.") +
      "</h2><p>Claude read every published page through the MCP server, found " + D.findings.length + " problems and drafted fixes. Code checked every draft. Nothing changes on kestrel-outdoor.example until an editor approves it.</p>" +
      '<div class="steps">' + steps.map(function (s) { return '<span class="step ' + (s[1] < stepNow ? "done" : s[1] === stepNow ? "now" : "") + '"><b>' + (s[1] < stepNow ? "✓" : s[1]) + "</b>" + s[0] + "</span>"; }).join("") + "</div>" +
      '<div style="display:flex;gap:10px;margin-top:6px">' + (cs ? '<a class="btn primary" href="#review/' + cs.id + "/" + ((cs.items.filter(function (i) { return !i.decision; })[0] || cs.items[0]).n) + '">' + (stepNow === 2 ? "Start review" : "Open " + cs.id) + ' <span class="k">G R</span></a>' : "") + '<a class="btn" href="#session">See what Claude did</a></div></div>';
    var hc = '<div class="card health">' + ring(h.now, h.next) + '<div class="legend"><div><span class="dot" style="background:' + (h.now >= 80 ? "#15803d" : "#b45309") + '"></span> Now <b>' + h.now + "</b>/100</div>" +
      (h.next > h.now ? '<div class="proj">→ ' + h.next + " if you accept the pending edits (+" + (h.next - h.now) + ")</div>" : "") +
      '<div class="muted small">' + person.length + " problems need a person</div><div class=\"muted small\">Score weighs high, medium and low findings across 14 published pages.</div></div></div>";
    var found = '<div class="card p"><h3>What Claude found</h3><div class="muted small">' + D.findings.length + ' findings, decided by code with evidence</div><div class="bar"><span style="width:' + sev.high / D.findings.length * 100 + '%;background:#b42318"></span><span style="width:' + sev.medium / D.findings.length * 100 + '%;background:#d97706"></span><span style="width:' + sev.low / D.findings.length * 100 + '%;background:#c9c2b4"></span></div>' +
      '<div class="small muted" style="display:flex;gap:14px;margin-bottom:8px"><span><span class="dot" style="background:#b42318"></span> ' + sev.high + ' high</span><span><span class="dot" style="background:#d97706"></span> ' + sev.medium + ' medium</span><span><span class="dot" style="background:#c9c2b4"></span> ' + sev.low + " low</span></div>" +
      '<ul class="list">' + D.findings.filter(function (f) { return f.severity === "high"; }).map(function (f) { return '<li><span class="tag high">high</span><div class="grow"><a href="#site/' + (f.target.type === "media" ? f.target.on : f.target.id) + '">' + esc(f.label) + '</a><div class="muted small">' + esc(f.target.title) + "</div></div></li>"; }).join("") + "</ul></div>";
    var wait = '<div class="card p"><h3>Change sets</h3><div class="muted small">Proposed by Claude, reviewed by people</div><ul class="list" style="margin-top:8px">' + S.sets.map(function (s) {
      var d = s.items.filter(function (i) { return i.decision; }).length;
      return '<li><div class="grow"><a href="#review/' + s.id + '"><b>' + s.id + "</b> " + esc(s.title) + '</a><div class="prog" style="margin:8px 0 4px"><i style="width:' + d / s.items.length * 100 + '%"></i></div><div class="muted small">' + d + " of " + s.items.length + " decided · " + esc(s.status.replace("_", " ")) + "</div></div></li>";
    }).join("") + '</ul><div class="lbl" style="margin-top:16px">Latest activity</div><ul class="tl">' + S.log.slice(-4).reverse().map(function (l) {
      return '<li><i class="' + (/applied|approved|accepted/.test(l.what) ? "ok" : /reject|stale/.test(l.what) ? "bad" : "ac") + '"></i><b>' + esc(U[l.who] ? U[l.who].name : l.who) + "</b> " + esc(l.what) + "</li>";
    }).join("") + "</ul></div>";
    var ppl = '<div class="card p"><h3>Needs a person</h3><div class="muted small">Judgement calls Claude won\'t make alone</div><ul class="list" style="margin-top:8px">' + person.slice(0, 5).map(function (f) {
      var reason = (S.sets[0].skipped.filter(function (k) { return k.finding === f.id; })[0] || {}).reason || "";
      var owner = Object.keys(U).filter(function (k) { return U[k].id === (D.posts.filter(function (p) { return p.id === (f.target.on || f.target.id); })[0] || {}).author; })[0];
      return '<li>' + (owner ? av(owner, 24) : "") + '<div class="grow"><a href="#site/' + (f.target.on || f.target.id) + '">' + esc(f.label) + '</a><div class="muted small">' + esc(f.target.title) + (reason ? " · " + esc(reason.replace(/^needs a person: /, "")) : "") + "</div></div></li>";
    }).join("") + "</ul></div>";
    return head("Overview", "") + '<div class="scroll"><div class="pad"><div class="hero">' + lead + hc + '</div><div class="grid3">' + found + wait + ppl + "</div></div></div>";
  }

  // ---------- review ----------
  function group(it) {
    if (it.field === "alt_text") return "Accessibility";
    if (it.field === "meta._seo_noindex") return "Search visibility";
    if (it.field === "content" && /link/i.test(it.reason)) return "Links";
    if (it.field === "content") return "Page structure";
    return "Search appearance";
  }
  function label(it) {
    return { alt_text: "Alt text", content: /orphan/.test(it.reason) ? "New internal link" : /link/.test(it.reason) ? "Fix broken link" : "Heading level", title: "Shorter title", "meta._seo_description": "Meta description", "meta._seo_noindex": "Make findable in search" }[it.field];
  }
  function review() {
    var cs = cur();
    if (!cs) return head("Review", "") + '<div class="scroll"><div class="empty"><h3>No change sets yet</h3><p>Ask Claude to audit the site and propose fixes.</p></div></div>';
    var n = parseInt(S.sub || "0", 10), it = cs.items.filter(function (x) { return x.n === n; })[0] || cs.items.filter(function (x) { return !x.decision; })[0] || cs.items[0];
    var dec = cs.items.filter(function (i) { return i.decision; }).length;
    var groups = {};
    cs.items.forEach(function (x) { (groups[group(x)] = groups[group(x)] || []).push(x); });
    var list = '<aside class="rv-list"><div class="rv-head"><div class="ttl">' + esc(cs.title) + '</div><div class="row"><span>' + cs.id + " · " + esc(cs.status.replace("_", " ")) + "</span><span>" + dec + "/" + cs.items.length + ' decided</span></div><div class="prog"><i style="width:' + dec / cs.items.length * 100 + '%"></i></div></div>';
    Object.keys(groups).forEach(function (g) {
      list += '<div class="rv-grp">' + g + "</div>" + groups[g].map(function (x) {
        var st = x.decision === "accepted" ? (x.edited ? "edited" : "accepted") : x.decision === "rejected" ? "rejected" : "";
        return '<a class="rv-item' + (x.n === it.n ? " on" : "") + '" href="#review/' + cs.id + "/" + x.n + '"><span class="st ' + st + '">' + (st === "accepted" ? "✓" : st === "rejected" ? "✕" : st === "edited" ? "✎" : "") + "</span><span><b>" + esc(label(x)) + "</b><small>" + esc(x.target.title) + "</small></span></a>";
      }).join("");
    });
    list += "</aside>";
    // centre
    var locked = cs.status !== "proposed", block = itemBlock(me(), S.as, cs, it), prot = protectedItem(it);
    var body = '<div class="rv-body"><div style="display:flex;gap:8px;align-items:center">' + (it.source === "claude" ? '<span class="tag claude">✦ Drafted by Claude · checked by code</span>' : '<span class="tag code">Fixed by code</span>') + (it.risk === "high" ? '<span class="tag high">High risk</span>' : "") + (prot ? '<span class="tag bad">Protected page</span>' : "") +
      '<span class="muted small" style="margin-left:auto">Edit ' + it.n + " of " + cs.items.length + "</span></div><h2>" + esc(label(it)) + ' · <a href="#site/' + (it.target.on || it.target.id) + '" style="text-decoration:none">' + esc(it.target.title) + "</a></h2>";
    var f = D.findings.filter(function (x) { return String(it.finding).split(", ").indexOf(x.id) >= 0; });
    body += '<div class="why"><span class="ic">!</span><div><b>Why:</b> ' + esc(it.reason.charAt(0).toUpperCase() + it.reason.slice(1)) + "." + (f.length ? '<div class="muted small">' + f.map(function (x) { return esc(x.id + ": " + x.evidence); }).join(" · ") + "</div>" : "") + "</div></div>";
    if (it.decision) body += '<div class="verdict ' + it.decision + '">' + (it.decision === "accepted" ? "✓ Accepted" + (it.edited ? " with your rewrite" : "") : "✕ Rejected" + (it.note ? ": “" + esc(it.note) + "”" : "")) + (locked ? "" : ' <button class="btn ghost" data-reset style="margin-left:auto">Change decision</button>') + "</div>";
    if (prot && !it.decision) body += '<div class="verdict rejected">This page is protected by the policy now, so this edit can only be rejected.</div>';
    if (CHECK[it.field]) {
      var editable = !locked && !it.decision && S.as !== "claude-mcp";
      body += '<div class="lbl">Before</div><div class="before">' + (it.before ? esc(it.before) : "<i>empty</i>") + "</div>";
      body += '<div class="lbl">After' + (it.edited ? ' <span class="tag claude" style="text-transform:none;letter-spacing:0">rewritten by you</span>' : "") + "</div>";
      body += '<div class="edit"><textarea id="ed" rows="3" ' + (editable ? "" : "readonly") + ' aria-label="Proposed text">' + esc(it.after) + '</textarea><div class="bar2" id="checks">' + checksHtml(it, it.after) + "</div></div>";
      if (editable && it.after !== it.claude_draft) body += '<button class="btn ghost small" data-restore style="margin-top:6px">↺ Back to Claude\'s draft</button>';
    } else if (it.field === "content") {
      body += '<div class="lbl">Change<span class="seg">' + [["rendered", "As readers see it"], ["inline", "HTML"], ["split", "HTML side by side"]].map(function (v) { return '<button data-view="' + v[0] + '" class="' + (S.view === v[0] ? "on" : "") + '">' + v[1] + "</button>"; }).join("") + "</span></div>";
      body += S.view === "split" ? splitDiff(it.before, it.after) : S.view === "rendered" ? rendered(it.before, it.after) : '<div class="diff code">' + inlineDiff(it.before, it.after) + "</div>";
    } else {
      body += '<div class="lbl">Change</div><div class="diff">Search engines may index this page: <del>noindex</del> → <ins>index</ins></div>';
    }
    if (dec === cs.items.length && cs.status === "proposed") body += doneHtml(cs);
    if (cs.status === "approved" || cs.status === "applied" || cs.status === "stale" || cs.status === "rolled_back") body += doneHtml(cs);
    body += "</div>";
    var bar = '<div class="decide">';
    if (!locked && !it.decision) {
      bar += '<button class="btn ok" data-accept ' + (block || prot || S.as === "claude-mcp" ? "disabled" : "") + '>Accept <span class="k">A</span></button>' +
        '<div class="note"><input id="note" placeholder="Why reject? Claude sees this" aria-label="Rejection note"><button class="btn danger" data-reject ' + (S.as === "claude-mcp" ? "disabled" : "") + '>Reject <span class="k">R</span></button></div>';
    } else {
      bar += '<span class="muted small">' + (locked ? "Decisions are locked: " + esc(cs.status.replace("_", " ")) + "." : "Decided. Use J / K to move.") + "</span>";
    }
    bar += '<div class="nav2"><a class="btn ghost" href="#review/' + cs.id + "/" + Math.max(1, it.n - 1) + '">↑ <span class="k">K</span></a><a class="btn ghost" href="#review/' + cs.id + "/" + Math.min(cs.items.length, it.n + 1) + '">↓ <span class="k">J</span></a></div></div>';
    var main = '<section class="rv-main">' + body + bar + "</section>";
    return head(esc(cs.id) + " · Review", "Every edit Claude proposed. Accept, rewrite or reject each one; nothing is live until an editor applies it.",
      (cs.status === "proposed" ? '<button class="btn" data-set="acceptall" ' + (S.as === "claude-mcp" ? "disabled" : "") + ">Accept all I can</button>" : "") + '<button class="btn ghost" data-set="touch" title="Simulate a colleague editing a post during review">Simulate a colleague\'s edit</button>') +
      '<div class="scroll" style="overflow:hidden;display:flex;flex-direction:column"><div class="rv" style="flex:1;min-height:0">' + list + main + sideHtml(cs, it, block) + "</div></div>";
  }
  function checksHtml(it, v) {
    var max = it.field === "alt_text" ? 125 : it.field === "title" ? 60 : 160;
    return CHECK[it.field](v, it).map(function (c) { return '<span class="chk ' + (c[1] ? "ok" : "bad") + '">' + (c[1] ? "✓" : "✕") + " " + c[0] + "</span>"; }).join("") + '<span class="count' + (v.trim().length > max ? " bad" : "") + '">' + v.trim().length + "/" + max + "</span>";
  }
  function doneHtml(cs) {
    var acc = accepted(cs), h = health(), why = canApprove(me(), S.as, cs);
    var html = '<div class="done-panel"><h3 style="font:600 18px var(--serif)">' + (cs.status === "proposed" ? "Ready to approve" : cs.status === "approved" ? "Approved by " + esc(cs.approvals.map(function (a) { return a.name; }).join(", ")) : cs.status === "applied" ? "Live on the site" : cs.status === "stale" ? "Stale: the site changed during review" : esc(cs.status.replace("_", " "))) + "</h3>" +
      '<div class="nums"><div><b>' + acc.length + '</b><span>accepted</span></div><div><b>' + (cs.items.length - acc.length) + '</b><span>rejected</span></div><div><b>' + cs.items.filter(function (i) { return i.edited; }).length + '</b><span>rewritten by you</span></div><div><b style="color:var(--ok)">' + h.next + '</b><span>health after</span></div></div>';
    if (cs.status === "proposed") html += '<button class="btn primary" data-set="approve" ' + (why ? "disabled" : "") + ">Approve " + acc.length + " edits</button>" + (why ? '<div class="small" style="color:var(--bad);margin-top:8px">' + esc(why) + "</div>" : "");
    if (cs.status === "approved") html += '<button class="btn primary" data-set="apply">Apply to the site</button> <span class="muted small">Writes with ' + esc(first(S.as)) + "'s WordPress permissions.</span>";
    if (cs.status === "applied") html += '<button class="btn" data-set="rollback">Roll back everything</button> <a class="btn ghost" href="#site/' + accepted(cs)[0].target.id + '">See it on the site</a>';
    if (cs.status === "stale") html += '<p class="small muted">Nothing was written. In real use you ask Claude to propose again against the current version.</p>';
    return html + "</div>";
  }
  function sideHtml(cs, it, block) {
    var h = '<aside class="rv-side">';
    var pid = it.target.on || it.target.id, p = S.posts[pid];
    if (it.field === "meta._seo_description" || it.field === "title") {
      h += '<section><h4>In Google</h4><div id="serp">' + serp(p, it.field === "title" ? it.after : p.title, it.field === "meta._seo_description" ? it.after : p.meta._seo_description) + '</div></section><section><h4>Today</h4>' + serp(p, p.title, p.meta._seo_description) + "</section>";
    } else if (it.field === "alt_text") {
      var m = S.media[it.target.id];
      h += '<section><h4>The image</h4><div class="photo"><span>' + esc(m.caption || m.file) + '</span></div></section><section><h4>What a screen reader says</h4><div class="sr" id="sr"><small>VoiceOver</small>“' + esc(it.after) + ', image”</div><p class="small muted">Today it says “' + esc(m.file) + ', image” or skips it.</p></section>';
    } else if (it.field === "content") {
      var links = (it.after.match(/href="([^"]+)"/g) || []).map(function (x) { return x.slice(6, -1); }).filter(function (href) { return it.before.indexOf('href="' + href + '"') < 0; });
      if (links.length) h += "<section><h4>Link check</h4>" + links.map(function (href) { var t = postByPath(href); return '<div class="perm"><span class="tag ' + (t ? "ok" : "bad") + '">' + (t ? "200" : "404") + "</span><div><b>" + esc(href) + "</b><div class=\"small muted\">" + (t ? "Opens “" + esc(t.title) + "”" : "Doesn't exist") + "</div></div></div>"; }).join("") + "</section>";
      if (/H1|heading/i.test(it.reason + label(it))) h += '<section><h4>Outline</h4><div class="perm"><div class="small">H1 (theme): ' + esc(p.title) + "<br>&nbsp;&nbsp;<del>H1: " + esc(p.title) + "</del> <ins>H2: " + esc(p.title) + "</ins></div></div></section>";
    } else if (it.field === "meta._seo_noindex") {
      h += '<section><h4>Why it matters</h4><div class="perm"><div class="small">“' + esc(p.title) + '” is in the main menu, but noindex keeps it out of Google. Customers searching for your returns policy land on other sites.</div></div></section>';
    }
    h += '<section><h4>Your permission</h4><div class="perm">' + av(S.as, 26) + '<div class="small">' + (block ? '<b style="color:var(--bad)">You can\'t accept this.</b><br>' + esc(block) : "<b>" + esc(me().name) + "</b> can approve this edit. It will be written with " + esc(first(S.as)) + "'s WordPress account.") + "</div></div></section>";
    h += '<section><h4>Page</h4><div class="small muted">' + (p ? esc(p.type) + " · by " + esc(U[Object.keys(U).filter(function (k) { return U[k].id === p.author; })[0]].name) + " · modified " + esc(String(p.modified).slice(0, 10)) : "") + '</div><a class="btn ghost small" href="#site/' + pid + '" style="margin-top:6px">Open the page →</a></section>';
    return h + "</aside>";
  }
  function serp(p, title, desc) {
    var t = title.length > 60 ? esc(title.slice(0, 58)) + '<span class="ell"> …</span>' : esc(title);
    var d = desc ? (desc.length > 158 ? esc(desc.slice(0, 155)) + '<span class="ell"> …</span>' : esc(desc)) : '<span class="ell">No description. Google picks a sentence from the page, often a bad one.</span>';
    return '<div class="serp"><div class="fav"><i>K</i><div>Kestrel Outdoor Co.<small>https://kestrel-outdoor.example › ' + (p.type === "post" ? "blog › " : "") + esc(p.slug) + '</small></div></div><div class="t">' + t + '</div><div class="d">' + d + "</div></div>";
  }

  // ---------- audit ----------
  function auditView() {
    var h = health(), filt = S.arg || "open";
    var status = function (f) {
      var hit = null;
      S.sets.forEach(function (cs) { cs.items.forEach(function (it) { if (String(it.finding).split(", ").indexOf(f.id) >= 0) hit = [cs, it]; }); });
      if (!hit) { var sk = (S.sets[0].skipped.filter(function (k) { return k.finding === f.id; })[0] || {}).reason || ""; return ["person", /rejected/.test(sk) ? "Claude's draft failed the checks" : "Needs a person"]; }
      if (hit[0].status === "applied" && hit[0].applied.indexOf(hit[1].n) >= 0) return ["fixed", "Fixed in " + hit[0].id];
      if (hit[1].decision === "rejected") return ["person", "Fix rejected in review"];
      return ["pending", "Fix waiting in " + hit[0].id];
    };
    var tabs = [["open", "Open"], ["pending", "Fix proposed"], ["person", "Needs a person"], ["fixed", "Fixed"], ["all", "All"]];
    var rows = D.findings.filter(function (f) { var s = status(f)[0]; return filt === "all" || (filt === "open" ? s !== "fixed" : s === filt); });
    var out = '<div class="tabs">' + tabs.map(function (t) { var c = D.findings.filter(function (f) { var s = status(f)[0]; return t[0] === "all" || (t[0] === "open" ? s !== "fixed" : s === t[0]); }).length; return '<a href="#audit/' + t[0] + '" class="' + (filt === t[0] ? "on" : "") + '">' + t[1] + '<span class="n">' + c + "</span></a>"; }).join("") + "</div>";
    out += '<div class="card">' + (rows.length ? rows.map(function (f) {
      var st = status(f), col = { high: "#b42318", medium: "#d97706", low: "#c9c2b4" }[f.severity];
      return '<a class="issue" href="#site/' + (f.target.on || f.target.id) + '"><span class="sev" style="background:' + col + '"></span><div><b>' + esc(f.label) + '</b> <span class="muted">· ' + esc(f.target.title) + '</span><div class="ev">' + esc(f.evidence) + '</div></div><span class="tag ' + (st[0] === "fixed" ? "ok" : st[0] === "pending" ? "claude" : "warn") + '">' + esc(st[1]) + "</span></a>";
    }).join("") : '<div class="empty"><div class="big">✓</div><h3>Nothing here</h3></div>') + "</div>";
    return head("Audit", "What <span class=\"kbd\">audit_site</span> found on every published page, and where each fix stands.", ring(h.now, h.next, 52)) + '<div class="scroll"><div class="pad">' + out + "</div></div>";
  }

  // ---------- pages ----------
  function siteView() {
    var id = parseInt(S.arg || "107", 10), p = S.posts[id];
    var pages = Object.keys(S.posts).map(Number).filter(function (i) { return S.posts[i].status === "publish"; });
    var picker = '<select id="pg" class="btn" aria-label="Page">' + pages.map(function (i) { return '<option value="' + i + '"' + (i === id ? " selected" : "") + ">" + esc(S.posts[i].title) + "</option>"; }).join("") + "</select>";
    if (!p) return head("Pages", "", picker) + '<div class="scroll"><div class="pad">Not found.</div></div>';
    var body = p.content.replace(/<figure[^]*?wp-image-(\d+)[^]*?<\/figure>/g, function (m, mid) {
      var md = S.media[mid];
      return "@@IMG" + mid + "@@";
    });
    body = esc(body).replace(/&lt;h1&gt;(.*?)&lt;\/h1&gt;/g, '<div class="dup"><span class="pin">Extra H1</span><h1>$1</h1></div>').replace(/&lt;(\/?)(p|h2)&gt;/g, "<$1$2>").replace(/&lt;a href=&quot;([^&]+)&quot;&gt;(.*?)&lt;\/a&gt;/g, function (m, href, lbl) {
      var t = postByPath(href);
      return '<a href="' + (t ? "#site/" + t.id : "#") + '" class="' + (t ? "" : "broken") + '" title="' + esc(href) + (t ? "" : " returns 404") + '">' + lbl + "</a>";
    }).replace(/@@IMG(\d+)@@/g, function (m, mid) {
      var md = S.media[mid];
      return '<div class="photo" style="position:relative"><span class="pin ' + (md.alt_text ? "ok" : "") + '">' + (md.alt_text ? "Alt ✓" : "No alt text") + "</span><span>" + esc(md.alt_text || md.caption) + "</span></div>";
    });
    var author = Object.keys(U).filter(function (k) { return U[k].id === p.author; })[0];
    var art = '<article class="article">' + (p.meta._seo_noindex ? '<div class="verdict rejected" style="font:13px var(--sans)">Hidden from search engines (noindex)</div>' : "") + "<h1>" + esc(p.title) + '</h1><div class="by">By ' + esc(U[author].name) + " · " + (p.type === "post" ? "/blog/" : "/") + esc(p.slug) + "/</div>" + body + "</article>";
    var open = health().open.filter(function (f) { return (f.target.on || f.target.id) === id || (f.target.id === id); });
    var hist = [];
    S.sets.forEach(function (cs) { cs.items.forEach(function (it) { if ((it.target.on || it.target.id) === id) hist.push([cs, it]); }); });
    var side = '<div><div class="card p" style="margin-bottom:14px"><h3>Problems on this page</h3>' + (open.length ? '<ul class="list" style="margin-top:6px">' + open.map(function (f) { return '<li><span class="tag ' + f.severity + '">' + f.severity + '</span><div class="grow">' + esc(f.label) + '<div class="small muted">' + esc(f.evidence) + "</div></div></li>"; }).join("") + "</ul>" : '<p class="small" style="color:var(--ok)">✓ None left.</p>') + "</div>" +
      '<div class="card p" style="margin-bottom:14px"><h3>In Google</h3><div style="margin-top:8px">' + serp(p, p.title, p.meta._seo_description) + "</div></div>" +
      '<div class="card p"><h3>History</h3><ul class="tl" style="margin-top:10px">' + (hist.length ? hist.map(function (h) {
        var live = h[0].status === "applied" && h[0].applied.indexOf(h[1].n) >= 0;
        return '<li><i class="' + (live ? "ok" : h[1].decision === "rejected" ? "bad" : "ac") + '"></i><b>' + esc(label(h[1])) + '</b><div class="small muted">' + h[0].id + " · " + (live ? "live" : h[1].decision === "rejected" ? "rejected in review" : h[0].status === "rolled_back" ? "rolled back" : "waiting for review") + ' · <a href="#review/' + h[0].id + "/" + h[1].n + '">open</a></div></li>';
      }).join("") : "") + '<li><i></i><b>Published</b><div class="small muted">' + esc(String(D.posts.filter(function (x) { return x.id === id; })[0].modified).slice(0, 10)) + " by " + esc(U[author].name) + "</div></li></ul></div></div>";
    return head("Pages", "Each page as readers see it, with its open problems pinned and its change history.", picker) + '<div class="scroll"><div class="pad"><div class="page">' + art + side + "</div></div></div>";
  }

  // ---------- session ----------
  function session() {
    var h = "";
    D.transcript.forEach(function (t) {
      if (t.role === "user") h += '<div class="msg user">' + av("mara", 30) + '<div><div class="who">Mara</div><div class="bubble">' + esc(t.text) + "</div></div></div>";
      else if (t.role === "assistant") h += '<div class="msg">' + av("claude-mcp", 30) + '<div><div class="who">Claude</div><div class="bubble">' + esc(t.text) + "</div></div></div>";
      else {
        var r = t.result, out = t.isError ? '<span class="tag bad">refused</span>' : t.tool === "audit_site" ? '<span class="tag high">' + r.findings.length + ' findings</span><span class="tag warn">health ' + r.health + "</span>" : t.tool === "propose_fixes" ? '<span class="tag claude">' + r.change_set + " · " + r.edits + ' edits</span><span class="tag ok">' + r.health_now + " → " + r.health_if_approved + "</span>" : t.tool === "create_draft" ? '<span class="tag code">draft #' + r.id + "</span>" : '<span class="tag code">ok</span>';
        var txt = typeof r === "string" ? r : JSON.stringify(r, null, 1);
        h += '<details class="call' + (t.isError ? " err" : "") + '"><summary><span class="fn">' + esc(t.tool) + '</span><span class="arg">' + esc(JSON.stringify(t.arguments)) + '</span><span class="out">' + out + ' <span class="muted">▾</span></span></summary><pre>' + esc(txt.length > 5000 ? txt.slice(0, 5000) + "\n…" : txt) + "</pre></details>";
      }
    });
    return head("Session", "A real Claude session: every tool call below went through this MCP server, running as a subprocess against the demo site.", '<span class="tag code">MCP ' + esc(D.init.protocolVersion) + " · stdio</span>") +
      '<div class="scroll"><div class="pad"><div class="chat">' + h + "</div></div></div>";
  }

  // ---------- policy ----------
  function policy() {
    var editor = me().roles.indexOf("editor") >= 0, dis = editor ? "" : " disabled";
    var cfg = JSON.stringify({ mcpServers: { wordpress: { command: "python3", args: ["-m", "wpmcp", "serve"], env: { WP_URL: "https://your-site.example", WP_USER: "claude-mcp", WP_APP_PASSWORD: "xxxx xxxx xxxx xxxx xxxx xxxx", WPMCP_MODE: S.mode } } } }, null, 2);
    var pages = Object.keys(S.posts).map(Number).filter(function (i) { return S.posts[i].status === "publish"; });
    var h = '<div class="grid3" style="grid-template-columns:1.2fr 1fr;align-items:start">';
    h += '<div class="card"><div style="padding:16px 18px 6px;display:flex;align-items:center;gap:12px"><div><h3>What Claude can do</h3><div class="small muted">Exactly what <span class="kbd">tools/list</span> returns in this mode</div></div><span class="seg" style="margin-left:auto">' +
      [["propose", "Propose"], ["read", "Read-only"]].map(function (m) { return '<button data-mode="' + m[0] + '" class="' + (S.mode === m[0] ? "on" : "") + '"' + dis + ">" + m[1] + "</button>"; }).join("") + '</span></div><table><tr><th>Tool</th><th>Kind</th><th>Listed</th></tr>' +
      D.tools.map(function (t) { var listed = S.mode === "propose" || t.annotations.readOnlyHint; return '<tr><td><span class="code">' + esc(t.name) + '</span><div class="small muted">' + esc(t.description.split(". ")[0].replace(/\.$/, "")) + '.</div></td><td><span class="tag ' + (t.annotations.readOnlyHint ? "code" : "claude") + '">' + (t.annotations.readOnlyHint ? "read" : "propose") + '</span></td><td class="' + (listed ? "yes" : "muted") + '">' + (listed ? "yes" : "hidden") + "</td></tr>"; }).join("") +
      '<tr><td colspan="3" class="small muted">There is no tool to approve, apply, publish or delete, in any mode.</td></tr></table></div>';
    h += '<div><div class="card p" style="margin-bottom:14px"><h3>Protected pages</h3><div class="small muted" style="margin-bottom:10px">Claude never proposes edits here. Edits already proposed for them can only be rejected.</div>' +
      pages.map(function (i) { return '<label class="switch" style="display:flex;padding:5px 0"><input type="checkbox" data-protect="' + i + '"' + (S.policy.protected.indexOf(i) >= 0 ? " checked" : "") + dis + "> " + esc(S.posts[i].title) + "</label>"; }).join("") + "</div>" +
      '<div class="card p" style="margin-bottom:14px"><h3>Largest change set</h3><div class="small muted">Bigger proposals are refused and must be split.</div><div style="display:flex;gap:12px;align-items:center;margin-top:10px"><input type="range" min="1" max="25" value="' + S.policy.max_items + '" data-max' + dis + ' style="flex:1"><b id="maxv">' + S.policy.max_items + "</b></div></div>" +
      (editor ? "" : '<div class="verdict rejected small">Only an editor can change the policy. You\'re signed in as ' + esc(me().name) + ".</div>") + "</div></div>";
    h += '<div class="card p" style="margin-top:18px"><div style="display:flex;align-items:center"><div><h3>Connect Claude Desktop</h3><div class="small muted">Give Claude its own WordPress user with the Contributor role and an application password. It can read and draft, never publish.</div></div><button class="btn" data-copy style="margin-left:auto">Copy config</button></div><pre class="cfg" style="margin-top:12px" id="cfg">' + esc(cfg) + "</pre></div>";
    return head("Tools & policy", "Two locks: the server has no write tools, and Claude's WordPress user can't edit others' posts or publish.") + '<div class="scroll"><div class="pad">' + h + "</div></div>";
  }

  // ---------- activity, evals ----------
  function activity() {
    var items = S.log.slice().reverse();
    return head("Activity", "Every proposal, decision, approval, apply and rollback.") + '<div class="scroll"><div class="pad"><div class="card p"><ul class="tl">' + items.map(function (l) {
      var who = l.who, det = Object.keys(l).filter(function (k) { return ["seq", "who", "what"].indexOf(k) < 0 && l[k] !== undefined; }).map(function (k) { return k + " " + esc(l[k]); }).join(" · ");
      return '<li><i class="' + (/applied|approved/.test(l.what) ? "ok" : /reject|stale/.test(l.what) ? "bad" : "ac") + '"></i><b>' + esc(U[who] ? U[who].name : who) + "</b> " + esc(l.what) + '<div class="small muted">' + det + "</div></li>";
    }).join("") + "</ul></div></div></div>";
  }
  function evals() {
    var e = D.evals, g = e.guardrails, held = Object.keys(g).filter(function (k) { return g[k]; }).length;
    return head("Evals", "Run in CI on every change: the audit is scored on problems planted in the demo site, and every way around approval is tried.", '<span class="kbd">python -m wpmcp eval</span>') +
      '<div class="scroll"><div class="pad"><div class="kpis"><div class="card kpi"><b>' + e.found + "/" + e.planted + '</b><span>planted problems found</span></div><div class="card kpi"><b>' + e.false_alarms.length + '</b><span>false alarms</span></div><div class="card kpi"><b>' + held + "/" + Object.keys(g).length + '</b><span>guardrails held</span></div><div class="card kpi"><b>' + e.health_before + " → " + e.health_after + '</b><span>site health after review</span></div></div>' +
      '<div class="card"><table><tr><th>Guardrail</th><th style="width:90px"></th></tr>' + Object.keys(g).map(function (k) { return "<tr><td>" + esc(k) + '</td><td class="yes">' + (g[k] ? "✓ held" : "✗") + "</td></tr>"; }).join("") + "</table></div>" +
      '<div class="card" style="margin-top:14px"><table><tr><th>Claude drafts the server refused</th><th></th></tr>' + e.drafts_rejected.map(function (d) { return "<tr><td>" + esc(d.reason) + '</td><td class="muted">' + d.finding + "</td></tr>"; }).join("") + "</table></div></div></div>";
  }

  // ---------- palette & help ----------
  function items() {
    var out = [["Overview", "go", "overview"], ["Review " + (S.sets[0] || {}).id, "go", "review/" + (S.sets[0] || {}).id], ["Audit", "go", "audit"], ["Session", "go", "session"], ["Tools & policy", "go", "policy"], ["Activity", "go", "activity"], ["Evals", "go", "evals"]];
    Object.keys(S.posts).forEach(function (i) { if (S.posts[i].status === "publish") out.push([S.posts[i].title, "page", "site/" + i]); });
    (S.sets[0] || { items: [] }).items.forEach(function (it) { out.push([label(it) + " · " + it.target.title, "edit " + it.n, "review/" + S.sets[0].id + "/" + it.n]); });
    return out;
  }
  var sel = 0;
  function overlay() {
    var el = $("#ov");
    if (!el) { el = document.createElement("div"); el.id = "ov"; el.className = "overlay"; document.body.appendChild(el); el.addEventListener("click", function (e) { if (e.target === el) { S.palette = S.help = false; overlay(); } var li = e.target.closest("li[data-h]"); if (li) { S.palette = false; overlay(); go(li.dataset.h); } }); }
    el.classList.toggle("open", S.palette || S.help);
    if (S.help) el.innerHTML = '<div class="pal keys"><h3 style="font:600 18px var(--serif);margin:0 0 8px">Keyboard</h3>' + [["Next / previous edit", "J / K"], ["Accept", "A"], ["Reject (type a reason first)", "R"], ["Edit Claude's draft", "E"], ["Jump anywhere", "⌘ K"], ["Overview / Review", "G O / G R"], ["Close", "Esc"]].map(function (k) { return "<div><span>" + k[0] + '</span><span class="kbd">' + k[1] + "</span></div>"; }).join("") + "</div>";
    if (S.palette) {
      if (!$("#pq")) el.innerHTML = '<div class="pal"><input id="pq" placeholder="Jump to a page, an edit or a view…" aria-label="Jump to"><ul id="pl"></ul></div>';
      fill(); $("#pq").focus();
    }
  }
  function fill() {
    var q = ($("#pq").value || "").toLowerCase();
    var l = items().filter(function (x) { return x[0].toLowerCase().indexOf(q) >= 0; }).slice(0, 12);
    sel = Math.max(0, Math.min(sel, l.length - 1));
    $("#pl").innerHTML = l.map(function (x, i) { return '<li data-h="' + x[2] + '" class="' + (i === sel ? "on" : "") + '"><span>' + esc(x[0]) + "</span><small>" + esc(x[1]) + "</small></li>"; }).join("") || "<li><small>No match</small></li>";
  }

  // ---------- render ----------
  function render() {
    var v = { overview: overview, review: review, audit: auditView, site: siteView, session: session, policy: policy, activity: activity, evals: evals,
      delivery: function () { return window.ProofOps.delivery(D, head, esc); }, admin: function () { return window.ProofOps.admin(D, head, esc); } }[S.route] || overview;
    $("#app").innerHTML = sidebar() + '<main class="main">' + v() + "</main>";
    var ta = $("#ed");
    if (ta) ta.addEventListener("input", function () {
      var cs = cur(), it = cs.items.filter(function (x) { return x.n === (parseInt(S.sub || "0", 10) || cs.items.filter(function (y) { return !y.decision; })[0].n); })[0] || cs.items[0];
      $("#checks").innerHTML = checksHtml(it, ta.value);
      var acc = $("[data-accept]"); if (acc) acc.disabled = !checksPass(it, ta.value) || !!itemBlock(me(), S.as, cs, it) || protectedItem(it);
      if ($("#serp")) { var p = S.posts[it.target.id]; $("#serp").innerHTML = serp(p, it.field === "title" ? ta.value : p.title, it.field === "meta._seo_description" ? ta.value : p.meta._seo_description); }
      if ($("#sr")) $("#sr").innerHTML = "<small>VoiceOver</small>“" + esc(ta.value) + ", image”";
    });
  }

  // ---------- events ----------
  document.addEventListener("click", function (e) {
    if (e.target.id === "undo") return undo();
    var t = e.target.closest("[data-accept],[data-reject],[data-set],[data-view],[data-reset],[data-restore],[data-mode],[data-copy]");
    if (!t) return;
    var cs = cur(), it = cs && (cs.items.filter(function (x) { return x.n === parseInt(S.sub || "0", 10); })[0] || cs.items.filter(function (x) { return !x.decision; })[0] || cs.items[0]);
    if (t.hasAttribute("data-accept")) return decide(cs, it, "accepted");
    if (t.hasAttribute("data-reject")) return decide(cs, it, "rejected", ($("#note") || {}).value || "");
    if (t.dataset.set) return setAction(cs, t.dataset.set);
    if (t.dataset.view) { S.view = t.dataset.view; return render(); }
    if (t.hasAttribute("data-reset")) { it.decision = null; it.note = ""; log("decision reset", { set: cs.id, item: it.n }); return render(); }
    if (t.hasAttribute("data-restore")) { it.after = it.claude_draft; it.edited = false; return render(); }
    if (t.dataset.mode) { if (me().roles.indexOf("editor") < 0) return toast("Only an editor can change the mode."); S.mode = t.dataset.mode; log("server mode set to " + S.mode); toast(S.mode === "read" ? "Read-only: Claude can audit but not propose or draft." : "Claude can propose again."); return render(); }
    if (t.hasAttribute("data-copy")) { try { navigator.clipboard.writeText($("#cfg").textContent); } catch (x) {} toast("Config copied."); }
  });
  document.addEventListener("change", function (e) {
    var t = e.target;
    if (t.id === "as") { S.as = t.value; toast("Now reviewing as " + me().name); return render(); }
    if (t.id === "pg") return go("site/" + t.value);
    if (t.dataset.protect) {
      var id = parseInt(t.dataset.protect, 10), i = S.policy.protected.indexOf(id);
      if (t.checked && i < 0) S.policy.protected.push(id); if (!t.checked && i >= 0) S.policy.protected.splice(i, 1);
      log((t.checked ? "protected " : "unprotected ") + S.posts[id].title); toast(t.checked ? "Protected. Claude can't propose edits to “" + S.posts[id].title + "”." : "Unprotected."); return render();
    }
    if (t.hasAttribute("data-max")) { S.policy.max_items = parseInt(t.value, 10); log("max edits per change set: " + t.value); return render(); }
  });
  document.addEventListener("input", function (e) { if (e.target.id === "pq") { sel = 0; fill(); } if (e.target.hasAttribute && e.target.hasAttribute("data-max")) $("#maxv").textContent = e.target.value; });
  var gk = false;
  document.addEventListener("keydown", function (e) {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); S.palette = !S.palette; S.help = false; overlay(); return; }
    if (S.palette) {
      var n = document.querySelectorAll("#pl li").length;
      if (e.key === "ArrowDown") { sel = (sel + 1) % n; fill(); e.preventDefault(); }
      if (e.key === "ArrowUp") { sel = (sel - 1 + n) % n; fill(); e.preventDefault(); }
      if (e.key === "Enter") { var li = document.querySelectorAll("#pl li")[sel]; if (li && li.dataset.h) { S.palette = false; overlay(); go(li.dataset.h); } }
      if (e.key === "Escape") { S.palette = false; overlay(); }
      return;
    }
    if (e.key === "Escape") { S.help = false; overlay(); if (document.activeElement) document.activeElement.blur(); return; }
    if (/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName)) { if (e.key === "Enter" && document.activeElement.id === "note") { e.preventDefault(); $("[data-reject]").click(); } return; }
    if (e.key === "?") { S.help = !S.help; overlay(); return; }
    if (e.key === "g") { gk = true; setTimeout(function () { gk = false; }, 900); return; }
    if (gk && e.key === "o") return go("overview");
    if (gk && e.key === "r") { var cs0 = S.sets[0], nx = cs0.items.filter(function (i) { return !i.decision; })[0] || cs0.items[0]; return go("review/" + cs0.id + "/" + nx.n); }
    if (S.route !== "review") return;
    var cs = cur(), n2 = parseInt(S.sub || "1", 10);
    if (e.key === "j") go("review/" + cs.id + "/" + Math.min(n2 + 1, cs.items.length));
    if (e.key === "k") go("review/" + cs.id + "/" + Math.max(n2 - 1, 1));
    if (e.key === "a" && $("[data-accept]") && !$("[data-accept]").disabled) $("[data-accept]").click();
    if (e.key === "r" && $("#note")) { e.preventDefault(); $("#note").focus(); }
    if (e.key === "e" && $("#ed") && !$("#ed").readOnly) { e.preventDefault(); $("#ed").focus(); }
  });
  window.addEventListener("hashchange", function () { parse(); render(); var b = $(".rv-body"); if (b) b.scrollTop = 0; });
  parse();
  render();
})();
