// 0.25.0 wave A wiring: one build for the board and Best actions (gateIndex with the board's build_id) and the
// confidence the page showed travelling with a cart line (rconf). Usage: node tools/web_test/test_wave_a.js
"use strict";
const assert = require("assert");
const { loadApp } = require("./load_app");

const tests = [];
const test = (name, fn) => tests.push([name, fn]);
const app = () => { const c = loadApp(); c.run("state.market = 'forever.us.pvp.horde'"); return c; };

const BEST = (id) => ({ build_id: id, eligible: 5, actions: [{ id: "a" }], ineligible: [{ id: "b", reasons: ["fresh: 20 h old"] }], unranked: [] });

test("same build: a board row missing from the layer's lists is not 'not checked'", () => {
  const c = app();
  c.run(`globalThis.__b = ${JSON.stringify(BEST("B1"))}`);
  const v = c.run("(() => { const m = gateIndex(__b, 'B1'); return { seen: m.seen, c: gateOf(m, 'c'), b: gateOf(m, 'b') && gateOf(m, 'b').why }; })()");
  assert.strictEqual(v.seen, null);
  assert.strictEqual(v.c, null);
  assert.strictEqual(v.b, "fails your limits");
});

test("different build: an unseen row still says it was not checked", () => {
  const c = app();
  c.run(`globalThis.__b = ${JSON.stringify({ ...BEST("B2"), eligible: 1 })}`);
  const v = c.run("(() => { const m = gateIndex(__b, 'B1'); const g = gateOf(m, 'c'); return g && g.unseen; })()");
  assert.strictEqual(v, true);
});

test("a cart line keeps the confidence the page showed; none or out of range is left out, never 0", () => {
  const c = app();
  const v = c.run(`(() => {
    const base = { group: "opp", id: 2589, name: "Linen Cloth", q: 1, max: 10, from: "horde", to: "horde", sell: 100 };
    Cart.items = [];
    Cart.put({ ...base, rconf: 0.62 }); const a = Cart.items[0].rconf;
    Cart.items = []; Cart.put({ ...base }); const b = "rconf" in Cart.items[0];
    Cart.items = []; Cart.put({ ...base, rconf: 1.7 }); const d = "rconf" in Cart.items[0];
    const line = oppCartLine({ name: "x", label: "Flip", plan: "", profit: 50, conf_effective: 0.41,
      cart: { group: "opp", item_key: "2589", q: 1, max: 1, from: "forever.us.pvp.horde", to: "forever.us.pvp.horde", sell: 1 } });
    return { a, b, d, line: line.rconf };
  })()`);
  assert.strictEqual(v.a, 0.62);
  assert.strictEqual(v.b, false);
  assert.strictEqual(v.d, false);
  assert.strictEqual(v.line, 0.41);
});

let failed = 0;
for (const [name, fn] of tests) {
  try { fn(); console.log("ok  ", name); } catch (e) { failed++; console.log("FAIL", name, "\n   ", e.message); }
}
console.log(`${tests.length - failed}/${tests.length} passed`);
process.exit(failed ? 1 : 0);
