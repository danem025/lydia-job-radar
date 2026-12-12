// Refresh button: triggers a GitHub Actions run (and reports the latest run's status).
// Needs two settings in Cloudflare Pages: GITHUB_TOKEN (fine-grained token, Actions: read & write on the repo) and optional GITHUB_REPO.
// The site sits behind Cloudflare Access, so only the allowed emails can call this.

const TARGETS = {
  jobs:        { wf: "daily.yml",    inputs: { mode: "jobs" } },
  news:        { wf: "daily.yml",    inputs: { mode: "news" } },
  hiring:      { wf: "hiring.yml",   inputs: {} },
  companies:   { wf: "discover.yml", inputs: { mode: "expand", budget_usd: "1.5" } },
  headhunters: { wf: "discover.yml", inputs: { mode: "headhunters", budget_usd: "1.0" } },
};
const COOLDOWN_MIN = 10;

const json = (o, s = 200) => new Response(JSON.stringify(o), { status: s, headers: { "content-type": "application/json", "cache-control": "no-store" } });
const gh = (env, path, init = {}) => fetch(`https://api.github.com/repos/${env.GITHUB_REPO || "danem025/lydia-job-radar"}/${path}`, {
  ...init, headers: { authorization: `Bearer ${env.GITHUB_TOKEN}`, accept: "application/vnd.github+json", "user-agent": "lydia-job-radar", "x-github-api-version": "2022-11-28", ...(init.headers || {}) },
});

export async function onRequestGet({ env, request }) {
  if (!env.GITHUB_TOKEN) return json({ configured: false });
  const t = TARGETS[new URL(request.url).searchParams.get("target")];
  if (!t) return json({ error: "unknown target" }, 400);
  const r = await gh(env, `actions/workflows/${t.wf}/runs?per_page=1`);
  if (!r.ok) return json({ configured: true, error: `GitHub ${r.status}` }, 502);
  const run = ((await r.json()).workflow_runs || [])[0];
  return json({ configured: true, run: run ? { status: run.status, conclusion: run.conclusion, started: run.run_started_at, updated: run.updated_at } : null });
}

export async function onRequestPost({ env, request }) {
  if (!env.GITHUB_TOKEN) return json({ error: "not_configured" }, 503);
  let body; try { body = await request.json(); } catch { return json({ error: "bad json" }, 400); }
  const t = TARGETS[body && body.target];
  if (!t) return json({ error: "unknown target" }, 400);
  if (env.TRACK) {  // cooldown, so nobody burns Apify credit or Actions minutes by double clicking
    const k = "refresh:" + body.target, last = +(await env.TRACK.get(k)) || 0;
    const wait = COOLDOWN_MIN * 60000 - (Date.now() - last);
    if (wait > 0) return json({ error: "cooldown", minutes: Math.ceil(wait / 60000) }, 429);
    await env.TRACK.put(k, String(Date.now()), { expirationTtl: 3600 });
  }
  const r = await gh(env, `actions/workflows/${t.wf}/dispatches`, { method: "POST", body: JSON.stringify({ ref: "main", inputs: t.inputs }) });
  if (!r.ok) return json({ error: `GitHub ${r.status}`, detail: (await r.text()).slice(0, 200) }, 502);
  return json({ ok: true, by: request.headers.get("cf-access-authenticated-user-email") || "" });
}
