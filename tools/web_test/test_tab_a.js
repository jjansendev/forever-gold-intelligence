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

// ── TAB-APPB-012: an item rule can set "never post" back to off under a held type ─────────────────────
test("TAB-APPB-012 item rule 'Never post: off' is saved as hold false; 'same' inherits", async () => {
  const c = fresh();
  const rules = { default: { min: 70, normal: 100, max: 300, mode: "match", below: "hold", keep: 0, cap: 0, dur: 2, craft_floor: true, max_expires: 3, ignore_short: true, cost_floor: true, usual: "median" },
    classes: { "9": { hold: true } }, items: { "5000": { hold: false }, "5001": { keep: 1 } } };
  c.on("GET", "/api/posting-rules", () => ({ json: { rules, classes: { "9": "Recipes" }, defaults: rules.default, item_names: {}, durations: { hours: { 1: 2, 2: 8, 3: 24 }, source: "assumed" } } }));
  c.on("GET", "/api/sniper-settings", () => ({ json: { pct: 40, roi: 20, min_profit: 2000, sound: true, vendor: true, flip: true, resale: true } }));
  let posted = null;
  c.on("POST", "/api/posting-rules", (req) => { posted = req.body; return { json: { ok: true } }; });
  const p = await c.run("routes").posting.fn();
  c.document.body.append(p); await flush(c);
  btn(c, p, "Save rules").click(); await flush(c);
  assert.strictEqual(JSON.stringify(posted.items), JSON.stringify({ "5000": { hold: false }, "5001": { keep: 1 } }));
  assert.strictEqual(JSON.stringify(posted.classes), JSON.stringify({ "9": { hold: true } }));
  assert.ok(!("hold" in posted.default), "default unchecked: not held");
});

// ── TAB-APPC-002: Fit to my capital with no capital never zeroes the cart ─────────────────────────────
test("TAB-APPC-002 no capital: no Apply to cart, the cart keeps its quantities, Send isn't labelled a split", async () => {
  const c = fresh();
  c.run(`Cart.items = [
    { k: "a1", group: "craft", id: 2589, name: "Linen Cloth", q: 100, max: 50, from: "horde", to: "", bought: 0 },
    { k: "a2", group: "item", id: 4306, name: "Silk Cloth", q: 40, max: 300, from: "horde", to: "", sell: 400, bought: 0, profit_unit: 184 }];
    Cart.dirty = () => false;`);
  const posts = [];
  c.on("POST", "/api/cart", (r) => { posts.push(r.body); return { json: { items: r.body.items, rev: 2, dropped: [] } }; });
  c.on("GET", "/api/cart/allocation", () => ({ json: { lines: [
    { k: "a1", q: 100, max: 50, p: null, n: 0, cost: 0, state: "none", from: "horde" },
    { k: "a2", q: 40, max: 300, p: 184, n: 0, cost: 0, state: "none", from: "horde" }],
    capital: 0, spent: 0, left: 0, total: 17000, mode: "best", house: "all", houses: [{ house: "horde", lines: 2, spent: 0, total: 17000 }], source: "none", saved_capital: null, reserve: 0 } }));
  const el = c.cartCard(); c.document.body.append(el);
  const box = el.querySelectorAll("input").find((i) => i.getAttribute("type") === "checkbox");
  box.checked = true; box.dispatchEvent(new c.Event("change"));
  await flush(c, 60);
  assert.match(c.text(el), /no capital saved/);
  assert.ok(!btn(c, el, "Apply to cart"), "Apply to cart is not offered without capital");
  assert.ok(btn(c, el, "Send to game"), "Send to game is not labelled as a capital split");
  // the in-function guard too (a stale button from before the answer)
  c.run("Cart.items").forEach((x) => assert.ok(x.q0 === undefined && x.q > 0, JSON.stringify(x)));
  assert.strictEqual(JSON.stringify(c.run("Cart.items.map((x) => x.q)")), "[100,40]");
  assert.strictEqual(posts.length, 0, "nothing saved");
});

// ── TAB-APPC-006 / TAB-APPC-017: Ledger page ───────────────────────────────────────────────────────
test("TAB-APPC-006/017 Ledger: Remove on manual rows only, 'Last 24 h', balances follow the character", async () => {
  const c = fresh();
  const sum = { income: 0, expense: 0, net: 0, transactions: 0, by_group: {}, daily: [], low_confidence_transactions: 0, duplicates_excluded: 0 };
  c.on("GET", "/api/characters", () => ({ json: [{ character_id: 1, name: "Me", level: 60 }, { character_id: 2, name: "Alt", level: 20 }] }));
  c.on("GET", "/api/sales", () => ({ json: { totals: { sold: 0, sales: 0, net: 0, cut: 0 }, items: [], note: "" } }));
  c.on("GET", "/api/ledger", () => ({ json: { day: sum, week: sum, month: sum, range: sum, lifetime: sum, balance_history: [],
    balances: [{ character_id: 1, name: "Me", copper: 10000, observed_at: Date.now() }, { character_id: 2, name: "Alt", copper: 500, observed_at: Date.now() }],
    recent: [{ tx_id: 7, occurred_at: Date.now(), character: "Me", category: "repair", amount: -50000, source: "manual", confidence: 1 },
      { tx_id: 8, occurred_at: Date.now(), character: "Me", category: "loot", amount: 700, source: "addon", confidence: 0.85 }] } }));
  let removed = null;
  c.on("POST", "/api/ledger/manual/7/delete", () => { removed = 7; return { json: { ok: true } }; });
  c.run('store.set("ledger.char", "2")');
  const p = await c.run("routes").ledger.fn();
  c.document.body.append(p); await flush(c, 60);
  const txt = c.text(p);
  assert.match(txt, /Last 24 h/); assert.doesNotMatch(txt, /Today/);
  assert.match(txt, /Auction sales \(30 days\) \(all characters\)/);
  assert.match(txt, /Alt/); assert.doesNotMatch(c.text(p.querySelectorAll(".card").find((x) => /Balances/.test(c.text(x)))), /\bMe\b/);
  assert.match(txt, /The sign follows the category/);
  const rm = p.querySelectorAll("button").filter((b) => c.text(b) === "Remove");
  assert.strictEqual(rm.length, 1, "one Remove: the manual row");
  rm[0].dispatchEvent(new c.Event("click")); await flush(c, 30);
  const dlg = c.document.querySelector(".modal");
  assert.ok(dlg && /Remove the manual entry repair/.test(c.text(dlg)), "asks first (in-page dialog)");
  dlg.dispatchEvent(new c.Event("submit"));                          // the primary button (Remove) submits
  await flush(c, 60);
  assert.strictEqual(removed, 7);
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
