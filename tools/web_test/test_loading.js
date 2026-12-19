// Loading: one request for a page asked for twice at once, and pages read before the version is known kept for the
// first revisit (the client cache's version tag).
// Usage: node tools/web_test/test_loading.js
"use strict";
const assert = require("assert");
const { loadApp } = require("./load_app");

const tests = [];
const test = (name, fn) => tests.push([name, fn]);
const pageGets = (c, p) => c.requests.filter((r) => r.method === "GET" && r.url.split("?")[0] === p).length;

test("two callers of one page in flight: one request, each gets its own copy", async () => {
  const c = loadApp();
  let release;
  const gate = new Promise((r) => { release = r; });
  c.on("GET", "/api/portfolio", async () => { await gate; return { json: { rows: [{ v: 1 }] } }; });
  const both = c.run(`Promise.all([api("/api/portfolio"), api("/api/portfolio")])`);
  await c.flush();
  release();
  const [a, b] = await both;
  assert.strictEqual(pageGets(c, "/api/portfolio"), 1);
  assert.deepStrictEqual(a, b);
  a.rows[0].v = 99;
  assert.strictEqual(b.rows[0].v, 1, "a caller changing its copy never changes another's");
});

test("a page that isn't cached is asked again once the first answer is in", async () => {
  const c = loadApp();
  c.on("GET", "/api/deals", () => ({ json: { deals: [] } }));
  await c.run(`api("/api/deals")`);
  await c.run(`api("/api/deals")`);
  assert.strictEqual(pageGets(c, "/api/deals"), 2);
});

test("a failed shared request fails for every caller and is not kept", async () => {
  const c = loadApp();
  let n = 0;
  c.on("GET", "/api/deals", () => (++n === 1 ? { status: 500, json: { error: "boom" } } : { json: { ok: 1 } }));
  const r = await c.run(`Promise.allSettled([api("/api/deals"), api("/api/deals")])`);
  assert.deepStrictEqual(r.map((x) => x.status), ["rejected", "rejected"]);
  assert.deepStrictEqual(await c.run(`api("/api/deals")`), { ok: 1 });
});

test("pages read before the first version answer are kept for the first revisit", async () => {
  const c = loadApp();
  c.on("GET", "/api/overview", () => ({ json: { rows: [] } }));
  await c.run(`api("/api/overview")`);
  c.run(`seen = { game: "g1", market: "m1" }; clientCacheAdopt(JSON.stringify(seen));`);
  await c.run(`api("/api/overview")`);
  assert.strictEqual(pageGets(c, "/api/overview"), 1, "served from memory");
});

(async () => {
  let failed = 0;
  for (const [name, fn] of tests) {
    try { await fn(); console.log("ok  ", name); } catch (e) { failed++; console.log("FAIL", name, "\n   ", e.message); }
  }
  console.log(`${tests.length - failed}/${tests.length} passed`);
  process.exit(failed ? 1 : 0);
})();
