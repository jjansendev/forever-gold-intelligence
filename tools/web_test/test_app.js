// Dashboard regression tests without a browser: web/app.js runs in node on the tiny DOM (dom.js), with
// fetch answered by per-test stubs. Usage: node tools/web_test/test_app.js  (exit code 1 on a failure).
// core/tests/test_dashboard_js.py runs it as part of the pytest suite.
"use strict";
const assert = require("assert");
const { loadApp } = require("./load_app");

const tests = [];
const test = (name, fn) => tests.push([name, fn]);
const fresh = () => {
  const c = loadApp();
  c.run("if (typeof POLL_SCALE !== \"undefined\") POLL_SCALE = 0.001");
  return c;
};
const toastText = (c) => c.text(c.document.querySelector("#toast"));
const mount = (c, el) => { c.document.body.append(el); return el; };
const change = (c, el) => el.dispatchEvent(new c.Event("change"));
const flush = (c, ms = 30) => c.flush(ms);

// ── GB-037 / APP-010: controls show the error and go back to the server's state ──────────────────
test("GB-037 privacy cloud-AI switch: failed save -> toast, switch back to the server's state", async () => {
  const c = fresh();
  c.on("GET", "/api/privacy", () => ({ json: { cloud_llm_allowed: false, cloud_llm_forced_off: false, disclosure: "d", stored_player_names: 0 } }));
  c.on("GET", "/api/advisor/status", () => ({ json: { ready: false, provider: "none" } }));
  c.on("POST", "/api/settings", () => ({ status: 503, json: { error: "database busy: NOT saved" } }));
  const el = mount(c, c.aiCard({ llm: null }));
  await flush(c);
  let box = el.querySelector("input[type=checkbox]");
  assert.strictEqual(box.checked, false);
  box.checked = true; change(c, box);
  await flush(c);
  assert.match(toastText(c), /Not saved.*NOT saved/);
  box = el.querySelector("input[type=checkbox]");
  assert.strictEqual(box.checked, false, "the switch shows what the server has (off)");
  assert.ok(c.requests.some((r) => r.method === "POST" && r.url === "/api/settings" && r.body["privacy.cloud_llm"] === true));
});

test("GB-037 notification checkbox and min profit: failed save reverts to the server's values", async () => {
  const c = fresh();
  const server = { enabled: true, mac: false, discord: false, buy_signals: true, price_alerts: true, vendor_flips: true, undercuts: true, min_profit: 20000 };
  c.on("GET", "/api/alert-settings", () => ({ json: { ...server } }));
  c.on("POST", "/api/alert-settings", (r) => (r.body.min_profit === "zz" ? { status: 400, json: { error: "min_profit: enter an amount like 5g or 50s", field: "min_profit" } }
    : { status: 503, json: { error: "busy" } }));
  const el = mount(c, c.notifyCard());
  await flush(c);
  const box = el.querySelector("input[data-setting=enabled]");
  box.checked = false; change(c, box);
  await flush(c);
  assert.strictEqual(box.checked, true, "back to the server's 'on'");
  assert.match(toastText(c), /Not saved/);
  const minp = el.querySelector("input[data-setting=min_profit]");
  minp.value = "zz"; change(c, minp);
  await flush(c);
  assert.match(toastText(c), /min_profit: enter an amount/);
  assert.strictEqual(minp.value, c.fmtGold(20000), "the field shows the saved amount again");
});

test("GB-037 notification checkbox: success shows the server's answer", async () => {
  const c = fresh();
  c.on("GET", "/api/alert-settings", () => ({ json: { enabled: false, min_profit: 0 } }));
  c.on("POST", "/api/alert-settings", () => ({ json: { enabled: true, min_profit: 0 } }));
  const el = mount(c, c.notifyCard());
  await flush(c);
  const box = el.querySelector("input[data-setting=enabled]");
  box.checked = true; change(c, box);
  await flush(c);
  assert.strictEqual(box.checked, true);
  assert.strictEqual(toastText(c), "Saved.");
});

test("GB-037 remote view toggle: failed turn-on says so and repaints the server's state", async () => {
  const c = fresh();
  c.on("GET", "/api/remote", () => ({ json: { enabled: false } }));
  c.on("POST", "/api/remote", () => ({ status: 503, json: { error: "busy" } }));
  const el = mount(c, c.remoteCard());
  await flush(c);
  const btn = el.querySelectorAll("button").find((b) => c.text(b) === "Turn on");
  btn.click();
  await flush(c);
  assert.match(toastText(c), /Not saved \(turn on\): busy/);
  assert.ok(el.querySelectorAll("button").some((b) => c.text(b) === "Turn on"), "still shows Off / Turn on");
});

