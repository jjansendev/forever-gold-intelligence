// External sales (0.26.0): TSM users' recorded sales via Umbral Market (per house) and TSM's region file.
// Settings card, the item page's External sales card, demand chips and markers, the Data health panel and the
// Scorecard's bias check: each state, and on EVERY surface that shows an external number the payload's credits as
// visible links (never only a tooltip). Payloads are synthetic, built in the shapes of
// core/goldintel/sources/external_sales.py (status, health_section), external_read.py (_fig, credits_for),
// external_sales_view.py (item_view, check) and market/demand.py (_external_use, annotate).
// web/app.js runs in node on the tiny DOM (dom.js). Usage: node tools/web_test/test_external_sales.js
"use strict";
const assert = require("assert");
const { loadApp } = require("./load_app");

const tests = [];
const test = (name, fn) => tests.push([name, fn]);
const app = () => { const c = loadApp(); c.run("state.market = 'forever.us.pvp.horde'"); return c; };
const mount = (c, el) => { c.document.body.append(el); return el; };

const UMB = { text: "Data by Umbral Market", url: "https://umbralmarket.com/forever" };
const TSM = { text: "Pricing data from TradeSkillMaster", url: "https://tradeskillmaster.com" };
const NOW = Date.now(), H = 3600000, TODAY = Math.floor(NOW / 86400000);
// both credits as visible links (an <a> with the text and the href), not in a title or data-tip
function assertCredits(el, which, where) {
  const links = el.querySelectorAll("[data-credits] a");
  for (const c of which) {
    const a = links.find((x) => x.getAttribute("href") === c.url);
    assert.ok(a, `${where}: no visible link to ${c.url}`);
    assert.strictEqual(a.textContent, c.text, `${where}: the link reads "${c.text}"`);
    assert.strictEqual(a.getAttribute("target"), "_blank");
    assert.ok(/noopener/.test(a.getAttribute("rel") || ""));
  }
}
const byLabel = (el, label) => el.querySelectorAll("table").find((t) => t.getAttribute("aria-label") === label);
const noCredits = (el) => el.querySelectorAll("[data-credits] a").length === 0;
const TERMS = { umbral: "Free to use, including commercially. Gold Intel shows \"Data by Umbral Market\" with a link wherever its numbers appear.",
  tsm: "Commercial use allowed. Gold Intel credits \"Pricing data from TradeSkillMaster\" with a link where the numbers appear." };
const src = (key, over = {}) => ({ enabled: false, state: "off", label: key === "umbral" ? "TSM via Umbral Market" : "TradeSkillMaster", last_run: null, last_ok: null, age_h: null,
  rows: 0, parts: {}, failing: [], blocked_until: null, message: null, credit: key === "umbral" ? UMB : TSM, attribution: null, terms: TERMS[key],
  cadence: key === "umbral" ? "hourly per house you trade on" : "daily (the region file)", scope: "", ...over });
const STATUS = (over = {}) => ({ sources: { umbral: src("umbral", over.umbral), tsm: src("tsm", over.tsm) }, demand_external: false, demand_external_setting: null,
  realm_slug: "", stays_local: true, credits: [], failures: [], checked_at: NOW, running: true, ...(over.top || {}) });

