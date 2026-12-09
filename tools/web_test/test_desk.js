// Trading-desk redesign tests (R1–R5): the navigation map and old addresses, the desk strip's "no data"
// rule, chart gaps and ranges, the AH depth ladder and buy plan, the scanner's filters, paging and column
// picker. web/app.js runs in node on the tiny DOM (dom.js). Usage: node tools/web_test/test_desk.js
// core/tests/test_dashboard_desk_js.py runs it as part of the pytest suite.
"use strict";
const assert = require("assert");
const { loadApp } = require("./load_app");

const tests = [];
const test = (name, fn) => tests.push([name, fn]);
const mount = (c, el) => { c.document.body.append(el); return el; };
const plain = (v) => JSON.parse(JSON.stringify(v));
const DAY = 86400000;

// the page shell app.js paints into (index.html's ids)
function shell(c) {
  const ids = {};
  for (const [tag, id] of [["div", "shell"], ["div", "nav-list"], ["button", "nav-collapse"], ["h1", "page-title"], ["div", "page-tabs"], ["section", "view"], ["a", "top-alerts"], ["a", "top-settings"], ["div", "desk-strip"]])
    ids[id] = mount(c, c.h(tag, { id }));
  return ids;
}

test("R2 the sidebar has 18 entries and every route lives under exactly one of them", () => {
  const c = loadApp();
  const entries = c.run("navEntries()");
  assert.strictEqual(entries.length, 18);
  const routes = c.run("Object.keys(routes)");
  const placed = entries.flatMap((e) => e.tabs.map((t) => t[0]).concat(e.also || []));
  assert.deepStrictEqual(plain(placed.filter((r, i) => placed.indexOf(r) !== i)), [], "no route is listed twice");
  assert.deepStrictEqual(plain(routes.filter((r) => !placed.includes(r))), [], "every route has an entry");
  assert.deepStrictEqual(plain(placed.filter((r) => !routes.includes(r))), [], "every entry's route exists");
  for (const e of entries) assert.ok(c.run("ICONS")[e.icon], "icon for " + e.label);
});

test("R2 old addresses still open: merged pages land on the desk, each old page under its entry and tab", () => {
  const c = loadApp();
  const res = (h) => plain(c.resolveRoute(h));
  assert.deepStrictEqual(res("#/overview"), { name: "desk", arg: "", hash: "desk", moved: true });
  assert.deepStrictEqual(res("#/opportunities"), { name: "desk", arg: "", hash: "desk", moved: true });
  assert.deepStrictEqual(res(""), { name: "desk", arg: "", hash: "desk", moved: true });
  assert.deepStrictEqual(res("#/nonsense/1"), { name: "desk", arg: "", hash: "desk", moved: true });
  assert.deepStrictEqual(res("#/item/9974|sfx:1203"), { name: "item", arg: "9974|sfx:1203", hash: "item/9974|sfx:1203", moved: false });
  assert.deepStrictEqual(res("#/events/3"), { name: "events", arg: "3", hash: "events/3", moved: false });
  const at = (r) => { const x = c.navEntryOf(r); return [x.entry.label, x.tab && (x.tab[1] || null)]; };
  assert.deepStrictEqual(at("cross"), ["Flips", "Neutral ⇄ Faction"]);
  assert.deepStrictEqual(at("vendorflips"), ["Flips", "Vendor"]);
  assert.deepStrictEqual(at("scorecard"), ["Market Trends", "Signals"]);
  assert.deepStrictEqual(at("stockhealth"), ["Holdings", "Inventory health"]);
  assert.deepStrictEqual(at("detracker"), ["Track Record", "Disenchants"]);
  assert.deepStrictEqual(at("guides"), ["AI Advisor", "Gold guides"]);
  assert.deepStrictEqual(at("item"), ["Market Scanner", null]);
  assert.deepStrictEqual(at("opportunities"), ["Trading Desk", null]);
});

