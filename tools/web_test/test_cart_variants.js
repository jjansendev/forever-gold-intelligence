// Cart line identity (batch B of the tab audit): item variants (random-suffix gear) are lines of their own,
// a re-add of a bought line is a new purchase, and the Neutral ⇄ Faction + Cart limit and profit.
// Usage: node tools/web_test/test_cart_variants.js (exit code 1 on a failure); core/tests runs it.
"use strict";
const assert = require("assert");
const { loadApp } = require("./load_app");

const tests = [];
const test = (name, fn) => tests.push([name, fn]);
const ev = { stopPropagation() {} };

function cartApp() {
  const c = loadApp();
  c.run("state.market = 'forever.us.pvp.horde'");
  c.saved = null;
  c.on("GET", "/api/cart", () => ({ json: { items: [], rev: 0 } }));
  c.on("POST", "/api/cart", (req) => { c.saved = req.body; return { json: { items: req.body.items, rev: 1, dropped: [] } }; });
  return c;
}

test("TAB-APPB-008/APPC-008: two variant rows of one item are two cart lines", async () => {
  const c = cartApp();
  await c.run("Cart.load()");
  const mk = (key, q, max) => c.run(`Cart.button({ group: "flip", ...cartId(${JSON.stringify(key)}), name: "Coarse Gloves", q: ${q}, max: ${max}, from: "horde", to: "horde", sell: 900 })`);
  const a = mk("9974|sfx:1017", 3, 500), b = mk("9974|sfx:1050", 1, 2000);
  c.document.body.append(a); c.document.body.append(b);
  a.onclick(ev); await c.flush(30);
  assert.strictEqual(c.text(a), "✓ In cart");
  assert.strictEqual(c.text(b), "+ Cart", "the other variant is not in the cart");
  b.onclick(ev); await c.flush(30);
  assert.strictEqual(c.text(a), "✓ In cart", "adding the second variant keeps the first");
  assert.strictEqual(c.text(b), "✓ In cart");
  assert.deepStrictEqual(c.saved.items.map((x) => [x.id, x.var, x.q, x.max]), [[9974, "sfx:1017", 3, 500], [9974, "sfx:1050", 1, 2000]]);
  b.onclick(ev); await c.flush(30);
  assert.deepStrictEqual(c.saved.items.map((x) => x.var), ["sfx:1017"], "removing one variant removes only that line");
});

test("cart lines saved before variants (no var) still show as the plain item's line", async () => {
  const c = cartApp();
  c.on("GET", "/api/cart", () => ({ json: { items: [{ k: "old", group: "flip", id: 9974, name: "Coarse Gloves", q: 2, max: 100, from: "horde", to: "horde", sell: 0 }], rev: 3 } }));
  await c.run("Cart.load()");
  const plain = c.run(`Cart.button({ group: "flip", ...cartId("9974"), name: "Coarse Gloves", q: 2, max: 100, from: "horde", to: "horde", sell: 0 })`);
  assert.strictEqual(c.text(plain), "✓ In cart");
  assert.strictEqual(c.run("cartId('9974|bz:12760;').var"), "bz:12760;");
  assert.strictEqual(c.run("cartId('9974').var"), "");
});

test("TAB-PAR-006: adding a line again after the game bought from it makes a new line (new key)", async () => {
  const c = cartApp();
  c.on("GET", "/api/cart", () => ({ json: { items: [{ k: "cX", group: "item", id: 2589, name: "Linen Cloth", q: 10, bought: 10, max: 100, from: "horde", to: "", sell: 0, added: 1 }], rev: 1 } }));
  await c.run("Cart.load()");
  await c.run(`Cart.add({ group: "item", id: 2589, name: "Linen Cloth", q: 10, max: 100, from: "horde", to: "", sell: 0 })`);
  await c.flush(30);
  const items = c.saved.items;
  assert.strictEqual(items.length, 1);
  assert.notStrictEqual(items[0].k, "cX", "a new key: the game's count of cX doesn't apply to the new purchase");
  assert.ok(!c.saved.items.some((x) => x.k === "cX") && c.saved.seen.includes("cX"), "the bought-out line leaves the cart");
  // a line with nothing bought keeps its key on a re-add (no churn)
  const k = items[0].k;
  await c.run(`Cart.add({ group: "item", id: 2589, name: "Linen Cloth", q: 12, max: 100, from: "horde", to: "", sell: 0 })`);
  await c.flush(30);
  assert.deepStrictEqual(c.saved.items.map((x) => [x.k, x.q]), [[k, 12]]);
});

test("TAB-APPB-006/007: Neutral ⇄ Faction + Cart caps the limit at the dearest planned listing +5% and takes the adjusted profit", async () => {
  const c = cartApp();
  await c.run("Cart.load()");
  const o = { item_key: "9000009|sfx:7", name: "Sword", direction: "neutral -> horde", units: 2, cost: 900, profit: 190, profit_per_unit: 95,
    buy_below: 2000, buy_top: 460, sell_unit: 700, roi: 0.2, sell_demand: null, explanation: [], assumptions: [], conf: 0.8 };
  c.on("GET", /^\/api\/cross-ah/, () => ({ json: { pairs: [{ faction: "horde", faction_last_scan: null, neutral_last_scan: { observed_at: Date.now() } }],
    opportunities: [o], evaluated: 1, min_roi: 0.15, plan: null, plan_cart: null, rejection_reasons: [], fees: { cut_rate: { faction: 0.05, neutral: 0.15 } } } }));
  const p = await c.run("routes").cross.fn(); c.document.body.append(p); await c.flush(40);
  const btn = p.querySelectorAll("button").find((b) => c.text(b) === "+ Cart");
  assert.ok(btn, "a + Cart button");
  btn.onclick(ev); await c.flush(30);
  const line = c.saved.items[0];
  assert.strictEqual(line.max, Math.ceil(460 * 1.05), "limit = dearest listing the row buys +5%, not Buy ≤");
  assert.strictEqual(line.profit, 95, "the profit per unit the page shows");
  assert.strictEqual(line.var, "sfx:7");
});

let unhandled = [];
process.on("unhandledRejection", (e) => unhandled.push(e));
(async () => {
  let failed = 0;
  for (const [name, fn] of tests) {
    unhandled = [];
    try { await fn(); await new Promise((r) => setTimeout(r, 5)); if (unhandled.length) throw new Error("unhandled rejection: " + unhandled[0]); console.log("PASS " + name); } catch (e) { failed++; console.log("FAIL " + name + "\n  " + (e && e.stack || e)); }
  }
  console.log(`${tests.length - failed}/${tests.length} passed`);
  process.exit(failed ? 1 : 0);
})();
