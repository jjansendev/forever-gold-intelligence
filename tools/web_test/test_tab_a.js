// Money-moving and data-loss regressions from the tab audit (batch A): posting rules round-trip, the cart's
// "Apply to cart" with no capital, the Ledger manual entry. web/app.js under plain node on the tiny DOM stub.
// Run by core/tests/test_dashboard_tab_a_js.py.
"use strict";
const assert = require("assert");
const { loadApp } = require("./load_app");

const tests = [];
const test = (name, fn) => tests.push([name, fn]);
const flush = (c, ms = 30) => c.flush(ms);
const fresh = () => {
  const c = loadApp();
  c.run("if (typeof POLL_SCALE !== \"undefined\") POLL_SCALE = 0.001");
  return c;
};
const btn = (c, el, label) => el.querySelectorAll("button").find((b) => c.text(b) === label);

// ── TAB-APPB-011: Save rules keeps the fields the editor doesn't show ───────────────────────────────
test("TAB-APPB-011 Save rules keeps copper amounts and a type/item craft_floor", async () => {
  const c = fresh();
  const rules = { default: { min: 70, normal: 100, max: 300, mode: "match", below: "hold", keep: 0, cap: 0, dur: 2, craft_floor: false, max_expires: 3, ignore_short: true, cost_floor: true, usual: "median" },
    classes: { "7": { craft_floor: false } }, items: { "2589": { min_c: 120, normal_c: 200, keep: 5 }, "2592": { max_c: 5000 } } };
  c.on("GET", "/api/posting-rules", () => ({ json: { rules, classes: { "7": "Trade goods", "0": "Consumables" }, defaults: rules.default, item_names: { "2589": "Linen Cloth", "2592": "Wool Cloth" }, durations: { hours: { 1: 2, 2: 8, 3: 24 }, source: "assumed" } } }));
  c.on("GET", "/api/sniper-settings", () => ({ json: { pct: 40, roi: 20, min_profit: 2000, sound: true, vendor: true, flip: true, resale: true } }));
  let posted = null;
  c.on("POST", "/api/posting-rules", (req) => { posted = req.body; return { json: { ok: true } }; });
  const p = await c.run("routes").posting.fn();
  c.document.body.append(p); await flush(c);
  assert.match(c.text(p), /Fixed amounts \(kept\): min .*normal/, "the copper amounts are shown");
  btn(c, p, "Save rules").click();
  await flush(c);
  assert.ok(posted, "saved");
  assert.deepStrictEqual(JSON.parse(JSON.stringify(posted.items)), { "2589": { min_c: 120, normal_c: 200, keep: 5 }, "2592": { max_c: 5000 } });
  assert.deepStrictEqual(JSON.parse(JSON.stringify(posted.classes)), { "7": { craft_floor: false } });
  assert.strictEqual(posted.default.craft_floor, false, "the default's craft_floor as loaded");
  assert.strictEqual(posted.default.min, 70);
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