test("R2 render marks the active entry and tab, sets the title and follows a merged address", async () => {
  const c = loadApp();
  const el = shell(c);
  c.run("routes.cross.fn = async () => h('div', {}, 'CROSS'); routes.desk.fn = async () => h('div', {}, 'DESK');");
  c.paintNav();
  assert.strictEqual(el["nav-list"].querySelectorAll("a").length, 18);
  c.location.hash = "#/cross";
  await c.render();
  assert.strictEqual(c.text(el.view), "CROSS");
  assert.strictEqual(c.text(el["page-title"]), "Flips");
  const active = el["nav-list"].querySelectorAll("a").filter((a) => a.classList.contains("active"));
  assert.deepStrictEqual(active.map((a) => a.getAttribute("href")), ["#/flips"]);
  assert.strictEqual(active[0].getAttribute("aria-current"), "page");
  const tabs = el["page-tabs"].querySelectorAll("a");
  assert.deepStrictEqual(tabs.map((a) => a.getAttribute("href")), ["#/flips", "#/cross", "#/vendorflips", "#/swing"]);
  assert.deepStrictEqual(tabs.filter((a) => a.getAttribute("aria-current") === "page").map((a) => c.text(a)), ["Neutral ⇄ Faction"]);
  // a merged address: the desk renders, and the address bar is told
  let replaced = null;
  c.history.replaceState = (_a, _b, url) => { replaced = url; };
  c.location.hash = "#/opportunities";
  await c.render();
  assert.strictEqual(c.text(el.view), "DESK");
  assert.strictEqual(replaced, "#/desk");
  assert.strictEqual(c.text(el["page-title"]), "Trading Desk");
  assert.strictEqual(el["page-tabs"].querySelectorAll("a").length, 0, "a single page has no tabs");
});

test("R2 sidebar collapse is remembered", () => {
  const c = loadApp();
  const el = shell(c);
  c.paintNav();
  assert.strictEqual(el.shell.classList.contains("nav-collapsed"), false);
  el["nav-collapse"].onclick();
  assert.strictEqual(el.shell.classList.contains("nav-collapsed"), true);
  assert.strictEqual(el["nav-collapse"].getAttribute("aria-pressed"), "true");
  assert.strictEqual(c.run("store.get('nav.collapsed', false)"), true);
  c.paintNav();                                   // a reload paints it collapsed again
  assert.strictEqual(el.shell.classList.contains("nav-collapsed"), true);
});

test("R2 desk strip: a figure with nothing recorded is null (shown as 'no data'), never 0", () => {
  const c = loadApp();
  const by = (figs) => Object.fromEntries(plain(figs).map((f) => [f.key, f.value]));
  // nothing loaded at all
  assert.deepStrictEqual(by(c.deskFigures({ worth: null, portfolio: null, auctions: null, cart: null, ledger: null })),
    { total: null, liquid: null, portfolio: null, auctions: null, cart: null, today: null });
  // answers that carry zeros because nothing was recorded
  const empty = c.deskFigures({ worth: { account: { gold: 0, gold_known: 0, net_worth: 0 } },
    portfolio: { positions: [{ status: "open", current_value: null }], open_value_live: 0 },
    auctions: { auctions: [], active: 0, listed_value: 0, oldest_seen: null }, cart: [], ledger: { day: { net: 0, transactions: 0 } } });
  assert.deepStrictEqual(by(empty), { total: null, liquid: null, portfolio: null, auctions: null, cart: null, today: null });
  // real figures, including a real zero (a day whose trades cancel out)
  const full = c.deskFigures({ worth: { account: { gold: 1284567, gold_known: 2, net_worth: 1310047, unpriced_types: 0 } },
    portfolio: { positions: [{ status: "open", current_value: 5000 }, { status: "open", current_value: null }, { status: "closed", current_value: 1 }] },
    auctions: { auctions: [{}], active: 1, listed_value: 42000, oldest_seen: 1 },
    cart: [{ q: 5, bought: 2, max: 2000, from: "horde" }, { q: 1, max: 300, from: "horde" }], ledger: { day: { net: 0, transactions: 2 } } });
  assert.deepStrictEqual(by(full), { total: 1310047, liquid: 1284567, portfolio: 5000, auctions: 42000, cart: 3 * 2000 + 300, today: 0 });
  assert.strictEqual(plain(full).find((f) => f.key === "portfolio").note, "1 unpriced");
});

