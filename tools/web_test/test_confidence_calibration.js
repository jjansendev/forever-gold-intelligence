// The Scorecard's "Does confidence predict results?" panel (confCalCard in web/app.js, GET /api/confidence-calibration):
// replay and realised tables side by side, verdict chips with their reasons, and the empty, insufficient and error
// states. web/app.js runs in node on the tiny DOM (dom.js). Usage: node tools/web_test/test_confidence_calibration.js
"use strict";
const assert = require("assert");
const { loadApp } = require("./load_app");

const tests = [];
const test = (name, fn) => tests.push([name, fn]);
const app = () => { const c = loadApp(); c.run("state.market = 'forever.us.pvp.horde'"); return c; };
const mount = (c, el) => { c.document.body.append(el); return el; };

const bucket = (name, lo, hi, over = {}) => ({ bucket: name, lo, hi, n: 0, wins: 0, hit_rate: null, mean_net: null, net_ci90: null,
  mean_excess: null, excess_ci90: null, mean_conf: null, days: 0, enough: false, mean_predicted_chance: null, ...over });
const empty = (over = {}) => ({ available: true, signals: 0, buckets: [bucket("High", 0.7, null), bucket("Medium", 0.4, 0.7), bucket("Low", null, 0.4)],
  deciles: [], deciles_shown: false, tests: [], verdicts: {}, summary: {}, ...over });
const VERD = {
  High: { code: "well_ordered", verdict: "well ordered", reason: "in the expected order, clearly: mean net return +12.0 pts vs Low" },
  Medium: { code: "overconfident", verdict: "overconfident", reason: "clearly worse than a less confident bucket: hit rate -20.0 pts vs Low" },
  Low: { code: "not_enough", verdict: "not enough data", reason: "12 of the 20 signals needed" } };
const PAYLOAD = (over = {}) => ({
  market_id: "forever.us.pvp.horde", horizon_days: 7, thresholds: { High: 0.7, Medium: 0.4 }, min_replay: 20, min_realised: 20,
  replay: empty({ label: "replay: rough check at daily market value", signals: 72, raw_signals: 80, days: 120, items: 400,
    buckets: [bucket("High", 0.7, null, { n: 30, hit_rate: 0.7, mean_net: 0.12, net_ci90: [0.05, 0.2] }),
      bucket("Medium", 0.4, 0.7, { n: 30, hit_rate: 0.4, mean_net: -0.02, net_ci90: [-0.08, 0.03] }),
      bucket("Low", null, 0.4, { n: 12, hit_rate: 0.6, mean_net: 0.01, net_ci90: [-0.04, 0.06] })],
    verdicts: VERD, summary: { hit_rate: { code: "no", text: "a more confident bucket did clearly worse than the next one down", steps: ["High > Medium"] },
      mean_net: { code: "yes", text: "each more confident bucket did clearly better", steps: ["High > Medium"] } } }),
  realised: empty({ label: "your realised trades (cart predictions matched to sale mail)", predictions: 4, resolved: 2, unresolved: 2, without_conf: 1,
    verdicts: { High: { code: "not_enough", verdict: "not enough data", reason: "0 of the 20 signals needed" } } }),
  calibration: { setting: "opp.calibrate", enabled: false, eligible: false, factors: {}, reason: "no confidence bucket has 20 realised outcomes" },
  notes: ["confidence measures how much to trust the price data, not a promised chance of profit"], ...over });

