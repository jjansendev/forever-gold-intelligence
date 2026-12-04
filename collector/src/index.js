// Gold Intel shared-sales collector: a Cloudflare Worker with a D1 database (schema.sql).
//
//   POST /v1/register        -> { install, token }   a random install id and its signed token
//   POST /v1/sales           (Authorization: Bearer <token>) body { v: 1, rows: [[market, item, day, units, gross], ...] }
//                            -> { accepted, rejected, reasons }  each row replaces that install's row
//   GET  /v1/sales/<market>?days=14
//                            -> { market, min_contributors, generated_at, rows: [[item, day, contributors, units,
//                                 median_unit, low_unit, high_unit], ...] }
//   GET  /v1/health          -> { ok: true, format: 1 }
//
// What is stored: per install (a random id, no account, no name), per house, item and UTC day, the units sold
// and the gross copper. Caller IP addresses are never stored (registrations are counted per HMAC of the IP).
// What is published: per house, item and day, only when MIN_CONTRIBUTORS or more installs sold it: how many
// installs, the units they sold together (a floor of the market's sales, not its total), and the median,
// lowest and highest of the installs' average unit prices (one vote per install, so one big seller can't
// move the price).

export const FORMAT = 1;
const DAY_MS = 86_400_000;
const MARKET_RE = /^forever\.(us|eu|kr|tw)\.(pvp|pve|hc|hardcore|sod|era)\.(alliance|horde|neutral)$/;
const ITEM_RE = /^[0-9]{1,9}$/;
const MAX_BODY = 512 * 1024;
const MAX_ROWS = 5000;
const MAX_UNITS = 100_000;          // per install per item per day
const MAX_UNIT_PRICE = 10_000_000_000; // 1,000,000g in copper

const json = (obj, status = 200, extra = {}) =>
  new Response(JSON.stringify(obj), {
    status,
    headers: { "content-type": "application/json; charset=utf-8", "access-control-allow-origin": "*", ...extra },
  });

const num = (v, d) => { const n = Number(v); return Number.isFinite(n) ? n : d; };
const today = (now) => Math.floor(now / DAY_MS);