test("R2 desk strip paints 'no data' text for missing figures", async () => {
  const c = loadApp();
  const el = shell(c);
  c.on("GET", "/api/characters/worth", () => ({ json: { account: { gold: 0, gold_known: 0, net_worth: 0 } } }));
  c.on("GET", "/api/portfolio", () => ({ json: { positions: [] } }));
  c.on("GET", "/api/my-auctions", () => ({ status: 500, json: { error: "x" } }));
  c.on("GET", "/api/ledger", () => ({ json: { day: { net: 2000, transactions: 2 } } }));
  await c.paintDeskStrip();
  const cells = el["desk-strip"].querySelectorAll("a");
  assert.strictEqual(cells.length, 6);
  const text = Object.fromEntries(cells.map((a) => [a.dataset.fig, c.text(a.querySelector(".strip-value"))]));
  assert.strictEqual(text.total, "no data");
  assert.strictEqual(text.auctions, "no data");
  assert.match(text.today, /^\+20s/);
  assert.ok(!Object.values(text).some((t) => /^0c$/.test(t)), "no figure reads 0c");
});

test("R1 change and profit cells carry a sign and a direction class, not colour alone", () => {
  const c = loadApp();
  const up = c.trend(0.071), down = c.trend(-0.2), flat = c.trend(0);
  assert.strictEqual(c.text(up), "+7.1%"); assert.ok(up.classList.contains("chg") && up.classList.contains("up"));
  assert.strictEqual(c.text(down), "-20.0%"); assert.ok(down.classList.contains("down"));
  assert.ok(flat.classList.contains("flat"));
  assert.strictEqual(c.text(c.trend(null)), "n/a");
  assert.strictEqual(c.text(c.pnl(12345)), "+1g 23s 45c");
  assert.strictEqual(c.text(c.pnl(-500)), "−5s");
  assert.ok(c.pnl(-500).classList.contains("down") && c.pnl(1).classList.contains("up"));
  assert.strictEqual(c.text(c.pnl(null)), "no data");
  assert.strictEqual(c.text(c.metric("Daily net", null, "", {}).querySelector(".metric-value")), "no data");
  assert.ok(c.fresh(null).classList.contains("bad") && c.text(c.fresh(null)) === "no data");
});

test("R5 lineSegments: a missing value or a hole wider than the gap ends the line (never a zero)", () => {
  const c = loadApp();
  const seg = (p, g) => plain(c.lineSegments(p, g)).map((s) => s.map((q) => q[0]));
  assert.deepStrictEqual(seg([[1, 5], [2, 6], [3, null], [4, 7]]), [[1, 2], [4]]);
  assert.deepStrictEqual(seg([[0, 1], [DAY, 1], [3 * DAY, 1], [4 * DAY, 1]], 1.5 * DAY), [[0, DAY], [3 * DAY, 4 * DAY]]);
  assert.deepStrictEqual(seg([[0, 1], [DAY, 1], [3 * DAY, 1]]), [[0, DAY, 3 * DAY]], "no gap given: one line");
  assert.deepStrictEqual(seg([]), []);
  assert.ok(!c.lineSegments([[1, null], [2, undefined]], DAY).length);
});

test("R5 chartWindow keeps the last N days of observed data; a forecast doesn't move the window", () => {
  const c = loadApp();
  const pts = Array.from({ length: 40 }, (_, i) => [i * DAY, 100 + i]);
  const s = [{ name: "v", points: pts, whiskers: pts.map((p) => [p[0], 1, 2]) }, { name: "f", dash: true, points: [[39 * DAY, 139], [46 * DAY, 150]] }];
  const w = c.chartWindow(s, 7, { name: "u", points: pts });
  assert.strictEqual(w.series[0].points.length, 8);          // days 32..39
  assert.strictEqual(w.series[0].points[0][0], 32 * DAY);
  assert.strictEqual(w.series[0].whiskers.length, 8);
  assert.strictEqual(w.series[1].points.length, 2, "the forecast is kept whole");
  assert.strictEqual(w.bars.points.length, 8);
  assert.strictEqual(c.chartWindow(s, 0).series, s, "0 = everything, untouched");
});