test("GB-037 Compact: a refused start says so and re-reads the card", async () => {
  const c = fresh();
  let gets = 0;
  c.on("GET", "/api/db-compact", () => { gets++; return { json: { requested: false, size_mb: 10, free_mb: 1 } }; });
  c.on("POST", "/api/db-compact", () => ({ status: 409, json: { error: "a backup is running" } }));
  const el = mount(c, c.dbCompactCard());
  await flush(c);
  el.querySelectorAll("button").find((b) => /Compact/.test(c.text(b))).click();
  await flush(c);
  assert.match(toastText(c), /Not saved \(Compact\): a backup is running/);
  assert.strictEqual(gets, 2, "the card was loaded again from the server");
});

test("GB-037 saveControl: server unreachable for the re-read -> previous value", async () => {
  const c = fresh();
  let v = "new";
  const r = await c.saveControl(async () => { throw new Error("can't reach Gold Intel"); },
    { set: (x) => { v = x; }, prev: "old", reload: async () => { throw new Error("down"); } });
  assert.strictEqual(r, undefined);
  assert.strictEqual(v, "old");
  assert.match(toastText(c), /Not saved: can't reach/);
});

// ── GB-115 / APP-015: polls stop ──────────────────────────────────────────────────────────────────
test("GB-115 poll gives up after POLL_MAX_FAILS failures in a row and says so", async () => {
  const c = fresh();
  const el = mount(c, c.h("div"));
  let n = 0;
  c.pollWhile(el, async () => { n++; throw new Error("down"); }, () => {}, () => true, 10);
  await flush(c, 1500);
  assert.strictEqual(n, c.run("POLL_MAX_FAILS"));
  assert.ok(el.querySelector(".poll-stopped"));
  const before = n; await flush(c, 300);
  assert.strictEqual(n, before, "no further requests");
});

test("GB-115 poll stops when the card has left the page", async () => {
  const c = fresh();
  const el = mount(c, c.h("div"));
  let n = 0;
  c.pollWhile(el, async () => { n++; return { busy: true }; }, () => {}, (d) => d.busy, 10);
  await flush(c, 100);
  assert.ok(n >= 1);
  el.remove();
  const before = n; await flush(c, 300);
  assert.ok(n <= before + 1, "at most the request in flight");
});

test("GB-115 backups card polls while busy and stops when done", async () => {
  const c = fresh();
  let n = 0, started = false;
  c.on("GET", "/api/backups", () => { if (started) n++; return { json: { enabled: true, keep: 5, dir: "/x", busy: started && n < 3, backups: [] } }; });
  c.on("POST", "/api/backups/create", () => (started = true) && ({ json: { enabled: true, keep: 5, dir: "/x", busy: true, backups: [] } }));
  const el = mount(c, c.backupsCard());
  await flush(c);
  el.querySelectorAll("button").find((b) => c.text(b) === "Back up now").click();
  await flush(c, 500);
  const at = n; await flush(c, 300);
  assert.strictEqual(n, at, "stopped once the backup was no longer busy");
  assert.ok(n >= 3);
});

// ── GB-116 / APP-016: only the deals shown are marked seen ───────────────────────────────────────
test("GB-116 the Alerts page marks seen only the unseen deals it shows", async () => {
  const c = fresh();
  const deals = [{ alert_key: "a", kind: "flip", title: "A", created_at: 3, seen_at: null },
    { alert_key: "b", kind: "flip", title: "B", created_at: 2, seen_at: 5 }, { alert_key: "c", kind: "flip", title: "C", created_at: 1, seen_at: null }];
  assert.deepStrictEqual(c.run("dealsToMarkSeen")(deals), ["a", "c"]);
  c.on("GET", "/api/deals", () => ({ json: { deals, unseen: 7 } }));
  c.on("POST", "/api/deals/seen", () => ({ json: { ok: true } }));
  const page = await c.run("routes").alerts.fn();
  await flush(c);
  const seen = c.requests.find((r) => r.method === "POST" && r.url === "/api/deals/seen");
  assert.deepStrictEqual(seen.body, { keys: ["a", "c"] });
  assert.match(c.text(page), /5 older unseen deal\(s\) aren't shown/);
});

// ── GB-117 / APP-017: cart card ───────────────────────────────────────────────────────────────────
test("GB-117 cart Max cost sorts on what it shows (units still to buy) and onlyGroup filters", async () => {
  const c = fresh();
  c.run(`Cart.items = [
    { k: "x", group: "item", id: 1, name: "Bought most", q: 100, bought: 99, max: 100, from: "horde", to: "" },
    { k: "y", group: "item", id: 2, name: "None bought", q: 10, bought: 0, max: 100, from: "horde", to: "" },
    { k: "z", group: "flip", id: 3, name: "A flip", q: 1, max: 5, from: "horde", to: "horde" }];
    Cart.changed = Cart.changed || (() => {});`);
  c.localStorage.setItem("gi.sort.cart.item", JSON.stringify({ key: "cost", asc: false }));
  const el = mount(c, c.cartCard());
  c.run("Cart.changed && Cart.changed()");
  await flush(c);
  const names = el.querySelectorAll("tbody tr").map((tr) => c.text(tr)).filter((t) => /Bought most|None bought/.test(t));
  assert.ok(names.length === 2, "two item rows: " + names.length);
  assert.match(names[0], /None bought/, "10 left x 100 > 1 left x 100 (sorting on q put 'Bought most' first)");
  const only = mount(c, c.cartCard("flip"));
  c.run("Cart.changed && Cart.changed()");
  await flush(c);
  const txt = c.text(only);
  assert.ok(/A flip/.test(txt) && !/None bought/.test(txt), "cartCard('flip') shows only the flip group");
});

// ── Fit to my capital (cart): a view of the saved cart divided by the capital, never a change to it ─────
test("cart Fit to my capital: asks the app, shows buy N of M and the total vs capital; off hides it", async () => {
  const c = fresh();
  c.run(`Cart.items = [
    { k: "a", group: "flip", id: 1, name: "Linen", q: 10, bought: 2, max: 100, from: "horde", to: "horde", profit_unit: 50 },
    { k: "b", group: "flip", id: 2, name: "Ore", q: 5, bought: 0, max: 1000, from: "horde", to: "horde" }];
    Cart.dirty = () => false;`);
  const answer = (mode) => ({ json: { mode, house: "all", capital: 2000, spent: 1800, total: 5800, left: 200, source: "saved", saved_capital: 3000, reserve: 1000,
    houses: [{ house: "horde", lines: 2, spent: 1800, total: 5800 }],
    lines: [{ k: "a", q: 8, max: 100, p: 50, n: 8, cost: 800, state: "all" }, { k: "b", q: 5, max: 1000, p: null, n: 1, cost: 1000, state: "part" }] } });
  c.on("GET", "/api/cart/allocation", (r) => answer(new URL("http://x" + r.url).searchParams.get("mode")));
  const el = mount(c, c.cartCard());
  await flush(c);
  assert.ok(!c.requests.some((r) => r.url.startsWith("/api/cart/allocation")), "off by default: no request");
  const box = el.querySelectorAll("input").find((i) => i.getAttribute("type") === "checkbox");
  box.checked = true; change(c, box);
  await flush(c, 60);
  const q = c.requests.filter((r) => r.url.startsWith("/api/cart/allocation"));
  assert.strictEqual(q.length, 1, "one request");
  assert.match(q[0].url, /mode=best/); assert.match(q[0].url, /house=all/); assert.doesNotMatch(q[0].url, /capital=/);
  const txt = c.text(el);
  assert.match(txt, /buy 8 of 8/); assert.match(txt, /buy 1 of 5/); assert.match(txt, /doesn't fit|part/);
  assert.match(txt, /Spend .* of .*saved capital .* reserve/, txt.slice(0, 400));
  // the mode and an amount: a new request with them
  const sel = el.querySelectorAll("select")[0];
  sel.value = "prop"; change(c, sel);
  await flush(c, 60);
  const amount = el.querySelectorAll("input").find((i) => i.getAttribute("placeholder") === "saved capital");
  amount.value = "500g"; change(c, amount);
  await flush(c, 60);
  const last = c.requests.filter((r) => r.url.startsWith("/api/cart/allocation")).pop();
  assert.match(last.url, /mode=prop/); assert.match(last.url, /capital=500g/);
  assert.strictEqual(c.run("Cart.items[0].q"), 10, "the cart itself is unchanged");
  const box2 = el.querySelectorAll("input").find((i) => i.getAttribute("type") === "checkbox");
  box2.checked = false; change(c, box2);
  await flush(c);
  assert.doesNotMatch(c.text(el), /buy 8 of 8/, "off: the Fit column is gone");
});

// ── Fit to my capital -> the quantities the game gets (cartgame, 2026-11-29) ─────────────────────────
const fitAnswer = { json: { mode: "best", house: "all", capital: 2000, spent: 1800, total: 5800, left: 200, source: "override", saved_capital: null, reserve: 0,
  houses: [{ house: "alliance", lines: 2, spent: 1800, total: 5800 }],
  lines: [{ k: "a", q: 8, max: 100, p: 50, n: 8, cost: 800, state: "all" }, { k: "b", q: 5, max: 1000, p: null, n: 1, cost: 1000, state: "part" }] } };
const fitCart = (c) => c.run(`Cart.items = [
    { k: "a", group: "cross", id: 1, name: "Linen", q: 10, bought: 2, max: 100, from: "alliance", to: "neutral", profit_unit: 50 },
    { k: "b", group: "cross", id: 2, name: "Ore", q: 5, bought: 0, max: 1000, from: "alliance", to: "neutral" }];
    Cart.dirty = () => false;`);
async function fitOn(c, el) {
  const box = el.querySelectorAll("input").find((i) => i.getAttribute("type") === "checkbox");
  box.checked = true; change(c, box);
  await flush(c, 60);
}
test("cart Fit on: Qty shows the split (bold) of the line's quantity; Send to game posts fit", async () => {
  const c = fresh();
  fitCart(c);
  c.on("GET", "/api/cart/allocation", () => fitAnswer);
  let posted = null;
  c.on("POST", "/api/cart", (r) => { posted = r.body; return { json: { items: r.body.items, rev: 2, dropped: [], sending: false, addon_data: { state: "ok", written_at: Date.now() }, fit_sent: { lines: 2, capital: 2000, mode: "best" } } }; });
  const el = mount(c, c.cartCard());
  await fitOn(c, el);
  const cells = el.querySelectorAll(".fit-qty").map((x) => c.text(x));
  assert.ok(cells.some((t) => /^1 of/.test(t)), "Ore: bold 1 of the input (5): " + JSON.stringify(cells));
  assert.ok(!cells.some((t) => /^10 of/.test(t)), "Linen: 2 bought + 8 = 10 = the whole line: plain input");
  assert.match(c.text(el), /Where to buy: Alliance AH: 2/);
  const sendBtn = el.querySelectorAll("button").find((b) => /Send to game/.test(c.text(b)));
  assert.match(c.text(sendBtn), /capital split/);
  sendBtn.dispatchEvent(new c.Event("click"));
  await flush(c, 60);
  assert.ok(posted && posted.send === true, "sent");
  assert.deepStrictEqual(JSON.parse(JSON.stringify(posted.fit)), { on: true, mode: "best", house: "all" }, "fit in the payload");
  assert.strictEqual(posted.items[1].q, 5, "the cart's own quantity is posted; the app applies the split to the file");
  assert.match(c.text(el), /\/reload/, "says /reload");
  assert.match(c.text(el), /capital split/);
});
test("cart Fit off: Send to game posts no fit (the full quantities)", async () => {
  const c = fresh();
  fitCart(c);
  let posted = null;
  c.on("POST", "/api/cart", (r) => { posted = r.body; return { json: { items: r.body.items, rev: 2, dropped: [], sending: false, addon_data: { state: "ok", written_at: Date.now() } } }; });
  const el = mount(c, c.cartCard());
  await flush(c);
  el.querySelectorAll("button").find((b) => c.text(b) === "Send to game").dispatchEvent(new c.Event("click"));
  await flush(c, 60);
  assert.ok(posted && posted.send === true && posted.fit === undefined, "no fit: " + JSON.stringify(posted && posted.fit));
});
test("cart Apply to cart writes the split with q0; Restore full quantities puts it back", async () => {
  const c = fresh();
  fitCart(c);
  c.on("GET", "/api/cart/allocation", () => fitAnswer);
  const posts = [];
  c.on("POST", "/api/cart", (r) => { posts.push(JSON.parse(JSON.stringify(r.body))); return { json: { items: r.body.items, rev: 3, dropped: [] } }; });
  const el = mount(c, c.cartCard());
  await fitOn(c, el);
  el.querySelectorAll("button").find((b) => c.text(b) === "Apply to cart").dispatchEvent(new c.Event("click"));
  await flush(c, 60);
  const ap = posts.pop();
  const ore = ap.items.find((x) => x.k === "b"), linen = ap.items.find((x) => x.k === "a");
  assert.ok(ore.q === 1 && ore.q0 === 5, "Ore: 1 of 5 " + JSON.stringify(ore));
  assert.ok(linen.q === 10 && linen.q0 === undefined, "Linen fits: unchanged");
  assert.ok(ap.edited.includes("b"), "sent as an edit of that line");
  const restore = el.querySelectorAll("button").find((b) => c.text(b) === "Restore full quantities");
  assert.ok(restore, "Restore offered");
  restore.dispatchEvent(new c.Event("click"));
  await flush(c, 60);
  const rs = posts.pop().items.find((x) => x.k === "b");
  assert.ok(rs.q === 5 && rs.q0 === undefined, "Ore back to 5 " + JSON.stringify(rs));
});

// ── GB-122: the Flipping page's strategy is saved in the app ───────────────────────────────────────
test("GB-122 choosing a strategy saves flip_strategy; a failed save puts the saved one back", async () => {
  const c = fresh();
  let fail = false;
  c.on("POST", "/api/settings", (r) => (fail ? { status: 503, json: { error: "busy" } } : { json: { flip_strategy: r.body.flip_strategy } }));
  c.on("GET", "/api/settings", () => ({ json: { flip_strategy: "aggressive" } }));
  const sel = c.h("select", {}, ["conservative", "balanced", "aggressive"].map((v) => c.h("option", { value: v, selected: v === "balanced" }, v)));
  sel.dataset.saved = "balanced";
  sel.value = "aggressive";
  await c.saveFlipStrategy(sel);
  assert.deepStrictEqual(c.requests.filter((r) => r.method === "POST").map((r) => r.body), [{ flip_strategy: "aggressive" }]);
  assert.strictEqual(sel.dataset.saved, "aggressive");
  fail = true; sel.value = "conservative";
  await c.saveFlipStrategy(sel);
  assert.strictEqual(sel.value, "aggressive", "back to what the app has");
});

// ── GB-123: user costs editor (decision 14) ────────────────────────────────────────────────────────
test("GB-123 the costs editor saves user_costs, edits and removes; a failed save shows the server's list", async () => {
  const c = fresh();
  let server = { 2589: 1500 }, fail = false;
  c.on("GET", "/api/settings", () => ({ json: { user_costs: { ...server } } }));
  c.on("POST", "/api/settings", (r) => {
    if (fail) return { status: 503, json: { error: "busy" } };
    server = Object.fromEntries(Object.entries(r.body.user_costs).map(([k, v]) => [k, typeof v === "number" ? v : c.parseMoney(v)]));
    return { json: { user_costs: { ...server } } };
  });
  const el = mount(c, c.userCostsCard({ user_costs: { ...server } }));
  const inp = el.querySelector("input[data-cost]");
  assert.strictEqual(inp.value, c.fmtGold(1500));
  inp.value = "2s"; change(c, inp);
  await flush(c);
  assert.deepStrictEqual(server, { 2589: 200 });
  fail = true;
  el.querySelector("input[data-cost]").value = "9g"; change(c, el.querySelector("input[data-cost]"));
  await flush(c);
  assert.strictEqual(el.querySelector("input[data-cost]").value, c.fmtGold(200), "back to the saved cost");
  fail = false;
  el.querySelectorAll("button").find((b) => b.getAttribute("title") === "Remove").click();
  await flush(c);
  assert.deepStrictEqual(server, {});
  assert.match(c.text(el), /No costs yet/);
});

test("GB-123 'My acquisition costs' is offered only when costs exist", async () => {
  const c = fresh();
  let costs = {};
  c.on("GET", "/api/settings", () => ({ json: { user_costs: costs } }));
  assert.strictEqual(await c.userCostCount(), 0);
  costs = { 1: 5, 2: 6 };
  c.clientCacheClear();
  assert.strictEqual(await c.userCostCount(), 2);
});

// ── GB-124: the scheduled sync's result on Settings ───────────────────────────────────────────────
test("GB-124 Data sources shows the scheduled Blizzard sync's error or result", () => {
  const c = fresh();
  const bad = c.dataSourcesCard({ sources: [], last_scheduled_sync: { error: "401 invalid client", at: Date.now() - 120000 } });
  assert.match(c.text(bad), /Scheduled Blizzard sync failed 2 min ago: 401 invalid client/);
  assert.ok(bad.querySelector("[role=alert]"));
  const ok = c.dataSourcesCard({ sources: [], last_scheduled_sync: { batches: 3, accepted: 1200, alerts_fired: 1, at: Date.now() } });
  assert.match(c.text(ok), /Scheduled Blizzard sync just now: 3 snapshot\(s\), 1,200 listings, 1 alert/);
  assert.ok(!/Scheduled/.test(c.text(c.dataSourcesCard({ sources: [] }))));
});

test("GB-160 the capital planner's bankroll and reserve are saved in the app", async () => {
  const c = fresh();
  c.on("POST", "/api/settings", (r) => ({ json: r.body }));
  await c.saveCapital("50g", "10g");
  assert.deepStrictEqual(c.requests.find((r) => r.method === "POST").body, { capital: "50g", reserve: "10g" });
  assert.strictEqual(await c.saveCapital(" ", ""), undefined);
  assert.strictEqual(c.requests.filter((r) => r.method === "POST").length, 1, "nothing to save: no request");
});

// ── GB-121: the shell says what it waits for while /api/status is slow ─────────────────────────────
test("GB-121 boot paints 'Loading', then 'database is busy', then the page once status answers", async () => {
  const c = fresh();
  const view = mount(c, c.h("div", { id: "view" }));
  c.run("setupFinder = () => {}; setupNavToggle = () => {}; applyStreamer = () => {}; paintChrome = () => {};"
    + " startLiveUpdates = () => {}; render = () => { document.querySelector('#view').replaceChildren('PAGE'); };");
  let answer;
  c.on("GET", "/api/status", () => new Promise((res) => { answer = res; }));
  const done = c.boot();
  await flush(c, 50);
  assert.match(c.text(view), /Loading Gold Intel/);
  await flush(c, 4100);
  assert.match(c.text(view), /database is busy/);
  answer({ json: { markets: [], counts: {} } });
  await done;
  assert.strictEqual(c.text(view), "PAGE");
});

test("GB-121 boot shows the error when status fails (not a blank page)", async () => {
  const c = fresh();
  const view = mount(c, c.h("div", { id: "view" }));
  c.run("setupFinder = () => {}; setupNavToggle = () => {}; applyStreamer = () => {};");
  c.on("GET", "/api/status", () => ({ status: 503, json: { error: "database busy: try again" } }));
  await c.boot();
  assert.match(c.text(view), /Could not load: database busy/);
});

// ── GB-039 / APP-004: ages on kept copies ─────────────────────────────────────────────────────────
test("GB-039 shiftAges moves every age on, nested, without touching other numbers", () => {
  const c = fresh();
  const d = { rows: [{ age: 60, conf: 0.8, quote: { age_s: 60, value: 5 } }, { age: null }], n: 3 };
  c.shiftAges(d, 120.7);
  assert.deepStrictEqual(d, { rows: [{ age: 180, conf: 0.8, quote: { age_s: 180, value: 5 } }, { age: null }], n: 3 });
});

test("GB-039 a page from the browser's cache shows its age plus the time it was kept", async () => {
  const c = fresh();
  c.on("GET", "/api/vendor-flips", () => ({ json: { rows: [{ item_id: 1, age: 1105 }] }, headers: { "X-GI-Built-At": "1700000000000" } }));
  const a = await c.api("/api/vendor-flips?market=m");
  assert.strictEqual(a.rows[0].age, 1105);
  const hit = c.run("clientCache").get("/api/vendor-flips?market=m");
  assert.strictEqual(hit.built, 1700000000000, "the server's build time is kept with the copy");
  hit.at -= 75_000;                                  // the repro: the same page 75 s later
  const b = await c.api("/api/vendor-flips?market=m");
  assert.strictEqual(b.rows[0].age, 1180);
  assert.strictEqual(c.requests.filter((r) => r.url.startsWith("/api/vendor-flips")).length, 1, "served from the kept copy");
  assert.strictEqual(c.trustOf(b.rows[0]).age, 1180);
});

// ── App update progress: the header's wheel, its polling, the restart and the Settings steps ─────
const UPD_NOW = 1_000_000_000_000;
const upd = (phase, more = {}) => ({ phase, kind: "install", trigger: "manual", mode: "git", started_at: UPD_NOW - 30_000,
  updated_at: UPD_NOW - 1000, server_now: UPD_NOW, active: ["checking", "backing_up", "downloading", "installing", "restarting"].includes(phase), ...more });
const header = (c) => c.document.querySelector("#upd-status");
const stopPolls = (c) => c.run("clearTimeout(versionTimer)");

test("update header: a spinning wheel and the step while active, polite live region", () => {
  const c = fresh();
  c.paintUpdateState(upd("checking", { kind: "check" }));
  const el = header(c);
  assert.strictEqual(c.text(el), "Checking for updates…");
  assert.strictEqual(el.getAttribute("role"), "status");
  assert.strictEqual(el.getAttribute("aria-live"), "polite");
  assert.ok(el.querySelector(".upd-wheel") && !el.querySelector(".upd-wheel").classList.contains("static"));
  assert.strictEqual(el.querySelector(".upd-wheel").getAttribute("aria-hidden"), "true");
  c.paintUpdateState(upd("downloading", { percent: 45 }));
  assert.strictEqual(c.text(header(c)), "Downloading update 45%…");
  c.paintUpdateState(upd("downloading"));
  assert.strictEqual(c.text(header(c)), "Downloading update…");
  c.paintUpdateState(upd("backing_up"));
  assert.strictEqual(c.text(header(c)), "Backing up before updating…");
  c.paintUpdateState(upd("installing", { step: "testing the new version" }));
  assert.strictEqual(c.text(header(c)), "Installing…");
  c.paintUpdateState(upd("restarting"));
  assert.strictEqual(c.text(header(c)), "Restarting…");
  assert.ok(header(c).classList.contains("busy"));
  c.paintUpdateState(upd("idle", { kind: undefined }));
  assert.strictEqual(header(c).hidden, true);
  assert.strictEqual(c.text(header(c)), "");
  assert.strictEqual(c.document.querySelectorAll("#upd-status").length, 1, "one live region, kept in place");
});

test("update header: green 'Updated to X' for a minute, then nothing", () => {
  const c = fresh();
  c.paintUpdateState(upd("done", { version: "v1.1.0", updated_at: UPD_NOW - 20_000 }));
  assert.strictEqual(c.text(header(c)), "✓Updated to v1.1.0");
  assert.ok(header(c).classList.contains("ok"));
  c.paintUpdateState(upd("done", { version: "v1.1.0", updated_at: UPD_NOW - 61_000 }));
  assert.strictEqual(header(c).hidden, true);
  c.paintUpdateState(upd("up_to_date", { kind: "check" }));
  assert.strictEqual(header(c).hidden, true, "a check that found nothing shows nothing");
});

test("update header: red 'Update failed' opens details; Dismiss and Retry", async () => {
  const c = fresh();
  let seenBody = null, checks = 0;
  c.on("POST", "/api/app-update/seen", (r) => { seenBody = r.body; return { json: { ok: true } }; });
  c.on("GET", "/api/app-update", () => ({ json: { enabled: true, mode: "git", newer: false } }));
  c.on("POST", "/api/app-update/check", () => { checks++; return { json: { enabled: true } }; });
  c.on("GET", "/api/version", () => ({ json: { boot: "A", game: "g", market: "m", app_update_state: upd("idle") } }));
  const st = upd("failed", { error: "the new version failed its self-test", failed_phase: "installing", seen: false });
  c.paintUpdateState(st);
  const el = header(c);
  assert.ok(el.classList.contains("bad"));
  assert.match(c.text(el), /^!Update failed: the new version failed its self-test$/);
  el.querySelector("button").click();
  await flush(c);
  let dlg = c.document.querySelector(".modal");
  assert.match(c.text(dlg), /stopped while installing: the new version failed its self-test/);
  assert.match(c.text(dlg), /still on the version you had/);
  dlg.querySelectorAll("button").find((b) => c.text(b) === "Dismiss").click();
  await flush(c);
  assert.deepStrictEqual(seenBody, { state: true });
  assert.strictEqual(header(c).hidden, true, "dismissed");
  c.paintUpdateState(st);
  header(c).querySelector("button").click();
  await flush(c);
  dlg = c.document.querySelector(".modal");
  dlg.dispatchEvent(new c.Event("submit"));                    // Retry (the primary button)
  await flush(c, 60);
  assert.strictEqual(checks, 1, "no update offered any more: Retry checks again");
  stopPolls(c);
  // a background check that couldn't reach GitHub: Settings only, not red in every page's header
  c.paintUpdateState(upd("failed", { kind: "check", trigger: "automatic", error: "offline" }));
  assert.strictEqual(header(c).hidden, true);
  c.paintUpdateState(upd("failed", { kind: "check", trigger: "manual", error: "offline" }));
  assert.match(c.text(header(c)), /Update failed: offline/);
});

test("update header: stalled says so instead of spinning forever", () => {
  const c = fresh();
  c.paintUpdateState(upd("stalled", { stalled_phase: "downloading", stalled_for_s: 720 }));
  assert.match(c.text(header(c)), /Update stalled: no progress for 12 min/);
  assert.ok(!header(c).querySelector(".upd-wheel"));
});

test("update header: prefers-reduced-motion shows a still indicator", () => {
  const c = fresh();
  c.matchMedia = (q) => ({ matches: q === "(prefers-reduced-motion: reduce)" });
  c.paintUpdateState(upd("installing"));
  assert.ok(header(c).querySelector(".upd-wheel").classList.contains("static"));
  c.matchMedia = () => ({ matches: false });
  c.paintUpdateState(upd("restarting"));
  assert.ok(!header(c).querySelector(".upd-wheel").classList.contains("static"));
});

test("update polling: fast only while an update runs, slow otherwise, backs off on failures", async () => {
  const c = fresh();
  assert.strictEqual(c.nextVersionDelay(), c.run("POLL_SLOW_MS"));
  c.paintUpdateState(upd("downloading"));
  assert.strictEqual(c.nextVersionDelay(), c.run("UPD_FAST_MS"));
  assert.ok(c.run("UPD_FAST_MS") <= 2000 && c.run("POLL_SLOW_MS") >= 5000);
  c.paintUpdateState(upd("up_to_date", { kind: "check" }));
  assert.strictEqual(c.nextVersionDelay(), c.run("POLL_SLOW_MS"));
  c.run("versionFails = 3");
  assert.strictEqual(c.nextVersionDelay(), 40000);
  c.run("versionFails = 9");
  assert.strictEqual(c.nextVersionDelay(), 60000, "capped at 60 s (GB-115)");
  c.run("versionFails = 0");
  // the real poll: the delay it schedules after each answer (recorded, not timed: timer resolution on
  // Windows is ~15 ms, so counting requests in a wall-clock window made this test flaky there)
  let active = true;
  const delays = [];
  const realSet = c.setTimeout;
  c.setTimeout = (fn, ms, ...a) => { delays.push(ms); return realSet(fn, ms, ...a); };
  c.on("GET", "/api/version", () => ({ json: { boot: "A", game: "g", market: "m", app_update_state: active ? upd("installing") : upd("idle") } }));
  const scale = c.run("typeof POLL_SCALE !== 'undefined' ? POLL_SCALE : 1");
  c.scheduleVersionPoll(0);
  await flush(c, 60);
  const fastDelays = delays.slice(1);                 // [0] is the immediate first poll
  active = false;
  await flush(c, 60);
  const slowDelays = delays.slice(1 + fastDelays.length + 1);
  stopPolls(c);
  c.setTimeout = realSet;
  assert.ok(fastDelays.length >= 1, "polled at least once while an update ran");
  assert.ok(fastDelays.some((d) => Math.abs(d - c.run("UPD_FAST_MS") * scale) < 1e-6), `fast delays ${fastDelays}`);
  assert.ok(slowDelays.length === 0 || slowDelays.every((d) => d >= c.run("POLL_SLOW_MS") * scale - 1e-6), `slow delays ${slowDelays}`);
});

test("update restart: 'Restarting…' while the app doesn't answer, then the page reloads (never 'failed')", async () => {
  const c = fresh();
  let phase = "up", boot = "A";
  c.on("GET", "/api/version", () => {
    if (phase === "down") return { throws: "Failed to fetch" };
    return { json: { boot, game: "g", market: "m", app_update_state: upd(boot === "A" ? "restarting" : "done", { version: "v1.1.0" }) } };
  });
  await c.pollVersion();
  assert.strictEqual(c.text(header(c)), "Restarting…");
  phase = "down";
  for (let i = 0; i < 6; i++) await c.pollVersion();
  assert.strictEqual(c.text(header(c)), "Restarting…");
  assert.ok(!/failed/i.test(c.text(header(c))));
  assert.ok(c.nextVersionDelay() <= 8000, "keeps looking for the app every few seconds");
  assert.strictEqual(c.reloaded, undefined);
  phase = "up"; boot = "B";
  await c.pollVersion();
  assert.strictEqual(c.reloaded, 1, "the new version answers: the page reloads");
  // a fresh page after the reload: green for a minute
  const d = fresh();
  d.on("GET", "/api/version", () => ({ json: { boot: "B", game: "g", market: "m", app_update_state: upd("done", { version: "v1.1.0" }) } }));
  await d.pollVersion();
  assert.strictEqual(d.text(header(d)), "✓Updated to v1.1.0");
});

test("update restart: an unreachable app with no update running is not shown as restarting", async () => {
  const c = fresh();
  c.on("GET", "/api/version", () => ({ throws: "Failed to fetch" }));
  await c.pollVersion();
  assert.ok(!header(c) || header(c).hidden !== false);
});

test("Settings app-update card lists every step with the current one", async () => {
  const c = fresh();
  c.on("GET", "/api/app-update", () => ({ json: { enabled: true, mode: "git", current: "abc1234", channel: "release",
    state: upd("downloading", { percent: 45, version: "v1.1.0" }) } }));
  const el = mount(c, c.appUpdateCard());
  await flush(c);
  const steps = el.querySelectorAll(".upd-step");
  assert.deepStrictEqual(steps.map((li) => li.className.replace("upd-step ", "")), ["done", "done", "current", "todo", "todo", "todo"]);
  assert.match(c.text(steps[2]), /Downloading 45%/);
  assert.strictEqual(steps[2].getAttribute("aria-current"), "step");
  // the header's poll repaints it
  c.paintUpdateState(upd("failed", { failed_phase: "installing", error: "self-test failed" }));
  const after = el.querySelectorAll(".upd-step");
  assert.strictEqual(after[3].className, "upd-step failed");
  assert.match(c.text(after[3]), /Installing: self-test failed/);
  c.paintUpdateState(upd("done", { version: "v1.1.0" }));
  assert.ok(el.querySelectorAll(".upd-step").every((li) => li.className === "upd-step done"));
  assert.match(c.text(el.querySelector(".upd-steps")), /updated to v1.1.0/);
});

// an unhandled rejection is itself a defect (GB-037: a control's failed save vanished into one)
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
