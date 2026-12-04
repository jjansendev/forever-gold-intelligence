// node --test collector/test  (Node 22+: node:sqlite stands in for Cloudflare D1)
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import { handle, cleanup, merge, checkRow } from "../src/index.js";

const DAY = 86_400_000;
const NOW = 20_430 * DAY + 3_600_000;           // a fixed "now": UTC day 20430
const T = 20_430;

// the slice of D1's API the worker uses
function d1() {
  const db = new DatabaseSync(":memory:");
  db.exec(readFileSync(new URL("../schema.sql", import.meta.url), "utf8"));
  const prep = (sql) => {
    const st = { sql, args: [] };
    st.bind = (...a) => ({ ...st, args: a, bind: st.bind, run: st.run, all: st.all, first: st.first });
    st.run = function () { db.prepare(this.sql).run(...this.args); return { success: true }; };
    st.all = function () { return { results: db.prepare(this.sql).all(...this.args) }; };
    st.first = function () { return db.prepare(this.sql).get(...this.args) ?? null; };
    return st;
  };
  return { prepare: prep, batch: async (sts) => sts.map((s) => s.run()), raw: db };
}
const env = (over = {}) => ({ DB: d1(), TOKEN_KEY: "test-key-0123456789", MIN_CONTRIBUTORS: "3", ...over });
const req = (method, path, body, headers = {}) =>
  new Request("https://c.example" + path, { method, headers: { "content-type": "application/json", ...headers },
    body: body === undefined ? undefined : JSON.stringify(body) });

async function registerOne(e, ip = "1.2.3.4") {
  const r = await handle(req("POST", "/v1/register", {}, { "cf-connecting-ip": ip }), e, NOW);
  assert.equal(r.status, 200);
  return (await r.json()).token;
}
async function upload(e, token, rows) {
  const r = await handle(req("POST", "/v1/sales", { v: 1, rows }, { authorization: "Bearer " + token }), e, NOW);
  return { status: r.status, body: await r.json() };
}
const get = async (e, market, q = "") => (await handle(req("GET", `/v1/sales/${market}${q}`), e, NOW)).json();
const MK = "forever.us.pvp.neutral";

test("register gives a signed token; a forged or missing one is refused", async () => {
  const e = env();
  const token = await registerOne(e);
  assert.match(token, /^[0-9a-f-]{36}\.[0-9a-f]{64}$/);
  assert.equal((await upload(e, token, [])).status, 200);
  const forged = token.slice(0, 37) + "0".repeat(64);
  assert.equal((await upload(e, forged, [])).status, 401);
  const r = await handle(req("POST", "/v1/sales", { v: 1, rows: [] }), e, NOW);
  assert.equal(r.status, 401);
});

test("rows are checked: market, item, day window, units, price", () => {
  assert.ok(checkRow([MK, 2589, T, 5, 500], NOW).row);
  assert.equal(checkRow(["forever.us.pvp.mars", 2589, T, 5, 500], NOW).why, "market");
  assert.equal(checkRow([MK, "12ab", T, 5, 500], NOW).why, "item");
  assert.equal(checkRow([MK, 2589, T + 1, 5, 500], NOW).why, "day");
  assert.equal(checkRow([MK, 2589, T - 31, 5, 500], NOW).why, "day");
  assert.equal(checkRow([MK, 2589, T, 0, 500], NOW).why, "units");
  assert.equal(checkRow([MK, 2589, T, 1, 2e12], NOW).why, "gross");
  assert.equal(checkRow([MK, 2589, T, 1.5, 500], NOW).why, "units");
});

test("nothing is published until MIN_CONTRIBUTORS installs sold the item that day", async () => {
  const e = env();
  const a = await registerOne(e), b = await registerOne(e), c = await registerOne(e);
  await upload(e, a, [[MK, 2589, T - 1, 20, 2000]]);          // 100c each
  await upload(e, b, [[MK, 2589, T - 1, 5, 600]]);            // 120c each
  assert.deepEqual((await get(e, MK)).rows, [], "2 installs: hidden");
  await upload(e, c, [[MK, 2589, T - 1, 1, 400]]);            // 400c each
  const out = await get(e, MK);
  assert.equal(out.min_contributors, 3);
  assert.deepEqual(out.rows, [["2589", T - 1, 3, 26, 120, 100, 400]], "one vote per install: median 120c");
});

test("a re-upload replaces the install's row instead of adding to it", async () => {
  const e = env({ MIN_CONTRIBUTORS: "1" });
  const a = await registerOne(e);
  await upload(e, a, [[MK, 2589, T, 10, 1000]]);
  await upload(e, a, [[MK, 2589, T, 12, 1200]]);
  assert.deepEqual((await get(e, MK)).rows, [["2589", T, 1, 12, 100, 100, 100]]);
});

test("one big seller can't move the published price", () => {
  const rows = [
    { item_key: "1", day: T, units: 1000, gross: 1000 * 1000 },
    { item_key: "1", day: T, units: 2, gross: 200 },
    { item_key: "1", day: T, units: 3, gross: 330 },
  ];
  assert.deepEqual(merge(rows, 3), [["1", T, 3, 1005, 110, 100, 1000]]);
});

test("bad rows are counted, good ones kept; duplicates in one upload are refused", async () => {
  const e = env({ MIN_CONTRIBUTORS: "1" });
  const a = await registerOne(e);
  const r = await upload(e, a, [[MK, 2589, T, 1, 100], [MK, 2589, T, 2, 200], ["x", 1, T, 1, 1], [MK, 2589, T + 5, 1, 1]]);
  assert.equal(r.body.accepted, 1);
  assert.deepEqual(r.body.reasons, { duplicate: 1, market: 1, day: 1 });
});

test("limits: uploads per day, registrations per network, rows and body size", async () => {
  const e = env({ MAX_UPLOADS_PER_DAY: "2", MAX_REGISTRATIONS_PER_DAY: "2" });
  const a = await registerOne(e, "9.9.9.9");
  await registerOne(e, "9.9.9.9");
  const third = await handle(req("POST", "/v1/register", {}, { "cf-connecting-ip": "9.9.9.9" }), e, NOW);
  assert.equal(third.status, 429);
  assert.equal((await upload(e, a, [])).status, 200);
  assert.equal((await upload(e, a, [])).status, 200);
  assert.equal((await upload(e, a, [])).status, 429);
  const b = await registerOne(e, "8.8.8.8");
  const many = Array.from({ length: 5001 }, (_, i) => [MK, i + 1, T, 1, 1]);
  assert.equal((await upload(e, b, many)).status, 413);
  // no IP address is stored anywhere
  const dump = JSON.stringify(e.DB.raw.prepare("SELECT * FROM register_count").all());
  assert.ok(!dump.includes("9.9.9.9") && !dump.includes("8.8.8.8"));
});

test("unknown market is 404; days are clamped; old rows are cleaned up", async () => {
  const e = env({ MIN_CONTRIBUTORS: "1" });
  assert.equal((await handle(req("GET", "/v1/sales/evil.market"), e, NOW)).status, 404);
  const a = await registerOne(e);
  await upload(e, a, [[MK, 1, T - 20, 1, 100], [MK, 2, T, 1, 100]]);
  assert.equal((await get(e, MK, "?days=3")).rows.length, 1);
  assert.equal((await get(e, MK, "?days=999")).days, 30);
  await cleanup({ ...e, KEEP_DAYS: "10" }, NOW);
  assert.equal(e.DB.raw.prepare("SELECT COUNT(*) n FROM contribution").get().n, 1);
});