const HOUR = 3600000;
test("hourlyCandles: open is the hour before, gaps are not bridged, larger candles take the real high and low", () => {
  const c = loadApp();
  const utc = "(t) => 0";                                     // bin on UTC so the test doesn't depend on the machine's zone
  const pts = [[0, 100, 5, 1], [HOUR, 110, 6, 1], [2 * HOUR, 90, 7, 1], [5 * HOUR, 120, 8, 2], [6 * HOUR, 120, 9, 1]];
  const one = plain(c.run(`hourlyCandles(${JSON.stringify(pts)}, 1, ${utc})`));
  assert.deepStrictEqual(one.map((k) => [k.t, k.o, k.h, k.l, k.c, k.units, k.linked]), [
    [0, 100, 100, 100, 100, 5, false],                        // nothing before it: opens at its own value
    [HOUR, 100, 110, 100, 110, 6, true],
    [2 * HOUR, 110, 110, 90, 90, 7, true],
    [5 * HOUR, 120, 120, 120, 120, 8, false],                 // hours 3 and 4 have no snapshot: not linked to hour 2
    [6 * HOUR, 120, 120, 120, 120, 9, true]]);
  assert.strictEqual(one.length, 5, "no candle is invented for the missing hours");
  const four = plain(c.run(`hourlyCandles(${JSON.stringify(pts)}, 4, ${utc})`));
  assert.deepStrictEqual(four.map((k) => [k.t, k.o, k.h, k.l, k.c, k.n]), [[0, 100, 110, 90, 90, 3], [4 * HOUR, 120, 120, 120, 120, 2]]);
  // a candle whose previous hour has data opens there, and that value counts toward its high / low
  const linked = plain(c.run(`hourlyCandles(${JSON.stringify([[3 * HOUR, 200, 1, 1], [4 * HOUR, 150, 1, 1], [5 * HOUR, 160, 1, 1]])}, 4, ${utc})`));
  assert.deepStrictEqual(linked.map((k) => [k.o, k.h, k.l, k.c]), [[200, 200, 200, 200], [200, 200, 150, 160]]);
  // zero / missing values are skipped, never drawn as a price of 0
  assert.strictEqual(c.run(`hourlyCandles([[0, 0, 1, 1], null, [${HOUR}, 50, 1, 1]], 1, ${utc})`).length, 1);
  assert.strictEqual(c.run("hourlyCandles([], 1).length"), 0);
});

test("candleChart draws a body per candle, hollow up and filled down, unit bars, a readable tooltip and remembers its buttons", () => {
  const c = loadApp();
  const pts = [];
  for (let i = 0; i < 30; i++) if (i !== 10 && i !== 11) pts.push([i * HOUR, 1000 + (i % 5) * 40 - (i % 3) * 25, 20 + i, 1]);
  const el = mount(c, c.candleChart(pts, { id: "t" }));
  const cs = el.querySelector(".chart-plot")._candles;
  assert.strictEqual(cs.length, 28, "one candle per hour that has data");
  assert.strictEqual(el.querySelectorAll("rect.body").length, 28);
  assert.strictEqual(el.querySelectorAll("rect.vol").length, 28);
  const ups = cs.filter((k) => k.c > k.o).length, downs = cs.filter((k) => k.c < k.o).length;
  assert.strictEqual(el.querySelectorAll("rect.body.up").length, ups);
  assert.strictEqual(el.querySelectorAll("rect.body.down").length, downs);
  assert.strictEqual(el.querySelectorAll("rect.body.flat").length, 28 - ups - downs, "an unchanged hour is neither a rise nor a fall");
  assert.ok(ups > 0 && downs > 0 && ups + downs < 28);
  assert.deepStrictEqual(el.querySelectorAll(".seg").map((g) => g.querySelectorAll("button").map((b) => c.text(b))), [["1h", "4h", "1d"], ["24h", "3d", "7d", "14d", "30d"]]);
  el.querySelector(".chart-plot")._show(1);
  const tip = c.text(el.querySelector(".chart-tip"));
  for (const w of ["Open", "High", "Low", "Close", "Change", "Units listed"]) assert.match(tip, new RegExp(w));
  el.querySelector(".chart-plot")._show(0);
  assert.match(c.text(el.querySelector(".chart-tip")), /no data the hour before/);
  // 24h range keeps only the newest day; the choice is remembered per chart
  el.querySelectorAll(".seg")[1].querySelectorAll("button")[0].click();
  assert.strictEqual(c.run("store.get('candle.range.t', null)"), 1);
  assert.strictEqual(el.querySelector(".chart-plot")._candles.length, 22, "the newest 24 hours, less the two without data");
  el.querySelectorAll(".seg")[0].querySelectorAll("button")[1].click();
  assert.strictEqual(c.run("store.get('candle.step.t', null)"), 4);
  assert.ok(el.querySelector(".chart-plot")._candles.length <= 8);
  assert.match(c.text(el.querySelector(".legend")), /rose \(hollow\).*fell \(filled\)/);
  assert.match(c.text(c.candleChart([[0, 5, 1, 1]])), /Not enough hourly data/);
});