test("replay and realised side by side: buckets, numbers, verdict chips with reasons", async () => {
  const c = app();
  c.on("GET", "/api/confidence-calibration", () => ({ json: PAYLOAD() }));
  const el = mount(c, c.confCalCard());
  assert.ok(el.querySelector(".loading"));
  await c.flush();
  const rep = el.querySelector("[data-cal=replay]"), real = el.querySelector("[data-cal=realised]");
  assert.ok(rep && real, "both sides render");
  assert.ok(/rough check at daily market value/.test(rep.textContent));
  const rows = rep.querySelectorAll("tbody tr");
  assert.strictEqual(rows.length, 3);
  assert.ok(/High/.test(rows[0].textContent) && /70%/.test(rows[0].textContent) && /\+12\.0%/.test(rows[0].textContent) && /5\.0% to 20\.0%/.test(rows[0].textContent), rows[0].textContent);
  const chips = rep.querySelectorAll(".why-chip");
  const over = chips.find((x) => /^overconfident/.test(x.textContent));
  assert.ok(over && over.getAttribute("data-why") === "bad" && /hit rate -20\.0 pts vs Low/.test(over.getAttribute("aria-label")));
  assert.ok(chips.some((x) => x.getAttribute("data-why") === "ok" && /well ordered/.test(x.textContent)));
  assert.ok(chips.some((x) => /Hit rate: out of order/.test(x.textContent)) && chips.some((x) => /Return: clearly in order/.test(x.textContent)));
  assert.ok(/12/.test(rows[2].textContent) && /of 20/.test(rows[2].textContent), "an insufficient bucket says how many are needed");
});

test("no realised trades: an empty state that says what to do, and the unknown-confidence count", async () => {
  const c = app();
  c.on("GET", "/api/confidence-calibration", () => ({ json: PAYLOAD() }));
  const el = mount(c, c.confCalCard());
  await c.flush();
  const real = el.querySelector("[data-cal=realised]");
  assert.ok(real.querySelector(".empty") && /No realised trades with a confidence yet/.test(real.textContent));
  assert.ok(/1 of those recorded no confidence \(left out, not counted as Low\)/.test(real.textContent));
  assert.ok(!real.querySelector("table"), "no table of zeros");
  assert.strictEqual(el.querySelector("[data-cal-adjust]").getAttribute("data-cal-adjust"), "off");
  assert.ok(/opp\.calibrate\): off/.test(el.textContent) && /never uses the replay/.test(el.textContent));
});

test("no replayed signals and a replay that couldn't run: empty and error wording, never a table", async () => {
  const c = app();
  c.on("GET", "/api/confidence-calibration", () => ({ json: PAYLOAD({ replay: empty({ label: "replay", raw_signals: 0, days: 120, items: 0 }) }) }));
  let el = mount(c, c.confCalCard());
  await c.flush();
  assert.ok(/No replayed signals/.test(el.querySelector("[data-cal=replay]").textContent));
  c.on("GET", "/api/confidence-calibration", () => ({ json: PAYLOAD({ replay: empty({ label: "replay", available: false, error: "the replay couldn't run: boom" }) }) }));
  el = mount(c, c.confCalCard());
  await c.flush();
  assert.ok(/couldn't run: boom/.test(el.querySelector("[data-cal=replay]").textContent));
});

test("a failed load shows the error and Try again reloads", async () => {
  const c = app();
  let down = true;
  c.on("GET", "/api/confidence-calibration", () => (down ? { status: 500, json: { error: "nope" } } : { json: PAYLOAD() }));
  const el = mount(c, c.confCalCard());
  await c.flush();
  assert.ok(el.querySelector(".error") && /Could not load/.test(el.textContent));
  down = false;
  el.querySelectorAll("button").find((b) => /Try again/.test(b.textContent)).click();
  await c.flush();
  assert.ok(el.querySelector("[data-cal=replay] table"));
});

test("finer bins show only when enough of them have the signals", async () => {
  const c = app();
  const p = PAYLOAD();
  p.replay.deciles = [bucket("0.5-0.6", 0.5, 0.6, { n: 25, hit_rate: 0.6, mean_net: 0.1, net_ci90: [0.01, 0.2] })];
  p.replay.deciles_shown = true;
  c.on("GET", "/api/confidence-calibration", () => ({ json: p }));
  const el = mount(c, c.confCalCard());
  await c.flush();
  const d = el.querySelector("[data-cal=replay] details");
  assert.ok(d && /Finer bins/.test(d.textContent) && /0\.5-0\.6/.test(d.textContent));
  assert.ok(!el.querySelector("[data-cal=realised] details"));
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