// ── Settings ──
test("Settings: both sources off by default, terms and credit links beside each toggle, local-only note, no demand toggle", async () => {
  const c = app();
  c.on("GET", "/api/external-sales/status", () => ({ json: STATUS() }));
  const el = mount(c, c.externalSalesSettingsCard());
  await c.flush();
  const um = el.querySelector("[data-xs-toggle=umbral]"), ts = el.querySelector("[data-xs-toggle=tsm]");
  assert.ok(um && ts && !um.checked && !ts.checked, "both toggles, both off");
  assert.ok(/Umbral Market: TSM sales per house, hourly/.test(c.text(el)) && /TradeSkillMaster: region sales, daily/.test(c.text(el)));
  assert.ok(/Free to use, including commercially/.test(c.text(el.querySelector("[data-xs-terms=umbral]"))));
  assert.ok(/Commercial use allowed/.test(c.text(el.querySelector("[data-xs-terms=tsm]"))));
  assertCredits(el.querySelector("[data-xs-source=umbral]"), [UMB, TSM], "settings umbral");
  assertCredits(el.querySelector("[data-xs-source=tsm]"), [TSM], "settings tsm");
  assert.ok(/Stays on this computer; never shared/.test(c.text(el.querySelector("[data-xs-local]"))));
  assert.ok(!el.querySelector("[data-xs-toggle=demand]"), "the evidence switch only shows once a source is on");
  assert.strictEqual(el.querySelector("[data-xs-slug]").value, "", "realm slug empty by default");
  assert.ok(/only needed for TSM's per-realm files/i.test(c.text(el)));
});

test("Settings: a toggle saves through POST /api/settings and the card reloads; a source on shows state, age, rows, failing", async () => {
  const c = app();
  let on = false;
  c.on("GET", "/api/external-sales/status", () => ({ json: on ? STATUS({ umbral: { enabled: true, state: "degraded", age_h: 2.4, last_ok: NOW - 2.4 * H, rows: 1234,
    failing: ["us:house:114"], message: null } }) : STATUS() }));
  c.on("POST", "/api/settings", (req) => { on = req.body["external_sales.umbral"] === true; return { json: {} }; });
  const el = mount(c, c.externalSalesSettingsCard());
  await c.flush();
  const box = el.querySelector("[data-xs-toggle=umbral]");
  box.checked = true; box.dispatchEvent(new c.Event("change"));
  await c.flush(40);
  const post = c.requests.find((r) => r.method === "POST" && r.url === "/api/settings");
  assert.deepStrictEqual(post.body, { "external_sales.umbral": true });
  const row = el.querySelector("[data-xs-source=umbral]");
  assert.strictEqual(row.querySelector("[data-xs-state]").getAttribute("data-xs-state"), "degraded");
  assert.ok(/2 h ago/.test(c.text(row)) && /1,234/.test(c.text(row)) && /us:house:114/.test(c.text(row)), c.text(row));
  assert.ok(el.querySelector("[data-xs-toggle=demand]") && el.querySelector("[data-xs-toggle=demand]").checked, "evidence switch shows, on by default");
  assert.ok(/Off: the figures are shown but change no number/.test(c.text(el)));
  assert.ok(/Downloads start within a minute/.test(c.text(el.querySelector("[data-xs-msg]"))));
});

test("Settings: demand.external off is shown off; a refused realm slug is marked invalid next to the field", async () => {
  const c = app();
  c.on("GET", "/api/external-sales/status", () => ({ json: STATUS({ tsm: { enabled: true, state: "never" }, top: { demand_external_setting: false, realm_slug: "" } }) }));
  c.on("POST", "/api/settings", () => ({ status: 400, json: { error: "tsm.realm_slug must be TSM's realm slug" } }));
  const el = mount(c, c.externalSalesSettingsCard());
  await c.flush();
  assert.strictEqual(el.querySelector("[data-xs-toggle=demand]").checked, false);
  const slug = el.querySelector("[data-xs-slug]");
  slug.value = "Bad Slug!";
  el.querySelector("form").dispatchEvent(Object.assign(new c.Event("submit"), { preventDefault() {} }));
  await c.flush(40);
  assert.strictEqual(slug.getAttribute("aria-invalid"), "true");
  assert.ok(/Not saved/.test(c.text(el.querySelector("#xs-slug-err"))));
});

test("Settings: a status error shows the error with Try again", async () => {
  const c = app();
  c.on("GET", "/api/external-sales/status", () => ({ status: 500, json: { error: "boom" } }));
  const el = mount(c, c.externalSalesSettingsCard());
  await c.flush();
  assert.ok(el.querySelector("[role=alert]") && el.querySelectorAll("button").some((b) => /Try again/.test(c.text(b))));
});

// ── Item page card ──
const fig = (source, over = {}) => ({ source, source_label: source === "umbral" ? "TSM via Umbral Market" : "TradeSkillMaster", scope: source === "umbral" ? "house" : "region",
  sold_per_day: 3.0, sale_rate: 0.42, avg_sale: 12500, market_value: 14000, historical: null, day: TODAY, updated_at: NOW - 5 * H, fetched_at: NOW - 4 * H, age_h: 5.0,
  field_scope: source === "umbral" ? { sold_per_day: "house", sale_rate: "region", avg_sale: "region", market_value: "house" }
    : { sold_per_day: "region", sale_rate: "region", avg_sale: "region", market_value: "region", historical: "region" },
  credits: source === "umbral" ? [UMB, TSM] : [TSM], ...over });
const histRows = (n, f) => Array.from({ length: n }, (_, i) => ({ day: TODAY - (n - 1 - i), sold_per_day: f(i), sale_rate: 0.4, avg_sale: 12000 + i, market_value: 13000, historical: null, updated_at: NOW - (n - 1 - i) * 86400000 }));
const BEFORE = { units_per_day: 4.0, lo80: 0.6, hi80: 21.1, mean_per_day: 4.0, sizing_per_day: 0.6, label: "poor", prior_only: false, method: "lifecycle_v2", range_ratio: 35.17 };
const ITEM = (over = {}) => ({ market_id: "forever.us.pvp.horde", item_key: "2589", enabled: { umbral: true, tsm: true },
  house: fig("umbral"), region: fig("tsm", { sold_per_day: 40.0 }), history: { "umbral:house": histRows(10, (i) => 2 + (i % 3)), "tsm:region": histRows(10, (i) => 38 + i) },
  house_ref: "us:house:113", region_ref: "us", variant: false,
  own_estimate: { units_per_day: 4.0, lo80: 0.6, hi80: 21.1, sizing_per_day: 0.6, label: "poor", trust: "poor", prior_only: false, method: "lifecycle_v2",
    basis: "estimated sales from 2 snapshot pair(s) over 2 h", external_use: null, before_external: null, external_check: null },
  estimate_in_use: { units_per_day: 3.0, lo80: 1.5, hi80: 6.0, sizing_per_day: 1.5, label: "poor", trust: "poor", prior_only: false, method: "external_house",
    basis: "external: TSM via Umbral (house): 3 sold a day recorded by TSM users at this house (5 h old); Gold Intel's own estimate is poor; the 80% range is ASSUMED (0.5x-2x), not measured",
    external_use: { mode: "substitute", basis: "external: TSM via Umbral (house)", source: "umbral", scope: "house", rate: 3.0, age_h: 5.0, prior_days: null, range_assumed: [0.5, 2] },
    before_external: BEFORE, external_check: null },
  external_in_use: true, umbral_item_url: "https://umbralmarket.com/forever/item/2589", credits: [UMB, TSM],
  note: "TSM's sold per day comes from TSM users' recorded sales: a sample of the market, not a census.", ...over });
const itemCard = async (payload, status = 200) => {
  const c = app();
  c.on("GET", /^\/api\/external-sales\/item\//, () => (status === 200 ? { json: payload } : { status, json: { error: "server error" } }));
  const el = mount(c, c.externalSalesCard("2589", "Linen Cloth"));
  await c.flush(30);
  return [c, el];
};

test("Item card populated: house and region figures, own estimate and the one in use with the method label, item linked to Umbral, credits", async () => {
  const [c, el] = await itemCard(ITEM());
  const req = c.requests.find((r) => /external-sales\/item/.test(r.url));
  assert.ok(/\/api\/external-sales\/item\/2589\?market=forever\.us\.pvp\.horde/.test(req.url), req.url);
  const t = c.text(el);
  const link = el.querySelector("[data-xs-item-link]");
  assert.ok(link && link.getAttribute("href") === "https://umbralmarket.com/forever/item/2589" && /Linen Cloth/.test(c.text(link)));
  const rows = byLabel(el, "External sales figures").querySelectorAll("tbody tr");
  assert.strictEqual(rows.length, 2);
  assert.ok(/TSM via Umbral · this house/.test(c.text(rows[0])) && /3\b/.test(c.text(rows[0])) && /42\.0%/.test(c.text(rows[0])) && /\(region\)/.test(c.text(rows[0])) && /5 h/.test(c.text(rows[0])), c.text(rows[0]));
  assert.ok(/TradeSkillMaster · region/.test(c.text(rows[1])) && /40/.test(c.text(rows[1])));
  assert.ok(/Gold Intel's own estimate/.test(t) && /~4\/day/.test(t) && /Estimate in use/.test(t) && /~3\/day/.test(t));
  assert.ok(el.querySelector("[data-xs-method=external_house]") && /external: TSM via Umbral \(house\), assumed range/.test(c.text(el.querySelector("[data-xs-method=external_house]"))));
  assert.ok(el.querySelector("[data-xs-method=lifecycle_v2]"));
  assert.ok(/\(assumed\)/.test(t), "the substituted range is said to be assumed");
  // L3: the chip shows once on the item page (the Demand card); this card states the method in words, no second chip
  assert.ok(!el.querySelector("[data-xs-chip]"), "no second external_house chip on the External sales card");
  const words = el.querySelector("[data-xs-method-words]");
  assert.ok(words && words.getAttribute("data-xs-method-words") === "external_house" && /^Method in use: external: TSM via Umbral \(house\), assumed range\./.test(c.text(words)), c.text(words));
  assert.ok(el.querySelector("[data-xs-before]"), "the before-external numbers");
  assert.ok(/before it: ~4 a day \(80% range 0\.6–21\.1\), poor/.test(c.text(el.querySelector("[data-xs-before]"))));
  const ev = el.querySelectorAll("[data-evidence=third_party]");
  assert.ok(ev.length && ev.every((e) => c.text(e) === "observed (third-party sample)"), "evidence: observed (third-party sample)");
  assert.ok(!/\bverified\b/.test(t), "never called verified");
  assertCredits(el, [UMB, TSM], "item card");
  assert.strictEqual(el.querySelector("[data-xs-state]").getAttribute("data-xs-state"), "ok");
});

test("Item card trend: an SVG per series with an accessible name, and a table alternative with every stored day", async () => {
  const [c, el] = await itemCard(ITEM());
  const tr = el.querySelector("[data-xs-trend]");
  const house = tr.querySelector("[data-xs-series='umbral:house']"), region = tr.querySelector("[data-xs-series='tsm:region']");
  assert.ok(house && region);
  const svg = house.querySelector("svg");
  assert.ok(svg && svg.getAttribute("role") === "img" && /sold a day, last 35 days \(10 day\(s\) with a figure\)/.test(svg.getAttribute("aria-label")) && svg.getAttribute("tabindex") === "0");
  const alt = house.querySelector("details[data-chart-table]");
  assert.ok(alt && alt.querySelectorAll("tbody tr").length === 10);
});

test("Item card: a missing figure stays missing (n/a), never 0; one stored day is not drawn as a line", async () => {
  const [c, el] = await itemCard(ITEM({ house: fig("umbral", { sale_rate: null, avg_sale: null }), region: null, history: { "umbral:house": histRows(1, () => null) } }));
  const row = byLabel(el, "External sales figures").querySelectorAll("tbody tr")[0];
  assert.ok(/n\/a/.test(c.text(row)) && !/\b0\.0%/.test(c.text(row)));
  assert.ok(el.querySelector("[data-xs-series='umbral:house'] [data-chart-few]"), "a trend needs two days");
  const cells = el.querySelectorAll("[data-xs-series='umbral:house'] details tbody td");
  assert.ok(/n\/a/.test(c.text(cells[1])), "a day without a figure says n/a");
});

test("Item card states: sources off (link to Settings), variant, no figures, no house, stale, old figures, error", async () => {
  let [c, el] = await itemCard(ITEM({ enabled: { umbral: false, tsm: false }, house: null, region: null, history: {}, credits: [], own_estimate: null, estimate_in_use: null }));
  assert.ok(el.querySelector("[data-xs-state=off]") && el.querySelector("a[href='#/settingssync']"));
  assert.ok(noCredits(el), "no external number, no credit line");
  [c, el] = await itemCard(ITEM({ item_key: "9000009|sfx:7", variant: true, house: null, region: null, history: {}, credits: [] }));
  assert.ok(el.querySelector("[data-xs-state=variant]") && el.querySelector("a[href='#/item/9000009']"));
  [c, el] = await itemCard(ITEM({ house: null, region: null, history: {}, credits: [] }));
  assert.ok(el.querySelector("[data-xs-state=none]") && /No external figures for this item yet/.test(c.text(el)));
  [c, el] = await itemCard(ITEM({ house: null, region: null, history: {}, credits: [], house_ref: null }));
  assert.ok(/no known Blizzard house/.test(c.text(el)));
  [c, el] = await itemCard(ITEM({ house: fig("umbral", { age_h: 80 }) }));
  assert.strictEqual(el.querySelector(".xs-item-body").getAttribute("data-xs-state"), "stale");
  assert.ok(el.querySelector("[data-state-note=stale]") && /older than 72 h/.test(c.text(el)) && /3 d · stale/.test(c.text(el)));
  assertCredits(el, [UMB, TSM], "stale item card");
  [c, el] = await itemCard(ITEM({ house: null, region: null, credits: [UMB, TSM] }));
  assert.ok(/newest per-house figure is from/.test(c.text(el)) && /not shown as current or used/.test(c.text(el)));
  assertCredits(el, [UMB, TSM], "old-figures item card");
  [c, el] = await itemCard(null, 500);
  assert.ok(el.querySelector("[role=alert]") && el.querySelectorAll("button").some((b) => /Try again/.test(c.text(b))));
});

test("Item card: a payload without credits still credits the figures it shows (from each figure's own credits)", async () => {
  const [c, el] = await itemCard(ITEM({ credits: [], region: null }));
  assertCredits(el, [UMB, TSM], "item card fallback");
});

// ── Demand chips, tooltips and markers ──
test("Demand: per-house substitute, prior blend with before_external, region disagreement as whyChips; credits on the item Demand card", () => {
  const c = app();
  const sub = { units_per_day: 3, lo80: 1.5, hi80: 6, label: "poor", method: "external_house", caveat: "external: TSM via Umbral (house): 3 sold a day",
    external_use: { mode: "substitute", rate: 3 }, before_external: BEFORE, external: { figures: [], credits: [UMB, TSM] },
    caveats: [{ code: "external_house", text: "external: TSM via Umbral (house): 3 sold a day recorded by TSM users at this house" }] };
  let el = mount(c, c.xsDemandBits(sub, { before: true }));
  const ch = el.querySelector("[data-xs-chip=external_house]");
  assert.strictEqual(c.text(ch), "external: TSM via Umbral (house), assumed range");
  assert.ok(/assumed \(0\.5× to 2× the figure\)/.test(ch.getAttribute("data-tip")) && /before it: ~4 a day/.test(ch.getAttribute("data-tip")));
  assert.ok(ch.getAttribute("tabindex") === "0", "keyboard reachable");
  assert.ok(c.text(el.querySelector("[data-evidence=third_party]")) === "observed (third-party sample)");
  assertCredits(el, [UMB, TSM], "item demand card");
  const prior = { units_per_day: 19.1, lo80: 16.6, hi80: 21.8, label: "good", method: "lifecycle_v2", external_use: { mode: "prior", rate: 6, weight: 0.052 },
    before_external: { ...BEFORE, units_per_day: 19.8, lo80: 17.2, hi80: 22.6, label: "good" }, external: { credits: [UMB, TSM] },
    caveats: [{ code: "external_prior", text: "blended with TSM users' recorded sales at this house (6 a day, via Umbral Market) as a weak prior worth 6 h of snapshots" }] };
  el = mount(c, c.xsDemandBits(prior, { before: true }));
  const pc = el.querySelector("[data-xs-chip=external_prior]");
  assert.ok(pc && /weak prior worth 6 h/.test(pc.getAttribute("data-tip")) && /5\.2%/.test(pc.getAttribute("data-tip")));
  assert.ok(/~19\.8 a day \(80% range 17\.2–22\.6\), good/.test(c.text(el.querySelector("[data-xs-before]"))), "before_external shown");
  const dis = { units_per_day: 39.7, lo80: 36, hi80: 43.7, label: "good", method: "lifecycle_v2", external_check: { flag: true, ratio: 9.93, text: "this estimate is 9.9x TSM's region sold per day (4)" },
    external: { credits: [TSM] }, caveats: [{ code: "external_disagrees", text: "this estimate is 9.9x TSM's region sold per day (4)" }] };
  el = mount(c, c.xsDemandBits(dis));
  const dc = el.querySelector("[data-xs-chip=external_disagrees]");
  assert.ok(dc && /9\.93×/.test(c.text(dc)) && dc.getAttribute("data-why") === "warn");
  assertCredits(el, [TSM], "disagreement");
  assert.strictEqual(c.xsDemandBits({ units_per_day: 5, method: "lifecycle_v2", caveats: [{ code: "includes_cancels", text: "x" }] }), null, "nothing external, nothing added");
});

test("Demand note (item side panel, signals payload): the caveat code gives the chip, the payload's external.credits the links", () => {
  const c = app();
  const el = mount(c, c.demandNote({ explain: "about 3 a day from TSM users' recorded sales at this house (via Umbral Market; assumed range 1.5-6), poor",
    demand_external: "house", demand_method: "external_house", external: { figures: [], credits: [UMB, TSM] },
    caveats: [{ code: "external_house", text: "external: TSM via Umbral (house): 3 sold a day" }] }, null, {}));
  assert.ok(el.querySelector("[data-xs-chip=external_house]"));
  assertCredits(el, [UMB, TSM], "demand note");
  // no fixed fallback: a payload without credits shows none (every payload that marks a figure carries them now)
  const bare = mount(c, c.demandNote({ explain: "x", caveats: [{ code: "external_house", text: "x" }] }, null, {}));
  assert.ok(noCredits(bare));
  const plain = mount(c, c.demandNote({ explain: "about 3 a day", caveats: [{ code: "external_house", text: "x" }] }, null, { noXs: true }));
  assert.ok(!plain.querySelector("[data-xs-demand]"), "the item page's own note leaves them to the Demand card");
});

test("Demand pill (Neutral ⇄ Faction): a marker with demand_external gets a visible 'ext' mark and its meaning in the tooltip", () => {
  const c = app();
  const m = { level: "low", units_per_day: 2, lo80: 1, hi80: 4, trust: "poor", method: "external: TSM via Umbral (house): sales TSM users recorded at this house",
    note: "external: TSM via Umbral (house): 2 sold a day", days_to_sell: 3, share: 0.25, units_listed: 4, demand_method: "external_house", demand_external: "house" };
  const el = mount(c, c.demandPill(m, 2));
  const mk = el.querySelector("[data-xs-mark=house]");
  assert.ok(mk && c.text(mk) === "ext" && /^ext: TSM's figure used\./.test(mk.getAttribute("aria-label")));
  assert.ok(/^External: this rate is TradeSkillMaster users' recorded sales at this house/.test(el.getAttribute("title")));
  const own = mount(c, c.demandPill({ ...m, demand_external: undefined, demand_method: undefined, method: "Blizzard snapshots: bought-out units" }, 2));
  assert.ok(!own.querySelector(".xs-mark"));
});

test("Neutral ⇄ Faction page: rows whose demand is TSM's per-house figure get one note with both credits", async () => {
  const c = app();
  c.run("Cart.load()");
  const dm = { level: "low", units_per_day: 2, lo80: 1, hi80: 4, trust: "poor", method: "external: TSM via Umbral (house): sales TSM users recorded at this house", note: "", days_to_sell: 2, share: 0.25,
    demand_method: "external_house", demand_external: "house" };
  const o = { item_key: "2589", name: "Linen Cloth", direction: "neutral -> horde", units: 2, cost: 900, profit: 190, profit_per_unit: 95, buy_below: 2000, buy_top: 460,
    sell_unit: 700, roi: 0.2, sell_demand: dm, buy_demand: null, explanation: [], assumptions: [], conf: 0.8, risk: "low" };
  c.on("GET", /^\/api\/cross-ah/, () => ({ json: { pairs: [{ faction: "horde", faction_last_scan: null, neutral_last_scan: { observed_at: Date.now() } }],
    opportunities: [o], evaluated: 1, min_roi: 0.15, plan: null, plan_cart: null, rejection_reasons: [], fees: { cut_rate: { faction: 0.05, neutral: 0.15 } }, credits: [UMB, TSM] } }));
  c.on("GET", /^\/api\/realised/, () => ({ json: { items: {} } }));
  const p = await c.run("routes").cross.fn(); c.document.body.append(p); await c.flush(60);
  const note = p.querySelector("[data-xs-cross]");
  assert.ok(note, "the external note");
  assertCredits(note, [UMB, TSM], "cross page");
});

// ── Data health ──
const HEALTH = (xs) => ({ status: "unknown", checked_at: NOW, window_days: 7, unknown: [], houses: [], stale_houses: [], affecting_recommendations: [], import_failures: {}, addon: {},
  pipeline: xs === undefined ? {} : { status: "unknown", external_sales: xs } });
const XSH = (over = {}) => ({ status: "off", reasons: [], sources: { umbral: { enabled: false, state: "off", last_ok: null, age_h: null, rows: 0, failing: [] },
  tsm: { enabled: false, state: "off", last_ok: null, age_h: null, rows: 0, failing: [] } }, failures: [], credits: [], ...over });

test("Data health: external sales has its own panel; off is neutral (not healthy); unknown never shows as healthy", () => {
  const c = app();
  let el = mount(c, c.dataHealthView(HEALTH(XSH())));
  let p = el.querySelector(".xs-health");
  assert.ok(p && p.querySelector("[data-xs-health=off]") && /Both sources are off/.test(c.text(p)) && !p.querySelector(".health-ok"));
  assert.ok(noCredits(p));
  el = mount(c, c.dataHealthView(HEALTH(XSH({ status: "unknown", reasons: ["TSM via Umbral Market: not downloaded yet"],
    sources: { umbral: { enabled: true, state: "never", last_ok: null, age_h: null, rows: 0, failing: [] }, tsm: { enabled: false, state: "off", rows: 0, failing: [] } }, credits: [UMB, TSM] }))));
  p = el.querySelector(".xs-health");
  assert.ok(p.querySelector("[data-xs-health=unknown]") && !p.querySelector(".health-ok") && /not downloaded yet/.test(c.text(p)) && /never/.test(c.text(p)));
  assertCredits(p, [UMB, TSM], "data health");
  el = mount(c, c.dataHealthView(HEALTH(undefined)));
  p = el.querySelector(".xs-health");
  assert.ok(p.querySelector("[data-xs-health=unknown]") && /Not reported by the server: unknown, not healthy/.test(c.text(p)));
});

test("Data health: failing sources list reasons, failing parts and recent failures", () => {
  const c = app();
  const el = mount(c, c.dataHealthView(HEALTH(XSH({ status: "failing", reasons: ["TSM via Umbral Market: 1 download(s) failing (us:house:113)"],
    sources: { umbral: { enabled: true, state: "failing", last_ok: null, age_h: null, rows: 0, failing: ["us:house:113"] }, tsm: { enabled: true, state: "ok", last_ok: NOW - 3 * H, age_h: 3, rows: 5120, failing: [] } },
    failures: [{ source: "umbral", what: "us:house:113", cls: "http_503", error: "503 Service Unavailable", at: NOW - H }], credits: [UMB, TSM] }))));
  const p = el.querySelector(".xs-health");
  assert.ok(p.querySelector("[data-xs-health=failing]") && p.querySelector(".health-advice.bad"));
  assert.ok(/us:house:113/.test(c.text(p)) && /5,120/.test(c.text(p)) && /3 h ago/.test(c.text(p)));
  const f = p.querySelector("[data-xs-failures]");
  assert.ok(f && /503 Service Unavailable/.test(c.text(f)) && /http 503/.test(c.text(f)));
  assertCredits(p, [UMB, TSM], "data health failing");
});

// ── Bias check (Scorecard) ──
const STATS = (n, over = {}) => ({ n, median_ratio: 2.01, p25_ratio: 1.6, p75_ratio: 2.4, spearman: 0.91, share_over_2x: 0.5, share_under_half: 0.0, ...over });
const CHECK = (n, over = {}) => ({ market_id: "forever.us.pvp.horde", checked_at: NOW, credits: [UMB, TSM], meaning: "ratio = Gold Intel's own estimate / TSM's per-house sold per day.",
  state: "ok", house_ref: "us:house:113", external_items: n + 3, stats: { all: STATS(n), good: STATS(Math.min(n, 12)), rough: STATS(0, { median_ratio: null, p25_ratio: null, p75_ratio: null, spearman: null, share_over_2x: null, share_under_half: null }), poor: STATS(n - Math.min(n, 12)) },
  skipped: { no_own_estimate: 2, own_prior_only: 1, external_zero: 0, own_zero: 0 }, verdict: n >= 30 ? "Gold Intel reads MORE sales than TSM records" : null, min_n_for_verdict: 30,
  largest_gaps: [{ item_key: "9830039", own: 44, external: 22, ratio: 2.0, label: "good" }], ...over });
const checkCard = async (payload, status = 200) => {
  const c = app();
  c.on("GET", "/api/external-sales/check", () => (status === 200 ? { json: payload } : { status, json: { error: "x" } }));
  const el = mount(c, c.externalSalesCheckCard());
  await c.flush(30);
  return [c, el];
};

test("Bias check: a verdict only from 30 items; median, band, Spearman and n per label; largest gaps; credits", async () => {
  let [c, el] = await checkCard(CHECK(40));
  const v = el.querySelector("[data-xs-verdict]");
  assert.ok(v.getAttribute("data-xs-verdict") === "1" && /Gold Intel reads MORE sales than TSM records/.test(c.text(v)));
  const rows = byLabel(el, "Gold Intel's estimate against TSM's per-house sales").querySelectorAll("tbody tr");
  assert.strictEqual(rows.length, 4);
  assert.ok(/All items/.test(c.text(rows[0])) && /40/.test(c.text(rows[0])) && /2\.01×/.test(c.text(rows[0])) && /1\.60× – 2\.40×/.test(c.text(rows[0])) && /0\.91/.test(c.text(rows[0])), c.text(rows[0]));
  assert.ok(/12/.test(c.text(rows[1])) && /of 30/.test(c.text(rows[1])), "a label under 30 says so");
  assert.ok(/n\/a/.test(c.text(rows[2])), "no items: n/a, never 0");
  assert.ok(el.querySelector("[data-xs-gaps] a[href='#/item/9830039']"));
  assertCredits(el, [UMB, TSM], "bias check");
  [c, el] = await checkCard(CHECK(12));
  assert.strictEqual(el.querySelector("[data-xs-verdict]").getAttribute("data-xs-verdict"), "insufficient");
  assert.ok(/insufficient/.test(c.text(el.querySelector("[data-xs-verdict]"))) && /12 of the 30/.test(el.querySelector("[data-xs-verdict]").getAttribute("aria-label")));
  // a verdict the payload gives with fewer than 30 items is still not shown
  [c, el] = await checkCard(CHECK(12, { verdict: "levels broadly agree" }));
  assert.strictEqual(el.querySelector("[data-xs-verdict]").getAttribute("data-xs-verdict"), "insufficient");
});

test("Bias check states: off (link to Settings), no house, no data, error", async () => {
  let [c, el] = await checkCard({ market_id: "m", checked_at: NOW, credits: [], meaning: "", state: "off", why: "Umbral Market (per-house sales) is turned off in Settings" });
  assert.ok(el.querySelector("[data-xs-check=off]") && el.querySelector("a[href='#/settingssync']") && noCredits(el));
  [c, el] = await checkCard({ market_id: "m", checked_at: NOW, credits: [UMB, TSM], meaning: "", state: "no_house", why: "this market has no known Blizzard house id" });
  assert.ok(el.querySelector("[data-xs-check=no_house]") && /no known Blizzard house id/.test(c.text(el)));
  [c, el] = await checkCard({ market_id: "m", checked_at: NOW, credits: [UMB, TSM], meaning: "", state: "no_data", why: "no per-house figures downloaded for this house in the last 3 days" });
  assert.ok(el.querySelector("[data-xs-check=no_data]") && /last 3 days/.test(c.text(el)));
  [c, el] = await checkCard(null, 500);
  assert.ok(el.querySelector("[role=alert]"));
});

test("Settings tabs: the card sits on Sync & sharing; the Data tab's Data sources card points there", () => {
  const c = app();
  const card = mount(c, c.dataSourcesCard({ sources: [] }));
  assert.ok(card.querySelector("[data-xs-pointer] a[href='#/settingssync']"));
  assert.ok(/externalSalesSettingsCard\(\)/.test(String(c.run("settingsView"))), "Sync & sharing builds the card");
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
