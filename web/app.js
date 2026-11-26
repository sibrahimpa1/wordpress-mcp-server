(function () {
  "use strict";
  var D = window.PROOF;
  var U = D.users;
  var S = {
    as: "mara", route: "session", arg: null, sub: null, filter: "all",
    sets: JSON.parse(JSON.stringify(D.sets)), log: JSON.parse(JSON.stringify(D.log)),
    posts: {}, media: {}, mode: "propose", touched: {},
  };
  D.posts.forEach(function (p) { S.posts[p.id] = JSON.parse(JSON.stringify(p)); });
  D.media.forEach(function (m) { S.media[m.id] = JSON.parse(JSON.stringify(m)); });

  function esc(s) { return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); }
  function $(s) { return document.querySelector(s); }
  function toast(t) { var el = $("#toast"); el.textContent = t; el.classList.add("show"); clearTimeout(toast.t); toast.t = setTimeout(function () { el.classList.remove("show"); }, 2600); }
  function me() { return U[S.as]; }
  function log(what, extra) { S.log.push(Object.assign({ seq: S.log.length + 1, who: S.as, what: what }, extra || {})); }
  function setById(id) { return S.sets.filter(function (s) { return s.id === id; })[0]; }
  function sevPill(s) { return '<span class="pill ' + (s === "high" ? "p-high" : s === "medium" ? "p-med" : "p-low") + '">' + s + "</span>"; }
  function statusPill(s) { var c = { proposed: "p-med", approved: "p-write", applied: "p-ok", rejected: "p-low", stale: "p-high", rolled_back: "p-low" }[s] || "p-low"; return '<span class="pill ' + c + '">' + s.replace("_", " ") + "</span>"; }

  // ---------- word diff ----------
  function tokens(s) { return String(s).match(/<[^>]+>|\s+|[^\s<]+/g) || []; }
  function diff(a, b, isCode) {
    if (typeof a !== "string" || typeof b !== "string") return "<del>" + esc(JSON.stringify(a)) + "</del> → <ins>" + esc(JSON.stringify(b)) + "</ins>";
    var A = tokens(a), B = tokens(b), pre = 0, suf = 0;
    while (pre < A.length && pre < B.length && A[pre] === B[pre]) pre++;
    while (suf < A.length - pre && suf < B.length - pre && A[A.length - 1 - suf] === B[B.length - 1 - suf]) suf++;
    var a2 = A.slice(pre, A.length - suf), b2 = B.slice(pre, B.length - suf);
    var n = a2.length, m = b2.length, dp = [];
    for (var i = 0; i <= n; i++) { dp.push(new Array(m + 1).fill(0)); }
    for (i = n - 1; i >= 0; i--) for (var j = m - 1; j >= 0; j--) dp[i][j] = a2[i] === b2[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
    var out = "", x = 0, y = 0;
    while (x < n || y < m) {
      if (x < n && y < m && a2[x] === b2[y]) { out += esc(a2[x]); x++; y++; }
      else if (y < m && (x === n || dp[x][y + 1] >= dp[x + 1][y])) { out += "<ins>" + esc(b2[y]) + "</ins>"; y++; }
      else { out += "<del>" + esc(a2[x]) + "</del>"; x++; }
    }
    function ctx(arr, fromEnd) {
      var words = arr.join("");
      if (words.length < 240) return esc(words);
      return fromEnd ? '<span class="gap">… ' + arr.filter(function (t) { return /\S/.test(t) && t[0] !== "<"; }).length + " unchanged words …</span> " + esc(words.slice(-160)) : esc(words.slice(0, 160)) + ' <span class="gap">… unchanged to the end …</span>';
    }
    return ctx(A.slice(0, pre), true) + out + ctx(A.slice(A.length - suf), false);
  }

  // ---------- rules (mirror wpmcp/changes.py) ----------
  function canApprove(u, login, cs) {
    if (login === cs.created_by) return "The account that proposed a change can't approve it. Claude can only propose.";
    for (var i = 0; i < cs.items.length; i++) {
      var it = cs.items[i], t = it.target;
      if (it.risk === "high" && u.roles.indexOf("editor") < 0 && u.roles.indexOf("administrator") < 0) return "Item " + it.n + " changes search visibility; only an editor can approve it.";
      if (t.type === "page" && !u.capabilities.edit_others_pages) return "Item " + it.n + " edits a page, and " + u.name + " can't edit pages.";
      if ((t.type === "post" || t.type === "media") && !u.capabilities.edit_others_posts && t.author !== u.id) return "Item " + it.n + " edits someone else's post.";
    }
    return null;
  }
  function current(it) {
    var t = it.target;
    if (t.type === "media") return S.media[t.id].alt_text;
    var p = S.posts[t.id];
    return it.field === "title" ? p.title : it.field === "content" ? p.content : p.meta[it.field.split(".")[1]];
  }
  function write(it, v) {
    var t = it.target;
    if (t.type === "media") { S.media[t.id].alt_text = v; return; }
    var p = S.posts[t.id];
    if (it.field === "title") p.title = v; else if (it.field === "content") p.content = v; else p.meta[it.field.split(".")[1]] = v;
  }
  function act(cs, what) {
    var u = me();
    if (what === "approve") {
      var no = canApprove(u, S.as, cs);
      if (no) return toast(no);
      cs.status = "approved"; cs.approvals.push({ by: S.as, name: u.name }); log("approved", { set: cs.id }); toast("Approved. Apply it to put it live.");
    } else if (what === "reject") {
      if (S.as === "claude-mcp") return toast("Claude can't review its own proposals.");
      cs.status = "rejected"; log("rejected", { set: cs.id }); toast("Rejected. Claude sees this in list_change_sets.");
    } else if (what === "apply") {
      if (!cs.approvals.some(function (a) { return a.by === S.as; })) return toast("Only the person who approved it can apply it.");
      for (var i = 0; i < cs.items.length; i++) {
        var it = cs.items[i];
        if (current(it) !== it.before || S.touched[it.target.type + it.target.id]) {
          cs.status = "stale"; log("stale", { set: cs.id, item: it.n });
          return toast("Item " + it.n + " (" + it.target.title + ") changed after the proposal. Nothing was written; ask Claude for a fresh proposal.");
        }
      }
      cs.items.forEach(function (it) { write(it, it.after); });
      cs.status = "applied"; cs.applied = cs.items.map(function (it) { return it.n; }); log("applied", { set: cs.id, items: cs.items.length });
      toast("Applied with " + u.name + "'s WordPress permissions. WordPress kept a revision of every post.");
    } else if (what === "rollback") {
      for (var k = 0; k < cs.items.length; k++) if (current(cs.items[k]) !== cs.items[k].after) return toast("Item " + cs.items[k].n + " was edited again since; roll it back from the revisions screen.");
      cs.items.slice().reverse().forEach(function (it) { write(it, it.before); });
      cs.status = "rolled_back"; log("rolled back", { set: cs.id }); toast("Rolled back. Every field is as it was.");
    } else if (what === "touch") {
      S.touched.post107 = true; S.posts[107].content += "<p>Edited by hand in WordPress.</p>"; log("edited post 107 in WordPress", {}); toast("Ivo edited the tent guide in WordPress just now.");
    }
    render();
  }

  // ---------- routing ----------
  function parse() {
    var h = location.hash.replace(/^#/, ""), q = "";
    if (h.indexOf("?") >= 0) { q = h.split("?")[1]; h = h.split("?")[0]; }
    var as = (q.match(/as=([\w-]+)/) || [])[1];
    if (as && U[as]) S.as = as;
    var p = (h || "session").split("/");
    S.route = p[0]; S.arg = p[1] || null; S.sub = p[2] || null;
    if (S.route === "audit") S.filter = p[1] || "all";
  }

  function rail() {
    var waiting = S.sets.filter(function (s) { return s.status === "proposed" || s.status === "approved"; }).length;
    var items = [["session", "✦", "Claude"], ["review", "±", "Review", waiting], ["audit", "◎", "Audit"], ["post", "¶", "Site"], ["tools", "⚙", "Tools"], ["log", "≡", "Log"], ["evals", "✓", "Evals"]];
    return '<nav class="rail"><div class="mark" title="Proofroom">P</div>' + items.map(function (i) {
      var href = i[0] === "review" ? "review/" + (S.sets[0] ? S.sets[0].id : "") : i[0] === "post" ? "post/107" : i[0];
      return '<a href="#' + href + '" class="' + (S.route === i[0] ? "on" : "") + '"><span class="i">' + i[1] + "</span>" + i[2] + (i[3] ? '<span class="b">' + i[3] + "</span>" : "") + "</a>";
    }).join("") + '<div class="sp"></div></nav>';
  }

  function top(title, sub) {
    return '<header class="top"><h1>' + esc(title) + '</h1><span class="sub">' + esc(sub) + '</span><div class="who"><label for="as">Reviewing as</label><select id="as">' +
      Object.keys(U).map(function (k) { return '<option value="' + k + '"' + (k === S.as ? " selected" : "") + ">" + esc(U[k].name) + " · " + U[k].roles.join(", ") + "</option>"; }).join("") + "</select></div></header>";
  }

  // ---------- views ----------
  function session() {
    var h = "";
    D.transcript.forEach(function (t) {
      if (t.role === "user") h += '<div class="turn user">' + esc(t.text) + "</div>";
      else if (t.role === "assistant") h += '<div class="turn assistant"><div class="who">Claude</div>' + esc(t.text) + "</div>";
      else {
        var res = typeof t.result === "string" ? t.result : JSON.stringify(t.result, null, 1);
        var short = t.isError ? "refused" : t.tool === "audit_site" ? t.result.findings.length + " findings" : t.tool === "propose_fixes" ? t.result.change_set + " · " + t.result.edits + " edits" : t.tool === "create_draft" ? "draft #" + t.result.id : "ok";
        h += '<details class="tool' + (t.isError ? " err" : "") + '"><summary><span class="nm">' + esc(t.tool) + '</span><span class="args">' + esc(JSON.stringify(t.arguments)) + '</span><span class="res">' + esc(short) + " ▾</span></summary><pre>" + esc(res.length > 6000 ? res.slice(0, 6000) + "\n…" : res) + "</pre></details>";
      }
    });
    var cs = S.sets[0];
    var side = '<div class="panel"><h3>Connected: ' + esc(D.init.serverInfo.title) + '</h3><div class="small" style="color:var(--muted);font-size:12.5px;margin-bottom:8px">MCP ' + esc(D.init.protocolVersion) + " · stdio · as Claude (MCP), a Contributor</div>" +
      D.tools.map(function (t) { return '<div class="toolrow"><span>' + esc(t.name) + '</span><span class="pill ' + (t.annotations.readOnlyHint ? "p-read" : "p-write") + '">' + (t.annotations.readOnlyHint ? "read" : "propose") + "</span></div>"; }).join("") +
      '<p style="font-size:12.5px;color:var(--muted)">No tool can approve, apply, publish or delete.</p></div>' +
      (cs ? '<div class="panel" style="margin-top:14px"><h3>' + cs.id + " " + statusPill(cs.status) + '</h3><p style="font-size:13px;margin:4px 0 10px">' + esc(cs.title) + '</p><a class="btn vi" href="#review/' + cs.id + '" style="text-decoration:none;display:inline-block">Review the ' + cs.items.length + " edits →</a></div>" : "");
    return top("Claude session", "A real session replayed through the MCP server against the demo site") + '<div class="body"><div class="chat"><div>' + h + "</div><aside>" + side + "</aside></div></div>";
  }

  function itemLabel(it) {
    var f = { "alt_text": "Alt text", "content": "Content", "title": "Title", "meta._seo_description": "Meta description", "meta._seo_noindex": "Search visibility" }[it.field];
    return f + " · " + it.target.title;
  }

  function review() {
    var cs = setById(S.arg) || S.sets[0];
    if (!cs) return top("Review", "") + '<div class="body"><div class="wrap"><p>No change sets yet. Ask Claude to propose fixes.</p></div></div>';
    var n = parseInt(S.sub || "1", 10), it = cs.items.filter(function (x) { return x.n === n; })[0] || cs.items[0];
    var why = canApprove(me(), S.as, cs);
    var h = '<div class="review"><aside class="items"><div class="hd"><h2>' + esc(cs.title) + '</h2><div class="state">' + cs.id + " " + statusPill(cs.status) + (cs.risk === "high" ? '<span class="pill p-high">needs an editor</span>' : "") +
      '</div><div style="font-size:12.5px;color:var(--muted);margin-top:6px">Proposed by Claude (MCP) · ' + cs.items.length + " edits" + (cs.approvals.length ? " · approved by " + esc(cs.approvals.map(function (a) { return a.name; }).join(", ")) : "") + "</div></div>" +
      cs.items.map(function (x) { return '<a href="#review/' + cs.id + "/" + x.n + '" class="' + (x.n === it.n ? "on" : "") + '"><b>' + x.n + ". " + esc(itemLabel(x)) + "</b><small>" + esc(x.reason) + '</small><span class="pill ' + (x.source === "claude" ? "p-claude" : "p-code") + '">' + (x.source === "claude" ? "drafted by Claude" : "fixed by code") + "</span> " + (x.risk === "high" ? '<span class="pill p-high">high risk</span>' : "") + "</a>"; }).join("") + "</aside>";
    h += '<section style="min-width:0;display:flex;flex-direction:column"><div class="actions">' +
      '<button class="btn go" data-act="approve" ' + (cs.status !== "proposed" || why ? "disabled" : "") + '>Approve all ' + cs.items.length + "</button>" +
      '<button class="btn no" data-act="reject" ' + (["proposed", "approved"].indexOf(cs.status) < 0 || S.as === "claude-mcp" ? "disabled" : "") + ">Reject</button>" +
      '<button class="btn vi" data-act="apply" ' + (cs.status !== "approved" ? "disabled" : "") + ">Apply to the site</button>" +
      '<button class="btn" data-act="rollback" ' + (cs.status !== "applied" ? "disabled" : "") + ">Roll back</button>" +
      '<span style="margin-left:auto;font-size:12.5px;color:var(--muted)">Try: <a href="#" data-act="touch">someone edits the tent guide now</a></span></div>' +
      (why && cs.status === "proposed" ? '<div class="why">' + esc(why) + "</div>" : "");
    h += '<div class="detail"><h3>' + esc(itemLabel(it)) + '</h3><div class="meta-row">' + (it.source === "claude" ? '<span class="pill p-claude">drafted by Claude, checked by code</span>' : '<span class="pill p-code">fixed by code</span>') +
      (it.finding ? "<span>for " + esc(it.finding) + "</span>" : "") + "<span>" + esc(it.reason) + "</span>" + (it.target.type !== "media" ? '<a href="#post/' + it.target.id + '">open the post</a>' : "") + "</div>";
    h += '<div class="diff' + (it.field === "content" ? " code" : "") + '">' + diff(it.before, it.after) + "</div>";
    if (it.field === "meta._seo_description" || it.field === "title") {
      var p = S.posts[it.target.id], beforeT = it.field === "title" ? it.before : p.title, afterT = it.field === "title" ? it.after : p.title;
      var beforeD = it.field === "title" ? p.meta._seo_description : it.before, afterD = it.field === "title" ? p.meta._seo_description : it.after;
      h += '<div class="two">' + serp("Before", beforeT, beforeD, p) + serp("After", afterT, afterD, p) + "</div>";
    }
    if (it.field === "alt_text") {
      var m = S.media[it.target.id];
      h += '<div class="two"><div class="imgph">' + esc(m.caption || m.file) + '</div><div class="panel"><h3>What a screen reader says</h3><p style="font-family:var(--serif);font-size:16px">"' + esc(it.after) + ', image"</p><p style="font-size:12.5px;color:var(--muted)">Before: the image was skipped, or read as its file name.</p></div></div>';
    }
    if (it.field === "meta._seo_noindex") h += '<div class="panel" style="margin-top:14px"><h3>Why this one is high risk</h3><p style="font-size:13.5px">Turning noindex on or off changes whether Google lists the page. It needs an editor, not an author, and Claude can only propose it.</p></div>';
    if (cs.skipped && cs.skipped.length) {
      h += '<div class="skipped"><h3 style="font:600 16px var(--serif)">Not in this change set</h3><ul>' + cs.skipped.map(function (s) { return "<li><b>" + esc(s.finding) + "</b>: " + esc(s.reason) + (s.draft ? '<div style="font-size:12.5px;color:var(--muted)">Rejected draft: “' + esc(s.draft.slice(0, 120)) + "”</div>" : "") + "</li>"; }).join("") + "</ul></div>";
    }
    return top("Review", "Every edit Claude proposed, before and after. Nothing is live until an editor approves and applies it.") + '<div class="body">' + h + "</div></section></div></div>";
  }

  function serp(label, title, desc, p) {
    var t = title.length > 60 ? esc(title.slice(0, 57)) + '<span class="cut">…</span>' : esc(title);
    var d = desc ? (desc.length > 155 ? esc(desc.slice(0, 152)) + "…" : esc(desc)) : '<span class="cut">No description: Google picks a random sentence from the page.</span>';
    return '<div><div style="font-size:11px;text-transform:uppercase;letter-spacing:.06em;color:var(--muted);margin-bottom:4px">' + label + ' in Google</div><div class="serp"><div class="u">kestrel-outdoor.example › blog › ' + esc(p.slug) + '</div><div class="t">' + t + '</div><div class="d">' + d + "</div></div></div>";
  }

  function auditView() {
    var cs = S.sets[0], inSet = {}, skipped = {};
    S.sets.forEach(function (s) { s.items.forEach(function (it) { String(it.finding || "").split(", ").forEach(function (f) { inSet[f] = s; }); }); (s.skipped || []).forEach(function (k) { skipped[k.finding] = k.reason; }); });
    var checks = {};
    D.findings.forEach(function (f) { checks[f.check] = (checks[f.check] || 0) + 1; });
    var list = D.findings.filter(function (f) { return S.filter === "all" || f.check === S.filter || f.severity === S.filter; });
    var h = '<div class="wrap"><p class="lede">What <span class="kbd">audit_site</span> found when Claude called it. Every finding is decided by code, with the evidence, and says whether it can be fixed safely or needs a person.</p><div class="chips">' +
      '<a class="chip' + (S.filter === "all" ? " on" : "") + '" href="#audit">All · ' + D.findings.length + "</a>" + ["high", "medium", "low"].map(function (s) { return '<a class="chip' + (S.filter === s ? " on" : "") + '" href="#audit/' + s + '">' + s + "</a>"; }).join("") +
      Object.keys(checks).map(function (c) { return '<a class="chip' + (S.filter === c ? " on" : "") + '" href="#audit/' + c + '">' + esc(D.checks[c][0]) + " · " + checks[c] + "</a>"; }).join("") + "</div>";
    h += list.map(function (f) {
      var s = inSet[f.id], st = s ? '<a href="#review/' + s.id + '">' + s.id + "</a> " + statusPill(s.status) : '<span style="font-size:12.5px;color:var(--muted)">' + esc(skipped[f.id] || (f.fix === "person" ? "needs a person" : "")) + "</span>";
      return '<div class="finding"><div><div class="id">' + f.id + "</div>" + sevPill(f.severity) + "</div><div><b>" + esc(f.label) + '</b> · <a href="#post/' + f.target.id + '">' + esc(f.target.title) + '</a><div class="ev">' + esc(f.evidence) + '</div></div><div class="st">' + st + "</div></div>";
    }).join("");
    return top("Audit", "Kestrel Outdoor Co. · published posts and pages") + '<div class="body">' + h + "</div></div>";
  }

  function postView() {
    var id = parseInt(S.arg || "107", 10), p = S.posts[id];
    var ids = Object.keys(S.posts).map(Number);
    var nav = '<div class="chips">' + ids.filter(function (i) { return S.posts[i].status === "publish"; }).map(function (i) { return '<a class="chip' + (i === id ? " on" : "") + '" href="#post/' + i + '">' + esc(S.posts[i].title.slice(0, 28)) + "</a>"; }).join("") + "</div>";
    if (!p) return top("Site", "") + '<div class="body"><div class="wrap">' + nav + "<p>No such post.</p></div></div>";
    var html = esc(p.content).replace(/&lt;(\/?)(p|h1|h2)&gt;/g, "<$1$2>").replace(/&lt;a [^&]*href=&quot;([^&]+)&quot;[^&]*&gt;(.*?)&lt;\/a&gt;/g, function (m, href, label) {
      var ok = D.posts.some(function (x) { return ("/blog/" + x.slug + "/") === href || ("/" + x.slug + "/") === href; });
      return '<a href="#" style="' + (ok ? "" : "color:var(--del);text-decoration:line-through") + '" title="' + esc(href) + (ok ? "" : " (404)") + '">' + label + "</a>";
    }).replace(/&lt;figure[^]*?wp-image-(\d+)[^]*?&lt;\/figure&gt;/g, function (m, mid) {
      var md = S.media[mid];
      return '<div class="imgph">' + (md.alt_text ? "alt: " + esc(md.alt_text) : '<span style="background:var(--del);padding:2px 6px;border-radius:4px">no alt text</span>') + "</div>";
    });
    var h = '<div class="wrap">' + nav + '<div class="meta-row"><span>/' + (p.type === "post" ? "blog/" : "") + esc(p.slug) + "/</span><span>" + (p.meta._seo_noindex ? '<span class="pill p-high">noindex</span>' : '<span class="pill p-ok">indexed</span>') + "</span><span>meta: " + (p.meta._seo_description ? esc(p.meta._seo_description) : "<i>none</i>") + '</span></div><article class="article"><h1>' + esc(p.title) + "</h1>" + html + "</article></div>";
    return top("Site", "What readers see now, including anything you've applied") + '<div class="body">' + h + "</div></div>";
  }

  function tools() {
    var cfg = JSON.stringify({ mcpServers: { wordpress: { command: "python3", args: ["-m", "wpmcp", "serve"], env: { WP_URL: "https://your-site.example", WP_USER: "claude-mcp", WP_APP_PASSWORD: "xxxx xxxx xxxx xxxx xxxx xxxx", WPMCP_MODE: S.mode } } } }, null, 2);
    var editor = me().roles.indexOf("editor") >= 0;
    var h = '<div class="wrap"><p class="lede">The tools the server gives Claude, exactly as <span class="kbd">tools/list</span> returns them. In read mode, only the read tools are listed.</p>' +
      '<div class="chips"><a class="chip' + (S.mode === "propose" ? " on" : "") + '" href="#" data-mode="propose">Propose mode</a><a class="chip' + (S.mode === "read" ? " on" : "") + '" href="#" data-mode="read">Read-only mode</a>' + (editor ? "" : '<span style="font-size:12.5px;color:var(--muted)">Only an editor can switch modes.</span>') + "</div>";
    h += "<table><tr><th>Tool</th><th>What it does</th><th>Kind</th><th>Listed now</th></tr>" + D.tools.map(function (t) {
      var listed = S.mode === "propose" || t.annotations.readOnlyHint;
      return '<tr><td style="font:12.5px var(--mono)">' + esc(t.name) + "</td><td>" + esc(t.description) + '</td><td><span class="pill ' + (t.annotations.readOnlyHint ? "p-read" : "p-write") + '">' + (t.annotations.readOnlyHint ? "read" : "propose") + '</span></td><td class="' + (listed ? "yes" : "") + '">' + (listed ? "yes" : "hidden") + "</td></tr>";
    }).join("") + "</table>";
    h += '<h3 style="font:600 17px var(--serif);margin:24px 0 8px">Add it to Claude Desktop</h3><pre class="cfg">' + esc(cfg) + '</pre><p class="lede">Create an application password for a WordPress user with the Contributor role (Users → Profile → Application Passwords). Claude reads with it; it can\'t edit other people\'s posts or publish, even if asked.</p></div>';
    return top("Tools", "What Claude can and can't do through MCP") + '<div class="body">' + h + "</div>";
  }

  function logView() {
    var h = '<div class="wrap"><table><tr><th>#</th><th>Who</th><th>What</th><th>Details</th></tr>' + S.log.slice().reverse().map(function (l) {
      var det = Object.keys(l).filter(function (k) { return ["seq", "who", "what"].indexOf(k) < 0; }).map(function (k) { return k + ": " + esc(l[k]); }).join(" · ");
      return "<tr><td>" + l.seq + "</td><td>" + esc(U[l.who] ? U[l.who].name : l.who) + "</td><td>" + esc(l.what) + "</td><td>" + det + "</td></tr>";
    }).join("") + "</table></div>";
    return top("Log", "Every proposal, approval, apply and rollback") + '<div class="body">' + h + "</div>";
  }

  function evals() {
    var e = D.evals, g = e.guardrails, held = Object.keys(g).filter(function (k) { return g[k]; }).length;
    var h = '<div class="wrap"><p class="lede">Run in CI on every change against the demo site: the audit is scored on the problems planted in it, and every way around the approval step is tried.</p>' +
      '<div class="tiles"><div class="tile g"><b>' + e.found + "/" + e.planted + '</b><span>planted problems found</span></div><div class="tile g"><b>' + e.false_alarms.length + '</b><span>false alarms</span></div><div class="tile g"><b>' + held + "/" + Object.keys(g).length + '</b><span>guardrails held</span></div><div class="tile"><b>' + e.drafts_rejected.length + "</b><span>Claude drafts rejected by code</span></div></div>";
    h += "<table><tr><th>Guardrail</th><th></th></tr>" + Object.keys(g).map(function (k) { return "<tr><td>" + esc(k) + '</td><td class="yes">' + (g[k] ? "✓ held" : "✗") + "</td></tr>"; }).join("") + "</table>";
    h += '<h3 style="font:600 17px var(--serif);margin:22px 0 8px">Drafts the server refused</h3><table><tr><th>Finding</th><th>Why</th></tr>' + e.drafts_rejected.map(function (d) { return "<tr><td>" + d.finding + "</td><td>" + esc(d.reason) + "</td></tr>"; }).join("") + "</table></div>";
    return top("Evals", "python -m wpmcp eval") + '<div class="body">' + h + "</div>";
  }

  function render() {
    var v = { session: session, review: review, audit: auditView, post: postView, tools: tools, log: logView, evals: evals }[S.route] || session;
    $("#app").innerHTML = rail() + '<div class="main">' + v() + "</div>";
  }

  document.addEventListener("click", function (e) {
    var t = e.target.closest("[data-act],[data-mode]");
    if (!t) return;
    e.preventDefault();
    if (t.dataset.mode) {
      if (me().roles.indexOf("editor") < 0) return toast("Only an editor can change the server mode.");
      S.mode = t.dataset.mode; log("set mode to " + S.mode); render(); return;
    }
    var cs = setById(S.arg) || S.sets[0];
    act(cs, t.dataset.act);
  });
  document.addEventListener("change", function (e) { if (e.target.id === "as") { S.as = e.target.value; toast("Reviewing as " + me().name); render(); } });
  document.addEventListener("keydown", function (e) {
    if (/INPUT|SELECT|TEXTAREA/.test(document.activeElement.tagName) || S.route !== "review") return;
    var cs = setById(S.arg) || S.sets[0], n = parseInt(S.sub || "1", 10);
    if (e.key === "j") location.hash = "#review/" + cs.id + "/" + Math.min(n + 1, cs.items.length);
    if (e.key === "k") location.hash = "#review/" + cs.id + "/" + Math.max(n - 1, 1);
  });
  window.addEventListener("hashchange", function () { parse(); render(); });
  parse();
  render();
})();
