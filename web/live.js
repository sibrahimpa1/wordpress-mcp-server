/* The desk against the service API (wpmcp/api.py). Same operations as demo.js. The token stays in
   this tab's session storage and is only ever sent to this origin. */
const Desk = (function () {
  "use strict";
  let S = null;
  const token = () => sessionStorage.getItem("proofroom-token");
  async function call(method, path, body) {
    const r = await fetch("/api" + path, { method, headers: Object.assign({ Authorization: "Bearer " + token() }, body ? { "Content-Type": "application/json" } : {}), body: body ? JSON.stringify(body) : undefined });
    const data = await r.json().catch(() => ({}));
    if (r.status === 401) { sessionStorage.removeItem("proofroom-token"); const e = new Error("Sign in with your API token."); e.auth = true; throw e; }
    if (!r.ok) throw new Error(typeof data.detail === "string" ? data.detail : "The request was refused.");
    return data;
  }
  const cs = (id) => "/changesets/" + encodeURIComponent(id);
  /* how often the text shown on this page has been changed; the service refuses a decision on older text */
  const rev = (id, n) => S.sets.find((s) => s.id === id).items.filter((i) => !n || i.n === n).reduce((t, i) => t + (i.rev || 0), 0);
  const act = {
    decide: (id, n, decision, note) => call("POST", `${cs(id)}/items/${n}`, { decision, note, rev: rev(id, n) }),
    revise: (id, n, text, seen) => call("POST", `${cs(id)}/items/${n}`, { text, rev: seen }),
    settle: (id, n, choices) => call("POST", `${cs(id)}/items/${n}`, { choices }),
    approve: (id) => call("POST", cs(id) + "/approve", { rev: rev(id) }), reject: (id) => call("POST", cs(id) + "/reject", {}),
    reopen: (id) => call("POST", cs(id) + "/reopen", {}), merge: (id) => call("POST", cs(id) + "/merge", {}),
    followUp: async (id) => (await call("POST", cs(id) + "/follow_up", {})).id,
    release: async (sets, now) => (await call("POST", "/releases", { sets, now })).release,
    cancel: (id) => call("POST", `/releases/${id}/cancel`, {}), rollback: (id) => call("POST", cs(id) + "/rollback", {}),
    rule: (r) => call("POST", "/rules", r), unrule: (id) => call("DELETE", "/rules/" + encodeURIComponent(id)),
    policy: (p) => call("PUT", "/policy", p), setting: (k, value) => call("PUT", "/settings/" + k, { value }),
    quarantine: async (id, what) => { const r = await call("POST", `/quarantine/${id}/${what}`, {}); return what === "remove" ? r.id : null; },
    replay: (seq) => call("POST", `/calls/${seq}/replay`, {}), job: (id, what) => call("POST", `/errors/${id}/${what}`, {}),
  };
  function live(it) {
    if (it.target.type === "media") return (S.media.find((m) => m.id === it.target.id) || { alt_text: it.before }).alt_text;
    const p = S.posts.concat(S.pages).find((x) => x.id === it.target.id), f = it.field;
    return !p ? it.before : f === "title" || f === "content" ? p[f].raw : p.meta[f.split(".")[1]];
  }
  return {
    load: async () => { if (!token()) { const e = new Error(""); e.auth = true; throw e; } S = await call("GET", "/state"); S.year = new Date(S.now * 1000).getUTCFullYear(); return S; },
    can: (p) => !!S.can[p], live,
    windowWait: () => { const h = (S.now % 86400) / 3600, w = S.settings.write_window; return h >= w[0] && h < w[1] ? 0 : ((w[0] - h + 24) % 24) * 3600; },
    act: (name, ...a) => act[name](...a),
    signIn: (t) => sessionStorage.setItem("proofroom-token", t), signOut: () => sessionStorage.removeItem("proofroom-token"),
  };
})();
