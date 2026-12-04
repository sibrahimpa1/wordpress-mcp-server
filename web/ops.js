/* Delivery and Admin pages. Built from the Python service run in wpmcp/service.py (demo_run):
   the scheduled apply, the write window, retries, verify and revert, nightly audits, jobs and the
   audit chain. */
window.ProofOps = (function () {
  var FIELD = { alt_text: "Alt text", content: "Content", title: "Title", "meta._seo_description": "Meta description", "meta._seo_noindex": "Search visibility" };
  function delivery(D, head, esc) {
    var V = D.svc, it = V.items, ok = it.filter(function (x) { return x.applied; }).length, rev = it.filter(function (x) { return x.verify && !x.verify.ok; });
    var win = V.settings.write_window, wait = Math.round(V.cs.queued.delay / 360) / 10;
    var out = head("Delivery", "What happened after Mara approved " + esc(V.cs.id) + ": the edits waited for the evening write window, each was written on its own job with her WordPress credentials, then read back. One that WordPress changed on save was reverted alone.");
    out += '<div class="scroll"><div class="pad"><div class="kpis k5">' + [[ok, "edits live and verified"], [rev.length, "reverted by verify"], [it.filter(function (x) { return x.decision === "rejected"; }).length, "rejected, never written"], [wait + " h", "held for the write window"], [V.health.length > 1 ? V.health[0].score + " → " + V.health[1].score : "", "site health, night after"]].map(function (k) {
      return '<div class="card kpi"><b>' + esc(k[0]) + "</b><span>" + esc(k[1]) + "</span></div>";
    }).join("") + "</div>";
    out += '<div class="card"><table class="dl"><tr><th>#</th><th>Edit</th><th>Decision</th><th>Written</th><th>Read back</th></tr>' + it.map(function (x) {
      var d = x.decision === "rejected" ? '<span class="tag bad">rejected</span>' : x.edited ? '<span class="tag warn">rewritten by Mara</span>' : '<span class="tag ok">accepted</span>';
      var w = x.written ? esc(x.written) + (x.attempts > 1 ? ' <span class="tag warn">attempt ' + x.attempts + "</span>" : "") : '<span class="muted">·</span>';
      var v = !x.verify ? '<span class="muted">·</span>' : x.verify.ok ? '<span class="tag ok">matches</span>' : '<span class="tag bad">reverted</span><div class="small muted">Stored: “' + esc(x.verify.stored) + "”</div>";
      return "<tr><td class=\"muted\">" + x.n + "</td><td><b>" + esc(FIELD[x.field] || x.field) + "</b> · " + esc(x.title) + (x.error ? '<div class="small muted">First try: ' + esc(x.error) + "</div>" : "") + (x.note ? '<div class="small muted">Note to Claude: ' + esc(x.note) + "</div>" : "") + "</td><td>" + d + "</td><td>" + w + "</td><td>" + v + "</td></tr>";
    }).join("") + "</table></div>";
    out += '<div class="grid2 g2"><div class="card p"><div class="lbl">Why item ' + (rev[0] ? rev[0].n : "") + ' came back</div><p class="small">An SEO plugin trims meta descriptions longer than 105 characters when a post is saved. The approved text was 110. WordPress accepted the write and stored a shorter, cut-off version, so the read-back didn’t match what Mara approved. The service put the old value back on that post only and told the team in Slack; the other edits stayed live.</p>' + (V.slack.length ? '<div class="slack">' + V.slack.map(function (t) { return "<div>" + esc(t) + "</div>"; }).join("") + "</div>" : "") + "</div>";
    out += '<div class="card p"><div class="lbl">Nightly audit</div><table><tr><th>Night</th><th>Health</th><th>Findings</th><th>New</th><th>Fixed</th></tr>' + V.health.map(function (x) { return "<tr><td>" + esc(x.day) + "</td><td><b>" + x.score + "</b></td><td>" + x.findings + "</td><td>" + x.new + "</td><td>" + x.fixed + "</td></tr>"; }).join("") + '</table><p class="small muted">Write window ' + win[0] + ":00–" + win[1] + ":00 UTC, set by the admin. Writes outside it wait; a WordPress 503 or 429 retries with backoff, and the job key (change set, edit, approved text) means a retry never writes twice.</p></div></div></div></div>";
    return out;
  }
  function admin(D, head, esc) {
    var V = D.svc, R = V.roles, ref = V.audit.filter(function (e) { return e.action === "refused"; }).length;
    var out = head("Admin", "Every write, read-back, rollback, audit and notice is a background job with an idempotency key. Every action, and every refusal, is in a hash-chained audit log.");
    out += '<div class="scroll"><div class="pad"><div class="kpis k5">' + [[V.counts.done || 0, "jobs done"], [V.notable.filter(function (j) { return j.attempts > 1; }).length, "recovered on retry"], [V.counts.dead || 0, "in the error queue"], [ref, "refused by role"], [V.verify.ok ? "intact" : "broken", "audit chain"]].map(function (k, i) {
      return '<div class="card kpi"><b' + (i === 4 ? ' class="' + (V.verify.ok ? "okc" : "badc") + '"' : "") + ">" + esc(k[0]) + "</b><span>" + esc(k[1]) + "</span></div>";
    }).join("") + "</div>";
    out += '<div class="grid2 g2"><div class="card p"><div class="lbl">Jobs</div><table><tr><th>Kind</th><th class="n">Done</th><th class="n">Retried</th></tr>' + V.kinds.map(function (k) { return "<tr><td><code>" + esc(k.kind) + '</code></td><td class="n">' + k.done + '</td><td class="n">' + (k.retried || "·") + "</td></tr>"; }).join("") + "</table>" +
      V.notable.map(function (j) { return '<div class="jr"><code>#' + j.id + " " + esc(j.kind) + '</code> <span class="tag ' + (j.status === "done" ? "ok" : "bad") + '">' + (j.status === "done" ? "done on attempt " + j.attempts : esc(j.status)) + '</span><div class="small muted">' + "queued " + esc(j.at) + " · first try: " + esc(j.error) + "</div></div>"; }).join("") + "</div>";
    out += '<div class="card p"><div class="lbl">Who may do what</div><table><tr><th>Permission</th>' + R.roles.map(function (r) { return '<th class="c">' + esc(r) + "</th>"; }).join("") + "</tr>" + Object.keys(R.actions).map(function (p) {
      return "<tr><td><code>" + esc(p) + "</code></td>" + R.actions[p].map(function (x) { return '<td class="c">' + (x ? '<span class="okc">●</span>' : '<span class="muted">·</span>') + "</td>"; }).join("") + "</tr>";
    }).join("") + '</table><p class="small muted">WordPress still decides what each person may edit: writes use the approver’s own application password. The agent’s account is a Contributor.</p><div class="lbl" style="margin-top:12px">Integrations</div><table>' + V.integrations.map(function (a) { return "<tr><td><b>" + esc(a.name) + '</b></td><td><span class="tag code">' + esc(a.mode) + '</span></td><td class="n">' + a.calls + '</td><td class="small muted">' + esc(a.env.join(" ")) + "</td></tr>"; }).join("") + "</table></div></div>";
    out += '<div class="card p g2"><div class="lbl">Audit log, newest first</div>' + V.audit.slice(0, 14).map(function (e) {
      var d = e.detail || {}, x = d.why || d.note || (d.items != null ? d.items + " edits" + (d.wait_s ? ", wait " + Math.round(d.wait_s / 60) + " min" : "") : "") || (d.reverted ? "reverted " + d.reverted.join(", ") : "") || (d.to != null ? JSON.stringify(d.to) : "") || (d.item != null ? "item " + d.item : "");
      return '<div class="ar"><span class="muted">' + esc(e.at) + '</span><code class="' + (e.action === "refused" ? "badc" : "") + '">' + esc(e.action) + "</code><span>" + esc(e.actor) + ' <span class="muted">' + esc(e.target || "") + "</span>" + (x ? '<div class="small muted">' + esc(String(x).slice(0, 130)) + "</div>" : "") + '</span><code class="muted">' + esc(e.hash) + "</code></div>";
    }).join("") + "</div>";
    out += '<div class="card p g2"><div class="lbl">Structured logs</div><pre class="logs">' + V.logs.map(function (l) { return esc(JSON.stringify(l)); }).join("\n") + "</pre></div></div></div>";
    return out;
  }
  return { delivery: delivery, admin: admin };
})();