async function hmacHex(key, text) {
  if (!key) throw new Error("TOKEN_KEY is not set (npx wrangler secret put TOKEN_KEY)");
  const k = await crypto.subtle.importKey("raw", new TextEncoder().encode(key), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const sig = await crypto.subtle.sign("HMAC", k, new TextEncoder().encode(text));
  return [...new Uint8Array(sig)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

export async function makeToken(env, install) { return install + "." + (await hmacHex(env.TOKEN_KEY, "install:" + install)); }

export async function checkToken(env, header) {
  const m = /^Bearer ([0-9a-f-]{36})\.([0-9a-f]{64})$/.exec(header || "");
  if (!m) return null;
  const want = await hmacHex(env.TOKEN_KEY, "install:" + m[1]);
  // constant-time compare
  let diff = want.length ^ m[2].length;
  for (let i = 0; i < want.length; i++) diff |= want.charCodeAt(i) ^ m[2].charCodeAt(i % m[2].length);
  return diff === 0 ? m[1] : null;
}

// One uploaded row -> a clean row or a reason it was refused
export function checkRow(r, now) {
  if (!Array.isArray(r) || r.length !== 5) return { why: "shape" };
  const [market, item, day, units, gross] = r;
  if (typeof market !== "string" || !MARKET_RE.test(market)) return { why: "market" };
  const key = String(item);
  if (!ITEM_RE.test(key) || key === "0") return { why: "item" };
  const t = today(now);
  if (!Number.isInteger(day) || day > t || day < t - 30) return { why: "day" };
  if (!Number.isInteger(units) || units < 1 || units > MAX_UNITS) return { why: "units" };
  if (!Number.isInteger(gross) || gross < 1 || gross / units > MAX_UNIT_PRICE) return { why: "gross" };
  return { row: { market, item: key, day, units, gross } };
}

export function median(xs) {
  const s = [...xs].sort((a, b) => a - b);
  const n = s.length;
  if (!n) return null;
  return n % 2 ? s[(n - 1) / 2] : Math.round((s[n / 2 - 1] + s[n / 2]) / 2);
}

// contribution rows (one per install) -> published rows, only where enough installs sold
export function merge(rows, minContributors) {
  const groups = new Map();
  for (const r of rows) {
    const k = r.item_key + ":" + r.day;
    if (!groups.has(k)) groups.set(k, { item: r.item_key, day: r.day, units: 0, prices: [] });
    const g = groups.get(k);
    g.units += r.units;
    g.prices.push(Math.round(r.gross / r.units));
  }
  const out = [];
  for (const g of groups.values()) {
    if (g.prices.length < minContributors) continue;
    out.push([g.item, g.day, g.prices.length, g.units, median(g.prices), Math.min(...g.prices), Math.max(...g.prices)]);
  }
  out.sort((a, b) => (a[0] === b[0] ? a[1] - b[1] : Number(a[0]) - Number(b[0])));
  return out;
}

async function bump(env, table, keyCol, key, day) {
  await env.DB.prepare(`INSERT INTO ${table} (${keyCol}, day, n) VALUES (?, ?, 1)
                        ON CONFLICT(${keyCol}, day) DO UPDATE SET n = n + 1`).bind(key, day).run();
  const r = await env.DB.prepare(`SELECT n FROM ${table} WHERE ${keyCol} = ? AND day = ?`).bind(key, day).first();
  return r ? r.n : 1;
}

async function register(request, env, now) {
  const ip = request.headers.get("cf-connecting-ip") || "unknown";
  const net = (await hmacHex(env.TOKEN_KEY, "net:" + ip)).slice(0, 32);
  const n = await bump(env, "register_count", "net_hash", net, today(now));
  if (n > num(env.MAX_REGISTRATIONS_PER_DAY, 5)) return json({ error: "too many registrations from this network today" }, 429);
  const install = crypto.randomUUID();
  return json({ install, token: await makeToken(env, install), format: FORMAT });
}

async function upload(request, env, now) {
  const install = await checkToken(env, request.headers.get("authorization"));
  if (!install) return json({ error: "bad or missing token: register again" }, 401);
  const len = num(request.headers.get("content-length"), 0);
  if (len > MAX_BODY) return json({ error: "body too large" }, 413);
  const text = await request.text();
  if (text.length > MAX_BODY) return json({ error: "body too large" }, 413);
  let body;
  try { body = JSON.parse(text); } catch { return json({ error: "not JSON" }, 400); }
  if (!body || body.v !== FORMAT || !Array.isArray(body.rows)) return json({ error: "expected { v: 1, rows: [...] }" }, 400);
  if (body.rows.length > MAX_ROWS) return json({ error: `at most ${MAX_ROWS} rows per upload` }, 413);
  const n = await bump(env, "upload_count", "install", install, today(now));
  if (n > num(env.MAX_UPLOADS_PER_DAY, 48)) return json({ error: "too many uploads today" }, 429);
  const reasons = {};
  const good = [];
  const seen = new Set();
  for (const r of body.rows) {
    const c = checkRow(r, now);
    if (c.why) { reasons[c.why] = (reasons[c.why] || 0) + 1; continue; }
    const k = c.row.market + "|" + c.row.item + "|" + c.row.day;
    if (seen.has(k)) { reasons.duplicate = (reasons.duplicate || 0) + 1; continue; }
    seen.add(k);
    good.push(c.row);
  }
  const stmt = env.DB.prepare(`INSERT INTO contribution (install, market, item_key, day, units, gross, received_at)
                               VALUES (?, ?, ?, ?, ?, ?, ?)
                               ON CONFLICT(install, market, item_key, day) DO UPDATE SET
                                 units = excluded.units, gross = excluded.gross, received_at = excluded.received_at`);
  for (let i = 0; i < good.length; i += 100) {
    await env.DB.batch(good.slice(i, i + 100).map((r) => stmt.bind(install, r.market, r.item, r.day, r.units, r.gross, now)));
  }
  return json({ accepted: good.length, rejected: body.rows.length - good.length, reasons });
}

async function published(env, market, days, now) {
  const minC = Math.max(1, num(env.MIN_CONTRIBUTORS, 2));
  const from = today(now) - days;
  const res = await env.DB.prepare(`SELECT item_key, day, units, gross FROM contribution WHERE market = ? AND day >= ?`)
    .bind(market, from).all();
  return { market, format: FORMAT, min_contributors: minC, days, generated_at: now, rows: merge(res.results || [], minC) };
}

export async function handle(request, env, now = Date.now(), cache = null) {
  const url = new URL(request.url);
  if (request.method === "OPTIONS") return new Response(null, { status: 204, headers: { "access-control-allow-origin": "*" } });
  if (url.pathname === "/v1/health") return json({ ok: true, format: FORMAT });
  if (url.pathname === "/v1/register" && request.method === "POST") return register(request, env, now);
  if (url.pathname === "/v1/sales" && request.method === "POST") return upload(request, env, now);
  const m = /^\/v1\/sales\/([a-z0-9.]+)$/.exec(url.pathname);
  if (m && request.method === "GET") {
    if (!MARKET_RE.test(m[1])) return json({ error: "unknown market" }, 404);
    const days = Math.min(30, Math.max(1, Math.floor(num(url.searchParams.get("days"), 14))));
    const key = new Request(`https://cache.invalid/v1/sales/${m[1]}?days=${days}`);
    if (cache) { const hit = await cache.match(key); if (hit) return hit; }
    const resp = json(await published(env, m[1], days, now), 200, { "cache-control": "public, max-age=1800" });
    if (cache) await cache.put(key, resp.clone());
    return resp;
  }
  return json({ error: "not found" }, 404);
}

export async function cleanup(env, now = Date.now()) {
  const keep = num(env.KEEP_DAYS, 35);
  await env.DB.prepare("DELETE FROM contribution WHERE day < ?").bind(today(now) - keep).run();
  await env.DB.prepare("DELETE FROM upload_count WHERE day < ?").bind(today(now) - 2).run();
  await env.DB.prepare("DELETE FROM register_count WHERE day < ?").bind(today(now) - 2).run();
}

export default {
  async fetch(request, env, ctx) {
    try {
      return await handle(request, env, Date.now(), typeof caches !== "undefined" ? caches.default : null);
    } catch (e) {
      return json({ error: "server error", detail: String(e && e.message || e).slice(0, 200) }, 500);
    }
  },
  async scheduled(event, env, ctx) { ctx.waitUntil(cleanup(env)); },
};
