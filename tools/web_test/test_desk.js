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

test("R2 the sidebar has 19 entries and every route lives under exactly one of them", () => {
  const c = loadApp();
  const entries = c.run("navEntries()");
  assert.strictEqual(entries.length, 19);          // 19 since Umbral Market (0.27)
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
  assert.deepStrictEqual(at("opportunities"), ["Trading Desk", "Desk"]);
  // 0.25.0 wave B pages are tabs of existing entries (no new sidebar entry)
  assert.deepStrictEqual(at("sessionplan"), ["Trading Desk", "Session plan"]);
  assert.deepStrictEqual(at("missed"), ["Alerts", "Missed deals"]);
  assert.deepStrictEqual(at("patterns"), ["Market Trends", "Weekly patterns"]);
  assert.deepStrictEqual(at("alts"), ["Holdings", "Alts & idle stock"]);
  assert.deepStrictEqual(at("datahealth"), ["Settings", "Data health"]);
});

test("R2 render marks the active entry and tab, sets the title and follows a merged address", async () => {
  const c = loadApp();
  const el = shell(c);
  c.run("routes.cross.fn = async () => h('div', {}, 'CROSS'); routes.desk.fn = async () => h('div', {}, 'DESK');");
  c.paintNav();
  assert.strictEqual(el["nav-list"].querySelectorAll("a").length, 19);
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
  assert.deepStrictEqual(el["page-tabs"].querySelectorAll("a").map((a) => a.getAttribute("href")), ["#/desk", "#/sessionplan"], "the desk's tabs: Desk, Session plan");
  c.run("routes.myauctions.fn = async () => h('div', {}, 'MINE');");
  c.location.hash = "#/myauctions";
  await c.render();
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
    { total: null, liquid: null, portfolio: null, auctions: null, cart: null, today: null, week: null, month: null });
  // answers that carry zeros because nothing was recorded
  const empty = c.deskFigures({ worth: { account: { gold: 0, gold_known: 0, net_worth: 0 } },
    portfolio: { positions: [{ status: "open", current_value: null }], open_value_live: 0 },
    auctions: { auctions: [], active: 0, listed_value: 0, oldest_seen: null }, cart: [], ledger: { day: { net: 0, transactions: 0 } } });
  assert.deepStrictEqual(by(empty), { total: null, liquid: null, portfolio: null, auctions: null, cart: null, today: null, week: null, month: null });
  // real figures, including a real zero (a day whose trades cancel out)
  const full = c.deskFigures({ worth: { account: { gold: 1284567, gold_known: 2, net_worth: 1310047, unpriced_types: 0 } },
    portfolio: { positions: [{ status: "open", current_value: 5000 }, { status: "open", current_value: null }, { status: "closed", current_value: 1 }] },
    auctions: { auctions: [{}], active: 1, listed_value: 42000, oldest_seen: 1 },
    cart: [{ q: 5, bought: 2, max: 2000, from: "horde" }, { q: 1, max: 300, from: "horde" }],
    ledger: { day: { net: 0, transactions: 2 }, week: { net: -700, transactions: 5, income: 100, expense: 800 }, month: { net: 0, transactions: 0 } } });
  // the Desk's old KPI row lives in the strip: realised 24 h / 7 d / 30 d, signed, ACTUAL, "no data" for an empty period
  assert.deepStrictEqual(by(full), { total: 1310047, liquid: 1284567, portfolio: 5000, auctions: 42000, cart: 3 * 2000 + 300, today: 0, week: -700, month: null });
  assert.ok(plain(full).filter((f) => ["today", "week", "month"].includes(f.key)).every((f) => f.actual && f.pnl), "marked actual and signed");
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
  assert.strictEqual(cells.length, 8);
  assert.strictEqual(cells.filter((a) => a.querySelector(".tag-act")).length, 3, "the realised cells carry the ACTUAL tag");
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

// ── Stage 4 (UI roadmap; audit H3, M11): Desk "Open" lands on the row's page with that row selected ──
const RECIPE = (id, name, over = {}) => ({ recipe_id: id, name, profession: "Alchemy", material_cost: 800, net_revenue: 1500, profit: 700, margin: 0.4, roi: 0.8,
  break_even_unit_price: 900, liquidity_units_per_day: 3, complete: true, reagents: [], outputs: [], explain: "x", reasons: [], checks: [], conf: 0.5, age: 60, ...over });
function craftStubs(c, crafting) {
  c.run("state.market = 'forever.us.pvp.horde'; state.chars = [{ character_id: 1, name: 'Alt', level: 60 }]");
  c.on("GET", "/api/settings", () => ({ json: {} }));
  c.on("GET", "/api/craft-plan", () => ({ json: { plan: null } }));
  c.on("GET", "/api/flip-tracker", () => ({ json: { flips: [] } }));
  c.on("GET", "/api/craft-tracker", () => ({ json: { recipes: [] } }));
  c.on("GET", "/api/crafting/cooldowns", () => ({ json: { rows: [] } }));
  c.on("GET", "/api/crafting", () => ({ json: { item_names: {}, by_profession: [{ profession: "Alchemy", recipes: 3 }], missing_items: [], undervalued_materials: [],
    best_immediate: [], best_bulk: [], best_low_capital: [], best_high_capital: [], unprofitable: [], incomplete: [], ...crafting } }));
}

test("Stage 4: a craft or shuffle row's Open carries its key in the address; other rows keep their page", () => {
  const c = loadApp();
  const href = c.run("oppPageHref");
  assert.strictEqual(href({ kind: "craft", page: "crafting", recipe_id: 9100002, item_key: "9100002" }), "#/crafting/9100002");
  assert.strictEqual(href({ kind: "craft", page: "crafting", id: "craft:9100001:a>a" }), "#/crafting/9100001", "Best actions rows: the key from the id");
  assert.strictEqual(href({ kind: "shuffle", page: "shuffles", item_key: "9000003" }), "#/shuffles/9000003");
  assert.strictEqual(href({ kind: "flip", page: "flipping", item_key: "9000003" }), "#/flipping");
  assert.strictEqual(href({ kind: "craft", page: "crafting", id: "x" }), "#/crafting", "no key: the page itself");
  // the address resolves to the page with its argument
  assert.deepStrictEqual(plain(c.resolveRoute("#/crafting/9100002")), { name: "crafting", arg: "9100002", hash: "crafting/9100002", moved: false });
});

test("Stage 4: the board's Open and craft name link to the recipe; the method sits behind the info control", async () => {
  const c = loadApp();
  c.run("state.market = 'forever.us.pvp.horde'");
  const row = (id, kind, page, key, extra) => ({ id, kind, label: kind, page, item_key: key, name: "N" + key, plan: "p", gpd: 10, profit: 9, p10: 8, days: 1, cost: 5, gpd_k: 1, conf: 0.5, cart: null, ...extra });
  c.on("GET", "/api/opportunities", () => ({ json: { rows: [row("craft:9100002:h>h", "craft", "crafting", "9100002", { recipe_id: 9100002 }), row("shuffle:9000003:h>h", "shuffle", "shuffles", "9000003"),
    row("flip:9000001:h>h", "flip", "flipping", "9000001", { cart: { group: "flip", item_key: "9000001", q: 1, max: 9, from: "forever.us.pvp.horde", to: "forever.us.pvp.horde", sell: 12 } })],
    labels: { craft: "Craft", shuffle: "Shuffle", flip: "Flip" }, counts: { craft: 1, shuffle: 1, flip: 1 }, total: 3, measure: "gold per day: expected profit / days until sold", notes: ["Every figure comes from the strategy's own page."], built_at: Date.now() } }));
  c.on("GET", "/api/track-record", () => ({ json: { strategies: [], notes: [], min_resolved: 10 } }));
  const parts = await c.opportunitiesParts();
  const board = mount(c, parts.board);
  const opens = board.querySelectorAll("a.btn");
  assert.deepStrictEqual(opens.map((a) => a.getAttribute("href")), ["#/crafting/9100002", "#/shuffles/9000003"], "Open goes to the row");
  assert.ok(board.querySelectorAll("a[href='#/crafting/9100002']").some((a) => !a.classList.contains("btn")), "the recipe name links there too");
  assert.strictEqual(board.querySelectorAll("button").filter((b) => /\+ Cart/.test(c.text(b))).length, 1, "the flip row still offers + Cart");
  const m = board.querySelector("[data-board-method]");
  assert.ok(/3 of 3 shown/.test(c.text(m)));
  const tip = m.querySelector(".info").getAttribute("data-tip");
  assert.ok(/^Gold per day: expected profit \/ days until sold\. Every figure comes from the strategy's own page\.$/.test(tip), tip);
  assert.ok(!/Every figure comes/.test(c.text(board).replace(tip, "")), "no paragraph under the table");
  assert.ok(board.querySelector(".table-wrap.opp-board.sticky-last"), "board layout class");
});

test("Stage 4: #/crafting/<recipe> selects that recipe on the first list that has it, without saving over your tab", async () => {
  const c = loadApp();
  craftStubs(c, { best_immediate: [RECIPE(1, "Other Potion")], best_bulk: [RECIPE(1, "Other Potion"), RECIPE(9100002, "Sample Healing Potion")] });
  c.run("store.set('craft.tab', 'best_immediate')");
  const page = mount(c, await c.run("routes.crafting.fn")("9100002"));
  await c.flush(60);
  const sel = page.querySelectorAll("tr[data-selected]");
  assert.strictEqual(sel.length, 1);
  assert.ok(/Sample Healing Potion/.test(c.text(sel[0])) && sel[0].classList.contains("selected") && sel[0].getAttribute("aria-current") === "true");
  assert.ok(/Bulk/.test(c.text(page.querySelector(".tabs button.on"))), "the tab that holds it");
  assert.strictEqual(c.run("store.get('craft.tab', null)"), "best_immediate", "your saved tab is kept");
  assert.ok(!page.querySelector("[data-focus-missing]"));
  assert.strictEqual(c.document.activeElement, sel[0], "focus on the selected row");
});

test("Stage 4: a recipe that is in no list says so instead of selecting nothing silently", async () => {
  const c = loadApp();
  craftStubs(c, { best_immediate: [RECIPE(1, "Other Potion")] });
  const page = mount(c, await c.run("routes.crafting.fn")("424242"));
  await c.flush(60);
  assert.ok(!page.querySelector("tr[data-selected]"));
  assert.ok(/not in these lists/.test(c.text(page.querySelector("[data-focus-missing]"))));
  // no address argument: nothing selected, no note
  const c2 = loadApp();
  craftStubs(c2, { best_immediate: [RECIPE(1, "Other Potion")] });
  const p2 = mount(c2, await c2.run("routes.crafting.fn")(""));
  await c2.flush(60);
  assert.ok(!p2.querySelector("tr[data-selected]") && !p2.querySelector("[data-focus-missing]"));
});

test("Stage 4: #/shuffles/<item> selects that shuffle; a filtered-out one is explained", async () => {
  const SH = (item, profit) => ({ start_item: item, buy: { value: 843, kind: "ah" }, route: { kind: "sell", item, price: 1000, value: 950, basis: "live" }, professions: ["Alchemy"], steps: 1,
    profit_per_run: profit, profit_per_unit: profit, roi: 0.5, demand: { level: "low", inputs_per_day: 3 }, sells: [], crafts: [], buys: [], conf: 0.5, age: 60 });
  const c = loadApp();
  c.run("state.market = 'forever.us.pvp.horde'; state.chars = []");
  c.on("GET", "/api/shuffles", () => ({ json: { names: { 9000003: "Sample Vial", 9000007: "Sample Cloth" }, shuffles: [SH(9000007, 900), SH(9000003, 600)], notes: [], recipes_known: 2, starts_considered: 2, enchanters: [], disenchant_bands: 0, cut_rate: 0.05 } }));
  const page = mount(c, await c.run("routes.shuffles.fn")("9000003"));
  await c.flush(60);
  const sel = page.querySelectorAll("tr[data-selected]");
  assert.strictEqual(sel.length, 1);
  assert.ok(/Sample Vial/.test(c.text(sel[0])));
  const c2 = loadApp();
  c2.run("state.market = 'forever.us.pvp.horde'; state.chars = []");
  c2.on("GET", "/api/shuffles", () => ({ json: { names: {}, shuffles: [SH(9000007, 900)], notes: [], recipes_known: 2, starts_considered: 2, enchanters: [], disenchant_bands: 0, cut_rate: 0.05 } }));
  const p2 = mount(c2, await c2.run("routes.shuffles.fn")("9000003"));
  await c2.flush(60);
  assert.ok(/not in this list/.test(c2.text(p2.querySelector("[data-focus-missing]"))));
});

// ── Stage 5 (UI roadmap; audit H4, M10, review L2): the item page and side panel, decision first ──
const ITEM = (over = {}) => ({
  analysis: { name: "Test Ore", live: true, market_value: 855, hist_median_30d: 896, hist_avg_30d: 900, current_min: 635, current_median: 664, observed_at: Date.now() - 600000,
    source: "blizzard_api", days_of_history: 27, listings: 12, units: 140, trends: { "7d": -0.1, "14d": 0.02, "30d": 0.05, "60d": null }, volatility_30d: 0.079, deviation_from_avg: null,
    confidence: 0.03, flags: [{ code: "thin", severity: "warn", detail: "few listings" }], demand: { units_per_day: 13.9, lo80: 10, hi80: 18, label: "rough", method: "lifecycle_v2", caveat: "" }, last_value: null },
  meta: { quality: 1 }, signal: { signal: "WATCH", rule: "r", explanation: "Not enough current or historical data to act on.", confidence: 0.03 },
  buy_quote: { value: 855, label: "live", confidence: 0.5 }, sell_quote: { value: 637, label: "live", confidence: 0.5 },
  history: [], listings: [{ unit: 635, quantity: 10, listings: 1 }, { unit: 700, quantity: 20, listings: 2 }], snapshots: [{ observed_at: Date.now() - 600000, source: "blizzard_api", rows: 12, units: 140, min_unit: 635 }],
  houses: [{ market_id: "forever.us.pvp.horde", here: true, cut_rate: 0.05 }], weekdays: null, depth: null, forecast: null, post_price: null, your_sales: null, ...over });

test("Stage 5: the item page puts the verdict, key strip, price history, buy plan and ladder first; every card stays reachable", async () => {
  const c = loadApp();
  c.run("state.market = 'forever.us.pvp.horde'");
  c.on("GET", "/api/items/9000001", () => ({ json: ITEM() }));
  const page = mount(c, await c.run("routes.item.fn")("9000001"));
  await c.flush(40);
  // Overhaul slice 2: the quote (verdict inside it), the instrument (ticket, chart, depth), the key strip, the sections
  const top = [...page.children].map((e) => e.getAttribute("data-sec") || e.getAttribute("data-item-strip") && "strip" || e.getAttribute("data-item-quote") && "quote" || e.className);
  assert.deepStrictEqual(plain(top.slice(0, 3)), ["quote", "item-main", "strip"], JSON.stringify(top));
  assert.ok(page.querySelector("[data-item-quote] [data-item-verdict]"), "the verdict sits in the quote");
  assert.deepStrictEqual(plain(top.slice(3)), ["prices", "demand", "supply", "sales", "observations"], "collapsible sections (no Houses: one house)");
  const main = page.querySelector(".item-main");
  assert.ok(main.querySelector(".buy-plan") && main.querySelector(".ladder"));
  assert.ok(!main.querySelector(".buy-plan").textContent.includes("Watch"), "the header has Watch already");
  for (const d of page.querySelectorAll("details.item-sec")) assert.ok(!d.hasAttribute("open"), "sections start collapsed");
  // the six figures of the old tiles and quote cards are in the strip
  const strip = c.text(page.querySelector("[data-item-strip]"));
  for (const w of ["Buying it costs", "Selling it fetches", "Current market value", "30-day median / avg", "Current min / median", "Trend & risk", "8s 55c", "6s 37c", "8s 96c", "6s 35c", "6s 64c", "12 listings, 140 units", "27 days"])
    assert.ok(strip.includes(w), w + " in " + strip);
  // every card title of the page is still there
  const titles = page.querySelectorAll(".card h3").map((h3) => c.text(h3).trim());
  for (const t of ["Price history", "Order ticket", "AH depth", "Cost by quantity", "Best days to buy / sell", "Demand", "Your sales", "Best price to post", "Flags", "Current listings (latest snapshot)", "Individual observations"])
    assert.ok(titles.some((x) => x.startsWith(t)), t + " missing from " + titles.join(" | "));
  // L2: no post price says why; raw source keys are words (M9)
  assert.ok(/No post price for this item here/.test(c.text(page)) && /no sales estimate|could be worked out|not current/.test(c.text(page)));
  assert.ok(/Blizzard API/.test(c.text(page)) && !/blizzard_api/.test(c.text(page)));
  // a section remembers that you opened it
  const sec = page.querySelector("details[data-sec=demand]");
  sec.setAttribute("open", ""); sec.open = true; sec.dispatchEvent(new c.Event("toggle"));
  assert.strictEqual(c.run("store.get('item.sec.demand', false)"), true);
});

test("Stage 5: the side panel shows the price, the depth ladder and the buy plan before the charts", async () => {
  const c = loadApp();
  c.run("state.market = 'forever.us.pvp.horde'");
  c.on("GET", "/api/items/9000001", () => ({ json: ITEM() }));
  const el = mount(c, c.itemSidePanel("9000001", () => {}));
  await c.flush(40);
  const order = el.querySelectorAll(".quote, .ladder, .buy-plan, .stat-strip, .side-sec h4").map((e) => e.classList.contains("quote") ? "price" : e.classList.contains("ladder") ? "ladder" : e.classList.contains("buy-plan") ? "plan" : e.classList.contains("stat-strip") ? "strip" : c.text(e));
  const at = (w) => order.findIndex((x) => x === w || String(x).startsWith(w));
  assert.ok(at("price") < at("ladder") && at("ladder") < at("plan") && at("plan") < at("Price history") && at("plan") < at("Hourly candles"), JSON.stringify(order));
  assert.ok(el.querySelector(".buy-plan").textContent.includes("Watch"), "the side panel keeps Watch");
});

test("Stage 5 (M10): confidence is one word everywhere, the number on hover and in the CSV; none is 'unrated', never 0.00", () => {
  const c = loadApp();
  const conf = c.run("conf");
  const low = conf(0.03), high = conf(0.81), none = conf(null);
  assert.strictEqual(c.text(low), "Low"); assert.strictEqual(low.getAttribute("data-csv"), "0.03"); assert.ok(/Confidence 0\.03/.test(low.getAttribute("title")));
  assert.strictEqual(c.text(high), "High"); assert.strictEqual(c.text(conf(0.5)), "Medium");
  assert.strictEqual(c.text(none), "unrated"); assert.ok(!/0\.00/.test(c.text(none) + none.getAttribute("title")));
  assert.strictEqual(c.csvText(low), "0.03");
});

// ── Stage 6 (UI roadmap; audit M1, M2, M7, M9; review M6, M7, L8): one container, one filter bar, one empty state,
// the compact trust badge, words for raw keys ──
test("Stage 6: card() is a panel; empty states are the component (split after the first sentence) and keep the .empty hook", () => {
  const c = loadApp();
  const k = mount(c, c.card(["Title", c.run("info")("x")], c.h("p", {}, "body")));
  assert.ok(k.classList.contains("card") && k.classList.contains("panel") && k.querySelector(".panel-head h3") && /Title/.test(c.text(k.querySelector(".panel-head h3"))));
  assert.ok(k.querySelector(".panel-body p"), "the body sits in the panel body");
  const e = mount(c, c.emptyState("No recipes yet. Open each profession window in game, then Save now."));
  assert.ok(e.classList.contains("empty") && e.classList.contains("empty-state"));
  assert.strictEqual(c.text(e.querySelector(".state-title")), "No recipes yet. ");
  assert.strictEqual(c.text(e), "No recipes yet. Open each profession window in game, then Save now.", "the text reads as before");
  assert.strictEqual(c.text(mount(c, c.emptyState("Use e.g. 5g")).querySelector(".state-title")), "Use e.g. 5g", "no split inside an abbreviation");
  const pnl = mount(c, c.run("emptyPanel")("Your cart is empty. Use + Cart."));
  assert.ok(pnl.classList.contains("card") && pnl.getAttribute("role") === "status");
  const t = mount(c, c.table([{ key: "a", label: "A" }], [], { empty: "Nothing here. Scan first." }));
  assert.ok(t.classList.contains("empty-state") && /Nothing here\. Scan first\./.test(c.text(t)));
});

test("Stage 6 (D8): tables show the compact trust badge; the full text stays in the tooltip, the name and the CSV", () => {
  const c = loadApp();
  const row = { name: "Ore", conf: 0.3, age: 7200, basis: "median", days_of_history: 27, flags: ["stale", "provisional", "estimate"] };
  const box = mount(c, c.table([{ key: "name", label: "Item" }, { key: "x", label: "X" }], [row], { id: "t", trust: true }));
  const b = box.querySelector(".trust");
  assert.ok(b.classList.contains("t-compact") && b.querySelector(".t-conf") && b.querySelector(".t-age") && b.getAttribute("title"), "smoke hooks");
  assert.ok(!b.querySelector(".t-basis") && b.querySelector(".t-flag-stale"), "basis behind +N, stale at full strength");
  assert.strictEqual(c.text(b.querySelector(".t-more")), "+3", "27-day median, provisional history, estimate");
  assert.ok(/provisional history/.test(b.getAttribute("title")) && /27-day median/.test(b.getAttribute("aria-label")));
  assert.strictEqual(c.csvText(b), "Low; stale; 2 h ago; 27-day median; provisional history; estimate", "CSV: the addon's order, 'stale' right after the level word");
  assert.ok(box.querySelector("tr.t-deemph"), "the stale row is still marked");
  const full = mount(c, c.trustBadge(row));
  assert.ok(full.querySelector(".t-basis") && !full.querySelector(".t-more"), "side panels and tiles keep the full badge");
});

test("Stage 6: Crafting shows the profit panel before the coverage table, which is folded; no toolbar on the page", async () => {
  const c = loadApp();
  craftStubs(c, { best_immediate: [RECIPE(1, "Other Potion")] });
  const page = mount(c, await c.run("routes.crafting.fn")(""));
  await c.flush(60);
  assert.strictEqual(page.querySelectorAll(".toolbar").length, 0);
  assert.ok(page.querySelector(".filter-bar"));
  const kids = [...page.children];
  const lists = kids.findIndex((e) => e.classList.contains("craft-lists")), fold = kids.findIndex((e) => e.getAttribute("data-fold") === "craft-coverage");
  assert.ok(lists >= 0 && fold > lists, "profits first");
  assert.ok(!kids[fold].hasAttribute("open") && /Recipes by profession/.test(c.text(kids[fold])), "coverage folded");
  assert.ok(/Recipe profits/.test(c.text(page.querySelector(".craft-lists .panel-head h3"))) && page.querySelector(".craft-lists table"));
});

test("Stage 6: Farming ranks zones in a titled panel with its tabs (kept under farm.tab); the loot type is in words", async () => {
  const c = loadApp();
  c.run("state.market = 'forever.us.pvp.horde'");
  const zone = { zone: "Sample Peaks", median_net_gph: 13550, realized_gph: null, realised_note: "no sale mail", median_raw_gph: 13500, sessions: 1, hours: 2, category: "metal_stone",
    levels: [32], data_as_of: Date.now() - 60000, conf: 0.33, age: null, basis: "sessions", flags: ["estimate"] };
  c.on("GET", "/api/farming", () => ({ json: { rankings: { note: "Rankings use only your recorded sessions.", highest_gph: [zone], low_level: [], mid_level: [zone], level_60: [], cloth: [], profession_materials: [zone], raw_gold: [] }, sessions: [], realized_basis: "b" } }));
  c.run("store.set('farm.tab', 'mid_level')");
  const page = mount(c, await c.run("routes.farming.fn")());
  await c.flush(30);
  const pnl = page.querySelector(".panel");
  assert.ok(/Zone rankings/.test(c.text(pnl.querySelector(".panel-head h3"))) && pnl.querySelector(".panel-head .tabs"));
  assert.strictEqual(pnl.querySelector(".tabs button[aria-selected=true]").getAttribute("data-tab"), "mid_level", "the saved tab");
  assert.ok(/Metal & stone/.test(c.text(pnl)) && !/metal_stone/.test(c.text(pnl)));
  pnl.querySelectorAll(".tabs button")[0].click();
  assert.strictEqual(c.run("store.get('farm.tab', null)"), "highest_gph", "same storage key as before");
});

// ── Stage 9 (UI roadmap; decision D2, audit M12): cyan market line, gold for your own series, every series named ──
test("Stage 9: the market line is --c1 = cyan (--intel); Minimum is a neutral grey line; your balance total is gold; legends name each series", () => {
  const css = require("fs").readFileSync(require("path").join(__dirname, "..", "..", "web", "app.css"), "utf8");
  assert.ok(/--c1: var\(--intel\); --c2: var\(--gold\)/.test(css), "series order of the design system");
  const c = loadApp();
  const hist = [0, 1, 2].map((i) => ({ day: 20790 + i, market_value: 100 + i, min_unit: 90 + i, max_unit: 120, median_unit: 105, units_listed: 10 }));
  const el = mount(c, c.priceHistoryChart({ history: hist, forecast: null }));
  const legend = c.text(el);
  for (const w of ["Market value", "Minimum", "Units listed"]) assert.ok(legend.includes(w), w + " in the legend");
  const strokes = [...new Set(el.querySelectorAll("polyline").map((p) => p.getAttribute("style") || ""))];
  assert.ok(strokes.some((x) => /var\(--c1\)/.test(x)) && strokes.some((x) => /var\(--text-2\)/.test(x)) && !strokes.some((x) => /var\(--c2\)/.test(x)), JSON.stringify(strokes));
  const src = require("fs").readFileSync(require("path").join(__dirname, "..", "..", "web", "app.js"), "utf8");
  assert.ok(/name: "All characters", color: "var\(--gold\)"/.test(src), "your own total balance in gold");
  assert.ok(!/palette = \[[^\]]*var\(--c[35]\)/.test(src), "character lines never in the profit / loss colours");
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