test("R5 lineChart draws gaps as gaps, real min–max whiskers, unit bars and range buttons", () => {
  const c = loadApp();
  const pts = [[0, 100], [DAY, 110], [2 * DAY, 105], [5 * DAY, 120], [6 * DAY, 118]];
  const el = mount(c, c.lineChart([{ name: "Market value", color: "var(--c1)", points: pts, whiskers: [[0, 90, 130], [DAY, 100, 115]] }],
    { days: true, gap: 1.5 * DAY, ranges: true, id: "t", bars: { name: "Units listed", points: [[0, 5], [DAY, null], [2 * DAY, 9]] } }));
  assert.strictEqual(el.querySelectorAll("polyline").length, 2, "two runs: days 0-2 and 5-6");
  assert.strictEqual(el.querySelectorAll("line.whisker").length, 6, "two days with a real min and max (bar + 2 caps each)");
  assert.strictEqual(el.querySelectorAll("rect.vol").length, 2, "a day without a count has no bar");
  assert.deepStrictEqual(el.querySelectorAll(".seg button").map((b) => c.text(b)), ["7d", "30d", "90d", "All"]);
  // no y value is drawn at zero for the missing days: every polyline point is one of the real points
  const drawn = el.querySelectorAll("polyline").flatMap((p) => p.getAttribute("points").split(" ")).length;
  assert.strictEqual(drawn, 5);
  // the crosshair's tooltip reads the values at a stop
  el.querySelector(".chart-plot")._show(0);
  const tip = c.text(el.querySelector(".chart-tip"));
  assert.match(tip, /Market value/); assert.match(tip, /day's min – max/); assert.match(tip, /Units listed5/);
  // range buttons redraw with fewer points and remember the choice
  el.querySelectorAll(".seg button")[0].click();
  assert.strictEqual(c.run("store.get('chart.range.t', null)"), 7);
  // one usable point: an explicit empty state, not an empty frame
  assert.match(c.text(c.lineChart([{ name: "x", color: "red", points: [[0, 1], [1, null]] }])), /Not enough history/);
});

test("R5 balanceTotal sums each character's latest balance, starting once all are known", () => {
  const c = loadApp();
  const hist = [{ character_id: 1, observed_at: 10, copper: 100 }, { character_id: 1, observed_at: 20, copper: 150 },
    { character_id: 2, observed_at: 30, copper: 50 }, { character_id: 1, observed_at: 40, copper: 120 }, { character_id: 2, observed_at: 40, copper: 60 }];
  assert.deepStrictEqual(plain(c.balanceTotal(hist)), [[30, 200], [40, 180]]);
  assert.deepStrictEqual(plain(c.balanceTotal([])), []);
});

test("R5 hbarChart prints signed values; strategyProfitBars leaves out strategies with no sold trade", () => {
  const c = loadApp();
  const el = c.hbarChart([{ label: "A", value: 500 }, { label: "B", value: -200 }, { label: "C", value: null }]);
  assert.strictEqual(el.querySelectorAll(".hbar-fill").length, 2);
  assert.deepStrictEqual(el.querySelectorAll(".hbar-val").map((v) => c.text(v)), ["+5.0s", "-2.0s"]);
  assert.ok(el.querySelectorAll(".hbar-fill")[1].classList.contains("down"));
  const bars = c.strategyProfitBars({ strategies: [{ strategy: "flip", resolved: 3, realised: 900 }, { strategy: "craft", resolved: 0, realised: 0 }] });
  assert.deepStrictEqual(bars.querySelectorAll(".hbar-label").map((v) => c.text(v)), ["Flip"]);
  assert.match(c.text(c.strategyProfitBars({ strategies: [] })), /No sold trades yet/);
});

test("R4 depthLadder: levels cheapest first, running units, the limit line and what a plan buys", () => {
  const c = loadApp();
  const L = [{ unit: 120, quantity: 10, listings: 1 }, { unit: 100, quantity: 5, listings: 1 }, { unit: 150, quantity: 20, listings: 2 }, { unit: 0, quantity: 3 }];
  const d = plain(c.depthLadder(L, 130, 12));
  assert.deepStrictEqual(d.rows.map((r) => [r.unit, r.quantity, r.cum, r.within, r.take]), [[100, 5, 5, true, 5], [120, 10, 15, true, 7], [150, 20, 35, false, 0]]);
  assert.strictEqual(d.limitAt, 2);
  assert.deepStrictEqual([d.filled, d.cost, d.short, d.total, d.maxQty], [12, 5 * 100 + 7 * 120, 0, 35, 20]);
  const short = plain(c.depthLadder(L, 110, 12));
  assert.deepStrictEqual([short.filled, short.short, short.limitAt], [5, 7, 1]);
  assert.strictEqual(c.depthLadder(L, null, 0).limitAt, null, "no limit: no line");
  // listings at the same price are one level
  const same = plain(c.depthLadder([{ unit: 100, quantity: 5, listings: 1 }, { unit: 100, quantity: 7, listings: 2 }, { unit: 90, quantity: 1 }], null, 0));
  assert.deepStrictEqual(same.rows.map((r) => [r.unit, r.quantity, r.listings, r.cum]), [[90, 1, 1, 1], [100, 12, 3, 13]]);
  assert.strictEqual(c.depthLadder(L, 1000, 1).limitAt, 3, "every level under the limit: the line is after the last");
  assert.strictEqual(c.depthLadder(L, 50, 4).limitAt, 0, "nothing under the limit: the line is on top");
  // the component draws one limit line, at that place
  const v = c.ladderView(L, { limit: 130, qty: 12 });
  const kids = v.children.map((k) => k.className.split(" ")[0]);
  assert.deepStrictEqual(kids, ["ladder-head", "ladder-row", "ladder-row", "ladder-limit", "ladder-row"]);
  assert.strictEqual(v.querySelectorAll(".ladder-row.take").length, 2);
  assert.match(c.text(c.ladderView([], {})), /No listings/);
});

test("R4 buyPlanProfit: listings when fresh, the limit when stale, null when it can't be said", () => {
  const c = loadApp();
  const lad = c.depthLadder([{ unit: 100, quantity: 5 }, { unit: 120, quantity: 10 }], 130, 12);
  assert.deepStrictEqual(plain(c.buyPlanProfit({ qty: 12, limit: 130, sell: 200, cut: 0.05, ladder: lad })),
    { units: 12, cost: 1340, profit: Math.round(12 * 190 - 1340), basis: "listings" });
  assert.deepStrictEqual(plain(c.buyPlanProfit({ qty: 10, limit: 130, sell: 200, cut: 0.05, ladder: null })), { units: 10, cost: 1300, profit: 600, basis: "limit" });
  assert.strictEqual(c.buyPlanProfit({ qty: 10, limit: 130, sell: null, cut: 0.05 }), null, "no sell quote");
  assert.strictEqual(c.buyPlanProfit({ qty: 10, limit: 130, sell: 200, cut: null }), null, "unknown AH cut");
  assert.strictEqual(c.buyPlanProfit({ qty: 0, limit: 130, sell: 200, cut: 0.05 }), null);
  const none = c.depthLadder([{ unit: 100, quantity: 5 }], 50, 3);
  assert.strictEqual(c.buyPlanProfit({ qty: 3, limit: 50, sell: 200, cut: 0.05, ladder: none }).profit, null, "nothing fills: no profit figure");
});

test("R4 scanFilter: quality, confidence, live, demand and price bounds", () => {
  const c = loadApp();
  const rows = [{ item_key: "1", quality: 1, live: true, confidence: 0.8, demand_per_day: 3, current: 5000 },
    { item_key: "2", quality: 3, live: false, confidence: 0.3, demand_per_day: null, current: null, avg_30d: 20000 },
    { item_key: "3", quality: 2, live: true, confidence: 0.5, demand_per_day: 1, current: 150 }];
  const keys = (f) => plain(c.scanFilter(rows, { quality: "", live: false, demand: false, conf: 0, min: "", max: "", ...f })).map((r) => r.item_key);
  assert.deepStrictEqual(keys({}), ["1", "2", "3"]);
  assert.deepStrictEqual(keys({ quality: "2" }), ["2", "3"]);
  assert.deepStrictEqual(keys({ live: true }), ["1", "3"]);
  assert.deepStrictEqual(keys({ demand: true }), ["1", "3"]);
  assert.deepStrictEqual(keys({ conf: 0.4 }), ["1", "3"]);
  assert.deepStrictEqual(keys({ min: "40s" }), ["1", "2"], "a stale item is matched on its 30-day average");
  assert.deepStrictEqual(keys({ max: "1g" }), ["1", "3"]);
});

test("R4 table: paging past the page size, and a column picker whose choice is saved", () => {
  const c = loadApp();
  const rows = Array.from({ length: 620 }, (_, i) => ({ n: i, m: i * 2 }));
  const el = mount(c, c.table([{ key: "n", label: "N", fixed: true }, { key: "m", label: "M" }], rows, { id: "pg", pageSize: 250, pick: true, sort: { key: "n", asc: true } }));
  assert.strictEqual(el.querySelectorAll("tbody tr").length, 250);
  assert.match(c.text(el.querySelector(".table-cap")), /Rows 1–250 of 620/);
  assert.match(c.text(el.querySelector(".pager")), /Page 1 of 3/);
  assert.strictEqual(el.querySelector(".pg-prev").disabled, true);
  el.querySelector(".pg-next").click(); el.querySelector(".pg-next").click();
  assert.strictEqual(el.querySelectorAll("tbody tr").length, 120);
  assert.match(c.text(el.querySelector(".table-cap")), /Rows 501–620 of 620/);
  assert.strictEqual(c.text(el.querySelectorAll("tbody tr")[0].querySelector("td")), "500");
  assert.strictEqual(el.querySelector(".pg-next").disabled, true);
  // column picker: only the pickable column is offered; hiding it is remembered
  el.querySelector(".col-btn").click();
  const boxes = el.querySelectorAll(".col-pop input");
  assert.strictEqual(boxes.length, 1, "the fixed column can't be hidden");
  boxes[0].checked = false; boxes[0].dispatchEvent(new c.Event("change"));
  assert.strictEqual(el.querySelectorAll("th").length, 1);
  assert.deepStrictEqual(plain(c.run("store.get('cols.pg', null)")), ["m"]);
  const again = c.table([{ key: "n", label: "N", fixed: true }, { key: "m", label: "M" }], rows.slice(0, 3), { id: "pg", pick: true });
  assert.strictEqual(again.querySelectorAll("th").length, 1, "the saved choice applies the next time");
  // without pageSize the old cap and note stay (TAB-APPB-021)
  const capped = c.table([{ key: "n", label: "N" }], rows, { id: "cap" });
  assert.strictEqual(capped.querySelectorAll("tbody tr").length, 500);
  assert.match(c.text(capped.querySelector(".table-cap")), /Showing the first 500 of 620 rows/);
});

test("R1 panel tabs switch the body and remember the tab", async () => {
  const c = loadApp();
  const el = mount(c, c.panel("Activity", { id: "t", tabs: [{ key: "a", label: "A", render: () => c.h("div", {}, "first") },
    { key: "b", label: "B", render: async () => c.h("div", {}, "second") }] }));
  assert.strictEqual(c.text(el.querySelector(".panel-body")), "first");
  const tabs = el.querySelectorAll(".tabs button");
  assert.strictEqual(tabs[0].getAttribute("aria-selected"), "true");
  tabs[1].click();
  await c.flush();
  assert.strictEqual(c.text(el.querySelector(".panel-body")), "second");
  assert.strictEqual(tabs[1].getAttribute("aria-selected"), "true");
  assert.strictEqual(c.run("store.get('ptab.t', null)"), "b");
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
