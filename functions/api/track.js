// Shared tracking (status, notes, follow-ups, saved radar items).
// Stored in a Cloudflare KV namespace bound as TRACK.
// The site sits behind Cloudflare Access, so only allowed emails reach this.

const KEY = "tracking";

export async function onRequestGet({ env }) {
  if (!env.TRACK) return new Response("KV not bound", { status: 503 });
  const data = (await env.TRACK.get(KEY)) || "{}";
  return new Response(data, { headers: { "content-type": "application/json", "cache-control": "no-store" } });
}

export async function onRequestPost({ env, request }) {
  if (!env.TRACK) return new Response("KV not bound", { status: 503 });
  let body;
  try { body = await request.json(); } catch { return new Response("Bad JSON", { status: 400 }); }
  if (!body || typeof body.key !== "string") return new Response("Missing key", { status: 400 });
  const data = JSON.parse((await env.TRACK.get(KEY)) || "{}");
  if (body.value === null) delete data[body.key];
  else data[body.key] = { ...body.value, by: request.headers.get("cf-access-authenticated-user-email") || "", at: new Date().toISOString() };
  await env.TRACK.put(KEY, JSON.stringify(data));
  return new Response(JSON.stringify({ ok: true }), { headers: { "content-type": "application/json" } });
}
