// Swing Trades page (web/app.js route "swing"): the three states. Too little history says how many days
// it needs, how many the house has and when results can start; enough history but no trade shows the
// step-by-step funnel and the near misses; trades show the table without the banner. Run by
// core/tests/test_dashboard_swing_js.py.
"use strict";
const assert = require("assert");
const { loadApp } = require("./load_app");

const tests = [];
const test = (name, fn) => tests.push([name, fn]);

const FUNNEL = (n) => [["items with daily prices (last 30 days)", 600], ["10+ days of prices", 400], ["busiest 150 forecast", 150],
  ["21+ days of prices", n[0]], ["forecast checked on 5+ days", n[1]], ["forecast beat 'price stays the same'", n[2]],
  ["current price", n[2]], ["sales estimate of 1+/day", n[2]], ["listed below the buy price", n[3]],
  ["60%+ chance of a profit", n[4]], ["10%+ return after deposit risk", n[4]]].map(([step, count]) => ({ step, count }));
const BT = { horizon_days: 3, points: 9, mae_pct: 4.1, naive_mae_pct: 6.2, skill: 0.66, coverage80: 0.78, model: "reversion" };
const DATA = (o = {}) => ({ horizon_days: 3, cut_rate: 0.05, evaluated: 150, opportunities: [], deposit_note: "",
  skipped: [], backtest: null, rules: { min_prob: 0.6, min_roi: 0.1, capture: 0.25, min_days: 21 }, ...o });

async function page(c, d) {
  c.run("state.market = 'forever.us.pvp.horde'");
  c.on("GET", "/api/swing", () => ({ json: d }));
  const p = await c.run("routes").swing.fn();
  c.document.body.append(p);
  await c.flush(30);
  return p;
}

test("Swing: too little history says the days needed, the days the house has, and when results can start", async () => {
  const c = loadApp();
  const p = await page(c, DATA({ evaluated: 150, skipped: [{ reason: "fewer than 21 days of prices", count: 150 }],
    funnel: FUNNEL([0, 0, 0, 0, 0]),
    history: { house_days: 16, first_day: "2026-11-17", item_days_max: 16, required_days: 21, short: true, ready_on: "2026-12-07" },
    near_misses: [{ item_key: "2772", name: "Iron Ore", failed: "21+ days of prices", reason: "fewer than 21 days of prices", days: 16 }] }));
  const t = c.text(p);
  assert.match(t, /Swing trades need at least 21 days of daily prices\./);
  assert.match(t, /This house has 16 days/);
  assert.match(t, /the most any item has is 16/);
  assert.match(t, /First results are expected around/);
  assert.ok(t.includes(new Date("2026-12-07").toLocaleDateString(undefined, { timeZone: "UTC" })), "the ready date is shown");
  assert.match(t, /Checks, step by step/);
  assert.strictEqual(p.querySelectorAll(".swing-step").length, 11, "every gate of the funnel is listed");
  assert.match(t, /Near misses/);
  assert.match(t, /Iron Ore/);
  assert.match(t, /16 \/ 21/, "days of prices vs needed");
  assert.match(t, /No swing trades yet: no item has 21 days of daily prices/);
  const req = c.requests.find((r) => r.url.startsWith("/api/swing"));
  assert.match(req.url, /horizon=3/);
});

test("Swing: enough history but nothing passed says so, with the funnel and each near miss's failed check", async () => {
  const c = loadApp();
  const p = await page(c, DATA({ backtest: { items: 150, beats_naive: 40, skill: 0.97, coverage80: 0.74, points: 1300 },
    skipped: [{ reason: "nothing listed cheap enough", count: 38 }, { reason: "under 60% chance of a profit", count: 2 }],
    funnel: FUNNEL([150, 150, 40, 2, 0]),
    history: { house_days: 28, first_day: "2026-11-04", item_days_max: 28, required_days: 21, short: false, ready_on: null },
    near_misses: [{ item_key: "2772", name: "Iron Ore", failed: "60%+ chance of a profit", reason: "under 60% chance of a profit",
      days: 28, skill: 0.8, prob_profit: 0.55, buy_below: 900, expected_sell: 1100 },
    { item_key: "2775", name: "Silver Ore", failed: "listed below the buy price", reason: "nothing listed cheap enough",
      days: 28, skill: 0.9, buy_below: 900, cheapest: 950 }] }));
  const t = c.text(p);
  assert.match(t, /Enough history; no item passed every check today\./);
  assert.doesNotMatch(t, /Swing trades need at least/);
  assert.match(t, /under 60% chance of a profit; forecast 20% better than naive/);
  assert.match(t, /55% chance of a profit/);
  assert.match(t, /cheapest/);
  assert.match(t, /The checks above show where items dropped out/);
  const rows = p.querySelectorAll(".swing-step").map((r) => c.text(r));
  assert.ok(rows.some((r) => /forecast beat 'price stays the same'40/.test(r)), rows.join(" | "));
});

test("Swing: with trades, the table shows and there is no empty-state banner or near-miss list", async () => {
  const c = loadApp();
  const p = await page(c, DATA({ backtest: { items: 150, beats_naive: 40, skill: 0.9, coverage80: 0.8, points: 1300 },
    funnel: FUNNEL([150, 150, 40, 3, 1]),
    history: { house_days: 28, first_day: "2026-11-04", item_days_max: 28, required_days: 21, short: false, ready_on: null },
    near_misses: [{ item_key: "2775", name: "Silver Ore", failed: "listed below the buy price", reason: "nothing listed cheap enough", days: 28 }],
    opportunities: [{ item_key: "2772", name: "Iron Ore", buy_below: 900, units: 10, cost: 8000, avg_cost: 800, expected_sell: 1100,
      sell_lo: 950, sell_hi: 1250, expected_profit: 2450, roi: 0.30, prob_profit: 0.8, horizon_days: 3, model: "reversion",
      half_life_days: 2, backtest: BT, demand_per_day: 40, data_as_of: Date.now(), flags: ["estimate"], conf: 0.8 }] }));
  const t = c.text(p);
  assert.match(t, /Iron Ore/);
  assert.doesNotMatch(t, /Swing trades need at least|no item passed every check|Near misses/);
  assert.match(t, /Checks, step by step/);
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
