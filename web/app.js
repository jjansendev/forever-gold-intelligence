/* Gold Intel dashboard — vanilla JS, no build step. All values are inserted as text (no innerHTML
   with data) so imported names cannot inject markup. Every number shows its source/freshness. */
"use strict";

// ── tiny DOM helpers ─────────────────────────────────────────────────────────
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.className = v;
    else if (k === "style") Object.assign(el.style, v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) {
    if (kid === null || kid === undefined || kid === false) continue;
    // an item name inside a link: the link takes the focus (one tab stop), the name keeps its tooltip
    if (tag === "a" && kid instanceof Element && kid.dataset && kid.dataset.item !== undefined) kid.removeAttribute("tabindex");
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}
const $ = (s) => document.querySelector(s);
// Skip null/false children like h() does (otherwise the DOM prints "null").
{ const rc = Element.prototype.replaceChildren;
  Element.prototype.replaceChildren = function (...kids) { return rc.apply(this, kids.flat().filter((k) => k !== null && k !== undefined && k !== false)); }; }
const store = {
  get(k, d) { try { const v = localStorage.getItem("gi." + k); return v === null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem("gi." + k, JSON.stringify(v)); } catch { /* storage unavailable */ } },
};

// ── formatting ───────────────────────────────────────────────────────────────
function money(c, opts = {}) {
  if (c === null || c === undefined || Number.isNaN(c)) return h("span", { class: "muted", title: "No trusted value" }, "n/a");
  if (opts.compact) return moneyCompact(c);
  const neg = c < 0; c = Math.abs(Math.round(c));
  const g = Math.floor(c / 10000), s = Math.floor(c / 100) % 100, cc = c % 100;
  const parts = [];
  if (g) parts.push(h("span", { class: "g" }, g.toLocaleString() + "g"));
  if (s || (g && !opts.short)) { if (!(opts.short && g >= 100)) parts.push(h("span", { class: "s" }, s + "s")); }
  if ((!g && !s) || (!opts.short && cc)) { if (!(opts.short && g)) parts.push(h("span", { class: "c" }, cc + "c")); }
  const out = h("span", { class: "money" }, neg ? "−" : "", ...parts.flatMap((p, i) => (i ? [" ", p] : [p])));
  out.dataset.copper = String(neg ? -c : c);          // CSV export writes the number, not "1g 2s"
  return out;
}
// The exact amount in words, "−1,234g 56s 78c" (whole copper): the tooltip, accessible name and CSV of a short figure.
function moneyFull(c) {
  const neg = c < 0, a = Math.abs(Math.round(c));
  const g = Math.floor(a / 10000), s = Math.floor(a / 100) % 100, cc = a % 100;
  const parts = [g ? g.toLocaleString() + "g" : null, s || (g && cc) ? s + "s" : null, cc || (!g && !s) ? cc + "c" : null].filter(Boolean);
  return (neg ? "−" : "") + parts.join(" ");
}
// A money amount where space is tight (Overhaul slice 3): "1.2k g", "350g", "12g 34s", "45s", "8c". Pure. The sign is
// written in front of the magnitude, so rounding can never flip it, and the unit follows the size, so a non-zero amount
// never reads as zero (−40c stays "−40c", never "−0g").
function moneyShort(c) {
  const neg = c < 0, a = Math.abs(Math.round(c)), g = a / 10000;
  const k = (x, d) => (+x.toFixed(d)).toLocaleString(undefined, { minimumFractionDigits: d, maximumFractionDigits: d });
  const t = g >= 999950 ? k(g / 1e6, g >= 9.995e6 ? 0 : 1) + "M g" : g >= 9999.5 ? k(g / 1e3, 0) + "k g" : g >= 999.95 ? k(g / 1e3, 1) + "k g"
    : g >= 100 ? Math.round(g).toLocaleString() + "g" : g >= 1 ? Math.floor(g) + "g" + (Math.floor(a / 100) % 100 ? " " + (Math.floor(a / 100) % 100) + "s" : "")
    : a >= 100 ? Math.floor(a / 100) + "s" + (a < 1000 && a % 100 ? " " + (a % 100) + "c" : "") : a + "c";
  return (neg && a ? "−" : "") + t;
}
// The short figure as a node: the short text is what you see (hidden from screen readers), the exact amount is its
// tooltip, its spoken text (sr-only) and its CSV (data-csv; the table export writes data-copper as gold).
function moneyCompact(c) {
  const full = moneyFull(c), short = moneyShort(c);
  // each unit coloured like the full figure (UI review M6): "1.2k g" and "350g" gold-text, "45s" silver, "8c" copper
  const sign = short.startsWith("−") ? "−" : "", body = sign ? short.slice(1) : short;
  const toks = body.match(/[\d.,]+(?:[kM] )?g|\d+s|\d+c/g) || [];
  const shown = toks.join(" ") === body ? [sign, ...toks.flatMap((t, i) => [i ? " " : null, h("span", { class: t.slice(-1) }, t)])] : [short];
  const el = h("span", { class: "money mc", title: short === full ? null : full, "data-csv": full },
    h("span", { "aria-hidden": short === full ? null : "true" }, ...shown), short === full ? null : h("span", { class: "sr-only" }, full));
  el.dataset.copper = String(Math.round(c));
  return el;
}
function moneyText(c) {
  if (c === null || c === undefined) return "n/a";
  const a = Math.abs(c), sg = c < 0 ? "-" : "";
  if (a >= 10000) return sg + (a / 10000).toFixed(a >= 1e6 ? 0 : a >= 1e5 ? 1 : 2) + "g";
  if (a >= 100) return sg + (a / 100).toFixed(a >= 1000 ? 0 : 1) + "s";
  return sg + Math.round(a) + "c";
}
const pct = (x, d = 0) => (x === null || x === undefined) ? "n/a" : (x * 100).toFixed(d) + "%";
function trend(x) {
  if (x === null || x === undefined) return h("span", { class: "muted" }, "n/a");
  // sign + arrow (CSS, .chg) + colour: the direction never depends on colour alone
  return h("span", { class: "chg " + (x > 0 ? "up" : x < 0 ? "down" : "flat") }, (x > 0 ? "+" : "") + (x * 100).toFixed(1) + "%");
}
function age(ms) {
  if (!ms) return "never";
  if (ms < 1e11) return "unknown";       // a sentinel (1, a seconds value...), not a real time: not "20790 d ago" (TAB-APPA-019)
  const m = (Date.now() - ms) / 60000;
  if (m < 1) return "just now";
  if (m < 120) return Math.round(m) + " min ago";
  if (m < 2880) return (m / 60).toFixed(1) + " h ago";
  return Math.round(m / 1440) + " d ago";
}
// Listings and quantities from a scan older than the freshness window (analysis `live` false): shown with their
// age and marked stale, never as what is on the AH now (TAB-APPA-004).
function staleNote(a) {
  return a && !a.live && a.observed_at ? h("div", { class: "flag sev-warn stale-note" }, `stale: from a scan ${age(a.observed_at)}, not what is listed now`) : null;
}
function staleNum(v, r) {
  if (v == null || !r || r.live || !r.observed_at) return v ?? "";
  return h("span", { class: "muted", title: `From a scan ${age(r.observed_at)}: stale, not what is listed now` }, String(v), "*");
}
function fresh(ms, liveHours = 2) {
  // status pill: fresh / stale / no data. The dot's shape differs per state too (round, square, dash).
  if (!ms) return h("span", { class: "pill st bad", title: "Nothing recorded yet" }, "no data");
  const hrs = (Date.now() - ms) / 3.6e6;
  const st = hrs <= liveHours ? "ok" : hrs <= 24 ? "warn" : "bad";
  return h("span", { class: "pill st " + st, title: (st === "ok" ? "Fresh: " : "Stale: ") + new Date(ms).toLocaleString() }, age(ms));
}
// Confidence in one form everywhere (audit M10): the word the trust badge uses (High / Medium / Low), the number in the
// tooltip and the CSV. No rating is "unrated", never 0.00.
const conf = (c) => c === null || c === undefined || Number.isNaN(+c) ? h("span", { class: "pill", title: "No confidence rating for this", "data-csv": "" }, "unrated")
  : h("span", { class: "pill " + (c >= 0.7 ? "ok" : c >= 0.4 ? "warn" : "bad"), "data-conf": String(c), "data-csv": (+c).toFixed(2),
    title: `Confidence ${(+c).toFixed(2)} (0 to 1) = source reliability × sample size × market depth × age` }, c >= 0.7 ? "High" : c >= 0.4 ? "Medium" : "Low");
// An info dot: its text shows in a small popover on hover, keyboard focus and click/tap (InfoTip below), and is the
// dot's accessible name. No `title`, so the browser's own tooltip does not show the same text twice.
const info = (text) => h("i", { class: "info", tabindex: 0, role: "note", "aria-label": text, "data-tip": text }, "i");
// A chip or value whose explanation would otherwise be hover-only (`title`): focusable, and InfoTip shows the text on
// hover, focus and tap, so keyboard and touch users can read it too (UI review M9). The visible text stays its name.
function tipped(el, text) {
  if (!el || !text) return el;
  el.setAttribute("tabindex", "0"); el.setAttribute("data-tip", text); el.removeAttribute("title"); el.classList.add("has-tip");
  return el;
}
// "Why recommended / not recommended" (Overhaul slice 3): one short chip, the whole reason on hover, keyboard focus and
// tap (tipped), its accessible name "<short>. <full>". kind: "warn" (a caveat or a check that fails), "bad" (blocks:
// don't act before you check), "ok" (why it is recommended). The one pattern for the Desk's gate chips and the reasons
// and caveats on the opportunity lists.
function whyChip(short, full, kind = "warn", attrs = {}) {
  const text = Array.isArray(full) ? full.filter(Boolean).join(" ") : String(full || "");
  kind = ["warn", "bad", "ok"].includes(kind) ? kind : "plain";
  return tipped(h("span", { class: "pill why-chip" + (kind === "plain" ? "" : " " + kind), role: "note", "data-why": kind, "aria-label": text ? `${short}. ${text}` : short, ...attrs }, short), text || null);
}
const InfoTip = {
  el: null, anchor: null, ready: false,
  init() {
    if (this.ready || typeof document === "undefined" || !document.addEventListener) return;
    this.ready = true;
    const dot = (t) => (t && t.closest ? t.closest("[data-tip]") : null);
    document.addEventListener("mouseover", (e) => { const d = dot(e.target); if (d) this.show(d); });
    document.addEventListener("mouseout", (e) => { if (dot(e.target) && this.anchor !== document.activeElement) this.hide(); });
    document.addEventListener("focusin", (e) => { const d = dot(e.target); if (d) this.show(d); else this.hide(); });
    document.addEventListener("focusout", (e) => { if (dot(e.target)) this.hide(); });
    document.addEventListener("click", (e) => { const d = dot(e.target); if (d) { if (d.matches(".info")) e.preventDefault(); this.anchor === d && this.el && !this.el.hidden ? this.hide() : this.show(d); } else this.hide(); });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && this.anchor) this.hide(); });
    if (typeof window !== "undefined" && window.addEventListener) {
      // a scroll moves the anchor: follow it while it has the focus (Tab scrolls a dot below the fold into view
      // right after focusin: hiding then left keyboard users without the text, UI review H4); otherwise hide
      window.addEventListener("scroll", () => this.onScroll(), { passive: true, capture: true });
      window.addEventListener("hashchange", () => this.hide());
    }
  },
  onScroll() {
    const a = this.anchor;
    if (!a || !this.el || this.el.hidden) return;
    if (a === document.activeElement && a.isConnected && this.inView(a)) this.show(a);
    else this.hide();
  },
  inView(a) {
    if (!a.getBoundingClientRect || typeof window === "undefined") return true;
    const r = a.getBoundingClientRect();
    return r.bottom > 0 && r.top < window.innerHeight && r.right > 0 && r.left < window.innerWidth;
  },
  show(d) {
    if (!this.el) { this.el = h("div", { class: "info-pop", role: "tooltip", id: "info-pop", hidden: true }); document.body.append(this.el); }
    this.anchor = d;
    this.el.textContent = d.getAttribute("data-tip") || "";
    this.el.hidden = false;
    d.setAttribute("aria-describedby", "info-pop");
    if (!d.getBoundingClientRect || typeof window === "undefined") return;
    const r = d.getBoundingClientRect(), w = Math.min(320, window.innerWidth - 16);
    this.el.style.maxWidth = w + "px";
    const left = Math.max(8, Math.min(r.left, window.innerWidth - w - 8));
    this.el.style.left = left + "px";
    const below = r.bottom + 6, ph = this.el.offsetHeight || 0;
    this.el.style.top = (below + ph > window.innerHeight - 8 && r.top - ph - 6 > 8 ? r.top - ph - 6 : below) + "px";
  },
  hide() { if (this.el) this.el.hidden = true; if (this.anchor) this.anchor.removeAttribute("aria-describedby"); this.anchor = null; },
};
// An item's name, quality-coloured. data-item makes it an item tooltip anchor (ItemTip below): hover or focus
// shows the item's card; tabindex lets the keyboard reach it (h() drops it inside an item link, which is focusable).
const qname = (name, q, key) => {
  const it = key !== undefined && key !== null && key !== "" ? String(key) : undefined;
  return name ? h("span", { class: "q" + (q ?? 1), "data-item": it, tabindex: it ? 0 : undefined }, name)
    : h("span", { class: "muted", "data-item": it, tabindex: it ? 0 : undefined, title: "Name not loaded yet. The addon loads names in the background after a scan; they appear after your next save." }, "Item " + String(key).split("|")[0]);
};
// The Scanner's market flags (market/analysis.py Flag codes) in words, as the trust flags are (TRUST_FLAG): the chip
// says the word, the code stays in the tooltip, data-flag and the CSV. An unknown code shows as its code, unchanged.
const MARKET_FLAG = { stale: "stale", thin_market: "thin market", short_history: "short history", few_price_points: "few prices listed",
  thin_vs_sales: "sells out fast", single_price_wall: "price wall", price_point_concentration: "one price dominates",
  lone_high_listing: "few listed, high", third_party_history: "third-party history", abnormally_low_listing: "very low listing left out",
  abnormally_high_listing: "very high listing left out", price_spike: "price spike", price_crash: "price crash",
  supply_shortage: "supply shortage", possible_manipulation: "possible manipulation" };
const flagWord = (code) => MARKET_FLAG[code] || String(code);
function flags(list) {
  return (list || []).map((f) => {
    const code = typeof f === "string" ? f : f && f.code;
    const detail = typeof f === "string" ? null : f && f.detail;
    const tip = (detail ? detail.replace(/^./, (x) => x.toUpperCase()) + "." : flagWord(code)) + (MARKET_FLAG[code] ? ` (${code})` : "");
    return h("span", { class: "flag" + (typeof f === "string" ? "" : " sev-" + (f.severity || "")), title: tip, "data-flag": code, "data-csv": code }, flagWord(code));
  });
}

// ── trust badge: confidence + freshness + basis + flags on every recommendation (P3-03, GI-041) ──
// One component for every row and card that recommends something. It reads the shared trust fields
// every recommendation row carries (core/goldintel/market/quote.py: quote, conf, age, basis, flags;
// vendor flips: quote_basis), and falls back to confidence / observed_at where a row predates them.
const TRUST_BASIS = { live: "live scan", last_seen: "last seen", median: "median", vendor: "vendor price", user: "your cost",
  crafted: "crafted cost", none: "no price", sessions: "your recorded sessions", model: "model estimate", mixed: "mixed sources",
  listings: "your listings", history: "price history", snapshots: "AH snapshots", sales: "your sales", weekly_pattern: "weekly pattern", missed_deals: "deal sightings" };
// Where a price observation came from, in words (raw keys like "blizzard_api" are not shown: audit M9)
const SOURCE_LABEL = { blizzard_api: "Blizzard API", addon: "addon scan", pooled: "other players' scans", import: "imported file", tsm: "TSM export", manual: "entered by hand" };
const TRUST_FLAG = {
  stale: ["stale", "Not current: no scan of this house in the last few hours has this item. The price is the last one seen or a median, not what is listed now."],
  diverging: ["diverging", "The last price seen and the median disagree by more than 25%: the median doesn't describe today's market. Check the AH before you act."],
  thin: ["thin", "Very few listings: one buyer or seller can move this price."],
  lone_high: ["few listed", "Only one or two listings, far above the usual price. Buying costs that much; selling a stack won't fetch it."],
  provisional: ["provisional history", "Less than 7 days of price history: the median and the trend are provisional."],
  falling: ["falling market", "The price now (or last seen) is well below its median: the market is falling, so a median overstates what it sells for."],
  short_depth: ["not enough listed", "Fewer units are listed than this needs: the rest would cost more, or isn't for sale."],
  not_listed: ["not listed now", "Nobody is selling this in the latest scan: the cost is an estimate from older prices."],
  no_price: ["no price", "No current, recent or historical price: this part isn't priced."],
  estimate: ["estimate", "A projection, not a recorded result."],
  rough: ["rough data", "Snapshots are hours apart: the estimate is rough."],
  theoretical: ["theoretical", "No demand evidence where you'd sell: the quantity isn't sized on sales, so this assumes everything sells. Treat it as a ceiling, not an expectation."],
};
const TRUST_CODES = new Set(Object.keys(TRUST_FLAG));
function trustAgeWords(s) {
  if (s === null || s === undefined || Number.isNaN(s)) return "age unknown";
  s = Math.max(0, s);
  if (s < 60) return "just now";
  if (s < 3600) return Math.round(s / 60) + " min ago";
  if (s < 48 * 3600) return Math.round(s / 3600) + " h ago";
  return Math.round(s / 86400) + " days old";
}
// Normalise a row (or an explicit {conf, age, basis, flags}) into one trust record. `o` overrides.
function trustOf(row, o = {}) {
  row = row || {};
  const q = o.quote !== undefined ? o.quote : (row.quote && typeof row.quote === "object" ? row.quote : null);
  const pick = (...v) => v.find((x) => x !== undefined && x !== null);
  const isCode = (b) => typeof b === "string" && (b in TRUST_BASIS || /^\d+-day median$/.test(b));
  let conf = pick(o.conf, row.conf, typeof row.confidence === "number" ? row.confidence : undefined, q && q.confidence);
  let age = pick(o.age, typeof row.age === "number" ? row.age : undefined, row.age_s, q && q.age_s);
  const at = pick(o.at, row.observed_at, row.data_as_of, q && q.observed_at);
  if (age === undefined && at) age = (Date.now() - at) / 1000;
  const basis = pick(o.basis, isCode(row.trust_basis) ? row.trust_basis : undefined, isCode(row.quote_basis) ? row.quote_basis : undefined, isCode(row.basis) ? row.basis : undefined, q && q.basis);
  const fl = [];
  const addF = (list) => (list || []).forEach((f) => { const c = typeof f === "string" ? f : f && f.code; if (TRUST_CODES.has(c) && !fl.includes(c)) fl.push(c); });
  addF(o.flags); addF(row.trust_flags); addF(row.flags); addF(q && q.flags);
  if (o.estimate) addF(["estimate"]);
  if (row.theoretical) addF(["theoretical"]);        // logic's GI-013 label: no demand evidence
  return { conf: conf === undefined ? null : +conf, age: age === undefined ? null : age, basis: basis || null, flags: fl,
    label: pick(o.label, q && q.label, ""), days: pick(o.days, q && q.days, row.days_of_history, typeof row.days === "number" ? row.days : undefined), notes: (q && q.notes) || [],
    listings: q ? q.listings : null, parts: q ? q.parts : null, why: o.why || null };
}
const trustLevel = (c) => c === null ? "none" : c >= 0.7 ? "high" : c >= 0.4 ? "medium" : "low";
const trustDeemph = (t) => t.flags.includes("stale") || t.flags.includes("diverging");
// A row's class: stale/diverging rows are visually de-emphasised (never read as "AH now").
function trustRowClass(row) { const t = trustOf(row); return trustDeemph(t) ? "t-deemph" : ""; }
function trustBasisWords(t) {
  const b = t.basis;
  if (!b || (b === "none" && t.flags.includes("no_price"))) return null;   // the "no price" flag says it
  if (b === "median") return (t.days ? t.days + "-day " : "") + "median";
  if (b === "live" && trustDeemph(t)) return "last scan";      // never "live" when stale/diverging
  return TRUST_BASIS[b] || b;
}
function trustBadge(row, o = {}) {
  const t = trustOf(row, o);
  const lvl = trustLevel(t.conf);
  // stale (or diverging) data (shared rule with the addon): the row keeps its level word (High / Medium / Low), shows
  // a "stale" marker with its age, and its colour is capped at amber (High and Medium -> amber, Low stays red). The
  // word is never "Stale" painted in a level colour. The class "t-capped" carries the cap (--warn in app.css).
  const lvlWord = { high: "High", medium: "Medium", low: "Low", none: "Unrated" }[lvl];
  const capped = trustDeemph(t) && lvl !== "low";      // stale Unrated is amber too; a fresh Unrated stays muted
  const isStale = t.flags.includes("stale");
  // the addon's order (1bbd0d6): the level word, then "stale", then the age ("High · stale · 3 d ago")
  const flagsOrd = isStale ? ["stale", ...t.flags.filter((f) => f !== "stale")] : t.flags;
  const parts = t.parts ? Object.entries(t.parts).filter(([k]) => !["snapshots_24h", "days"].includes(k)).map(([k, v]) => `${k} ${v}`).join(" × ") : "";
  const confTip = t.conf === null ? "No confidence rating for this number." :
    `Confidence ${t.conf.toFixed(2)} (${lvl}). ` + (o.confTip || "Source reliability × snapshots × listing depth × age × history × demand × volatility × basis") + (parts ? `: ${parts}.` : ".");
  const basis = trustBasisWords(t);
  const fixed = t.age === null && ["vendor", "user", "crafted"].includes(t.basis);
  const ageWords = fixed ? "fixed price" : trustAgeWords(t.age);
  const ageTip = fixed ? "A fixed price (vendor, your own cost or a crafted cost): it doesn't age like a market price." : t.age === null ? "When this data was observed is unknown." : `Data observed ${trustAgeWords(t.age)}` + (t.label ? ` (${t.label})` : "") + ".";
  const flagText = (f) => f === "lone_high" && t.listings ? `only ${t.listings} listed` : TRUST_FLAG[f][0];
  const tip = [confTip, ageTip, basis ? "Basis: " + basis + "." : null, ...t.flags.map((f) => flagText(f) + ": " + TRUST_FLAG[f][1]), ...t.notes, t.why].filter(Boolean).join("\n");
  // compact (decision D8, tables): the confidence word, the age, a stale or diverging warning at full strength, and
  // "+N" for the basis and the other flags; the full text is in the tooltip, the accessible name and the CSV
  const loud = o.compact ? t.flags.filter((f) => f === "stale" || f === "diverging") : t.flags;
  const more = o.compact ? (basis ? 1 : 0) + t.flags.length - loud.length : 0;
  const badge = h("span", { class: "trust t-" + lvl + (trustDeemph(t) ? " t-stale" : "") + (capped ? " t-capped" : "") + (o.compact ? " t-compact" : ""), "data-trust": lvl, "data-conf": t.conf === null ? "" : t.conf,
    "data-age": t.age === null ? "" : Math.round(t.age), tabindex: 0, role: "note", title: tip, "aria-label": `${lvlWord} confidence${isStale ? ", stale" : ""}, ${ageWords}${basis ? ", " + basis : ""}${flagsOrd.filter((f) => f !== "stale").length ? ", " + flagsOrd.filter((f) => f !== "stale").map((f) => TRUST_FLAG[f][0]).join(", ") : ""}`,
    "data-csv": o.compact ? [lvlWord, isStale ? "stale" : null, ageWords, basis, ...flagsOrd.filter((f) => f !== "stale").map(flagText)].filter(Boolean).join("; ") : null },
    h("span", { class: "t-conf", title: confTip }, lvlWord),
    loud.includes("stale") ? h("span", { class: "t-flag t-flag-stale", title: TRUST_FLAG.stale[1] }, flagText("stale")) : null,
    h("span", { class: "t-age", title: ageTip }, ageWords),
    basis && !o.compact ? h("span", { class: "t-basis", title: "Basis: " + basis + (t.label && t.label !== basis ? " — " + t.label : "") }, basis) : null,
    ...loud.filter((f) => f !== "stale").map((f) => h("span", { class: "t-flag t-flag-" + f, title: TRUST_FLAG[f][1] }, flagText(f))),
    more ? h("span", { class: "t-more", "aria-hidden": "true" }, "+" + more) : null);
  return badge;
}
// Several legs into one (a route step's materials, a plan): lowest confidence, oldest market data,
// weakest market basis, every flag (same rule as market/quote.py combine()).
function trustCombine(rows) {
  const ts = rows.filter(Boolean).map((r) => trustOf(r));
  if (!ts.length) return { conf: null, age: null, basis: null, flags: [] };
  const order = { none: 0, last_seen: 1, median: 2, live: 3 };
  const market = ts.filter((t) => t.basis in order);
  const weakest = (market.length ? market : ts).slice().sort((a, b) => ((order[a.basis] ?? 4) - (order[b.basis] ?? 4)) || ((a.conf ?? 1) - (b.conf ?? 1)))[0];
  const confs = ts.map((t) => t.conf).filter((c) => c !== null), ages = market.map((t) => t.age).filter((a) => a !== null);
  return { conf: confs.length ? Math.min(...confs) : null, age: ages.length ? Math.max(...ages) : null, basis: weakest.basis, days: weakest.days,
    flags: [...new Set(ts.flatMap((t) => t.flags))] };
}
// The table column that carries the badge (sorts by confidence).
const trustCol = (o = {}) => ({ key: "_trust", label: o.label || "Trust", cls: o.cls, tip: "Confidence (hover for the number), how old the data is, what the price is based on, and any warnings",
  sortVal: (r) => trustOf(o.row ? o.row(r) : r, o.of ? o.of(r) : {}).conf, render: (r) => trustBadge(o.row ? o.row(r) : r, { ...(o.of ? o.of(r) : {}), compact: o.full ? undefined : true }) });
// Your own realised results next to a projection (GI-109 part, TRU-021): matched flips per item and
// crafted-and-sold results per recipe from the Flip and Craft Trackers (last 90 days). Never blocks a page.
async function realisedHistory() {
  const [f, c] = await Promise.all([api("/api/flip-tracker?days=90").catch(() => null), api("/api/craft-tracker?days=90").catch(() => null)]);
  const items = {}, recipes = {};
  for (const x of (f && f.flips) || []) { const e = items[x.item_id] = items[x.item_id] || { profit: 0, n: 0, qty: 0 }; e.profit += x.profit || 0; e.n += 1; e.qty += x.qty || 0; }
  for (const r of (c && c.recipes) || []) if (r.sold) recipes[r.recipe_id] = { profit: r.profit || 0, n: r.sold, crafts: r.crafts };
  return { items, recipes };
}
function realisedCell(x, unit = "sale") {
  if (!x) return h("span", { class: "sub", title: "No sales of your own matched to this yet (Flip / Craft Tracker, last 90 days)" }, "–");
  return h("span", { title: `What you actually made on this over the last 90 days, from your auction mail: ${x.n} ${unit}${x.n === 1 ? "" : "s"}` },
    actTag("you"), " ", h("span", { class: x.profit >= 0 ? "up" : "down" }, money(x.profit)), h("span", { class: "sub" }, ` (${x.n})`));
}
const realisedCol = (get, unit, extra = {}) => ({ ...extra, key: "_realised", label: "You realised", tip: "Your own matched results for this (last 90 days): actual, not an estimate", sortVal: (r) => (get(r) || {}).profit ?? null, render: (r) => realisedCell(get(r), unit) });
// Projection vs recorded result labels (GI-095)
const estTag = (text = "estimate") => h("span", { class: "tag-est", title: "A projection from current prices and models, not a recorded result" }, text);
const actTag = (text = "actual") => h("span", { class: "tag-act", title: "Recorded from your own sales and transactions" }, text);

// ── API ──────────────────────────────────────────────────────────────────────
// Pages you've already opened come back instantly: GET responses for the heavy pages are kept in
// memory until you click "New prices — refresh" (the version you're looking at changes) or you save
// something that changes them. After 3 minutes the kept copy is still shown at once while a fresh
// one loads in the background for next time. Pages never change content by themselves.
const CLIENT_CACHEABLE = /^\/api\/(overview|items|flips|cross-ah|crafting|leveling|farming|world|shuffles|ledger|characters|portfolio|vendor-flips|swing|flip-tracker|craft-tracker|shopping-list|hours|my-items|scorecard|briefing|meta|guides|sales|signals)(\/|\?|$)/;
// Saving these changes no page (same list as the server's NO_INVALIDATE), so they keep the cache.
const KEEPS_CACHE = /^\/api\/(shopping-list\/save|cart(\/recheck)?|deals\/seen|addon-data|app-update\/(check|seen|install|auto|channel)|backups\/(create|keep)|craft-plan(\/clear)?)(\?|$)/;
const clientCache = new Map();
const CLIENT_TTL_MS = 180_000;
const CLIENT_STALE_MS = 1_800_000;
let seenAt = Date.now();   // when the data on screen was loaded; the server may answer with a copy at least this new
// The item tooltip's answers go with the pages' (TAB-APPA-009): new prices or a saved setting ask again.
function clientCacheClear() { clientCache.clear(); ItemTip.forget(); }

async function api(path, opts = {}) {
  const method = opts.method || "GET";
  const cacheable = method === "GET" && CLIENT_CACHEABLE.test(path) && !/[?&]ai=1/.test(path);
  let ver = "null";
  try { ver = JSON.stringify(seen); } catch { /* not initialised yet during start-up */ }
  if (cacheable) {
    const hit = clientCache.get(path);
    if (hit && hit.ver === ver) {
      const age = Date.now() - hit.at;
      // a kept copy's data ages move on by the time it has been kept (GB-039): "18 min ago" stays true
      if (age < CLIENT_TTL_MS) return shiftAges(structuredClone(hit.data), age / 1000);
      if (age < CLIENT_STALE_MS) {
        if (!hit.refreshing) {
          hit.refreshing = true;
          const meta = {};
          apiFetch(path, { ...opts, meta }).then((data) => clientCache.set(path, { ver, at: Date.now(), built: meta.builtAt, data: structuredClone(data) }))
            .catch(() => { hit.refreshing = false; });
        }
        return shiftAges(structuredClone(hit.data), age / 1000);
      }
    }
  } else if (method !== "GET" && !KEEPS_CACHE.test(path)) {
    clientCacheClear();
  }
  const meta = {};
  const data = await apiFetch(path, { ...opts, meta });
  if (cacheable) {
    if (clientCache.size > 80) clientCache.delete(clientCache.keys().next().value);
    clientCache.set(path, { ver, at: Date.now(), built: meta.builtAt, data: structuredClone(data) });
  }
  return data;
}
// Every `age` / `age_s` (seconds since the price was seen) in a page, moved on by `secs` (GB-039). The
// server does the same for its cached copies when it serves them (api/ages.py; their build time comes
// in the X-GI-Built-At header), so a page kept here or there never shows an age frozen at build time.
function shiftAges(o, secs, depth = 0) {
  secs = Math.floor(secs);
  if (!(secs > 0) || depth > 12 || o === null || typeof o !== "object") return o;
  if (Array.isArray(o)) { for (let i = 0; i < o.length; i++) o[i] = shiftAges(o[i], secs, depth + 1); return o; }
  for (const k of Object.keys(o)) {
    const v = o[k];
    if ((k === "age" || k === "age_s") && typeof v === "number") o[k] = v + secs;
    else if (v && typeof v === "object") shiftAges(v, secs, depth + 1);
  }
  return o;
}

// Per-boot page token (api/httpguard.py): sent on every request, required on writes. A restart (app
// update) makes a new one: a write refused with code "csrf" fetches it again and retries once.
let csrfToken = null, csrfLoading = null;
function pageToken(refresh) {
  if (refresh) csrfToken = null;
  if (csrfToken !== null) return Promise.resolve(csrfToken);
  if (!csrfLoading) {
    const tok = store.get("token", "");
    csrfLoading = fetch("/api/csrf", { headers: tok ? { Authorization: "Bearer " + tok } : {}, cache: "no-store" })
      .then((r) => (r.ok ? r.json() : {})).then((d) => { csrfToken = d.token || ""; return csrfToken; })
      .catch(() => "").finally(() => { csrfLoading = null; });
  }
  return csrfLoading;
}
// Requests time out (GI-080): a page read after REQUEST_TIMEOUT_MS, a save after SAVE_TIMEOUT_MS
// (opts.timeout overrides; imports pass a longer one). A page's reads are also cancelled when you
// leave the page (pageAbort, renewed by render()), so a slow page no longer keeps loading behind
// the next one. The server may still finish the work: its result is cached for the next visit.
const REQUEST_TIMEOUT_MS = 120_000, SAVE_TIMEOUT_MS = 200_000, LONG_TIMEOUT_MS = 600_000;   // a save may wait 180 s for a busy database (userwrite.py)
// jobs that legitimately take minutes: imports, the AI model, backups, update install, syncs
const LONG_REQUEST = /^\/api\/(import\/|advisor\/chat|backups\/|app-update\/install|hub|backfill|everloot\/sync|guides\/refresh|calibration\/refresh)/;
const NOT_PAGE_BOUND = /^\/api\/(version|status|csrf|addon-data|deals)(\/|\?|$)/;   // chrome and background polls
let pageAbort = new AbortController();
class RequestTimeout extends Error {}
async function apiFetch(path, opts = {}, retried = false) {
  const headers = { "Content-Type": opts.raw ? "application/octet-stream" : "application/json", "X-GI-Seen": String(seenAt) };
  const tok = store.get("token", "");
  if (tok) headers.Authorization = "Bearer " + tok;
  const csrf = await pageToken(false);
  if (csrf) headers["X-GoldIntel-Token"] = csrf;
  const method = opts.method || "GET";
  const ctl = new AbortController();
  const limit = opts.timeout || (LONG_REQUEST.test(path) ? LONG_TIMEOUT_MS : method === "GET" ? REQUEST_TIMEOUT_MS : SAVE_TIMEOUT_MS);
  let timedOut = false;
  const timer = setTimeout(() => { timedOut = true; ctl.abort(); }, limit);
  // only reads belong to the page; a save in flight is never cancelled by navigating away
  const page = method === "GET" && opts.page !== false && !NOT_PAGE_BOUND.test(path) ? pageAbort.signal : null;
  const onLeave = () => ctl.abort();
  if (page) { if (page.aborted) ctl.abort(); else page.addEventListener("abort", onLeave, { once: true }); }
  let res;
  try {
    res = await fetch(path, { method, headers, body: opts.body, signal: ctl.signal });
  } catch (e) {
    if (timedOut) throw new RequestTimeout(method === "GET"
      ? `the app took over ${Math.round(limit / 1000)} s to answer. It may still be working on it (big database or a busy moment): try again in a minute.`
      : `no answer within ${Math.round(limit / 1000)} s, so it's unknown whether it was saved. Reload the page to check before trying again.`);
    if (ctl.signal.aborted) { const a = new Error("cancelled: you left the page"); a.name = "AbortError"; throw a; }
    throw new Error("can't reach Gold Intel (is the app running?)");
  } finally {
    clearTimeout(timer);
    if (page) page.removeEventListener("abort", onLeave);
  }
  let data;
  try { data = await res.json(); } catch { data = { error: "invalid response" }; }
  if (res.status === 403 && data.code === "csrf" && !retried) { await pageToken(true); return apiFetch(path, opts, true); }
  if (!res.ok) { const err = new Error(data.error || ("HTTP " + res.status)); err.status = res.status; err.field = data.field; err.code = data.code; throw err; }
  if (opts.meta) opts.meta.builtAt = +(res.headers && res.headers.get("X-GI-Built-At")) || null;
  return data;
}
const post = (path, obj) => api(path, { method: "POST", body: JSON.stringify(obj) });

// ── generic components ───────────────────────────────────────────────────────
function table(cols, rows, opts = {}) {
  if (!rows || !rows.length) return emptyState(opts.empty || "No data yet.");
  // recommendation tables (opts.trust) carry the trust badge in the column after the item, on every row
  if (opts.trust && !cols.some((c) => c.key === "_trust")) {
    cols = cols.slice();
    cols.splice(1, 0, trustCol(typeof opts.trust === "object" ? opts.trust : {}));
  }
  // Column priority (Overhaul slice 3): prio 1 (or none) always shows; prio 2 hides below 1024 px, prio 3 below 760 px
  // (CSS .col-lt1024 / .col-lt760). A hidden column stays in the CSV, and the Columns picker (on for every table with a
  // priority) can bring it back at any width. `wrap`: a text column that wraps in a bounded cell instead of widening
  // the table.
  // opts.prioWide: a wide table (Crafting profits, Shuffles; UI review M8) drops its prio 2 columns below 1180 px
  // instead (CSS .prio-1180), so it fits at 1024 without scrolling sideways
  const PRIO_CLS = { 2: "col-lt1024", 3: "col-lt760" };
  if (opts.pick === undefined && cols.some((c) => PRIO_CLS[c.prio])) opts = { ...opts, pick: true };
  // a table without an id still remembers its sort and columns under a key of its own (its column keys), never a key
  // shared with every other table
  const tid = opts.id || "auto." + cols.map((c) => c.key).join(",").slice(0, 120);
  const key = "sort." + tid;
  let sort = store.get(key, opts.sort || null);
  const wrap = h("div", { class: "table-wrap" + (opts.stickyLast ? " sticky-last" : "") + (opts.prioWide ? " prio-1180" : "") + (opts.wrapClass ? " " + opts.wrapClass : "") });
  // rows past the limit (and rows the server already left out: opts.total) are said, not silently cut
  // (TAB-APPB-021 / TAB-APPC-012)
  const capNote = h("span", { class: "sub table-cap", role: "status" });
  // opts.pick: a Columns button chooses which columns show; the choice is kept per table (gi.cols.<id>).
  // Columns marked `fixed` (and the trust badge) always show. opts.hide = the keys hidden until you choose.
  let allCols = cols;
  const colKey = "cols." + tid;
  let hidden = opts.pick ? new Set(store.get(colKey, opts.hide || [])) : null;
  // priority columns you asked for in the picker show at every width (kept per table, gi.colsOn.<id>)
  const onKey = "colsOn." + tid;
  let forced = new Set(store.get(onKey, []));
  const pickable = (c) => !c.fixed && c.key !== "_trust" && (typeof c.label === "string" ? c.label.trim() : c.label);
  const narrowNow = (c) => !!PRIO_CLS[c.prio] && typeof window !== "undefined" && typeof window.matchMedia === "function"
    && window.matchMedia(c.prio === 2 ? (opts.prioWide ? "(max-width: 1180px)" : "(max-width: 1023px)") : "(max-width: 759px)").matches;
  const cellCls = (c) => [c.num ? "num" : "", c.cls || "", c.wrap ? "wrap-col" + (c.wrap === "wide" ? " wide" : "") : "", c.clip ? "clip-col" : "", PRIO_CLS[c.prio] && !forced.has(c.key) ? PRIO_CLS[c.prio] : ""].filter(Boolean).join(" ");
  // `clip`: a name column (an item) that must not push the figures out of view (UI review M6): it wraps to at most
  // two lines in a bounded width; the whole name is in the tooltip and the accessible name, and shows in full while
  // the keyboard focus is inside the cell
  const cellBody = (c, r) => {
    const v = c.render ? c.render(r) : (r[c.key] ?? "");
    if (!c.clip) return v;
    const full = (typeof v === "object" && v ? v.textContent : String(v)) || "";
    return h("span", { class: "clip2", title: full.trim() || null }, v);
  };
  // flags every row shares (a trust table): said once above the table, not repeated as a chip on each row; each row's
  // tooltip, accessible name and CSV still carry it, and its amber edge stays
  const sharedNote = h("div", { class: "table-shared" });
  let shared = [];
  if (opts.trust && rows.length > 1) {
    const rowOf = (r) => (typeof opts.trust === "object" && opts.trust.row ? opts.trust.row(r) : r);
    const of = (r) => (typeof opts.trust === "object" && opts.trust.of ? opts.trust.of(r) : {});
    const sets = rows.map((r) => trustOf(rowOf(r), of(r)).flags);
    shared = ["stale", "diverging"].filter((f) => sets.every((s) => s.includes(f)));
    if (shared.length) {
      sharedNote.append(stateNote("stale", `Every row: ${shared.map((f) => TRUST_FLAG[f][0]).join(", ")}. ${shared.map((f) => TRUST_FLAG[f][1]).join(" ")}`,
        { tag: shared.includes("stale") ? "Stale" : "Check", attrs: { "data-shared-flags": shared.join(" ") } }));
      allCols = cols = cols.map((c) => c.key === "_trust" ? { ...c, render: (r) => { const b = c.render(r); for (const f of shared) { const x = b.querySelector && b.querySelector(".t-flag-" + f); if (x) x.remove(); } return b; } } : c);
    }
  }
  // opts.pageSize: more rows than this are shown a page at a time (Prev / Next) instead of cut at opts.limit
  const pager = h("span", { class: "pager" });
  let page = 0;
  function render() {
    cols = hidden ? allCols.filter((c) => !pickable(c) || !hidden.has(c.key)) : allCols;
    const sorted = rows.slice();
    if (sort) {
      const col = cols.find((c) => c.key === sort.key);
      if (col) {
        const val = col.sortVal || ((r) => r[col.key]);
        sorted.sort((a, b) => {
          const x = val(a), y = val(b);
          if (x === y) return 0; if (x === null || x === undefined) return 1; if (y === null || y === undefined) return -1;
          return (x < y ? -1 : 1) * (sort.asc ? 1 : -1);
        });
      }
    }
    // sortable headers and clickable rows work from the keyboard too (Tab, then Enter or Space) (GI-081)
    const resort = (c) => { sort = { key: c.key, asc: sort && sort.key === c.key ? !sort.asc : false }; store.set(key, sort); page = 0; render();
      const th = wrap.querySelector(`th[data-key="${CSS.escape(String(c.key))}"]`); if (th) th.focus(); };
    const keyed = (fn) => (e) => { if ((e.key === "Enter" || e.key === " ") && e.target === e.currentTarget) { e.preventDefault(); fn(); } };
    const thead = h("thead", {}, h("tr", {}, cols.map((c) => h("th", {
      class: (cellCls(c) + (sort && sort.key === c.key ? " sorted" + (sort.asc ? " asc" : "") : "")).trim(),
      scope: "col", tabindex: c.label ? 0 : null, "data-key": c.key,
      "aria-sort": sort && sort.key === c.key ? (sort.asc ? "ascending" : "descending") : null,
      title: c.tip || "", onclick: () => resort(c), onkeydown: keyed(() => resort(c)),
    }, c.label))));
    const tbody = h("tbody");
    const lim = opts.limit || 500, total = Math.max(+opts.total || 0, rows.length);
    const size = opts.pageSize || 0, pages = size ? Math.ceil(sorted.length / size) : 1;
    let shown;
    if (size && pages > 1) {
      page = Math.max(0, Math.min(pages - 1, page));
      shown = sorted.slice(page * size, (page + 1) * size);
      capNote.textContent = `Rows ${page * size + 1}–${page * size + shown.length} of ${sorted.length} in this sort` + (total > rows.length ? ` (${total} in all)` : "") + `. Export CSV has all ${rows.length}.`;
      const go = (d) => { page += d; render(); const b = pager.querySelector(d < 0 ? ".pg-prev" : ".pg-next"); if (b && !b.disabled) b.focus(); wrap.scrollTop = 0; };
      pager.replaceChildren(h("button", { type: "button", class: "pg-prev", disabled: page === 0, "aria-label": "Previous page", onclick: () => go(-1) }, "‹ Prev"),
        h("span", {}, `Page ${page + 1} of ${pages}`),
        h("button", { type: "button", class: "pg-next", disabled: page >= pages - 1, "aria-label": "Next page", onclick: () => go(1) }, "Next ›"));
    } else {
      shown = sorted.slice(0, lim);
      pager.replaceChildren();
      capNote.textContent = sorted.length > lim
        ? `Showing the first ${lim} of ${total} rows in this sort. Export CSV has all ${rows.length}.`
        : total > rows.length ? `Showing ${rows.length} of ${total} rows (the newest or best ${rows.length}).` : "";
    }
    for (const r of shown) {
      const clickable = !!(opts.onRow || opts.detail);
      // opts.selected(row): the row a link pointed at (e.g. "Open" on the Trading Desk): gold edge + tint, and
      // scrollToSelected() brings it into view (Stage 4, H3)
      const sel = !!(opts.selected && opts.selected(r));
      const tr = h("tr", { class: (clickable ? "clickable" : "") + (opts.rowClass ? " " + (opts.rowClass(r) || "") : "") + (opts.trust ? " " + trustRowClass(typeof opts.trust === "object" && opts.trust.row ? opts.trust.row(r) : r) : "") + (sel ? " selected" : ""),
        tabindex: clickable || sel ? 0 : null, "aria-expanded": opts.detail && !opts.onRow ? "false" : null, "data-selected": sel ? "1" : null, "aria-current": sel ? "true" : null },
        cols.map((c) => h("td", { class: cellCls(c) || null }, cellBody(c, r))));
      tbody.append(tr);
      if (opts.onRow) { tr.addEventListener("click", () => opts.onRow(r, tr)); tr.addEventListener("keydown", keyed(() => opts.onRow(r, tr))); }
      else if (opts.detail) {
        const toggle = () => {
          if (tr.nextSibling && tr.nextSibling.classList && tr.nextSibling.classList.contains("detail")) { tr.nextSibling.remove(); tr.setAttribute("aria-expanded", "false"); return; }
          tr.after(h("tr", { class: "detail" }, h("td", { colspan: cols.length }, opts.detail(r))));
          tr.setAttribute("aria-expanded", "true");
        };
        tr.addEventListener("click", toggle);
        tr.addEventListener("keydown", keyed(toggle));
        tr._toggle = toggle;
      }
    }
    // opts.arrows: Up / Down (Home / End) move between the rows, Enter opens (above), Escape closes an open row's
    // drill-down and puts the focus back on its row. Focus elsewhere on the page is left alone.
    if (opts.arrows) tbody.addEventListener("keydown", (e) => {
      if (!["ArrowDown", "ArrowUp", "Home", "End", "Escape"].includes(e.key)) return;
      const all = Array.from(tbody.children).filter((x) => x.classList && x.classList.contains("clickable"));
      let tr = e.target;
      while (tr && tr.parentNode !== tbody) tr = tr.parentNode;
      if (!tr) return;
      if (tr.classList.contains("detail")) {                 // inside a drill-down: only Escape, back to its row
        if (e.key !== "Escape") return;
        const row = tr.previousSibling;
        if (row && row._toggle) { e.preventDefault(); e.stopPropagation(); row._toggle(); row.focus(); }
        return;
      }
      if (e.target !== tr) return;                           // a button or link inside the row keeps its keys
      const i = all.indexOf(tr);
      if (e.key === "Escape") {
        if (tr.getAttribute("aria-expanded") === "true" && tr._toggle) { e.preventDefault(); e.stopPropagation(); tr._toggle(); }
        return;
      }
      const j = e.key === "Home" ? 0 : e.key === "End" ? all.length - 1 : i + (e.key === "ArrowDown" ? 1 : -1);
      if (j >= 0 && j < all.length && j !== i) { e.preventDefault(); all[j].focus(); }
    });
    wrap.replaceChildren(h("table", { "data-rec": opts.trust ? "1" : null, "aria-label": opts.label || null }, opts.caption ? h("caption", { class: "sr-only" }, opts.caption) : null, thead, tbody));
    wrap._sorted = sorted;
  }
  render();
  // more columns to the right than the box shows: a fade on the right edge says so (review M7); kept up to date on
  // scroll and on any change of the box's size (the browser calls the observer once when the table is shown)
  const edge = () => wrap.classList.toggle("more-right", wrap.scrollWidth - wrap.scrollLeft - wrap.clientWidth > 2);
  wrap.addEventListener("scroll", edge, { passive: true });
  if (typeof ResizeObserver !== "undefined") new ResizeObserver(edge).observe(wrap);
  // CSV export of what the table shows (current sort). Prices go out as plain numbers in gold
  // (1g 2s 50c -> 1.025) so a spreadsheet can add them up; the header says "(gold)".
  const csv = () => {
    const data = (wrap._sorted || rows);
    // button-only columns (no label: Remove…, ✕, + Cart) aren't data (TAB-APPC-007)
    const ccols = cols.filter((c) => typeof c.label === "string" ? c.label.trim() : c.label);
    const cells = data.map((r) => ccols.map((c) => {
      const v = c.render ? c.render(r) : (r[c.key] ?? "");
      const text = csvText(v);
      const ms = csvMoney(v);                  // the one money amount, once the "actual"/"est" tags are left out
      const m = ms.length === 1 ? ms[0] : null;
      if (m && m.dataset.copper !== undefined && csvText(m) === text) return { text, gold: +m.dataset.copper / 10000 };
      return { text };
    }));
    const goldCol = ccols.map((_, i) => cells.some((row) => row[i].gold !== undefined) && cells.every((row) => row[i].gold !== undefined || row[i].text === "" || row[i].text === "n/a"));
    const esc = (t) => /[",\n]/.test(t) ? '"' + t.replace(/"/g, '""') + '"' : t;
    const label = (c) => typeof c.label === "string" ? c.label : csvText(c.label);
    // External sales (docs/EXTERNAL_SALES.md): a rate TSM's figures shaped keeps its number numeric (the "ext" mark is
    // left out) and says so in an "External demand" column; the credits (the table's opts.credits, else from the rows'
    // kinds) go in footer rows after a blank line, with exactly the texts and links shown on the page.
    const kinds = data.map((r) => [...new Set(xsKindsOf(r))]);
    const xsCol = kinds.some((k) => k.length);
    const credits = ((opts.credits || []).length ? opts.credits : xsCreditsForRows(data)).filter((c) => c && c.text && /^https:\/\//.test(String(c.url || "")));
    const lines = [ccols.map((c, i) => esc(label(c) + (goldCol[i] ? " (gold)" : ""))).concat(xsCol ? ["External demand"] : []).join(",")].concat(cells.map((row, j) =>
      row.map((x, i) => esc(goldCol[i] ? (x.gold === undefined ? "" : String(Math.round(x.gold * 10000) / 10000)) : x.text))
        .concat(xsCol ? [esc(kinds[j].map((k) => `${k}: ${XS_MARK[k][0]}`).join("; "))] : []).join(",")));
    if (credits.length) lines.push("", ...credits.map((c) => ["Credit", esc(String(c.text)), esc(String(c.url))].join(",")));
    const a = h("a", { href: URL.createObjectURL(new Blob([lines.join("\n")], { type: "text/csv" })), download: `gold-intel-${opts.id || "table"}-${new Date().toISOString().slice(0, 10)}.csv` });
    document.body.append(a); a.click(); a.remove();
  };
  let picker = null;
  if (opts.pick) {
    const pop = h("div", { class: "col-pop" + (opts.pickSlot ? " down" : ""), hidden: true, role: "group", "aria-label": "Columns shown" });
    const btn = h("button", { type: "button", class: "csv-btn col-btn", "aria-expanded": "false", title: "Choose the columns this table shows (kept for next time)" }, icon("columns"), " Columns");
    // a priority column the width hides shows unticked; ticking it shows it at every width (forced)
    const paint = () => pop.replaceChildren(...allCols.filter(pickable).map((c) => {
      const box = h("input", { type: "checkbox", checked: !hidden.has(c.key) && (forced.has(c.key) || !narrowNow(c)) });
      box.addEventListener("change", () => {
        if (box.checked) { hidden.delete(c.key); if (narrowNow(c)) forced.add(c.key); } else { hidden.add(c.key); forced.delete(c.key); }
        store.set(colKey, [...hidden]); store.set(onKey, [...forced]); render();
      });
      return h("label", { "data-prio": PRIO_CLS[c.prio] ? String(c.prio) : null }, box, typeof c.label === "string" ? c.label : csvText(c.label),
        PRIO_CLS[c.prio] ? h("span", { class: "sub m-0" }, c.prio === 2 ? " (wide screens)" : " (hidden on phones)") : null);
    }), h("button", { type: "button", class: "csv-btn mt-6", onclick: () => { hidden = new Set(opts.hide || []); forced = new Set(); store.set(colKey, [...hidden]); store.set(onKey, []); render(); paint(); } }, "Reset"));
    let isOpen = false;
    const open = (on) => { isOpen = !!on; pop.hidden = !on; btn.setAttribute("aria-expanded", on ? "true" : "false"); if (on) { paint(); const f = pop.querySelector("input"); if (f) f.focus(); } };
    btn.addEventListener("click", () => open(!isOpen));
    picker = h("span", { class: "col-menu", onkeydown: (e) => { if (e.key === "Escape" && isOpen) { open(false); btn.focus(); e.stopPropagation(); } } }, btn, pop);
    let wasOn = false;
    const outside = (e) => {
      if (picker.isConnected) wasOn = true; else if (wasOn) { document.removeEventListener("click", outside); return; }
      if (isOpen && !picker.contains(e.target)) open(false);
    };
    document.addEventListener("click", outside);
    if (opts.pickSlot) opts.pickSlot.replaceChildren(picker);
  }
  return h("div", { class: "table-box" }, shared.length ? sharedNote : null, wrap,
    h("div", { class: "table-foot" }, capNote, pager, opts.pick && !opts.pickSlot ? picker : null, h("button", { class: "csv-btn", title: "Download this table as CSV (opens in Excel/Numbers)", onclick: csv }, "Export CSV")));
}

// A table cell as CSV text (TAB-APPA-008 / TAB-APPC-007): an array of nodes is joined with spaces (it was
// "[object HTMLSpanElement]"), an input or select gives its value, buttons and the "actual"/"estimate" tags
// are left out, a trust badge reads "High; 21 min ago; live scan; falling market", data-csv wins.
function csvText(v) {
  const walk = (n) => {
    if (n === null || n === undefined || n === false) return "";
    if (Array.isArray(n)) return n.map(walk).filter((x) => x.trim()).join(" ");
    if (!(n instanceof Node)) return String(n);
    if (!(n instanceof Element)) return n.textContent;
    if (n.dataset && n.dataset.csv !== undefined) return n.dataset.csv;
    const tag = n.tagName;
    if (tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA") return n.type === "checkbox" ? (n.checked ? "yes" : "no") : String(n.value ?? "");
    if (tag === "BUTTON" || n.classList.contains("tag-est") || n.classList.contains("tag-act") || n.classList.contains("info")) return "";
    if (n.classList.contains("trust")) return Array.from(n.childNodes).map(walk).map((x) => x.replace(/\s+/g, " ").trim()).filter(Boolean).join("; ");
    return Array.from(n.childNodes).map(walk).join("");
  };
  return walk(v).replace(/\s+/g, " ").trim();
}
// The row a link selected (table opts.selected), scrolled into view and focused once its table is on the page.
function scrollToSelected(root, tries = 20) {
  const tr = root && root.querySelector && root.querySelector("tr[data-selected]");
  if (!tr) return null;
  // the page may not be on screen yet (its route is still returning): try again shortly
  if (!tr.isConnected) { if (tries > 0) setTimeout(() => scrollToSelected(root, tries - 1), 50); return tr; }
  if (tr.scrollIntoView) tr.scrollIntoView({ block: "center" });
  if (tr.focus && !userIsEditing()) tr.focus({ preventScroll: true });
  return tr;
}
// A Desk or Best actions row's own page, with the row's key in the address so that page selects it (Stage 4, H3):
// a craft opens #/crafting/<recipe id>, a shuffle #/shuffles/<main input>; other strategies open their page.
// The key comes from the row (recipe_id / item_key) or from its id ("craft:<recipe>:<route>").
function oppPageHref(r) {
  const fromId = () => { const p = String(r.id || "").split(":"); return p.length > 2 ? p[1] : null; };
  const key = r.kind === "craft" ? (r.recipe_id ?? fromId()) : r.kind === "shuffle" ? (r.item_key ?? fromId()) : null;
  return "#/" + r.page + (key !== null && key !== undefined && key !== "" ? "/" + encodeURIComponent(String(key)) : "");
}
function csvMoney(v) {
  if (Array.isArray(v)) return v.flatMap(csvMoney);
  if (!(v instanceof Element)) return [];
  return v.matches(".money") ? [v] : Array.from(v.querySelectorAll(".money"));
}

// ── charts (hand-drawn SVG, no library) ──────────────────────────────────────
// opts.days: x values are whole UTC days (day * 86400000, "2026-11-20"): label them as that calendar day,
// not as the local time of UTC midnight (which is the day before in the Americas). Timestamps (the
// default) are shown in your local time.
const UTC_DAY = (v) => new Date(v).toLocaleDateString(undefined, { timeZone: "UTC" });
const DAY_MS = 86400000;
// A line's points as the runs to draw: a missing value (null) or a hole wider than `gap` ms ends a run, so a
// day without data is a gap in the line, never a zero and never bridged (R5).
function lineSegments(points, gap) {
  const out = [];
  let cur = [];
  for (const p of points || []) {
    if (!p || p[1] === null || p[1] === undefined || Number.isNaN(p[1])) { if (cur.length) out.push(cur); cur = []; continue; }
    if (cur.length && gap && p[0] - cur[cur.length - 1][0] > gap) { out.push(cur); cur = []; }
    cur.push(p);
  }
  if (cur.length) out.push(cur);
  return out;
}
// The last `days` days of every series, counted back from the newest observed point (a dashed series is a
// forecast: it reaches into the future and doesn't move the window). days 0 / null = everything.
function chartWindow(series, days, bars) {
  if (!days) return { series, bars: bars || null, from: null };
  const xs = series.filter((s) => !s.dash).flatMap((s) => (s.points || []).filter((p) => p[1] !== null && p[1] !== undefined).map((p) => p[0]));
  if (!xs.length) return { series, bars: bars || null, from: null };
  const from = Math.max(...xs) - days * DAY_MS;
  const cut = (a) => (a || []).filter((p) => p[0] >= from);
  return { from, bars: bars ? { ...bars, points: cut(bars.points) } : null,
    series: series.map((s) => ({ ...s, points: cut(s.points), ...(s.band ? { band: cut(s.band) } : {}), ...(s.whiskers ? { whiskers: cut(s.whiskers) } : {}) })) };
}
const CHART_RANGES = [[7, "7d"], [30, "30d"], [90, "90d"], [0, "All"]];
// series: [{ name, color (a CSS colour or var(--token)), points: [[x, y|null]], dash?, band?: [[x, lo, hi]],
//            whiskers?: [[x, lo, hi]] }]   whiskers = that day's real minimum–maximum, drawn as a thin range bar
// opts: height, zero, days, fmt, xfmt, empty, mini, gap (ms: a wider hole breaks the line), ranges (true: 7d/30d/90d/All
//       buttons), range (the default, in days), id (remembers the range), bars: { name, points: [[x, n]], fmt } drawn as
//       light bars under the plot (units listed), label (what the chart shows, for screen readers).
function lineChart(series, opts = {}) {
  if (opts.days && !opts.xfmt) opts = { ...opts, xfmt: UTC_DAY };
  const fmt = opts.fmt || moneyText;
  const xAxis = opts.xfmt || ((v) => new Date(v).toLocaleDateString());
  const xTip = opts.xfmt || ((v) => new Date(v).toLocaleString());
  // a chart needs one series with 2+ points (or a band): single dots on full axes say nothing (audit L7, Stage 7)
  const count = (ss) => Math.max(0, ...ss.map((s) => (s.points || []).filter((p) => p[1] !== null && p[1] !== undefined).length + (s.band || []).length * 2));
  if (count(series) < 2) return h("div", { class: "chart-few", "data-chart-few": "1" }, emptyState(opts.empty || "Not enough history to chart yet: a line needs two or more points."));
  const rangeKey = opts.id ? "chart.range." + opts.id : null;
  let range = opts.ranges ? +((rangeKey && store.get(rangeKey, null)) ?? opts.range ?? 0) : 0;
  if (!CHART_RANGES.some((r) => r[0] === range)) range = 0;
  const NS = "http://www.w3.org/2000/svg";
  const el = (t, a) => { const e = document.createElementNS(NS, t); for (const [k, v] of Object.entries(a || {})) if (v !== null && v !== undefined) e.setAttribute(k, v); return e; };
  const plot = h("div", { class: "chart-plot" });
  const tip = h("div", { class: "chart-tip", hidden: true, role: "status" });
  function draw() {
    const win = chartWindow(series, range, opts.bars);
    const ss = win.series, bars = win.bars && win.bars.points.length ? win.bars : null;
    if (count(ss) < 2) { plot.replaceChildren(emptyState("Not enough history in this range. Try a longer one.")); return; }
    const pts = ss.flatMap((s) => s.points.filter((p) => p[1] !== null && p[1] !== undefined)
      .concat((s.band || []).flatMap((b) => [[b[0], b[1]], [b[0], b[2]]]), (s.whiskers || []).flatMap((b) => [[b[0], b[1]], [b[0], b[2]]])));
    // drawn at the box's real width (redrawn when it changes), so labels keep their size and the plot fills the panel
    const W = Math.max(280, Math.round(plot.clientWidth || 0) || (opts.mini ? 360 : 800)), H = opts.height || (opts.mini ? 150 : 250), BAR_H = bars ? (opts.mini ? 24 : 36) : 0;
    const P = { l: 58, r: 10, t: 10, b: 22 + BAR_H };
    const xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1]);
    const x0 = Math.min(...xs), x1 = Math.max(...xs);
    let y0 = Math.min(...ys, opts.zero ? 0 : Infinity), y1 = Math.max(...ys);
    if (y0 === y1) { y0 -= 1; y1 += 1; }
    const sx = (x) => P.l + ((x - x0) / Math.max(1, x1 - x0)) * (W - P.l - P.r);
    const sy = (y) => H - P.b - ((y - y0) / (y1 - y0)) * (H - P.t - P.b);
    const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, class: "chart" + (opts.mini ? " mini" : ""), role: "img", tabindex: 0,
      "aria-label": (opts.label || ss.map((s) => s.name).join(", ")) + ` from ${xAxis(x0)} to ${xAxis(x1)}. Arrow keys read the values.` });
    const rows = opts.mini ? 2 : 4;
    for (let i = 0; i <= rows; i++) {
      const y = y0 + ((y1 - y0) * i) / rows;
      svg.append(el("line", { x1: P.l, x2: W - P.r, y1: sy(y), y2: sy(y), class: "axis" }));
      const t = el("text", { x: P.l - 6, y: sy(y) + 4, "text-anchor": "end" }); t.textContent = fmt(y); svg.append(t);
    }
    for (const xv of (x1 - x0 > 4 * DAY_MS && !opts.mini ? [x0, (x0 + x1) / 2, x1] : [x0, x1])) {
      const t = el("text", { x: sx(xv), y: H - 6, "text-anchor": xv === x0 ? "start" : xv === x1 ? "end" : "middle" });
      t.textContent = xAxis(opts.days ? Math.round(xv / DAY_MS) * DAY_MS : xv); svg.append(t);
    }
    if (bars) {                                 // units listed per day: light bars in their own strip under the plot
      const top = H - 22 - BAR_H + 4, maxB = Math.max(1, ...bars.points.map((b) => b[1] || 0));
      const bw = Math.max(1.5, Math.min(12, ((W - P.l - P.r) / Math.max(1, bars.points.length)) * 0.6));
      for (const b of bars.points) {
        if (b[1] === null || b[1] === undefined) continue;          // no count that day: no bar (not a zero bar)
        const bh = Math.max(1, (b[1] / maxB) * (BAR_H - 6));
        svg.append(el("rect", { x: sx(b[0]) - bw / 2, y: top + (BAR_H - 6 - bh), width: bw, height: bh, class: "vol" }));
      }
    }
    for (const s of ss) {
      const col = "stroke:" + s.color, fill = "fill:" + s.color;
      if (s.band && s.band.length > 1) {          // shaded range, e.g. a forecast's 80% interval
        const top = s.band.map((b) => `${sx(b[0])},${sy(b[2])}`), bot = s.band.slice().reverse().map((b) => `${sx(b[0])},${sy(b[1])}`);
        svg.append(el("polygon", { points: top.concat(bot).join(" "), style: fill, "fill-opacity": 0.14, stroke: "none" }));
      }
      for (const w of s.whiskers || []) {         // the day's real minimum–maximum
        const x = sx(w[0]);
        svg.append(el("line", { x1: x, x2: x, y1: sy(w[1]), y2: sy(w[2]), class: "whisker", style: col }));
        svg.append(el("line", { x1: x - 2.5, x2: x + 2.5, y1: sy(w[1]), y2: sy(w[1]), class: "whisker", style: col }));
        svg.append(el("line", { x1: x - 2.5, x2: x + 2.5, y1: sy(w[2]), y2: sy(w[2]), class: "whisker", style: col }));
      }
      const segs = lineSegments(s.points, s.dash ? null : opts.gap);      // a forecast is one line
      const n = segs.reduce((a, g) => a + g.length, 0);
      for (const g of segs) {
        if (g.length > 1) svg.append(el("polyline", { points: g.map((q) => `${sx(q[0])},${sy(q[1])}`).join(" "), fill: "none", style: col, "stroke-width": 2, "stroke-linejoin": "round", ...(s.dash ? { "stroke-dasharray": "6 4" } : {}) }));
        // a lone point between two gaps would vanish as a line: mark it; few points: mark each
        if (g.length === 1 || n <= 45) for (const q of g) svg.append(el("circle", { cx: sx(q[0]), cy: sy(q[1]), r: 2.4, style: fill }));
      }
    }
    // crosshair + tooltip: the values at the nearest x, by pointer or arrow keys
    const stops = [...new Set(ss.flatMap((s) => s.points.filter((p) => p[1] !== null && p[1] !== undefined).map((p) => p[0]))
      .concat(bars ? bars.points.map((b) => b[0]) : []))].sort((a, b) => a - b);
    const cross = el("line", { y1: P.t, y2: H - 22, class: "cross", visibility: "hidden" });
    svg.append(cross);
    let at = -1;
    const show = (i) => {
      at = Math.max(0, Math.min(stops.length - 1, i));
      const x = stops[at], vx = sx(x);
      cross.setAttribute("x1", vx); cross.setAttribute("x2", vx); cross.setAttribute("visibility", "visible");
      const lines = [];
      for (const s of ss) {
        const p = s.points.find((q) => q[0] === x && q[1] !== null && q[1] !== undefined);
        const w = (s.whiskers || []).find((q) => q[0] === x), b = (s.band || []).find((q) => q[0] === x);
        if (!p && !w) continue;
        lines.push(h("div", { class: "tip-row" }, h("span", {}, h("i", { style: { background: s.color } }), s.name), h("b", {}, p ? fmt(p[1]) : "–")));
        if (w) lines.push(h("div", { class: "tip-row muted" }, h("span", {}, "day's min – max"), h("span", {}, `${fmt(w[1])} – ${fmt(w[2])}`)));
        if (b) lines.push(h("div", { class: "tip-row muted" }, h("span", {}, "80% range"), h("span", {}, `${fmt(b[1])} – ${fmt(b[2])}`)));
      }
      const bar = bars ? bars.points.find((q) => q[0] === x) : null;
      if (bar && bar[1] !== null && bar[1] !== undefined) lines.push(h("div", { class: "tip-row" }, h("span", {}, bars.name), h("b", {}, (bars.fmt || ((v) => Number(v).toLocaleString()))(bar[1]))));
      tip.replaceChildren(h("div", { class: "tip-x" }, xTip(x)), ...lines);
      tip.hidden = false;
      const frac = vx / W;
      tip.style.top = "8px";
      if (frac > 0.55) { tip.style.left = ""; tip.style.right = `calc(${(1 - frac) * 100}% + 10px)`; } else { tip.style.right = ""; tip.style.left = `calc(${frac * 100}% + 10px)`; }
    };
    const hide = () => { cross.setAttribute("visibility", "hidden"); tip.hidden = true; at = -1; };
    svg.addEventListener("mousemove", (e) => {
      const r = svg.getBoundingClientRect();
      if (!r.width || !stops.length) return;
      const vx = ((e.clientX - r.left) / r.width) * W;
      let best = 0, bd = Infinity;
      for (let i = 0; i < stops.length; i++) { const d = Math.abs(sx(stops[i]) - vx); if (d < bd) { bd = d; best = i; } }
      show(best);
    });
    svg.addEventListener("mouseleave", hide);
    svg.addEventListener("blur", hide);
    svg.addEventListener("keydown", (e) => {
      if (!stops.length) return;
      if (e.key === "ArrowLeft") { show(at < 0 ? stops.length - 1 : at - 1); e.preventDefault(); }
      else if (e.key === "ArrowRight") { show(at < 0 ? 0 : at + 1); e.preventDefault(); }
      else if (e.key === "Home") { show(0); e.preventDefault(); }
      else if (e.key === "End") { show(stops.length - 1); e.preventDefault(); }
      else if (e.key === "Escape") hide();
    });
    plot.replaceChildren(svg);
    plot._show = show; plot._stops = stops;
  }
  const seg = opts.ranges ? h("div", { class: "seg", role: "group", "aria-label": "Time range" }, CHART_RANGES.map(([d, l]) => h("button", { type: "button", "data-range": d,
    class: d === range ? "on" : "", "aria-pressed": d === range ? "true" : "false", onclick: (e) => {
      range = d; if (rangeKey) store.set(rangeKey, d);
      for (const b of e.currentTarget.parentNode.children) { const on = +b.dataset.range === d; b.classList.toggle("on", on); b.setAttribute("aria-pressed", on ? "true" : "false"); }
      tip.hidden = true; draw();
    } }, l))) : null;
  draw();
  if (typeof ResizeObserver !== "undefined") {
    let lastW = 0;
    new ResizeObserver(() => { const w = Math.round(plot.clientWidth || 0); if (w && Math.abs(w - lastW) > 6) { lastW = w; tip.hidden = true; draw(); } }).observe(plot);
  }
  const legend = opts.mini && series.length < 2 && !opts.bars ? null : h("div", { class: "legend" },
    series.map((s) => h("span", {}, h("i", { style: { background: s.color } }), s.name)),
    series.some((s) => (s.whiskers || []).length) ? h("span", {}, h("i", { class: "box", style: { background: (series.find((s) => (s.whiskers || []).length) || {}).color, width: "2px" } }), "day's min – max") : null,
    opts.bars ? h("span", {}, h("i", { class: "box", style: { background: "var(--text-2)" } }), opts.bars.name) : null);
  return h("div", { class: "chart-box" }, seg ? h("div", { class: "chart-head" }, h("span", { class: "sub m-0" }, opts.caption || ""), seg) : null, h("div", { class: "chart-area" }, plot, tip), legend);
}
// ── Hourly candles (market/hours.item_hourly) ──
// The app stores ONE market value per hour (from complete Blizzard snapshots), not trades, so a candle is
// built from consecutive hourly values: open = the value of the hour just before the candle (when that hour
// has data, else the candle's first value), close = its last value, high / low = the highest / lowest value
// among those. points = [[hour start ms, market value, units listed, snapshots]]; `every` = hours per candle
// (1, 4 or 24), binned on the viewer's local clock. An hour without a snapshot adds nothing: gaps stay gaps.
const HOUR_MS = 3600000;
function hourlyCandles(points, every = 1, offsetOf = (t) => new Date(t).getTimezoneOffset() * 60000) {
  const out = [];
  let cur = null, prev = null;
  for (const p of points || []) {
    if (!p || !(p[1] > 0)) continue;
    const off = offsetOf(p[0]), span = every * HOUR_MS;
    const start = Math.floor((p[0] - off) / span) * span + off;
    if (!cur || cur.t !== start) {
      const linked = prev && p[0] - prev[0] === HOUR_MS;        // the hour right before has data: it is the open
      cur = { t: start, span, o: linked ? prev[1] : p[1], h: p[1], l: p[1], c: p[1], units: p[2], n: 0, from: p[0], to: p[0], linked: !!linked };
      if (linked) { cur.h = Math.max(cur.h, prev[1]); cur.l = Math.min(cur.l, prev[1]); }
      out.push(cur);
    }
    cur.h = Math.max(cur.h, p[1]); cur.l = Math.min(cur.l, p[1]); cur.c = p[1]; cur.units = p[2]; cur.n += 1; cur.to = p[0];
    prev = p;
  }
  return out;
}
const CANDLE_RANGES = [[1, "24h"], [3, "3d"], [7, "7d"], [14, "14d"], [31, "30d"]];
const CANDLE_STEPS = [[1, "1h"], [4, "4h"], [24, "1d"]];
// opts: id (remembers range and candle size), mini, height, label.
function candleChart(points, opts = {}) {
  points = (points || []).filter((p) => p && p[1] > 0);
  if (points.length < 2) return emptyState(opts.empty || "Not enough hourly data to draw candles yet.");
  const key = (k) => (opts.id ? `candle.${k}.${opts.id}` : null);
  const pick = (k, list, dflt) => { const v = +((key(k) && store.get(key(k), null)) ?? dflt); return list.some((r) => r[0] === v) ? v : dflt; };
  let range = pick("range", CANDLE_RANGES, opts.range || 3), every = pick("step", CANDLE_STEPS, opts.step || 1);
  const NS = "http://www.w3.org/2000/svg";
  const el = (t, a) => { const e = document.createElementNS(NS, t); for (const [k, v] of Object.entries(a || {})) if (v !== null && v !== undefined) e.setAttribute(k, v); return e; };
  const plot = h("div", { class: "chart-plot" });
  const tip = h("div", { class: "chart-tip", hidden: true, role: "status" });
  const when = (t) => new Date(t).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
  const dayOnly = (t) => new Date(t).toLocaleDateString(undefined, { month: "short", day: "numeric" });
  function draw() {
    const last = points[points.length - 1][0], from = last - range * DAY_MS + HOUR_MS;
    const cs = hourlyCandles(points, every).filter((c) => c.to >= from);
    if (!cs.length) { plot.replaceChildren(emptyState("No hourly data in this range.")); return; }
    const W = Math.max(280, Math.round(plot.clientWidth || 0) || (opts.mini ? 360 : 800)), H = opts.height || (opts.mini ? 170 : 280), BAR_H = opts.mini ? 22 : 36;
    const P = { l: 58, r: 12, t: 10, b: 22 + BAR_H };
    const span = every * HOUR_MS;
    const x0 = Math.min(from, cs[0].t), x1 = Math.max(last + HOUR_MS, cs[cs.length - 1].t + span);
    let y0 = Math.min(...cs.map((c) => c.l)), y1 = Math.max(...cs.map((c) => c.h));
    if (y0 === y1) { y0 -= 1; y1 += 1; }
    const pad = (y1 - y0) * 0.06; y0 -= pad; y1 += pad;
    const sx = (x) => P.l + ((x - x0) / Math.max(1, x1 - x0)) * (W - P.l - P.r);
    const sy = (y) => H - P.b - ((y - y0) / (y1 - y0)) * (H - P.t - P.b);
    const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, class: "chart candles" + (opts.mini ? " mini" : ""), role: "img", tabindex: 0,
      "aria-label": (opts.label || "Hourly price candles") + ` from ${when(cs[0].t)} to ${when(last)}, ${cs.length} candles. Arrow keys read the values.` });
    const rows = opts.mini ? 2 : 4;
    for (let i = 0; i <= rows; i++) {
      const y = y0 + ((y1 - y0) * i) / rows;
      svg.append(el("line", { x1: P.l, x2: W - P.r, y1: sy(y), y2: sy(y), class: "axis" }));
      const t = el("text", { x: P.l - 6, y: sy(y) + 4, "text-anchor": "end" }); t.textContent = moneyText(Math.round(y)); svg.append(t);
    }
    for (const xv of (opts.mini ? [x0, x1] : [x0, (x0 + x1) / 2, x1])) {
      const t = el("text", { x: sx(xv), y: H - 6, "text-anchor": xv === x0 ? "start" : xv === x1 ? "end" : "middle" });
      t.textContent = range <= 1 ? new Date(xv).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" }) : dayOnly(xv); svg.append(t);
    }
    const slotW = sx(x0 + span) - sx(x0), bw = Math.max(1, Math.min(14, slotW * 0.7));
    const top = H - 22 - BAR_H + 4, maxU = Math.max(1, ...cs.map((c) => c.units || 0));
    for (const c of cs) {
      const cx = sx(c.t + span / 2), cls = c.c > c.o ? "up" : c.c < c.o ? "down" : "flat";
      if (c.h > c.l) svg.append(el("line", { x1: cx, x2: cx, y1: sy(c.h), y2: sy(c.l), class: "wick " + cls }));
      const yt = sy(Math.max(c.o, c.c)), bh = Math.max(1, sy(Math.min(c.o, c.c)) - yt);
      // direction never depends on colour alone: a rise is a hollow body, a fall a filled one
      svg.append(el("rect", { x: cx - bw / 2, y: yt, width: bw, height: bh, class: "body " + cls, "data-t": c.t }));
      if (c.units) { const uh = Math.max(1, (c.units / maxU) * (BAR_H - 6)); svg.append(el("rect", { x: cx - bw / 2, y: top + (BAR_H - 6 - uh), width: bw, height: uh, class: "vol" })); }
    }
    const lastC = cs[cs.length - 1];
    svg.append(el("line", { x1: P.l, x2: W - P.r, y1: sy(lastC.c), y2: sy(lastC.c), class: "last-price" }));
    const cross = el("line", { y1: P.t, y2: H - 22, class: "cross", visibility: "hidden" });
    svg.append(cross);
    let at = -1;
    const row = (l, v, cls) => h("div", { class: "tip-row" + (cls ? " " + cls : "") }, h("span", {}, l), h("b", {}, v));
    const show = (i) => {
      at = Math.max(0, Math.min(cs.length - 1, i));
      const c = cs[at], vx = sx(c.t + span / 2), ch = c.o ? (c.c - c.o) / c.o : 0;
      cross.setAttribute("x1", vx); cross.setAttribute("x2", vx); cross.setAttribute("visibility", "visible");
      tip.replaceChildren(h("div", { class: "tip-x" }, every === 24 ? dayOnly(c.t) : `${when(c.t)} – ${new Date(c.t + span).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" })}`),
        row("Open", moneyText(c.o)), row("High", moneyText(c.h)), row("Low", moneyText(c.l)), row("Close", moneyText(c.c)),
        row("Change", (ch > 0 ? "▲ +" : ch < 0 ? "▼ " : "") + (ch * 100).toFixed(1) + "%", ch > 0 ? "up" : ch < 0 ? "down" : ""),
        row("Units listed", Number(c.units || 0).toLocaleString()),
        every > 1 ? h("div", { class: "tip-row muted" }, h("span", {}, "hours with data"), h("span", {}, `${c.n} of ${every}`)) : null,
        !c.linked ? h("div", { class: "tip-row muted" }, h("span", {}, "no data the hour before: opens at its first value")) : null);
      tip.hidden = false;
      const frac = vx / W;
      tip.style.top = "8px";
      if (frac > 0.55) { tip.style.left = ""; tip.style.right = `calc(${(1 - frac) * 100}% + 10px)`; } else { tip.style.right = ""; tip.style.left = `calc(${frac * 100}% + 10px)`; }
    };
    const hide = () => { cross.setAttribute("visibility", "hidden"); tip.hidden = true; at = -1; };
    svg.addEventListener("mousemove", (e) => {
      const r = svg.getBoundingClientRect();
      if (!r.width) return;
      const vx = ((e.clientX - r.left) / r.width) * W;
      let best = 0, bd = Infinity;
      for (let i = 0; i < cs.length; i++) { const d = Math.abs(sx(cs[i].t + span / 2) - vx); if (d < bd) { bd = d; best = i; } }
      show(best);
    });
    svg.addEventListener("mouseleave", hide);
    svg.addEventListener("blur", hide);
    svg.addEventListener("keydown", (e) => {
      if (e.key === "ArrowLeft") { show(at < 0 ? cs.length - 1 : at - 1); e.preventDefault(); }
      else if (e.key === "ArrowRight") { show(at < 0 ? 0 : at + 1); e.preventDefault(); }
      else if (e.key === "Home") { show(0); e.preventDefault(); }
      else if (e.key === "End") { show(cs.length - 1); e.preventDefault(); }
      else if (e.key === "Escape") hide();
    });
    plot.replaceChildren(svg);
    plot._show = show; plot._candles = cs;
  }
  const seg = (list, cur, k, label, set) => h("div", { class: "seg", role: "group", "aria-label": label }, list.map(([v, l]) => h("button", { type: "button", "data-v": v,
    class: v === cur ? "on" : "", "aria-pressed": v === cur ? "true" : "false", onclick: (e) => {
      set(v); if (key(k)) store.set(key(k), v);
      for (const b of e.currentTarget.parentNode.children) { const on = +b.dataset.v === v; b.classList.toggle("on", on); b.setAttribute("aria-pressed", on ? "true" : "false"); }
      tip.hidden = true; draw();
    } }, l)));
  draw();
  if (typeof ResizeObserver !== "undefined") {
    let lastW = 0;
    new ResizeObserver(() => { const w = Math.round(plot.clientWidth || 0); if (w && Math.abs(w - lastW) > 6) { lastW = w; tip.hidden = true; draw(); } }).observe(plot);
  }
  const legend = h("div", { class: "legend" },
    h("span", {}, h("i", { class: "candle-key up" }), "rose (hollow)"), h("span", {}, h("i", { class: "candle-key down" }), "fell (filled)"),
    h("span", {}, h("i", { class: "candle-key flat" }), "unchanged"),
    h("span", {}, h("i", { class: "box", style: { background: "var(--text-2)" } }), "Units listed"),
    h("span", {}, h("i", { class: "candle-key last" }), "latest value"));
  return h("div", { class: "chart-box" },
    h("div", { class: "chart-head" }, seg(CANDLE_STEPS, every, "step", "Candle size", (v) => { every = v; }), seg(CANDLE_RANGES, range, "range", "Time range", (v) => { range = v; })),
    h("div", { class: "chart-area" }, plot, tip), legend);
}
// Umbral Market's numbers for one item (/api/umbral/item): every house you follow side by side, and each house's stored
// daily history as lines (lowest buyout and market value, units as bars). Nothing is requested from Umbral here.
const UMB_HOUSE_COLORS = ["var(--c1)", "var(--c4)", "var(--c6)", "var(--c3)", "var(--c5)", "var(--c2)"];
async function umbralItemBody(key) {
  const d = await api("/api/umbral/item?item=" + encodeURIComponent(key));
  if (!d.houses.length && !d.history.length) return [emptyState(d.enabled ? "Umbral Market's lists hold nothing for this item at your houses yet." : "Umbral Market is off.",
    [d.enabled ? "Lists and histories arrive with the hourly whole-house downloads." : h("span", {}, "Turn it on under ", h("a", { href: "#/settingssync" }, "Settings → Sync & sharing"), ".")])];
  const cols = [
    { key: "market_id", label: "Auction house", fixed: true, render: (r) => h("span", {}, r.market_id === state.market ? h("strong", {}, marketLabel(r.market_id)) : marketLabel(r.market_id), r.stale ? h("span", { class: "badge warn", title: "Scan older than 3 hours: check the auction house before acting" }, "stale") : null) },
    { key: "minp", label: "Buyout", num: true, tip: "Observed: lowest buyout per unit", render: (r) => money(r.minp) },
    { key: "mkt", label: "Market value", num: true, tip: "Calculated by Umbral Market: average of the cheapest 15% of units", render: (r) => money(r.mkt) },
    { key: "my_scan", label: "Your scan", num: true, tip: "Observed: the lowest buyout in your own Auctionator scan at this house, with its age", render: (r) => r.my_scan == null ? umbNum(null) : h("span", { title: "Your Auctionator scan, " + age(r.my_scan_at) }, money(r.my_scan), h("span", { class: "sub umb-lv" }, age(r.my_scan_at))) },
    { key: "med", label: "Median", num: true, prio: 2, tip: "Calculated by Umbral Market", render: (r) => money(r.med) },
    { key: "qty", label: "Units", num: true, tip: "Observed", render: (r) => umbNum(r.qty) },
    { key: "n", label: "Auctions", num: true, prio: 3, tip: "Observed", render: (r) => umbNum(r.n) },
    { key: "chg24", label: "24 h", num: true, render: (r) => r.chg24 == null ? umbNum(null) : trend(r.chg24 / 100) },
    { key: "chg7", label: "7 d", num: true, prio: 2, tip: "Calculated from the stored daily history", render: (r) => r.chg7 == null ? umbNum(null) : trend(r.chg7 / 100) },
    { key: "chg30", label: "30 d", num: true, prio: 2, tip: "Calculated from the stored daily history", render: (r) => r.chg30 == null ? umbNum(null) : trend(r.chg30 / 100) },
    { key: "sold_per_day", label: "Sold/day*", num: true, tip: "Estimate from TradeSkillMaster users' recorded sales, relayed by Umbral Market", render: (r) => rateCell(r.sold_per_day, r, "Estimate from TradeSkillMaster users' recorded sales, relayed by Umbral Market: units sold a day at this house.") },
    { key: "scanned_at", label: "Scan", render: (r) => fresh(r.scanned_at, 2) }];
  const mine = d.history.find((x) => x.market_id === state.market) || d.history[0];
  const others = d.history.filter((x) => x !== mine);
  const series = [];
  if (mine) {
    series.push({ name: "Market value · " + marketLabel(mine.market_id), color: UMB_HOUSE_COLORS[0], points: mine.points.map((p) => [p[0] * DAY_MS, p[2]]) });
    series.push({ name: "Lowest buyout · " + marketLabel(mine.market_id), color: "var(--text-2)", points: mine.points.map((p) => [p[0] * DAY_MS, p[1]]) });
  }
  others.forEach((x, i) => series.push({ name: "Market value · " + marketLabel(x.market_id), color: UMB_HOUSE_COLORS[1 + i % (UMB_HOUSE_COLORS.length - 1)], dash: true, points: x.points.map((p) => [p[0] * DAY_MS, p[2]]) }));
  const days = mine ? mine.points.length : 0;
  return [
    d.houses.length ? table(cols, d.houses, { id: "umb-houses", limit: 50, empty: "No house holds this item." }) : null,
    lineChart(series, { days: true, gap: 1.5 * DAY_MS, ranges: true, range: 30, id: "umb-item", label: "Umbral Market daily history",
      bars: mine ? { name: "Units listed", points: mine.points.map((p) => [p[0] * DAY_MS, p[3]]) } : null,
      empty: "No stored daily history for this item yet: it arrives with the next history download (one request per house, a few times a day)." }),
    h("p", { class: "note" }, mine && days ? `${days} stored day(s) at ${marketLabel(mine.market_id)}, ${UTC_DAY(mine.first_day * DAY_MS)} to ${UTC_DAY(mine.last_day * DAY_MS)}. ` : "", d.basis, " ",
      h("a", { href: d.url, target: "_blank", rel: "noopener noreferrer" }, "This item on Umbral Market")),
    xsCredits(d.credits)].filter(Boolean);
}

// Forever AH for one item (/api/foreverah/item): its row at each house with a cross-check against Umbral Market, and
// its daily history at this house (loaded on request: one request, kept an hour).
async function foreverAhItemBody(key) {
  const slot = h("div", {});
  const draw = async (note) => {
    const d = await api("/api/foreverah/item?" + mq("&item=" + encodeURIComponent(key)).replace(/^&/, ""));
    if (!d.on) { slot.replaceChildren(emptyState("Forever AH is off.", [h("span", {}, "Turn it on under ", h("a", { href: "#/settingssync" }, "Settings → Sync & sharing"), ". Nothing is requested until then.")])); return; }
    // low_gap_pct = (Umbral − Forever AH) / Forever AH: said from this row's side, in words
    const cmp = (r) => { const c = r.vs_umbral; if (!c) return h("span", { class: "muted", title: "Umbral Market has no row for this item at this house" }, "n/a");
      const g = c.low_gap_pct, m = c.mid_gap_pct;
      const word = g == null ? "" : g === 0 ? " · same lowest" : ` · Umbral's lowest ${Math.abs(g)}% ${g < 0 ? "under" : "over"} this`;
      return h("span", { class: c.agree === false ? "warn" : "", title: c.basis + (m != null ? ` Mid prices: Umbral's market value ${Math.abs(m)}% ${m < 0 ? "under" : "over"} this 10th percentile.` : "") },
        (c.agree == null ? "unknown" : c.agree ? "agrees" : "differs") + word); };
    const cols = [
      { key: "market_id", label: "Auction house", fixed: true, render: (r) => h("span", {}, r.market_id === state.market ? h("strong", {}, marketLabel(r.market_id)) : marketLabel(r.market_id), r.stale ? h("span", { class: "badge warn" }, "stale") : null) },
      { key: "min_unit", label: "Lowest", num: true, tip: "Observed: lowest unit buyout in Forever AH's snapshot", render: (r) => money(r.min_unit) },
      { key: "p10_unit", label: "10th pct", num: true, prio: 2, tip: "Observed: 10th-percentile unit price", render: (r) => money(r.p10_unit) },
      { key: "median_unit", label: "Median", num: true, prio: 3, tip: "Observed: median unit price", render: (r) => money(r.median_unit) },
      { key: "market_value", label: "Market value*", num: true, tip: "Forever AH's estimate: 14-day weighted average of each day's 10th-percentile price", render: (r) => money(r.market_value) },
      { key: "quantity", label: "Units", num: true, render: (r) => umbNum(r.quantity) },
      { key: "median_chg", label: "24 h", num: true, render: (r) => r.median_chg == null ? umbNum(null) : trend(r.median_chg / 100) },
      { key: "gone_per_day", sortVal: (r) => r.sold_per_day, label: "Gone/day*", num: true, prio: 2, tip: "Forever AH's estimate: auctions that vanished between snapshots with 2+ h left. Cancellations count too, so it overstates sales.", render: (r) => r.sold_per_day == null ? umbNum(null) : umbNum(r.sold_per_day, 1) },
      { key: "vs", label: "vs Umbral", render: cmp },
      { key: "snapshot_at", label: "Snapshot", render: (r) => fresh(r.snapshot_at, 2) }];
    const fetchBtn = h("button", { type: "button" }, d.history.length ? "Refresh history" : "Load daily history");
    fetchBtn.addEventListener("click", async () => {
      fetchBtn.disabled = true; fetchBtn.textContent = "Loading…";
      try { const r = await post("/api/foreverah/item/fetch", { item: key, market: state.market });
        if (r.state === "ok" || r.state === "cached") await draw(r.state === "cached" ? "Already loaded within the hour: shown as stored." : `${r.points} day(s) loaded.`);
        else { await draw(); toast("Couldn't load the history: " + (r.state === "no_house" ? "Forever AH's house for this market isn't known (the market needs its Blizzard house id: Settings → Sync & sharing → Blizzard houses)." : (r.error || r.why || r.state))); } }
      catch (e) { fetchBtn.disabled = false; fetchBtn.textContent = "Try again"; toast("Couldn't load: " + e.message); }
    });
    const series = [{ name: "Median unit", color: "var(--c4)", points: d.history.map((p) => [p[0] * DAY_MS, p[2]]) },
      { name: "Lowest buyout", color: "var(--text-2)", points: d.history.map((p) => [p[0] * DAY_MS, p[1]]) }];
    slot.replaceChildren(
      d.houses.length ? table(cols, d.houses, { id: "fah-houses-item", limit: 50 }) : emptyState("Forever AH's lists hold nothing for this item at your houses yet.", ["Lists arrive with the hourly download."]),
      h("div", { class: "row between wrap ai-c" }, h("h4", { class: "m-0" }, "Daily history at " + marketLabel(d.market_id)), h("span", { class: "row gap-6 ai-c" }, note ? h("span", { class: "note", role: "status" }, note) : null, fetchBtn)),
      d.history.length ? lineChart(series, { days: true, gap: 1.5 * DAY_MS, ranges: true, range: 90, id: "fah-item", label: "Forever AH daily history",
        bars: { name: "Units listed", points: d.history.map((p) => [p[0] * DAY_MS, p[3]]) } })
        : h("p", { class: "sub" }, "No history stored for this item here yet. Load it (one request to Forever AH)."),
      h("p", { class: "note" }, d.basis, " * Estimates by Forever AH."),
      xsCredits([d.credit || FAH_CREDIT]));
  };
  await draw();
  return [slot];
}

// The item's hourly candles as a lazy card body: /api/items/{key}/hourly (31 days kept, read once).
async function hourlyCandleBody(key, opts = {}) {
  const d = await api("/api/items/" + encodeURIComponent(key) + "/hourly?" + mq("&days=31"));
  if (!d.hours) return emptyState("No hourly prices for this item yet. They are recorded from each complete Blizzard snapshot of this house, for items with 5+ units over 3+ listings, and kept for " + (d.keep_days || 31) + " days.");
  return [candleChart(d.points, { id: opts.mini ? "side" : "item", mini: opts.mini, label: "Hourly price candles" }),
    opts.mini ? null : h("div", { class: "kpi-trust" }, trustBadge(d.trust, { why: "Measured market values, not estimates. The confidence is the share of hours in the last 31 days that have a snapshot." })),
    h("p", { class: "note" }, opts.mini ? "One market value per hour from Blizzard snapshots; open = the hour before."
      : `${d.hours} hourly values from ${new Date(d.first_at).toLocaleString()} to ${new Date(d.last_at).toLocaleString()} (your time zone). ` +
        "The app has one market value per hour (cheapest 15% of units, from complete Blizzard snapshots), not individual trades. So each candle opens at the value of the hour before it and closes at its last value; high and low are the highest and lowest hourly values in it. A 1h candle therefore has no wick. Hours without a snapshot are left empty.")];
}
// Signed horizontal bars: rows = [{ label, value (number), text? (node shown instead of the formatted value) }].
// Gains grow right in the up colour, losses left in the down colour, from a shared zero line; the value is
// printed with its sign, so the direction never depends on the colour.
function hbarChart(rows, opts = {}) {
  rows = (rows || []).filter((r) => r.value !== null && r.value !== undefined);
  if (!rows.length) return emptyState(opts.empty || "Nothing to chart yet.");
  const fmt = opts.fmt || ((v) => (v > 0 && opts.signed !== false ? "+" : "") + moneyText(v));
  const neg = Math.max(0, ...rows.map((r) => -r.value)), pos = Math.max(0, ...rows.map((r) => r.value));
  const span = (neg + pos) || 1, zero = (neg / span) * 100;
  return h("div", { class: "hbars", role: "list" }, rows.flatMap((r) => {
    const w = (Math.abs(r.value) / span) * 100;
    const cls = opts.neutral ? "" : r.value < 0 ? "down" : r.value > 0 ? "up" : "";
    return [h("span", { class: "hbar-label", role: "listitem" }, r.label),
      h("div", { class: "hbar-track", "aria-hidden": "true" },
        h("div", { class: "hbar-fill " + cls, style: r.value < 0 ? { right: (100 - zero) + "%", width: w + "%" } : { left: zero + "%", width: w + "%" } }),
        neg ? h("div", { class: "hbar-zero", style: { left: zero + "%" } }) : null),
      h("span", { class: "hbar-val " + cls }, r.text || fmt(r.value))];
  }));
}

// Every table gets an accessible name (L5): its own opts.label or caption, else the title of the panel or card it
// sits in, else the page title. Tables are named when they are added to the page (they are built before their card).
function tableHeading(t) {
  const box = t.closest ? t.closest(".card, .panel, .side-panel, section") : null;
  const hd = box && box.querySelector ? box.querySelector("h3, h2") : null;
  let txt = "";
  if (hd) for (const n of hd.childNodes) { if (n.nodeType === 3) txt += n.textContent; else if (n.nodeType === 1 && !(n.classList && (n.classList.contains("info") || n.classList.contains("trust")))) txt += n.textContent; }
  txt = txt.replace(/\s+/g, " ").trim();
  if (!txt) { const pt = document.querySelector("#page-title"); txt = pt ? pt.textContent.trim() : ""; }
  return txt;
}
function nameTable(t) {
  if (!t || !t.getAttribute || t.getAttribute("aria-label") || t.getAttribute("aria-labelledby") || (t.querySelector && t.querySelector("caption"))) return;
  const n = tableHeading(t);
  if (n) t.setAttribute("aria-label", n);
}
const TableNames = {
  ready: false,
  init() {
    if (this.ready || typeof MutationObserver === "undefined" || typeof document === "undefined" || !document.body) return;
    this.ready = true;
    new MutationObserver((ms) => {
      for (const m of ms) for (const n of m.addedNodes) {
        if (n.nodeType !== 1) continue;
        if (n.tagName === "TABLE") nameTable(n); else if (n.querySelectorAll) n.querySelectorAll("table").forEach(nameTable);
      }
    }).observe(document.body, { childList: true, subtree: true });
  },
};
// "Skip to content": the page uses hash routes, so the link moves focus itself instead of changing the address.
function setupSkipLink() {
  const a = document.querySelector("#skip-link");
  if (!a) return;
  a.addEventListener("click", (e) => { e.preventDefault(); const v = document.querySelector("#view"); if (v) v.focus(); });
}
// card(): the older call form of a panel (Stage 6, audit M1): the same section.card.panel with its slim header, so
// every page shares one container. The 190-odd call sites keep working unchanged.
function card(title, ...body) { return panel(title, {}, ...body); }
const loading = (t = "Loading…") => h("div", { class: "loading" }, t);
const errorBox = (e) => h("div", { class: "error", role: "alert" }, "Could not load: " + e.message);

// ── shared components (the design system's building blocks; styles in app.css §4) ──────────────
// Icons: 16px line drawings, drawn here (no icon font, no external file). `d` is one or more SVG paths.
const ICONS = {
  desk: "M2 2.5h5v5H2zM9 2.5h5v3H9zM9 7.5h5v6H9zM2 9.5h5v4H2z",
  bell: "M4 11V7a4 4 0 0 1 8 0v4l1.5 1.5h-11zM6.5 14a1.5 1.5 0 0 0 3 0",
  scan: "M7 12A5 5 0 1 0 7 2a5 5 0 0 0 0 10zM10.6 10.6L14 14M5 7h4M7 5v4",
  grid: "M2 2h5v5H2zM9 2h5v5H9zM2 9h5v5H2zM9 9h5v5H9z",
  trend: "M2 12l4-4 3 2 5-6M10.5 4H14v3.5",
  share: "M5.5 9a2 2 0 1 0 0-4 2 2 0 0 0 0 4zM11.5 8a1.6 1.6 0 1 0 0-3.2 1.6 1.6 0 0 0 0 3.2zM2 13.5c.3-1.8 1.7-3 3.5-3s3.2 1.2 3.5 3M10 10.2c.5-.2 1-.3 1.5-.3 1.4 0 2.3 1 2.5 2.3",
  flip: "M3 5.5h9.5M10 3l2.5 2.5L10 8M13 10.5H3.5M6 8L3.5 10.5 6 13",
  cart: "M1.5 2.5h2l1.8 7.5h7.2l1.5-5.5H4.5M6 13.5a.8.8 0 1 0 0-1.6.8.8 0 0 0 0 1.6zM11.5 13.5a.8.8 0 1 0 0-1.6.8.8 0 0 0 0 1.6z",
  tag: "M2 2h5.5l6.5 6.5L8.5 14 2 7.5zM5 5h.01",
  calendar: "M2.5 3.5h11v10h-11zM2.5 6.5h11M5.5 2v3M10.5 2v3",
  hammer: "M9 2.5l4.5 4.5-1.5 1.5-1.5-1.5-6 6a1.4 1.4 0 0 1-2-2l6-6L7 3.5z",
  leaf: "M3 13c0-6 3.5-10 10.5-10.5C13 9.5 9 13 3 13zM3 13l5-5",
  coins: "M6 8.5c2.2 0 4-.9 4-2s-1.8-2-4-2-4 .9-4 2 1.8 2 4 2zM2 6.5v3c0 1.1 1.8 2 4 2s4-.9 4-2M10 8.2c2.2 0 4 .8 4 1.9v1.4c0 1.1-1.8 2-4 2s-4-.9-4-2",
  box: "M2 5l6-3 6 3v6l-6 3-6-3zM2 5l6 3 6-3M8 8v6",
  gavel: "M8.5 2.5l4 4M6.5 4.5l4 4M9.5 3.5l-5 5M7.5 6.5L2.5 11.5M9 13.5h5",
  target: "M8 14A6 6 0 1 0 8 2a6 6 0 0 0 0 12zM8 10.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5zM8 8h.01",
  users: "M6 8a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5zM1.5 13.5c.3-2.3 2.1-3.8 4.5-3.8s4.2 1.5 4.5 3.8M11 3.3a2.3 2.3 0 0 1 0 4.4M12.5 10c1.2.5 1.9 1.7 2 3.5",
  bot: "M3 6h10v7H3zM8 6V3.5M8 3a.6.6 0 1 0 0-1.2A.6.6 0 0 0 8 3zM6 9.5h.01M10 9.5h.01M1.5 8.5v2M14.5 8.5v2",
  gear: "M8 10.2a2.2 2.2 0 1 0 0-4.4 2.2 2.2 0 0 0 0 4.4zM8 1.5v2M8 12.5v2M1.5 8h2M12.5 8h2M3.4 3.4l1.4 1.4M11.2 11.2l1.4 1.4M3.4 12.6l1.4-1.4M11.2 4.8l1.4-1.4",
  search: "M7 12A5 5 0 1 0 7 2a5 5 0 0 0 0 10zM10.6 10.6L14 14",
  collapse: "M9.5 4L5.5 8l4 4M13 4L9 8l4 4",
  close: "M3.5 3.5l9 9M12.5 3.5l-9 9",
  columns: "M2.5 2.5h11v11h-11zM6.2 2.5v11M9.8 2.5v11",
  open: "M9 2.5h4.5V7M13.5 2.5L8 8M11.5 9.5v4h-9v-9h4",
  refresh: "M13 8a5 5 0 1 1-1.5-3.5M13 2.5v3h-3",
  star: "M8 2l1.8 3.8 4.2.5-3.1 2.9.8 4.1L8 11.3l-3.7 2 .8-4.1L2 6.3l4.2-.5z",
};
function icon(name, title) {
  const NS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", "0 0 16 16"); svg.setAttribute("class", "ico");
  svg.setAttribute("aria-hidden", title ? "false" : "true");
  if (title) { svg.setAttribute("role", "img"); svg.setAttribute("aria-label", title); }
  const p = document.createElementNS(NS, "path");
  p.setAttribute("d", ICONS[name] || ICONS.desk);
  svg.append(p);
  return svg;
}
// Tabs: items = [[key, label]]; Left/Right move between them. Returns the bar; `pick(key)` runs on a change.
function tabBar(items, current, pick, label) {
  const bar = h("div", { class: "tabs", role: "tablist", "aria-label": label || null });
  const set = (k, focus) => {
    for (const b of bar.children) { const on = b.dataset.tab === String(k); b.classList.toggle("on", on); b.setAttribute("aria-selected", on ? "true" : "false"); b.setAttribute("tabindex", on ? "0" : "-1"); if (on && focus) b.focus(); }
  };
  items.forEach(([k, l], i) => bar.append(h("button", { type: "button", role: "tab", "data-tab": k, onclick: () => { set(k); pick(k); },
    onkeydown: (e) => {
      const d = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
      if (!d) return;
      e.preventDefault();
      const n = items[(i + d + items.length) % items.length][0];
      set(n, true); pick(n);
    } }, l)));
  set(current);
  return bar;
}
// Panel: a slim header (title, optional tabs, small controls) over a body.
//   panel("Title", { tabs: [{ key, label, render() -> node | [nodes] | Promise }], id (remembers the tab),
//                    tools: [nodes], flush (a table fills the panel edge to edge), class }, ...body)
function panel(title, opts, ...body) {
  const o = opts || {};
  const bodyEl = h("div", { class: "panel-body" }, ...body);
  let tabsEl = null;
  if (o.tabs && o.tabs.length) {
    const key = o.storeKey || (o.id ? "ptab." + o.id : null);      // storeKey: a page's existing saved-tab key
    let cur = (key && store.get(key, null)) || o.tabs[0].key, seq = 0;
    if (!o.tabs.some((t) => t.key === cur)) cur = o.tabs[0].key;
    const show = () => {
      const my = ++seq, t = o.tabs.find((x) => x.key === cur);
      let out;
      try { out = t.render(); } catch (e) { out = errorBox(e); }
      if (out && typeof out.then === "function") {
        bodyEl.replaceChildren(loading());
        out.then((kids) => { if (my === seq) bodyEl.replaceChildren(...[].concat(kids)); }).catch((e) => { if (my === seq) bodyEl.replaceChildren(errorBox(e)); });
      } else bodyEl.replaceChildren(...[].concat(out));
    };
    tabsEl = tabBar(o.tabs.map((t) => [t.key, t.label]), cur, (k) => { cur = k; if (key) store.set(key, k); show(); }, typeof title === "string" ? title : null);
    show();
  }
  return h("section", { class: "card panel" + (o.flush ? " flush" : "") + (o.class ? " " + o.class : "") },
    h("div", { class: "panel-head" }, h("h3", {}, ...[].concat(title)), tabsEl, o.tools ? h("div", { class: "panel-tools" }, ...o.tools) : null), bodyEl);
}
// Metric: a label, one figure and a line of context. A figure with no data says so (noData()), never 0.
//   opts: tip, key (the one gold-accented figure), href, trust (a row for trustBadge), lg, cls, title, flat (no box of its
//   own: a figure inside a card; figs() lays several out in a row)
const noData = (why, text = "no data") => h("span", { class: "nodata", title: why || "Nothing recorded for this yet" }, text);
function metric(label, value, sub, opts = {}) {
  const el = h(opts.href ? "a" : "div", { class: "metric" + (opts.key ? " key" : "") + (opts.flat ? " flat" : "") + (opts.cls ? " " + opts.cls : ""), href: opts.href || null, title: opts.title || null },
    h("div", { class: "metric-label" }, label, opts.tip ? info(opts.tip) : null),
    h("div", { class: "metric-value" + (opts.lg ? " lg" : "") }, value === null || value === undefined ? noData(opts.why) : value),
    h("div", { class: "metric-sub" }, ...[].concat(sub ?? "")));
  if (opts.trust) { el.append(h("div", { class: "kpi-trust" }, trustBadge(opts.trust))); if (trustDeemph(trustOf(opts.trust))) el.classList.add("t-deemph"); }
  return el;
}
// Figures inside a card (Overhaul slice 3: the old .kpi blocks): flat metrics in a wrapping row. figs([[label, value,
// sub, opts]]) skips null entries.
const figs = (list) => h("div", { class: "metric-row flat" }, list.filter(Boolean).map(([l, v, sub, o]) => metric(l, v, sub, { flat: true, ...(o || {}) })));
// A compact strip of label/value pairs (an item's key numbers).
const statStrip = (pairs) => h("div", { class: "stat-strip" }, pairs.filter(Boolean).map(([l, v, tip]) =>
  h("div", { class: "stat", title: tip || null }, h("div", { class: "stat-label" }, l), h("div", { class: "stat-value" }, v === null || v === undefined || v === "" ? noData() : v))));
// Profit or loss as money: sign ("+" / "−"), arrow (CSS) and colour together; null = no data.
function pnl(copper, opts = {}) {
  if (copper === null || copper === undefined || Number.isNaN(copper)) return noData();
  return h("span", { class: copper > 0 ? "up" : copper < 0 ? "down" : "" }, copper > 0 ? "+" : "", money(copper, opts));
}
// A profit the app itself calls speculative (an assumption about others) or suspect (flagged "too good to be true"):
// signed, but never in the profit colour or with the profit arrow (UI review M3). Muted, dotted underline, and a
// word for screen readers; `kind` names it ("speculative" | "unverified").
function softPnl(copper, kind = "speculative") {
  if (copper === null || copper === undefined || Number.isNaN(copper)) return noData();
  return h("span", { class: "soft-val", "data-soft": kind }, copper > 0 ? "+" : copper < 0 ? "−" : "", money(Math.abs(copper)), h("span", { class: "sr-only" }, ` (${kind})`));
}
// States: nothing here / a stale notice. (loading() and errorBox() are the other two.)
// emptyState(title, hint, opts): what is missing (title) and the next step (hint). A one-string message is split
// after its first sentence ("No recipes yet. Open each profession window…"). It keeps the class "empty" (the hook the
// smoke test and older code look for). opts.card: a page-level state in its own dashed box; opts.role, opts.attrs.
function emptyState(title, hint, opts = {}) {
  if ((hint === undefined || hint === null) && typeof title === "string") {
    const m = /^([^]+?[.!?])\s+(?=[A-Z(“"])([^]+)$/.exec(title);
    if (m) { title = m[1] + " "; hint = m[2]; }
  }
  return h("div", { class: "state empty-state empty" + (opts.card ? " card" : ""), role: opts.role || null, ...(opts.attrs || {}) },
    h("div", { class: "state-title" }, title), hint ? h("div", {}, hint) : null);
}
// Three labelled notes that must never look alike (UI review H3): data age (stale, amber), an assumption about other
// players (speculative, cyan: market intelligence), a market regime (structural break, blue). Each leads with its
// word in a tag, so the meaning does not rest on colour.
const STATE_NOTE = { stale: "Stale", speculative: "Speculative", regime: "Regime change" };
function stateNote(kind, body, opts = {}) {
  return h("div", { class: "state " + kind + (opts.cls ? " " + opts.cls : ""), role: opts.role || "note", "data-state-note": kind, ...(opts.attrs || {}) },
    h("span", { class: "state-tag" }, opts.tag || STATE_NOTE[kind]), h("span", { class: "state-body" }, ...[].concat(body)));
}
const staleState = (text) => stateNote("stale", typeof text === "string" ? text.replace(/^Stale:\s*/, "").replace(/^./, (x) => x.toUpperCase()) : text);
// A page-level empty state (no market, nothing to show on the page): the same component in its own box.
const emptyPanel = (text, hint) => emptyState(text, hint, { card: true, role: "status" });
// A titled group of related panels (e.g. Flips' capital cards): a small heading over the panels, no extra box.
const panelGroup = (title, ...panels) => h("section", { class: "panel-group", "aria-label": title }, h("h2", { class: "group-title" }, title), ...panels.filter(Boolean));
const filterBar = (...kids) => h("div", { class: "filter-bar", role: "search" }, ...kids);
const field = (label, control, tip) => h("label", { title: tip || null }, label, control);

// ── small in-page dialogs (instead of the browser's prompt/confirm/alert, which block the page) ──
// modal(title, body, buttons, opts): buttons = [{ label, value, primary, danger, requires }]; resolves with the
// clicked button's value (or null on Escape / clicking outside). A button with `check` runs it first and keeps
// the dialog open when it returns an error message. `requires`: a checkbox that must be ticked before the button
// is enabled (an acknowledgement). Enter submits only a `primary` button; a dialog for a consequential step has
// none, so it takes an explicit click. opts.focus: "cancel" puts the first focus on the first non-primary,
// non-danger button (the safe choice). The dialog is named by its title (aria-labelledby), keeps Tab and
// Shift+Tab inside itself, makes the page behind it inert, and gives focus back to where it was when it closes.
let modalSeq = 0;
function modal(title, body, buttons, opts = {}) {
  return new Promise((resolve) => {
    const opener = typeof document !== "undefined" ? document.activeElement : null;
    const err = h("div", { class: "note warn", role: "alert" });
    const behind = ["#shell", "#skip-link", "#sample-banner"].map((q) => $(q)).filter(Boolean);
    const wasInert = behind.map((el) => !!el.inert);
    const done = (v) => {
      back.remove(); document.removeEventListener("keydown", key, true);
      behind.forEach((el, i) => { el.inert = wasInert[i]; });
      if (opener && opener.isConnected && typeof opener.focus === "function") opener.focus();
      resolve(v);
    };
    const click = async (b) => {
      if (b.check) { const m = await b.check(); if (m) { err.textContent = m; return; } }
      done(typeof b.value === "function" ? b.value() : b.value);
    };
    const btns = buttons.map((b) => {
      const el = h("button", { class: b.primary ? "primary" : b.danger ? "danger" : "", type: b.primary ? "submit" : "button",
        onclick: b.primary ? null : () => click(b), disabled: b.requires ? !b.requires.checked : null }, b.label);
      if (b.requires) b.requires.addEventListener("change", () => { el.disabled = !b.requires.checked; });
      return el;
    });
    const primary = buttons.find((b) => b.primary);
    const tid = "modal-title-" + (++modalSeq);
    const box = h("form", { class: "modal", role: "dialog", "aria-modal": "true", "aria-labelledby": tid, onsubmit: (e) => { e.preventDefault(); if (primary) click(primary); } },
      h("h3", { id: tid }, title), ...[].concat(body), err, h("div", { class: "row modal-buttons" }, ...btns));
    const back = h("div", { class: "modal-back", onmousedown: (e) => { if (e.target === back) done(null); } }, box);
    const focusables = () => Array.from(box.querySelectorAll("button, input, select, textarea, a[href], [tabindex]"))
      .filter((el) => !el.disabled && !el.hidden && el.getAttribute("tabindex") !== "-1");
    const key = (e) => {
      if (e.key === "Escape") { e.stopPropagation(); done(null); return; }
      if (e.key !== "Tab") return;
      const f = focusables();
      if (!f.length) { e.preventDefault(); return; }
      const first = f[0], last = f[f.length - 1], at = document.activeElement;
      if (!box.contains(at)) { e.preventDefault(); (e.shiftKey ? last : first).focus(); }
      else if (e.shiftKey && at === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && at === last) { e.preventDefault(); first.focus(); }
    };
    document.addEventListener("keydown", key, true);
    document.body.append(back);
    behind.forEach((el) => { el.inert = true; });
    const safe = opts.focus === "cancel" ? btns.find((el, i) => !buttons[i].primary && !buttons[i].danger && !buttons[i].requires) : null;
    (safe || box.querySelector("input, select, textarea") || box.querySelector("button.primary") || btns[0]).focus();
  });
}
const confirmBox = (text, ok = "OK", opts = {}) => modal(opts.title || "Please confirm", h("p", { class: "modal-text" }, text),
  [{ label: "Cancel", value: false }, { label: ok, value: true, primary: true }]).then((v) => !!v);
// askBox(title, fields): fields = [{ key, label, value, type, placeholder, options: [[v, label]], hint, check(v) -> error }]
function askBox(title, fields, ok = "Save", intro = null) {
  const els = {};
  const rows = fields.map((f) => {
    const el = f.options ? h("select", {}, f.options.map(([v, l]) => h("option", { value: v, selected: String(v) === String(f.value ?? "") }, l)))
      : f.multiline ? h("textarea", { rows: 5, style: { width: "100%" }, readonly: true }, f.value ?? "")
      : h("input", { type: f.type || "text", value: f.value ?? "", placeholder: f.placeholder || "", style: { width: f.width || "220px" }, min: f.min });
    els[f.key] = el;
    return h("label", { class: "modal-field" }, h("span", {}, f.label), el, f.hint ? h("span", { class: "sub" }, f.hint) : null);
  });
  const read = () => Object.fromEntries(fields.map((f) => [f.key, els[f.key].value]));
  return modal(title, [intro ? h("p", { class: "modal-text" }, intro) : null, ...rows], [{ label: "Cancel", value: null },
    { label: ok, primary: true, value: read, check: () => { for (const f of fields) { const m = f.check && f.check(els[f.key].value, read()); if (m) return m; } return null; } }]);
}
// itemPicker(onPick): type a name (or id), pick from the list (uses /api/item-names, like the top-bar finder)
function itemPicker(onPick, placeholder = "item name or id") {
  const input = h("input", { type: "text", placeholder, autocomplete: "off", class: "w-240", "aria-label": "Item: " + placeholder });
  const list = h("div", { class: "finder-list", hidden: true });
  let items = [], on = -1, seq = 0, timer = null;
  const paint = () => {
    list.replaceChildren(...items.map((it, i) => h("a", { href: "#", class: i === on ? "on" : "", onmousedown: (e) => { e.preventDefault(); pick(it); } },
      qname(it.name, it.quality, String(it.item_id)), h("span", { class: "sub" }, ` #${it.item_id}`, it.priced ? "" : " · no prices here"))));
    list.hidden = !items.length;
  };
  const pick = (it) => { input.value = ""; items = []; paint(); onPick(it); };
  input.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      const q = input.value.trim(), my = ++seq;
      if (q.length < 2 && !/^\d+$/.test(q)) { items = []; return paint(); }
      try { const r = await apiFetch("/api/item-names?" + mq("&q=" + encodeURIComponent(q))); if (my === seq) { items = r; on = r.length ? 0 : -1; paint(); } } catch { /* offline */ }
    }, 120);
  });
  input.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown") { on = Math.min(items.length - 1, on + 1); paint(); e.preventDefault(); }
    else if (e.key === "ArrowUp") { on = Math.max(0, on - 1); paint(); e.preventDefault(); }
    else if (e.key === "Enter") { e.preventDefault(); if (items[on]) pick(items[on]); else if (/^\d+$/.test(input.value.trim())) pick({ item_id: +input.value.trim(), name: null }); }
    else if (e.key === "Escape") { items = []; paint(); }
  });
  input.addEventListener("blur", () => setTimeout(() => { list.hidden = true; }, 150));
  return h("span", { class: "finder" }, input, list);
}

// ── app state & routing ──────────────────────────────────────────────────────
// ── disenchant outcome (disenchanting/outcome.py): chance, quantity and value per material, the rates used ──
const DE = {
  qty(m) { return m.lo && m.hi && m.hi !== m.lo ? `${m.lo}-${m.hi}` : (m.lo ? String(m.lo) : (m.when ? "~" + (+m.when).toFixed(1) : "")); },
  chance(m) { return m.chance === null || m.chance === undefined ? "?" : (m.chance > 0 && m.chance < 0.01 ? "<1%" : pct(m.chance)); },
  // "your rates (34)" / "blended" / "typical", with what it means on hover
  ratesTag(r) {
    if (!r) return null;
    const tip = r.source === "yours" ? `From your own ${r.n} disenchants of items in this band (Disenchant Tracker).`
      : r.source === "blended" ? `Your ${r.n} disenchant(s) in this band blended with typical rates (your weight ${pct(r.weight)}): too few to use alone yet.`
        : "Typical rates for this band (Everloot's player-reported results, else Classic's table): you have no disenchants of this band yet, or Use my disenchant rates is off.";
    return h("span", { class: "pill" + (r.source === "yours" ? " ok" : ""), title: tip }, r.source === "blended" ? `blended (${r.n} yours)` : r.label);
  },
  // the tooltip card's "Disenchants into" block: one line per material and the expected total after the cut
  tipBlock(de, line) {
    const out = [h("div", { class: "tip-head" }, "Disenchants into")];
    for (const m of de.materials) {
      out.push(line(`${DE.qty(m) ? DE.qty(m) + " " : ""}${m.name || "item " + m.item_id}`,
        h("span", {}, DE.chance(m), m.net_value !== null && m.net_value !== undefined ? h("span", { class: "tip-muted" }, " · ~" + moneyText(m.net_value)) : null)));
    }
    out.push(line("Expected, after the cut", h("span", {}, de.net !== null && de.net !== undefined ? money(de.net) : "no price", " ", DE.ratesTag(de.rates))));
    return out;
  },
};

// ── item tooltips: hover or focus any item name / item link for a WoW-style card ────────────────────
// One card element for the whole page; one delegated listener set on the document (no per-row handlers).
// The card's data comes from GET /api/item-tip/<key> (light: services/itemtip.py), asked for after a short
// hover delay and kept here per market and item. Esc hides it; it is placed inside the window. Built with
// h() (text nodes only, never innerHTML), so it works under the page's CSP. No item icons: the app has none
// locally and fetches no outside images.
const ItemTip = {
  DELAY_MS: 250, HIDE_MS: 120, TTL_MS: 120_000, MAX: 300,
  cache: new Map(),          // market + " " + key -> { at, data } | { at, pending: Promise }
  gen: 0,                    // bumped by forget(): an answer asked for before it is not kept
  forget() { this.cache.clear(); this.gen++; },
  el: null, anchor: null, key: null, timer: null, hideTimer: null, seq: 0, ready: false,
  keyOf(el) {
    if (!el || !el.closest) return null;
    const a = el.closest("[data-item], a");
    if (!a) return null;
    if (a.dataset && a.dataset.item) return { anchor: a, key: a.dataset.item };
    const m = String(a.getAttribute("href") || "").match(/^#\/item\/([0-9]+(?:\|[\w:.;=,-]+)?)$/);
    return m ? { anchor: a, key: decodeURIComponent(m[1]) } : null;
  },
  init() {
    if (this.ready || typeof document === "undefined") return;
    this.ready = true;
    document.addEventListener("mouseover", (e) => this.enter(e.target, false));
    document.addEventListener("mouseout", (e) => this.leave(e.target, e.relatedTarget));
    document.addEventListener("focusin", (e) => this.enter(e.target, true));
    document.addEventListener("focusout", (e) => this.leave(e.target, e.relatedTarget));
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && this.anchor) this.hide(); });
    if (typeof window !== "undefined" && window.addEventListener) {
      window.addEventListener("scroll", () => this.hide(), { passive: true, capture: true });
      window.addEventListener("hashchange", () => this.hide());
    }
  },
  enter(target, focus) {
    const hit = this.keyOf(target);
    if (!hit) return;
    clearTimeout(this.hideTimer);
    if (hit.anchor === this.anchor && hit.key === this.key) return;
    clearTimeout(this.timer);
    this.timer = setTimeout(() => this.show(hit.anchor, hit.key), focus ? 0 : this.DELAY_MS);
  },
  leave(target, to) {
    const hit = this.keyOf(target);
    if (!hit) return;
    if (to && hit.anchor.contains && hit.anchor.contains(to)) return;
    clearTimeout(this.timer);
    if (hit.anchor === this.anchor) this.hideTimer = setTimeout(() => this.hide(), this.HIDE_MS);
  },
  card() {
    if (!this.el) {
      this.el = h("div", { id: "item-tip", class: "item-tip", role: "tooltip", hidden: true });
      document.body.append(this.el);
    }
    return this.el;
  },
  load(key) {
    const market = state.market || "";
    const id = market + " " + key;
    const hit = this.cache.get(id);
    if (hit && Date.now() - hit.at < this.TTL_MS) return hit.pending || Promise.resolve(hit.data);
    const gen = this.gen;
    const pending = apiFetch("/api/item-tip/" + encodeURIComponent(key) + "?" + mq(), { page: false, timeout: 20_000 })
      .then((data) => { if (gen === this.gen) this.cache.set(id, { at: Date.now(), data }); return data; },
        (e) => { if (gen === this.gen) this.cache.delete(id); throw e; });
    this.cache.set(id, { at: Date.now(), pending });
    while (this.cache.size > this.MAX) this.cache.delete(this.cache.keys().next().value);
    return pending;
  },
  async show(anchor, key) {
    if (!anchor || (anchor.isConnected === false)) return;
    const seq = ++this.seq;
    this.anchor = anchor; this.key = key;
    const el = this.card();
    anchor.setAttribute("aria-describedby", "item-tip");
    const cached = this.cache.get((state.market || "") + " " + key);
    el.replaceChildren(cached && cached.data ? this.render(cached.data) : h("div", { class: "tip-muted" }, "Loading…"));
    el.hidden = false;
    this.place();
    if (cached && cached.data && Date.now() - cached.at < this.TTL_MS) return;
    try {
      const d = await this.load(key);
      if (seq !== this.seq) return;               // moved on meanwhile
      el.replaceChildren(this.render(d));
    } catch (e) {
      if (seq !== this.seq) return;
      el.replaceChildren(h("div", { class: "tip-muted" }, "Couldn't load this item: " + (e && e.message || e)));
    }
    this.place();
  },
  hide() {
    clearTimeout(this.timer); clearTimeout(this.hideTimer);
    this.seq++;
    if (this.anchor && this.anchor.removeAttribute) this.anchor.removeAttribute("aria-describedby");
    this.anchor = null; this.key = null;
    if (this.el) this.el.hidden = true;
  },
  // beside the item, inside the window: below it when there is room, else above; never past an edge
  place() {
    const el = this.el, a = this.anchor;
    if (!el || !a || !a.getBoundingClientRect) return;
    const r = a.getBoundingClientRect(), t = el.getBoundingClientRect();
    const W = (typeof window !== "undefined" && window.innerWidth) || 1024, H = (typeof window !== "undefined" && window.innerHeight) || 768;
    const w = t.width || 280, ht = t.height || 200, gap = 8;
    let left = Math.min(Math.max(gap, r.left), Math.max(gap, W - w - gap));
    let top = r.bottom + gap;
    if (top + ht > H - gap) top = r.top - ht - gap >= gap ? r.top - ht - gap : Math.max(gap, H - ht - gap);
    el.style.left = Math.round(left) + "px";
    el.style.top = Math.round(top) + "px";
  },
  // a sentence that names items (the briefing): the same text, each named item's first mention an anchor
  named(text, items) {
    const out = [];
    let rest = String(text ?? "");
    for (const it of Array.isArray(items) ? items : []) {
      const i = it && it.name ? rest.indexOf(it.name) : -1;
      if (i < 0) continue;
      out.push(rest.slice(0, i), qname(it.name, null, it.key));
      rest = rest.slice(i + it.name.length);
    }
    out.push(rest);
    return out.filter((x) => x !== "");
  },
  render(d) {
    const line = (l, r, cls) => h("div", { class: "tip-line" + (cls ? " " + cls : "") }, h("span", {}, l), r === undefined || r === null ? null : h("span", {}, r));
    const out = [h("div", { class: "tip-name q" + (d.quality ?? 1) }, d.name || "Item " + d.item_id)];
    if (d.variant) out.push(h("div", { class: "tip-muted" }, "Variant " + d.variant));
    if (d.binding) out.push(h("div", {}, d.binding));
    if (d.item_level) out.push(h("div", { class: "tip-ilvl" }, "Item Level " + d.item_level));
    const kind = [d.slot, d.subtype || (d.slot ? null : d.type)].filter(Boolean);
    if (kind.length === 2) out.push(line(kind[0], kind[1]));
    else if (kind.length) out.push(h("div", {}, kind[0]));
    if (d.slot && d.type && !d.subtype) out.push(h("div", { class: "tip-muted" }, d.type));
    if (d.dps) out.push(h("div", {}, `(${Number(d.dps).toFixed(1)} damage per second)`));
    if (d.armor) out.push(h("div", {}, d.armor + " Armor"));
    for (const [label, v] of d.stats || []) out.push(h("div", { class: "tip-stat" }, `${v > 0 ? "+" : ""}${v} ${label}`));
    if (d.vary) out.push(h("div", { class: "tip-muted" }, "Stats vary by suffix"));
    if (d.required_level) out.push(h("div", {}, "Requires Level " + d.required_level));
    if (d.stack > 1) out.push(h("div", { class: "tip-muted" }, "Stacks to " + d.stack));
    if (d.vendor_sell) out.push(line("Sell price", money(d.vendor_sell)));
    const gi = [h("div", { class: "tip-head" }, "Gold Intel")];
    const rq = d.resale_quote || {};
    gi.push(line("Resale value", d.resale !== null && d.resale !== undefined ? h("span", {}, money(d.resale), " ", trustBadge(rq)) : h("span", { class: "tip-muted" }, "no current price")));
    if (d.median !== null && d.median !== undefined) gi.push(line("Median (30 days)", money(d.median)));
    if (d.trend_7d !== null && d.trend_7d !== undefined || d.trend_30d !== null && d.trend_30d !== undefined) gi.push(line("Trend 7d / 30d", h("span", {}, trend(d.trend_7d), " / ", trend(d.trend_30d))));
    if (d.sales_per_day !== null && d.sales_per_day !== undefined) gi.push(line("Sales / day", h("span", {}, perDay(d.sales_per_day) + (d.sales_label && d.sales_label !== "unknown" ? ` (${d.sales_label} estimate)` : ""), xsMark(d.demand_external))));
    const de = d.disenchant;
    if (de && de.can === false) gi.push(line("Disenchant", h("span", { class: "tip-muted" }, "can't be disenchanted")));
    else if (de && de.value !== null && de.value !== undefined && Array.isArray(de.materials) && de.materials.length) gi.push(...DE.tipBlock(de, line));
    else if (de && de.value !== null && de.value !== undefined) gi.push(line("Disenchant (avg)", money(de.value)));
    else if (de) gi.push(line("Disenchant", h("span", { class: "tip-muted" }, de.why || "no price for its materials")));
    if (d.craft && d.craft.cost !== null && d.craft.cost !== undefined) gi.push(line("Crafted from", h("span", {}, money(d.craft.cost), d.craft.recipe ? h("span", { class: "tip-muted" }, " " + d.craft.recipe) : null)));
    if (d.held && d.held.units) gi.push(line("You hold", d.held.units + (d.held.here !== d.held.units ? ` (${d.held.here} here)` : "")));
    // the provider credit when the sales line is TSM's (or blended with it): the payload's own credits
    return h("div", {}, ...out, ...gi, xsCreditsOf(d, { cls: "tip-credits" }));
  },
};

const state = { market: store.get("market", ""), status: null, chars: null };
const view = () => $("#view");
const routes = {};
function route(name, title, fn) { routes[name] = { title, fn }; }
function mq(extra = "") { return "market=" + encodeURIComponent(state.market || "") + extra; }

// ── navigation: one list for the sidebar, each page's tabs and the old addresses (R2) ─────────────
// Every entry is one sidebar link; its `tabs` are the routes it holds ([route, tab label]); the first one is
// where the link goes. Each route keeps its own address (#/cross, #/planner, …), so old links and bookmarks
// open the right entry with the right tab. `also`: routes shown under the entry without a tab (an item's page).
const NAV = [
  ["Desk", [
    { label: "Trading Desk", icon: "desk", tabs: [["desk", "Desk"], ["sessionplan", "Session plan"]] },
    { label: "Alerts", icon: "bell", tabs: [["alerts", "Alerts"], ["missed", "Missed deals"]] }]],
  ["Market", [
    { label: "Market Scanner", icon: "scan", tabs: [["auction"]], also: ["item"] },
    { label: "Market list", icon: "grid", tabs: [["umbral"]] },
    { label: "Market Trends", icon: "trend", tabs: [["intel", "Trends"], ["scorecard", "Signals"], ["patterns", "Weekly patterns"]] },
    { label: "Shared Sales", icon: "share", tabs: [["sharedsales"]] }]],
  ["Trade", [
    { label: "Flips", icon: "flip", tabs: [["flips", "Same house"], ["cross", "Neutral ⇄ Faction"], ["vendorflips", "Vendor"], ["swing", "Swing"]] },
    { label: "Cart", icon: "cart", tabs: [["cart"]] },
    { label: "Posting & Sniper", icon: "tag", tabs: [["posting"]] },
    { label: "Content Events", icon: "calendar", tabs: [["events"]] }]],
  ["Craft & farm", [
    { label: "Crafting", icon: "hammer", tabs: [["crafting", "Profits"], ["planner", "Planner"], ["shuffles", "Shuffles"], ["disenchant", "Disenchanting"], ["shopping", "Shopping list"]] },
    { label: "Farming", icon: "leaf", tabs: [["farming", "Rankings"], ["routes", "Routes"]] }]],
  ["Portfolio", [
    { label: "Gold & P&L", icon: "coins", tabs: [["ledger", "Ledger"], ["portfolio", "Portfolio"]] },
    { label: "Holdings", icon: "box", tabs: [["myitems", "Items"], ["stockhealth", "Inventory health"], ["alts", "Alts & idle stock"], ["upgrades", "Upgrades"]] },
    { label: "My Auctions", icon: "gavel", tabs: [["myauctions"]] },
    { label: "Track Record", icon: "target", tabs: [["tracker", "Flips"], ["crafttracker", "Crafts"], ["detracker", "Disenchants"]] },
    { label: "Characters", icon: "users", tabs: [["characters"]] }]],
  ["Assistant", [
    { label: "AI Advisor", icon: "bot", tabs: [["advisor", "Advisor"], ["guides", "Gold guides"]] }]],
  ["System", [
    { label: "Settings", icon: "gear", tabs: [["settings", "Data"], ["datahealth", "Data health"], ["settingssync", "Sync & sharing"], ["settingskeys", "Keys, AI & alerts"], ["settingscosts", "Costs & rates"], ["settingsmaint", "Maintenance"]] }]],
];
// Addresses of pages that were merged into another one: they open that page (and the address bar follows).
const ROUTE_ALIAS = { overview: "desk", opportunities: "desk" };
const HOME_ROUTE = "desk";
const navEntries = () => NAV.flatMap(([, items]) => items);
// The sidebar entry a route lives under: { entry, tab: [route, label] | null }, or null for an unknown route.
function navEntryOf(name) {
  name = ROUTE_ALIAS[name] || name;
  for (const entry of navEntries()) {
    const tab = entry.tabs.find((t) => t[0] === name);
    if (tab) return { entry, tab };
    if ((entry.also || []).includes(name)) return { entry, tab: null };
  }
  return null;
}
// "#/cross/x" -> { name: "cross", arg: "x", hash: "cross/x" }; an empty, unknown or merged address resolves to
// the page that answers it (hash = the address to show).
function resolveRoute(hash) {
  const raw = String(hash || "").replace(/^#\/?/, "");
  const [first, ...rest] = raw.split("/");
  let name = ROUTE_ALIAS[first] || first || HOME_ROUTE;
  if (!routes[name]) name = HOME_ROUTE;
  const arg = name === first ? rest.join("/") : "";
  return { name, arg, hash: name + (arg ? "/" + arg : ""), moved: name !== first };
}
function paintNav() {
  const list = $("#nav-list");
  if (!list) return;
  list.replaceChildren(...NAV.flatMap(([sec, items]) => [h("div", { class: "nav-sec" }, sec),
    ...items.map((e) => h("a", { class: "nav-link", href: "#/" + e.tabs[0][0], title: e.label, "data-entry": e.tabs[0][0] }, icon(e.icon), h("span", { class: "nav-label" }, e.label)))]));
  const col = $("#nav-collapse");
  if (col) {
    const apply = (on) => {
      const shell = $("#shell");
      if (shell) shell.classList.toggle("nav-collapsed", on);
      col.setAttribute("aria-pressed", on ? "true" : "false");
      col.title = on ? "Show the sidebar's labels" : "Collapse the sidebar to icons";
      col.replaceChildren(icon("collapse"), h("span", { class: "nav-label" }, "Collapse"));
    };
    col.onclick = () => { const on = !store.get("nav.collapsed", false); store.set("nav.collapsed", on); apply(on); };
    apply(!!store.get("nav.collapsed", false));
  }
  const a = $("#top-alerts"), s = $("#top-settings"), f = document.querySelector(".topbar .finder");
  if (a && !a.firstChild) a.append(icon("bell"));
  if (s && !s.firstChild) s.append(icon("gear"));
  if (f && !f.querySelector(".ico")) f.prepend(icon("search"));
  Cart.changed();                // the cart's count on its link
}
// The active sidebar entry and the page's tabs for a route (always visible: R2).
function paintNavState(name) {
  const at = navEntryOf(name);
  const key = at ? at.entry.tabs[0][0] : null;
  document.querySelectorAll("#nav-list a").forEach((a) => {
    const on = a.dataset.entry === key;
    a.classList.toggle("active", on);
    if (on) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  });
  for (const [id, r] of [["#top-alerts", "alerts"], ["#top-settings", "settings"]]) { const el = $(id); if (el) el.classList.toggle("active", name === r); }
  const tabs = $("#page-tabs");
  if (!tabs) return;
  const list = at && at.tab && at.entry.tabs.length > 1 ? at.entry.tabs : [];
  if (tabs.dataset.entry !== (list.length ? key : "")) {
    tabs.dataset.entry = list.length ? key : "";
    tabs.setAttribute("aria-label", list.length ? at.entry.label + " sections" : "Sections of this page");
    tabs.replaceChildren(...list.map(([r, l]) => h("a", { class: "tab", href: "#/" + r, "data-route": r }, l)));
  }
  for (const t of tabs.children) { if (t.dataset.route === name) t.setAttribute("aria-current", "page"); else t.removeAttribute("aria-current"); }
}
// What a page is called in the header: its sidebar entry (the tab says which part); an item keeps its own title.
function pageTitleOf(name) {
  const at = navEntryOf(name);
  return at && at.tab ? at.entry.label : routes[name].title;
}

// ── desk strip: your gold at a glance, on every page (R2). Each figure comes from an endpoint a page
// already uses; one that has nothing recorded says "no data", never 0. ────────────────────────────────
// Pure: the strip's figures from the answers (any of them may be null = that request failed).
function deskFigures({ worth, portfolio, auctions, cart, ledger }) {
  const acct = worth && worth.account;
  const liquid = acct && acct.gold_known ? acct.gold : null;
  const out = [];
  out.push({ key: "total", label: "Net worth", href: "#/characters", accent: true,
    value: acct && acct.gold_known ? acct.net_worth : null,
    tip: acct ? `Gold on ${acct.gold_known} character(s) plus their stock at the AH sell price (an estimate, before the AH cut)` + (acct.unpriced_types ? `; ${acct.unpriced_types} item type(s) have no price and aren't counted` : "") : "",
    why: "No character gold recorded yet: log in with the addon and import its file" });
  out.push({ key: "liquid", label: "Liquid gold", href: "#/ledger", value: liquid,
    tip: "Gold your characters carry, from the addon's latest snapshot of each", why: "No character gold recorded yet" });
  const open = portfolio ? (portfolio.positions || []).filter((p) => p.status === "open") : null;
  const priced = open ? open.filter((p) => p.current_value !== null && p.current_value !== undefined) : [];
  out.push({ key: "portfolio", label: "Portfolio value", href: "#/portfolio",
    value: open && open.length && priced.length ? priced.reduce((a, p) => a + p.current_value, 0) : null,
    note: open && priced.length && priced.length < open.length ? `${open.length - priced.length} unpriced` : "",
    tip: "Open positions at live prices; a position without a live price is left out, not counted as 0",
    why: !open ? "Couldn't load your positions" : !open.length ? "No open positions" : "None of your open positions has a live price right now" });
  const listed = auctions ? (auctions.auctions || []).length : 0;
  out.push({ key: "auctions", label: "In auctions", href: "#/myauctions",
    value: auctions && (listed || auctions.oldest_seen) ? auctions.listed_value : null,
    note: auctions && auctions.active ? `${auctions.active} active` : "",
    tip: "What your active auctions are listed for (from the addon)", why: "No auctions recorded: open the auction house with the addon so it can list yours" });
  const lines = cart || null;
  const left = (c) => Math.max(0, (+c.q || 0) - (+c.bought || 0));
  out.push({ key: "cart", label: "In cart", href: "#/cart",
    value: lines && lines.length ? lines.reduce((a, c) => a + left(c) * (+c.max || 0), 0) : null,
    note: lines && lines.length ? `${lines.length} line${lines.length === 1 ? "" : "s"}` : "",
    tip: "The most the cart can still spend: each line's remaining quantity at its price limit", why: "Your cart is empty", empty: "empty" });
  // realised net over 24 h / 7 d / 30 d (the Desk's old KPI row): ACTUAL figures from your recorded transactions; a
  // period without a transaction is "no data", never 0
  for (const [key, period, label, words] of [["today", "day", "Realised 24 h", "the last 24 hours"], ["week", "week", "Realised 7 d", "the last 7 days"], ["month", "month", "Realised 30 d", "the last 30 days"]]) {
    const p = ledger && ledger[period];
    out.push({ key, label, href: "#/ledger", pnl: true, actual: true,
      value: p && p.transactions ? p.net : null,
      tip: `Actual: money in minus money out in ${words}, from your recorded transactions (duplicates and transfers between your characters excluded)` + (p && p.transactions ? `: ${moneyText(p.income || 0)} in, ${moneyText(p.expense || 0)} out` : ""),
      why: `No transactions recorded in ${words}` });
  }
  return out;
}
let stripSeq = 0;
async function paintDeskStrip() {
  const el = $("#desk-strip");
  if (!el) return;
  const my = ++stripSeq;
  const get = (p) => api(p, { page: false }).catch(() => null);
  const m = state.market ? "?" + mq() : "";
  const [worth, portfolio, auctions, ledger] = await Promise.all([get("/api/characters/worth" + m), get("/api/portfolio"), get("/api/my-auctions"), get("/api/ledger?days=30")]);
  if (my !== stripSeq) return;
  const draw = () => {
    const figs = deskFigures({ worth, portfolio, auctions, ledger, cart: Cart.loaded ? Cart.items : null });
    el.replaceChildren(...figs.map((f) => h("a", { class: "strip-cell" + (f.accent ? " key" : ""), href: f.href, title: f.value === null ? f.why : f.tip, "data-fig": f.key },
      h("span", { class: "strip-label" }, f.label, f.actual ? actTag() : null),
      h("span", { class: "strip-value" }, f.value === null ? noData(f.why, f.empty || "no data") : f.pnl ? pnl(f.value, { short: true }) : money(f.value, { short: true }),
        f.note ? h("span", { class: "sub ml-6" }, f.note) : null))));
  };
  draw.el = el;
  Cart._subs.forEach((fn) => { if (fn.strip) Cart._subs.delete(fn); });
  draw.strip = true; Cart.subscribe(draw);
  draw();
}

function applyStreamer() { document.body.classList.toggle("streamer", !!store.get("streamer", false)); }
// ── item finder (top bar): type a name, Enter or click jumps to its page; "/" focuses it ──
function setupFinder() {
  const input = $("#finder"), list = $("#finder-list");
  if (!input) return;
  let items = [], on = -1, seq = 0, timer = null, itemsFor = null, noMatch = "";
  const paint = () => {
    list.replaceChildren(...items.map((it, i) => h("a", { href: "#/item/" + it.item_id, class: i === on ? "on" : "",
      onmousedown: (e) => { e.preventDefault(); go(it); } }, qname(it.name, it.quality, String(it.item_id)),
      it.priced ? null : h("span", { class: "sub" }, " no prices at this house"))),
      ...(noMatch && !items.length ? [h("div", { class: "sub finder-none", role: "status" }, noMatch)] : []));
    list.hidden = !items.length && !noMatch;
  };
  const go = (it) => { location.hash = "#/item/" + it.item_id; input.value = ""; items = []; noMatch = ""; itemsFor = null; paint(); input.blur(); };
  // the search itself: the typing debounce and Enter share it (Enter before the results arrived did nothing,
  // and a search with no result said nothing, TAB-APPA-015)
  const search = async (q) => {
    const my = ++seq;
    if (q.length < 2 && !/^\d+$/.test(q)) { items = []; noMatch = ""; itemsFor = null; paint(); return null; }
    try {
      const r = await apiFetch("/api/item-names?" + mq("&q=" + encodeURIComponent(q)));
      if (my !== seq) return null;
      items = r; on = r.length ? 0 : -1; itemsFor = q; noMatch = r.length ? "" : `No items match “${q}”.`; paint();
      return r;
    } catch { return null; /* offline */ }
  };
  input.addEventListener("input", () => {
    clearTimeout(timer);
    noMatch = "";
    timer = setTimeout(() => search(input.value.trim()), 120);
  });
  input.addEventListener("keydown", async (e) => {
    if (e.key === "ArrowDown") { on = Math.min(items.length - 1, on + 1); paint(); e.preventDefault(); }
    else if (e.key === "ArrowUp") { on = Math.max(0, on - 1); paint(); e.preventDefault(); }
    else if (e.key === "Enter") {
      const q = input.value.trim();
      if (items[on] && itemsFor === q) { go(items[on]); return; }
      clearTimeout(timer);
      if (/^\d+$/.test(q)) { go({ item_id: +q }); return; }       // an item id opens directly (as the item picker)
      const r = await search(q);
      if (r && r.length && input.value.trim() === q) go(r[0]);
    }
    else if (e.key === "Escape") { items = []; noMatch = ""; paint(); input.blur(); }
  });
  input.addEventListener("blur", () => setTimeout(() => { list.hidden = true; }, 150));
  document.addEventListener("keydown", (e) => {
    if (e.key === "/" && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName)) { e.preventDefault(); input.focus(); }
  });
}

// small screens: the Menu button folds the page list; picking a page folds it again
function setupNavToggle() {
  const nav = $("#nav"), btn = $("#nav-toggle");
  if (!nav || !btn) return;
  const set = (open) => { nav.classList.toggle("open", open); btn.setAttribute("aria-expanded", open ? "true" : "false"); btn.textContent = open ? "Close menu" : "Menu"; };
  btn.addEventListener("click", () => set(!nav.classList.contains("open")));
  window.addEventListener("hashchange", () => set(false));
}

async function boot() {
  ItemTip.init();
  InfoTip.init();
  TableNames.init();
  setupSkipLink();
  paintNav();
  setupFinder();
  setupNavToggle();
  applyStreamer();
  // GB-121: the shell is up at once; the page says what it waits for instead of staying blank
  view().replaceChildren(h("p", { class: "muted" }, "Loading Gold Intel…"));
  const slow = setTimeout(() => view().replaceChildren(h("p", { class: "muted" },
    "Still loading: the database is busy (an import, a backup or Compact). The page appears as soon as it answers.")), 4000);
  try {
    state.status = await api("/api/status?full=0");
    clearTimeout(slow);
  } catch (e) {
    clearTimeout(slow);
    if (e.code === "login") { view().replaceChildren(localSignIn()); return; }
    if (/unauthori[sz]ed/i.test(e.message)) { view().replaceChildren(tokenPrompt()); return; }
    view().replaceChildren(errorBox(e)); return;
  }
  paintChrome();
  window.addEventListener("hashchange", render);
  render();
  startLiveUpdates();
}

// Market picker, freshness and sidebar counts; re-run whenever status changes.
function paintChrome() {
  $("#sample-banner").hidden = !state.status.sample_data;
  const sel = $("#market-select");
  const markets = state.status.markets || [];
  if (!state.market || !markets.some((m) => m.market_id === state.market)) state.market = state.status.default_market || (markets[0] && markets[0].market_id) || "";
  sel.replaceChildren(...(markets.length ? markets.map((m) => h("option", { value: m.market_id, selected: m.market_id === state.market },
    marketLabel(m.market_id) + (m.provisional ? " (provisional)" : ""))) : [h("option", { value: "" }, "no markets yet")]));
  sel.onchange = () => { state.market = sel.value; store.set("market", state.market); paintFreshness(); paintDeskStrip(); render(); };
  paintFreshness();
  paintDeskStrip();
  $("#nav-foot").replaceChildren(
    h("div", {}, `${state.status.counts.observations.toLocaleString()} observations`),
    h("div", {}, `${state.status.counts.recipes} recipes · ${state.status.counts.characters} characters`),
    ...(state.status.attribution && state.status.attribution.everloot ? [h("div", {}, "Game facts: Everloot (CC BY-SA 4.0)")] : []),
    h("div", {}, "Not affiliated with Blizzard."));
}

function paintFreshness() {
  // The selected market's newest complete scan (TAB-APPA-001): another house's scan, or a few imported rows,
  // must not make a days-old house read as fresh. A house with only partial data shows that, marked partial.
  const mine = (state.status.sources || []).filter((s) => !state.market || s.market_id === state.market);
  const full = Math.max(0, ...mine.map((s) => s.full_at || 0));
  const last = full || Math.max(0, ...mine.map((s) => s.at || 0));
  const aw = state.status.autowatch;
  const live = aw && aw.state !== "error"
    ? h("span", { class: "pill ok live", title: aw.path ? "Watching " + aw.path : "Waiting for the WoW folder" }, "● Live")
    : aw && aw.state === "error" ? h("button", { class: "pill bad", style: { cursor: "pointer" }, title: "Click for details: " + aw.error, onclick: async () => {
        if (!await confirmBox(`Gold Intel couldn't import your addon data:\n\n${aw.error}\n\nFile: ${aw.path || "?"}\n\nTry the import again now?`, "Try again", { title: "Import error" })) return;
        try {
          const r = await post("/api/autowatch/retry", {});
          const st = r.autowatch || {};
          toast(r.imported ? "Imported." : st.state === "error" ? "Still failing: " + st.error : st.state === "busy" ? "The database is busy; it retries by itself in a few seconds." : "Nothing new to import.");
          refreshAll();
        } catch (e) { toast(e.message); }
      } }, "Import error") : null;
  // the age links to Data health (per-house gaps, stale houses and what they do to recommendations)
  const credit = umbralCredit();
  decorateUmbral(document.body);                      // names painted before the status arrived
  $("#freshness").replaceChildren(...(credit ? [credit, " "] : []), ...(live ? [live, " "] : []), h("a", { class: "fresh-link", href: "#/datahealth", title: "Data health: scan gaps, stale houses and how they affect recommendations" },
    full || !last ? "Latest scan: " : "Latest data (partial): ", fresh(last || null, 2)));
}

// ── live updates ─────────────────────────────────────────────────────────────
// Game data (your addon imports) refreshes immediately. Market data (scans, Blizzard sync, the
// auctionhouse.fyi backfill) arrives in bursts, so it never refreshes mid-burst and at most once a minute.
let seen = null;            // last versions rendered: {game, market}

function toast(text, action) {
  let t = $("#toast");
  if (!t) { t = h("div", { id: "toast", role: "status" }); document.body.append(t); }
  const kids = [h("span", {}, text)];
  if (action) kids.push(h("button", { class: "primary", onclick: () => { t.classList.remove("show"); action.fn(); } }, action.label));
  t.replaceChildren(...kids);
  t.classList.add("show");
  clearTimeout(t._timer);
  if (!action) t._timer = setTimeout(() => t.classList.remove("show"), 4000);
}
// A control whose change is saved on the server (GB-037 / APP-010). On success `ok(answer)` runs (show
// the server's state); on failure a toast says it was NOT saved and the control is put back to what the
// server has (`reload()` -> `set(value)`), or to `prev` when the server can't be reached either.
// Returns the server's answer, or undefined when the save failed.
async function saveControl(fn, { ok, set, prev, reload, what } = {}) {
  let r;
  try { r = await fn(); } catch (e) {
    toast(`Not saved${what ? " (" + what + ")" : ""}: ${e.message}`);
    if (set) { let v = prev; if (reload) { try { v = await reload(); } catch { /* server unreachable: previous value */ } } set(v); }
    return undefined;
  }
  if (ok) { try { await ok(r); } catch (e) { toast("Saved, but the page couldn't show it: " + e.message); } }
  return r;
}
// A card's poll while a job runs (GB-115 / APP-015): it stops when the card has left the page, backs off
// after each failed request (x2, up to 60 s) and gives up after POLL_MAX_FAILS in a row, saying so on the
// card. `more(d)` says whether to keep polling after an answer. POLL_SCALE shortens the waits in tests.
const POLL_MAX_FAILS = 5;
let POLL_SCALE = 1;
function pollWhile(el, fetchFn, onData, more, baseMs, _fails = 0, _ms = baseMs) {
  setTimeout(async () => {
    if (!el.isConnected) return;
    let d = null;
    try { d = await fetchFn(); } catch { d = null; }
    if (!el.isConnected) return;
    if (d) { onData(d); if (more(d)) pollWhile(el, fetchFn, onData, more, baseMs); return; }
    if (_fails + 1 >= POLL_MAX_FAILS) {
      el.append(h("div", { class: "flag sev-warn poll-stopped" }, "Lost contact with Gold Intel: this card stopped updating. Reload the page to check again."));
      return;
    }
    pollWhile(el, fetchFn, onData, more, baseMs, _fails + 1, Math.min(_ms * 2, 60000));
  }, _ms * POLL_SCALE);
}
function userIsEditing() {
  const a = document.activeElement;
  return a && (a.tagName === "TEXTAREA" || (a.tagName === "INPUT" && a.type !== "checkbox") || a.tagName === "SELECT");
}
async function refreshAll(message) {
  const y = window.scrollY;
  seenAt = Date.now();
  clientCacheClear();
  try { state.status = await api("/api/status?full=0"); state.chars = null; paintChrome(); } catch { /* keep old */ }
  await render({ quiet: true });            // keeps the current page on screen until the new one is ready
  window.scrollTo(0, y);
  if (message) toast(message);
}
function paintBackfill(bf) {
  let el = $("#backfill-pill");
  const running = bf && bf.state && /running|paused/.test(bf.state);
  if (!running) { if (el) el.remove(); return; }
  if (!el) { el = h("span", { id: "backfill-pill", class: "pill warn" }); $("#freshness").before(el); }
  el.textContent = `Extra price history: batch ${bf.done || 0}/${bf.total || 0}`;
  el.title = "Topping up 7-day history from auctionhouse.fyi, 300 items per batch (busiest items you've seen in the last 3 days first), "
    + "about one item a second to stay under their rate limit. Another batch follows each hour until every item is covered, and each item is refreshed every 6 hours. "
    + "Your main history (every item, 30 days) comes from the shared data repo and isn't limited by this.";
}
// A background job (auto-import, in-game data file, data repo, sync…) that keeps failing, is overdue
// or has stopped: say so, instead of only showing an old "latest import" time (GI-012).
const WORKER_NAME = { autowatch: "Automatic addon import", addondata: "In-game data file", hub: "Shared data repo",
  sync: "Blizzard sync", alerts: "Deal alerts", maintenance: "Database maintenance", warmer: "Page pre-builder",
  everloot: "Everloot sync", guides: "Guide feeds", questdb: "Quest data", backfill: "Price history backfill", appupdate: "Update check" };
function paintWorkerBanner(down) {
  let el = $("#worker-banner");
  // a single failure retries by itself within seconds: warn only when it persists, is overdue or stopped
  const bad = (down || []).filter((w) => w.state !== "failing" || (w.failures || 0) >= 3);
  if (!bad.length) { if (el) el.remove(); return; }
  if (!el) {
    el = h("div", { id: "worker-banner", role: "alert" });
    const anchor = $("#sample-banner");
    if (anchor) anchor.after(el); else document.body.prepend(el);
  }
  const say = { failing: "keeps failing", stalled: "is overdue (may be stuck)", dead: "has stopped" };
  el.textContent = bad.map((w) => `${WORKER_NAME[w.name] || w.name} ${say[w.state] || w.state}` +
    (w.last_ok_at ? ` (last worked ${age(w.last_ok_at)})` : "") + (w.last_error ? `: ${w.last_error}` : "")).join(" · ") +
    (bad.some((w) => w.state === "dead") ? " — restart Gold Intel to start it again." : " — it keeps retrying by itself.");
}
// New data never re-renders the page by itself (that felt like a forced reload). A "New data" button
// appears in the top bar instead; it refreshes the page in place, keeping your scroll position.
function paintUpdatePill(kind) {
  let el = $("#update-pill");
  if (!kind) { if (el) el.remove(); return; }
  if (!el) {
    el = h("button", { id: "update-pill", class: "pill-button", onclick: async () => {
      el.disabled = true; el.textContent = "Refreshing…";
      seen = pendingVersion || seen;
      await refreshAll();
      paintUpdatePill(null);
    } });
    $("#freshness").before(el);
  }
  el.disabled = false;
  el.textContent = kind === "game" ? "● Your new game data — refresh" : "● New prices — refresh";
  el.title = "Click to update this page with the latest data";
}
// ── App update progress: the wheel in the header (every page) and the steps on Settings ─────────
// What the updater is doing comes with every /api/version poll (app_update_state, core/goldintel/update/
// progress.py), for a click and for the automatic checks and installs. While an update is active the poll
// runs every UPD_FAST_MS instead of POLL_SLOW_MS. During an install the app restarts: while it doesn't
// answer the header keeps saying "Restarting…" (never "failed"), and the page reloads once the new app
// answers (its `boot` changed). That poll is the page's only way to notice the app is back, so unlike the
// cards' polls (GB-115) it never stops: failures back off (x2) to 8 s during a restart, 60 s otherwise.
const POLL_SLOW_MS = 5000, UPD_FAST_MS = 1500, UPD_DONE_SHOW_MS = 60_000, UPD_LONG_RESTART_MS = 180_000;
const UPD_ACTIVE = ["checking", "backing_up", "downloading", "installing", "restarting"];
const UPD_STEP_LABEL = { checking: "Preparing", backing_up: "Backing up your database", downloading: "Downloading",
  installing: "Installing", restarting: "Restarting", done: "Done" };
let updState = null;            // the last state the server reported
let updUnreachable = 0;         // since when the app hasn't answered during an install (ms); 0 = it answers
let versionTimer = null, versionFails = 0;
const updActive = (st) => !!st && UPD_ACTIVE.includes(st.phase);
const updInstalling = (st) => !!st && st.kind === "install" && UPD_ACTIVE.includes(st.phase);
const shortText = (s, n = 70) => { s = String(s || "").replace(/\s+/g, " ").trim(); return s.length > n ? s.slice(0, n - 1) + "…" : s; };
function reducedMotion() {
  try { return !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches); } catch { return false; }
}
// what the header says: { cls: busy|ok|bad|warn, text, click? } or null (nothing to show)
function updHeader(st) {
  if (updUnreachable) {
    const long = Date.now() - updUnreachable > UPD_LONG_RESTART_MS;
    return { cls: "busy", text: long ? "Restarting… (still waiting for Gold Intel to come back)" : "Restarting…",
      title: "Gold Intel is restarting with the new version; this page reloads by itself when it's back." };
  }
  if (!st) return null;
  const pct = typeof st.percent === "number" ? ` ${st.percent}%` : "";
  switch (st.phase) {
    case "checking": return { cls: "busy", text: st.kind === "install" ? "Preparing update…" : "Checking for updates…" };
    case "backing_up": return { cls: "busy", text: "Backing up before updating…" };
    case "downloading": return { cls: "busy", text: `Downloading update${pct}…` };
    case "installing": return { cls: "busy", text: "Installing…", title: st.step || "" };
    case "restarting": return { cls: "busy", text: "Restarting…" };
    case "done":
      if (st.kind !== "install" || !(st.server_now - st.updated_at < UPD_DONE_SHOW_MS)) return null;
      return { cls: "ok", text: `Updated to ${st.version || st.to || "the new version"}` };
    case "failed":
      // a background check that couldn't reach GitHub only shows on Settings (it retries by itself)
      if (st.seen || (st.kind !== "install" && st.trigger !== "manual")) return null;
      return { cls: "bad", text: `Update failed: ${shortText(st.error, 48)}`, click: () => updDetails(st), title: "Details and retry" };
    case "stalled":
      return { cls: "warn", text: `Update stalled: no progress for ${Math.max(1, Math.round((st.stalled_for_s || 0) / 60))} min`, click: () => updDetails(st), title: "Details" };
    default: return null;
  }
}
function paintUpdateHeader(st) {
  const v = updHeader(st);
  let el = $("#upd-status");
  if (!el) {
    if (!v) return;
    // a live region that stays in place: screen readers announce each new step (politely)
    el = h("span", { id: "upd-status", class: "upd-status", role: "status", "aria-live": "polite" });
    const anchor = $("#freshness");
    if (anchor) anchor.before(el); else document.body.append(el);
  }
  const still = reducedMotion();
  const key = v ? `${v.cls}|${v.text}|${still}` : "";
  if (el.dataset.key === key) return;            // unchanged: don't re-announce it
  el.dataset.key = key;
  if (!v) { el.replaceChildren(); el.hidden = true; el.className = "upd-status"; return; }
  el.hidden = false;
  el.className = `upd-status pill ${v.cls}`;
  el.title = v.title || "";
  const icon = v.cls === "busy" ? h("span", { class: "upd-wheel" + (still ? " static" : ""), "aria-hidden": "true" })
    : h("span", { class: "upd-icon", "aria-hidden": "true" }, v.cls === "ok" ? "✓" : "!");
  const label = h("span", { class: "upd-text" }, v.text);
  el.replaceChildren(v.click ? h("button", { type: "button", class: "upd-button", onclick: v.click }, icon, label) : [icon, label]);
}
// failed or stalled: what happened, and Retry / Dismiss
async function updDetails(st) {
  const failed = st.phase === "failed";
  const where = UPD_STEP_LABEL[failed ? st.failed_phase : st.stalled_phase] || "";
  const text = failed
    ? `The update stopped${where ? ` while ${where.toLowerCase()}` : ""}: ${st.error || "see the server log"}.` + (st.kind === "install" && !/current version|version you had/.test(st.error || "") ? " Gold Intel is still on the version you had." : "")
    : `The update has made no progress for ${Math.round((st.stalled_for_s || 0) / 60)} minutes (step: ${where.toLowerCase() || st.stalled_phase}). It may be stuck: if this doesn't change, restart Gold Intel; your data is safe either way.`;
  const v = await modal(failed ? "Update failed" : "Update stalled", [h("p", { class: "modal-text" }, text),
    h("p", { class: "sub" }, `${st.trigger === "automatic" ? "Started automatically" : "Started by you"} ${age(st.started_at)} · last progress ${age(st.updated_at)}`)],
  failed ? [{ label: "Close", value: null }, { label: "Dismiss", value: "dismiss" }, { label: "Retry", value: "retry", primary: true }]
    : [{ label: "Close", value: null, primary: true }]);
  if (v === "dismiss") {
    try { await post("/api/app-update/seen", { state: true }); } catch { /* the next poll shows it again */ }
    paintUpdateState({ ...st, seen: true });
  } else if (v === "retry") await retryUpdate(st);
}
async function retryUpdate(st) {
  if (st.kind === "install") {
    let u;
    try { u = await apiFetch("/api/app-update"); } catch (e) { toast(e.message); return; }
    if (u.newer) { await installAppUpdate(u.latest, u); return; }
  }
  kickUpdatePoll();
  try { await post("/api/app-update/check", {}); } catch (e) { toast("Couldn't check for updates: " + e.message); }
  kickUpdatePoll();
}
// the Settings card's step list (every .upd-phases on the page follows the header's poll)
function updPhaseItems(st) {
  if (!st || st.phase === "idle") return [h("div", { class: "sub" }, "No update running.")];
  const who = `${st.trigger === "automatic" ? "Automatic" : "Started by you"} · ${age(st.started_at)} · last progress ${age(st.updated_at)}`;
  if (st.kind !== "install") {
    const res = st.phase === "checking" ? "Checking for updates…" : st.phase === "up_to_date" ? "Up to date."
      : st.phase === "available" ? `Update available${st.version ? ": " + st.version : ""}.` : st.phase === "stalled" ? "The check is taking very long (stalled)."
      : st.phase === "failed" ? `The check failed: ${st.error || "?"}` : "";
    return [h("div", { class: "sub" }, `Last check: ${res} (${who})`)];
  }
  const steps = st.mode === "windows" ? ["downloading", "installing", "restarting", "done"] : ["checking", "backing_up", "downloading", "installing", "restarting", "done"];
  const at = st.phase === "failed" ? st.failed_phase : st.phase === "stalled" ? st.stalled_phase : st.phase;
  const cur = steps.indexOf(at);
  const items = steps.map((p, i) => {
    const cls = st.phase === "done" || (cur >= 0 && i < cur) ? "done"
      : i !== cur ? "todo" : st.phase === "failed" ? "failed" : st.phase === "stalled" ? "stalled" : "current";
    const mark = { done: "✓", current: "●", todo: "○", failed: "✗", stalled: "!" }[cls];
    let extra = "";
    if (cls === "current" && p === "downloading" && typeof st.percent === "number") extra = ` ${st.percent}%`;
    if ((cls === "current" || cls === "stalled") && st.step) extra += ` (${st.step})`;
    if (cls === "failed") extra = `: ${st.error || "stopped"}`;
    if (cls === "stalled") extra += ` — no progress for ${Math.round((st.stalled_for_s || 0) / 60)} min`;
    if (p === "done" && st.phase === "done") extra = ` — updated to ${st.version || st.to || "the new version"}`;
    return h("li", { class: "upd-step " + cls, "aria-current": cls === "current" ? "step" : null }, h("span", { class: "upd-mark", "aria-hidden": "true" }, mark), " ", UPD_STEP_LABEL[p], extra);
  });
  return [h("div", { class: "sub" }, (st.version ? `Update to ${st.version} · ` : "") + who), h("ol", { class: "upd-steps", "aria-label": "Update steps" }, items)];
}
function paintUpdatePhases() {
  for (const el of document.querySelectorAll(".upd-phases")) el.replaceChildren(...updPhaseItems(updState));
}
function paintUpdateState(st) {
  const prev = updState;
  updState = st || null;
  paintUpdateHeader(updState);
  paintUpdatePhases();
  if (updActive(prev) && !updActive(updState)) paintAppUpdate(false);     // the "Update available" button follows
}
function nextVersionDelay() {
  if (versionFails) return Math.min((updUnreachable ? UPD_FAST_MS : POLL_SLOW_MS) * 2 ** versionFails, updUnreachable ? 8000 : 60000);
  return updActive(updState) ? UPD_FAST_MS : POLL_SLOW_MS;
}
function scheduleVersionPoll(ms = nextVersionDelay()) {
  clearTimeout(versionTimer);
  versionTimer = setTimeout(async () => { try { await pollVersion(); } finally { scheduleVersionPoll(); } }, ms * POLL_SCALE);
}
function kickUpdatePoll() { scheduleVersionPoll(50); }
function versionFailed() {
  versionFails++;
  // an install restarts the app (or the Windows installer replaces it): expected, so say "Restarting…"
  if (updInstalling(updState) && !updUnreachable) updUnreachable = Date.now();
  if (updUnreachable) paintUpdateHeader(updState);
}

let pendingVersion = null;
let pollCount = 0;
let bootSeen = null;
async function pollVersion() {
  if (document.visibilityState !== "visible") return;
  let v;
  try { v = await api("/api/version"); } catch { versionFailed(); return; /* server restarting */ }
  versionFails = 0;
  paintBackfill(v.backfill);
  paintWorkerBanner(v.workers_down);
  // the app restarted (an update installed itself): load the new page code
  if (v.boot && bootSeen && v.boot !== bootSeen) { location.reload(); return; }
  bootSeen = v.boot || bootSeen;
  updUnreachable = 0;
  paintUpdateState(v.app_update_state);
  if (seen === null) { seen = { game: v.game, market: v.market }; paintDealBadge(); paintAppUpdate(); return; }
  if (++pollCount % 12 === 0) paintDealBadge();          // about once a minute
  if (pollCount % 120 === 1) paintAppUpdate();           // about every 10 minutes (server checks GitHub hourly, and again when the app opens)
  const gameChanged = v.game !== seen.game, marketChanged = v.market !== seen.market;
  if (!gameChanged && !marketChanged) return;
  pendingVersion = { game: v.game, market: v.market };
  const cur = $("#update-pill");
  if (gameChanged || !cur) paintUpdatePill(gameChanged ? "game" : "market");
}
function startLiveUpdates() {
  scheduleVersionPoll(0);                 // then every 5 s, or every 1.5 s while an update runs
  document.addEventListener("visibilitychange", pollVersion);
}

// Local sign-in (GB-042): this browser has no session yet. The apps open a one-time sign-in link for you.
function localSignIn() {
  $("#page-title").textContent = "Sign in";
  return h("div", { class: "card mw-620" }, h("h3", {}, "Open Gold Intel from its app to sign in"),
    h("p", {}, "The dashboard only answers browsers that were signed in by Gold Intel itself, so other programs and other users of this computer can't control it."),
    h("ul", {},
      h("li", {}, "Mac: open the Gold Intel app (after updating, run macos/install.command once more)."),
      h("li", {}, "Windows: open Gold Intel from the Start menu."),
      h("li", {}, "Anywhere: run ", h("code", {}, "python -m goldintel.cli open-dashboard"), " (add ", h("code", {}, "--print"), " to get the link).")),
    h("p", { class: "note" }, "The link works once, for 2 minutes; after that this browser stays signed in for 30 days."));
}

function tokenPrompt() {
  $("#page-title").textContent = "Sign in";
  const tok = h("input", { type: "password", placeholder: "GOLDINTEL_API_TOKEN", autocomplete: "current-password", class: "w-320" });
  return h("div", { class: "card mw-520" }, h("h3", {}, "This server requires an access token"),
    h("p", { class: "note" }, "Enter the GOLDINTEL_API_TOKEN you set on your host. It is stored only in this browser."),
    h("form", { class: "inline", onsubmit: (e) => { e.preventDefault(); store.set("token", tok.value.trim()); location.reload(); } },
      tok, h("button", { class: "primary" }, "Sign in")));
}

let renderSeq = 0, lastRendered = null;
async function render(opts = {}) {
  const at = resolveRoute(location.hash);
  const name = at.name, hash = at.hash;
  // a merged or unknown address shows the page that answers it (#/overview and #/opportunities -> #/desk)
  if (at.moved && location.hash && location.hash !== "#/" + hash) { try { history.replaceState(null, "", "#/" + hash); } catch { /* not available: the old address stays */ } }
  const r = routes[name];
  const seq = ++renderSeq;
  pageAbort.abort();                       // the previous page's reads are no longer wanted
  pageAbort = new AbortController();
  paintNavState(name);
  const title = pageTitleOf(name);
  $("#page-title").textContent = title;
  try { document.title = title + " — Gold Intel"; } catch { /* no document title (tests) */ }
  // show a spinner only if the page takes a moment; quiet refreshes keep the old page visible
  const spin = opts && opts.quiet ? null : setTimeout(() => { if (seq === renderSeq) view().replaceChildren(loading()); }, 150);
  try {
    const node = await r.fn(decodeURIComponent(at.arg));
    if (seq === renderSeq && node) {
      view().replaceChildren(node);
      // (the first page after loading the dashboard is not a navigation: Tab then starts at "Skip to content")
      const navigated = !(opts && opts.quiet) && lastRendered !== hash && lastRendered !== null && lastRendered !== undefined;
      lastRendered = hash;
      // a page change moves keyboard focus to the new page's title, unless you're typing somewhere
      // (a tab of the page keeps the focus: the next tab is one arrow or Tab away)
      // (also when the address changed with focus nowhere, or on an element of the old page that is gone)
      const a = document.activeElement;
      const lost = !a || a === document.body || !document.body.contains(a) || !!a.closest("nav, .topbar");
      if (navigated && lost && !userIsEditing()) $("#page-title").focus({ preventScroll: true });
    }
  } catch (e) {
    if (seq === renderSeq && e.name !== "AbortError") view().replaceChildren(errorBox(e));
  } finally {
    clearTimeout(spin);
  }
}

function noMarket() {
  return emptyPanel("No auction data yet. Import an addon export or a scan in Settings, or run a Blizzard sync from the command line.");
}

// ── 1. Trading Desk (R3): the default screen. It holds everything the Overview and the Opportunities pages
// showed (#/overview and #/opportunities open it): key metrics, the opportunities board with its filters,
// track record and notes, the market briefing, price moves, deals, alerts, recent trades and your plan. ──
// The server answers the Desk within its time budget even while it catches up on new data (0.26.0): either
// {status: "building"} (no finished Desk yet) or the last finished Desk marked overview_stale. Both refresh by
// themselves, quietly, while this page is still the one shown.
function deskRetryLater(seconds) {
  const seq = renderSeq;
  setTimeout(() => { if (seq === renderSeq && resolveRoute(location.hash).name === "desk") render({ quiet: true }); },
             Math.max(5, seconds || 15) * 1000);
}

function deskBuilding(o) {
  deskRetryLater(o.retry_s);
  return h("div", { "data-desk-building": "" },
    stateNote("info", [h("strong", {}, "Building the Desk… "),
      (o.note || "the app is busy catching up on new data") + ". This page refreshes by itself."],
      { role: "status" }),
    loading("Building the Desk…"));
}

function deskStaleNote(st) {
  deskRetryLater(20);
  return stateNote("stale", [h("strong", {}, "As of " + age(st.built_at) + ". "),
    (st.note || "a newer Desk is being built") + ". Figures, ages and confidence are as of then; this page refreshes by itself."],
    { role: "status", attrs: { "data-desk-stale": "" } });
}

route("desk", "Trading Desk", async () => {
  const [o, led] = await Promise.all([api("/api/overview?" + mq()), api("/api/ledger?days=30").catch(() => null)]);
  if (o && o.status === "building") return deskBuilding(o);
  const mine = ((state.status && state.status.sources) || []).filter((s) => !state.market || s.market_id === state.market);
  const lastScan = Math.max(0, ...mine.map((s) => s.full_at || 0)) || Math.max(0, ...mine.map((s) => s.at || 0));
  const EST = "Expected after the AH cut, sell-through and deposits: an estimate, not a guaranteed sale.";
  const THEO_FLIP = "Theoretical: sell-through unknown (no demand evidence), so this assumes it all sells.";
  const THEO_CROSS = "Theoretical: no demand evidence at the house you sell to, so this assumes it all sells.";
  // Daily / weekly / monthly net live in the account strip at the top of every page (deskFigures): not repeated here.
  // Best opportunities + track record (the board builds in the background: the desk is up at once)
  const boardBody = h("div", {}, state.market ? loading("Building the board…") : noMarket());
  const recordBody = h("div", {}, state.market ? loading() : emptyState("No market selected", "Choose a house in the top bar."));
  // Best actions' verdicts reach the board and Your plan (H6): whichever arrives first waits for the other
  let lastBest = null, parts = null;
  const planGates = [];                      // [{ slot, kind, key }] of Your plan's entries
  const onBest = (best, err) => {
    lastBest = { best, err };
    if (parts) parts.setGates(best, err);
    const idx = best ? gateIndex(best) : null;
    for (const p of planGates) p.slot.replaceChildren(gateLine(gateFor(idx, p.kind, p.key)));
  };
  if (state.market) opportunitiesParts().then((p) => { parts = p; boardBody.replaceChildren(p.board); recordBody.replaceChildren(p.record); if (lastBest) p.setGates(lastBest.best, lastBest.err); })
    .catch((e) => { boardBody.replaceChildren(errorBox(e)); recordBody.replaceChildren(errorBox(e)); });

  // Market overview: the briefing (rule-based, or reworded by your AI model) over the house's vital signs
  const brief = h("div", { class: "brief" }, loading("Writing briefing…"));
  const loadBrief = async (ai) => {
    brief.replaceChildren(loading(ai ? "Asking the AI model…" : "Writing briefing…"));
    try {
      const b = await api("/api/briefing?" + mq(ai ? "&ai=1" : ""));
      const lines = ai && b.ai_text ? renderMarkdown(b.ai_text) : [h("ul", {}, ...b.lines.map((l, i) => h("li", {}, ItemTip.named(l, (b.line_items || [])[i]), (b.line_trust || [])[i] ? [" ", trustBadge((b.line_trust || [])[i])] : null)))];
      brief.replaceChildren(...lines, b.ai_note ? h("p", { class: "note" }, b.ai_note) : null,
        h("div", { class: "row gap-8 mt-6 wrap" },
          !ai ? h("button", { onclick: () => loadBrief(true), title: "Rewrites the same facts with your AI model; every amount is checked against your data" }, "Write with AI") : h("button", { onclick: () => loadBrief(false) }, "Rule-based version"),
          h("span", { class: "note m-0" }, ai ? "AI wording; amounts checked against your data" : "Built from fixed rules over your data")));
    } catch (e) { brief.replaceChildren(errorBox(e)); }
  };
  if (state.market) loadBrief(false); else brief.replaceChildren(emptyState("Choose a market to get a briefing."));
  const movers = o.movers || [];
  const top = movers.filter((m) => m.trend_7d > 0).sort((a, b) => b.trend_7d - a.trend_7d)[0];
  const bottom = movers.filter((m) => m.trend_7d < 0).sort((a, b) => a.trend_7d - b.trend_7d)[0];
  const moverStat = (m) => m ? h("a", { href: "#/item/" + m.item_key, class: "inherit" }, trend(m.trend_7d), " ", h("span", { class: "sub" }, m.name || m.item_key)) : null;
  const marketPanel = panel(["Market overview", info("A summary of your latest scan: BUY signals, best flip, unusual prices, items listed below vendor price and what your items are worth.")], {},
    statStrip([["Latest scan", fresh(lastScan || null, 2)], ["Top riser 7d", moverStat(top)], ["Top faller 7d", moverStat(bottom)]]),
    h("div", { class: "mt-10" }, brief));

  // Market activity: price moves, new deals, alerts that fired, recent trades
  const moversTable = () => table([
    { key: "name", label: "Item", render: (r) => qname(r.name, r.quality, r.item_key) },
    { key: "current", label: "Now", num: true, render: (r) => money(r.current) },
    { key: "trend_7d", label: "7d", num: true, render: (r) => trend(r.trend_7d) }], movers,
    { id: "movers", trust: { of: (r) => ({ basis: r.live ? "live" : "median", days: r.days_of_history }) }, onRow: (r) => { location.hash = "#/item/" + r.item_key; }, empty: "Needs at least 3 days of history." });
  const alertsTable = () => o.alerts.length ? table([
    { key: "item_key", label: "Item", render: (r) => r.name || r.item_key }, { key: "direction", label: "When" },
    { key: "threshold", label: "Threshold", num: true, render: (r) => money(r.threshold) },
    { key: "value", label: "Now", num: true, render: (r) => money(r.value) },
    { key: "observed_at", label: "Seen", render: (r) => fresh(r.observed_at) }], o.alerts, { id: "alerts" })
    : emptyState("No alerts triggered. Alerts only fire on current (non-stale) prices.");
  // the newest deals, as the Alerts page lists them; reading them here doesn't mark them seen
  const dealsFeed = async () => {
    const d = await api("/api/deals");
    if (!(d.deals || []).length) return emptyState("No deals yet. They're checked as soon as new data arrives.");
    return [h("ul", { class: "feed" }, d.deals.slice(0, 12).map((r) => { const [c, l] = DEAL_KIND[r.kind] || ["", r.kind];
      return h("li", {}, h("span", { class: "feed-main" }, h("span", { class: "pill " + c }, l), " ",
        r.item_key ? h("a", { href: "#/item/" + r.item_key, class: r.seen_at ? "" : "unseen", title: r.detail || "" }, r.title) : h("span", { class: r.seen_at ? "" : "unseen", title: r.detail || "" }, r.title)),
        h("span", { class: "feed-side" }, age(r.created_at))); })),
      h("p", { class: "note" }, d.unseen ? `${d.unseen} new. ` : "", h("a", { href: "#/alerts" }, "All alerts and deals"))];
  };
  const TRADE = /^(auction|vendor)_/;
  const tradesFeed = () => {
    if (!led) return h("div", { class: "error" }, "Could not load your ledger.");
    const rows = (led.recent || []).filter((r) => TRADE.test(r.category || ""));
    if (!rows.length) return emptyState("No auction or vendor trades among your latest recorded transactions.");
    return [table([{ key: "occurred_at", label: "When", sortVal: (r) => r.occurred_at, render: (r) => h("span", { title: new Date(r.occurred_at).toLocaleString() }, age(r.occurred_at)) },
      { key: "character", label: "Character", render: (r) => h("span", { class: "pii" }, r.character || "") },
      { key: "category", label: "Trade", render: (r) => String(r.category || "").replace(/_/g, " ") },
      { key: "amount", label: "Amount", num: true, render: (r) => pnl(r.amount) }], rows, { id: "desk-trades", sort: { key: "occurred_at", asc: false } }),
      h("p", { class: "note" }, actTag("recorded"), " from your ledger. ", h("a", { href: "#/ledger" }, "Full ledger"))];
  };
  const activity = panel("Market activity", { id: "desk-activity", tabs: [
    { key: "moves", label: "Price moves", render: moversTable },
    { key: "deals", label: "New deals", render: dealsFeed },
    { key: "alerts", label: `Alerts${o.alerts.length ? " " + o.alerts.length : ""}`, render: alertsTable },
    { key: "trades", label: "Recent trades", render: tradesFeed }] });

  // Your plan: the best of each strategy right now, what's coming up, and what is waiting in the cart
  const planItem = (kind, item, href, build, why, gate) => {
    if (!item) return h("div", { class: "plan-item" }, h("span", { class: "plan-kind" }, kind), h("span", { class: "plan-fig" }, noData(why ? `Most items ${why}` : "Nothing qualifies with current data", "nothing yet")),
      h("span", { class: "plan-what muted" }, why ? `Most items ${why}.` : "Nothing qualifies with current data."));
    const b = build(item);
    const el = h("a", { class: "plan-item", href }, h("span", { class: "plan-kind" }, kind), h("span", { class: "plan-fig" }, ...[].concat(b.fig)),
      h("span", { class: "plan-what" }, ...[].concat(b.what)), ...(b.subs || []).map((s) => h("div", { class: "sub" }, ...[].concat(s))),
      h("div", { class: "kpi-trust" }, trustBadge(item)));
    if (trustDeemph(trustOf(item))) el.classList.add("t-deemph");
    if (!gate) return el;
    // the Best actions verdict sits under the entry, outside its link (it holds a button)
    const slot = h("div", { class: "plan-gate", "data-plan-gate": gate.kind });
    planGates.push({ slot, ...gate });
    if (lastBest) slot.replaceChildren(gateLine(gateFor(lastBest.best ? gateIndex(lastBest.best) : null, gate.kind, gate.key)));
    return h("div", { class: "plan-entry" }, el, slot);
  };
  const cartCount = h("span", {});
  const paintCart = () => { const n = Cart.items.length; cartCount.replaceChildren(n ? `${n} line${n === 1 ? "" : "s"} waiting in your cart` : "Your cart is empty"); };
  paintCart.el = cartCount; Cart.subscribe(paintCart); paintCart();
  const plan = panel(["Your plan", info("The best of each strategy with current data and your cart. Estimates are marked; each links to its page.")], {},
    h("div", { class: "plan-list" },
      planItem("Best flip", o.best_flip, "#/flips", (f) => ({ fig: [money(f.expected_net_profit), estTag(f.theoretical ? "theoretical" : "expected")],
        what: [`${f.name || f.item_key} · buy ≤ `, money(f.buy_below)], subs: [`ROI ${pct(f.roi)} · risk ${f.risk}`, f.theoretical ? THEO_FLIP : EST] }), o.best_flip_reason, o.best_flip && { kind: "flip", key: o.best_flip.item_key }),
      planItem("Best Neutral ⇄ Faction flip", o.best_cross, "#/cross", (c) => ({ fig: [money(c.profit), estTag(c.theoretical ? "theoretical" : "expected")],
        what: [`${c.name || c.item_key} · ${c.direction}`], subs: [[`${c.units} at ≤ `, money(c.buy_below), ` · ROI ${pct(c.roi)}`], c.theoretical ? THEO_CROSS : EST] }), null, o.best_cross && { kind: "cross", key: o.best_cross.item_key }),
      planItem("Best crafting", o.best_craft, "#/crafting", (c) => ({ fig: [money(c.profit), estTag()], what: `${c.name} · ROI ${pct(c.roi)}`, subs: [EST] }), null, o.best_craft && { kind: "craft", key: o.best_craft.recipe_id }),
      planItem(["Best farming", info("Estimate: the median of your recorded sessions in that zone, with the loot valued at today's prices after the AH cut. Actual: what really came in (coin + your matched AH sales − consumables).")],
        o.best_farm, "#/farming", (f) => ({ fig: [money(f.median_net_gph), h("small", {}, " /h"), estTag()],
          what: `${f.zone} · ${f.sessions} session(s) · ${f.hours} h recorded`,
          subs: ["loot valued at today's prices", [actTag(), " ", f.realized_gph == null ? (f.realised_note || "no sales matched yet") : [money(f.realized_gph), " /h came in"]]] }))),
    h("h4", {}, "Cart"),
    h("div", { class: "row between" }, cartCount, h("a", { class: "btn", href: "#/cart" }, "Open cart")));

  const events = panel(["Next events", info("Your content events, soonest first (Content Events). Stock up before them.")], { id: "desk-events" },
    (o.next_events || []).length ? h("ul", { class: "side-list" }, ...o.next_events.slice(0, 4).map((e) => h("li", {},
      h("a", { href: "#/events/" + e.event_id }, e.name.replace(/\s*\(.*\)$/, "")),
      h("span", { class: "pill" + (e.days_until <= 3 ? " warn" : "") }, e.days_until === 0 ? "today" : `in ${e.days_until} d`))))
      : emptyState("No events.", h("span", {}, "Add some on ", h("a", { href: "#/events" }, "Content Events"), ".")));
  const alertsSide = panel(["Alerts", info("Price alerts that fired on current prices, and the newest deals (BUY signals, vendor flips, undercuts). Reading them here doesn't mark them seen.")], { id: "desk-alerts" },
    h("div", { "data-side-alerts": "1" }, loading()));
  dealsSide().then((x) => alertsSide.querySelector("[data-side-alerts]").replaceChildren(...[].concat(x)))
    .catch((e) => alertsSide.querySelector("[data-side-alerts]").replaceChildren(errorBox(e)));
  async function dealsSide() {
    const fired = (o.alerts || []).slice(0, 3).map((r) => h("li", {}, h("span", { class: "feed-main" }, h("span", { class: "pill warn" }, "Alert"), " ",
      h("a", { href: "#/item/" + r.item_key }, r.name || r.item_key), ` ${r.direction} `, money(r.threshold)), h("span", { class: "feed-side" }, age(r.observed_at))));
    let deals = [];
    try { deals = ((await api("/api/deals")).deals || []).slice(0, 5); } catch { deals = null; }
    const items = (deals || []).map((r) => { const [c, l] = DEAL_KIND[r.kind] || ["", r.kind];
      return h("li", {}, h("span", { class: "feed-main" }, h("span", { class: "pill " + c }, l), " ",
        r.item_key ? h("a", { href: "#/item/" + r.item_key, class: r.seen_at ? "" : "unseen", title: r.detail || "" }, r.title) : h("span", { class: r.seen_at ? "" : "unseen", title: r.detail || "" }, r.title)),
        h("span", { class: "feed-side" }, age(r.created_at))); });
    if (!fired.length && !items.length) return [emptyState(deals === null ? "Could not load the deals." : "No alerts or deals right now.", "Alerts only fire on current (non-stale) prices."), h("a", { href: "#/alerts", class: "sub" }, "All alerts and deals")];
    return [h("ul", { class: "feed" }, ...fired, ...items), h("p", { class: "note m-0" }, h("a", { href: "#/alerts" }, "All alerts and deals"))];
  }
  const positions = panel(["Open positions", info("Your holdings (Holdings page): what is still open, what it cost and what it is worth at live prices. A position without a live price is left out of the value, never counted as 0.")], { id: "desk-positions" },
    h("div", { "data-side-positions": "1" }, loading()));
  api("/api/portfolio").then((pf) => positions.querySelector("[data-side-positions]").replaceChildren(...positionsSummary(pf)))
    .catch((e) => positions.querySelector("[data-side-positions]").replaceChildren(errorBox(e)));
  const moversSide = panel(["Market movers", info("The house's strongest market signals right now, from the Market Trends lists: dips, shortages, sales jumps and structural breaks, plus the biggest 7-day price moves. Each is labelled with what it rests on; a signal about other players' behaviour is speculative.")], { id: "desk-movers" },
    h("div", { "data-side-movers": "1" }, state.market ? loading() : emptyState("Choose a house in the top bar.")));
  if (state.market) marketMovers(movers).then((x) => moversSide.querySelector("[data-side-movers]").replaceChildren(...x))
    .catch((e) => moversSide.querySelector("[data-side-movers]").replaceChildren(errorBox(e)));

  return h("div", { class: "grid desk-page" },
    o && o.overview_stale ? deskStaleNote(o.overview_stale) : null,
    h("div", { class: "desk" },
      h("div", { class: "desk-col" },
        bestActionsPanel({ onData: onBest, freshness: lastScan ? h("a", { class: "sub nowrap fresh-link", href: "#/datahealth", title: "Data health: scan gaps and stale houses", "data-desk-fresh": "1" }, "Latest scan ", fresh(lastScan, 2)) : null }),
        panel(["Opportunity board", info("Every strategy's trades on one list, ranked by gold per day without your limits. Each figure comes from the strategy's own page; this only puts them side by side on the same measure. Best actions above applies your limits and a risk haircut; a row it does not recommend is marked beside its item (the reasons on hover or focus).")], { class: "opp-panel" }, boardBody),
        activity,
        panel(["Track record: predicted against actual", info("What each strategy said a trade would make when you added it to the cart, against what those units made once sold (your mail).")], {}, recordBody)),
      h("div", { class: "desk-col desk-side" }, moversSide, positions, events, alertsSide, plan, marketPanel,
        panel(["Profession performance", estTag("current prices")], {}, table([
          { key: "profession", label: "Profession" }, { key: "recipes", label: "Priced", num: true, tip: "Priced recipes" },
          { key: "profitable", label: "Profitable", num: true }, { key: "median_profit", label: "Median", num: true, tip: "Median profit per craft", render: (r) => money(r.median_profit) }],
          o.profession_performance, { id: "profperf", empty: "Open your profession windows in game so the addon records your recipes." })))),
    o.errors ? h("div", { class: "error" }, o.errors.join("; ")) : null);
});

// The Desk's open positions, summed from /api/portfolio: how many are open, what they cost, their value at live prices
// (unpriced ones left out and counted), and the unrealised result where it is known. Never 0 for "unknown".
function positionsSummary(pf) {
  const open = ((pf && pf.positions) || []).filter((p) => p.status === "open");
  if (!open.length) return [emptyState("No open positions.", h("span", {}, "Positions you buy are tracked on ", h("a", { href: "#/portfolio" }, "Holdings"), "."))];
  const priced = open.filter((p) => p.current_value !== null && p.current_value !== undefined);
  const unreal = open.filter((p) => p.unrealized !== null && p.unrealized !== undefined);
  const cost = open.reduce((a, p) => a + (+p.cost || 0), 0);
  const top = open.slice().sort((a, b) => (+b.cost || 0) - (+a.cost || 0)).slice(0, 3);
  return [statStrip([["Open", String(open.length)], ["Cost", money(cost)],
      ["Value now", priced.length ? money(priced.reduce((a, p) => a + p.current_value, 0)) : noData("No open position has a live price right now", "no live price"),
        priced.length < open.length ? `${open.length - priced.length} without a live price are left out` : null],
      ["Unrealised", unreal.length ? pnl(unreal.reduce((a, p) => a + p.unrealized, 0)) : noData("Needs a live price", "unknown")]]),
    priced.length && priced.length < open.length ? h("p", { class: "sub m-0 mt-6" }, `${open.length - priced.length} of ${open.length} without a live price are left out of the value.`) : null,
    h("ul", { class: "side-list mt-6" }, ...top.map((p) => h("li", {}, h("a", { href: "#/item/" + p.item_key }, p.name || "item " + p.item_key), " ",
      h("span", { class: "sub" }, `${p.quantity}×`), h("span", { class: "feed-side" }, p.unrealized == null ? h("span", { class: "sub" }, "no live price") : pnl(p.unrealized, { short: true }))))),
    h("p", { class: "note m-0" }, h("a", { href: "#/portfolio" }, "All holdings"))];
}

// Market movers for the Desk's side column: the strongest few signals the Market Trends lists already compute
// (no new computation), each labelled with the evidence it rests on (docs: observed / estimate / speculative) and
// the age of its data. Sales jumps rest on an estimate that also counts relists, so they are labelled speculative.
async function marketMovers(movers) {
  const get = (p) => api(p + "?" + mq()).catch(() => null);
  const [dips, short, jumps] = await Promise.all([get("/api/signals/dips"), get("/api/signals/shortage"), get("/api/signals/demand-jumps")]);
  const ev = (k) => k === "observed" ? actTag("observed") : k === "speculative" ? h("span", { class: "tag-spec", title: "Rests on an assumption about other players' behaviour: treat as a lead, not a finding" }, "speculative") : estTag("estimate");
  const rows = [];
  const at = (x) => x && (x.observed_at || (x.quote && x.quote.observed_at) || null);
  for (const r of ((dips && dips.items) || []).slice(0, 2)) rows.push({ kind: "Dip", cls: "info", key: r.item_key, name: r.name, fig: `${pct(-r.below_average)}`, ev: "estimate", at: at(r) || dips.snapshot_at, trust: r.quote });
  for (const r of ((short && short.items) || []).slice(0, 2)) rows.push({ kind: "Shortage", cls: "warn", key: r.item_key, name: r.name, fig: r.ratio != null ? `${pct(r.ratio)} of usual listed` : "supply low", ev: "estimate", at: at(r) || short.snapshot_at });
  for (const r of ((jumps && jumps.items) || []).slice(0, 2)) rows.push({ kind: "Sales jump", cls: "info", key: r.item_key, name: r.name, fig: r.ratio != null ? `${Math.round(r.ratio * 10) / 10}× sales` : "sales up", ev: "speculative", at: at(r) });
  for (const r of ((dips && dips.breaks) || []).slice(0, 1)) rows.push({ kind: "Break", cls: "", key: r.item_key, name: r.name, fig: "repricing: not a dip", ev: "observed", at: at(r) });
  const up = movers.filter((m) => m.trend_7d > 0).sort((a, b) => b.trend_7d - a.trend_7d)[0];
  const down = movers.filter((m) => m.trend_7d < 0).sort((a, b) => a.trend_7d - b.trend_7d)[0];
  for (const m of [up, down].filter(Boolean)) rows.push({ kind: m.trend_7d > 0 ? "Riser 7d" : "Faller 7d", cls: "", key: m.item_key, name: m.name, fig: trend(m.trend_7d), ev: "observed", at: null });
  if (!rows.length) return [emptyState("No strong signal at this house right now.", h("span", {}, "See ", h("a", { href: "#/intel" }, "Market Trends"), " for every list."))];
  const stale = (t) => t && Date.now() - t > STALE_PANEL_MS;
  return [h("ul", { class: "movers-list", "data-movers": "1" }, ...rows.slice(0, 7).map((r) => h("li", { "data-mover": r.kind.toLowerCase().replace(/\W+/g, "-") },
      h("div", { class: "mover-top" }, h("span", { class: "mover-kind" }, r.kind), h("a", { href: "#/item/" + r.key, class: "mover-name" }, r.name || "item " + r.key), h("span", { class: "mover-fig" }, r.fig)),
      h("div", { class: "mover-sub" }, ev(r.ev), r.at ? (stale(r.at) ? h("span", { class: "warn", "data-mover-stale": "1", title: "The data behind this signal is past the 12 h a scan stays current" }, "stale · data ", age(r.at))
        : h("span", { class: "sub m-0" }, "data ", age(r.at))) : null)))),
    h("p", { class: "note m-0" }, h("a", { href: "#/intel" }, "All signals on Market Trends"))];
}

// ── 2. Market Scanner (the Auction House page) + item side panel + item detail ─────────────────
// AH depth ladder (pure): the latest scan's price levels, cheapest first, with what a buy of `qty` units
// under `limit` (copper each; 0/null = no limit) takes from each level.
//   -> { rows: [{ unit, quantity, listings, cum, within, take }], limitAt (index of the first level above the
//        limit; rows.length = every level is within it; null = no limit), filled, cost, avg, short, total, maxQty }
function depthLadder(listings, limit, qty) {
  // one row per price: listings at the same unit price are one level
  const by = new Map();
  for (const l of listings || []) {
    if (!l || !(l.unit > 0) || !(l.quantity > 0)) continue;
    const x = by.get(l.unit) || { unit: l.unit, quantity: 0, listings: 0 };
    x.quantity += l.quantity; x.listings += l.listings || 1; by.set(l.unit, x);
  }
  const levels = [...by.values()].sort((a, b) => a.unit - b.unit);
  const lim = limit > 0 ? limit : null;
  let cum = 0, left = qty > 0 ? Math.floor(qty) : 0, filled = 0, cost = 0;
  const rows = levels.map((l) => {
    cum += l.quantity;
    const within = lim === null || l.unit <= lim;
    const take = within && left > 0 ? Math.min(left, l.quantity) : 0;
    left -= take; filled += take; cost += take * l.unit;
    return { unit: l.unit, quantity: l.quantity, listings: l.listings ?? null, cum, within, take };
  });
  const over = rows.findIndex((r) => !r.within);
  return { rows, limitAt: lim === null ? null : over < 0 ? rows.length : over, filled, cost, avg: filled ? cost / filled : null,
    short: Math.max(0, (qty > 0 ? Math.floor(qty) : 0) - filled), total: cum, maxQty: Math.max(0, ...rows.map((r) => r.quantity)) };
}
// The ladder as a component. opts: limit, qty, max (levels shown, default 12), live (false: the scan is stale).
function ladderView(listings, opts = {}) {
  const d = depthLadder(listings, opts.limit, opts.qty);
  if (!d.rows.length) return emptyState("No listings in the latest scan.");
  const max = opts.max || 12;
  // show the cheapest levels; when the limit sits beyond them, keep the level right under it in view
  const shown = d.rows.slice(0, max);
  const line = () => h("div", { class: "ladder-limit", role: "separator", title: "Levels above this line cost more than your buy limit" }, h("span", {}, "buy limit ", money(opts.limit)));
  const kids = [h("div", { class: "ladder-head" }, h("span", {}, "Unit price"), h("span", { class: "num" }, "Units"), h("span", { class: "num" }, "Running"))];
  shown.forEach((r, i) => {
    if (d.limitAt === i) kids.push(line());
    kids.push(h("div", { class: "ladder-row" + (r.within ? " in" : " over") + (r.take ? " take" : ""),
      title: `${r.quantity} unit(s) at ${moneyText(r.unit)}` + (r.listings ? ` in ${r.listings} listing(s)` : "") + (r.take ? `; your plan buys ${r.take}` : "") },
      h("span", { class: "ladder-bar", style: { width: Math.max(2, (r.quantity / (d.maxQty || 1)) * 100) + "%" } }),
      h("span", {}, money(r.unit)), h("span", { class: "num" }, String(r.quantity)), h("span", { class: "num muted" }, String(r.cum))));
  });
  if (d.limitAt !== null && d.limitAt >= shown.length) kids.push(line());
  if (d.rows.length > shown.length) kids.push(h("div", { class: "ladder-more" }, `${d.rows.length - shown.length} more price level(s) above, ${d.total - shown[shown.length - 1].cum} units` +
    (d.limitAt !== null && d.limitAt > shown.length ? `; ${d.limitAt - shown.length} of them under your limit` : "")));
  return h("div", { class: "ladder", role: "table", "aria-label": "Price levels of the latest scan, cheapest first" }, kids);
}
// What a buy plan is expected to make (pure; an estimate before deposits): `sell` = the sell quote per unit
// before the AH cut, `cut` = the house's cut rate. With fresh listings it prices the units the ladder fills;
// otherwise (`ladder` null) every unit at the limit. null when it can't be said.
function buyPlanProfit({ qty, limit, sell, cut, ladder }) {
  if (!(qty > 0) || !(limit > 0) || !(sell > 0) || cut === null || cut === undefined) return null;
  const netEach = sell * (1 - cut);
  if (ladder) return ladder.filled ? { units: ladder.filled, cost: ladder.cost, profit: Math.round(ladder.filled * netEach - ladder.cost), basis: "listings" } : { units: 0, cost: 0, profit: null, basis: "listings" };
  return { units: qty, cost: qty * limit, profit: Math.round(qty * (netEach - limit)), basis: "limit" };
}
const watchItem = async (key) => {
  try { await post("/api/watchlist", { market_id: state.market, item_key: key }); toast("Added to your watchlist"); }
  catch (e) { toast("Couldn't save: " + e.message); }
};
// Price history for one item: market value line (gaps stay gaps), optional median line, each day's real
// min–max as whiskers and the units listed as light bars. `d.history` rows come from /api/items/{key}.
function priceHistoryChart(d, opts = {}) {
  const day = (r) => r.day * DAY_MS;
  const hist = d.history.map((r) => [day(r), r.market_value]);
  const series = [{ name: "Market value", color: "var(--c1)", points: hist,
    whiskers: opts.mini ? null : d.history.filter((r) => r.min_unit != null && r.max_unit != null).map((r) => [day(r), r.min_unit, r.max_unit]) }];
  const state_ = { median: !!store.get("chart.median", false) };
  const build = () => {
    const ss = series.slice();
    // the second market series: not the user's gold, and not --info either, which sits too close to the cyan market
    // line to tell apart on screen (checked in a screenshot); a neutral light grey line, named in the legend
    if (!opts.mini) ss.push({ name: "Minimum", color: "var(--text-2)", points: d.history.map((r) => [day(r), r.min_unit]) });
    if (state_.median && !opts.mini) ss.push({ name: "Median listing", color: "var(--c6)", points: d.history.map((r) => [day(r), r.median_unit]) });
    if (d.forecast && !opts.mini) ss.push({ name: "Forecast (80% range)", color: "var(--c4)", dash: true,
      points: [[d.forecast.from_day * DAY_MS, hist.length ? hist[hist.length - 1][1] : null]].concat(d.forecast.days.map((x) => [(d.forecast.from_day + x.h) * DAY_MS, x.mid])),
      band: d.forecast.days.map((x) => [(d.forecast.from_day + x.h) * DAY_MS, x.lo, x.hi]) });
    return lineChart(ss, { days: true, gap: 1.5 * DAY_MS, mini: opts.mini, ranges: !opts.mini, range: 90, id: "item", label: "Price history",
      bars: { name: "Units listed", points: d.history.map((r) => [day(r), r.units_listed]) },
      empty: "Not enough history to chart yet." });
  };
  if (opts.mini) return build();
  const slot = h("div", {}, build());
  const box = h("input", { type: "checkbox", checked: state_.median });
  box.addEventListener("change", () => { state_.median = box.checked; store.set("chart.median", box.checked); slot.replaceChildren(build()); });
  return h("div", {}, slot, h("label", { class: "sub" }, box, " show the median listing price"));
}
// The item side panel (Market Scanner): the item at a glance and a buy plan, without leaving the list.
function itemSidePanel(key, onClose) {
  const body = h("div", { class: "side-body" }, loading());
  const title = h("h2", { class: "side-title", tabindex: -1 }, "Item " + String(key).split("|")[0]);
  const closeBtn = h("button", { type: "button", class: "icon-btn", "aria-label": "Close the item panel", title: "Close (Esc)", onclick: onClose }, icon("close"));
  const el = h("aside", { class: "side-panel", role: "complementary", "aria-label": "Item details", onkeydown: (e) => { if (e.key === "Escape" && !document.querySelector(".modal-back")) { e.stopPropagation(); onClose(); } } },
    h("div", { class: "side-head" }, title, closeBtn), body);
  api("/api/items/" + encodeURIComponent(key) + "?" + mq("&days=90")).then((d) => {
    const a = d.analysis, m = d.meta || {};
    const name = a.name || m.name;
    title.replaceChildren(qname(name, m.quality, key));
    const bp = buyPlanBlock(d, key, name, { max: 10 });
    // decision first (Stage 5, H4): the price and its trust, the depth ladder and the buy plan, then the context
    // (key numbers, demand) and the charts last
    body.replaceChildren(
      // the same quote as the item page, compact (Overhaul slice 2): last price, ask, sell quote, median, confidence
      h("div", { class: "side-sec" }, quoteHeader(d, key, { compact: true }),
        h("div", { class: "row gap-8 mt-6" }, h("span", { class: "sig " + d.signal.signal, title: d.signal.rule }, d.signal.signal.replace("_", " ")),
          !a.live && a.last_value ? h("span", { class: "sub m-0" }, `stale: last seen ${age(a.observed_at)}, not what is listed now`) : null)),
      h("div", { class: "side-sec" }, h("h4", {}, a.live ? "AH depth" : "AH depth at the last scan", info("Each price level of the latest scan with the units listed at it, cheapest first. The dashed line is your buy limit: levels under it are what your plan can buy.")),
        staleNote(a), bp.ladder),
      h("div", { class: "side-sec" }, h("h4", {}, "Buy plan"), bp.plan),
      statStrip([[a.live ? "Listed" : "Listed (stale)", a.units != null ? staleNum(a.units, a) : null, "Units listed in the latest scan"],
        ["Sells/day", a.demand.units_per_day != null ? rateCell(a.demand.units_per_day, { demand_external: xsKindOfEstimate(a.demand) }, null, { lead: "~" }) : null, "Estimated units sold per day (the item's page shows the range)"],
        ["Vendor", m.vendor_sell ? money(m.vendor_sell) : null, "What a vendor pays for it"]]),
      demandNoteSlot(itemSignalsReq(key), { slow: true, cls: "side-sec" }),
      h("div", { class: "side-sec" }, h("h4", {}, "Price history (90 days)"), priceHistoryChart(d, { mini: true })),
      (() => { const slot = h("div", {}, loading()); hourlyCandleBody(key, { mini: true }).then((k) => slot.replaceChildren(...[].concat(k).filter(Boolean))).catch((e) => slot.replaceChildren(errorBox(e)));
        return h("div", { class: "side-sec" }, h("h4", {}, "Hourly candles"), slot); })(),
      h("a", { href: "#/item/" + key, class: "btn" }, "Open the full item page"));
  }).catch((e) => { if (e.name !== "AbortError") body.replaceChildren(errorBox(e)); });
  return el;
}
// ── the instrument view (Overhaul slice 2): quote header, order ticket ─────────────────────────────────────────
// The quote: what the item is, its last price with the 7-day trend and how old it is, the ask (the cheapest listing of
// the latest scan and the units at it: the AH has no bids, so the sell quote stands for the other side), the 30-day
// median and the confidence after staleness (trustBadge keeps the word, adds a stale marker, caps the colour at amber). Pure: renders
// the item payload (/api/items/<key>). opts.compact: the Scanner side panel (no name row, no actions); opts.actions:
// the buttons at the end of the full header; opts.name: the item's name.
function quoteHeader(d, key, opts = {}) {
  const a = d.analysis, m = d.meta || {};
  const lad = depthLadder(d.listings);
  const ask = lad.rows[0] || null, stale = !a.live;
  const last = a.live ? a.market_value : (a.last_value ?? null);
  const scanAge = a.observed_at ? age(a.observed_at) : "never";
  const cell = (label, value, sub, attrs = {}) => h("div", { class: "q-cell", ...attrs }, h("div", { class: "q-label" }, ...[].concat(label)),
    h("div", { class: "q-value" }, value === null || value === undefined ? noData() : value), sub ? h("div", { class: "q-sub" }, ...[].concat(sub)) : null);
  const trust = trustBadge(a, { basis: a.live ? "live" : (a.hist_median_30d ? "median" : "none"), flags: a.live ? [] : ["stale"], quote: null });
  const sq = d.sell_quote && d.sell_quote.value != null ? d.sell_quote : null;
  const sqStale = !!sq && (sq.basis ? sq.basis !== "live" : stale);
  const qual = m.quality != null && QUALITY_NAME[m.quality] ? QUALITY_NAME[m.quality] : null;
  return h("section", { class: "quote" + (opts.compact ? " compact" : "") + (stale ? " is-stale" : ""), "aria-label": "Quote", "data-item-quote": "1" },
    opts.compact ? null : h("div", { class: "q-id" },
      h("h2", { class: "q-name" }, qname(opts.name || a.name || m.name, m.quality, key)),
      h("div", { class: "q-tags" }, qual ? h("span", { class: "pill q-qual q" + m.quality, title: "Item quality" }, qual) : null, d.variant ? h("span", { class: "pill" }, "variant " + d.variant) : null,
        h("span", { class: "sub m-0", title: "The auction house these figures are for" }, marketLabel(state.market)))),
    h("div", { class: "q-last" + (stale ? " stale" : "") },
      h("div", { class: "q-label" }, a.live ? "Market value" : "Last seen", info(a.live ? "The floor-weighted market value of the latest current scan (a few listings far above it are left out)." : "No current scan has this item: the last value seen, shown as stale. It is not what is listed now.")),
      h("div", { class: "q-price" }, last !== null && last !== undefined ? money(last) : noData("No price: nothing current and nothing seen before", "no price")),
      h("div", { class: "q-meta" }, a.trends["7d"] != null ? h("span", { title: "7-day trend: slope of the daily market value (log), as a percent" }, "7d ", trend(a.trends["7d"])) : noData("Needs 7 days of daily prices", "no 7d trend"),
        fresh(a.observed_at, 2))),
    cell(["Ask", info("The cheapest listing of the latest scan and the units listed at that price: what the first unit costs. The AH has no bids: the sell quote is what a sale is likely to fetch.")],
      ask ? money(ask.unit) : null, ask ? `${ask.quantity.toLocaleString()} at it · ${lad.total.toLocaleString()} listed` + (stale ? ` · scan ${scanAge}` : "") : "nothing listed in the latest scan",
      { "data-quote-ask": "1", class: "q-cell" + (stale ? " stale" : "") }),
    // a sell quote not based on the live scan (last seen, a median) is styled stale like the ask (UI review M3)
    cell(["Sell quote", estTag()], sq ? money(sq.value) : null, sq ? [(sq.label || "sell quote"), sqStale ? " · not live" : "", " · before the cut"] : "no sell quote here",
      { "data-quote-bid": "1", class: "q-cell" + (sqStale ? " stale" : ""), "data-quote-basis": sq ? (sq.basis || "") : null }),
    cell("30-day median", a.hist_median_30d != null ? money(a.hist_median_30d) : null, a.days_of_history ? `${a.days_of_history} day${a.days_of_history === 1 ? "" : "s"} of history` : "no history yet"),
    cell("Confidence", trust, null, { "data-quote-conf": "1" }),
    opts.actions ? h("div", { class: "q-actions" }, ...opts.actions) : null,
    opts.verdict || null);
}
// The order ticket's Post side: what the "Best price to post" suggestion says for what you hold, in the ticket's
// words, and how to post it. The web app cannot post (posting is a one-press action at the AH in game): the ticket
// says so and links the post plan and your posting rules; it never pretends an auction was posted.
function postTicket(d, opts = {}) {
  const pp = d.post_price, a = d.analysis;
  const inGame = h("div", { class: "ticket-ingame", "data-post-in-game": "1", role: "note" },
    h("b", {}, "Post in game: "), "this page cannot post. At the Auction House, open Gold Intel's Sell tab and press ", h("b", {}, "Post next"),
    " (one auction per press); it prices by your ", h("a", { href: "#/posting" }, "posting rules"), ".");
  const planBtn = opts.showPlan ? h("button", { type: "button", "data-show-post-plan": "1", onclick: opts.showPlan }, "Show the post plan") : null;
  if (!pp) return h("div", { class: "ticket-post" }, emptyState("No post suggestion for this item here", !a.live
    ? "The latest scan of this item is not current: a post price needs today's listings. Scan the auction house in game, then /gi save."
    : a.demand.units_per_day === null ? "There is no sales estimate for it yet: the price is chosen for gold a day, so it needs one."
    : "No price could be worked out from the current listings and the sales estimate."), inGame);
  const best = pp.best, known = pp.cost_known !== false;
  if (!best) return h("div", { class: "ticket-post" }, emptyState("No price sells in time", pp.why ? pp.why.replace(/^./, (x) => x.toUpperCase()) + "." : null), inGame, planBtn);
  const losing = known && ((best.profit != null && best.profit <= 0) || (pp.caveats || []).some((c) => c && c.code === "no_profitable_price"));
  const row = (label, value, attrs = {}) => h("div", { class: "buy-out", ...attrs }, h("span", {}, ...[].concat(label)), h("b", {}, value));
  // the expected deposit cost (0.24.1): only when the deposit and the chance to sell are both known; never 0 for unknown
  const depCost = pp.deposit && pp.deposit.amount != null && pp.deposit.expected_cost != null ? pp.deposit.expected_cost : null;
  return h("div", { class: "ticket-post" },
    losing ? stateNote("loss", "Every price that sells in time loses money after the AH cut and your cost: this is the smallest loss, not a recommendation.", { tag: "Loses money", attrs: { "data-post-loses": "1" } }) : null,
    h("div", { class: "ticket-grid" },
      row(["Quantity", h("span", { class: "sub m-0", title: "What you hold of it here (at least 1): the suggestion is worked out for this many" }, " what you hold")], String(pp.units ?? 1), { "data-post-qty": "1" }),
      row([losing ? "Least loss at" : "Post at", estTag(), h("span", { class: "sub m-0" }, " each")], money(best.price), { "data-post-price": "1" }),
      known ? row([losing ? "Loss" : "Profit", estTag()], depCost !== null && best.profit_after_deposit != null ? pnl(best.profit_after_deposit) : pnl(best.profit),
          { "data-post-profit": "1", "data-post-profit-deposit": depCost !== null && best.profit_after_deposit != null ? "after" : "before", title: "After the AH cut and your cost" + (pp.cost_source ? ` (cost from ${String(pp.cost_source).replace(/_/g, " ")})` : "")
            + (depCost !== null && best.profit_after_deposit != null ? `, less the expected deposit cost ${moneyFull(depCost)}; before it ${moneyFull(best.profit)}` : "; before any deposit") })
        : row(["Revenue (not profit)", estTag()], depCost !== null && best.revenue_after_deposit != null ? money(best.revenue_after_deposit) : money(best.revenue),
          { "data-post-revenue": "1", title: "After the AH cut" + (depCost !== null && best.revenue_after_deposit != null ? `, less the expected deposit cost ${moneyFull(depCost)} (before it ${moneyFull(best.revenue)})` : "") + ". Your cost is unknown: enter it in Settings → My acquisition costs to see profit" }),
      postDepositRow(pp.deposit, row),
      row(["Sells in about", estTag()], best.days + " d", { "data-post-days": "1" })),
    pp.days_basis ? h("div", { class: "sub", "data-days-basis": pp.days_basis }, "Days to sell: ", POST_DAYS_BASIS[pp.days_basis] || String(pp.days_basis).replace(/_/g, " "), ".") : null,
    known ? null : h("p", { class: "sub m-0", "data-cost-unknown": "1" }, "Your cost is unknown, so this is revenue after the AH cut, not profit."),
    inGame, planBtn);
}
// The Post side's deposit line (0.24.1), pure: the deposit for what you post at your posting rules' listing length and
// what it rests on (learned in game, your sale mail, or the reported formula as a labelled estimate), and the expected
// deposit cost (the deposit is back on a sale and lost on each expiry before it: deposit x expected expiries), which is
// already taken off the Profit / Revenue above. No deposit known: "unknown, not included", never 0.
const POST_DEPOSIT_BASIS = { learned: "learned in game", mail: "from your sale mail", estimate: "estimate" };
function postDepositRow(dep, row) {
  if (!dep || dep.amount === null || dep.amount === undefined) {
    return row(["Deposit", info("The post price leaves the deposit out: Blizzard has not confirmed Forever's deposit rule, and this item has no deposit learned in game here" + (dep && dep.label ? ` (${dep.label})` : "") + ". It comes back when the auction sells and is lost if it expires.")],
      noData("Not known for this item: not included in the figures above", "unknown, not included"), { "data-post-deposit": "unknown" });
  }
  const word = POST_DEPOSIT_BASIS[dep.basis] || "basis unknown";
  const dur = dep.duration && dep.duration.hours ? ` for a ${dep.duration.hours} h listing${dep.duration.source === "assumed" ? " (length assumed)" : ""}` : "";
  const cost = dep.expected_cost;
  const tip = [`Deposit ${moneyFull(dep.amount)}${dur}: ${dep.label || word}.`, "It comes back when the auction sells (assumed for Forever) and is lost if it expires.",
    cost != null ? `Expected deposit cost ${moneyFull(cost)}, taken off the figure above: ${dep.expected_cost_basis || ""}` : `Expected deposit cost not estimated${dep.expected_cost_basis ? ": " + dep.expected_cost_basis.replace(/^expected deposit cost not estimated: /, "") : ""}. Not taken off the figure above.`,
    dep.note ? dep.note.replace(/^./, (x) => x.toUpperCase()) + "." : null].filter(Boolean).join("\n");
  return h("div", { class: "post-dep" },
    row(["Deposit", dep.basis === "estimate" ? estTag() : null, info(tip)],
      [money(dep.amount), " ", h("span", { class: "pill post-dep-basis", "data-deposit-basis": dep.basis || "" }, word)],
      { "data-post-deposit": dep.basis || "known" }),
    h("div", { class: "sub m-0 post-dep-cost", "data-post-deposit-cost": cost != null ? "known" : "unknown" },
      cost != null ? ["Expected deposit cost ", h("span", { class: "num" }, money(-cost)), dep.expiries != null ? ` (${dep.expiries} expected expiries before a sale)` : "", ": taken off the figure above."]
        : "Expected deposit cost not estimated (no chance-to-sell estimate): not taken off the figure above."));
}
// The order ticket's default buy limit (UI review M4), pure: the lower of the ask (the cheapest listing of the latest
// scan) and break-even (the sell quote after this house's AH cut, one copper under: the same rule as the ledger's
// "+ Cart", restockEntry), so the pre-filled limit never builds in a loss at the quote. Only one known: that one, said.
// Neither: no limit (null) and why; a number is never made up. -> { limit, ask, be, basis: "ask"|"break_even"|null, why }
function buyLimitDefault(d) {
  const sell = d && d.sell_quote && d.sell_quote.value;
  const cut = (((d && d.houses) || []).find((x) => x.here) || {}).cut_rate;
  const first = depthLadder(d && d.listings).rows[0];
  const ask = first ? first.unit : null;
  const raw = sell > 0 && cut !== null && cut !== undefined ? Math.ceil(sell * (1 - cut)) - 1 : null;
  const be = raw > 0 ? raw : null;
  const beWords = be ? `break-even ${moneyFull(be)} (the sell quote ${moneyFull(sell)} less the ${pct(cut)} AH cut, one copper under)` : null;
  const noBe = !(sell > 0) ? "there is no sell quote here" : cut === null || cut === undefined ? "this house's AH cut isn't known" : "the sell quote after the AH cut leaves no price that could profit";
  if (ask && be) return ask <= be ? { limit: ask, ask, be, basis: "ask", why: `Set to the ask ${moneyFull(ask)}, under ${beWords}.` }
    : { limit: be, ask, be, basis: "break_even", why: `Set to ${beWords}: the ask ${moneyFull(ask)} is above it, so nothing listed now resells at a profit.` };
  if (ask) return { limit: ask, ask, be: null, basis: "ask", why: `Set to the ask ${moneyFull(ask)}; no break-even because ${noBe}, so the profit can't be estimated.` };
  if (be) return { limit: be, ask: null, be, basis: "break_even", why: `Set to ${beWords}; nothing is listed in the latest scan.` };
  return { limit: null, ask: null, be: null, basis: null, why: `No limit filled in: nothing is listed in the latest scan and ${noBe}. Enter your own limit.` };
}
// The buy plan (quantity, buy limit, expected profit, Add to cart, Watch) over the depth ladder it draws: one
// component for the side panel and the item page. -> { plan: .buy-plan node, ladder: the ladder's slot }
function buyPlanBlock(d, key, name, opts = {}) {
  const a = d.analysis;
  const here = (d.houses || []).find((x) => x.here) || {};
  const cut = here.cut_rate ?? null;
  const sell = d.sell_quote && d.sell_quote.value;
  const qty = h("input", { type: "number", min: 1, step: 1, value: "10", "aria-label": "Quantity to buy" });
  const def = buyLimitDefault(d);
  const lim = h("input", { type: "text", value: def.limit ? fmtGold(def.limit) : "", "aria-label": "Buy limit, each" });
  const limErr = h("div", { class: "field-error full", role: "alert" });
  const limBasis = h("div", { class: "sub full", "data-limit-basis": def.basis || "none" }, def.why);
  // Add to cart is the primary action only when the estimate says profit on a current scan; otherwise it is a plain
  // button and the reason sits beside it (UI review M4)
  const addWhy = h("span", { class: "sub add-why", id: "add-why-" + String(key).replace(/\W/g, "_") + (opts.max ? "-p" : ""), "data-add-why": "" });
  let addBtn = null;
  const ladderSlot = h("div"), out = h("div", { class: "full" });
  const plan = () => {
    const q = Math.round(+qty.value), limit = parseMoney(lim.value);
    const okQ = q > 0, okL = limit > 0, blank = !lim.value.trim();
    limErr.textContent = !okL && !blank ? "Couldn't read that price. Use e.g. 1g 20s or 12000 (copper)." : !okQ ? "Enter how many (1 or more)." : "";
    lim.setAttribute("aria-invalid", okL || blank ? "false" : "true"); qty.setAttribute("aria-invalid", okQ ? "false" : "true");
    const lad = depthLadder(d.listings, okL ? limit : null, okQ ? q : 0);
    ladderSlot.replaceChildren(ladderView(d.listings, { limit: okL ? limit : null, qty: okQ ? q : 0, max: opts.max || 10 }));
    const p = okQ && okL ? buyPlanProfit({ qty: q, limit, sell, cut, ladder: a.live && d.listings.length ? lad : null }) : null;
    // the cost the plan walks from the real listings (depthLadder), or, with a stale scan, every unit at your limit;
    // then the expected profit at the sell quote after the cut (buyPlanProfit). Nothing is computed twice.
    const walks = a.live && d.listings.length > 0, okBoth = okQ && okL;
    const units = walks ? lad.filled : okBoth ? q : 0, cost = walks ? lad.cost : okBoth ? q * limit : null;
    const costFig = !okBoth ? noData("Enter a quantity and a limit", "n/a") : walks && !lad.filled ? noData("Nothing is listed at or under your limit", "nothing fills") : money(cost);
    out.replaceChildren(
      h("div", { class: "buy-out", "data-buy-cost": "1" }, h("span", {}, walks ? "Cost" : "Cost at your limit", units ? h("span", { class: "sub m-0" }, ` ${units} unit${units === 1 ? "" : "s"}`) : null), h("b", {}, costFig)),
      h("div", { class: "buy-out", "data-buy-profit": "1" }, h("span", {}, "Expected profit", estTag()), h("b", {}, p && p.profit !== null ? pnl(p.profit) : noData(!sell ? "No sell quote for this item here" : cut === null ? "This house's AH cut isn't known" : "Nothing listed under your limit")),
      ),
      h("div", { class: "sub" }, !p ? (okQ && okL ? "Not enough data for an estimate: needs a sell quote for this house." : "")
        : p.basis === "listings" ? (p.units ? [`Fills ${p.units} of ${q} under your limit for `, money(p.cost), `, about ${moneyText(Math.round(p.cost / p.units))} each` + (lad.short ? `; ${lad.short} more aren't listed that cheap` : "") + "."] : "Nothing is listed at or under your limit right now.")
          : ["Scan is stale, so this assumes every unit costs your limit: ", money(p.cost), " in all."]),
      sell ? h("div", { class: "sub" }, "Sells at about ", money(sell), cut !== null ? ` less the ${pct(cut)} AH cut` : "", " (", (d.sell_quote.label || "sell quote"), "); deposits not included.") : null);
    const why = buyAddWhy({ live: !!a.live, scanAge: a.observed_at ? age(a.observed_at) : null, okBoth, profit: p ? p.profit : null, sell, cut });
    if (addBtn) { addBtn.className = why ? "" : "primary"; addBtn.setAttribute("data-add-primary", why ? "0" : "1"); }
    addWhy.textContent = why || "";
    addWhy.setAttribute("data-add-why", why ? (!a.live ? "stale" : !okBoth ? "input" : p && p.profit !== null ? "loss" : "unknown") : "");
  };
  qty.addEventListener("input", plan); lim.addEventListener("input", plan);
  const add = async () => {
    const q = Math.round(+qty.value), limit = parseMoney(lim.value);
    if (!(q > 0) || !(limit > 0)) { plan(); return; }
    const price = a.live && a.market_value ? a.market_value : null;
    Cart.add({ group: "item", ...cartId(key), name, q, max: limit, from: houseOf(state.market), to: "", sell: a.hist_median_30d || 0, ...(price ? { price, seen: a.observed_at } : {}) });
    if (await Cart.lastAdd) toast("Added to the cart");
  };
  addBtn = h("button", { type: "button", class: "primary", title: "Add to the cart you send to the game", "aria-describedby": addWhy.id, onclick: add }, "Add to cart");
  const planEl = h("div", { class: "buy-plan" }, h("label", {}, "Quantity", qty), h("label", {}, "Buy limit (each)", lim), limBasis, limErr, out,
    h("div", { class: "full add-row" }, addBtn, opts.noWatch ? null : h("button", { type: "button", onclick: () => watchItem(key) }, "Watch"), addWhy));
  plan();
  return { plan: planEl, ladder: ladderSlot };
}
// Why Add to cart is not the suggested action (pure; null = it is): a stale scan, no usable input, an expected profit
// of zero or less, or no estimate at all. Never a guess: each reason says what is missing.
function buyAddWhy({ live, scanAge, okBoth, profit, sell, cut }) {
  if (!live) return `Not suggested: the scan is stale${scanAge ? ` (${scanAge})` : ""}, so these listings may be gone. Rescan before buying.`;
  if (!okBoth) return "Enter a quantity and a buy limit first.";
  if (profit !== null && profit !== undefined) return profit <= 0 ? "Not suggested: at this limit the expected profit after the AH cut is zero or less." : null;
  return "Not suggested: no profit estimate (" + (!(sell > 0) ? "no sell quote here" : cut === null || cut === undefined ? "this house's AH cut isn't known" : "nothing listed under your limit") + ").";
}
const QUALITY_NAME = ["Poor", "Common", "Uncommon", "Rare", "Epic", "Legendary"];
// The scanner's client-side filters (pure): rows of /api/items -> the rows that pass.
function scanFilter(rows, f) {
  const min = f.min ? parseMoney(f.min) : null, max = f.max ? parseMoney(f.max) : null;
  return rows.filter((r) => (f.quality === "" || f.quality === undefined || f.quality === null || (r.quality ?? 1) >= +f.quality)
    && (!f.live || r.live) && (!f.demand || r.demand_per_day != null)
    && (!(+f.conf > 0) || (r.confidence ?? 0) >= +f.conf)
    && (min === null || (r.current ?? r.avg_30d ?? -1) >= min) && (max === null || ((r.current ?? r.avg_30d) != null && (r.current ?? r.avg_30d) <= max)));
}
const SCAN_PAGE = 200;            // rows per request (the server builds each row's analysis)
route("auction", "Market Scanner", async () => {
  if (!state.market) return noMarket();
  const f = store.get("ah.filters", { quality: "", live: false, demand: false, conf: 0, min: "", max: "" });
  const input = h("input", { type: "search", placeholder: "Search item name or id", value: store.get("ah.q", ""), class: "w-220", "aria-label": "Search item name or id" });
  const out = h("div", {}, loading());
  const colSlot = h("span", {});
  const rail = h("div", { class: "scanner-rail" });
  const root = h("div", { class: "scanner" });
  let rows = [], more = false, selected = null, loadSeq = 0;
  const railPanels = () => [
    panel(["Biggest movers", info("Largest 7-day moves among items with current prices at this house.")], { id: "ah-movers", tabs: [
      { key: "up", label: "Rising", render: () => moversList(1) }, { key: "down", label: "Falling", render: () => moversList(-1) }] }),
    panel(["Newest deals", info("Deals found when new data arrived, for this house. Reading them here doesn't mark them seen.")], {}, lazy(async () => {
      const d = await api("/api/deals");
      const mine = (d.deals || []).filter((r) => !r.market_id || r.market_id === state.market).slice(0, 8);
      if (!mine.length) return emptyState("No deals at this house yet.");
      return [h("ul", { class: "feed" }, mine.map((r) => h("li", {}, h("span", { class: "feed-main" },
        r.item_key ? h("a", { href: "#/item/" + r.item_key, title: r.detail || "", onclick: (e) => { e.preventDefault(); openSide(String(r.item_key)); } }, r.title) : r.title),
        h("span", { class: "feed-side" }, age(r.created_at))))), h("p", { class: "note" }, h("a", { href: "#/alerts" }, "All alerts and deals"))];
    }))];
  const lazy = (load) => { const b = h("div", {}, loading()); load().then((k) => b.replaceChildren(...[].concat(k))).catch((e) => b.replaceChildren(errorBox(e))); return b; };
  const moversList = async (dir) => {
    const o = await api("/api/overview?" + mq());
    const list = (o.movers || []).filter((m) => dir * m.trend_7d > 0).sort((a, b) => dir * (b.trend_7d - a.trend_7d)).slice(0, 8);
    if (!list.length) return emptyState((o.movers || []).length ? `Nothing ${dir > 0 ? "rising" : "falling"} over 7 days.` : "Needs at least 3 days of history and a current scan.");
    return h("ul", { class: "feed" }, list.map((m) => h("li", {}, h("span", { class: "feed-main" },
      h("a", { href: "#/item/" + m.item_key, onclick: (e) => { e.preventDefault(); openSide(String(m.item_key)); } }, qname(m.name, m.quality, m.item_key))),
      h("span", { class: "feed-side" }, money(m.current), " ", trend(m.trend_7d)))));
  };
  function closeSide() {
    const was = selected;
    selected = null;
    root.classList.remove("has-side");
    rail.replaceChildren(...railPanels());
    for (const tr of out.querySelectorAll("tr.selected")) tr.classList.remove("selected");
    const back = was && [...out.querySelectorAll("tr.clickable")].find((tr) => tr.dataset.key === was);
    if (back) back.focus();
  }
  function openSide(key, tr) {
    selected = key;
    for (const x of out.querySelectorAll("tr.selected")) x.classList.remove("selected");
    if (tr) tr.classList.add("selected");
    root.classList.add("has-side");
    const p = itemSidePanel(key, closeSide);
    rail.replaceChildren(p);
    const t = p.querySelector(".side-title");
    if (t) t.focus({ preventScroll: true });
  }
  const draw = () => {
    store.set("ah.filters", f);
    const shown = scanFilter(rows, f);
    // flags every shown row carries are said once above the table, not on each row (Overhaul slice 3); a row's own
    // flags stay in its cell
    const codeOf = (x) => (typeof x === "string" ? x : x && x.code);
    const common = shown.length > 1 ? [...new Set((shown[0].flags || []).map(codeOf))].filter((c) => c && shown.every((r) => (r.flags || []).some((x) => codeOf(x) === c))) : [];
    const commonFlags = common.map((c) => (shown[0].flags || []).find((x) => codeOf(x) === c));
    const own = (r) => (r.flags || []).filter((x) => !common.includes(codeOf(x)));
    out.replaceChildren(
      commonFlags.length ? h("div", { class: "row gap-6 wrap sub m-0 flush-pad", "data-common-flags": common.join(" ") }, "Every row shown: ", flags(commonFlags)) : null,
      table([
      { key: "name", label: "Item", fixed: true, render: (r) => qname(r.name, r.quality, r.item_key) },
      { key: "current", label: "Current", num: true, render: (r) => money(r.current), tip: "Floor-weighted market value of the latest current scan; outliers removed" },
      { key: "avg_30d", label: "30d avg", num: true, prio: 3, render: (r) => money(r.avg_30d) },
      { key: "buy20_avg", label: "Buy 20", num: true, prio: 2, tip: "Average price per unit if you bought 20 right now from the cheapest listings", render: (r) => r.buy20_avg ? money(r.buy20_avg) : "n/a" },
      { key: "trend_7d", label: "7d", num: true, render: (r) => trend(r.trend_7d) },
      { key: "units", label: "Supply", num: true, prio: 3, render: (r) => staleNum(r.units, r) },
      { key: "demand_per_day", label: "Sells/day", num: true, prio: 2, tip: "Estimated units sold per day (see an item's page for the range and how sure it is)", render: (r) => rateCell(r.demand_per_day, r) },
      { key: "profit_potential", label: "Potential", prio: 2, render: (r) => r.profit_potential || "n/a" },
      { key: "confidence", label: "Conf.", num: true, render: (r) => conf(r.confidence) },
      { key: "observed_at", label: "Seen", prio: 3, render: (r) => fresh(r.observed_at) },
      { key: "flags", label: "Flags", wrap: true, prio: 2, sortVal: (r) => own(r).length, render: (r) => h("span", { "data-csv": (r.flags || []).map(codeOf).filter(Boolean).join(" ") }, flags(own(r))) }],
      shown, { id: "ah", pick: true, pickSlot: colSlot, pageSize: 250, hide: ["profit_potential"],
        rowClass: (r) => (String(r.item_key) === selected ? "selected" : ""),
        onRow: (r, tr) => { if (tr) tr.dataset.key = String(r.item_key); openSide(String(r.item_key), tr); },
        empty: rows.length ? "No loaded item passes these filters." : "No items match. Items appear after daily rollups of imported scans." }),
      // /api/items is a bare list (no top-level credits): the credits from the shown rows' kinds, once
      xsTableCredits(shown, null, { cls: "flush-pad" }),
      h("div", { class: "row between wrap flush-pad" },
        h("p", { class: "note m-0", role: "status" }, `${shown.length} of ${rows.length} loaded item(s) shown` + (more ? `; more at this house (most listed first)` : "") + ". Click a row for its depth and a buy plan."),
        more ? h("button", { type: "button", onclick: () => load(true) }, `Load ${SCAN_PAGE} more`) : null));
  };
  async function load(append) {
    const my = ++loadSeq;
    store.set("ah.q", input.value);
    if (!append) { rows = []; out.replaceChildren(loading()); }
    try {
      const got = await api("/api/items?" + mq(`&limit=${SCAN_PAGE}&offset=${append ? rows.length : 0}&q=` + encodeURIComponent(input.value)));
      if (my !== loadSeq) return;
      const have = new Set(rows.map((r) => r.item_key));
      rows = rows.concat(got.filter((r) => !have.has(r.item_key)));
      more = got.length >= SCAN_PAGE;
      draw();
    } catch (e) { if (my === loadSeq) out.replaceChildren(errorBox(e)); }
  }
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") load(false); });
  const sel = (opts, val, on, label) => { const s = h("select", { "aria-label": label }, opts.map(([v, t]) => h("option", { value: v, selected: String(v) === String(val) }, t))); s.addEventListener("change", () => on(s.value)); return s; };
  const check = (k, label, tip) => { const b = h("input", { type: "checkbox", checked: !!f[k] }); b.addEventListener("change", () => { f[k] = b.checked; draw(); }); return h("label", { title: tip }, b, label); };
  const price = (k, ph, label) => { const i = h("input", { type: "text", value: f[k] || "", placeholder: ph, class: "w-80", "aria-label": label });
    i.addEventListener("change", () => { const v = i.value.trim(); if (v && parseMoney(v) == null) { i.value = f[k] || ""; toast("Couldn't read " + v); return; } f[k] = v; draw(); }); return i; };
  rail.replaceChildren(...railPanels());
  load(false);
  // the list in a panel of its own, like every other list (Overhaul slice 3: UI debt)
  root.append(h("div", { class: "scanner-main" },
    filterBar(input, h("button", { type: "button", onclick: () => load(false) }, "Search"),
      field("Quality", sel([["", "any"]].concat(QUALITY_NAME.map((n, i) => [i, n + (i < 5 ? "+" : "")])), f.quality, (v) => { f.quality = v; draw(); }, "Minimum quality")),
      field("Confidence", sel([[0, "any"], [0.4, "0.40+ (Medium)"], [0.7, "0.70+ (High)"]], f.conf, (v) => { f.conf = +v; draw(); }, "Minimum confidence")),
      field("Price", h("span", { class: "row gap-4" }, price("min", "min", "Lowest price"), "–", price("max", "max", "Highest price")), "Current price (or the 30-day average when nothing is current), e.g. 50s or 2g"),
      check("live", " current prices only", "Hide items whose latest scan is older than the freshness window"),
      check("demand", " with a demand estimate", "Hide items with no sales estimate"),
      h("span", { class: "spacer" }), colSlot),
    panel(["Items at this house", info("One row per item: its current market value, 30-day average, what buying 20 costs now, the 7-day trend, units listed, estimated sales a day, confidence and how old the scan is. Click a row (or Enter) for its quote, depth and a buy plan.")], { class: "scanner-list", flush: true }, out),
    h("p", { class: "note" }, "* Demand is estimated, never observed directly. Prices older than the source's freshness window are shown as n/a, not as current.")), rail);
  return root;
});

// ── Umbral Market: one house's whole list from Umbral Market's hourly scan, with every field it publishes ────
// GET /api/umbral/market filters and sorts in the database (the list is 6,000-30,000 rows); this page only holds the
// controls. Observed: lowest price, units, auctions. Calculated: market value, median, 24 h change, spread, flip,
// vendor profit. Estimates (TradeSkillMaster's, relayed by Umbral): sold a day, sale rate, average sale, turnover,
// days of supply. Presets are starting points for the filters, not recommendations.
const UMB_SORTS = [["turnover", "Turnover a day (est.)"], ["sold_per_day", "Sold a day (est.)"], ["sale_rate", "Sale rate (est.)"], ["flip_net", "Flip, 1 unit"],
  ["spread_pct", "Floor under market %"], ["chg24", "24 h change"], ["minp", "Lowest price"], ["mkt", "Market value"], ["qty", "Units listed"], ["n", "Auctions"],
  ["days_of_supply", "Days of supply (est.)"], ["vendor_profit", "Vendor profit"], ["floor_value", "Listed value at floor"], ["ilvl", "Item level"], ["name", "Name"]];
const UMB_PRESETS = [
  ["all", "All items", {}],
  ["liquid", "Liquid", { has_sales: true, rate_min: "30", sold_min: "20", sort: "turnover", dir: "desc" }],
  ["discount", "Sniper", { spread_min: "20", has_sales: true, sort: "flip_net", dir: "desc" }],
  ["fav", "Favorites", { watch: true, sort: "name", dir: "asc" }],
  ["up", "Rising 24 h", { chg_min: "10", sort: "chg24", dir: "desc" }],
  ["down", "Falling 24 h", { chg_max: "-10", sort: "chg24", dir: "asc" }],
  ["scarce", "Under a day of supply", { supply_days_max: "1", has_sales: true, sort: "days_of_supply", dir: "asc" }],
  ["vendor", "Below vendor price", { below_vendor: true, sort: "vendor_profit", dir: "desc" }]];
const UMB_BLANK = { q: "", cls: "", sub: "", quality: "", req_min: "", req_max: "", ilvl_min: "", ilvl_max: "", watch: false, price_min: "", price_max: "", qty_min: "", n_min: "", chg_min: "", chg_max: "", rate_min: "",
  sold_min: "", spread_min: "", flip_min: "", supply_days_max: "", has_sales: false, below_vendor: false, variants: false, sort: "turnover", dir: "desc" };
const UMB_PAGE = 250;
function umbQuery(f, offset) {
  const p = new URLSearchParams({ market: state.market || "", limit: String(UMB_PAGE), offset: String(offset), sort: f.sort, dir: f.dir, history: "1" });
  const num = (v) => /^-?\d+(\.\d+)?$/.test(String(v));
  for (const k of ["q", "cls", "sub", "quality"]) if (f[k] !== "" && f[k] != null) p.set(k, f[k]);
  for (const k of ["qty_min", "n_min", "chg_min", "chg_max", "sold_min", "spread_min", "supply_days_max", "req_min", "req_max", "ilvl_min", "ilvl_max"]) if (num(f[k])) p.set(k, f[k]);
  if (num(f.rate_min)) p.set("rate_min", String(+f.rate_min / 100));      // shown as %
  for (const k of ["price_min", "price_max", "flip_min"]) if (f[k]) { const c = parseMoney(f[k]); if (c) p.set(k, String(c)); }
  for (const k of ["has_sales", "below_vendor", "variants", "watch"]) if (f[k]) p.set(k, "1");
  return p.toString();
}
const umbEst = (node, what) => h("span", { title: `Estimate: ${what}. From TradeSkillMaster users' recorded sales, relayed by Umbral Market: a sample, not every sale.` }, node);
const umbNum = (v, d = 0) => v == null ? h("span", { class: "muted", "data-csv": "" }, "n/a") : (+v).toLocaleString(undefined, { maximumFractionDigits: d, minimumFractionDigits: d });
// gains and losses read apart (colour and the ▲ / ▼ of .up / .down)
const umbSigned = (v) => v == null ? umbNum(null) : h("span", { class: v < 0 ? "down" : v > 0 ? "up" : "" }, money(v));
// an estimate is not shown to the copper or to a tenth of a day at the extremes
const umbDays = (v) => v == null ? umbNum(null) : v < 0.1 ? h("span", { "data-csv": String(v) }, "<0.1") : v > 999 ? h("span", { "data-csv": String(v) }, ">999") : umbNum(v, 1);
const UMB_NUMERIC = ["qty_min", "n_min", "chg_min", "chg_max", "rate_min", "sold_min", "spread_min", "supply_days_max", "req_min", "req_max", "ilvl_min", "ilvl_max"];
// Stored daily market values as a small line: [[epoch day, lowest buyout, market value, units]]. A missing day breaks
// the line (a gap is never drawn through). Read with the row's 7 d and 30 d changes beside it.
function umbSpark(pts, name, live) {
  // the live market value as the line's last point (today), so its direction agrees with the 7 d / 30 d columns
  if (live != null && (pts || []).length) {
    const today = Math.floor(Date.now() / DAY_MS);
    pts = pts.filter((p) => p[0] < today).concat([[today, null, live, null]]);
  }
  const NS = "http://www.w3.org/2000/svg";
  const el = (t, a) => { const e = document.createElementNS(NS, t); for (const [k, v] of Object.entries(a || {})) if (v !== null && v !== undefined) e.setAttribute(k, v); return e; };
  const ok = (pts || []).filter((p) => p[2] != null);
  if (ok.length < 2) return h("span", { class: "muted", "data-csv": "", title: "Fewer than two stored days of history for this item at this house" }, "n/a");
  const W = 64, H = 22, x0 = ok[0][0], x1 = ok[ok.length - 1][0], lo = Math.min(...ok.map((p) => p[2])), hi = Math.max(...ok.map((p) => p[2]));
  const X = (d) => 1 + (W - 2) * (x1 === x0 ? 0.5 : (d - x0) / (x1 - x0)), Y = (v) => H - 2 - (H - 4) * (hi === lo ? 0.5 : (v - lo) / (hi - lo));
  let path = "", prev = null;
  const dots = [];
  ok.forEach((p, i) => {
    const joined = prev != null && p[0] - prev <= 1;               // a missing day is a gap, as on the item chart
    const next = ok[i + 1];
    if (!joined && !(next && next[0] - p[0] <= 1)) dots.push(p);   // a point with no neighbour: a dot
    path += (joined ? "L" : "M") + X(p[0]).toFixed(1) + " " + Y(p[2]).toFixed(1); prev = p[0];
  });
  const first = ok[0][2], last = ok[ok.length - 1][2];
  const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, class: "umb-spark " + (last > first ? "up" : last < first ? "down" : ""), role: "img",
    "aria-label": `${name || "Item"}: market value over ${ok.length} stored day(s), from ${moneyText(first)} to ${moneyText(last)}, lowest ${moneyText(lo)}, highest ${moneyText(hi)}` });
  svg.append(el("path", { d: path, fill: "none", "stroke-width": "1.5", stroke: "currentColor", "stroke-linejoin": "round", "stroke-linecap": "round" }));
  for (const p of dots) svg.append(el("circle", { cx: X(p[0]).toFixed(1), cy: Y(p[2]).toFixed(1), r: "1.6", fill: "currentColor" }));
  return h("span", { "data-csv": "", title: `Market value, ${ok.length} stored day(s): ${moneyText(first)} → ${moneyText(last)} (low ${moneyText(lo)}, high ${moneyText(hi)}). Umbral Market's daily history; the last point is today's live market value.` }, svg);
}
const UMB_MONEY = ["price_min", "price_max", "flip_min"];
const umbBad = (k, v) => v !== "" && v != null && (UMB_NUMERIC.includes(k) ? !/^-?\d+(\.\d+)?$/.test(v) : UMB_MONEY.includes(k) ? !/^(\d+|\d+\.\d+\s*[gs]|(\d+\s*g)?\s*(\d+\s*s)?\s*(\d+\s*c)?)$/i.test(v) : false);
route("umbral", "Market list", async () => {
  if (!state.market) return noMarket();
  const f = { ...UMB_BLANK, ...store.get("umb.filters", {}) };
  const out = h("div", {}, loading());
  const head = h("div", {});
  const more = h("div", {});
  let rows = [], total = 0, meta = null, seq = 0, timer = null;
  const inputs = {};
  const later = () => { clearTimeout(timer); timer = setTimeout(() => load(false), 350); };
  // The filter bar is built ONCE: a reload never replaces a control, so focus and what is being typed stay put.
  const txt = (k, ph, label, cls = "w-80", tip) => {
    const i = h("input", { type: k === "q" ? "search" : "text", inputmode: UMB_NUMERIC.includes(k) ? "decimal" : "text", value: f[k] ?? "", placeholder: ph, class: cls, "aria-label": label, title: tip || label });
    const check = () => { const bad = umbBad(k, i.value.trim()); i.setAttribute("aria-invalid", bad ? "true" : "false"); i.title = bad ? `Not understood: ${UMB_MONEY.includes(k) ? "write an amount like 50s or 2g" : "write a number"}. This filter is not applied.` : (tip || label); return !bad; };
    i.addEventListener("input", () => { f[k] = i.value.trim(); if (check()) later(); });
    check();
    inputs[k] = i;
    return i;
  };
  const chk = (k, label, tip) => { const b = h("input", { type: "checkbox", checked: !!f[k] }); b.addEventListener("change", () => { f[k] = b.checked; load(false); }); inputs[k] = b; return h("label", { title: tip }, b, " " + label); };
  const sel = (k, opts, label) => { const x = h("select", { "aria-label": label });
    const fill = (list) => x.replaceChildren(...list.map(([v, t]) => h("option", { value: v, selected: String(v) === String(f[k] ?? "") }, t)));
    fill(opts);
    x.fill = fill;
    x.addEventListener("change", () => { f[k] = x.value; if (k === "cls") { f.sub = ""; fillSub(); } load(false); });
    inputs[k] = x;
    return x; };
  // Umbral Market's quality boxes: f.quality is the ticked numbers, comma-separated ("" = all)
  const qBox = QUALITY_NAME.map((n, i) => { const b = h("input", { type: "checkbox", "data-q": String(i) });
    b.addEventListener("change", () => { f.quality = qBox.filter((x) => x.b.checked).map((x) => x.i).join(","); load(false); });
    return { b, i, n }; });
  const syncQual = () => { const on = String(f.quality || "").split(",").filter(Boolean); for (const x of qBox) x.b.checked = on.includes(String(x.i)); };
  // not inside field()'s <label> (a label in a label ticked "Poor" when the caption was clicked): a named group
  const qualBoxes = h("div", { class: "row gap-6 wrap ai-c", role: "group", "aria-labelledby": "umb-qual-cap", title: "Any of the ticked qualities; none ticked = all" },
    h("span", { id: "umb-qual-cap", class: "sub m-0" }, "Quality"), qBox.map((x) => h("label", { class: "q" + x.i }, x.b, " " + x.n)));
  const clsSel = sel("cls", [["", "any"]], "Item class");
  const subSel = sel("sub", [["", "any"]], "Item type");
  const subField = field("Type", subSel);
  let classesFilled = false;
  const fillSub = () => {
    const classes = (meta && meta.classes) || [];
    const subs = classes.filter((c) => !f.cls || c.cls === f.cls).map((c) => c.sub).filter((v, i, a) => v && a.indexOf(v) === i);
    subSel.fill([["", "any"]].concat(subs.map((c) => [c, c])));
    subField.hidden = !subs.length;
  };
  const fillClasses = () => {
    if (classesFilled || !meta) return;
    classesFilled = true;
    clsSel.fill([["", "any"]].concat([...new Set((meta.classes || []).map((c) => c.cls))].map((c) => [c, c])));
    fillSub();
  };
  const dirBtn = h("button", { type: "button", title: "Switch between highest first and lowest first", onclick: () => { f.dir = f.dir === "asc" ? "desc" : "asc"; syncBar(); load(false); } });
  const chips = UMB_PRESETS.map(([key, label, p]) => h("button", { type: "button", class: "chip", "data-preset": key, onclick: () => setAll({ ...UMB_BLANK, ...p }) }, label));
  // the controls take the filter values (a preset or Clear); focus stays where it is
  function setAll(next) {
    Object.assign(f, next);
    for (const [k, el] of Object.entries(inputs)) {
      if (el.type === "checkbox") el.checked = !!f[k];
      else if (el.tagName === "SELECT") { if (k === "sub") fillSub(); el.value = String(f[k] ?? ""); }
      else { el.value = f[k] ?? ""; el.setAttribute("aria-invalid", "false"); }
    }
    syncBar();
    load(false);
  }
  function syncBar() {
    syncQual();
    const active = (UMB_PRESETS.find(([, , p]) => Object.keys(UMB_BLANK).every((k) => String((k in p ? p[k] : UMB_BLANK[k])) === String(f[k]))) || [])[0];
    for (const c of chips) { const on = c.dataset.preset === active; c.classList.toggle("on", on); c.setAttribute("aria-pressed", on ? "true" : "false"); }
    dirBtn.textContent = f.dir === "asc" ? "↑ lowest first" : "↓ highest first";
    dirBtn.setAttribute("aria-label", f.dir === "asc" ? "Order: lowest first. Switch to highest first" : "Order: highest first. Switch to lowest first");
  }
  const clearBtn = () => h("button", { type: "button", onclick: () => setAll({ ...UMB_BLANK }) }, "Clear filters");
  const bar = h("div", {},
    h("div", { class: "row gap-6 wrap", role: "group", "aria-label": "Filter presets" }, chips),
    filterBar(txt("q", "Search name or item id", "Search name or item id", "w-220"),
      field("Class", clsSel), subField,
      qualBoxes,
      field("Required level", h("span", { class: "row gap-4" }, txt("req_min", "from", "Required level from", "w-60"), "–", txt("req_max", "to", "Required level to", "w-60"))),
      field("Item level", h("span", { class: "row gap-4" }, txt("ilvl_min", "from", "Item level from", "w-60"), "–", txt("ilvl_max", "to", "Item level to", "w-60"))),
      field("Lowest price", h("span", { class: "row gap-4" }, txt("price_min", "min", "Lowest price at least, e.g. 50s"), "–", txt("price_max", "max", "Lowest price at most, e.g. 2g")), "The lowest buyout, e.g. 50s or 2g"),
      field("Units ≥", txt("qty_min", "any", "Units listed at least", "w-60")),
      field("Auctions ≥", txt("n_min", "any", "Number of auctions at least", "w-60"))),
    filterBar(
      field("24 h change %", h("span", { class: "row gap-4" }, txt("chg_min", "min", "24 hour change of the market value at least, percent", "w-60"), "–", txt("chg_max", "max", "24 hour change at most, percent", "w-60"))),
      field("Sale rate ≥ %", txt("rate_min", "any", "TSM sale rate at least, percent (estimate)", "w-60"), "Estimate: share of posted auctions that sold (TradeSkillMaster, region)"),
      field("Sold a day ≥", txt("sold_min", "any", "TSM units sold a day at least (estimate)", "w-60"), "Estimate: units sold a day at this house (TradeSkillMaster, via Umbral Market)"),
      field("Floor under market ≥ %", txt("spread_min", "any", "Lowest price at least this far under the market value, percent", "w-60"), "How far the lowest price sits under the market value"),
      field("Flip ≥", txt("flip_min", "any", "Flip of one unit at least, e.g. 1g"), "Market value after the auction house cut, less the lowest price, for ONE unit"),
      field("Days of supply ≤", txt("supply_days_max", "any", "Days of supply at most (estimate)", "w-60"), "Estimate: units listed divided by units sold a day"),
      chk("has_sales", "with sales figures", "Only items TradeSkillMaster reports sales for"),
      chk("below_vendor", "below vendor price", "Lowest price under what a vendor pays (needs the item's vendor price from your game data)"),
      chk("watch", "favorites only", "Only the items on your watchlist at this house (add one with Watch on its page)"),
      chk("variants", "include variants", "Random-suffix and bonus variants are separate rows, never merged into the base item"),
      h("span", { class: "spacer" }),
      field("Sort", sel("sort", UMB_SORTS, "Sort the whole house by")), dirBtn, clearBtn()));
  subField.hidden = true;
  const EST = "Estimate from TradeSkillMaster users' recorded sales, relayed by Umbral Market: a sample, not every sale. ";
  const cols = [
    { key: "name", label: "Item", fixed: true, render: (r) => h("span", { "data-csv": (r.name || "Item " + r.item_key) + (r.variant ? " " + (r.sfx || "variant") : "") }, h("a", { href: "#/item/" + r.item_key }, qname(r.name, r.quality, r.item_key)), r.variant ? h("span", { class: "sub", title: "A variant of the item, listed apart from the base item" }, " " + (r.sfx || "variant")) : null,
      // this page is Umbral Market's data whatever the price source: its item link is always there (in Umbral mode
      // the page-wide observer adds it)
      !umbralMode() && /^https:\/\/umbralmarket\.com\//.test(r.url || "") ? h("a", { class: "umbral-item", href: r.url, target: "_blank", rel: "noopener noreferrer",
        title: "This item on Umbral Market (opens in a new tab)", "aria-label": `${r.name || "Item " + r.item_key} on Umbral Market` }) : null,
      r.ilvl != null || r.req ? h("span", { class: "sub umb-lv" }, [r.ilvl != null ? "Item level " + r.ilvl : null, r.req ? "Requires level " + r.req : null].filter(Boolean).join(" · ")) : null) },
    { key: "minp", label: "Buyout", num: true, tip: "Observed: the lowest buyout per unit in the latest scan. Under it: the buyout as a share of the market value (calculated).", render: (r) => { const m = money(r.minp); return h("span", { "data-csv": m && m.dataset && m.dataset.csv !== undefined ? m.dataset.csv : csvText(m) }, m,
      r.minp != null && r.mkt > 0 ? h("span", { class: "sub umb-lv" }, (100 * r.minp / r.mkt).toFixed(1) + "% of market") : null); } },
    { key: "mkt", label: fahMode() ? "10th pct" : "Market", num: true, tip: fahMode() ? "Observed by Forever AH: the 10th-percentile unit price of the house's listings (Flip ×1 resells at it)" : "Calculated by Umbral Market: the average price of the cheapest 15% of units listed", render: (r) => money(r.mkt) },
    { key: "my_scan", label: "Your scan", num: true, tip: "Observed: the lowest buyout in your own Auctionator scan (kept by the Gold Intel addon, imported on your save), with its age. Auctionator gives no quantity.",
      render: (r) => r.my_scan == null ? umbNum(null) : h("span", { "data-csv": csvText(money(r.my_scan)), title: "Your Auctionator scan, " + age(r.my_scan_at) }, money(r.my_scan), h("span", { class: "sub umb-lv" }, age(r.my_scan_at))) },
    { key: "med", label: "Median", num: true, prio: 3, tip: `${fahMode() ? "Observed by Forever AH" : "Calculated by Umbral Market"}: the median unit price`, render: (r) => money(r.med) },
    { key: "spread_pct", label: "Under mkt", num: true, prio: 2, tip: "Calculated: how far the lowest price sits under the market value", render: (r) => r.spread_pct == null ? umbNum(null) : umbNum(r.spread_pct, 1) + "%" },
    { key: "flip_net", label: "Flip ×1", num: true, tip: "Calculated: the market value after the auction house cut, less the lowest price, for ONE unit. No deposit and no chance of sale in it: open the item for those.", render: (r) => umbSigned(r.flip_net) },
    { key: "qty", label: "Units", num: true, tip: "Observed: units listed", render: (r) => umbNum(r.qty) },
    { key: "n", label: "Auctions", num: true, prio: 3, tip: "Observed: number of auctions", render: (r) => umbNum(r.n) },
    { key: "chg24", label: "24 h", num: true, tip: fahMode() ? "Calculated by Forever AH: change of the median over 24 hours" : "Calculated by Umbral Market: change of the market value over 24 hours", render: (r) => r.chg24 == null ? umbNum(null) : trend(r.chg24 / 100) },
    { key: "fah_low_gap_pct", label: "vs FAH", num: true, prio: 3, tip: "Cross-check (calculated): Umbral's lowest buyout against Forever AH's for the same house, + = Umbral higher. Marked when the lowest prices, or Umbral's market value against Forever AH's 10th-percentile price, differ by more than 15%.",
      render: (r) => r.fah_low_gap_pct == null ? umbNum(null) : h("span", { class: r.fah_agree === false ? "warn" : "", title: r.fah_agree === false ? "Umbral Market and Forever AH differ: check the auction house" : "Within 15% of Forever AH" }, (r.fah_low_gap_pct > 0 ? "+" : "") + r.fah_low_gap_pct + "%") },
    { key: "hist", label: "30 days", sortVal: (r) => { const ok = (r.hist || []).filter((p) => p[2] != null); return ok.length < 2 || !ok[0][2] ? null : ok[ok.length - 1][2] / ok[0][2]; }, tip: "Umbral Market's stored daily market value for the last 30 days at this house. A missing day is a gap.", render: (r) => umbSpark(r.hist, r.name, r.mkt) },
    { key: "chg7", label: "7 d", num: true, prio: 2, tip: "Calculated: the latest market value against the stored market value 7 days ago", render: (r) => r.chg7 == null ? umbNum(null) : trend(r.chg7 / 100) },
    { key: "chg30", label: "30 d", num: true, prio: 2, tip: "Calculated: the latest market value against the stored market value 30 days ago", render: (r) => r.chg30 == null ? umbNum(null) : trend(r.chg30 / 100) },
    { key: "sold_per_day", label: "Sold/day*", num: true, tip: EST + "Units sold a day at this house.", render: (r) => rateCell(r.sold_per_day, r, EST + "Units sold a day at this house.") },
    { key: "sale_rate", label: "Sale rate*", num: true, prio: 2, tip: EST + "Share of posted auctions that sold, region-wide.", render: (r) => umbEst(r.sale_rate == null ? umbNum(null) : pct(r.sale_rate), "share of posted auctions that sold, region-wide") },
    { key: "avg_sale", label: "Avg sale*", num: true, prio: 3, tip: EST + "Average sale price, region-wide.", render: (r) => umbEst(money(r.avg_sale), "average sale price, region-wide") },
    { key: "turnover", label: "Turnover*", num: true, prio: 2, tip: EST + "Sold a day × average sale price, rounded.", render: (r) => umbEst(r.turnover == null ? umbNum(null) : money(r.turnover, { compact: true }), "sold a day × average sale price") },
    { key: "days_of_supply", label: "Supply d*", num: true, prio: 2, tip: EST + "Units listed ÷ units sold a day.", render: (r) => umbEst(umbDays(r.days_of_supply), "units listed ÷ units sold a day") },
    { key: "vendor_profit", label: "Vendor +", num: true, prio: 3, tip: "Calculated: what a vendor pays, less the lowest price (shown only when the vendor pays more)", render: (r) => r.vendor_profit > 0 ? umbSigned(r.vendor_profit) : umbNum(null) },
    { key: "ilvl", label: "iLvl", num: true, prio: 3, render: (r) => umbNum(r.ilvl) },
    { key: "req", label: "Req", num: true, prio: 3, render: (r) => umbNum(r.req) }];
  const draw = (moreError) => {
    if (meta && !meta.house_items) {
      out.replaceChildren(fahMode() ? emptyState("No list from Forever AH for this house yet.", ["Forever AH is the price source: the list arrives with the next hourly download (about 15 requests per house, one a second). A house Forever AH doesn't list stays empty: Settings → Sync & sharing → Forever AH shows why."]) : emptyState(meta.enabled ? "No list from Umbral Market for this house yet." : "Umbral Market is off.", [meta.enabled
        ? "The list arrives with the next hourly download (at most one request per house an hour). Umbral Market covers Blizzard houses in the EU and US regions; a house not matched to one stays empty."
        : h("span", {}, "Turn on Umbral Market under ", h("a", { href: "#/settingssync" }, "Settings → Sync & sharing"), ", or make it the price source. Nothing is downloaded until then.")]));
      head.replaceChildren(); more.replaceChildren();
      return;
    }
    head.replaceChildren(meta && meta.stale ? staleState(`Stale: ${PROV()}'s newest scan of this house is from ${age(meta.scanned_at)}. Check the auction house before acting on these prices.`) : null);
    store.set("sort.umb", null);          // the Sort control orders the list: a header sort of the last view is not carried over
    const y = window.scrollY;
    out.replaceChildren(
      // no pager of its own: "Load more" adds rows under the ones shown
      table(cols, rows, { id: "umb", pick: true, limit: 100000, prioWide: true, hide: ["med", "n", "spread_pct", "avg_sale", "days_of_supply", "ilvl", "req"].concat(meta && meta.foreverah && meta.foreverah.n && !fahMode() ? [] : ["fah_low_gap_pct"]).concat(meta && meta.auctionator && meta.auctionator.n ? ["turnover"] : ["my_scan"]).concat(f.below_vendor ? [] : ["vendor_profit"]), empty: f.watch ? "Nothing from your watchlist at this house here. Add items with Watch on their page (search box, top)." : "No item at this house passes these filters." }),
      !rows.length ? h("div", { class: "row end flush-pad" }, clearBtn()) : null,
      xsCredits((meta && meta.credits || []).concat(meta && meta.foreverah && meta.foreverah.n ? [FAH_CREDIT] : []), { cls: "flush-pad" }));
    more.replaceChildren(
      h("div", { class: "row between wrap flush-pad" },
        h("p", { class: "note m-0", role: "status", "aria-live": "polite" }, `${rows.length.toLocaleString()} of ${total.toLocaleString()} matching item(s) shown, of ${(meta ? meta.house_items : 0).toLocaleString()} at this house. `,
          "Scan: ", fresh(meta && meta.scanned_at, 2), ". The Sort control orders the whole house; clicking a column header re-orders only the rows shown, until the next load."),
        rows.length < total ? h("button", { type: "button", "data-umb-more": "1", onclick: () => load(true) }, `Load ${Math.min(UMB_PAGE, total - rows.length)} more`) : null),
      moreError ? h("div", { class: "flush-pad", role: "alert" }, errorBox(moreError)) : null,
      h("p", { class: "note flush-pad" }, "* Estimates from TradeSkillMaster users' recorded sales, relayed by Umbral Market: a sample of the market, not every sale. ",
        fahMode() ? "Lowest price, 10th percentile, median, units and auctions are observed in Forever AH's hourly snapshot; the 24 h change is calculated by Forever AH. "
          : "Lowest price, units and auctions are observed in the scan; market value, median and 24 h change are calculated by Umbral Market. ",
        `Flip ×1 applies the ${meta ? Math.round(meta.cut * 100) : 5}% auction house cut and assumes a sale at the market value: it is not a promise of profit.`));
    window.scrollTo(0, y);
  };
  async function load(append) {
    const my = ++seq;
    store.set("umb.filters", f);
    if (!append) { rows = []; out.replaceChildren(loading()); more.replaceChildren(); }
    try {
      const got = await api("/api/umbral/market?" + umbQuery(f, append ? rows.length : 0));
      if (my !== seq) return;
      meta = got; total = got.total;
      rows = append ? rows.concat(got.rows) : got.rows;
      fillClasses();
      draw();
      if (append) { const b = more.querySelector("[data-umb-more]"); if (b) b.focus({ preventScroll: true }); }
    } catch (e) {
      if (my !== seq) return;
      if (append && rows.length) draw(e);        // the rows already shown stay; the button retries the same page
      else out.replaceChildren(errorBox(e), h("div", { class: "row end" }, h("button", { type: "button", onclick: () => load(false) }, "Try again")));
    }
  }
  syncBar();
  load(false);
  return h("div", { class: "grid" }, bar, head,
    panel([fahMode() ? "Forever AH: this house" : "Umbral Market: this house", info(fahMode() ? "Every item of this auction house from Forever AH's hourly snapshot (the price source). Use the presets as starting points, then tighten the filters. Each row's name opens Gold Intel's item page." : "Every item of this auction house from Umbral Market's hourly scan, with the fields it publishes. Use the presets as starting points, then tighten the filters. Each row's name opens Gold Intel's item page; the arrow beside it opens the item on Umbral Market.")], { flush: true }, out, more));
});

route("item", "Item market analysis", async (key) => {
  const d = await api("/api/items/" + encodeURIComponent(key) + "?" + mq("&days=365"));
  const a = d.analysis, m = d.meta || {};
  // the item's signals (one request): the Demand card's plain-sentence explanation and the estimates card below
  const sigP = itemSignalsReq(key);
  // AH depth ladder under the buy plan (the side panel's component): the latest scan's price levels, your buy limit
  // drawn as a line, the units your quantity takes marked
  const bp = buyPlanBlock(d, key, a.name || m.name, { max: 14, noWatch: true });
  const add = async (kind) => {
    try {
      if (kind === "watch") { await post("/api/watchlist", { market_id: state.market, item_key: key }); toast("Added to your watchlist"); return; }
      const hints = { below: "an amount, e.g. 12s 50c", pct_under_median: "a percent, e.g. 25%", supply_below: "a number of units, e.g. 5", cross: "an amount, e.g. 2g" };
      const v = await askBox("Price alert: " + (a.name || m.name || "item " + key), [
        { key: "direction", label: "Alert me when", value: "below", options: [["below", "the price is below…"], ["pct_under_median", "it's this far under its 30-day median…"], ["supply_below", "fewer than this many are listed…"], ["cross", "a cross-house flip from this house nets at least… (per unit)"]] },
        { key: "threshold", label: "Value", placeholder: "12s 50c · 25% · 5 · 2g", hint: "Below: an amount (12s 50c). Under median: a percent (25%). Listed: a number of units (5). Cross-house flip: the net per unit after the cut (2g); it only fires on prices under 3 hours old.",
          check: (t, all) => !String(t).trim() ? "Enter " + hints[all.direction] + "."
            : (all.direction === "below" || all.direction === "cross") && !parseMoney(t) ? "Couldn't read that amount. Use e.g. 1g 20s or 12000 (copper)."
            : all.direction === "pct_under_median" && !(/^\d+(\.\d+)?\s*%?$/.test(String(t).trim()) && +String(t).trim().replace(/\s*%$/, "") >= 1 && +String(t).trim().replace(/\s*%$/, "") <= 95) ? "Enter a percent from 1 to 95, e.g. 25%."
            : all.direction === "supply_below" && !/^\d+$/.test(String(t).trim()) ? "Enter a whole number of units, e.g. 5." : null }], "Save alert");
      if (!v) return;
      const t = v.threshold.trim();
      if (v.direction === "cross") {
        await post("/api/margin-alerts", { kind: "cross", market_id: state.market, target: key, floor: parseMoney(t) });
        toast("Margin alert saved: see Market Intelligence → Margin alerts");
        return;
      }
      const threshold = v.direction === "pct_under_median" ? (t.endsWith("%") ? t : t + "%") : t;
      await post("/api/alerts", { market_id: state.market, item_key: key, direction: v.direction, threshold });
      toast("Alert saved");
    } catch (e) { toast("Couldn't save: " + e.message); }
  };
  // Stage 5 (H4, D9): the verdict first (header, signal and its reason, the key numbers in one strip), then price
  // history beside the buy plan and depth ladder, then every other card in a collapsible section. Reordered only:
  // each card's content and numbers are as before.
  const salesCard = d.your_sales ? card(["Your sales (30 days)", info("From your auction mail (addon 0.7.0+).")],
    figs([["Sold", String(d.your_sales.sold)], ["Average price", money(d.your_sales.avg_unit)],
      ["Sell-through", d.your_sales.sell_through == null ? null : pct(d.your_sales.sell_through), null, { why: "No listing of it has ended yet" }], ["Received", money(d.your_sales.net)]])) : null;
  const pooledCard = d.pooled_scan ? card(["Newer price from other players", info(d.pooled_scan.note + ".")],
    figs([["Lowest price seen", money(d.pooled_scan.median_unit)],
      ["Range across players", d.pooled_scan.low_unit === d.pooled_scan.high_unit ? "—" : h("span", {}, money(d.pooled_scan.low_unit), " – ", money(d.pooled_scan.high_unit))],
      ["Units listed", String(d.pooled_scan.units)], ["Seen", d.pooled_scan.age_min + " min ago"]]),
    h("p", { class: "note" }, `${d.pooled_scan.contributors} player${d.pooled_scan.contributors === 1 ? "" : "s"}' addon scan${d.pooled_scan.contributors === 1 ? "" : "s"}, taken after Blizzard's last update of this house. A single player's scan can't be checked by anyone else: compare before you rely on it.`)) : null;
  const sharedCard = d.shared_sales ? card(["Shared sales (" + d.shared_sales.window_days + " days)", info(d.shared_sales.note + ". Only days when 2+ players who share sold it are shown.")],
    figs([["Sold by sharing players", String(d.shared_sales.units)], ["Per day (at least)", String(d.shared_sales.units_per_day)],
      ["Typical sale price", money(d.shared_sales.median_unit)], ["Days with sales", d.shared_sales.days_with_sales + " / " + d.shared_sales.window_days],
      ["Players (most in a day)", String(d.shared_sales.max_contributors)]])) : null;
  const deCard = !d.disenchant && d.disenchant_note ? card("Disenchants into", h("p", { class: "muted" }, d.disenchant_note.charAt(0).toUpperCase() + d.disenchant_note.slice(1) + "."))
    : d.disenchant ? card(["Disenchants into", info("What one disenchant of this item likely gives: each material's chance, how many when it comes and its expected value at this house's sell quote after the AH cut. Rates per item band (class, quality, item level): your own once you have " + "enough disenchants of that band (Disenchant Tracker), blended with typical below that, else typical (" + (d.disenchant.windows ? `Everloot's player-reported data, ${d.disenchant.windows} disenchants observed` : "Classic's disenchant table, built in; Forever may differ") + "). An average: one disenchant can give more or less.")],
      figs([["Expected, after the AH cut", money(d.disenchant.net), [d.disenchant.band, " ", DE.ratesTag(d.disenchant.rates)]], ["Before the cut", money(d.disenchant.value)]]),
      table([{ key: "name", label: "Material", render: (r) => h("a", { href: "#/item/" + r.item_id }, r.name || String(r.item_id)) },
        { key: "chance", label: "Chance", num: true, render: (r) => DE.chance(r) },
        { key: "lo", label: "Quantity", num: true, sortVal: (r) => r.lo || r.when || 0, render: (r) => DE.qty(r) || "?" },
        { key: "per", label: "Per disenchant", num: true, tip: "Average units per disenchant (chance × quantity)" },
        { key: "unit", label: "Price each", num: true, render: (r) => money(r.unit) },
        { key: "net_value", label: "Value (after cut)", num: true, render: (r) => money(r.net_value) }], d.disenchant.materials, { id: "demats", trust: true })) : null;
  const housesCard = (d.houses || []).length > 1 ? card(["At every house", info("This item at each house you have prices for. Flip: buy the cheapest listing here, sell at its usual (30-day median) price there, after that house's AH cut. An estimate: prices move, and you have to carry it there.")],
    table([{ key: "market_id", label: "House", render: (r) => h("span", {}, marketLabel(r.market_id), r.here ? h("span", { class: "pill" }, " here") : null) },
      { key: "current_min", label: "Cheapest", num: true, render: (r) => money(r.current_min) },
      { key: "median_30d", label: "Usual", num: true, render: (r) => money(r.median_30d) },
      { key: "units", label: "Listed", num: true },
      { key: "demand_per_day", label: "Sells/day", num: true, tip: "Estimated units sold per day (the item's page shows the range and how sure it is)", render: (r) => rateCell(r.demand_per_day, r) },
      { key: "flip_profit", label: "Flip from here", num: true, render: (r) => r.same_realm === false ? h("span", { class: "sub", title: "Another realm: items can't be moved there" }, "other realm") : r.flip_profit == null ? "" : h("span", { class: r.flip_profit > 0 ? "up" : "down" }, money(r.flip_profit), r.flip_roi != null ? ` (${pct(r.flip_roi)})` : "") },
      { key: "observed_at", label: "Seen", render: (r) => fresh(r.observed_at) }], d.houses, { id: "houses", trust: true }), xsTableCredits(d.houses, null)) : null;
  const n = (...xs) => xs.filter(Boolean).length;
  // Overhaul slice 2: one instrument. The quote (with the verdict), then the order ticket, the price chart (the main
  // stage) and the depth ladder; in the DOM in that order, so Tab goes quote -> ticket -> chart -> depth, while the grid
  // puts the chart on the left and the ticket over the ladder on the right. The key-figure strip and the sections follow.
  const page = h("div", { class: "grid item-page" });
  const showPlan = () => {
    const sec = page.querySelector("details[data-sec=sales]");
    if (!sec) return;
    sec.open = true; sec.setAttribute("open", "");
    const target = sec.querySelector("[data-post-card]") || sec;
    if (target.scrollIntoView) target.scrollIntoView({ block: "start", behavior: reducedMotion() ? "auto" : "smooth" });
    const t = target.querySelector && target.querySelector("h3");
    if (t) { t.setAttribute("tabindex", "-1"); t.focus({ preventScroll: true }); }
  };
  const ticket = panel(["Order ticket", info("Buy: how many and the most you pay each; the cost walks the listings of the latest scan, the profit is at the sell quote after the AH cut (deposits not included). Post: the best price to post what you hold. Estimates; the web app adds to the cart, the addon buys and posts.")],
    { id: "item-ticket", class: "item-ticket", tabs: [{ key: "buy", label: "Buy", render: () => bp.plan }, { key: "post", label: "Post", render: () => postTicket(d, { showPlan }) }] });
  const chart = panel([d.forecast ? "Price history and forecast" : "Price history", info("Daily: each day's market value as a line (a day without data is a gap, not a zero); thin bars are that day's lowest to highest listing, grey bars the units listed. Forecast: a Kalman filter fitted to this item's daily market values (model chosen per item); dashed = expected, shaded = 80% range, an estimate. Hourly: candles from complete Blizzard snapshots of this house (last 31 days); hollow = the price rose over the candle, filled = it fell. Measured values.")],
    { id: "item-chart", class: "item-chart", tabs: [
      { key: "daily", label: "Daily", render: () => [priceHistoryChart(d), d.forecast ? forecastNote(d.forecast) : null].filter(Boolean) },
      { key: "hourly", label: "Hourly candles", render: () => hourlyCandleBody(key) }]
        .concat(/^\d+$/.test(key) && ((state.status || {}).market_source || {}).lists ? [{ key: "umbral", label: "Umbral: houses & history", render: () => umbralItemBody(key) }] : [])
        .concat(/^\d+$/.test(key) && ((state.status || {}).foreverah || {}).on ? [{ key: "fah", label: "Forever AH", render: () => foreverAhItemBody(key) }] : []) });
  const depth = panel([a.live ? "AH depth" : "AH depth at the last scan", info("Each price level of the latest scan with the units listed at it, cheapest first, and the running total. The dashed line is your buy limit (set in the ticket): everything under it is what a buy at that limit can take.")],
    { class: "item-depth" }, staleNote(a), bp.ladder, d.listings.length ? h("div", { class: "sub" }, `${d.listings.length} price level(s) in the latest scan`) : null);
  page.append(...[
    quoteHeader(d, key, { name: a.name || m.name,
      actions: [h("span", { class: "q-sig" }, h("span", { class: "q-label" }, "Signal"), h("span", { class: "sig " + d.signal.signal, title: d.signal.rule }, d.signal.signal.replace("_", " "))),
        h("button", { type: "button", onclick: () => add("watch") }, "Watch"), h("button", { type: "button", onclick: () => add("alert"), title: "Below a price, a percent under the 30-day median, fewer than N listed, or a cross-house flip netting at least…" }, "Alert…"),
        h("button", { type: "button", title: "Copy this item's price here as text to paste (Discord, a note), with its age and the source's credit", onclick: () => copyPriceCard(key) }, "Copy price card")],
      verdict: h("p", { class: "note m-0 q-verdict", "data-item-verdict": "1" }, d.signal.explanation, " ", trustBadge(d.signal, { conf: d.signal.confidence, quote: d.sell_quote || null })) }),
    h("div", { class: "item-main" }, ticket, chart, depth),
    itemKeyStrip(d),
    itemSection("prices", "Price detail", "cost by quantity, best days and hours, weekly pattern",
      h("div", { class: "grid g2" },
        card([a.live ? "Cost by quantity" : "Cost by quantity at the last scan", info("What buying N units costs right now, walking the cheapest listings of the latest full scan. When that scan is older than the freshness window, it is what they cost then, not now.")],
          staleNote(a),
          d.depth ? table([{ key: "n", label: "Buy", render: (r) => r.n + " units" },
            { key: "avg", label: "Avg each", num: true, render: (r) => r.c ? money(r.c.avg) : "not enough listed" },
            { key: "total", label: "Total", num: true, render: (r) => r.c ? money(r.c.total) : "" },
            { key: "max", label: "Most expensive unit", num: true, render: (r) => r.c ? money(r.c.max_unit) : "" }],
            ["5", "20", "100"].map((n) => ({ n, c: d.depth[n] })), { id: "depth" }) : emptyState("Needs a current full scan."),
          d.depth ? h("div", { class: "sub" }, `${d.depth.available} units listed in total`) : null),
        card(["Best days to buy / sell", info("Average price per weekday compared with this item's average over the last 90 days (from daily market values).")], weekdayStrip(d.weekdays))),
      weeklyProfileCard(key),
      hoursCard("/api/items/" + encodeURIComponent(key) + "/hours", false)),
    itemSection("demand", "Demand", (a.demand.units_per_day === null ? "no estimate" : `${xsRateText(a.demand.units_per_day, { demand_external: xsKindOfEstimate(a.demand) }, " a day")} (estimate)`) + ", external sales",
      card(["Demand", info("Estimated units sold per day on this house, from comparing Blizzard snapshots: units bought out of stacks, listings gone before they could have expired (weighted for cancels), and listings posted and bought between snapshots. The range is where the true rate most likely is (80%). Trust: good = hourly snapshots over 1.5+ days; rough = snapshots several hours apart; poor = very little data. Buy and craft quantities are sized on the low end.")],
        a.demand.units_per_day === null ? h("div", { class: "sub" }, "Unavailable: " + a.demand.caveat) : [
          metric("Sold a day (estimate)", rateCell(a.demand.units_per_day, { demand_external: xsKindOfEstimate(a.demand) }, null, { lead: "~", unit: "/day" }), null, { flat: true }),
          h("div", { class: "sub" }, a.demand.lo80 != null ? `likely ${perDay(a.demand.lo80)}–${perDay(a.demand.hi80)} · ` : "", h("span", { class: "pill " + ({ good: "ok", rough: "warn", poor: "bad" }[a.demand.label] || "") }, a.demand.label || "?")),
          a.demand.coverage ? h("div", { class: "sub" }, `${a.demand.coverage.hours} h of snapshots (${a.demand.coverage.pairs} pairs, gaps ~${a.demand.coverage.avg_gap_h} h, longest ${a.demand.coverage.max_gap_h} h)`) : null,
          a.demand.certain_per_day != null ? h("div", { class: "sub" }, `certain (bought out of stacks) ${a.demand.certain_per_day}/day · cancels seen ${a.demand.cancels_per_day}/day${a.demand.cleared_price ? " · sold around " + moneyText(a.demand.cleared_price) : ""}`) : null,
          a.demand.method !== "lifecycle_v2" ? h("div", { class: "sub" }, a.demand.caveat) : null,
          xsDemandBits(a.demand, { before: true })],
        demandNoteSlot(sigP, { slow: false, noXs: true })),
      externalSalesCard(key, a.name || m.name)),
    itemSection("supply", "Supply and estimates", "supply in and out, borrowed-strength price, market impact" + (deCard ? ", disenchanting" : ""),
      itemSignals(key, sigP), deCard),
    n(housesCard, pooledCard, sharedCard) ? itemSection("houses", "Houses and other players", `${n(housesCard, pooledCard, sharedCard)} card${n(housesCard, pooledCard, sharedCard) === 1 ? "" : "s"}`,
      housesCard, pooledCard, sharedCard) : null,
    itemSection("sales", "Your sales and posting", d.post_price ? "your sales, best price to post" : "your sales",
      salesCard, mySalesCard(key),
      // no post price: say why instead of leaving the card out (UI review L2)
      d.post_price ? (() => { const pc = postPriceCard(d.post_price, d.sell_ratio); pc.setAttribute("data-post-card", "1"); return pc; })()
        : card("Best price to post", emptyState("No post price for this item here", !a.live
          ? "The latest scan of this item is not current: a post price needs today's listings. Scan the auction house in game, then /gi save."
          : a.demand.units_per_day === null ? "There is no sales estimate for it yet (see Demand): the price is chosen for gold a day, so it needs one."
          : "No price could be worked out from the current listings and the sales estimate."))),
    itemSection("observations", "Observations", `${a.flags.length} flag${a.flags.length === 1 ? "" : "s"}, ${d.listings.length} price level(s), ${(d.snapshots || []).length} snapshot(s)`,
      card("Flags", a.flags.length ? h("div", {}, ...a.flags.map((f) => h("div", {}, h("span", { class: "flag sev-" + f.severity, title: f.code, "data-flag": f.code }, flagWord(f.code)), " ", f.detail))) : h("div", { class: "sub" }, "No flags.")),
      h("div", { class: "grid g2" },
        card(a.live ? "Current listings (latest snapshot)" : "Listings at the last scan (not current)", staleNote(a), table([{ key: "unit", label: "Unit price", num: true, render: (r) => money(r.unit) }, { key: "quantity", label: "Qty", num: true }, { key: "listings", label: "Listings", num: true }], d.listings, { id: "listings", sort: { key: "unit", asc: true } })),
        card("Individual observations", table([{ key: "observed_at", label: "When", render: (r) => new Date(r.observed_at).toLocaleString(), sortVal: (r) => r.observed_at },
          { key: "source", label: "Source", render: (r) => SOURCE_LABEL[r.source] || r.source }, { key: "rows", label: "Rows", num: true }, { key: "units", label: "Units", num: true }, { key: "min_unit", label: "Min", num: true, render: (r) => money(r.min_unit) }], d.snapshots, { id: "snaps" }))))].filter(Boolean));
  return page;
});
// A collapsible section of the item page (decision D9): one summary line with what is inside; open or closed is
// remembered per section. The cards inside load as before (lazy cards fetch at once), so opening one is instant.
function itemSection(id, title, hint, ...kids) {
  const key = "item.sec." + id;
  const el = h("details", { class: "item-sec", "data-sec": id, open: store.get(key, false) ? true : null },
    h("summary", {}, h("span", { class: "item-sec-title" }, title), hint ? h("span", { class: "sub item-sec-hint" }, hint) : null),
    h("div", { class: "item-sec-body grid" }, ...kids.filter(Boolean)));
  el.addEventListener("toggle", () => store.set(key, !!el.open));
  return el;
}
// The item's key numbers in one strip (Stage 5): what buying costs and a sale fetches (with their trust), the market
// value now, the 30-day median, the cheapest listing, and trend and risk. The four tiles and two quote cards it
// replaces showed the same figures.
function itemKeyStrip(d) {
  const a = d.analysis;
  const cell = (label, value, sub, trust, tip) => h("div", { class: "stat", title: tip || null },
    h("div", { class: "stat-label" }, ...[].concat(label)), h("div", { class: "stat-value" }, value === null || value === undefined ? noData() : value),
    sub ? h("div", { class: "stat-sub" }, ...[].concat(sub)) : null, trust ? h("div", { class: "kpi-trust" }, trust) : null);
  const q = d.buy_quote || d.sell_quote;
  return h("div", { class: "stat-strip item-strip", "data-item-strip": "1" },
    q ? cell(["Buying it costs ", info("What buying it costs by the shared trust model: the live listings as they are (one or two listings far above the usual price ARE the price); when nothing is current, the higher of its median and the last price seen, flagged.")],
      money(d.buy_quote && d.buy_quote.value), (d.buy_quote && d.buy_quote.label) || "", trustBadge({}, { quote: d.buy_quote })) : null,
    q ? cell(["Selling it fetches ", info("What a sale is likely to fetch, before the AH cut: the live market value, guarded against a few high listings; when nothing is current, the lower of its median and the last price seen, flagged.")],
      [money(d.sell_quote && d.sell_quote.value), estTag()], (d.sell_quote && d.sell_quote.label) || "", trustBadge({}, { quote: d.sell_quote })) : null,
    cell("Current market value", money(a.market_value), a.live ? ["Source ", SOURCE_LABEL[a.source] || a.source, " · ", age(a.observed_at)] : "Stale or missing — not shown as current",
      trustBadge(a, { basis: a.live ? "live" : (a.hist_median_30d ? "median" : "none"), flags: a.live ? [] : ["stale"], quote: null })),
    cell("30-day median / avg", money(a.hist_median_30d), ["avg ", money(a.hist_avg_30d), ` · ${a.days_of_history} days`]),
    cell(a.live ? "Current min / median" : "Min / median at the last scan", money(a.current_min), ["median ", money(a.current_median), ` · ${a.listings ?? 0} listings, ${a.units ?? 0} units`, staleNote(a)]),
    cell(["Trend & risk ", info("Trends: OLS slope of daily log market value. Volatility: stdev of daily log returns (30d).")],
      ["7d ", trend(a.trends["7d"])], [" 14d ", trend(a.trends["14d"]), " · 30d ", trend(a.trends["30d"]), " · 60d ", trend(a.trends["60d"]),
        h("div", {}, `volatility ${a.volatility_30d === null ? "n/a" : a.volatility_30d.toFixed(3)} · deviation ${pct(a.deviation_from_avg, 1)} · confidence `, conf(a.confidence))]));
}

function forecastNote(f) {
  const b = f.backtest;
  const kind = f.model === "reversion"
    ? `Model: drifts back toward about ${moneyText(f.fair_value)}` + (f.half_life_days ? `, a gap halves in ~${f.half_life_days} day(s)` : "")
    : "Model: follows the current trend";
  const check = !b ? "Not enough history to check it yet."
    : `Checked on the last ${b.points} days: ${b.horizon_days}-day forecasts were off by ${b.mae_pct}% on average vs ${b.naive_mae_pct}% for "price stays the same"`
      + (b.skill < 1 ? ` (better).` : ` (no better: don't trade on it).`) + ` ${pct(b.coverage80)} of actual prices fell inside the 80% range.`;
  return h("p", { class: "note" }, `${kind}. 7 days ahead: ${moneyText(f.days[6]?.mid)} (80% range ${moneyText(f.days[6]?.lo)} to ${moneyText(f.days[6]?.hi)}). ${check}`);
}

// ── Swing trades (Kalman forecasts) ──────────────────────────────────────────
// Why the list is empty, in numbers: too little history (with the day results can start), or history
// that's long enough but no item passed every check (the funnel and near misses say which).
function swingStatus(d) {
  const hs = d.history;
  if (!hs) return null;
  if (hs.short) {
    return h("div", { class: "card swing-status" },
      h("b", {}, `Swing trades need at least ${hs.required_days} days of daily prices.`), " ",
      `This house has ${hs.house_days} day${hs.house_days === 1 ? "" : "s"}` + (hs.first_day ? ` (since ${UTC_DAY(hs.first_day)})` : "")
        + `; the most any item has is ${hs.item_days_max}. `
        + (hs.ready_on ? `First results are expected around ${UTC_DAY(hs.ready_on)}, if prices keep arriving every day.` : ""),
      h("div", { class: "sub" }, "The forecast is fitted on the older days and checked on the newest week before it may suggest a trade; with fewer days a random price wobble looks like a pattern."));
  }
  if (!d.opportunities.length) {
    return h("div", { class: "card swing-status" },
      h("b", {}, "Enough history; no item passed every check today."), " ",
      `The busiest item has ${hs.item_days_max} days of prices (${hs.required_days} needed). The steps below show how many items each check kept, and the near misses which check stopped them.`);
  }
  return null;
}

function swingMissDetail(r) {
  const p = [r.reason];
  if (r.skill != null) p.push(r.skill < 1 ? `forecast ${Math.round((1 - r.skill) * 100)}% better than naive` : `forecast ${Math.round((r.skill - 1) * 100)}% worse than naive`);
  if (r.buy_below != null) p.push(`buy ≤ ${moneyText(r.buy_below)}` + (r.cheapest != null ? `, cheapest ${moneyText(r.cheapest)}` : ""));
  if (r.prob_profit != null) p.push(`${pct(r.prob_profit)} chance of a profit`);
  if (r.roi != null) p.push(`${pct(r.roi)} return after deposit risk`);
  if (r.demand_per_day != null) p.push(xsRateText(r.demand_per_day, r));
  return p.join("; ");
}

route("swing", "Swing Trades", async () => {
  if (!state.market) return noMarket();
  const hz = h("select", {}, [1, 2, 3, 4, 5, 7].map((n) => h("option", { value: n, selected: n === store.get("swing.h", 3) }, n + (n === 1 ? " day" : " days"))));
  const out = h("div", {}, loading());
  async function load() {
    store.set("swing.h", +hz.value);
    out.replaceChildren(loading("Forecasting… (a few seconds the first time)"));
    try {
      const d = await api("/api/swing?" + mq("&horizon=" + hz.value));
      const bt = d.backtest;
      out.replaceChildren(
        bt ? h("div", { class: "metric-row" },
          metric(["Forecast accuracy (this house)", info("Walk-forward: each item's model was fitted on older days only, then its forecasts were scored on the most recent days against 'the price stays the same'.")], bt.skill < 1 ? `${Math.round((1 - bt.skill) * 100)}% better` : `${Math.round((bt.skill - 1) * 100)}% worse`, `than "price stays the same", ${d.horizon_days}-day forecasts, ${bt.points} checks`),
          metric("Items where it helps", `${bt.beats_naive} of ${bt.items}`, "only these can produce a trade below"),
          metric(["Range honesty", info("Share of actual prices that landed inside the forecast's 80% range. Near 80% means the ranges are about right; much lower means they're too narrow.")], pct(bt.coverage80), "of prices fell inside the 80% range")) : null,
        swingStatus(d),
        h("p", { class: "note" }, `${d.evaluated} busiest items forecast. A trade needs: at least ${d.rules.min_days ?? 21} days of daily prices, a forecast that beat "price stays the same" on this item's own recent days, at least ${pct(d.rules.min_prob)} chance of a profit after the ${pct(d.cut_rate)} AH cut, ${pct(d.rules.min_roi)} expected return, and enough sales to exit (you're assumed to capture ${pct(d.rules.capture)} of demand, or your measured share where known).`),
        (d.funnel || []).length ? card(["Checks, step by step", info("How many items are left after each check, in order. The page is working when these numbers are there, even if the last one is 0.")],
          ...d.funnel.map((r) => h("div", { class: "row swing-step between my-3" }, h("span", {}, r.step), h("span", { class: "pill" }, String(r.count))))) : null,
        (d.skipped || []).length ? card("Why items were skipped", ...d.skipped.map((r) => h("div", { class: "row between my-3" }, h("span", {}, r.reason), h("span", { class: "pill" }, String(r.count))))) : null,
        !d.opportunities.length && (d.near_misses || []).length ? card(["Near misses", info("The items that got furthest through the checks, and the check each one failed. Not trades: a reason to look again later.")],
          table([
            { key: "name", label: "Item", render: (r) => h("a", { href: "#/item/" + r.item_key }, qname(r.name, null, r.item_key)) },
            { key: "days", label: "Days of prices", num: true, render: (r) => `${r.days ?? "?"} / ${d.rules.min_days ?? 21}` },
            { key: "failed", label: "Failed check", render: (r) => r.failed },
            { key: "reason", label: "Details", render: (r) => swingMissDetail(r) }],
            d.near_misses, { id: "swing-near" })) : null,
        card(["Swing trades", estTag("estimates")], table([
          { key: "name", label: "Item", render: (r) => h("a", { href: "#/item/" + r.item_key }, qname(r.name, null, r.item_key)) },
          { key: "buy_below", label: "Buy ≤", num: true, render: (r) => money(r.buy_below) },
          { key: "units", label: "Units", num: true },
          { key: "cost", label: "Cost", num: true, render: (r) => money(r.cost) },
          { key: "expected_sell", label: `Sell in ${d.horizon_days}d (est.)`, num: true, render: (r) => money(r.expected_sell) },
          { key: "sell_lo", label: "80% range", render: (r) => h("span", {}, money(r.sell_lo), " – ", money(r.sell_hi)) },
          { key: "expected_profit", label: "Exp. profit", num: true, render: (r) => money(r.expected_profit) },
          { key: "prob_profit", label: "Chance of profit", num: true, render: (r) => pct(r.prob_profit) },
          { key: "model", label: "Model", render: (r) => r.model === "reversion" ? `reverts (½ in ${r.half_life_days ?? "?"}d)` : "trend" },
          { key: "skill", label: "Beat naive by", num: true, sortVal: (r) => 1 - r.backtest.skill, render: (r) => `${Math.round((1 - r.backtest.skill) * 100)}%` },
          { key: "data_as_of", label: "Data", render: (r) => fresh(r.data_as_of) },
          { key: "cart", label: "", render: (r) => Cart.button({ group: "swing", ...cartId(r.item_key), name: r.name, q: r.units, max: r.buy_below, from: houseOf(state.market), to: houseOf(state.market), sell: r.expected_sell, why: `sell in ${d.horizon_days}d`,
            price: r.avg_cost, ...(r.units ? { profit: r.expected_profit / r.units } : {}) }) }],
          d.opportunities, { id: "swing", trust: true, sort: { key: "expected_profit", asc: false },
            detail: (r) => `Buy up to ${r.units} at or below ${moneyText(r.buy_below)} (avg ${moneyText(r.avg_cost)}), list in ${d.horizon_days} day(s) near ${moneyText(r.expected_sell)}.\n`
              + `Chance the price then beats your cost after the AH cut: ${pct(r.prob_profit)} (model's own estimate).\n`
              + `Backtest on this item: ${r.backtest.horizon_days}-day forecasts off by ${r.backtest.mae_pct}% vs ${r.backtest.naive_mae_pct}% for "price stays the same", ${r.backtest.points} checks; ${pct(r.backtest.coverage80)} inside the 80% range.\n`
              + `Assumes you capture your share of sales (measured from your own auctions where known; otherwise assumed from the number of competing listings, 25% at most) of the low end of the estimated sales (${xsRateText(r.demand_per_day, r, " units/day")} in the middle).`,
            empty: d.history?.short ? `No swing trades yet: no item has ${d.history.required_days} days of daily prices (see above).`
              : "No swing trades right now. That's common: most items' prices are close to a random walk, and a trade only shows when the forecast has proven itself on that item. The checks above show where items dropped out." })),
        xsTableCredits((d.opportunities || []).concat(d.near_misses || []), d.credits),
        h("p", { class: "note" }, "Forecasts are estimates from past prices, never guarantees. A patch, a new player wave or one big seller can break any pattern."));
    } catch (e) { out.replaceChildren(errorBox(e)); }
  }
  hz.addEventListener("change", load);
  load();
  return h("div", {}, filterBar(h("label", {}, "Hold for ", hz)),
    h("p", { class: "note" }, "Buy now, sell a few days later: a Kalman filter forecasts each item's market value from its daily history, and only items where the forecast has beaten \"price stays the same\" on that item's recent days are shown."), out);
});

// ── Flip tracker: open positions and realised flips from your auction mail ──
// Flip/Craft Tracker: take units off an open position (used, disenchanted, given away...), with a reason
function removalCell(tracker, r, reasons, onDone) {
  const wrap = h("span");
  const open = () => {
    const qty = h("input", { type: "number", min: 1, max: r.qty, value: r.qty, class: "w-60", title: "How many" });
    const why = h("select", {}, Object.entries(reasons || {}).map(([k, l]) => h("option", { value: k }, l)));
    const val = h("input", { placeholder: "got back (opt.)", class: "w-110", title: "What you got back, if anything (e.g. 3s 50c): disenchant materials, vendor gold" });
    const save = h("button", { class: "primary", onclick: async () => {
      // only what is open can come off: the toast said the number typed (999) while 40 came off (TAB-APPC-010)
      const n = Number(qty.value);
      if (!Number.isInteger(n) || n < 1 || n > r.qty) { toast(`Enter a whole number from 1 to ${r.qty} (what's open).`); return; }
      try {
        await post("/api/tracker/remove", { tracker, item_id: r.item_id, quantity: n, reason: why.value, value: val.value.trim() });
        toast(`${n} × ${r.name || r.item_id} taken off the tracker`); onDone();
      } catch (e) { toast(e.message); }
    } }, "Remove");
    wrap.replaceChildren(h("span", { class: "row gap-4 nowrap-flex" }, qty, why, val, save,
      h("button", { onclick: () => wrap.replaceChildren(btn) }, "✕")));
  };
  const btn = h("button", { title: "Used it, disenchanted it, gave it away...: take it off your open positions", onclick: (e) => { e.stopPropagation(); open(); } }, "Remove…");
  wrap.append(btn);
  wrap.addEventListener("click", (e) => e.stopPropagation());
  return wrap;
}
function removedCard(d, onDone) {
  if (!(d.removed || []).length) return null;
  return card(["Removed by you", info("Units you took off the tracker (used, disenchanted, given away...). Cost = what those units cost you; result = what you got back minus that.")],
    table([{ key: "at", label: "When", sortVal: (r) => r.at, render: (r) => new Date(r.at).toLocaleDateString() },
      { key: "name", label: "Item", render: (r) => h("a", { href: "#/item/" + r.item_id }, r.name || String(r.item_id)) },
      { key: "qty", label: "Qty", num: true, render: (r) => r.qty < r.asked ? h("span", { title: `${r.asked} asked; only ${r.qty} were open` }, `${r.qty} *`) : String(r.qty) },
      { key: "reason", label: "Why", render: (r) => (d.reasons || {})[r.reason] || r.reason },
      { key: "cost", label: "Cost", num: true, render: (r) => money(r.cost) },
      { key: "value", label: "Got back", num: true, render: (r) => money(r.value) },
      { key: "result", label: "Result", num: true, render: (r) => r.result == null ? "" : h("span", { class: r.result >= 0 ? "up" : "down" }, money(r.result)) },
      { key: "note", label: "Note" },
      { key: "undo", label: "", render: (r) => h("button", { onclick: async () => { try { await post(`/api/tracker/remove/${r.removal_id}/undo`, {}); onDone(); } catch (e) { toast(e.message); } } }, "Undo") }],
      d.removed, { id: "removed-" + (d.recipes ? "craft" : "flip"), sort: { key: "at", asc: false } }));
}

route("tracker", "Flip Tracker", async () => {
  const days = h("select", {}, [14, 30, 60, 90].map((n) => h("option", { value: n, selected: n === store.get("tracker.days", 60) }, n + " days")));
  const out = h("div", {}, loading());
  async function load() {
    store.set("tracker.days", +days.value);
    out.replaceChildren(loading());
    try {
      const d = await api("/api/flip-tracker?days=" + days.value);
      const c = d.cross;
      if (!c.flips && !(d.flips || []).length && !(d.open || []).length && !(d.removed || []).length) {
        out.replaceChildren(card("How to start tracking flips",
          h("p", { class: "note" }, "Nothing tracked in the last " + days.value + " days yet. The Flip Tracker matches what you buy on the Auction House to what you later sell, so you see real profit per flip, not estimates:"),
          h("ol", { class: "note" },
            h("li", {}, "Update the addon (0.7.0+) and keep it on while you play."),
            h("li", {}, "Buy on the AH as usual: from the ", h("a", { href: "#/cart" }, "Cart"), ", ", h("a", { href: "#/cross" }, "Neutral ⇄ Faction"), " or ", h("a", { href: "#/flips" }, "Flipping"), " (any AH purchase counts)."),
            h("li", {}, "Post them, and open your mailbox in game after they sell: the sale mail is how a sale is matched to its purchase."),
            h("li", {}, "Save in game (/gi save or /reload). Bought-but-unsold items appear under Open; matched sales under Realised flips.")),
          h("p", { class: "sub" }, d.notes && d.notes.length ? d.notes.join(" · ") + "." : "")));
        return;
      }
      out.replaceChildren(
        h("div", { class: "grid g4" },
          card(["Realised (Neutral ⇄ Faction)", actTag(), info("Units you bought at one house and sold at another: what the sale paid after the cut, minus what you paid.")],
            h("div", { class: "kpi" }, money(c.profit)), h("div", { class: "sub" }, `${c.units} units in ${c.flips} sale(s) · ROI ${c.roi == null ? "n/a" : pct(c.roi)}`),
            // same-house resales are in the Realised flips table below: their total too (TAB-APPC-011)
            d.all && d.all.flips !== c.flips ? h("div", { class: "sub tracker-all" }, "All flips incl. same-house resales: ", money(d.all.profit),
              ` in ${d.all.flips} sale(s) · ${d.all.wins} made money`) : null),
          metric("Hit rate", c.flips ? pct(c.wins / c.flips) : "n/a", `${c.wins} of ${c.flips} made money · held ${c.avg_days_held ?? "n/a"} days on average`),
          metric(["Open positions", info("Bought, not sold yet: still in your bags, bank, mail or on the AH.")], money(d.open_cost), `${d.open.length} item(s) at cost`),
          metric(["If sold at the best house", estTag(), info("Usual (30-day median) price at the best other house after its cut, minus what you paid. An estimate.")], money(d.open_expected), "expected profit on what's open")),
        card(["Open: bought, not sold yet", info("Sell list: carry these to the house shown. Items you used or vendored drop off once the addon records your bags.")],
          table([{ key: "name", label: "Item", render: (r) => h("a", { href: "#/item/" + r.item_id }, r.name || String(r.item_id)) },
            { key: "qty", label: "Qty", num: true, render: (r) => h("span", { title: r.on_ah ? `${r.on_ah} on the AH now` : "" }, String(r.qty), r.on_ah ? " *" : "") },
            { key: "avg_cost", label: "Paid each", num: true, render: (r) => money(r.avg_cost) },
            { key: "bought_at", label: "Bought at", sortVal: (r) => r.bought_at.join(), render: (r) => r.bought_at.map(marketLabel).join(", ") },
            { key: "sell", label: "Sell at", sortVal: (r) => r.sell?.market_id, render: (r) => r.sell ? marketLabel(r.sell.market_id) : "no price elsewhere" },
            { key: "usual", label: "Usual there", num: true, sortVal: (r) => r.sell?.usual, render: (r) => money(r.sell?.usual) },
            { key: "cheapest", label: "Cheapest there now", num: true, sortVal: (r) => r.sell?.cheapest_now, render: (r) => money(r.sell?.cheapest_now) },
            { key: "expected_profit", label: "Expected profit (estimate)", num: true, render: (r) => r.expected_profit == null ? "" : h("span", { class: r.expected_profit >= 0 ? "up" : "down" }, money(r.expected_profit), estTag("est")) },
            { key: "days_held", label: "Days held", num: true },
            { key: "rm", label: "", render: (r) => removalCell("flip", r, d.reasons, load) }],
            d.open, { id: "trackopen", sort: { key: "expected_profit", asc: false }, empty: "Nothing open: everything you bought on the AH has been sold (or used)." }),
          h("p", { class: "note" }, "* some of it is on the Auction House now.")),
        card("Realised flips", table([
          { key: "sold", label: "Sold", sortVal: (r) => r.sold, render: (r) => new Date(r.sold).toLocaleDateString() },
          { key: "name", label: "Item", render: (r) => h("a", { href: "#/item/" + r.item_id }, r.name || String(r.item_id)) },
          { key: "kind", label: "Type", render: (r) => r.kind === "flip" ? "flip" : "resale" },
          { key: "route", label: "Route", sortVal: (r) => r.bought_at + r.sold_at, render: (r) => `${marketLabel(r.bought_at)} → ${marketLabel(r.sold_at)}` },
          { key: "qty", label: "Qty", num: true },
          { key: "cost", label: "Paid", num: true, render: (r) => money(r.cost) },
          { key: "proceeds", label: "Got (after cut)", num: true, render: (r) => money(r.proceeds) },
          { key: "profit", label: "Profit (actual)", num: true, render: (r) => h("span", { class: r.profit >= 0 ? "up" : "down" }, money(r.profit), actTag()) },
          { key: "roi", label: "ROI", num: true, render: (r) => r.roi == null ? "" : pct(r.roi) },
          { key: "days_held", label: "Days held", num: true }],
          d.flips, { id: "trackflips", total: d.all && d.all.flips, sort: { key: "sold", asc: false }, empty: "No sales matched to purchases yet. Open your mailbox in game after things sell." })),
        removedCard(d, load),
        h("p", { class: "note" }, d.notes.join(" · ") + "."));
    } catch (e) { out.replaceChildren(errorBox(e)); }
  }
  days.addEventListener("change", load);
  load();
  return h("div", { class: "grid" }, filterBar(h("label", {}, "Look back ", days)), out);
});

route("crafttracker", "Craft Tracker", async () => {
  const days = h("select", {}, [14, 30, 60, 90].map((n) => h("option", { value: n, selected: n === store.get("ctracker.days", 60) }, n + " days")));
  const out = h("div", {}, loading());
  const basis = (b) => !b.length ? "" : b.join(" + ");
  async function load() {
    store.set("ctracker.days", +days.value);
    out.replaceChildren(loading());
    try {
      const d = await api("/api/craft-tracker?days=" + days.value);
      const s = d.summary;
      if (!s.batches && !s.sales && !d.open.length) {
        // crafts before the look-back: say so, not "none recorded" (TAB-APPC-005)
        if (d.crafts_ever) { out.replaceChildren(emptyPanel(`No crafts or sales of crafted items in the last ${days.value} days, and nothing crafted is unsold. Pick a longer look-back to see older crafts.`)); return; }
        out.replaceChildren(emptyPanel("No crafts recorded yet. With the addon updated (0.10.1+), craft as usual: every craft of a recipe the addon knows (open each profession window once) is recorded. Save in game (or /reload) and they appear here, with what the materials cost and, once you open the sale mail, what they sold for."));
        return;
      }
      out.replaceChildren(
        h("div", { class: "grid g4" },
          metric(["Realised profit", actTag(), info("Sales of things you crafted (from your auction mail): what the sale paid after the cut, minus the materials those units used.")], money(s.profit), `${s.sold_units} sold in ${s.sales} sale(s) · ROI ${s.roi == null ? "n/a" : pct(s.roi)}`),
          metric("Crafted", String(s.crafts), `${s.batches} batch(es) · materials ${moneyText(s.material_cost)}${s.unknown_cost_batches ? ` · ${s.unknown_cost_batches} with unknown cost` : ""}`),
          metric(["Unsold stock", info("Crafted, not sold yet: in your bags, bank, mail or on the AH.")], money(d.open_cost), `${d.open.length} item(s) at material cost`),
          metric(["If sold at the best house", estTag(), info("Usual (30-day median) price at the best house after its cut, minus material cost. An estimate.")], money(d.open_expected), "expected profit on unsold stock")),
        card(["By recipe", info("Every recipe you crafted in this period: material cost, what sold, and the profit on what sold.")],
          table([{ key: "recipe", label: "Recipe" }, { key: "profession", label: "Profession" },
            { key: "crafts", label: "Crafts", num: true }, { key: "units", label: "Made", num: true },
            { key: "cost", label: "Materials", num: true, render: (r) => r.cost == null ? h("span", { class: "sub", title: "a material had no price" }, "unknown") : money(r.cost) },
            { key: "sold", label: "Sold", num: true }, { key: "revenue", label: "Got (after cut)", num: true, render: (r) => money(r.revenue) },
            { key: "profit", label: "Profit on sold (actual)", num: true, render: (r) => r.sold ? h("span", { class: r.profit >= 0 ? "up" : "down" }, money(r.profit), actTag()) : "" },
            { key: "roi", label: "ROI", num: true, render: (r) => r.roi == null ? "" : pct(r.roi) }],
            d.recipes, { id: "ctrecipes", sort: { key: "profit", asc: false } })),
        card(["Unsold stock", info("Sell list: what you crafted and still hold, where it's worth the most now.")],
          table([{ key: "name", label: "Item", render: (r) => h("a", { href: "#/item/" + r.item_id }, r.name || String(r.item_id)) },
            { key: "qty", label: "Qty", num: true, render: (r) => h("span", { title: r.on_ah ? `${r.on_ah} on the AH now` : "" }, String(r.qty), r.on_ah ? " *" : "") },
            { key: "avg_cost", label: "Cost each", num: true, render: (r) => r.avg_cost == null ? "unknown" : money(r.avg_cost) },
            { key: "sell", label: "Sell at", sortVal: (r) => r.sell?.market_id, render: (r) => r.sell ? marketLabel(r.sell.market_id) : "no price yet" },
            { key: "usual", label: "Usual there", num: true, sortVal: (r) => r.sell?.usual, render: (r) => money(r.sell?.usual) },
            { key: "expected_profit", label: "Expected profit (estimate)", num: true, render: (r) => r.expected_profit == null ? "" : h("span", { class: r.expected_profit >= 0 ? "up" : "down" }, money(r.expected_profit), estTag("est")) },
            { key: "oldest", label: "Crafted", sortVal: (r) => r.oldest, render: (r) => age(r.oldest) },
            { key: "rm", label: "", render: (r) => removalCell("craft", r, d.reasons, load) }],
            d.open, { id: "ctopen", sort: { key: "expected_profit", asc: false }, empty: "Nothing unsold: everything you crafted has sold (or was used)." }),
          h("p", { class: "note" }, "* some of it is on the Auction House now.")),
        card("Sales of your crafts", table([
          { key: "sold", label: "Sold", sortVal: (r) => r.sold, render: (r) => new Date(r.sold).toLocaleDateString() },
          { key: "name", label: "Item", render: (r) => h("a", { href: "#/item/" + r.item_id }, r.name || String(r.item_id)) },
          { key: "sold_at", label: "House", render: (r) => marketLabel(r.sold_at) },
          { key: "qty", label: "Qty", num: true },
          { key: "cost", label: "Materials", num: true, render: (r) => r.cost == null ? "unknown" : money(r.cost) },
          { key: "proceeds", label: "Got (after cut)", num: true, render: (r) => money(r.proceeds) },
          { key: "profit", label: "Profit", num: true, render: (r) => r.profit == null ? "" : h("span", { class: r.profit >= 0 ? "up" : "down" }, money(r.profit)) },
          { key: "roi", label: "ROI", num: true, render: (r) => r.roi == null ? "" : pct(r.roi) },
          { key: "days", label: "Days to sell", num: true }],
          d.sales, { id: "ctsales", sort: { key: "sold", asc: false }, empty: "No sales of crafted items yet. Open your mailbox in game after they sell." })),
        card("Craft log", table([
          { key: "at", label: "When", sortVal: (r) => r.at, render: (r) => new Date(r.at).toLocaleString() },
          { key: "recipe", label: "Recipe" }, { key: "character", label: "Character" },
          { key: "crafts", label: "Crafts", num: true }, { key: "units", label: "Made", num: true },
          { key: "cost", label: "Materials", num: true, render: (r) => r.cost == null ? h("span", { class: "sub" }, "unknown") : money(r.cost) },
          { key: "basis", label: "Priced from", sortVal: (r) => basis(r.basis), render: (r) => basis(r.basis) }],
          d.batches, { id: "ctlog", total: d.summary && d.summary.batches, sort: { key: "at", asc: false } })),
        removedCard(d, load),
        h("p", { class: "note" }, d.notes.join(" · ") + "."));
    } catch (e) { out.replaceChildren(errorBox(e)); }
  }
  days.addEventListener("change", load);
  load();
  return h("div", { class: "grid" }, filterBar(h("label", {}, "Look back ", days)), out);
});

// ── Disenchant Tracker: what your disenchants cost, gave and made (disenchanting/tracker.py) ─────
const DE_BASIS = { craft: "crafted", flip: "bought (Flip Tracker)", purchase: "your last AH buy", market: "market value then", unknown: "unknown" };
const deProfit = (v, est) => v == null ? h("span", { class: "sub" }, "n/a") : h("span", { class: v >= 0 ? "up" : "down" }, money(v), est ? estTag("est") : actTag());
const deMats = (mats) => (mats || []).map((m) => `${m.qty}× ${m.name || "item " + m.item_id}`).join(", ");
function deEmpty(days, filtered) {
  if (filtered) return emptyPanel("No disenchants match these filters in the last " + days + " days.");
  return card("How the Disenchant Tracker fills",
    h("p", { class: "note" }, "No disenchants recorded in the last " + days + " days yet. The addon records every disenchant you do, with the item and the materials it gave:"),
    h("ol", { class: "note" },
      h("li", {}, "Update the addon (0.14.0+). If you updated while the game was running, restart WoW once: a /reload doesn't load new addon files."),
      h("li", {}, "Disenchant in game as usual (from your bags; take the materials from the loot window)."),
      h("li", {}, "Save in game (/gi save or /reload). Each disenchant appears here with what the item cost you, the materials, and once you sell them (open the sale mail), what they sold for.")),
    h("p", { class: "sub" }, "Items you crafted or bought on the AH are taken off the Craft / Flip Tracker automatically when you disenchant them, so they're never counted twice."));
}
// "My disenchant rates": per band your rates next to typical, with the counts, a confidence note and which rates every
// disenchant value (tooltips, Item page, finder, planner, the game) uses (disenchanting/rates.py)
function deMyRates(mr) {
  if (!mr) return null;
  const onOff = mr.use_mine ? `on: your rates are used alone from ${mr.min_n} disenchants in a band, blended with typical below that`
    : "off: every disenchant value uses typical rates";
  const head = h("p", { class: "sub" }, "Use my disenchant rates: ", h("strong", {}, mr.use_mine ? "on" : "off"), ` (${onOff}; change it in `, h("a", { href: "#/settings" }, "Settings"), ").");
  if (!(mr.bands || []).length) return card(["My disenchant rates", info(mr.note)], head, emptyState(`No complete disenchant of a known item in the last ${mr.lookback_days} days yet. Typical rates (${mr.typical}) are used until you have some.`));
  const rate = (ch, lo, hi, per) => per == null ? h("span", { class: "sub" }, "—") : h("span", {}, DE.chance({ chance: ch }), " · ", DE.qty({ lo, hi }) || "?", h("span", { class: "sub" }, ` (${(+per).toFixed(2)}/DE)`));
  return card(["My disenchant rates", info(mr.note + " Each value: how often it came · how many when it came (average units per disenchant).")], head,
    table([
      { key: "label", label: "Band", render: (r) => [r.label, " ", h("span", { class: "sub" }, `(${r.n})`)] },
      { key: "used", label: "Used", render: (r) => DE.ratesTag({ source: r.used, label: r.used_label, n: r.n, weight: r.weight }) },
      { key: "name", label: "Material", render: (r) => r.name || String(r.item_id) },
      { key: "yours_per", label: "Yours", num: true, render: (r) => r.hits ? rate(r.yours_chance, r.yours_lo, r.yours_hi, r.yours_per) : h("span", { class: "sub" }, "never came") },
      { key: "typical_per", label: "Typical", num: true, render: (r) => rate(r.typical_chance, r.typical_lo, r.typical_hi, r.typical_per) },
      { key: "confidence", label: "Confidence", render: (r) => h("span", { class: "sub" }, r.confidence) }],
      mr.bands.flatMap((b) => b.mats.map((m) => ({ ...m, band: b.band, label: b.label, n: b.n, used: b.used, used_label: b.used_label, weight: b.weight, confidence: b.confidence }))),
      { id: "demyrates", sort: { key: "label", asc: true } }),
    h("p", { class: "note" }, `Typical: ${mr.typical}. Your rates: your complete disenchants of known items over the last ${mr.lookback_days} days. Averages, not guarantees: one disenchant can give more or less.`));
}
route("detracker", "Disenchant Tracker", async () => {
  const days = h("select", {}, [30, 60, 90].map((n) => h("option", { value: n, selected: n === store.get("detracker.days", 60) }, n + " days")));
  const who = h("select", { title: "Only this character's disenchants" }, h("option", { value: "" }, "All characters"));
  const basisSel = h("select", { title: "Only disenchants whose item cost comes from here" }, h("option", { value: "" }, "Any cost basis"),
    ...Object.entries(DE_BASIS).map(([k, l]) => h("option", { value: k }, l)));
  const search = h("input", { type: "search", placeholder: "Filter by item or material", class: "w-200", "aria-label": "Filter by item or material" });
  const out = h("div", {}, loading());
  let last = null;
  function render(d) {
    const s = d.summary, q = search.value.trim().toLowerCase();
    const filtered = !!(d.filters && (d.filters.character || d.filters.basis));
    if (!s.count) { out.replaceChildren(deEmpty(d.days, filtered), ...((d.my_rates && d.my_rates.bands || []).length ? [deMyRates(d.my_rates)] : [])); return; }
    const match = (name, mats) => !q || (name || "").toLowerCase().includes(q) || (mats || []).some((m) => (m.name || "").toLowerCase().includes(q));
    const items = d.items.filter((i) => match(i.name || "item not known", i.mats));
    const events = d.events.filter((e) => match(e.name || "item not known", e.mats));
    const priced = (d.bands || []).filter((b) => b.expected_per);
    const expTot = priced.reduce((a, b) => a + b.expected_per * b.n, 0), valTot = priced.reduce((a, b) => a + b.value_per * b.n, 0);
    const luck = expTot ? valTot / expTot : null;
    const w = d.windows || {};
    out.replaceChildren(
      h("div", { class: "grid g4" },
        metric(["Disenchanted", info("Disenchants the addon recorded, and what the items cost you (from the Craft / Flip Tracker, your last AH purchase, or their market value then: estimated).")], String(s.count), `cost ${moneyText(s.cost)}${s.cost_estimated ? ` · ${s.cost_estimated} estimated` : ""}${s.cost_unknown ? ` · ${s.cost_unknown} unknown` : ""}${s.item_unknown ? ` · ${s.item_unknown} item not known` : ""}`),
        metric(["Realised", actTag(), info("Materials you sold (your auction mail, after the cut), minus the cost share of what sold (by value). Actual.")], money(s.realised), ["profit ", deProfit(s.realised_profit), ` · ROI ${pct(s.realised_roi)}`]),
        card(["Projected", estTag(), info("Sold materials plus the unsold ones at the sell quote now after the AH cut, minus the whole cost. An estimate, not a guarantee: prices move and not everything sells.")],
          h("div", { class: "kpi" }, money(s.value)), h("div", { class: "sub" }, ["profit ", deProfit(s.projected_profit, true), ` · ROI ${pct(s.projected_roi)}`]),
          // unsold materials with no price count 0 in the projection: say so (TAB-APPC-009)
          s.unpriced ? h("div", { class: "sub de-partial warn", title: "Materials with no sell quote at this house count 0 in the projected value, profit and ROI." },
            `partial: ${s.unpriced} disenchant(s) have unsold materials with no price (counted as 0)`) : null),
        metric(["Luck vs typical", info("What your disenchants gave (valued at the quote now) against the disenchant table's average for the same items. 1.00× = typical; small samples swing a lot.")], luck == null ? "n/a" : luck.toFixed(2) + "×", `${priced.reduce((a, b) => a + b.n, 0)} disenchant(s) of known items · ${d.table}`)),
      card(["30 / 60 / 90 days", info("The same totals over each period. Realised = sold (actual); projected = sold + unsold at the quote now (estimate).")],
        table([{ key: "days", label: "Period", render: (r) => r.days + " days" },
          { key: "count", label: "Disenchants", num: true },
          { key: "cost", label: "Cost", num: true, render: (r) => money(r.cost) },
          { key: "realised", label: "Sold (actual)", num: true, render: (r) => money(r.realised) },
          { key: "projected", label: "Unsold (estimate)", num: true, render: (r) => r.unpriced ? h("span", { title: `${r.unpriced} disenchant(s) with unpriced materials: counted as 0` }, money(r.projected), " (partial)") : money(r.projected) },
          { key: "realised_profit", label: "Profit realised", num: true, render: (r) => deProfit(r.realised_profit) },
          { key: "realised_roi", label: "ROI realised", num: true, render: (r) => pct(r.realised_roi) },
          { key: "projected_profit", label: "Profit projected", num: true, render: (r) => deProfit(r.projected_profit, true) },
          { key: "projected_roi", label: "ROI projected", num: true, render: (r) => pct(r.projected_roi) }],
          Object.keys(w).map((k) => ({ days: +k, ...w[k] })), { id: "dewindows", sort: { key: "days", asc: true } })),
      card(["By item", info("Every item you disenchanted in this period. Cost basis: crafted (Craft Tracker), bought (Flip Tracker), your last AH buy, or the market value then (estimated).")],
        table([{ key: "name", label: "Item", render: (r) => r.item_id ? h("a", { href: "#/item/" + (r.item_key || r.item_id) }, r.name || String(r.item_id)) : h("span", { class: "sub", title: "The client didn't say which item the cast targeted; the materials still count" }, "item not known") },
          { key: "count", label: "Disenchants", num: true },
          { key: "cost", label: "Cost", num: true, render: (r) => r.cost_known ? h("span", { title: r.bases.map((b) => DE_BASIS[b] || b).join(", ") }, money(r.cost), r.cost_estimated ? estTag("est") : "") : h("span", { class: "sub" }, "unknown") },
          { key: "mats", label: "Materials", sortVal: (r) => deMats(r.mats), render: (r) => deMats(r.mats) },
          { key: "realised", label: "Sold (actual)", num: true, render: (r) => money(r.realised) },
          { key: "projected", label: "Unsold (estimate)", num: true, render: (r) => money(r.projected) },
          { key: "realised_profit", label: "Profit realised", num: true, render: (r) => deProfit(r.realised_profit) },
          { key: "realised_roi", label: "ROI realised", num: true, render: (r) => pct(r.realised_roi) },
          { key: "projected_profit", label: "Profit projected", num: true, render: (r) => deProfit(r.projected_profit, true) },
          { key: "projected_roi", label: "ROI projected", num: true, render: (r) => pct(r.projected_roi) }],
          items, { id: "deitems", sort: { key: "count", asc: false }, empty: "No item matches the filter." })),
      card(["Materials", info("What your disenchants gave: sold (actual, from your auction mail) and unsold, valued at the sell quote now after the cut (an estimate), with the quote's trust.")],
        table([{ key: "name", label: "Material", render: (r) => h("a", { href: "#/item/" + r.item_id }, r.name || String(r.item_id)) },
          trustCol({ label: "Quote trust" }),
          { key: "kind", label: "Kind", render: (r) => r.kind || "" },
          { key: "qty", label: "Received", num: true }, { key: "sold", label: "Sold", num: true },
          { key: "realised", label: "Got (actual)", num: true, render: (r) => money(r.realised) },
          { key: "unsold", label: "Unsold", num: true },
          { key: "net_unit", label: "Quote each (after cut)", num: true, render: (r) => money(r.net_unit) },
          { key: "projected", label: "Unsold value (estimate)", num: true, render: (r) => r.projected == null ? h("span", { class: "sub", title: "No price at this house" }, "no price") : h("span", {}, money(r.projected), estTag("est")) }],
          d.materials.filter((m) => match(m.name)), { id: "demats", sort: { key: "qty", asc: false } })),
      card(["Outcome rates vs typical", info(`Per disenchant band (item class, quality, item level): the units of each material you got per disenchant and how often it came, next to the table's average. Your rates count as "your rates" from ${d.min_band_n} complete disenchants in a band; below that they're shown for interest only.`)],
        (d.bands || []).length ? table([
          { key: "label", label: "Band", render: (r) => [r.label, " ", h("span", { class: "sub" }, `(${r.n}${r.enough ? ", your rates" : `, typical until ${d.min_band_n}`})`)] },
          { key: "name", label: "Material", render: (r) => r.name || String(r.item_id) },
          { key: "yours", label: "Yours / DE", num: true, render: (r) => r.yours.toFixed(2) },
          { key: "typical", label: "Typical / DE", num: true, render: (r) => r.typical == null ? "—" : r.typical.toFixed(2) },
          { key: "rate", label: "How often", num: true, render: (r) => pct(r.rate) },
          { key: "ratio", label: "Yours vs typical", num: true, render: (r) => r.ratio == null ? "" : h("span", { class: r.ratio >= 1 ? "up" : "down" }, r.ratio.toFixed(2) + "×") }],
          d.bands.flatMap((b) => b.mats.map((m) => ({ ...m, band: b.band, label: b.label, n: b.n, enough: b.enough }))),
          { id: "debands", sort: { key: "label", asc: true } }) : emptyState("No disenchant of a known item with its materials yet.")),
      deMyRates(d.my_rates),
      card(["Disenchant log", info("Each disenchant as the addon recorded it. 'loot window' / 'loot messages' says where the materials were read; incomplete = the game was reloaded before the loot was read.")],
        table([{ key: "at", label: "When", sortVal: (r) => r.at, render: (r) => new Date(r.at).toLocaleString() },
          { key: "character", label: "Character" },
          { key: "name", label: "Item", render: (r) => r.item_id ? (r.name || String(r.item_id)) : h("span", { class: "sub" }, "not known") },
          { key: "item_level", label: "Item level", num: true },
          { key: "mats", label: "Materials", sortVal: (r) => deMats(r.mats), render: (r) => r.mats.length ? deMats(r.mats) : h("span", { class: "sub" }, "none recorded") },
          { key: "cost", label: "Cost", num: true, render: (r) => r.cost == null ? h("span", { class: "sub" }, "unknown") : h("span", {}, money(r.cost), r.estimated_cost ? estTag("est") : "") },
          { key: "basis", label: "Cost from", render: (r) => DE_BASIS[r.basis] || r.basis },
          { key: "realised", label: "Sold (actual)", num: true, render: (r) => money(r.realised) },
          { key: "projected", label: "Unsold (estimate)", num: true, render: (r) => money(r.projected) },
          { key: "mats_source", label: "Read from", render: (r) => (r.mats_source === "loot" ? "loot window" : r.mats_source === "chat" ? "loot messages" : "—") + (r.complete ? "" : " (incomplete)") }],
          events, { id: "delog", sort: { key: "at", asc: false }, empty: "No disenchant matches the filter." }),
        d.events_total > d.events.length ? h("p", { class: "note" }, `The newest ${d.events.length} of ${d.events_total} are listed.`) : null),
      h("p", { class: "note" }, d.notes.join(" · ") + "."));
  }
  async function load() {
    store.set("detracker.days", +days.value);
    out.replaceChildren(loading());
    try {
      const qs = new URLSearchParams({ days: days.value });
      if (who.value) qs.set("character", who.value);
      if (basisSel.value) qs.set("basis", basisSel.value);
      const d = last = await api("/api/disenchant-tracker?" + qs.toString());
      const keep = who.value;
      who.replaceChildren(h("option", { value: "" }, "All characters"), ...(d.characters || []).map((n) => h("option", { value: n, selected: n === keep }, n)));
      render(d);
    } catch (e) { out.replaceChildren(errorBox(e)); }
  }
  days.addEventListener("change", load);
  who.addEventListener("change", load);
  basisSel.addEventListener("change", load);
  search.addEventListener("input", () => { if (last) render(last); });
  load();
  return h("div", { class: "grid" }, filterBar(h("label", {}, "Look back ", days), who, basisSel, search), out);
});

// ── Content events (raid unlocks, fishing tournament, Darkmoon Faire) ────────
const ESTIMATE_WORDS = "estimate, not a guarantee";
// small badge on Deals/Crafting rows whose item is in an upcoming raid event's playbook (GET .. event_flags)
function eventPill(flags, id) {
  const f = flags && id != null ? flags[String(id)] : null;
  if (!f) return null;
  const when = f.days > 0 ? `in ${f.days}d` : f.days === 0 ? "today" : "under way";
  return h("a", { href: "#/events/" + f.event_id, class: "pill", style: { textDecoration: "none" },
    title: `${f.event} ${when}: past raid releases put this ${f.role} in demand (${f.role === "consumable" && f.confidence ? f.confidence + " confidence; " : ""}${ESTIMATE_WORDS}). Click for the playbook.` }, "raid " + when);
}
const EVENT_CATS = { raid_consumables: "Raid consumables", consumable_mats: "Consumable materials", fishing_gear: "Fishing poles & lures", darkmoon_turnins: "Darkmoon turn-ins" };
const dayDate = (d) => new Date(d * 86400000).toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric", timeZone: "UTC" });
const offWords = (o) => o === 0 ? "on the day" : o < 0 ? `${-o} day${o === -1 ? "" : "s"} before` : `${o} day${o === 1 ? "" : "s"} after`;
route("events", "Content Events", async (eid) => {
  if (!state.market) return noMarket();
  const evs = await api("/api/events");
  // the URL's or the remembered event only while it still exists (a removed one left the page on "no such
  // event", TAB-APPA-003); otherwise the next upcoming one
  const known = (id) => (+id && evs.some((e) => e.event_id === +id) ? +id : 0);
  const pick = known(eid) || known(store.get("event", 0)) || (evs.find((e) => !e.recurs && e.day >= Math.floor(Date.now() / 86400000)) || evs[0] || {}).event_id;
  store.set("event", pick);
  const list = h("div", { class: "grid g3" }, ...evs.map((e) => h("a", { href: "#/events/" + e.event_id, class: "card" + (e.event_id === pick ? " selected" : ""), style: { textDecoration: "none" } },
    h("h3", {}, e.name), h("div", { class: "sub" }, e.recurs ? (e.recurs === "dmf" ? "monthly" : "weekly") : dayDate(e.day)),
    h("div", { class: "sub" }, (e.categories || "").split(",").map((c) => EVENT_CATS[c] || c).join(" · ")))));
  const rise = h("input", { type: "number", min: 0, max: 300, step: 5, value: store.get("event.rise", 20), class: "w-70" });
  const days = h("input", { type: "number", min: 1, max: 30, step: 1, value: store.get("event.days", 7), class: "w-60" });
  const out = h("div", {}, loading());
  async function load() {
    store.set("event.rise", +rise.value); store.set("event.days", +days.value);
    out.replaceChildren(loading());
    try {
      const [d, pb] = await Promise.all([api(`/api/events/${pick}/plan?` + mq(`&rise=${rise.value}&days=${days.value}`)),
        api(`/api/events/${pick}/playbook?` + mq()).catch((e) => ({ error: e }))]);
      out.replaceChildren(d.recurring ? recurringView(d) : h("div", {}, playbookView(pb, d), h("h3", { class: "mt-18" }, "Scenario: every item in the event's categories"), oneOffView(d)));
    } catch (e) { out.replaceChildren(errorBox(e)); }
  }
  function head(d) {
    const e = d.event;
    const when = d.recurring ? (d.next_day != null ? `Next: ${dayDate(d.next_day)} (${d.days_until === 0 ? "today" : "in " + d.days_until + " days"})` : "")
      : d.started ? `Started ${dayDate(e.day)}` : `${dayDate(e.day)} · in ${d.days_until} day${d.days_until === 1 ? "" : "s"}`;
    return h("div", {}, h("h2", { style: { margin: "6px 0" } }, e.name), h("div", { class: "sub" }, when),
      e.note ? h("p", { class: "note" }, e.note) : null, e.source ? h("div", { class: "sub" }, "Date source: " + e.source) : null);
  }
  function oneOffView(d) {
    if (d.started) {
      return h("div", {}, head(d),
        h("div", { class: "grid g3" }, ...Object.entries(d.categories).map(([k, c]) => card(EVENT_CATS[k] || k,
          h("div", { class: "kpi" }, c.median_change == null ? "n/a" : trend(c.median_change)), h("div", { class: "sub" }, `median change, ${c.measured_items} of ${c.items} items measured`)))),
        h("p", { class: "note" }, "Measured: median daily market value in the 7 days from the event vs the 7 days before. Use these numbers for the next event's scenario."),
        table([{ key: "name", label: "Item", render: (r) => h("a", { href: "#/item/" + r.item_id }, r.name || String(r.item_id)) },
          { key: "category", label: "Category", render: (r) => EVENT_CATS[r.category] || r.category },
          { key: "before", label: "Before", num: true, sortVal: (r) => r.measured?.before, render: (r) => money(r.measured?.before) },
          { key: "after", label: "After", num: true, sortVal: (r) => r.measured?.after, render: (r) => money(r.measured?.after) },
          { key: "change", label: "Change", num: true, sortVal: (r) => r.measured?.change ?? -9, render: (r) => r.measured ? trend(r.measured.change) : "n/a" }],
          d.items, { id: "evmeasured", sort: { key: "change", asc: false }, empty: "No items in these categories have prices at this house." }));
    }
    return h("div", {}, head(d),
      filterBar(h("label", {}, "If prices settle ", rise, "% above their usual level"), h("label", {}, " and I stock ", days, " days of sales"), h("button", { class: "primary", onclick: load }, "Update")),
      h("div", { class: "grid g3" },
        metric("Stock everything worth it", money(d.totals.cost), `${d.totals.items} items`),
        metric(["Profit in your scenario", estTag(), info("Only as good as the scenario: Forever has no earlier raid launch to learn the rise from. After the event this page shows what really happened.")], money(d.totals.profit), `if they settle ${Math.round(d.rise * 100)}% above usual`),
        card(["Break-even", info("The rise above the usual (30-day median) price needed just to cover what you pay now plus the AH cut. Low or negative = cheap now.")],
          h("div", { class: "sub" }, "sort the table by Break-even to find items you can buy below their usual price"))),
      table([{ key: "name", label: "Item", render: (r) => h("a", { href: "#/item/" + r.item_id }, r.name || String(r.item_id)) },
        { key: "category", label: "Category", render: (r) => EVENT_CATS[r.category] || r.category },
        { key: "avg_cost", label: "Buy now (avg)", num: true, render: (r) => money(r.avg_cost) },
        { key: "median_30d", label: "Usual", num: true, render: (r) => money(r.median_30d) },
        { key: "now_vs_usual", label: "Now vs usual", num: true, render: (r) => trend(r.now_vs_usual) },
        { key: "stock_units", label: "Stock", num: true, render: (r) => h("span", { title: r.stock_units < r.wanted_units ? `only ${r.stock_units} of ${r.wanted_units} listed` : `${xsRateText(r.demand_per_day, r)} × 25% × ${d.stock_days} days` }, String(r.stock_units)) },
        { key: "cost", label: "Cost", num: true, render: (r) => money(r.cost) },
        { key: "breakeven_rise", label: "Break-even", num: true, render: (r) => trend(r.breakeven_rise) },
        { key: "scenario_profit", label: "Profit (scenario)", num: true, render: (r) => money(r.scenario_profit) },
        { key: "demand_per_day", label: "Sells/day", num: true, tip: "Estimated units sold per day (the item's page shows the range and how sure it is)", render: (r) => rateCell(r.demand_per_day, r) },
        { key: "cart", label: "", render: (r) => r.stock_units ? Cart.button({ group: "event", id: r.item_id, name: r.name, q: r.stock_units, max: Math.ceil(r.avg_cost * 1.1), from: houseOf(state.market), to: houseOf(state.market), sell: r.scenario_price, why: String(d.event.name || "event").slice(0, 40), price: r.avg_cost }) : "" }],
        d.items, { id: "evplan", trust: true, sort: { key: "scenario_profit", asc: false }, empty: "No items in these categories with prices and sales at this house yet." }),
      xsTableCredits(d.items, d.credits),
      d.skipped.length ? h("div", { class: "sub" }, "Skipped: " + d.skipped.map((r) => `${r.reason} (${r.count})`).join(" · ")) : null,
      h("p", { class: "note" }, "Assumes: " + d.assumptions.join("; ") + "."));
  }
  // the event's playbook: what past raid releases put in demand, with this house's numbers (estimates)
  function playbookView(p, d) {
    if (!p || p.error) return p && p.error ? errorBox(p.error) : null;
    if (!p.playbooks.length) return h("p", { class: "note" }, "No playbook for this event: " + (p.why_empty || "") + ".");
    const src = (ids) => (ids || []).filter((k) => p.sources[k]).map((k, i) => h("span", {}, i ? ", " : "", h("a", { href: p.sources[k].url, target: "_blank", rel: "noopener noreferrer", title: p.sources[k].title + (p.sources[k].dated ? " (" + p.sources[k].dated + ")" : "") }, p.sources[k].publisher)));
    const hist = (ids) => (ids || []).filter((k) => p.history[k]).map((k) => h("div", { class: "sub" }, h("b", {}, p.history[k].release + ": "), p.history[k].summary,
      " ", h("i", {}, p.history[k].magnitude ? "Magnitude: " + p.history[k].magnitude + "." : "Spike reported, magnitude not quantified."), " Sources: ", ...src(p.history[k].sources)));
    const phaseWords = { early: "more than " + p.timing.stock_window_days + " days out: watch prices", stock: "stock-up window (last " + p.timing.stock_window_days + " days before launch)", launch: "launch window (first " + p.timing.sell_window_days + " days): sell into demand", after: "the launch window has passed" };
    const info0 = p.event_info;
    const roleP = (r) => h("span", { class: "pill " + (r.role === "material" ? "" : "good"), title: r.role === "material" ? "A material of the playbook's consumables" : "A consumable past releases put in demand" }, r.role === "material" ? "material" : "consumable");
    const confP = (r) => r.confidence ? h("span", { class: "pill " + (r.confidence === "high" ? "good" : r.confidence === "low" ? "warn" : ""), title: "How sure the playbook is that demand rises (not a price forecast): " + r.confidence }, r.confidence) : "";
    const held = (r) => r.held ? h("span", { title: `bags ${r.held.bags} · bank ${r.held.bank} · on your auctions ${r.held.auctions} (characters that trade at this house)` }, String(r.held.total)) : "";
    const xs = (v) => v == null ? "n/a" : "×" + v.toFixed(2);
    const measuredCell = (r) => r.measured ? h("span", { title: `${moneyText(r.measured.before)} → ${moneyText(r.measured.after)}; listed ${r.measured.units_before} → ${r.measured.units_after}` + (r.measured.sales_x != null ? `; sales/day ${r.measured.sales_before} → ${r.measured.sales_after}` : "") + ` (${r.measured.days_after} day(s) after)` }, xs(r.measured.price_x))
      : (r.learned || []).length ? h("span", { class: "sub", title: r.learned.map((l) => `${l.event} (${dayDate(l.day)}${l.this_house ? "" : ", another house"}): price ${xs(l.price_x)}, listed ${xs(l.supply_x)}` + (l.sales_x != null ? `, sales ${xs(l.sales_x)}` : "") + ` · ${l.basis}`).join("\n") }, "earlier: " + xs(r.learned[0].price_x)) : "";
    const detail = (r) => h("div", {},
      h("div", {}, h("b", {}, "Why: "), r.why || ""),
      r.used_in && r.used_in.length ? h("div", { class: "sub" }, "Used in: " + r.used_in.map((u) => `${u.name} (×${u.qty})`).join(", ")) : null,
      r.craft ? h("div", { class: "sub" }, `${r.craft.profession} recipe${r.craft.known ? " (one of your characters knows it)" : " (none of your characters is known to have it)"}`
        + (r.craft.missing.length ? ` · no price for ${r.craft.missing.length} material(s)` : "") + (r.craft.sell_basis ? ` · sell price: ${r.craft.sell_basis}` : "")) : null,
      ...(r.learned || []).map((l) => h("div", { class: "sub" }, `Measured at ${l.event} (${dayDate(l.day)}${l.this_house ? ", this house" : ", another house"}): price ${xs(l.price_x)} (${moneyText(l.before)} → ${moneyText(l.after)}), listed ${xs(l.supply_x)}` + (l.sales_x != null ? `, est. sales ${xs(l.sales_x)}` : "") + ` · ${l.basis}`)),
      ...hist(r.evidence),
      !(r.evidence || []).length ? h("div", { class: "sub" }, "No past release to learn from for this item: listed for its role (see the playbook's general evidence).") : null);
    const cols = [
      { key: "name", label: "Item", render: (r) => h("span", {}, h("a", { href: "#/item/" + r.item_id }, r.name || String(r.item_id)), " ", roleP(r), " ", confP(r)) },
      { key: "market_value", label: "Now", num: true, render: (r) => money(r.market_value) },
      { key: "median_30d", label: "30-day median", num: true, render: (r) => money(r.median_30d) },
      { key: "now_vs_usual", label: "Now vs usual", num: true, sortVal: (r) => r.now_vs_usual ?? -9, render: (r) => r.now_vs_usual == null ? "n/a" : trend(r.now_vs_usual) },
      { key: "units_listed", label: "Listed", num: true, tip: "Units listed at this house now (and days of supply at the estimated sales pace)", render: (r) => r.units_listed == null ? "" : h("span", { title: r.supply_days != null ? `${r.supply_days} days of supply at ${xsRateText(r.demand_per_day, r)}` : "" }, String(r.units_listed)) },
      { key: "held", label: "You hold", num: true, sortVal: (r) => r.held?.total ?? 0, render: held },
      { key: "craft", label: "Craft cost → sells for", num: true, tip: "Materials now (cheapest of vendor and AH) per item, and the sell price after the AH cut", sortVal: (r) => r.craft?.margin ?? -1e12,
        render: (r) => r.craft ? h("span", { title: r.craft.margin != null ? `margin ${moneyText(r.craft.margin)} per item` : "" }, money(r.craft.cost), " → ", money(r.craft.net)) : "" },
      { key: "actions", label: "Suggested (estimate)", tip: "Fixed rules on this house's prices (listed under the table): an estimate, not a guarantee", sortVal: (r) => (r.actions || []).map((a) => a.code).join(","), render: (r) => h("div", {}, ...(r.actions || []).map((a) => h("div", { class: a.code === "thin" || a.code === "no_price" ? "sub" : "" }, a.text))) },
      { key: "measured", label: p.started ? "Measured" : "Earlier events", num: true, tip: p.started ? "Median price in the 7 days from the event ÷ the 7 days before, at this house (this app's history)" : "What was measured for this item at earlier events (hover)", sortVal: (r) => r.measured?.price_x ?? r.learned?.[0]?.price_x ?? 0, render: measuredCell }];
    return h("div", {},
      card([`Playbook: what past raid releases put in demand`, estTag(ESTIMATE_WORDS), info("From data/event_playbook.json (version " + p.playbook_version + "): Classic 2019-2020, Season of Discovery, the Anniversary realms and Forever's pre-raid weeks, with sources. The prices, holdings and craft costs are this house's; the suggestions follow fixed rules (below). None of this is a guarantee.")],
        h("div", { class: "sub" }, `${p.started ? "Under way" : "In " + p.days_until + " day" + (p.days_until === 1 ? "" : "s")} · phase: ${phaseWords[p.phase] || p.phase}`),
        ...p.playbooks.map((pb) => h("div", { class: "mt-6" }, h("b", {}, pb.label), h("div", { class: "sub" }, pb.mechanic))),
        info0 ? h("ul", { class: "sub" }, ...info0.notes.map((n) => h("li", {}, n))) : null,
        info0 ? h("div", { class: "sub" }, `Date: ${info0.date} (${info0.status}). Sources: `, ...src(info0.sources.concat(info0.note_sources || []))) : null,
        h("div", { class: "sub" }, `Timing (${p.timing.basis.startsWith("assumption") ? "an assumption" : "from sources"}): ${p.timing.basis} Sources: `, ...src(p.timing.sources)),
        p.not_in_forever.length ? h("div", { class: "sub" }, "Classic raid consumables not in Forever's client data (left out): " + p.not_in_forever.join(", ") + ".") : null),
      h("div", { class: "grid g3" },
        metric("In the playbook", String(p.summary.consumables + p.summary.materials), `${p.summary.consumables} consumables, ${p.summary.materials} materials`),
        metric("You hold", String(p.summary.held_items), "of these items (bags, bank, your auctions)"),
        card(p.started ? "Measured so far" : "Measured at earlier events", h("div", { class: "kpi" }, p.summary.median_price_x == null ? "n/a" : xs(p.summary.median_price_x)),
          h("div", { class: "sub" }, p.started ? `median price change of ${p.summary.measured_items} item(s), from this app's history` : "after the event, this shows what really happened"))),
      table(cols, p.items, { id: "evplaybook", trust: true, detail, empty: "The playbook lists no items." }),
      xsTableCredits(p.items, p.credits),
      h("p", { class: "note" }, "Rules (estimates, not guarantees): " + (p.rules || []).join("; ") + "."));
  }
  function scheduleCard(sc) {
    const src = (ids) => (ids || []).filter((k) => sc.sources[k]).map((k, i) => h("span", {}, i ? ", " : "", h("a", { href: sc.sources[k].url, target: "_blank", rel: "noopener noreferrer", title: sc.sources[k].title }, sc.sources[k].publisher)));
    return card(["Announced Forever schedule", info("What has been announced, with sources. Windows without a date are not added as events: add one yourself (below) once a date is announced.")],
      table([{ key: "name", label: "What", wrap: "wide" }, { key: "when", label: "When" },
        { key: "status", label: "Status", render: (r) => h("span", { class: "pill " + (r.status === "confirmed" ? "good" : r.status.startsWith("reported") ? "warn" : "") }, r.status) },
        { key: "playbooks", label: "Playbook", wrap: true, render: (r) => (r.playbooks || []).map((k) => sc.playbooks[k]?.label.split(":")[0] || k).join(" + ") },
        { key: "sources", label: "Sources", wrap: true, prio: 3, render: (r) => h("span", {}, ...src(r.sources)) }], sc.schedule, { id: "evschedule" }));
  }
  function recurringView(d) {
    return h("div", {}, head(d),
      h("p", { class: "note" }, `Measured from past occurrences at this house: each item's daily price from ${d.window.before} days before ${d.window.after ? "to " + d.window.after + " days after " : "to the day of "}the event, relative to its usual level. Spread = from its cheapest day to its dearest day before the event, after the ${pct(d.cut_rate)} AH cut.`),
      table([{ key: "name", label: "Item", render: (r) => h("a", { href: "#/item/" + r.item_id }, r.name || String(r.item_id)) },
        { key: "category", label: "Category", render: (r) => EVENT_CATS[r.category] || r.category },
        { key: "market_value", label: "Now", num: true, render: (r) => money(r.market_value) },
        { key: "median_30d", label: "Usual", num: true, render: (r) => money(r.median_30d) },
        { key: "cycles", label: "Cycles", num: true, sortVal: (r) => r.profile?.cycles ?? 0, render: (r) => String(r.profile?.cycles ?? 0) },
        { key: "buy", label: "Cheapest", sortVal: (r) => r.profile?.buy_offset ?? 99, render: (r) => r.profile?.buy_offset != null ? offWords(r.profile.buy_offset) : "not enough cycles" },
        { key: "sell", label: "Dearest", sortVal: (r) => r.profile?.sell_offset ?? 99, render: (r) => r.profile?.sell_offset != null ? offWords(r.profile.sell_offset) : "" },
        { key: "net_spread", label: "Spread after cut", num: true, render: (r) => r.net_spread == null ? "" : trend(r.net_spread) },
        { key: "buy_on", label: "Next buy / sell", sortVal: (r) => r.buy_on ?? r.sell_on ?? 1e9, render: (r) => r.sell_on == null ? "" : (r.buy_on != null ? dayDate(r.buy_on) : "now") + " → " + dayDate(r.sell_on) }],
        d.items, { id: "evrec", trust: true, sort: { key: "net_spread", asc: false }, detail: (r) => r.profile && Object.keys(r.profile.offsets || {}).length
          ? "Average price vs usual by day:\n" + Object.entries(r.profile.offsets).map(([o, v]) => `${offWords(+o)}: ${pct(v - 1, 1)}`).join("\n") : "Needs at least 2 past occurrences with prices.",
          empty: "No items in these categories have prices at this house yet." }),
      h("p", { class: "note" }, "Assumes: " + d.assumptions.join("; ") + "."));
  }
  // add your own event
  const nm = h("input", { type: "text", placeholder: "e.g. Spring raids", class: "w-200" });
  const dt = h("input", { type: "date" });
  const wk = h("input", { type: "checkbox" });
  const cats = Object.entries(EVENT_CATS).map(([k, l]) => [k, h("input", { type: "checkbox", checked: k.startsWith("raid") || k === "consumable_mats" }), l]);
  const msg = h("span", { class: "note" });
  // a raid you add uses the general raid playbook; tick the resistance it needs once that's announced
  const RES_PB = [["fire_resistance", "fire"], ["nature_resistance", "nature"], ["frost_resistance", "frost"], ["shadow_resistance", "shadow"]];
  const res = RES_PB.map(([k, l]) => [k, h("input", { type: "checkbox" }), l]);
  const form = card("Add an event", h("form", { class: "inline", onsubmit: async (e) => {
    e.preventDefault();
    try {
      const raid = cats.some((c) => c[0] === "raid_consumables" && c[1].checked);
      if (!raid && res.some((x) => x[1].checked)) { msg.textContent = "A resistance playbook is for raids: tick Raid consumables too, or untick the resistance."; return; }
      const r = await post("/api/events", { name: nm.value, date: dt.value, weekly: wk.checked, categories: cats.filter((c) => c[1].checked).map((c) => c[0]),
        ...(raid && !wk.checked ? { playbooks: ["raid_general", ...res.filter((x) => x[1].checked).map((x) => x[0])] } : {}) });
      if (r && r.event_id) store.set("event", r.event_id);          // open the event just added
      location.hash = "#/events"; render();
    } catch (err) { msg.textContent = err.message; }
  } }, h("label", {}, "Name ", nm), h("label", {}, "Date ", dt), h("label", {}, wk, " repeats weekly"),
    ...cats.map((c) => h("label", {}, c[1], " " + c[2])),
    h("span", { class: "sub", title: "Playbooks from past releases: the general raid one, plus protection potions and their materials for the resistance you tick" }, "Resistance raid:"),
    ...res.map((x) => h("label", {}, x[1], " " + x[2])), h("button", { class: "primary" }, "Add"), msg),
    h("div", { class: "sub" }, "Events you add can be removed; the built-in ones (raid unlock, fishing tournament, Darkmoon Faire) stay."),
    ...evs.filter((e) => !e.key).map((e) => h("div", { class: "row" }, h("span", {}, `${e.name} (${dayDate(e.day)})`),
      h("button", { onclick: async () => {
        if (!await confirmBox(`Remove the event "${e.name}" (${dayDate(e.day)})?`, "Remove", { title: "Remove event" })) return;
        await saveControl(() => post(`/api/events/${e.event_id}/delete`, {}), { what: "remove event",
          ok: () => { if (+store.get("event", 0) === e.event_id) store.set("event", 0); location.hash = "#/events"; render(); }, set: () => render() });
      } }, "Remove"))));
  [rise, days].forEach((x) => x.addEventListener("change", load));
  load();
  const sched = h("div", {});
  api("/api/event-schedule").then((sc) => sched.replaceChildren(scheduleCard(sc))).catch((e) => sched.replaceChildren(errorBox(e)));
  return h("div", { class: "grid" }, list, out, sched, form);
});

function sniperCard() {
  const body = h("div", {}, loading());
  (async () => {
    const v = await api("/api/sniper-settings");
    const n = (x, w = 80) => h("input", { type: "number", value: x, style: { width: w + "px" } });
    const pctI = n(v.pct), roiI = n(v.roi), minI = h("input", { type: "text", value: fmtGold(v.min_profit), class: "w-90" });
    const chk = (on) => h("input", { type: "checkbox", checked: on !== false });
    const vend = chk(v.vendor), flip = chk(v.flip), res = chk(v.resale), snd = chk(v.sound);
    const msg = h("span", { class: "note" });
    body.replaceChildren(
      filterBar(
        h("label", {}, vend, " Vendor (a vendor pays more)"), h("label", {}, flip, " Flip to the other house"), h("label", {}, res, " Resale here"),
        h("label", { title: "Resale: how far under this house's usual price" }, "Resale under usual by ", pctI, "%"),
        h("label", {}, "Min return ", roiI, "%"), h("label", { title: "For the whole hit (up to 100 units of what's listed): cheap trade goods flip for copper a unit but by the stack" }, "Min profit per hit ", minI), h("label", {}, snd, " Sound")),
      h("div", { class: "row" }, h("button", { class: "primary", onclick: async () => {
        try {
          await post("/api/sniper-settings", { pct: +pctI.value, roi: +roiI.value, min_profit: parseMoney(minI.value), vendor: vend.checked, flip: flip.checked, resale: res.checked, sound: snd.checked });
          msg.textContent = "Saved. The addon applies them at your next /reload.";
        } catch (e) { msg.textContent = e.message; }
      } }, "Save sniper settings"), msg));
  })().catch((e) => body.replaceChildren(errorBox(e)));
  return card(["Sniper (the addon's Snipe tab)", info("What the sniper flags while you stand at the AH. Vendor: a vendor pays more than the listing. Flip: the other house (your faction's or Neutral) sells it for more after its cut. Resale: well under this house's usual price, and it sells here.")], body);
}

// ── Posting rules (the addon's Sell tab, Post next and Cancel next follow these) ─
route("posting", "Posting & Sniper Rules", async () => {
  const d = await api("/api/posting-rules");
  const rules = JSON.parse(JSON.stringify(d.rules));
  const msg = h("span", { class: "note" });
  const num = (v, w = 70) => h("input", { type: "number", value: v ?? "", style: { width: w + "px" } });
  // duration codes 1/2/3 -> hours from the app's one duration table (assumed until seen in game, GI-015)
  const dt = d.durations || { hours: { 1: 2, 2: 8, 3: 24 }, source: "assumed" };
  const durLabel = (c) => `${dt.hours[c] ?? dt.hours[String(c)]} h${dt.source === "assumed" ? " (assumed)" : ""}`;
  // on/off for a field; item and type rules also offer "same" (inherit)
  const tri = (v, partial) => h("select", {}, (partial ? [["", "same"]] : []).concat([["1", "on"], ["0", "off"]])
    .map(([k, l]) => h("option", { value: k, selected: (v === undefined || v === null ? "" : v ? "1" : "0") === k || (!partial && k === "1" && v === undefined) }, l)));
  function editor(r, partial) {
    const f = {
      min: num(r.min), normal: num(r.normal), max: num(r.max),
      mode: h("select", {}, (partial ? [["", "same"]] : []).concat([["match", "match the cheapest"], ["undercut", "one step under"]]).map(([v, l]) => h("option", { value: v, selected: (r.mode ?? "") === v }, l))),
      below: h("select", {}, (partial ? [["", "same"]] : []).concat([["hold", "hold"], ["min", "post at min"]]).map(([v, l]) => h("option", { value: v, selected: (r.below ?? "") === v }, l))),
      usual: h("select", {}, (partial ? [["", "same"]] : []).concat([["median", "the median"], ["resale", "its resale value"]]).map(([v, l]) => h("option", { value: v, selected: (r.usual ?? (partial ? "" : "median")) === v }, l))),
      keep: num(r.keep, 60), cap: num(r.cap, 60),
      dur: h("select", {}, (partial ? [["", "same"]] : []).concat([1, 2, 3].map((c) => [String(c), durLabel(c)])).map(([v, l]) => h("option", { value: v, selected: String(r.dur ?? "") === v }, l))),
      // item and type rules: same / on / off, so one item can be posted under a held type (TAB-APPB-012)
      hold: partial ? tri(r.hold, true) : h("input", { type: "checkbox", checked: !!r.hold }),
      max_expires: num(r.max_expires, 50),
      ignore_short: tri(r.ignore_short, partial), cost_floor: tri(r.cost_floor, partial),
    };
    // fields this editor shows; anything else in the loaded rule (copper amounts min_c/normal_c/max_c, a type or
    // item craft_floor) is kept as loaded on Save (TAB-APPB-011)
    const OWN = ["min", "normal", "max", "keep", "cap", "max_expires", "ignore_short", "cost_floor", "mode", "below", "usual", "dur", "hold"];
    const read = () => {
      const o = {};
      for (const [k, v] of Object.entries(r)) if (!OWN.includes(k) && (partial || k !== "craft_floor")) o[k] = v;
      for (const k of ["min", "normal", "max", "keep", "cap", "max_expires"]) if (f[k].value !== "") o[k] = +f[k].value;
      for (const k of ["ignore_short", "cost_floor"]) if (f[k].value !== "") o[k] = f[k].value === "1";
      for (const k of ["mode", "below", "usual"]) if (f[k].value) o[k] = f[k].value;
      if (f.dur.value) o.dur = +f.dur.value;
      if (partial) { if (f.hold.value !== "") o.hold = f.hold.value === "1"; } else if (f.hold.checked) o.hold = true;
      if (!partial) o.craft_floor = r.craft_floor !== false;
      return o;
    };
    const row = filterBar(
      h("label", { title: "What the percentages are of. The median: the 30-day median at that house (else its market value). Its resale value: what the app expects it to really sell for now (its sell quote: lower in a falling market; the median when there's no quote)." }, "Usual price ", f.usual),
      h("label", { title: "% of the usual price" }, "Min % ", f.min), h("label", {}, "Normal % ", f.normal), h("label", {}, "Max % ", f.max),
      h("label", {}, "Price ", f.mode), h("label", {}, "Under min ", f.below), h("label", { title: "leave this many in your bags" }, "Keep ", f.keep),
      h("label", { title: "post at most this many (0 = all)" }, "Post up to ", f.cap), h("label", {}, "Duration ", f.dur), partial ? h("label", { title: "Never post: same = what the type or default says; off posts this one even when its type is held" }, "Never post ", f.hold) : h("label", {}, f.hold, " never post"),
      h("label", { title: "Stop reposting an item after this many expiries in a row (no sale in between, last 14 days, all your characters). 0 = never stop. A sale resets it." }, "Stop after expiries ", f.max_expires),
      h("label", { title: "Ignore other sellers' auctions with under 30 minutes left when picking the price to match or undercut, and don't cancel over them: they expire before anyone buys yours." }, "Ignore expiring ", f.ignore_short),
      h("label", { title: "Never post below what you paid (Flip Tracker) or the materials (Craft Tracker), plus the AH cut and the deposit you paid before. Off = your override." }, "Cost floor ", f.cost_floor));
    const fixed = ["min", "normal", "max"].filter((k) => r[k + "_c"]).map((k) => k + " " + fmtGold(r[k + "_c"]));
    if (fixed.length) row.append(h("span", { class: "note", title: "Set outside this editor; kept when you save. A fixed amount is used instead of its %." }, "Fixed amounts (kept): " + fixed.join(", ")));
    return { row, read, fixed };
  }
  // The overrides (item types, single items) as one compact table (Stage 8, audit M6): a row per rule, a blank cell =
  // "same" (the default or the type), a click or Enter on the row opens its editor underneath. The editors are the
  // ones above and stay alive while folded, so Save reads exactly what it read before.
  const OV_COLS = [["usual", "Of", (v) => ({ median: "median", resale: "resale" })[v]], ["min", "Min", (v) => v + "%"], ["normal", "Normal", (v) => v + "%"], ["max", "Max", (v) => v + "%"],
    ["mode", "Price", (v) => ({ match: "match", undercut: "undercut" })[v]], ["below", "Under min", (v) => ({ hold: "hold", min: "post at min" })[v]], ["keep", "Keep", String], ["cap", "Post up to", String],
    ["dur", "Duration", (v) => durLabel(v)], ["hold", "Never post", (v) => v ? "on" : "off"], ["max_expires", "Stop after", String], ["ignore_short", "Ignore expiring", (v) => v ? "on" : "off"], ["cost_floor", "Cost floor", (v) => v ? "on" : "off"]];
  function overrideTable(entries, label, empty) {
    if (!entries.length) return emptyState(empty);
    const body = h("tbody");
    const cells = (e) => { const o = e.read(); return OV_COLS.map(([k, , f]) => h("td", { class: o[k] === undefined ? "ov-same" : "ov-set" }, o[k] === undefined ? "" : f(o[k]))); };
    for (const en of entries) {
      const tr = h("tr", { class: "clickable", tabindex: 0, "aria-expanded": "false", title: "Click (or Enter) to edit this rule" });
      const paint = () => tr.replaceChildren(h("th", { scope: "row" }, en.name, en.e.fixed && en.e.fixed.length ? h("span", { class: "sub" }, " · fixed amounts kept") : null), ...cells(en.e),
        h("td", { class: "ov-act" }, en.remove ? h("button", { type: "button", onclick: (ev) => { ev.stopPropagation(); en.remove(); } }, "Remove") : null));
      paint();
      const det = h("tr", { class: "ov-edit", hidden: true }, h("td", { colspan: OV_COLS.length + 2 }, en.e.row));
      en.e.row.addEventListener("change", paint); en.e.row.addEventListener("input", paint);
      const toggle = () => { const open = det.hasAttribute("hidden"); if (open) det.removeAttribute("hidden"); else det.setAttribute("hidden", ""); tr.setAttribute("aria-expanded", open ? "true" : "false"); };
      tr.addEventListener("click", (ev) => { if (!ev.target.closest || !ev.target.closest("a, button")) toggle(); });
      tr.addEventListener("keydown", (ev) => { if ((ev.key === "Enter" || ev.key === " ") && ev.target === tr) { ev.preventDefault(); toggle(); } });
      body.append(tr, det);
    }
    return h("div", { class: "table-wrap ov-wrap" }, h("table", { class: "ov-table", "aria-label": label },
      h("thead", {}, h("tr", {}, h("th", { scope: "col" }, "Rule"), ...OV_COLS.map(([, l]) => h("th", { scope: "col" }, l)), h("th", { scope: "col" }, ""))), body));
  }
  const def = editor(rules.default, false);
  const cls = Object.entries(d.classes).map(([id, label]) => ({ id, label, e: editor(rules.classes[id] || {}, true) }));
  const itemRows = h("div");
  const items = Object.entries(rules.items).map(([id, r]) => ({ id, e: editor(r, true) }));
  function paintItems() {
    itemRows.replaceChildren(overrideTable(items.map((it, i) => ({ name: h("a", { href: "#/item/" + it.id }, d.item_names[it.id] || "item " + it.id), e: it.e,
      remove: () => { items.splice(i, 1); paintItems(); } })), "Single-item posting rules", "No single-item rules. Add an item below to give it its own rule."));
  }
  paintItems();
  const addItem = (it) => {
    const id = String(+it.item_id);
    if (!(+id > 0)) return;
    if (it.name) d.item_names[id] = it.name;
    if (items.some((x) => x.id === id)) { toast((d.item_names[id] || "item " + id) + " already has a rule below"); return; }
    items.push({ id, e: editor({}, true) }); paintItems();
  };
  const newId = itemPicker(addItem, "add an item: type its name or id");
  async function save() {
    const out = { default: def.read(), classes: {}, items: {} };
    for (const c of cls) { const r = c.e.read(); if (Object.keys(r).length) out.classes[c.id] = r; }
    for (const it of items) { const r = it.e.read(); if (Object.keys(r).length) out.items[it.id] = r; }
    try { await post("/api/posting-rules", out); msg.textContent = "Saved. The addon picks them up at your next /reload (the app rewrites its data file)."; }
    catch (e) { msg.textContent = e.message; }
  }
  return h("div", { class: "grid" },
    h("p", { class: "note" }, "How the addon prices what you sell. On the Auction House, the Sell tab lists your bags with these prices; Post next posts one auction per press, Cancel next cancels one undercut auction per press. Each item: its own rule, else its type's rule, else the default. Floors always apply: a vendor's price + 1c and, if you craft it, its material cost. Posting v2: the cost floor (your buy or craft cost plus fees), stopping after N expiries in a row, and ignoring competitors about to expire can be turned off per type or item."),
    card(["Default", info("Min: never post below this % of the usual price; if the cheapest listing is lower you hold. Normal: the price when nobody else lists the item. Max: never above this. Match: post at the cheapest listing's price; on Forever the newest listing at a price sells first.")], def.row),
    card(["By item type", info("A blank cell is \"same\": the default rule above applies. Click a row (or press Enter on it) to edit that type's rule; Save rules below saves every rule at once.")],
      overrideTable(cls.map((c) => ({ name: c.label, e: c.e })), "Posting rules by item type", "No item types.")),
    sniperCard(),
    card("Single items", itemRows, h("div", { class: "row" }, newId, h("span", { class: "sub" }, "Pick an item from the list to add a rule for it (Enter picks the first match; a number adds that item id)."))),
    h("div", { class: "row" }, h("button", { class: "primary", onclick: save }, "Save rules"), msg));
});

function weekdayStrip(w) {
  if (!w || !w.available) return emptyState((w && w.note) || "Not enough history yet.");
  const max = Math.max(...w.relative.filter((v) => v !== null).map(Math.abs), 0.01);
  return h("div", {},
    h("div", { class: "weekdays" }, ...w.relative.map((v, i) => h("div", { class: "wd", title: v === null ? "no data" : `${w.labels[i]}: ${pct(v, 1)} vs average` },
      h("div", { class: "wd-bar " + (v === null ? "" : v < 0 ? "low" : "high"), style: { height: v === null ? "2px" : Math.max(3, Math.round(40 * Math.abs(v) / max)) + "px" } }),
      h("div", { class: "wd-l" }, w.labels[i]), h("div", { class: "wd-v" }, v === null ? "–" : pct(v, 1))))),
    h("div", { class: "sub" }, `Cheapest on ${w.labels[w.cheapest_day]}, dearest on ${w.labels[w.dearest_day]} · ${w.items > 1 ? w.items + " items, " : ""}${w.days} days of data. Patterns can change; small differences are noise.`));
}

// ── Hour of day (market/hours.py): relative price, supply and sales per hour in your time zone ──
// slotMin: minutes past the hour the buckets start at in a :30/:45 time zone (the answer's slot_minute, GB-198)
let slotMin = 0;
const hourLabel = (hh) => slotMin ? new Date(2000, 0, 1, hh, slotMin).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })
  : new Date(2000, 0, 1, hh).toLocaleTimeString([], { hour: "numeric" });
const tzQuery = () => {
  let tz = "";
  try { tz = Intl.DateTimeFormat().resolvedOptions().timeZone || ""; } catch { /* old browser: offset only */ }
  return (tz ? "&tz=" + encodeURIComponent(tz) : "") + "&tzoffset=" + (-new Date().getTimezoneOffset());
};
const signedPct = (v, d = 1) => v == null ? "n/a" : (v > 0 ? "+" : "") + pct(v, d);
// one strip of 24 bars; bars grow from the bottom, colour says below (low) / above (high) the day's level
function hourStrip(st, label, kind, marks = {}) {
  const vals = st.buckets.map((b) => b.rel);
  const max = Math.max(...vals.filter((v) => v !== null).map(Math.abs), 0.005);
  const H = kind === "price" ? 56 : 30;
  return h("div", { class: "mt-10" },
    h("div", { class: "sub" }, label),
    h("div", { class: "hours" + (st.reliable ? "" : " unsure"), style: { height: (H + 16) + "px" } }, ...st.buckets.map((b) => {
      const v = b.rel, m = marks[b.hour];
      const tip = `${hourLabel(b.hour)}: ` + (v === null ? `not enough data (${b.days} days)` :
        `${signedPct(v)} vs the day's level · ${b.days} days, ${b.snapshots} snapshots` + (b.spread != null ? ` · day-to-day spread ±${pct(b.spread, 1)}` : "")) + (m ? ` · ${m}` : "");
      return h("div", { class: "hr" + (m ? " mark" : ""), title: tip },
        h("div", { class: "hr-bar " + (v === null ? "" : kind === "price" ? (v < 0 ? "low" : "high") : kind), style: { height: v === null ? "2px" : Math.max(2, Math.round(H * Math.abs(v) / max)) + "px", opacity: v !== null && v < 0 && kind !== "price" ? 0.45 : 1 } }));
    })),
    h("div", { class: "hours-x" }, ...[0, 6, 12, 18, 23].map((hh) => h("span", { style: { left: (hh / 24 * 100 + 2) + "%" } }, hourLabel(hh)))),
    h("div", { class: "sub" }, st.reliable ? `Pattern beats chance (shuffle test p=${st.p}, ${st.confidence} confidence) · best to worst ${pct(st.effect, 1)}`
      : st.verdict + (st.p != null ? ` · shuffle test p=${st.p}` : "")));
}
function hourCallouts(d) {
  const b = d.best, at = (x) => hourLabel(x.hour);
  const items = [];
  if (b.buy) items.push(["Buy around", at(b.buy), `${signedPct(b.buy.rel)} vs the day's level · ${b.buy.days} days, ${b.buy.snapshots} snapshots`]);
  if (b.sell) items.push(["Sell around", at(b.sell), `${signedPct(b.sell.rel)} vs the day's level · ${b.sell.days} days, ${b.sell.snapshots} snapshots`]);
  if (b.most_supply) items.push(["Most listed", at(b.most_supply), `${signedPct(b.most_supply.rel, 0)} units · ${b.most_supply.days} days`]);
  if (b.least_supply) items.push(["Least competition", at(b.least_supply), `${signedPct(b.least_supply.rel, 0)} units · ${b.least_supply.days} days`]);
  if (b.busiest) items.push(["Most sales", at(b.busiest), `${signedPct(b.busiest.rel, 0)} sales/hour · ${b.busiest.days} days`]);
  if (!items.length) return h("p", { class: "note" }, "No reliable hour pattern: the differences between hours are within what chance gives. Buy or sell whenever suits you.");
  return figs(items);
}
function hoursCard(path, house) {
  const title = [house ? "Best hours (whole house)" : "Best hours to buy / sell",
    info((house ? "All items together: each of the most-listed items' hourly prices compared with its own level that day, then averaged weighted by units listed (no item over 5%). "
      : "This item's market value (cheapest 15% of units) at each hour of the day, compared with the median of the 24 hours around it, so a trend over the month doesn't count as an hour effect. ") +
      "Hours are in your time zone. From complete Blizzard snapshots (the last 30 days). A pattern is only claimed when it beats shuffling the hours within each day (99%). Supply = units listed; sales = estimated sales between snapshots at most 2 h apart.")];
  return lazyCard(title, async () => {
    const d = await api(path + "?" + mq(tzQuery()));
    slotMin = d.slot_minute || 0;
    if (!d.days) return emptyState("No hourly data yet: hours are collected from each Blizzard snapshot as it arrives (and the few days of snapshots still kept). " + (d.note || ""));
    const mk = {};
    if (d.best.buy) mk[d.best.buy.hour] = "cheapest hour";
    if (d.best.sell) mk[d.best.sell.hour] = "dearest hour";
    return [
      d.trust ? h("div", { class: "kpi-trust" }, trustBadge(d.trust, { why: "The confidence of the hour pattern itself: high with 14+ days behind the best and worst hours, medium with 7+, low below; 'no reliable pattern' rates 0.2." })) : null,
      hourCallouts(d),
      hourStrip(d.price, house ? "Price vs the day's level (all items)" : "Price vs the day's level", "price", mk),
      hourStrip(d.supply, "Units listed vs the day's level", "supply"),
      d.sales && d.sales.buckets.some((b) => b.rel !== null) ? hourStrip(d.sales, "Sales per hour vs the day's level (estimated)", "sales")
        : h("div", { class: "sub" }, "Sales by hour: not enough snapshot pairs at most 2 h apart yet (daily sales history has no hours)."),
      h("p", { class: "note" }, (d.available ? "" : "Not enough data yet: " + d.note + ". ") + "Basis: " + d.basis + "." +
        (d.sales_hours ? ` Sales: ${d.sales_hours} h of paired snapshots.` : "") + " Patterns can change; an estimate, not a promise.")];
  });
}

// ── 3. Market intelligence ───────────────────────────────────────────────────
route("intel", "Market Intelligence", async () => {
  if (!state.market) return noMarket();
  const [f, watch, alerts] = await Promise.all([api("/api/flips?" + mq("&strategy=balanced")), api("/api/watchlist"), api("/api/alerts")]);
  const order = { BUY_NOW: 0, SELL_NOW: 1, STOCKPILE: 2, HOLD: 3, AVOID: 4, WATCH: 5 };
  // WATCH = "no edge": hidden unless asked, so the actionable signals aren't buried under hundreds of them
  const showAll = store.get("intel.all", false);
  const sigRows = showAll ? f.signals : f.signals.filter((r) => r.signal !== "WATCH");
  const nWatch = f.signals.length - f.signals.filter((r) => r.signal !== "WATCH").length;
  const toggle = h("label", { class: "sub" }, h("input", { type: "checkbox", checked: showAll, onchange: (e) => { store.set("intel.all", e.target.checked); render(); } }), ` Show the ${nWatch} WATCH items (no edge)`);
  const reason = (f.rejection_reasons || [])[0];
  return h("div", { class: "grid" },
    card(["Signals", info("Each signal comes from an explicit rule; click a row for the explanation.")], toggle, !sigRows.length && !showAll ? h("p", { class: "note" }, `No buy, sell or stockpile signals right now${reason ? ` (most items: ${reason.reason})` : ""}.`) : null, table([
      { key: "signal", label: "Signal", sortVal: (r) => order[r.signal], render: (r) => h("span", { class: "sig " + r.signal }, r.signal.replace("_", " ")) },
      { key: "name", label: "Item", render: (r) => qname(r.name, null, r.item_key) },
      { key: "market_value", label: "Now", num: true, render: (r) => money(r.market_value) },
      { key: "median_30d", label: "30d median", num: true, render: (r) => money(r.median_30d) }], sigRows, { id: "signals", trust: true, sort: { key: "signal", asc: true }, detail: (r) => `${r.rule}: ${r.explanation}` })),
    h("div", { class: "grid g2" },
      card("Watchlist", table([{ key: "name", label: "Item", render: (r) => qname(r.name, null, r.item_key) }, { key: "value", label: "Now", num: true, render: (r) => money(r.value) },
        { key: "market_id", label: "House", render: (r) => r.market_id === state.market ? "" : marketLabel(r.market_id) },
        { key: "observed_at", label: "Seen", render: (r) => fresh(r.observed_at) },
        { key: "remove", label: "", render: (r) => h("button", { title: "Stop watching this item", "aria-label": "Remove " + (r.name || "item " + r.item_key) + " from the watchlist",
          onclick: async (e) => { e.stopPropagation(); try { await post("/api/watchlist/delete", { market_id: r.market_id, item_key: r.item_key }); toast("Removed from your watchlist"); render({ quiet: true }); } catch (err) { toast("Couldn't remove: " + err.message); } } }, "Remove") }],
        watch, { id: "watch", onRow: (r) => { location.hash = "#/item/" + r.item_key; }, empty: "Nothing watched yet. Open an item (search box, top) and press Watch." })),
      card("Price alerts", table([{ key: "name", label: "Item", render: (r) => qname(r.name, r.quality, r.item_key) },
        { key: "market_id", label: "House", prio: 2, render: (r) => r.market_id === state.market ? "" : marketLabel(r.market_id) },
        { key: "direction", label: "When", render: (r) => ({ below: "price below", above: "price above", pct_under_median: "under 30-day median by", supply_below: "fewer listed than" })[r.direction] || r.direction },
        { key: "threshold", label: "Threshold", num: true, render: (r) => r.direction === "pct_under_median" ? r.threshold + "%" : r.direction === "supply_below" ? String(r.threshold) : money(r.threshold) },
        { key: "data_live", label: "Data", tip: "An alert only fires on a current price. Waiting = the newest price here is too old to act on.",
          render: (r) => r.data_live ? h("span", { title: r.data_observed_at ? "Gold Intel's price from " + new Date(r.data_observed_at).toLocaleString() : "" }, "current")
            : h("span", { class: "warn", title: "Waiting: Gold Intel's own price for it here is not current" + (r.data_observed_at ? " (newest: " + new Date(r.data_observed_at).toLocaleString() + ")" : " (none yet)") + ". It fires once a current price arrives." }, "waiting") },
        { key: "last_triggered_at", label: "Last fired", render: (r) => r.last_triggered_at ? age(r.last_triggered_at) : "never" },
        { key: "alert_id", label: "", render: (r) => h("button", { "aria-label": "Delete this alert", onclick: async (e) => { e.stopPropagation(); try { await post(`/api/alerts/${r.alert_id}/delete`, {}); render({ quiet: true }); } catch (err) { toast("Couldn't delete: " + err.message); } } }, "Delete") }], alerts, { stickyLast: true, id: "alertlist", empty: "No alerts. Create one from an item page." }))),
    marginAlertsCard(),
    marketSignals(),
    hoursCard("/api/hours", true));
});

// A shareable price card (/api/embed/item, embeds.py): the item's price here with its age and the source's credit,
// copied as Markdown (Discord and most forums render it); the plain text if Markdown can't be copied.
async function copyPriceCard(key) {
  try {
    const c = await api("/api/embed/item?" + mq("&item=" + encodeURIComponent(key)));
    try { await navigator.clipboard.writeText(c.markdown); toast(c.json.stale ? "Copied (the price is over 3 hours old: the card says so)" : "Price card copied, with the source's credit"); }
    catch { await askBox("Price card", [{ key: "t", label: "Copy this text", value: c.text, multiline: true }], "Close"); }
  } catch (e) { toast("Couldn't make the card: " + e.message); }
}

// Margin alerts (alerts_margin.py): a cross-house flip or a craft whose net clears your floor. Each row says what the
// last check found and how old its prices were: an alert never fires on prices older than its limit.
const MARGIN_STATE = { fired: ["good", "fired"], under: ["", "under the floor"], stale: ["warn", "waiting: prices too old"], missing: ["warn", "nothing to price now"] };
function marginAlertsCard() {
  const body = h("div", {}, loading());
  let recipes = null;
  const load = async (note) => {
    let d;
    try { d = await api("/api/margin-alerts"); } catch (e) { body.replaceChildren(...retryBox(e, () => load())); return; }
    const cols = [
      { key: "name", label: "Alert", fixed: true, render: (r) => h("span", {}, r.kind === "cross" ? h("a", { href: "#/item/" + r.target }, r.name || "Item " + r.target) : (r.name || "Recipe " + r.target),
        h("div", { class: "sub" }, r.kind === "cross" ? "cross-house flip from " + marketLabel(r.market_id) : "craft, sold at " + marketLabel(r.market_id))) },
      { key: "floor", label: "Floor", num: true, tip: "Net per unit (flip) or profit per craft, after the cut", render: (r) => money(r.floor) },
      { key: "last_value", label: "Last check", num: true, render: (r) => r.last_value == null ? h("span", { class: "muted" }, r.last_check_at ? "n/a" : "not checked yet") : money(r.last_value) },
      { key: "last_state", label: "State", render: (r) => { const [c, t] = MARGIN_STATE[r.last_state] || ["muted", "not checked yet"]; return h("span", { class: c }, t); } },
      { key: "last_age_s", label: "Prices", tip: "Age of the oldest price behind the last check; the limit is the alert's maximum age", render: (r) => r.last_age_s == null ? umbNum(null) : h("span", { class: r.last_age_s > r.max_age_s ? "warn" : "" }, `${Math.round(r.last_age_s / 60)} min old (limit ${Math.round(r.max_age_s / 3600 * 10) / 10} h)`) },
      { key: "last_triggered_at", label: "Last fired", render: (r) => r.last_triggered_at ? age(r.last_triggered_at) : "never" },
      { key: "alert_id", label: "", render: (r) => h("button", { "aria-label": "Delete this margin alert", onclick: async (e) => { e.stopPropagation(); try { await post("/api/margin-alerts/delete", { alert_id: r.alert_id }); await load("Deleted."); const b = body.querySelector("[data-margin-add]"); if (b) b.focus(); } catch (err) { toast("Couldn't delete: " + err.message); } } }, "Delete") }];
    const add = h("button", { type: "button", "data-margin-add": "1" }, "Add a craft alert…");
    add.addEventListener("click", async () => {
      try { recipes = recipes || await api("/api/recipe-names"); } catch (e) { toast("Couldn't load your recipes: " + e.message); return; }
      const list = (Array.isArray(recipes) ? recipes : recipes.recipes || []).slice(0, 2000);
      if (!list.length) { toast("No recipes recorded yet: open your profession windows in game, then save."); return; }
      const v = await askBox("Craft margin alert", [
        { key: "recipe", label: "Recipe", value: String(list[0].recipe_id), options: list.map((r) => [String(r.recipe_id), r.name + (r.profession ? " (" + r.profession + ")" : "")]) },
        { key: "floor", label: "Profit at least", placeholder: "2g", hint: "Profit per craft after the cut, materials and the expected deposit loss.", check: (t) => parseMoney(t) ? null : "Enter an amount, e.g. 2g or 50s." },
        { key: "hours", label: "Prices no older than (hours)", value: "3", check: (t) => /^\d+(\.\d+)?$/.test(String(t).trim()) && +t > 0 && +t <= 168 ? null : "Enter hours from 0.1 to 168." }], "Save alert");
      if (!v) return;
      try { await post("/api/margin-alerts", { kind: "craft", market_id: state.market, target: v.recipe, floor: parseMoney(v.floor), max_age_h: +v.hours }); load("Saved."); }
      catch (e) { toast("Couldn't save: " + e.message); }
    });
    body.replaceChildren(
      h("div", { class: "row between wrap ai-c" }, h("p", { class: "note m-0", role: "status" }, note || ""), add),
      table(cols, d.alerts, { id: "margin-alerts", limit: 100, empty: "No margin alerts. On an item's page, Alert… → \"a cross-house flip from this house nets at least…\"; for a craft, use the button above." }),
      h("p", { class: "note" }, "Checked whenever new data arrives. An alert fires only when every price behind it is newer than its limit (3 hours unless you set another), and at most once a day. The net is an estimate after the cut, not a guaranteed profit."));
  };
  load();
  return card(["Margin alerts", info("Cross-house flips and crafts whose net clears your floor, on fresh prices only.")], body);
}

// ── Market signals (Intel page): shortage watch, supply flow, dips. All estimates, basis shown. ──
function lazyCard(title, load) {
  const body = h("div", {}, loading());
  load().then((kids) => body.replaceChildren(...[].concat(kids))).catch((e) => body.replaceChildren(errorBox(e)));
  return card(title, body);
}
const basisNote = (d) => h("p", { class: "note" }, h("strong", {}, "Estimate. "), "Basis: " + (d.basis || "n/a") + ".");
const flowFlag = (f) => h("span", { class: "pill " + ({ dump: "bad", "supply building": "warn", draining: "ok" }[f] || ""), title: {
  dump: "Many new listings below the old cheapest price in one snapshot pair (half the old supply or more)",
  "supply building": "More posted than leaving for 2+ snapshot pairs and listed units up 20%+: the price tends to fall",
  draining: "More leaving than posted and listed units down 20%+: the price tends to rise" }[f] }, f);
function marketSignals() {
  const flowSel = h("select", {}, [["", "All flagged and active"], ["supply building", "Supply building"], ["dump", "Dumps"], ["draining", "Draining"]]
    .map(([v, t]) => h("option", { value: v, selected: v === store.get("intel.flow", "") }, t)));
  const flowBody = h("div", {}, loading());
  const loadFlow = async () => {
    flowBody.replaceChildren(loading());
    try {
      const f = flowSel.value;
      const d = await api("/api/signals/flow?" + mq((f ? "&flag=" + encodeURIComponent(f) : "")));
      flowBody.replaceChildren(
        h("p", { class: "sub" }, `${d.counts["supply building"] || 0} building · ${d.counts.dump || 0} dumps · ${d.counts.draining || 0} draining`),
        table([{ key: "name", label: "Item", render: (r) => h("a", { href: "#/item/" + r.item_key }, qname(r.name, null, r.item_key)) },
          { key: "flags", label: "Flags", sortVal: (r) => r.flags.join(","), render: (r) => h("span", {}, ...r.flags.map(flowFlag)) },
          { key: "inflow_per_day", label: "Posted/day", num: true, tip: "New listings seen per day (a lower bound: some are bought before the next snapshot)", render: (r) => perDay(r.inflow_per_day) },
          { key: "removed_per_day", label: "Left/day", num: true, tip: "Units gone (bought, cancelled or expired) or bought out of stacks, per day", render: (r) => perDay(r.removed_per_day) },
          { key: "sold_est_per_day", label: "Sold/day*", num: true, tip: "Of those, estimated sales (demand model)", render: (r) => perDay(r.sold_est_per_day) },
          { key: "listed_first", label: "Listed then → now", num: true, sortVal: (r) => r.listed_now - r.listed_first, render: (r) => `${r.listed_first} → ${r.listed_now}` },
          { key: "net_gold_per_day", label: "Net supply (gold/day)", num: true, tip: "Net change in listed units a day, times the market value", render: (r) => money(r.net_gold_per_day) },
          { key: "pairs", label: "Basis", render: (r) => h("span", { class: "sub", title: r.basis }, `${r.pairs} pairs · ${r.hours} h`) }],
          d.items, { id: "flow", trust: true, empty: /^no data/.test(d.basis) ? "Not enough snapshots yet (see the basis below)." : "No items with that flag right now." }),
        basisNote(d));
    } catch (e) { flowBody.replaceChildren(errorBox(e)); }
  };
  flowSel.addEventListener("change", () => { store.set("intel.flow", flowSel.value); loadFlow(); });
  loadFlow();
  const decl = h("input", { type: "checkbox", checked: store.get("intel.declining", false) });
  const dipBody = h("div", {}, loading());
  const loadDips = async () => {
    dipBody.replaceChildren(loading());
    try {
      const d = await api("/api/signals/dips?" + mq(decl.checked ? "&declining=1" : ""));
      dipBody.replaceChildren(
        d.rough ? h("p", { class: "note warn" }, `Rough: only ${d.days_of_history} day(s) of daily prices here (the full score needs ${d.days_full}+). Treat these as leads to check, not signals.`) : null,
        !d.items.length && d.expected_at ? h("p", { class: "sub" }, `${d.days_of_history} day(s) of daily prices so far; dips appear (rough) once there are ${d.days_needed}, around ${new Date(d.expected_at).toLocaleDateString()}.` + (d.published_days != null ? ` The shared data repo has published ${d.published_days} finished day(s) so far (all imported for the houses you use); it adds one a day.` : "")) : null,
        d.excluded_declining ? h("p", { class: "sub" }, `${d.excluded_declining} more dip(s) left out as structural decline (falling 30-day trend or falling sales). Tick the box to see them.`) : null,
        table([{ key: "name", label: "Item", render: (r) => h("a", { href: "#/item/" + r.item_key }, qname(r.name, null, r.item_key), r.structural_decline ? h("span", { class: "pill bad", title: r.decline_why.join("; ") }, " declining") : null) },
          { key: "price_now", label: "Now", num: true, render: (r) => money(r.price_now) },
          { key: "average", label: "Average", num: true, tip: "14-day exponentially weighted average of daily values", render: (r) => money(r.average) },
          { key: "below_average", label: "Below", num: true, render: (r) => pct(r.below_average) },
          { key: "z", label: "z", num: true, tip: "How many usual daily moves below the average" },
          { key: "supply_vs_usual", label: "Supply vs usual", num: true, tip: "Listed now vs usual: above 1 means someone dumped (dips with a supply spike tend to come back)", render: (r) => r.supply_vs_usual == null ? "n/a" : r.supply_vs_usual + "x" },
          { key: "sales_7d_vs_28d", label: "Sales 7d/28d", num: true, render: (r) => r.sales_7d_vs_28d == null ? h("span", { class: "sub", title: "Not enough sales history to compare" }, "n/a") : pct(r.sales_7d_vs_28d) },
          { key: "trend_30d", label: "30d trend", num: true, render: (r) => trend(r.trend_30d) },
          { key: "rebound_margin_after_cut", label: "Back to avg, after cut", num: true, render: (r) => h("span", { class: r.rebound_margin_after_cut > 0 ? "up" : "down" }, pct(r.rebound_margin_after_cut)) },
          { key: "score", label: "Score", num: true },
          { key: "days", label: "Days", num: true, tip: "Days of daily prices used" }],
          d.items, { id: "dips", trust: true, sort: { key: "score", asc: false }, empty: /^no data/.test(d.basis) ? "Not enough history yet (see the basis below)." : "No dips right now." }),
        xsCreditsOf(d), basisNote(d), ...breaksView(d));
    } catch (e) { dipBody.replaceChildren(errorBox(e)); }
  };
  decl.addEventListener("change", () => { store.set("intel.declining", decl.checked); loadDips(); });
  loadDips();
  return h("div", { class: "grid" },
    lazyCard(["Shortage watch", info("Items listed far below their usual supply while the price hasn't risen yet, and that still sell: what's left covers under 3 days of estimated sales. Buy, craft or gather before the price reacts. Usual supply comes from daily averages (14 days), or from this house's earlier snapshots while there are fewer than 3 days. An estimate.")], async () => {
      const d = await api("/api/signals/shortage?" + mq());
      return [table([{ key: "name", label: "Item", render: (r) => h("a", { href: "#/item/" + r.item_key }, qname(r.name, null, r.item_key), r.out_of_stock ? h("span", { class: "pill bad" }, " none listed") : null) },
        { key: "listed_now", label: "Listed now", num: true },
        { key: "typical_listed", label: "Usual", num: true },
        { key: "ratio", label: "Of usual", num: true, render: (r) => pct(r.ratio) },
        { key: "price_now", label: "Price now", num: true, render: (r) => money(r.price_now) },
        { key: "price_typical", label: "Usual price", num: true, render: (r) => money(r.price_typical) },
        { key: "price_change", label: "Price change", num: true, render: (r) => r.price_change == null ? h("span", { class: "sub" }, "n/a") : trend(r.price_change) },
        { key: "sold_per_day", label: "Sold/day*", num: true, render: soldCell },
        { key: "days_of_cover", label: "Days of cover", num: true },
        { key: "at_stake_per_day", label: "Sales value/day", num: true, tip: "Estimated sales a day x usual price", render: (r) => money(r.at_stake_per_day) },
        { key: "samples", label: "Basis", render: (r) => h("span", { class: "sub" }, `${r.samples} ${d.mode === "daily" ? "days" : "snapshots"}`) }],
        d.items, { id: "shortage", trust: true, empty: /^no data/.test(d.basis) ? "Not enough history yet (see the basis below)." : "No shortages right now." }), xsCreditsOf(d), basisNote(d)];
    }),
    card(["Supply in / out", info("From consecutive Blizzard snapshots: new listings (auction ids not seen before) vs listings that left. Supply building tends to lead a price fall, draining a rise; a dump is a flood of new listings under the old cheapest price. An estimate.")],
      filterBar(h("label", {}, "Show", flowSel)), flowBody),
    card(["Dips", info("Price below its 14-day moving average by more than its usual daily move, scored by how far, whether supply is swollen (dumped) and whether sales are steady. Items in structural decline (30-day trend −15% or worse, or sales falling) are left out unless you tick the box. An estimate, not a guarantee it comes back.")],
      filterBar(h("label", {}, h("span", {}, decl, " Include structural decline"))), dipBody),
    lazyCard(["Sales jumps", estTag(), info("Items whose estimated sales a day jumped against the days before, with whether the price has moved yet. The estimate counts some cancellations and relists as sales, so a jump can be sellers reposting. A lead to check, not a signal to buy.")],
      async () => demandJumpsView(await api("/api/signals/demand-jumps?" + mq()))),
    lazyCard(["Price gaps", h("span", { class: "pill warn" }, "speculative"), info("Commodities whose cheapest units sit well below the next price on the book. Speculative: the listings are a snapshot, other sellers can refill the cheap layer, and reselling at the next price is an assumption. Never a guaranteed profit.")],
      async () => gapsView(await api("/api/signals/gaps?" + mq()))));
}

// The "Best price to post" card (market/selling.best_post_price via the item route). With your cost unknown
// (cost_known false) it shows REVENUE after the AH cut, labelled as revenue: never as profit. The days rest on
// `days_basis`, and the payload's own caveats are listed instead of any fixed assumption text.
const POST_DAYS_BASIS = { fixed_queue: "fixed queue: the listings below yours sell first, nobody new undercuts (assumed)",
  undercut_adjusted: "adjusted for sellers who post under you" };
// What the best price was ranked on (0.25.0, market/selling.best_post_price `ranked_on`, `deposit_ranking`): after each
// price's own expected deposit cost when the deposit and the chance to sell are known for every price, else before the
// deposit with the reason; and when the deposit risk would have picked a dearer price, that the before-deposit price was
// kept (the deposit risk never raises the price). Pure.
const RANKED_ON = { per_day: "profit a day, before the deposit", revenue_per_day: "revenue a day, before the deposit",
  per_day_after_deposit: "profit a day after each price's own expected deposit cost", revenue_per_day_after_deposit: "revenue a day after each price's own expected deposit cost" };
function rankedOnNote(pp) {
  if (!pp || !pp.ranked_on) return null;
  const dr = pp.deposit_ranking || {};
  const up = (t) => String(t || "").replace(/^./, (x) => x.toUpperCase());
  return h("div", { class: "sub ranked-on", "data-ranked-on": pp.ranked_on }, "Ranked on: ", h("b", {}, RANKED_ON[pp.ranked_on] || String(pp.ranked_on).replace(/_/g, " ")), ".",
    dr.used === false && dr.reason ? [" ", h("span", { "data-deposit-ranking": "fallback" }, up(dr.reason) + ".")] : null,
    dr.kept_before_deposit ? [" ", h("span", { "data-deposit-ranking": "kept" }, "Kept the before-deposit price", dr.best_before_deposit != null ? [" ", money(dr.best_before_deposit)] : null, ": " + dr.kept_before_deposit + ".")] : null,
    dr.used && dr.changed_price && !dr.kept_before_deposit && dr.best_before_deposit != null ? [" ", h("span", { "data-deposit-ranking": "changed" }, "Counting the deposit risk lowered the pick from ", money(dr.best_before_deposit), ".")] : null);
}
function postPriceCard(pp, sellRatio) {
  const best = pp.best, known = pp.cost_known !== false;
  // the ranking's own reason is said once, in the "Ranked on" line, not again as a caveat
  const rankedShown = !!(pp.ranked_on && pp.deposit_ranking && pp.deposit_ranking.used === false && pp.deposit_ranking.reason);
  const caveats = (pp.caveats || []).filter((c) => !(rankedShown && c && c.code === "deposit_not_ranked")).map((c) => (typeof c === "string" ? c : c.text || c.code)).filter(Boolean);
  const basis = pp.days_basis ? h("div", { class: "sub", "data-days-basis": pp.days_basis }, "Days to sell: ", POST_DAYS_BASIS[pp.days_basis] || String(pp.days_basis).replace(/_/g, " "), ".") : null;
  const notes = h("div", {}, rankedOnNote(pp), basis, caveats.length ? h("ul", { class: "note-list", "data-caveats": "1" }, caveats.map((t) => h("li", {}, t))) : null);
  // every price that sells in time loses money against your cost (selling.best_post_price's no_profitable_price):
  // never titled or framed as a recommendation (UI review M2)
  const losing = !!best && known && ((best.profit != null && best.profit <= 0)
    || (pp.caveats || []).some((c) => c && c.code === "no_profitable_price"));
  const title = [losing ? "Posting loses money" : "Best price to post", estTag(), info((losing ? "No price that sells in time covers your cost after the AH cut. The figures show the smallest loss, not a recommendation. " : "") + "The price that brings in the most " + (known ? "profit" : "revenue") + " a day: buyers take the cheapest first, so the units listed below your price sell before yours, then yours sell at your share of the item's sales (the low end of its range). The days and their assumptions are listed under the table.")];
  if (!best) return card(title, h("div", { class: "sub" }, pp.why ? pp.why.replace(/^./, (x) => x.toUpperCase()) + "." : "No price found."), notes);
  const fig = (label, v, tip) => metric(label, v, null, { flat: true, title: tip || null });
  // the expected deposit cost (0.24.1, services/items._post_deposit) is taken off the best price's figures when known;
  // since 0.25.0 each candidate carries its own (ranked_on ..._after_deposit): the table shows what the ranking used
  const dep = pp.deposit, dk = !!dep && dep.amount != null && dep.expected_cost != null;
  const depTip = (before) => dk ? `, less the expected deposit cost ${moneyFull(dep.expected_cost)} (before it ${moneyFull(before)})` : "; before any deposit";
  const after = /_after_deposit$/.test(pp.ranked_on || "");
  const perDayCol = known
    ? (after ? { key: "per_day_after_deposit", label: "Profit/day after deposit*", num: true, tip: "Estimated profit a day after the AH cut, your cost and this price's own expected deposit cost (what the ranking used)", render: (r) => r.per_day_after_deposit == null ? noData("Not computed", "n/a") : pnl(r.per_day_after_deposit) }
      : { key: "per_day", label: "Profit/day*", num: true, tip: "Estimated profit a day after the AH cut and your cost, before any deposit", render: (r) => r.per_day == null ? noData("Not computed", "n/a") : pnl(r.per_day) })
    : (after ? { key: "revenue_per_day_after_deposit", label: "Revenue/day after deposit*", num: true, tip: "Estimated money a day after the AH cut and this price's own expected deposit cost. Your cost is unknown, so this is revenue, not profit", render: (r) => money(r.revenue_per_day_after_deposit) }
      : { key: "revenue_per_day", label: "Revenue/day*", num: true, tip: "Estimated money a day after the AH cut, before any deposit. Your cost is unknown, so this is revenue, not profit", render: (r) => money(r.revenue_per_day) });
  return card(title,
    losing ? stateNote("loss", "At every price below this loses money after the AH cut and your cost: no price that sells in time makes a profit. Consider not posting, vendoring it, or waiting for the price to recover.",
      { tag: "Loses money", attrs: { "data-post-loses": "1" } }) : null,
    h("div", { class: "metric-row flat" + (losing ? " post-losing" : "") },
      fig(losing ? `Least loss at (${pp.units ?? "?"})` : `Post ${pp.units ?? ""} at`.replace("  ", " "), money(best.price)),
      fig("Sells in about", best.days + " d", POST_DAYS_BASIS[pp.days_basis] || null),
      fig("Listed below it", String(best.units_ahead)),
      known ? fig(losing ? "Loss" : "Profit", [pnl(dk && best.profit_after_deposit != null ? best.profit_after_deposit : best.profit), estTag()], "After the AH cut and your cost" + (pp.cost_source ? ` (cost from ${String(pp.cost_source).replace(/_/g, " ")})` : "") + depTip(best.profit))
        : fig("Revenue (not profit)", [money(dk && best.revenue_after_deposit != null ? best.revenue_after_deposit : best.revenue), estTag()], "After the AH cut" + depTip(best.revenue) + ". Your cost is unknown: enter it in Settings → My acquisition costs to see profit"),
      known ? fig("Profit a day", best.per_day == null ? noData() : pnl(dk && best.per_day_after_deposit != null ? best.per_day_after_deposit : best.per_day))
        : fig("Revenue a day", money(dk && best.revenue_per_day_after_deposit != null ? best.revenue_per_day_after_deposit : best.revenue_per_day)),
      fig("Deposit", dep && dep.amount != null ? [money(dep.amount), " ", h("span", { class: "sub", "data-deposit-basis": dep.basis || "" }, POST_DEPOSIT_BASIS[dep.basis] || "")] : noData("No deposit learned in game for this item here: not included", "unknown"),
        dep && dep.amount != null ? (dk ? `Expected deposit cost ${moneyFull(dep.expected_cost)} (lost on each expiry before a sale) is taken off the profit / revenue: ${dep.expected_cost_basis || ""}` : "The deposit comes back on a sale; its expected cost could not be estimated, so it is not taken off.") : null),
      pp.timing ? fig("Post", pp.timing.advice, `prices run highest around ${pp.timing.sell_hour ?? "?"}:00 (${pp.timing.tz})` + (pp.timing.busiest_hour != null ? `; most sales around ${pp.timing.busiest_hour}:00` : "")) : null,
      sellRatio ? fig("You usually sell at", Math.round(sellRatio.ratio * 100) + "% of market", `median of ${sellRatio.n} (${sellRatio.basis}) against that day's market value`) : null),
    known ? null : h("p", { class: "note", "data-cost-unknown": "1" }, "Your cost is unknown, so these are revenue figures after the AH cut, not profit."),
    table([{ key: "price", label: "Price", num: true, render: (r) => r.price === best.price ? h("b", {}, money(r.price)) : money(r.price) },
      { key: "units_ahead", label: "Listed below", num: true },
      { key: "days", label: "Days to sell*", num: true, render: (r) => r.ok ? String(r.days) : h("span", { class: "muted", "data-over-limit": "1" }, String(r.days), " (over limit)") },
      perDayCol], pp.candidates || [], { id: "postprice", label: "Prices to post at", wrapClass: "narrow-table" }),
    notes);
}
// The item's signals request (GET /api/items/<key>/signals), shared by the cards that need it.
const itemSignalsReq = (key) => api("/api/items/" + encodeURIComponent(key) + "/signals?" + mq());
// A demand estimate in one plain sentence (the payload's `demand.explain`), a "relisting suspected" chip when its
// caveats carry churn_suspect, and (opts.slow) the price's slow-decline warning. Pure: renders what it is given.
function demandNote(dm, price, opts = {}) {
  const d = dm || {}, codes = (d.caveats || []).map((c) => (typeof c === "string" ? c : c && c.code));
  const churn = codes.includes("churn_suspect");
  const churnText = ((d.caveats || []).find((c) => c && c.code === "churn_suspect") || {}).text;
  const kids = [
    d.explain ? h("div", { class: "sub demand-explain", "data-demand-explain": "1" }, h("span", { class: "sr-only" }, "Demand estimate: "), d.explain.replace(/^./, (x) => x.toUpperCase()), ".") : null,
    churn ? tipped(h("span", { class: "pill warn", "data-chip": "churn_suspect" }, "relisting suspected"), churnText || "Listings seem to be cancelled and posted again: part of the estimated sales may be relisting, not buying") : null,
    opts.slow ? slowDeclineNote(price && price.slow_decline) : null,
    opts.noXs ? null : xsDemandBits(d)].filter(Boolean);
  return kids.length ? h("div", { class: "demand-note" + (opts.cls ? " " + opts.cls : "") }, ...kids) : null;
}
// A slow, steady fall of the daily value (market/watch.slow_decline): a short warning, its rule in the tooltip.
function slowDeclineNote(sd) {
  if (!sd || !sd.declining) return null;
  return h("div", { class: "sub warn", "data-slow-decline": "1", title: sd.rule || null }, h("strong", {}, "Slow decline: "),
    sd.why || `about ${pct(sd.slope_per_day, 1)} a day over ${sd.days} days`, " ", estTag());
}
function demandNoteSlot(req, opts = {}) {
  const slot = h("div", { class: "demand-note-slot" });
  req.then((d) => { const n = demandNote(d && d.demand, d && d.price, opts); if (n) slot.replaceChildren(n); })
    .catch(() => { /* the estimates card says why; this line goes without */ });
  return slot;
}
// Item page: supply in/out, borrowed-strength estimates and market impact (one request).
function itemSignals(key, req) {
  const body = h("div", {}, loading());
  (req || itemSignalsReq(key)).then((d) => {
    const p = d.price, dm = d.demand, f = d.flow, im = d.impact;
    const w = (x) => x == null ? "n/a" : pct(x);
    body.replaceChildren(structuralBreakNote(p.structural_break), slowDeclineNote(p.slow_decline), h("div", { class: "grid g3" },
      h("div", {}, h("h4", { class: "mb-4" }, "Price, borrowing strength ", info("This house's own price blended with the same item on the other houses and similar items here, each weighted by how noisy it is (empirical Bayes). Useful when the item is new or thin here.")),
        p.value == null ? h("div", { class: "sub" }, "No data.") : [
          h("div", { class: "kpi" }, money(p.value)),
          h("div", { class: "sub" }, "own ", money(p.own && p.own.value), " · borrowed ", money(p.prior && p.prior.value)),
          h("div", { class: "sub" }, `weights: own ${w(p.weights.own)}, other houses ${w(p.weights.houses)}, similar items ${w(p.weights.peers)} · ${p.n_eff_days} effective days`),
          p.contradiction ? h("div", { class: "sub warn" }, `Own price is ${p.ratio_own_to_prior}x the borrowed one: more than the noise explains. Check in game.`) : null,
          h("div", { class: "sub" }, "Estimate. Basis: ", p.basis.replace(/^estimate from /, ""))]),
      h("div", {}, h("h4", { class: "mb-4" }, "Demand, borrowing strength ", info("Estimated sales a day here blended with the same item on the other houses, each scaled by house size (a Gamma-Poisson prior). The own estimate weighs more the more snapshots back it.")),
        dm.units_per_day == null ? h("div", { class: "sub" }, dm.basis) : [
          h("div", { class: "kpi" }, rateCell(dm.units_per_day, { demand_external: xsKindOfEstimate(dm) }, null, { lead: "~", unit: "/day" })),
          h("div", { class: "sub" }, `likely ${perDay(dm.lo80)}–${perDay(dm.hi80)} · own ${dm.own.units_per_day == null ? "n/a" : perDay(dm.own.units_per_day)}${dm.prior ? ` · other houses (scaled) ${perDay(dm.prior.units_per_day)}` : ""}`),
          h("div", { class: "sub" }, `own weight ${w(dm.weight_own)} · ~${dm.n_eff_events} effective sales · ${dm.houses_used} house(s) used`),
          h("div", { class: "sub" }, "Estimate. Basis: ", dm.basis.replace(/^estimate from /, ""))]),
      h("div", {}, h("h4", { class: "mb-4" }, "Selling more: market impact ", info("Selling Q units into a market that sells V a day costs about k·√(Q/V) below value. k comes from this house's current listings (or a labelled default).")),
        im.sizes.length ? table([{ key: "units", label: "Sell in a day", num: true },
          { key: "discount", label: "Below value", num: true, render: (r) => pct(r.discount, 1) },
          { key: "net_each", label: "Net each", num: true, tip: "After the AH cut and the impact", render: (r) => h("span", { title: "Impact on all of them: " + moneyText(r.cost) }, money(r.net_each)) }], im.sizes, { id: "impact" }) : null,
        h("div", { class: "sub" }, "Estimate. ", im.basis))),
      h("h4", { class: "m-h4" }, "Supply in / out ", info("New listings (auction ids not in the previous Blizzard snapshot) vs listings that left (bought, cancelled or expired), per day. Postings bought before the next snapshot are never seen, so 'posted' is a lower bound.")),
      !f ? h("div", { class: "sub" }, "No data: needs two complete Blizzard snapshots of this house a few hours apart.") : [
        h("div", { class: "row gap-18 wrap ai-base" },
          metric("Posted/day", perDay(f.inflow_per_day)),
          metric("Left/day", perDay(f.removed_per_day)),
          metric("Sold/day*", perDay(f.sold_est_per_day)),
          metric("Listed", `${f.listed_first} → ${f.listed_now}`),
          h("div", {}, ...(f.flags.length ? f.flags.map(flowFlag) : [h("span", { class: "sub" }, "no flag")]))),
        h("div", { class: "sub" }, "Estimate. Basis: " + f.basis)]);
  }).catch((e) => body.replaceChildren(errorBox(e)));
  return card(["Supply, borrowed estimates and impact", info("Estimates built from the data each part names.")], body);
}

// ── 0.20.0 lists: cooldown crafts, whole-catalogue scan, sales jumps, price gaps, structural breaks ──
// Each view is a pure renderer of its route's payload (tools/web_test/test_newpanels.js): every figure and
// every caveat comes from the API; the wording of a basis, label, caveat or note is the payload's own.
const noteLines = (list) => (list || []).length ? h("ul", { class: "note-list" }, list.map((n) => h("li", {}, n))) : null;
const STALE_PANEL_MS = 12 * 3600000;
const newestAt = (rows) => Math.max(0, ...(rows || []).map((r) => r.data_as_of || r.observed_at || (r.quote && r.quote.observed_at) || 0)) || null;
// A list built from a scan older than 12 h says so above the table (each row's badge says it too).
function stalePanelNote(at) {
  if (!at || at < 1e11 || Date.now() - at <= STALE_PANEL_MS) return null;
  return staleState(`Stale: the newest prices behind this list are from ${age(at)}. Check the AH, or wait for the next scan, before acting on it.`);
}
const soldCell = (r) => rateCell(r.sold_per_day, r, `Estimate. Likely ${r.sold_lo80 ?? "?"}–${r.sold_hi80 ?? "?"} a day; demand trust: ${r.demand_trust || "unknown"}`);
// market.source = "umbral" (sources/umbral_market.py): the provider's terms ask for its credit wherever prices show
// and for item names to link to its item pages. The name keeps its link to Gold Intel's item page; an explicit
// Umbral Market link sits beside it.
const umbralMode = () => ((state.status || {}).market_source || {}).source === "umbral";
// market.source = "foreverah" (sources/forever_ah.py): Forever AH is the price source; its credit on every page
const fahMode = () => ((state.status || {}).market_source || {}).source === "foreverah";
const PROV = () => fahMode() ? "Forever AH" : "Umbral Market";
function umbralItemUrl(key) {
  const id = parseInt(String(key).split("|")[0], 10);
  return Number.isFinite(id) && id > 0 ? "https://umbralmarket.com/forever/item/" + id : null;
}
function umbralItemLink(key, name) {
  const url = umbralMode() ? umbralItemUrl(key) : null;
  return url ? h("a", { class: "umbral-item", href: url, target: "_blank", rel: "noopener noreferrer",
    title: "This item on Umbral Market (opens in a new tab)", "aria-label": `${name || "Item " + key} on Umbral Market` }) : null;
}
function umbralCredit() {
  if (!umbralMode() && !fahMode()) return null;
  const c = state.status.market_source.credit;         // sent by /api/status in this mode (the one credits table)
  if (!c || !/^https:\/\//.test(c.url || "")) return null;
  return h("a", { class: "pill umbral-credit", href: c.url, target: "_blank",
    rel: "noopener noreferrer", title: state.status.market_source.depth_note || "" }, c.text);
}
// Every item name on every page is a qname() element ([data-item]). One observer adds the Umbral Market link after
// each of them (after the enclosing link when the name is itself a link), so no list can be missed.
function decorateUmbral(root) {
  if (!umbralMode() || !root || !root.querySelectorAll) return;
  const names = root.matches && root.matches("[data-item]") ? [root] : [...root.querySelectorAll("[data-item]")];
  for (const el of names) {
    if (el.closest(".umbral-item")) continue;
    const host = el.closest("a") || el;
    const next = host.nextElementSibling;
    if (next && next.classList.contains("umbral-item")) continue;
    const link = umbralItemLink(el.dataset.item, el.textContent);
    if (link) host.after(link);
  }
}
if (typeof MutationObserver !== "undefined" && typeof document !== "undefined" && document.documentElement) {
  new MutationObserver((muts) => {
    if (!umbralMode()) return;
    for (const m of muts) for (const node of m.addedNodes) if (node.nodeType === 1 && !node.classList.contains("umbral-item")) decorateUmbral(node);
  }).observe(document.documentElement, { childList: true, subtree: true });
}
const itemLink = (key, name) => key == null ? (name || "") : h("a", { href: "#/item/" + key }, qname(name, null, key));
const retryBox = (e, again) => [errorBox(e), h("div", { class: "row end" }, h("button", { type: "button", onclick: again }, "Try again"))];
// Who knows the recipe, or how it is learned (learn.text and the recipe item's price with its basis).
function knownCell(r) {
  if ((r.known_by || []).length) return h("span", { class: "pill ok", title: "Known by: " + r.known_by.join(", ") }, "known: ", h("span", { class: "pii" }, r.known_by.join(", ")));
  if (r.known) return h("span", { class: "pill ok" }, "known");
  const L = r.learn;
  return h("div", { class: "learn-cell" }, h("span", { class: "pill warn", title: "None of your characters here knows this recipe: learn it before crafting" }, "needs recipe"),
    L && L.text ? h("div", { class: "sub ws-normal" }, L.text,
      L.teach_item ? [" · recipe item: ", L.teach_item_price != null ? [money(L.teach_item_price), ` (${L.teach_item_price_basis || "basis unknown"})`] : h("span", { class: "muted" }, L.teach_item_price_basis || "no price")].flat() : null)
      : h("div", { class: "sub" }, "how it is learned: unknown"));
}
// A craft row's calculation: inputs with each price's basis, the output's value, caveats and assumptions.
function craftRowDetail(r) {
  const o = r.output || (r.output_item != null ? { item_id: r.output_item, name: r.output_name, quantity: r.output_qty, unit_value: r.output_unit_value } : null);
  return h("div", { class: "detail-box" },
    (r.reagents || []).length ? h("div", { class: "sub" }, "Inputs: ", r.reagents.flatMap((x, i) => [i ? " · " : "", `${x.quantity}× ${x.name || "item " + x.item_id} `,
      x.total == null ? h("span", { class: "muted" }, "(no price)") : money(x.total), x.label ? ` (${x.label})` : x.basis ? ` (${x.basis})` : ""])) : null,
    o ? h("div", { class: "sub" }, `Output: ${o.quantity ?? 1}× ${o.name || "item " + o.item_id} at `, money(o.unit_value), " each",
      o.valued_at ? ` (${String(o.valued_at).replace(/_/g, " ")})` : "", o.ah_cut != null ? [" · AH cut ", money(o.ah_cut)] : null,
      o.price_now != null && o.median_30d != null ? [" · now ", money(o.price_now), " · 30-day median ", money(o.median_30d)] : null) : null,
    r.profit_before_deposit != null && r.profit_before_deposit !== r.profit ? h("div", { class: "sub" }, "Profit before the expected deposit cost: ", money(r.profit_before_deposit)) : null,
    (r.caveats || []).length ? h("div", { class: "sub warn" }, "Caveats: " + r.caveats.join("; ")) : null,
    (r.assumptions || []).length ? h("div", { class: "sub" }, "Assumptions: " + r.assumptions.join("; ")) : null);
}

// Cooldown crafts (GET /api/crafting/cooldowns): profit per craft and per 24 h at one craft per cooldown.
function cooldownCraftsView(d) {
  const rows = d.rows || [], done = rows.filter((r) => r.complete), inc = rows.filter((r) => !r.complete), c = d.counts || {};
  const name = { key: "name", label: "Recipe", render: (r) => h("div", { class: "plan-cell" }, r.output && r.output.item_id != null ? itemLink(r.output.item_id, r.name) : r.name,
    (r.caveats || []).map((t) => h("div", { class: "sub warn" }, t))) };
  const cd = { key: "cooldown_h", label: "Cooldown", num: true, tip: "One craft per cooldown", render: (r) => r.cooldown_h == null ? "n/a" : h("span", { title: r.crafts_per_24h != null ? `${r.crafts_per_24h} craft(s) per 24 h` : null }, r.cooldown_h + " h") };
  const known = { key: "known", label: "Recipe known", sortVal: (r) => (r.known ? 1 : 0), render: knownCell };
  return [
    stalePanelNote(newestAt(done)),
    h("p", { class: "sub" }, `${c.recipes ?? rows.length} cooldown recipe(s): ${c.profitable ?? "?"} profitable now, ${c.known ?? "?"} known by your characters, ${c.needs_recipe ?? "?"} need the recipe, ${c.incomplete ?? inc.length} without a full price.`),
    table([name, { key: "profession", label: "Profession" }, cd,
      { key: "profit", label: "Profit / craft*", num: true, tip: "Estimate: output value after the AH cut minus the cost of the inputs", render: (r) => pnl(r.profit) },
      { key: "profit_per_24h", label: "Profit / 24 h*", num: true, tip: "Estimate: profit per craft × 24 h ÷ cooldown, as if made the moment it is ready", render: (r) => h("b", {}, pnl(r.profit_per_24h)) },
      { key: "material_cost", label: "Materials", num: true, render: (r) => money(r.material_cost) },
      { key: "net_revenue", label: "Net revenue", num: true, tip: "Output value after the AH cut", render: (r) => money(r.net_revenue) },
      { key: "roi", label: "ROI", num: true, render: (r) => pct(r.roi) },
      { key: "sold_per_day", label: "Sold/day*", num: true, tip: "Estimated sales a day of the output", render: soldCell }, known],
      done, { id: "cooldowns", trust: true, sort: { key: "profit_per_24h", asc: false }, detail: craftRowDetail, caption: "Cooldown crafts ranked by estimated profit per 24 hours",
        empty: rows.length ? "No cooldown recipe has every price right now (see Missing prices below)." : "No recipe with a cooldown in the recipe data yet." }),
    inc.length ? [h("h4", {}, `Missing prices (${inc.length})`),
      table([name, { key: "profession", label: "Profession" }, cd,
        { key: "missing_text", label: "What is missing", render: (r) => h("span", { class: "ws-normal" }, r.missing_text || (r.missing || []).map((m) => `${m.name || "item " + m.item_id} (${m.role})`).join(", ") || "not stated") }, known],
        inc, { id: "cooldowns-missing", caption: "Cooldown recipes that can't be priced, with the missing inputs" }),
      h("p", { class: "sub" }, "No profit is shown for these: a missing price is never counted as zero.")] : null,
    (d.skipped || []).length ? h("p", { class: "sub" }, `${d.skipped.length} recipe(s) skipped.`) : null,
    xsCreditsOf(d),
    h("p", { class: "note" }, h("strong", {}, "Estimate, never a guarantee. "), "Basis: " + (d.basis || "n/a") + ". Click a row for its inputs and assumptions."),
    noteLines(d.notes)];
}

// Whole-catalogue craft scan (GET /api/crafting/catalog): one of its two lists ("can_craft" | "needs_recipe").
function craftCatalogView(d, which) {
  const part = d[which] || {}, rows = part.rows || [], rules = d.rules || {}, f = d.filtered || {}, needs = which === "needs_recipe";
  const tags = (r) => [
    r.suspect_margin ? h("span", { class: "pill bad", title: `Return above ${rules.suspect_roi != null ? pct(rules.suspect_roi) : "the limit"}: flagged and ranked last. Check both prices in game.` }, "too good to be true? check") : null,
    r.thin_market ? h("span", { class: "pill warn", title: `Under ${rules.thin_listings ?? "a few"} listings of the result: ranked after the others` }, "thin market") : null,
    r.gear ? h("span", { class: "pill", title: "Gear: the sales estimate may include relisted auctions" }, "gear") : null];
  return [
    stalePanelNote(newestAt(rows)),
    h("p", { class: "sub" }, `${part.total ?? rows.length} recipe(s) ${needs ? "you would have to learn first" : "your characters can craft"}`
      + (part.total ? `: ${part.gear ?? 0} gear, ${part.thin_market ?? 0} thin market, ${part.suspect_margin ?? 0} flagged as too good to be true` : "")
      + `. ${d.recipes_evaluated ?? "?"} recipes evaluated; left out: ${f.missing_prices ?? "?"} missing prices, ${f.unprofitable ?? "?"} unprofitable, ${f.no_sales_evidence ?? "?"} without sales evidence.`),
    table([
      { key: "name", label: "Recipe", render: (r) => h("div", { class: "plan-cell" }, r.output_item != null ? itemLink(r.output_item, r.name) : r.name, " ", tags(r),
        (r.caveats || []).map((t) => h("div", { class: "sub warn" }, t))) },
      { key: "profession", label: "Profession" },
      { key: "profit", label: "Profit*", num: true, tip: "Estimate after the AH cut and the expected deposit cost. A flagged row's figure is muted: check both prices in game first", render: (r) => r.suspect_margin ? softPnl(r.profit, "unverified") : pnl(r.profit) },
      { key: "roi", label: "ROI", num: true, render: (r) => pct(r.roi) },
      { key: "material_cost", label: "Materials", num: true, render: (r) => money(r.material_cost) },
      { key: "net_revenue", label: "Net revenue", num: true, render: (r) => money(r.net_revenue) },
      { key: "sold_per_day", label: "Sold/day*", num: true, tip: "Estimated sales a day of the result (gear: may include relisting)", render: soldCell },
      { key: "units_listed_now", label: "Listed now", num: true, tip: "Units of the result listed in the newest scan", render: (r) => r.units_listed_now == null ? h("span", { class: "sub", title: "Not listed in the newest scan" }, "none seen") : `${r.units_listed_now} in ${r.listings_now ?? "?"}` },
      { key: "est_days_to_sell", label: "Days to sell*", num: true, render: (r) => r.est_days_to_sell ?? "n/a" },
      { key: "known", label: needs ? "How to learn" : "Known by", sortVal: (r) => (r.known ? 1 : 0), render: knownCell }],
      rows, { id: "catalog-" + which, trust: true, sort: null, detail: craftRowDetail, rowClass: (r) => (r.suspect_margin ? "flagged" : ""),
        caption: needs ? "Profitable recipes none of your characters knows" : "Profitable recipes your characters can craft",
        empty: part.total ? "No rows on this page." : needs ? "No profitable recipe to learn with current prices (see what was left out above)."
          : "None of the recipes your characters know is complete, profitable and selling right now. Open each profession window in game so the addon records your recipes." }),
    (rows || []).some((r) => r && r.demand_external) ? xsCreditsOf(d) : null,       // the credit of the tab shown
    h("p", { class: "note" }, h("strong", {}, "Estimate, never a guarantee. "), "Basis: " + (d.basis || "n/a") + ". Click a row for its inputs.")];
}
const CATALOG_PAGE = 50;
function craftCatalogCard() {
  const st = { which: store.get("catalog.tab", "can_craft") === "needs_recipe" ? "needs_recipe" : "can_craft", prof: "", offset: 0 };
  const body = h("div", {}, loading("Scanning the recipe catalogue…"));
  const profSel = h("select", {}, h("option", { value: "" }, "All professions"));
  const tabs = h("div", {}), pager = h("div", { class: "pager", role: "navigation", "aria-label": "Catalogue pages" });
  let seq = 0;
  const paint = (d) => {
    profSel.replaceChildren(h("option", { value: "" }, "All professions"), ...(d.professions || []).map((p) => h("option", { value: p, selected: p === st.prof }, p)));
    const pick = (k) => { st.which = k; store.set("catalog.tab", k); if (st.offset) { st.offset = 0; load(); } else paint(d); };
    tabs.replaceChildren(tabBar([["can_craft", `You can craft (${(d.can_craft || {}).total ?? 0})`], ["needs_recipe", `Needs recipe (${(d.needs_recipe || {}).total ?? 0})`]], st.which, pick, "Catalogue lists"));
    const part = d[st.which] || {}, total = part.total || 0, n = (part.rows || []).length, lim = d.limit || CATALOG_PAGE;
    const go = (to) => { st.offset = Math.max(0, to); load(); };
    pager.replaceChildren(total > lim || st.offset ? [
      h("button", { type: "button", disabled: st.offset <= 0, "aria-label": "Previous page", onclick: () => go(st.offset - lim) }, "‹ Prev"),
      h("span", { role: "status" }, n ? `Rows ${st.offset + 1}–${st.offset + n} of ${total}` : `No rows at ${st.offset + 1} of ${total}`),
      h("button", { type: "button", disabled: st.offset + n >= total, "aria-label": "Next page", onclick: () => go(st.offset + lim) }, "Next ›")] : null);
    body.replaceChildren(...craftCatalogView(d, st.which));
  };
  async function load() {
    const my = ++seq;
    body.replaceChildren(loading("Scanning the recipe catalogue…"));
    try {
      const d = await api("/api/crafting/catalog?" + mq(`&limit=${CATALOG_PAGE}&offset=${st.offset}` + (st.prof ? "&profession=" + encodeURIComponent(st.prof) : "")));
      if (my === seq) paint(d);
    } catch (e) { if (my === seq) body.replaceChildren(...retryBox(e, load)); }
  }
  profSel.addEventListener("change", () => { st.prof = profSel.value; st.offset = 0; load(); });
  load();
  return h("div", {}, filterBar(h("label", {}, "Profession", profSel), h("span", { class: "spacer" }), pager), tabs, body);
}
// The Crafting page's panel for both lists; a tab loads when it is opened.
function craftMorePanel() {
  return panel(["More crafting leads", estTag("estimates"), info("Two scans of the whole recipe database, beyond the recipes your characters know: recipes on a cooldown ranked per 24 hours, and every recipe split into what you can craft and what you would have to learn. Estimates from AH snapshots, never guarantees.")],
    { id: "craft-more", class: "mt-18 wrap-head", tabs: [
      { key: "cooldowns", label: "Cooldown crafts", render: () => api("/api/crafting/cooldowns?" + mq()).then(cooldownCraftsView) },
      { key: "catalog", label: "Whole catalogue", render: craftCatalogCard }] });
}

// Sales-rate jumps (GET /api/signals/demand-jumps).
function demandJumpsView(d) {
  const rows = d.items || [];
  return [
    stalePanelNote(newestAt(rows)),
    d.caveat ? h("p", { class: "note warn" }, h("strong", {}, "Caveat: "), d.caveat + ".") : null,
    h("p", { class: "sub" }, `${d.candidates ?? rows.length} item(s): ${d.flat_price ?? "?"} where the price has not moved yet, ${d.price_moved ?? "?"} where it already has`
      + (d.price_unknown ? `, ${d.price_unknown} with no price to compare` : "") + (d.too_few_hours ? `. ${d.too_few_hours} more had too few hours of snapshots to judge` : "") + "."),
    table([
      { key: "name", label: "Item", render: (r) => itemLink(r.item_key, r.name) },
      { key: "sold_per_day_recent", label: "Sold/day now*", num: true, render: (r) => h("span", { title: `Estimate over ${r.recent_hours ?? "?"} h of snapshots, ${r.recent_buys ?? "?"} separate buys` }, perDay(r.sold_per_day_recent)) },
      { key: "sold_per_day_before", label: "Before*", num: true, render: (r) => h("span", { title: `Estimate over ${r.before_hours ?? "?"} h of snapshots` }, perDay(r.sold_per_day_before)) },
      { key: "ratio", label: "Jump", num: true, tip: "Recent sales a day ÷ sales a day before", render: (r) => r.ratio == null ? "n/a" : "×" + r.ratio },
      { key: "price_recent", label: "Price now", num: true, render: (r) => money(r.price_recent) },
      { key: "price_change", label: "Price change", num: true, render: (r) => r.price_change == null ? h("span", { class: "sub" }, "n/a") : trend(r.price_change) },
      { key: "price_state", label: "Price", sortVal: (r) => r.price_state || "", render: (r) => tipped(h("span", { class: "pill" + (r.price_moved ? " warn" : "") }, "price " + (r.price_state || "unknown")), r.price_moved ? "The price has already reacted" : "The price has not reacted yet") },
      { key: "units_listed", label: "Listed", num: true, render: (r) => r.units_listed ?? "n/a" },
      { key: "extra_per_day_value", label: "Extra sales value/day*", num: true, tip: "Estimate: the extra units a day × the recent median price. Gold changing hands, not a profit.", render: (r) => money(r.extra_per_day_value) }],
      rows, { id: "jumps", trust: true, pageSize: 25, sort: null, caption: "Items whose estimated sales rate jumped",
        empty: /^no data/.test(d.basis || "") ? "Not enough snapshots yet (see the basis below)." : "No sales-rate jumps right now." }),
    xsCreditsOf(d), basisNote(d)];
}
// The SPECULATIVE banner of the price-gap list: the payload's label, with the word itself in bold.
function speculativeBanner(label) {
  const m = /^(SPECULATIVE)\b[\s:]*([\s\S]*)$/.exec(label || "");
  const text = (m ? m[2] : (label || "an assumption about what other sellers do, never a guaranteed profit")).replace(/\.?\s*$/, ".");
  return stateNote("speculative", text.replace(/^./, (x) => x.toUpperCase()), { attrs: { "data-speculative": "1" } });
}
// Price gaps (GET /api/signals/gaps): persistent gaps and new, unconfirmed ones, listed apart.
function gapsView(d) {
  const persistent = d.items || [], fresh1 = d.unconfirmed || [], sk = d.skipped || {}, noHist = /^no data/.test(d.basis || "");
  const cols = [
    { key: "name", label: "Item", render: (r) => itemLink(r.item_key, r.name) },
    { key: "units", label: "Units", num: true, tip: "The cheap layer: at most one day of estimated sales (low end)" },
    { key: "profit_if_resold_at_next", label: "If resold at next price*", num: true, tip: "An assumption, not a forecast: every unit resold at the next price, after the AH cut; deposits and sell-through not included", render: (r) => softPnl(r.profit_if_resold_at_next, "speculative") },
    { key: "avg_cost", label: "Avg cost", num: true, render: (r) => money(r.avg_cost) },
    { key: "total_cost", label: "Total cost", num: true, render: (r) => money(r.total_cost) },
    { key: "next_price", label: "Next price", num: true, tip: "The next distinct price above the cheap layer", render: (r) => money(r.next_price) },
    { key: "gap", label: "Gap after cut", num: true, render: (r) => pct(r.gap, 1) },
    { key: "next_vs_median", label: "Next vs median", num: true, tip: "The next price against the item's median", render: (r) => r.next_vs_median == null ? h("span", { class: "sub" }, "n/a") : trend(r.next_vs_median) },
    { key: "sold_per_day", label: "Sold/day*", num: true, render: soldCell },
    { key: "days_of_sales", label: "Days of sales", num: true, tip: "The cheap layer as days of estimated sales", render: (r) => r.days_of_sales ?? "n/a" },
    { key: "status", label: "Status", render: (r) => tipped(h("span", { class: "pill" + (r.persistent ? "" : " warn") }, r.status || (r.persistent ? "persistent" : "new, unconfirmed")), r.persistent ? "The gap was in the previous snapshot too" : "Seen in one snapshot only: it may already be gone") }];
  const tbl = (rows, id, caption, empty) => table(cols, rows, { id, trust: true, pageSize: 25, sort: null, caption, empty });
  return [
    speculativeBanner(d.label),
    d.stale ? staleState(`Stale: the newest snapshot is from ${age(d.snapshot_at)}. Listings that old can't be assumed to be there, so no gaps are listed.`) : stalePanelNote(d.snapshot_at),
    h("p", { class: "sub" }, `${d.scanned ?? 0} commodities scanned` + (d.with_gap != null ? `, ${d.with_gap} with a gap` : "") + (d.snapshot_at ? ` · snapshot ${age(d.snapshot_at)}` : "") + (d.previous_at ? ` · previous ${age(d.previous_at)}` : " · no previous snapshot to confirm against") + "."),
    h("h4", {}, `Persistent: also in the previous snapshot (${d.persistent ?? persistent.length})`),
    tbl(persistent, "gaps", "Price gaps also present in the previous snapshot", noHist ? "No data yet (see the basis below)." : "No persistent gaps right now."),
    h("h4", {}, `New, unconfirmed: one snapshot only (${d.new_unconfirmed ?? fresh1.length})`),
    d.previous_note ? h("p", { class: "note warn" }, d.previous_note) : null,
    tbl(fresh1, "gaps-new", "Price gaps seen in one snapshot only", noHist ? "No data yet (see the basis below)." : "No new gaps right now."),
    xsCreditsOf(d), basisNote(d),
    Object.keys(sk).length ? h("p", { class: "sub" }, "Left out: " + Object.entries(sk).map(([k, n]) => `${n} ${k.replace(/_/g, " ")}`).join(", ") + ".") : null];
}
// Structural breaks (the dips payload's `breaks` / `excluded_breaks`): listed apart, never dips to buy.
function breaksView(d) {
  const rows = d.breaks || [], n = d.excluded_breaks ?? rows.length;
  if (!n && !rows.length) return [];
  return [
    h("h4", { "data-breaks": "1" }, `Structural breaks (${n}): not dips, never offered as a buy`),
    stateNote("regime", d.breaks_basis || "A structural break is a price collapse with a supply flood: a supply shock or a repricing, listed apart and never offered as a dip to buy."),
    n > rows.length ? h("p", { class: "sub" }, `Showing ${rows.length} of ${n}.`) : null,
    table([
      { key: "name", label: "Item", render: (r) => h("span", {}, itemLink(r.item_key, r.name), " ", h("span", { class: "pill bad", title: r.why || null }, r.kind || "structural break")) },
      { key: "price_now", label: "Now", num: true, render: (r) => money(r.price_now) },
      { key: "prior_median", label: "Median before", num: true, tip: "Median of the earlier days", render: (r) => money(r.prior_median) },
      { key: "fall", label: "Fall", num: true, render: (r) => r.fall == null ? "n/a" : trend(-r.fall) },
      { key: "units_now", label: "Listed now", num: true },
      { key: "usual_units", label: "Usual", num: true },
      { key: "supply_vs_usual", label: "Supply vs usual", num: true, render: (r) => r.supply_vs_usual == null ? "n/a" : "×" + r.supply_vs_usual },
      { key: "days", label: "Days", num: true, tip: "Earlier days the median is taken over" }],
      rows, { id: "breaks", trust: true, pageSize: 25, sort: { key: "fall", asc: false }, detail: (r) => h("div", { class: "detail-box" }, r.why || "No explanation given."), caption: "Structural breaks: price collapses with a supply flood",
        empty: "The newest breaks are not listed in this answer." })];
}
// Item page: the warning shown when the item's price signal carries a structural break.
function structuralBreakNote(b) {
  if (!b) return null;
  return stateNote("regime", [h("strong", {}, "Not a dip to buy. "), (b.why || "The price collapsed while the supply flooded").replace(/\.?\s*$/, ". "),
      b.price_now != null && b.prior_median != null ? ["Now ", money(b.price_now), ", median before ", money(b.prior_median), ". "] : null, estTag()],
    { tag: "Structural break", role: "alert", cls: "mb-10", attrs: { "data-break": "1" } });
}

// ── 4. Flipping ──────────────────────────────────────────────────────────────
route("flips", "Flipping Opportunities", async () => {
  if (!state.market) return noMarket();
  const [meta, saved] = await Promise.all([api("/api/meta"), api("/api/settings").catch(() => ({}))]);
  const fs = store.get("flip.filters", { strategy: "balanced", minProfit: "", minRoi: "", maxRisk: "high", minConf: "", short: false });
  // the app's copy wins (deal alerts and the Overview briefing use it, GB-122); this browser's is the fallback
  if (saved.flip_strategy && meta.strategies[saved.flip_strategy]) fs.strategy = saved.flip_strategy;
  if (typeof saved["flip.short_history"] === "boolean") fs.short = saved["flip.short_history"];
  const short = h("input", { type: "checkbox", checked: !!fs.short });
  // the addon's Deals tab follows this choice: save it when you change it (never just by viewing)
  // a failed save says so and the box goes back to what the addon follows (GB-037)
  short.addEventListener("change", () => saveControl(() => post("/api/settings", { "flip.short_history": short.checked }), {
    what: "Short history", set: (v) => { short.checked = !!v; load(); }, prev: !short.checked,
    reload: async () => (await api("/api/settings"))["flip.short_history"] }));
  const strat = h("select", {}, Object.keys(meta.strategies).map((s) => h("option", { value: s, selected: s === fs.strategy }, s)));
  // your strategy is saved in the app: deal alerts and the briefing follow it (GB-122)
  strat.dataset.saved = saved.flip_strategy || "balanced";
  strat.addEventListener("change", () => saveFlipStrategy(strat));
  const minProfit = h("input", { type: "text", placeholder: "e.g. 5g", value: fs.minProfit });
  const minRoi = h("input", { type: "number", step: "1", placeholder: "%", value: fs.minRoi });
  const maxRisk = h("select", {}, ["low", "medium", "high"].map((r) => h("option", { value: r, selected: r === fs.maxRisk }, r)));
  const minConf = h("input", { type: "number", step: "0.1", min: 0, max: 1, placeholder: "0–1", value: fs.minConf });
  const out = h("div", {}, loading());
  const whyEl = h("div", {});
  const desc = h("p", { class: "note m-0" });
  async function load() {
    const f = { strategy: strat.value, minProfit: minProfit.value, minRoi: minRoi.value, maxRisk: maxRisk.value, minConf: minConf.value, short: short.checked };
    store.set("flip.filters", f);
    desc.textContent = meta.strategies[f.strategy].description;
    out.replaceChildren(loading("Evaluating items…"));
    if (moneyUnreadable(f.minProfit)) { out.replaceChildren(UNREADABLE_MONEY("minimum profit")); return; }
    try {
      const [d, real] = await Promise.all([api("/api/flips?" + mq("&strategy=" + f.strategy + "&short=" + (f.short ? 1 : 0))), realisedHistory()]);
      const riskN = { low: 0, medium: 1, high: 2 };
      const mp = f.minProfit ? parseMoney(f.minProfit) : 0;
      const showDemoted = store.get("flip.demoted", false);
      const nDemoted = d.opportunities.filter((o) => o.demoted).length;
      const rows = d.opportunities.filter((o) => o.expected_net_profit >= mp && (!f.minRoi || o.roi * 100 >= +f.minRoi)
        && riskN[o.risk] <= riskN[f.maxRisk] && (!f.minConf || o.confidence >= +f.minConf) && (showDemoted || !o.demoted));
      const demotedNote = nDemoted ? h("p", { class: "note warn" },
        `${nDemoted} row(s) come from rules the Signal Scorecard demoted (they lost money after fees over enough signals): `,
        Object.values(d.demoted_rules || {}).map((x) => `${x.dimension} ${x.value} (${x.n} signals, ${x.source}, net ${pct(x.mean_net, 1)})`).join("; "), ". ",
        h("label", {}, h("input", { type: "checkbox", checked: showDemoted, onchange: (e) => { store.set("flip.demoted", e.target.checked); load(); } }), " show them (ranked last)"),
        " · ", h("a", { href: "#/scorecard" }, "Scorecard")) : null;
      const why = (d.rejection_reasons || []).length
        ? card("Why items were skipped",
            ...d.rejection_reasons.map((r) => h("div", { class: "row between my-3" },
              h("span", {}, r.reason), h("span", { class: "pill" }, r.count + " item" + (r.count === 1 ? "" : "s")))),
            h("p", { class: "note" }, "History builds up every hour from the shared data repo, which also keeps 30 days of daily history for the days this computer was off (auctionhouse.fyi adds little for Forever). Too few days yet? Tick “Short history” for provisional results from 3 days. Strategies that need a demand estimate also need Blizzard API data."))
        : null;
      whyEl.replaceChildren(why || "");
      const realOf = (r) => real.items[+String(r.item_key).split(/[|:]/)[0]];
      out.replaceChildren(h("p", { class: "note" }, `${d.evaluated} items evaluated, ${d.opportunities.length} pass the strategy${d.provisional ? ` (${d.provisional} provisional)` : ""}, ${rows.length} pass your filters. AH cut ${pct(d.fees.rate ?? d.fees.cut_rate[d.fees.house_type] ?? Math.max(...Object.values(d.fees.cut_rate)))} applied. Click a row for the calculation.`), demotedNote,
        table([
          // why not to act yet, as chips with the reason on hover and focus (Overhaul slice 3)
          { key: "name", label: "Item", wrap: true, render: (r) => h("div", {}, r.provisional || r.demoted
              ? h("span", { class: "why-cell" }, qname(r.name, null, r.item_key), r.provisional ? whyChip("provisional", "Under the strategy's usual days of history: check the price chart before buying.", "warn") : null,
                  r.demoted ? whyChip("demoted", `The Scorecard demoted ${r.demoted.dimension} ${r.demoted.value}: it lost money after fees (${r.demoted.n} signals).`, "bad") : null)
              : qname(r.name, null, r.item_key),
            // phones (0.24.1, as the Desk's narrowFigures): Net profit, ROI, days and trust stack under the item, where
            // those columns are dropped (.narrow-hide); not in the CSV (the columns are)
            h("div", { class: "narrow-only sub", "data-narrow-figures": "1", "data-csv": "" },
              "Net profit ", money(r.expected_net_profit), ` · ROI ${pct(r.roi)} · ${r.est_days_to_sell ?? "n/a"} d`,
              h("div", { class: "kpi-trust" }, trustBadge(r, { compact: true })))) },
          { key: "buy_below", label: "Buy ≤", num: true, render: (r) => money(r.buy_below) },
          { key: "units_available", label: "Units", num: true, prio: 3 },
          { key: "acquisition_cost", label: "Cost", num: true, prio: 3, render: (r) => money(r.acquisition_cost, { compact: true }) },
          { key: "expected_resale_unit", label: "Resale", num: true, prio: 3, tip: "Expected resale price each", render: (r) => money(r.expected_resale_unit) },
          { key: "ah_cut_total", label: "AH cut", num: true, prio: 2, render: (r) => money(r.ah_cut_total, { compact: true }) },
          { key: "expected_net_profit", label: "Net profit", num: true, cls: "narrow-hide", render: (r) => money(r.expected_net_profit, { compact: true }) },
          { key: "impact_cost", label: "Impact*", num: true, prio: 2, tip: "Estimated resale drop from selling this many into the market (already taken off Net profit)", render: (r) => impactCell(r.impact_pct == null ? null : { pct: r.impact_pct, cost: r.impact_cost, basis: r.impact_basis }) },
          { key: "deposit_risk", label: "Deposit*", num: true, prio: 2, tip: "Expected deposit cost: lost on each expiry before a sale (already taken off Net profit)", sortVal: (r) => r.deposit_risk && r.deposit_risk.known ? r.deposit_risk.cost : -1, render: (r) => depositCell(r.deposit_risk) },
          { key: "roi", label: "ROI", num: true, cls: "narrow-hide", render: (r) => pct(r.roi) },
          { key: "est_days_to_sell", label: "Days*", num: true, cls: "narrow-hide", tip: "Estimated days to sell", render: (r) => r.est_days_to_sell ?? "n/a" },
          { key: "risk", label: "Risk", tip: "Risk / liquidity", prio: 3, sortVal: (r) => ({ low: 0, medium: 1, high: 2 })[r.risk] ?? 3, render: (r) => h("span", { "data-csv": `${r.risk} / ${r.liquidity}` }, r.risk, h("div", { class: "sub m-0" }, `${r.liquidity} liquidity`)) },
          // your own results only when you have some for a row here; otherwise one line under the table says so
          ...(realOf && rows.some(realOf) ? [realisedCol(realOf, "flip", { prio: 2 })] : []),
          { key: "cart", label: "", render: (r) => Cart.button({ group: "flip", ...cartId(r.item_key), name: r.name, q: r.units_available, max: r.buy_below, from: houseOf(state.market), to: houseOf(state.market), sell: r.expected_resale_unit,
            ...(r.units_available ? { price: r.acquisition_cost / r.units_available, profit: r.expected_net_profit / r.units_available, seen: r.data_as_of } : {}) }) }],
          rows, { id: "flips", trust: { cls: "narrow-hide" }, sort: { key: "expected_net_profit", asc: false }, detail: (r) => r.explanation.join("\n") + "\n\nAssumptions:\n- " + r.assumptions.join("\n- "),
            empty: "No opportunities with current data. Strategies need several days of history and fresh scans." }),
        rows.length && !rows.some(realOf) ? h("p", { class: "sub m-0 mt-6", "data-no-realised": "1" }, "You realised: no matched results from your Flip Tracker for these items in the last 90 days (the column shows once one has some).") : null);
    } catch (e) { out.replaceChildren(errorBox(e)); }
  }
  [strat, maxRisk, short].forEach((x) => x.addEventListener("change", load));
  // capital planner
  // bankroll and reserve are kept in the app too (settings capital / reserve, GB-160): another browser or the
  // Mac app starts from what you entered last; this browser's copy is the fallback
  const cp = store.get("capital", { bankroll: "", reserve: "", risk: "medium" });
  if (!cp.bankroll && saved.capital) cp.bankroll = fmtGold(saved.capital);
  if (!cp.reserve && saved.reserve) cp.reserve = fmtGold(saved.reserve);
  const bank = h("input", { type: "text", placeholder: "e.g. 50g", value: cp.bankroll });
  const reserve = h("input", { type: "text", placeholder: "e.g. 10g", value: cp.reserve });
  const risk = h("select", {}, ["low", "medium", "high"].map((r) => h("option", { value: r, selected: r === cp.risk }, r)));
  const plan = h("div");
  async function runPlan(e) {
    e.preventDefault();
    store.set("capital", { bankroll: bank.value, reserve: reserve.value, risk: risk.value });
    saveCapital(bank.value, reserve.value, saved);
    plan.replaceChildren(loading());
    try {
      const p = await post("/api/capital-plan?" + mq(), { bankroll: bank.value || "0", reserve: reserve.value || "0", risk_tolerance: risk.value, strategy: strat.value, include_demoted: !!store.get("flip.demoted", false) });
      plan.replaceChildren(h("p", { class: "note" }, estTag(), " Investable ", money(p.summary.investable), " · per-item cap ", money(p.summary.per_item_cap), " · allocated ", money(p.summary.allocated), " · kept in reserve ", money(p.summary.reserve_kept), " · expected profit (estimate) ", money(p.summary.expected_profit),
          p.summary.demoted_skipped ? ` · ${p.summary.demoted_skipped} row(s) from rules the Scorecard demoted left out` : ""),
        table([{ key: "item_key", label: "Item" }, { key: "units", label: "Units", num: true }, { key: "cost", label: "Cost", num: true, render: (r) => money(r.cost) },
          { key: "expected_profit", label: "Exp. profit", num: true, render: (r) => money(r.expected_profit) }, { key: "roi", label: "ROI", num: true, render: (r) => pct(r.roi) }, { key: "risk", label: "Risk" }],
          p.allocations, { id: "alloc", trust: true, empty: "Nothing to allocate under these rules." }));
    } catch (err) { plan.replaceChildren(errorBox(err)); }
  }
  load();
  return h("div", { class: "grid" },
    filterBar(h("label", {}, "Strategy", strat), h("label", {}, "Min profit", minProfit), h("label", {}, "Min ROI %", minRoi),
      h("label", {}, "Max risk", maxRisk), h("label", {}, "Min confidence", minConf),
      h("label", { title: "Let strategies run on 3+ days of history instead of their usual 7–30. Results are marked provisional (lower confidence, high risk). The addon's Deals tab follows this setting." }, short, " Short history"),
      h("button", { class: "primary", onclick: load }, "Apply")),
    desc, panel(["Same-house flips", estTag("estimates")], {}, out), whyEl,
    // the capital cards as their own titled group, not trailing the flip list (Stage 6, audit "Flips")
    panelGroup("Capital: what to do with your gold",
      capitalRankCard(() => strat.value),
      card(["Capital allocation", info("Greedy by risk-adjusted ROI with a 25% per-item cap; your reserve is never allocated.")],
        h("form", { class: "inline", onsubmit: runPlan }, h("label", {}, "Available gold ", bank), h("label", {}, "Emergency reserve ", reserve), h("label", {}, "Risk tolerance ", risk), h("button", { class: "primary" }, "Plan")), plan)),
    h("p", { class: "note" }, "* Days to sell assumes you capture your share of sales (measured from your own auctions where known; otherwise assumed from the number of competing listings, 25% at most) of estimated demand (item page, Your sales at this house, shows which). Resale is anchored to the 30-day median, never to a current spike."));
});

// the capital planner's amounts, kept in the app (settings capital / reserve); a failed save only says so
// `saved` (the settings the page loaded): an emptied field clears the kept amount (null), otherwise the old
// amount came back on the next visit (TAB-APPA-017)
function saveCapital(bankroll, reserve, saved) {
  const body = {};
  if (bankroll.trim()) body.capital = bankroll.trim();
  else if (saved && saved.capital) body.capital = null;
  if (reserve.trim()) body.reserve = reserve.trim();
  else if (saved && saved.reserve) body.reserve = null;
  if (!Object.keys(body).length) return Promise.resolve(undefined);
  return saveControl(() => post("/api/settings", body), { what: "bankroll and reserve",
    ok: (x) => { if (saved && x) { saved.capital = x.capital; saved.reserve = x.reserve; } } });
}
function saveFlipStrategy(sel) {
  const prev = sel.dataset.saved || null;
  return saveControl(() => post("/api/settings", { flip_strategy: sel.value }), { what: "strategy for alerts",
    ok: (x) => { sel.dataset.saved = x.flip_strategy || sel.value; },
    set: (v) => { if (v) sel.value = v; }, prev, reload: async () => (await api("/api/settings")).flip_strategy });
}
// sales/day for display: whole numbers once it's 100+, one decimal below
const perDay = (v) => v == null ? "n/a" : v >= 100 ? Math.round(v).toLocaleString() : String(Math.round(v * 10) / 10);
// Demand marker: level pill + units/day; tooltip says how it was measured and days to sell.
function demandPill(m, units) {
  if (!m) return "n/a";
  const cls = { high: "ok", medium: "ok", low: "warn", "none seen": "bad", unknown: "" }[m.level] ?? "";
  const tip = m.units_per_day === null
    ? `No estimate: ${m.note || "not enough data"}.${m.units_listed ? ` ${m.units_listed} listed now` : ""}${m.typical_listed ? `, ~${m.typical_listed} typically` : ""}.`
    : `~${m.units_per_day} sold/day${m.lo80 != null ? ` (80% range ${m.lo80}–${m.hi80})` : ""}, trust: ${m.trust || "?"}. ${m.note || ""}${m.days_to_sell !== null ? ` Selling ${units} at ${pct(m.share ?? 0.25)}${m.share_basis && m.share_basis.source === "yours" ? " (your measured share)" : ""} of the low end: ~${m.days_to_sell} day(s).` : ""}${m.units_listed ? ` ${m.units_listed} listed now.` : ""}`;
  const k = m.units_per_day !== null ? m.demand_external : null;          // flipping/crossah.demand_marker
  const cav = xsCaveats(m).map((x) => " " + x[2]).join("");                   // TSM recorded none, your own sales floor
  return h("span", { title: (k ? XS_MARK[k][1] + " " + tip : tip) + cav }, h("span", { class: "pill " + cls }, m.level),
    m.units_per_day !== null ? h("span", { class: "muted" }, ` ${perDay(m.units_per_day)}/d${m.trust && m.trust !== "good" ? ` (${m.trust})` : ""}${m.days_to_sell !== null ? ` · ${m.days_to_sell}d` : ""}`) : null,
    xsMark(k));
}

// ── 4b. Neutral <-> faction auction house flips ─────────────────────────────
function marketLabel(id) {
  const m = String(id || "").match(/^forever\.(\w+)\.(\w+)\.(alliance|horde|neutral)$/);
  // a Blizzard-numbered house not matched to a ruleset yet: "US house 114 · Horde", not the raw id
  const b = !m && String(id || "").match(/^forever\.(\w+)\.house-(\d+)$/);
  if (b) {
    const mk = ((state.status && state.status.markets) || []).find((k) => k.market_id === id);
    const f = mk && mk.faction && mk.faction !== "vendor" ? " · " + mk.faction[0].toUpperCase() + mk.faction.slice(1) : "";
    return `${b[1].toUpperCase()} house ${b[2]}${f}`;
  }
  if (!m) return id;
  const rs = { pvp: "PvP", normal: "Normal", rp: "RP", rppvp: "RP-PvP" }[m[2]] || m[2];
  return `${m[1].toUpperCase()} ${rs} · ${m[3] === "neutral" ? "Neutral (Gadgetzan/Booty Bay/Everlook)" : m[3][0].toUpperCase() + m[3].slice(1)}`;
}

route("cross", "Neutral ⇄ Faction Flips", async () => {
  if (!state.market) return noMarket();
  const fs = store.get("cross.filters", { dir: "both", minProfit: "", minRoi: "15", demand: "any", capital: "", share: "100", quest: "any", planFrom: "cart" });
  const planFrom = h("select", {}, [["cart", "My cart"], ["all", "All flips (best return first)"]]
    .map(([v, l]) => h("option", { value: v, selected: v === (fs.planFrom || "cart") }, l)));
  // the cart's Neutral/Faction items, as a short code so a cached plan is never reused after the cart changes
  const cartSig = () => { let x = 0; for (const c of Cart.items) if (c.group === "cross") for (const ch of `${c.id}${c.from}${c.to}${c.q}`) x = (x * 31 + ch.charCodeAt(0)) | 0; return (x >>> 0).toString(36); };
  const questSel = h("select", {}, [["any", "All items"], ["all", "Quest items only"], ["side", "Quest items wanted on the selling side"]]
    .map(([v, l]) => h("option", { value: v, selected: v === (fs.quest || "any") }, l)));
  const demandSel = h("select", {}, [["any", "Any (incl. unknown)"], ["known", "Known demand only"], ["low", "Low or better"], ["medium", "Medium or better"], ["high", "High"]]
    .map(([v, l]) => h("option", { value: v, selected: v === (fs.demand || "any") }, l)));
  const dir = h("select", {}, [["both", "Both directions"], ["neutral_to_faction", "Buy at Neutral → sell at faction"], ["faction_to_neutral", "Buy at faction → sell at Neutral"]]
    .map(([v, l]) => h("option", { value: v, selected: v === fs.dir }, l)));
  const minProfit = h("input", { type: "text", placeholder: "e.g. 5g", value: fs.minProfit });
  const minRoi = h("input", { type: "number", step: "1", min: 0, placeholder: "%", value: fs.minRoi });
  const capital = h("input", { type: "text", placeholder: "e.g. 500g (blank = no limit)", value: fs.capital || "", class: "w-170" });
  const share = h("input", { type: "number", step: "5", min: 5, max: 100, value: fs.share || "100", class: "w-70" });
  const useGold = h("button", { title: "Fill in the gold all your characters hold", onclick: async () => {
    try { const o = await api("/api/overview?" + mq()); if (o.total_gold == null) { toast("Your total gold is not known: " + (o.total_gold_basis || "no gold snapshot yet")); return; } capital.value = fmtGold(o.total_gold); load(); } catch (e) { toast(e.message); } } }, "All my gold");
  const out = h("div", {}, loading());
  const cartEl = cartCard();
  const cartButton = (o, units, max) => { const [from, to] = o.direction.split(" -> ");
    // price limit: the dearest listing the plan actually buys, +5% for small moves (never the break-even)
    // (the API sends the dearest listing of the row's own units as buy_top; tiers when it has them, TAB-APPB-006)
    let top = 0, acc = 0;
    for (const [u, q] of (o.tiers || []).slice().sort((a, b) => a[0] - b[0])) { top = u; acc += q; if (acc >= units) break; }
    if (!top && o.buy_top && units >= (o.units || 0)) top = o.buy_top;
    if (top) max = Math.min(max, Math.ceil(top * 1.05));
    return Cart.button({ group: "cross", ...cartId(o.item_key), name: o.name, q: units, max, from, to, sell: o.sell_unit, ...crossPrice(o) }); };
  const scanLine = (label, s) => h("div", { class: "row between my-3" },
    h("span", {}, label), s ? fresh(s.observed_at, 6) : h("span", { class: "pill bad" }, "never scanned"));
  async function load() {
    const f = { dir: dir.value, minProfit: minProfit.value, minRoi: minRoi.value, demand: demandSel.value, capital: capital.value, share: share.value, quest: questSel.value, planFrom: planFrom.value };
    store.set("cross.filters", f);
    out.replaceChildren(loading("Comparing auction houses…"));
    try {
      const roi = f.minRoi === "" ? "" : String(Math.max(0, +f.minRoi) / 100);
      const cap = f.capital.trim() ? parseMoney(f.capital) : 0;
      if (f.capital.trim() && !cap) { out.replaceChildren(emptyPanel("Couldn't read the capital. Use e.g. 500g, 120g 50s or 25000 (copper).")); return; }
      if (moneyUnreadable(f.minProfit)) { out.replaceChildren(UNREADABLE_MONEY("minimum profit")); return; }
      const sh = Math.min(100, Math.max(5, +f.share || 100)) / 100;
      const realP = realisedHistory();
      const d = await api("/api/cross-ah?" + mq("&min_roi=" + roi + (cap ? `&capital=${cap}&max_share=${sh}&dir=${f.dir}&demand=${f.demand}&min_profit=${f.minProfit ? parseMoney(f.minProfit) : 0}&quest=${f.quest}&plan_from=${f.planFrom}${f.planFrom === "cart" ? "&cv=" + cartSig() : ""}` : "")));
      if (!d.pairs.length) {
        out.replaceChildren(emptyPanel(d.no_pair_reason || "Choose your faction or neutral market in the market selector (top right)."));
        return;
      }
      const houses = card(["Your auction house data", info("Both houses need recent scans. You can only buy what's listed now, so the buy side must be scanned within the last 6 hours; prices also move while you travel.")],
        ...d.pairs.flatMap((p) => [scanLine(`Last ${p.faction ? p.faction[0].toUpperCase() + p.faction.slice(1) : "faction"} house scan`, p.faction_last_scan),
          scanLine("Last Neutral house scan", p.neutral_last_scan)]),
        d.pairs.some((p) => !p.neutral_last_scan)
          ? h("p", { class: "note" }, "No neutral scan yet. Visit the auctioneer in Gadgetzan, Booty Bay or Everlook and run a scan with the addon; the Scanner tab shows \"Neutral house\" when it's detected. auctionhouse.fyi and the Blizzard API don't cover the neutral house, so its prices only come from your scans.")
          : null);
      const real = await realP;
      const mp = f.minProfit ? parseMoney(f.minProfit) : 0;
      const rank = { unknown: -1, "none seen": 0, low: 1, medium: 2, high: 3 };
      const need = { any: -2, known: 0, low: 1, medium: 2, high: 3 }[f.demand || "any"];
      const rows = d.opportunities.filter((o) => o.profit >= mp
        && (f.dir === "both" || (f.dir === "neutral_to_faction") === o.direction.startsWith("neutral"))
        && rank[(o.sell_demand || {}).level || "unknown"] >= need
        && (f.quest === "any" || (o.quest && (f.quest === "all" || questFor(o.quest, sellSide(o))))));
      const why = (d.rejection_reasons || []).length
        ? card(["Why items were skipped"], ...d.rejection_reasons.map((r) => h("div", { class: "row between my-3" },
            h("span", {}, r.reason), h("span", { class: "pill" }, r.count + " item" + (r.count === 1 ? "" : "s")))))
        : null;
      const qd = d.quest_data;
      const questNote = f.quest !== "any" && (!qd || qd.state !== "complete")
        ? h("p", { class: "note warn" }, qd && qd.message ? `Quest data isn't loaded yet: ${qd.message}. It retries every few hours.` : "Quest data is still downloading (QuestieDB, about 1 MB, a minute or two after the app starts).")
        : null;
      const dirLabel = (o) => o.direction.split(" -> ").map((x) => x[0].toUpperCase() + x.slice(1)).join(" → ");
      const crossImpact = (r) => impactCell(r.impact_pct == null ? { pct: null, basis: r.impact_basis || "No sales estimate at the other house: impact not estimated" } : { pct: r.impact_pct, cost: r.impact_cost, basis: r.impact_basis });
      const p = d.plan;
      const CHECK_ROI = 3;   // above 300% something is usually off: a mistyped listing (often already sold), wrong item, stale scan
      const roiCell = (r) => r.roi >= CHECK_ROI
        ? h("span", { title: "Unusually high. Common causes: a mistyped or 1-copper listing that may already be gone, a stale scan, or an item with very different variants. Check the listing in game before buying." },
            pct(r.roi), " ", h("span", { class: "pill warn" }, "check"))
        : pct(r.roi);
      const suspect = p ? p.rows.filter((r) => r.roi >= CHECK_ROI) : [];
      const suspectProfit = suspect.reduce((a, r) => a + r.profit, 0);
      const pc = d.plan_cart;
      const fromCart = !!pc;
      const planCard = p && fromCart && pc.items === 0 ? card(["Spending plan for " + fmtGold(p.capital)],
          emptyState("Your cart has no Neutral ⇄ Faction items yet. Press + Cart on the rows you want to buy (and set how many in the cart); the plan then spends your capital on those only. Or choose “All flips” under Plan from."))
        : p ? card([fromCart ? `Spending plan for ${fmtGold(p.capital)} from your cart (${pc.used} of ${pc.items} item${pc.items === 1 ? "" : "s"})` : "Spending plan for " + fmtGold(p.capital),
          info((fromCart ? "Only the Neutral ⇄ Faction items in your cart, up to the quantity set in the cart. " : "") + "Your capital split across these flips: the units that return the most per gold are bought first (the cheapest listings of the best-margin items), up to what each house can absorb" + (p.max_share < 1 ? ` and ${pct(p.max_share)} of your capital per item` : "") + ". Expected profit assumes every unit sells at the price shown.")],
        fromCart && pc.missing.length ? h("p", { class: "note warn" }, `Not in today's flips (the price moved, it sold out, or it's no longer profitable after the cut): ${pc.missing.map((m) => m.name || "item " + m.item_key).join(", ")}. The plan leaves them out.`) : null,
        h("div", { class: "metric-row" },
          metric("Spend", money(p.spent)),
          metric("Left over", money(p.left)),
          metric(["Expected profit ", estTag()], money(p.profit)),
          metric("Return", p.spent ? pct(p.profit / p.spent) : "n/a")),
        suspect.length ? h("p", { class: "note warn" }, money(suspectProfit), ` of the expected profit comes from ${suspect.length} item${suspect.length === 1 ? "" : "s"} with a return above ${pct(CHECK_ROI)} (marked "check"). Returns that high usually mean a mispriced listing that may already be sold, or a stale scan. Look at the listing in game before buying; click the row for the numbers.`) : null,
        p.rows.length ? table([
          { key: "name", label: "Item", render: (r) => qname(r.name, null, r.item_key) },
          { key: "direction", label: "Buy → Sell", render: dirLabel },
          { key: "units", label: "Buy", num: true },
          { key: "max_buy", label: "Pay up to", num: true, render: (r) => money(r.max_buy) },
          { key: "cost", label: "Cost", num: true, render: (r) => money(r.cost) },
          { key: "sell_unit", label: "Sell at", num: true, render: (r) => money(r.sell_unit) },
          { key: "profit", label: "Profit", num: true, render: (r) => money(r.profit) },
          { key: "impact_cost", label: "Impact*", num: true, tip: "Estimated drop in the sell price from selling this many at the other house (already taken off Profit)", render: crossImpact },
          { key: "deposit_risk", label: "Deposit*", num: true, tip: "Expected deposit cost at the house you sell to (already taken off Profit)", sortVal: (r) => r.deposit_risk && r.deposit_risk.known ? r.deposit_risk.cost : -1, render: (r) => depositCell(r.deposit_risk) },
          { key: "roi", label: "ROI", num: true, render: roiCell },
          { key: "sell_demand", label: "Demand (sell side)", sortVal: (r) => (r.sell_demand && r.sell_demand.units_per_day) ?? -1, render: (r) => demandPill(r.sell_demand, r.units) },
          { key: "cart", label: "", render: (r) => { const o = d.opportunities.find((x) => x.item_key === r.item_key && x.direction === r.direction); return o ? cartButton(o, r.units, r.max_buy) : ""; } }],
          p.rows, { id: "crossplan", trust: { row: (r) => d.opportunities.find((x) => x.item_key === r.item_key && x.direction === r.direction) || r }, sort: { key: "profit", asc: false }, detail: (r) => {
            const o = d.opportunities.find((x) => x.item_key === r.item_key && x.direction === r.direction);
            return o ? o.explanation.join("\n") + "\n\nAssumptions:\n- " + o.assumptions.join("\n- ") : "";
          } })
          : emptyState("Nothing to buy with this amount."),
        p.rows.length ? h("div", { class: "row end mt-8" },
          fromCart ? h("button", { class: "primary", title: "Sets each cart item to the quantity and price limit in this plan, ready to Send to game", onclick: () => {
            let n = 0;
            for (const r of p.rows) {
              const [from, to] = r.direction.split(" -> ");
              // a line saved before lines kept their variant (no var) is this item's line too
              const c = Cart.find({ group: "cross", ...cartId(r.item_key), from, to })
                || Cart.items.find((x) => x.group === "cross" && !x.var && +x.id === baseId(r.item_key) && x.from === from && x.to === to);
              if (c) { c.q = r.units; c.max = r.max_buy; n++; }
            }
            Cart.save(false); toast(`Cart updated: ${n} item${n === 1 ? "" : "s"} set to this plan. Items the plan didn't fund keep their quantity.`);
          } }, "Set cart to this plan")
          : h("button", { class: "primary", onclick: () => {
            const adds = p.rows.map((r) => { const o = d.opportunities.find((x) => x.item_key === r.item_key && x.direction === r.direction); if (!o) return null;
              const [from, to] = o.direction.split(" -> "); return { group: "cross", ...cartId(o.item_key), name: o.name, q: r.units, max: r.max_buy, from, to, sell: o.sell_unit, ...crossPrice(o) }; }).filter(Boolean);
            const n = cartAddMany(adds); if (n) toast(addedOf(n, adds.length) + " to the cart");
          } }, "Add whole plan to cart")) : null) : null;
      const xsRows = rows.filter((r) => (r.sell_demand && r.sell_demand.demand_external) || (r.buy_demand && r.buy_demand.demand_external));
      out.replaceChildren(houses, questNote, planCard,
        h("p", { class: "note" }, `${d.evaluated} items seen at both houses, ${d.opportunities.length} profitable at ${pct(d.min_roi)}+ ROI before market impact and the deposit (the ROI column is after them, so it can be lower), ${rows.length} pass your filters. Cut: ${pct(d.fees.cut_rate.faction)} when selling at a faction house, ${pct(d.fees.cut_rate.neutral)} at the Neutral house. Click a row for the calculation.`),
        why,
        xsRows.length ? h("div", { class: "row wrap gap-8 ai-c", "data-xs-cross": "1" }, whyChip(`${xsRows.length} demand figure(s) marked ext`, "TSM users' recorded sales stand in for, are blended into, or flag Gold Intel's own estimate: the mark's tooltip says which.", "warn"),
          evidenceTag("third_party"), xsCreditsOf(d, { cls: "m-0" })) : null,
        table([
          { key: "name", label: "Item", render: (r) => qname(r.name, null, r.item_key) },
          { key: "cart", label: "", render: (r) => cartButton(r, r.units, r.buy_below) },
          { key: "direction", label: "Buy → Sell", render: dirLabel },
          { key: "quest", label: "Quest", sortVal: (r) => r.quest ? r.quest.quests : -1, render: (r) => questPill(r.quest, sellSide(r)) },
          { key: "buy_below", label: "Buy ≤", num: true, render: (r) => money(r.buy_below) },
          { key: "units", label: "Units", num: true, render: (r) => r.limited_by === "capital"
              ? h("span", { title: `Your capital buys ${r.units}; ${r.units_max} are worth buying` }, `${r.units} `, h("span", { class: "sub" }, `/ ${r.units_max}`))
              : h("span", { title: r.limited_by === "listings" ? "All listings at or below the buy price" : r.limited_by === "impact" ? `Cut back from ${r.units_max}: selling more at the other house would lower the price by more than the extra units make (market impact)` : "What the other house can absorb" }, String(r.units), r.limited_by === "impact" ? h("span", { class: "sub" }, ` / ${r.units_max}`) : null) },
          { key: "cost", label: "Cost", num: true, render: (r) => money(r.cost) },
          { key: "sell_unit", label: "Sell at", num: true, render: (r) => money(r.sell_unit) },
          { key: "cut_total", label: "AH cut", num: true, render: (r) => money(r.cut_total) },
          { key: "profit", label: "Profit", num: true, render: (r) => money(r.profit) },
          { key: "impact_cost", label: "Impact*", num: true, tip: "Estimated drop in the sell price from selling this many at the other house, from that house's listing depth and sales (already taken off Profit; the quantity is cut back where selling more would cost more than it makes)", render: crossImpact },
          { key: "deposit_risk", label: "Deposit*", num: true, tip: "Expected deposit cost at the house you sell to (already taken off Profit)", sortVal: (r) => r.deposit_risk && r.deposit_risk.known ? r.deposit_risk.cost : -1, render: (r) => depositCell(r.deposit_risk) },
          { key: "roi", label: "ROI", num: true, render: roiCell },
          { key: "sell_demand", label: "Demand (sell side)", sortVal: (r) => (r.sell_demand && r.sell_demand.units_per_day) ?? -1, render: (r) => demandPill(r.sell_demand, r.units) },
          { key: "buy_demand", label: "Buy side", sortVal: (r) => (r.buy_demand && r.buy_demand.units_per_day) ?? -1, render: (r) => demandPill(r.buy_demand) },
          { key: "risk", label: "Risk" },
          realisedCol((r) => real.items[+String(r.item_key).split(/[|:]/)[0]], "flip"),
          { key: "buy_observed_at", label: "Buy data", render: (r) => fresh(r.buy_observed_at, 6) },
          { key: "sell_observed_at", label: "Sell data", render: (r) => fresh(r.sell_observed_at, 6) }],
          rows, { id: "cross", trust: true, sort: { key: "profit", asc: false }, detail: (r) => r.explanation.join("\n") + questDetail(r.quest) + "\n\nAssumptions:\n- " + r.assumptions.join("\n- "),
            empty: "No profitable transfers with current data. Scan both houses within a few hours of each other for the best results." }));
    } catch (e) { out.replaceChildren(errorBox(e)); }
  }
  dir.addEventListener("change", load);
  demandSel.addEventListener("change", load);
  questSel.addEventListener("change", load);
  planFrom.addEventListener("change", load);
  let lastSig = null;
  let replanTimer = null;
  // several + Cart clicks in a row re-plan once, after the last one
  const replan = () => {
    if (planFrom.value !== "cart" || !capital.value.trim()) return;
    const sig = cartSig();
    if (lastSig !== null && sig !== lastSig) { clearTimeout(replanTimer); replanTimer = setTimeout(load, 700); }
    lastSig = sig;
  };
  replan.el = out; Cart.subscribe(replan);
  load();
  return h("div", { class: "grid" },
    filterBar(h("label", {}, "Direction", dir), h("label", {}, "Min profit", minProfit), h("label", {}, "Min ROI %", minRoi),
      h("label", {}, "Demand", demandSel),
      h("label", { title: "Items quests ask you to bring (QuestieDB's Forever quest data). Questers buy these steadily, and faction-only quests often leave a gap between houses." }, "Items", questSel),
      h("label", { title: "How much gold you'll spend. Each row then shows what that amount buys, and a plan splits it across rows." }, "Capital", capital), useGold,
      h("label", { title: "Most of your capital to put into one item in the plan" }, "Max per item %", share),
      h("label", { title: "My cart: the plan spends only on the Neutral ⇄ Faction items you added with + Cart. All flips: it picks from every row that passes your filters." }, "Plan from", planFrom),
      h("button", { class: "primary", onclick: load }, "Apply")),
    h("p", { class: "note" }, "Buy at one auction house, carry the items to the other and sell. Any character can use the Neutral house in Gadgetzan, Booty Bay or Everlook; it keeps 15% of each sale, faction houses keep 5%. Sell prices use the lower of the other house's current lowest listing and its 30-day median, and quantities are capped at what that house can absorb. Enter your capital to see what you can actually afford: each row then shows units your gold buys (of the total worth buying), and a spending plan splits it across the best rows."),
    cartEl, out);
});

// ── Cart: things to buy, from any page, sent to the in-game AH panel (Shopping tab) ──
// Entry: { k, group, id, name, q, max (pay up to), from (house to buy at, or "vendor"), to (house/"vendor"/""),
//          sell (expected sale price), why (short note: recipe, event...) }
const CART_GROUPS = { cross: "Neutral ⇄ Faction", flip: "Resale flip", swing: "Swing trade", event: "Content event",
  craft: "Crafting materials", shuffle: "Shuffle", disenchant: "To disenchant", vendor: "AH → vendor", vendor_ah: "Vendor → AH", item: "Picked by hand", upgrade: "Gear upgrade" };
const HOUSE_NAME = { neutral: "Neutral", alliance: "Alliance", horde: "Horde", vendor: "a vendor", "": "" };
const houseOf = (m) => { const x = String(m || "").match(/\.(alliance|horde|neutral)$/); if (x) return x[1];
  // Blizzard-numbered houses (forever.us.house-110): the market table knows their faction
  const mk = ((state.status && state.status.markets) || []).find((k) => k.market_id === m);
  // unknown (status not loaded yet, provisional house): null, and the cart refuses the line with a
  // message instead of filing it under Horde (GB-069)
  return mk && HOUSE_NAME[mk.faction] && mk.faction !== "vendor" ? mk.faction : null; };
// the base item id of an item key: "9974|bz:12760;" (a variant) -> 9974 (GB-036); null when there's none
const baseId = (key) => { const n = +String(key ?? "").split(/[|:]/)[0]; return Number.isInteger(n) && n > 0 ? n : null; };
// the variant part of an item key ("9974|sfx:1203" -> "sfx:1203"; a plain item -> "")
const keyVar = (key) => { const s = String(key ?? ""); const i = s.indexOf("|"); return i > 0 ? s.slice(i + 1).slice(0, 80) : ""; };
// a cart line's item: the base id the game buys, and the variant (random suffix) it was added for, so two
// variants of one item are two lines (TAB-APPB-008 / APPC-008). Lines saved before carry no var: the base item.
const cartId = (key) => ({ id: baseId(key), var: keyVar(key) });
const Cart = {
  items: [], loaded: false, sent: null, _subs: new Set(),
  // What this page holds from the app (decision 2, GB-004): the keys it loaded (seen), the cart revision
  // they're from (rev) and each line as the app had it (base), so a save can say which lines it changed.
  // The app deletes only seen lines the page left out: a failed load (nothing seen) or a line the game
  // added after the page opened is never deleted by this page's save.
  seen: new Set(), rev: null, base: new Map(), _saving: 0,
  EDIT_FIELDS: ["group", "id", "var", "name", "q", "q0", "max", "from", "to", "sell", "why", "price", "seen", "profit", "added", "market"],
  sig(c) { return JSON.stringify(this.EDIT_FIELDS.map((f) => c[f] ?? null)); },
  adopt(r) {
    this.items = r.items || [];
    this.seen = new Set(this.items.map((c) => c.k));
    this.base = new Map(this.items.map((c) => [c.k, this.sig(c)]));
    if (r.rev !== undefined) this.rev = r.rev;
    this.loaded = true; this.loadFailed = false;
  },
  edited() { return this.items.filter((c) => this.base.get(c.k) !== this.sig(c)).map((c) => c.k); },
  dirty() { return !!this.unsaved || this.edited().length > 0 || [...this.seen].some((k) => !this.items.some((c) => c.k === k)); },
  key() { return "c" + Date.now().toString(36) + Math.floor(Math.random() * 46656).toString(36); },
  same(a, b) { return a.group === b.group && +a.id === +b.id && (a.var || "") === (b.var || "") && a.from === b.from && (a.to || "") === (b.to || "") && (a.why || "") === (b.why || ""); },
  find(e) { return this.items.find((c) => this.same(c, e)); },
  // An edit the app couldn't save (busy database, app restarting, offline) is kept in this browser
  // (gi.cart.unsaved, with the keys it had seen) and saved again by itself, also after a reload (GI-080).
  // It wins over the app's copy for the lines it changed because it is the newer edit.
  async load() {
    const unsaved = store.get("cart.unsaved", null);
    try { this.adopt(await api("/api/cart")); }
    catch {
      // not loaded: nothing is seen, so a save can't delete anything; try again shortly (APP-003)
      this.loadFailed = true;
      clearTimeout(this._reload); this._reload = setTimeout(() => { if (!this.loaded) this.load(); }, 5000);
    }
    if (unsaved && Array.isArray(unsaved.items)) {
      this.items = unsaved.items;
      if (Array.isArray(unsaved.seen)) this.seen = new Set(unsaved.seen.filter((k) => this.seen.has(k) || !this.loaded));
      else this.seen = new Set();      // stored by an older page: merge only, delete nothing
      if (unsaved.base) this.base = new Map(Object.entries(unsaved.base).filter(([k]) => !this.loaded || this.base.has(k)));
      this.changed(); this.save(false); return;
    }
    this.changed();
  },
  _retry: null, _retryN: 0,
  // Resolves to true when every line the page sent is in the app's cart; lines the app couldn't store
  // are named in a message, never shown as added (GB-036).
  // extra: more fields for the app (Send to game: fit = the Cart page's "Fit to my capital" when it is on,
  // so the game gets the split's quantities; without it the full quantities)
  async save(send, extra) {
    if (send) { this.sending = true; this.sent = null; this.changed(); }
    const since = Date.now() - 2000;
    clearTimeout(this._retry);
    const mine = this.items;
    const body = { items: mine, seen: [...this.seen], edited: this.edited(), send: !!send, market: state.market, ...(extra || {}) };
    if (this.rev !== null) body.base_rev = this.rev;
    let ok = false;
    this._saving++;
    try {
      const r = await post("/api/cart", body);
      if (this.items === mine) this.adopt(r);      // an edit made meanwhile is saved by its own call
      else {                                        // keep that edit; learn which of the sent lines the app stored
        const sentK = new Set(mine.map((c) => c.k));
        for (const c of r.items || []) if (sentK.has(c.k)) { this.seen.add(c.k); if (this.base.get(c.k) === undefined) this.base.set(c.k, this.sig(c)); }
      }
      store.set("cart.unsaved", null); this._retryN = 0; this.unsaved = false;
      const dropped = r.dropped || [];
      ok = !dropped.length;
      if (dropped.length) toast(`Not in the cart: ${dropped.slice(0, 3).map((d) => `${d.name || "item"} (${d.why})`).join("; ")}${dropped.length > 3 ? ` and ${dropped.length - 3} more` : ""}`);
      if (send) this.fitSent = r.fit_sent || null;
      if (send && !r.sending) { this.sending = false; this.sent = r.addon_data || { state: "disabled" }; }
      else if (send) this.waitForFile(since);
    } catch (e) {
      this.sending = false;
      if (send) this.sent = { state: "error", error: /not found|404/i.test(e.message) ? "the app is older than this page: quit and restart Gold Intel, then try again" : e.message };
      const permanent = e.status >= 400 && e.status < 500 && ![401, 403, 408, 409, 429].includes(e.status);   // the app refused this cart: retrying won't help
      if (permanent) { store.set("cart.unsaved", null); toast("Couldn't save the cart: " + e.message); }
      else {
        store.set("cart.unsaved", { at: Date.now(), items: this.items, seen: [...this.seen], base: Object.fromEntries(this.base) }); this.unsaved = true;
        const wait = Math.min(120_000, 5000 * 2 ** this._retryN++);
        this._retry = setTimeout(() => this.save(false), wait);
        toast((send ? "Couldn't send the cart: " : "Couldn't save the cart: ") + e.message + ` Your edit is kept in this browser and saved again in ${Math.round(wait / 1000)} s.`);
      }
    } finally { this._saving--; }
    this.changed();
    return ok;
  },
  // the app writes the file in the background; ask until it says it's done. Usually a second or two;
  // the very first send builds all the price data too (minutes on a big database)
  async waitForFile(since) {
    for (let i = 0; i < 400; i++) {
      await new Promise((res) => setTimeout(res, 1500));
      let st;
      try { st = await apiFetch("/api/addon-data"); } catch { continue; }
      const done = (st.state === "ok" && st.written_at >= since) || ((st.state === "error" || st.state === "no_addon") && (st.checked_at || 0) >= since);
      if (done) { this.sending = false; this.sent = st; this.changed(); if (st.state === "ok") toast("Cart sent to the game. Now type /reload in WoW: the game reads it only at login or /reload."); return; }
    }
    this.sending = false;
    this.sent = { state: "error", error: "the app is still building the price data; it will finish on its own (see Settings → In-game data)" };
    this.changed();
  },
  put(e) {
    // a line the app can't store is refused here with the reason, not shown as added (GB-036, GB-069)
    const id = +e.id;
    if (!Number.isInteger(id) || id <= 0) { toast(`Can't add ${e.name || "this item"} to the cart: no item id.`); return false; }
    if (!e.from || e.to === null) { toast(`Can't add ${e.name || "this item"}: can't tell which house (Alliance, Horde or Neutral) this market is. Reload the page and try again.`); return false; }
    let have = this.find(e);
    // a line the game already bought from (all or part) added again is a new purchase: a new line, so the
    // game's count of the old one doesn't make it buy nothing (TAB-PAR-006). The old line leaves the cart.
    if (have && (+have.bought || 0) > 0) { const old = have; this.items = this.items.filter((c) => c !== old); have = null; }
    const clean = { group: e.group, id: +e.id, name: e.name || "", q: Math.max(1, Math.round(e.q || 1)), max: Math.max(1, Math.round(e.max || 1)),
      from: e.from, to: e.to || "", sell: Math.round(e.sell || 0), why: (e.why || "").slice(0, 60), market: e.market || state.market || undefined };
    if (e.var) clean.var = String(e.var).slice(0, 80);
    // optional: the unit price the page planned on, when it was observed, and the expected profit per unit
    for (const k of ["price", "seen", "profit"]) if (e[k] !== undefined && e[k] !== null && Number.isFinite(+e[k])) clean[k] = Math.round(+e[k]);
    // optional: the confidence the page showed (conf_effective, 0..1), kept with the prediction for the
    // confidence calibration (services/calibration.py); left out when the page had none, never sent as 0
    if (e.rconf !== undefined && e.rconf !== null && Number.isFinite(+e.rconf) && +e.rconf >= 0 && +e.rconf <= 1) clean.rconf = +e.rconf;
    clean.added = Date.now();          // a fresh (re-)add: the server keeps nothing from an older copy of the line
    if (have) {
      if (clean.price === undefined) { delete have.price; delete have.seen; }      // re-added: the server prices it again
      if (clean.profit === undefined) delete have.profit;
      delete have.check; delete have.q0;          // a re-add is the full quantity again
      Object.assign(have, clean);
    } else this.items.push({ k: this.key(), ...clean });
    return true;
  },
  // lastAdd: the save of the latest add (true when the app stored it), for a page that confirms it
  add(e) { this.lastAdd = this.put(e) ? this.save(false) : Promise.resolve(false); return this.lastAdd; },
  addMany(list) { const n = list.filter((e) => this.put(e)).length; return n ? this.save(false) : Promise.resolve(false); },
  remove(e) { this.items = this.items.filter((c) => !this.same(c, e)); return this.save(false); },
  subscribe(fn) { this._subs.add(fn); },
  changed() {
    for (const fn of [...this._subs]) { if (fn.el && !fn.el.isConnected) { this._subs.delete(fn); continue; } fn(); }
    const a = document.querySelector('#nav-list a[href="#/cart"]');
    if (a) { let b = a.querySelector(".nav-badge"); const n = this.items.length;
      if (n && !b) { b = h("span", { class: "nav-badge" }); a.append(b); }
      if (b) { if (n) b.textContent = n; else b.remove(); } }
  },
  // A "+ Cart" button for one entry; it updates itself when the cart changes.
  button(e, label = "+ Cart") {
    const b = h("button", { class: "pad-pill" });
    const paint = () => { const have = this.find(e); b.className = have ? "" : "primary"; b.textContent = have ? "✓ In cart" : label;
      b.title = have ? "In your cart: click to remove" : `${CART_GROUPS[e.group]}: add ${e.q} to the cart, paying up to ${moneyText(e.max)} each`; };
    b.onclick = (ev) => { ev.stopPropagation(); if (this.find(e)) this.remove(e); else this.add(e); };
    paint.el = b; this.subscribe(paint); paint();
    return b;
  },
};
Cart.load();
// Add several lines; returns how many the cart took (a refused line keeps its own reason toast). The pages'
// "Added N items" counted what they sent, also when the cart refused every line (TAB-APPB-014).
function cartAddMany(list) {
  const n = list.filter((e) => Cart.put(e)).length;
  if (n) Cart.save(false);
  return n;
}
const addedOf = (n, of, what = "item") => (n < of ? `Added ${n} of ${of} ${what}s` : `Added ${n} ${what}${n === 1 ? "" : "s"}`);

// where a material has to go: the crafters of the recipes it's for, and who already holds some
function sendTo(m) {
  const to = m.send_to || [];
  if (!to.length) return h("span", { class: "sub" }, "–");
  const elsewhere = Object.entries(m.held_by || {}).filter(([n]) => !to.includes(n));
  return h("span", { title: elsewhere.length ? "Already held by: " + elsewhere.map(([n, q]) => `${n} (${q})`).join(", ") + " — mail them over" : "" },
    "→ " + to.join(", "), elsewhere.length ? h("span", { class: "sub" }, ` (${elsewhere.map(([n, q]) => `${q} on ${n}`).join(", ")})`) : null);
}

// a crafting plan's materials into the cart, each labelled with the crafts it's for; returns cart keys per item
function planToCart(p, nm) {
  const here = houseOf(state.market);
  const keys = {};
  const adds = p.shopping.filter((m) => m.buy > 0).map((m) => {
    const forTxt = (m.for || []).map((f) => `${f.crafts}× ${f.recipe}`).join(", ");
    const who = (m.send_to || []).length ? ` → ${m.send_to.join("/")}` : "";
    return { group: "craft", id: m.item_id, name: m.name || nm(m.item_id), q: m.buy, max: m.pay_up_to || 1,
      from: m.source === "vendor" ? "vendor" : here, to: "", why: forTxt ? (("for " + forTxt).slice(0, 60 - who.length) + who) : "crafting plan" + who };
  });
  adds.forEach((e) => Cart.put(e));
  for (const e of adds) { const c = Cart.find(e); if (c) (keys[e.id] = keys[e.id] || []).push(c.k); }
  Cart.save(false);
  return keys;
}

// a Neutral/Faction opportunity's planned unit price, its age and profit per unit, for the cart line
const crossPrice = (o) => o.units ? { price: o.cost / o.units, profit: o.profit_per_unit, seen: o.buy_observed_at } : {};
const CHECK_FLAG = { moved_up: ["warn", "price up"], moved_down: ["ok", "price down"], over_limit: ["bad", "over your limit"],
  stale: ["warn", "stale data"], no_data: ["bad", "no data"], vendor: ["", "vendor"] };
// a cart line's trust: the latest re-check's quote when there is one, else what the line was priced on
const cartTrust = (c) => c.from === "vendor" ? { conf: 0.95, basis: "vendor", age: null }
  : c.check && c.check.conf !== undefined ? c.check
  : { conf: c.conf ?? null, basis: c.basis || null, observed_at: c.seen || null };
// "Fit to my capital" (a view: the cart doesn't change): the cart divided by the capital planner's saved
// capital minus its reserve, or the amount typed here. GET /api/cart/allocation (cartalloc.py; in game the
// same split is CartFit.lua). Modes: best return per gold first, or every line scaled alike.
const FIT_MODES = { best: "Best return first", prop: "Proportional" };
const FIT_STATE = { all: ["good", "all fits"], part: ["warn", "part"], none: ["bad", "doesn't fit"], "no price": ["bad", "no price"], done: ["", "bought"] };
function fitQuery(f) {
  const q = new URLSearchParams({ mode: f.mode || "best", house: f.house || "all" });
  if ((f.override || "").trim()) q.set("capital", f.override.trim());
  return "/api/cart/allocation?" + q.toString();
}
function cartCard(onlyGroup) {
  const el = h("div", {});
  const fit = { opts: store.get("cart.fit", { on: false, mode: "best", house: "all", override: "" }), res: null, sig: "", error: null };
  const fitSig = () => JSON.stringify([fitQuery(fit.opts), Cart.items.map((c) => [c.k, c.q, c.bought || 0, c.max, c.from])]);
  async function loadFit() {
    const sig = fitSig();
    if (!fit.opts.on || onlyGroup || sig === fit.sig) return;
    fit.sig = sig;
    if (Cart.dirty() || Cart._saving) await Cart.save(false);       // the view is of the saved cart
    try { fit.res = await api(fitQuery(fit.opts)); fit.error = null; }
    catch (e) { fit.res = null; fit.error = e.message; }
    if (fit.sig === sig) paint();
  }
  const setFit = (patch) => { fit.opts = { ...fit.opts, ...patch }; store.set("cart.fit", fit.opts); fit.sig = ""; paint(); loadFit(); };
  function fitPanel() {
    const o = fit.opts, r = fit.res;
    const on = h("input", { type: "checkbox", checked: !!o.on, onchange: (e) => setFit({ on: e.target.checked }) });
    const mode = h("select", { onchange: (e) => setFit({ mode: e.target.value }) },
      Object.entries(FIT_MODES).map(([v, l]) => h("option", { value: v, selected: v === (o.mode || "best") }, l)));
    const house = h("select", { onchange: (e) => setFit({ house: e.target.value }) },
      [["all", "All houses"], ["neutral", "Neutral"], ["alliance", "Alliance"], ["horde", "Horde"], ["vendor", "Vendors"]]
        .map(([v, l]) => h("option", { value: v, selected: v === (o.house || "all") }, l)));
    const amount = h("input", { type: "text", placeholder: "saved capital", value: o.override || "", style: { width: "110px" },
      title: "Divide this amount instead of the capital planner's saved capital minus reserve (e.g. 500g). Empty: the saved one.",
      onchange: (e) => { const v = e.target.value.trim(); if (v && !parseMoney(v)) { toast("Couldn't read that amount. Use e.g. 500g or 12g 30s."); return; } setFit({ override: v }); } });
    let summary = null;
    if (o.on && fit.error) summary = h("span", { class: "sub warn" }, "Couldn't divide the cart: " + fit.error);
    else if (o.on && r) {
      const src = r.source === "override" ? "the amount typed" : r.source === "saved"
        ? h("span", {}, "saved capital ", money(r.saved_capital), r.reserve ? h("span", {}, " − reserve ", money(r.reserve)) : null)
        : h("span", { class: "warn" }, "no capital saved: set it on Flips → Same house → capital planner, or type an amount. Until then Send to game sends the full quantities");
      summary = h("span", { class: "sub" }, "Spend ", money(r.spent), " of ", money(r.capital), " (", src, ")",
        r.spent < r.total ? h("span", {}, " · full cart ", money(r.total), ": lines marked part / doesn't fit get less") : " · everything fits",
        r.house === "all" && r.houses.length > 1 ? h("span", {}, " · ", r.houses.map((x) => `${x.house === "vendor" ? "Vendors" : HOUSE_NAME[x.house] ?? x.house} ${moneyText(x.spent)}`).join(", ")) : null);
    }
    return h("div", { class: "row wrap gap-8 my-4" },
      h("label", { title: "Qty shows what your capital covers, and Send to game sends those quantities to the game (off: the full quantities). Apply to cart writes them into the cart. In game, 'Fit to my gold' divides what's left of them by your gold." }, on, " Fit to my capital"),
      o.on ? h("label", { class: "sub" }, mode) : null, o.on ? h("label", { class: "sub" }, house) : null,
      o.on ? h("label", { class: "sub" }, "amount ", amount) : null, summary,
      // no capital (none saved, none typed): nothing to apply; Apply would set every line to 0 (TAB-APPC-002)
      o.on && r && r.capital > 0 ? h("button", { title: "Set each line's quantity to the split (the cart changes; Restore full quantities undoes it)", onclick: applyFit }, "Apply to cart") : null,
      Cart.items.some((c) => c.q0 > c.q) ? h("button", { title: "Put back each line's quantity from before Apply to cart", onclick: restoreFull }, "Restore full quantities") : null);
  }
  const fitOf = (c) => fit.opts.on && fit.res ? (fit.res.lines || []).find((x) => x.k === c.k) : null;
  // the quantity the game gets with Fit to my capital on: what's bought + the units the capital covers
  const fitQty = (c) => { const a = fitOf(c); return a && a.state !== "done" ? Math.min(c.q, (c.bought || 0) + a.n) : null; };
  const fitBody = () => fit.opts.on ? { fit: { on: true, mode: fit.opts.mode || "best", house: fit.opts.house || "all",
    ...((fit.opts.override || "").trim() ? { capital: fit.opts.override.trim() } : {}) } } : null;
  // Apply to cart: the split becomes the cart's quantities (q0 keeps each line's own for Restore)
  function applyFit() {
    if (!(fit.res && fit.res.capital > 0)) { toast("No capital to divide: set it on Flips → Same house → capital planner, or type an amount."); return; }
    let n = 0;
    for (const c of Cart.items) {
      const q = fitQty(c);
      if (q === null || q >= c.q) continue;
      if (!(c.q0 > c.q)) c.q0 = c.q;
      c.q = q; n++;
    }
    if (!n) { toast("Nothing to change: every line fits your capital."); return; }
    Cart.save(false); toast(`${n} line${n === 1 ? "" : "s"} set to the capital split. Restore full quantities puts them back.`);
  }
  function restoreFull() {
    let n = 0;
    for (const c of Cart.items) if (c.q0 > c.q) { c.q = c.q0; delete c.q0; n++; } else if (c.q0) delete c.q0;
    Cart.save(false); toast(`${n} line${n === 1 ? "" : "s"} back to the full quantity.`);
  }
  const threshold = h("input", { type: "number", min: 1, max: 500, step: 1, value: store.get("cart.threshold", 10), class: "w-64", title: "Flag lines whose price moved more than this" });
  let checking = false;
  async function recheck() {
    const th = Math.max(1, +threshold.value || 10); store.set("cart.threshold", th);
    // unsaved edits are saved first; a re-check never replaces them with the app's copy (GB-070)
    if (Cart.dirty() || Cart._saving) {
      await Cart.save(false);
      if (Cart.unsaved) { toast("Your cart changes aren't saved in the app yet: re-check prices after they are saved."); return; }
    }
    checking = true; paint();
    try {
      const before = Cart.items;
      const r = await post("/api/cart/recheck", { threshold: th / 100, market: state.market });
      if (Cart.items === before && !Cart.dirty()) Cart.adopt(r);
      else for (const c of Cart.items) { const x = (r.items || []).find((y) => y.k === c.k); if (x && x.check) c.check = x.check; }
      toast(r.recheck.flagged ? `${r.recheck.flagged} line${r.recheck.flagged === 1 ? "" : "s"} need a look (marked)` : "Prices checked: nothing moved more than " + th + "%");
    } catch (e) { toast("Couldn't re-check: " + e.message); }
    checking = false; Cart.changed();
  }
  function paint() {
    const items = Cart.items.filter((c) => !onlyGroup || c.group === onlyGroup);   // `|| true` made onlyGroup dead (GB-117)
    if (!items.length) { el.replaceChildren(onlyGroup ? "" : emptyPanel("Your cart is empty. Use + Cart on the Trading Desk, Flips (same house, Neutral ⇄ Faction, vendor, swing), Content Events, Crafting (profits, shuffles) or an item's panel in the Market Scanner.")); return; }
    const left = (c) => Math.max(0, c.q - (c.bought || 0));
    const cost = items.filter((c) => c.from !== "vendor").reduce((a, c) => a + c.max * left(c), 0);
    const lineProfit = (c) => c.profit_unit === null || c.profit_unit === undefined ? null : c.profit_unit * left(c);
    const sumProfit = (rows) => rows.reduce((a, c) => a + (lineProfit(c) ?? 0), 0);
    const flagged = (c) => c.check && c.check.flags.some((f) => f !== "vendor");
    const byHouse = {};
    for (const c of items) byHouse[c.from] = (byHouse[c.from] || 0) + 1;
    const whereText = Object.entries(byHouse).map(([k, n]) => `${k === "vendor" ? "vendors" : (HOUSE_NAME[k] ?? k) + " AH"}: ${n}`).join(", ");
    const st = Cart.sent;
    const sent = Cart.sending ? "Writing the in-game file…"
      : st ? (st.state === "ok" ? `✓ Sent at ${new Date(st.written_at).toLocaleTimeString()}${Cart.fitSent ? ` with your capital split (${moneyText(Cart.fitSent.capital)}: the game buys the bold quantities)` : ""}. Now type /reload in WoW: the game reads the app's file only at login or /reload, so until then it shows the cart from before. Then open the Auction House at the house to buy at (${whereText}): Gold Intel window → Cart. Click a row, then Buy.`
      : st.state === "no_addon" ? "Couldn't find the addon folder to write to. Check Settings → In-game data (the app needs to know where WoW is)."
      : st.state === "disabled" ? "The in-game data file is turned off in this app (GOLDINTEL_ADDON_DATA=0)."
      : "Couldn't send: " + (st.error || "unknown error")) : "";
    const priceAge = (c) => {
      const seen = c.check && c.check.seen ? c.check.seen : c.seen;
      if (c.from === "vendor") return h("span", { class: "sub", title: "Vendor price: buy it from the merchant" }, "vendor");
      return seen ? fresh(seen, 2) : h("span", { class: "pill", title: "No price was recorded for this line. Re-check prices looks it up." }, "unknown");
    };
    const checkCell = (c) => {
      const k = c.check;
      if (!k) return h("span", { class: "sub" }, "–");
      if (k.flags.length === 1 && k.flags[0] === "vendor") return h("span", { class: "sub", title: k.note || "" }, "vendor");
      const ch = k.change !== undefined && k.change !== null ? ` ${k.change > 0 ? "+" : ""}${(k.change * 100).toFixed(0)}%` : "";
      const pills = k.flags.filter((f) => f !== "vendor").map((f) => h("span", { class: "pill " + CHECK_FLAG[f][0], title: k.note || "" }, CHECK_FLAG[f][1] + (f.startsWith("moved") ? ch : "")));
      const tip = `Checked ${age(k.at)}: ${k.now ? "now " + moneyText(k.now) : k.last ? "last seen " + moneyText(k.last) + " (not current)" : "no current price"}${c.price ? ", planned on " + moneyText(c.price) : ""}${k.age_h !== undefined ? `, data ${k.age_h} h old` : ""}.`;
      return h("span", { title: tip }, pills.length ? pills : h("span", { class: "pill ok" }, "ok" + ch), k.now || k.last ? h("span", { class: "sub" }, " " + moneyText(k.now || k.last)) : null);
    };
    const groups = Object.keys(CART_GROUPS).filter((g) => items.some((c) => c.group === g));
    const sections = groups.map((g) => {
      const rows = items.filter((c) => c.group === g);
      const gc = rows.filter((c) => c.from !== "vendor").reduce((a, c) => a + c.max * left(c), 0);
      const gp = sumProfit(rows), anyP = rows.some((c) => lineProfit(c) !== null);
      return h("div", { class: "mt-10" },
        h("div", { class: "row between" }, h("strong", {}, CART_GROUPS[g], " ", h("span", { class: "sub" }, `(${rows.length})`)),
          h("span", { class: "row gap-8" }, anyP ? h("span", { class: "sub" }, "expected profit ", money(gp)) : null, h("span", { class: "sub" }, "up to ", money(gc)),
            h("button", { title: "Remove this group", onclick: () => { Cart.items = Cart.items.filter((c) => c.group !== g); Cart.save(false); } }, "Remove group"))),
        table([
          { key: "name", label: "Item", render: (c) => h("span", {}, qname(c.name, null, c.var ? `${c.id}|${c.var}` : String(c.id)),
            c.var ? h("span", { class: "pill ml-6", title: "One variant (random suffix) of this item: in game the line buys only that suffix where the listing shows it" }, "variant") : null, c.why ? h("span", { class: "sub", title: c.why,
              style: { display: "inline-block", maxWidth: "220px", overflow: "hidden", textOverflow: "ellipsis", verticalAlign: "bottom", margin: 0 } }, " · " + c.why) : null) },
          { key: "from", label: "Buy at → sell", render: (c) => `${HOUSE_NAME[c.from] ?? c.from}${c.to ? " → " + (HOUSE_NAME[c.to] ?? c.to) : ""}` },
          { key: "q", label: "Qty", num: true, sortVal: (c) => fitQty(c) ?? c.q,
            tip: "How many to buy. With Fit to my capital on: what your capital covers (bold), of the line's quantity; Send to game sends that to the game.",
            render: (c) => {
              const full = c.q0 && c.q0 > c.q ? c.q0 : null;      // Apply to cart put the split in q
              const input = h("input", { type: "number", min: full ? 0 : 1, value: c.q, style: { width: "70px" }, onclick: (e) => e.stopPropagation(),
                title: full ? `Applied capital split: ${c.q} of ${full}. Restore full quantities puts ${full} back.` : "The line's quantity",
                onchange: (e) => { c.q = Math.max(full ? 0 : 1, Math.round(+e.target.value || 0)); if (c.q0 && c.q >= c.q0) delete c.q0; Cart.save(false); } });
              const n = fitQty(c);
              if (n !== null && n < c.q) return h("span", { class: "fit-qty", title: `Fit to my capital: buy ${n} of ${c.q}. Send to game sends ${n}.` },
                h("strong", {}, String(n)), h("span", { class: "sub" }, " of "), input);
              return full ? h("span", { class: "fit-qty" }, input, h("span", { class: "sub" }, ` of ${full}`)) : input; } },
          { key: "price", label: "Price", num: true, tip: "The unit price this line was planned on", render: (c) => c.price ? money(c.price) : h("span", { class: "sub" }, "–") },
          { key: "seen", label: "Price age", sortVal: (c) => (c.check && c.check.seen) || c.seen || 0, tip: "When that price was observed (the latest data after a re-check)", render: priceAge },
          { key: "max", label: "Pay up to", num: true, render: (c) => money(c.max) },
          { key: "cost", label: "Max cost", num: true, sortVal: (c) => c.max * left(c), render: (c) => money(c.max * left(c)) },   // sorts on what it shows (GB-117)
          { key: "sell", label: "Sell at", num: true, render: (c) => c.sell ? money(c.sell) : "" },
          { key: "profit", label: "Exp. profit", num: true, sortVal: lineProfit, tip: "Expected profit for the units still to buy, from the page that added the line (or an estimate: sell price after the AH cut minus the price). A shuffle's whole profit sits on its main input.",
            render: (c) => { const p = lineProfit(c); if (p === null) return h("span", { class: "sub", title: g === "shuffle" || g === "craft" ? "Part of a plan: its profit is counted on the plan's main line / the Crafting page" : "No sale price for this line" }, "–");
              const now = c.check && c.check.profit_now !== undefined ? c.check.profit_now * left(c) : null;
              return h("span", { title: (c.profit_basis || "") + (now !== null ? ` · after the re-check: ${moneyText(now)}` : "") }, h("span", { class: p >= 0 ? "up" : "down" }, money(p)),
                now !== null && now !== p ? h("span", { class: "sub" }, " → ", money(now)) : null); } },
          { key: "check", label: "Re-check", sortVal: (c) => (c.check ? c.check.flags.filter((f) => f !== "vendor").length : -1), render: checkCell },
          { key: "bought", label: "Bought", num: true, render: (c) => c.bought ? h("span", { class: c.bought >= c.q ? "pill good" : "" }, `${c.bought} / ${c.q}`) : h("span", { class: "sub" }, "–") },
          ...(fit.opts.on && fit.res && !onlyGroup ? [{ key: "fit", label: "Fit", num: true, sortVal: (c) => (fitOf(c) || {}).n ?? -1,
            tip: "With Fit to my capital: how many of the units still to buy your capital covers",
            render: (c) => { const a = fitOf(c); if (!a) return h("span", { class: "sub", title: "Not bought at the house chosen above" }, "–");
              const [cls, label] = FIT_STATE[a.state] || ["", a.state];
              return h("span", { title: `${moneyText(a.cost)} for ${a.n}` }, `buy ${a.n} of ${a.q} `, h("span", { class: "pill " + cls }, label)); } }] : []),
          { key: "x", label: "", render: (c) => h("button", { title: "Remove", onclick: (e) => { e.stopPropagation(); Cart.remove(c); } }, "✕") }],
          rows, { id: "cart." + g, rowClass: (c) => flagged(c) ? "flagged" : "", trust: { row: cartTrust } }));
    });
    const totalP = sumProfit(items), anyProfit = items.some((c) => lineProfit(c) !== null);
    const checkedAt = Math.max(0, ...items.map((c) => (c.check && c.check.at) || 0));
    const nFlag = items.filter(flagged).length;
    el.replaceChildren(card(["Cart: " + items.length + " item" + (items.length === 1 ? "" : "s"), info("Send to game writes the cart into the addon's data file; WoW reads that file only at login or /reload, so type /reload after sending. In game each item appears on the Gold Intel window's Cart page under the house where you buy it, then its group (Neutral ⇄ Faction, Crafting materials, ...) at the house where you buy it, with the price limit and how many are left. Buy never pays more than the limit; what you buy counts down and the app sees it after your next save. Vendor items are reminders: buy them from the merchant.")],
      h("div", { class: "row wrap gap-8 mb-4" },
        h("button", { disabled: checking, title: "Look up every line's price in the latest data: flags lines whose price moved more than the threshold, went over your price limit, or whose data is stale", onclick: recheck }, checking ? "Checking…" : "Re-check prices"),
        h("label", { class: "sub" }, "flag moves over ", threshold, " %"),
        checkedAt ? h("span", { class: "sub" }, `last checked ${age(checkedAt)}` + (nFlag ? ` · ${nFlag} line${nFlag === 1 ? "" : "s"} flagged` : " · nothing flagged")) : h("span", { class: "sub" }, "not re-checked yet: prices are as of when each line was added")),
      onlyGroup ? null : h("p", { class: "note", style: { margin: "2px 0" } }, h("strong", {}, "Where to buy: "), whereText,
        ". In game the Cart page lists the house you're at first; lines for other houses are under their own heading."),
      onlyGroup ? null : fitPanel(),
      ...sections,
      h("div", { class: "row between mt-10 wrap gap-8" },
        h("span", {}, "Up to ", money(cost), " to spend at auction houses",
          anyProfit ? h("span", { title: "Sum of the lines' expected profit for what's still to buy. Estimates from the prices shown, before deposits; they move." }, " · expected profit ", money(totalP), " (estimate)") : null),
        h("span", { class: "row gap-6" },
          h("button", { onclick: async () => { if (await confirmBox("Empty the whole cart? This also clears it in game after the next send.", "Empty cart", { title: "Clear cart" })) { Cart.items = []; Cart.save(true); } } }, "Clear all"),
          h("button", { class: "primary", disabled: !!Cart.sending, title: fit.opts.on ? "Writes the cart into the game's data file with the capital split's quantities (the bold Qty)" : "Writes the cart into the game's data file",
            onclick: () => Cart.save(true, fitBody()) }, Cart.sending ? "Sending…" : fit.opts.on && !(fit.res && !(fit.res.capital > 0)) ? "Send to game (capital split)" : "Send to game"))),
      sent ? h("p", { class: "note", style: { color: st && st.state !== "ok" && !Cart.sending ? "var(--warn)" : "" } }, sent) : null,
      Cart.unsaved ? h("p", { class: "note warn", role: "status" }, "Not saved in the app yet: your changes are kept in this browser and saved again by themselves. ",
        h("button", { onclick: () => Cart.save(false) }, "Save now")) : null));
  }
  const repaint = () => { paint(); loadFit(); };
  repaint.el = el; Cart.subscribe(repaint); repaint();
  return el;
}
route("cart", "Cart", async () => h("div", { class: "grid" },
  h("p", { class: "note" }, "Everything you've added with + Cart, grouped by why you're buying it. Edit quantities, then Send to game."), cartCard()));

const sellSide = (o) => o.direction.split(" -> ")[1];
const questFor = (u, side) => side !== "alliance" && side !== "horde" ? true : u[side] + u.both > 0;
function questPill(u, side) {
  if (!u) return "";
  const parts = [u.alliance ? `${u.alliance} Alliance` : "", u.horde ? `${u.horde} Horde` : "", u.both ? `${u.both} either faction` : ""].filter(Boolean).join(", ");
  const lv = u.min_level ? (u.min_level === u.max_level ? ` · level ${u.min_level}` : ` · levels ${u.min_level}–${u.max_level}`) : "";
  const good = questFor(u, side);
  return h("span", { class: "pill" + (good ? " good" : ""), title: `Quests that ask for it: ${parts}${lv}${u.repeatable ? ` · ${u.repeatable} repeatable` : ""}${good ? "" : ` · none on the ${side} side, so questers there won't be buying`}. Source: ${u.source}.` },
    `${u.quests} quest${u.quests === 1 ? "" : "s"}`);
}
function questDetail(u) {
  if (!u) return "";
  return "\n\nQuests that ask for it (QuestieDB quest data; Forever may differ):\n" + u.examples.map((q) =>
    `- ${q.name} (level ${q.level ?? "?"}, ${q.side === "both" ? "either faction" : q.side[0].toUpperCase() + q.side.slice(1)}${q.count ? `, needs ${q.count}` : ""}${q.repeatable ? ", repeatable" : ""})`).join("\n")
    + (u.quests > u.examples.length ? `\n- …and ${u.quests - u.examples.length} more` : "");
}

function fmtGold(c) {
  c = Math.max(0, Math.round(c || 0));
  const g = Math.floor(c / 10000), sv = Math.floor(c / 100) % 100, cc = c % 100;
  return [g ? g + "g" : "", sv ? sv + "s" : "", cc || (!g && !sv) ? cc + "c" : ""].filter(Boolean).join(" ");
}

// An amount typed but not readable ("1,5g", "-5g", "5 gold"): parseMoney gives 0 for it, which a filter
// would silently take as "no filter" (TAB-APPB-018). A typed 0 is readable.
function moneyUnreadable(s) {
  const t = String(s ?? "").trim();
  return !!t && !/^0+\s*[gsc]?$/i.test(t) && !parseMoney(t);
}
const UNREADABLE_MONEY = (what) => emptyPanel(`Couldn't read the ${what}. Use e.g. 5g, 12g 50s or 25000 (copper).`);

function parseMoney(s) {
  s = String(s).trim();
  if (/^\d+$/.test(s)) return +s;
  const dec = s.match(/^(\d+\.\d+)\s*([gs])$/i);        // "1.20g" (how moneyText writes it) = 1g 20s
  if (dec) return Math.round(+dec[1] * (dec[2].toLowerCase() === "g" ? 10000 : 100));
  const m = s.match(/^(?:(\d+)\s*g)?\s*(?:(\d+)\s*s)?\s*(?:(\d+)\s*c)?$/i);
  return m ? (+(m[1] || 0)) * 10000 + (+(m[2] || 0)) * 100 + (+(m[3] || 0)) : 0;
}

// ── 5. Crafting ──────────────────────────────────────────────────────────────
async function charSelect(key, allowAll = true) {
  state.chars = state.chars || await api("/api/characters");
  const byLevel = state.chars.slice().sort((a, b) => (b.level || 0) - (a.level || 0));
  const cur = store.get(key, allowAll ? "" : (byLevel[0] ? byLevel[0].character_id : ""));
  return h("select", {}, allowAll ? h("option", { value: "" }, "All known recipes") : null,
    byLevel.map((c) => h("option", { value: c.character_id, selected: String(c.character_id) === String(cur) }, `${c.name} (${c.level ?? "?"})`)));
}

// Price safeguards: "unverified" (kept out of budget plans) or "check" (look in game first).
function priceChecks(list) {
  const shown = (list || []).filter((c) => c.level !== "info");
  if (!shown.length) return null;
  const block = shown.some((c) => c.level === "block");
  return whyChip(block ? "unverified" : "check", shown.map((c) => c.detail.replace(/\.?$/, ".")), block ? "bad" : "warn", { "data-checks": "1" });
}
// A vendor-bought shopping line's trust: the line's own confidence, age and flags (crafting/valuation.vendor_trust)
// with where the vendor price was seen as its label; older payloads without them keep the previous fixed 0.95.
const vendorLineTrust = (m) => ({ basis: "vendor", conf: m.conf ?? 0.95, age: m.age ?? null, flags: m.flags || [], label: m.vendor_basis || null });
// Market impact of selling a planned amount (market/impact.py): an estimate, with its basis on hover.
function impactCell(m) {
  if (!m || m.pct == null) return h("span", { class: "sub", title: (m && m.basis) || "No sales estimate: impact not estimated" }, "n/a");
  return h("span", { class: m.pct >= 0.1 ? "warn" : "", title: "Estimate: " + m.basis, style: { cursor: "help", whiteSpace: "nowrap" } },
    "−", money(m.cost), ` (${pct(m.pct, m.pct < 0.1 ? 1 : 0)})`);
}
// Expected deposit cost (market/expiry.py): deposit x expected expiries before a sale, with its basis.
const DEPOSIT_FORMULA = "Expected deposit cost = deposit × expected expiries before a sale (the deposit comes back on the sale and is lost on each expiry). "
  + "Chance a unit sells in one 24 h listing: from your own auctions of the item at that house (sold ÷ (sold + expired), last 30 days) once 10 have an outcome; "
  + "otherwise p = E[min(Q, X)] ÷ Q with X ~ Poisson(share × max(0, V × T − C)): V = estimated sales/day (low end), T = 1 day, C = units listed cheaper, Q = units you list, share = your share of sales (measured from your own auctions, else assumed from the competing listings: 1 ÷ (listings + 1), 25% at most). "
  + "Expected expiries = Σ(1−p)^k for k = 1..R, R = stop after this many expiries (posting rules, default 3). "
  + "Deposit: learned in game (addon), else your sale mail, else a configured formula; none known = not counted. An estimate.";
function depositCell(m) {
  if (!m) return h("span", { class: "sub", title: DEPOSIT_FORMULA }, "n/a");
  if (!m.known) return h("span", { class: "sub help", title: (m.basis || "not estimated") + "\n\n" + DEPOSIT_FORMULA }, "n/a");
  if (m.lines) return h("span", { title: m.basis + "\n\n" + DEPOSIT_FORMULA, class: "help nowrap" },
    "−", money(m.cost), h("span", { class: "sub" }, ` ${m.lines.filter((x) => x.known).length} of ${m.lines.length} items`));
  const src = { learned: "learned", mail: "sale mail", formula: "formula", estimated: "estimated" }[m.deposit_source] || m.deposit_source || "";
  const ps = m.p_source === "your auctions" ? "your auctions" : m.p_source === "formula" ? "formula" : "";
  const tip = [m.basis, m.deposit_basis ? "Deposit: " + m.deposit_basis : null, m.p_basis ? "Chance to sell: " + m.p_basis : null, "", DEPOSIT_FORMULA].filter((x) => x !== null).join("\n");
  // dense (Overhaul slice 3): the cost and the chance to sell in the cell; where the deposit and the chance come from
  // ("learned", "formula"...) is in the tooltip, the spoken text and the CSV
  const srcWords = `${src}${ps ? ", " + ps : ""}`;
  return h("span", { title: (srcWords ? "Deposit " + srcWords + ".\n" : "") + tip, style: { cursor: "help", whiteSpace: "nowrap" }, class: m.p != null && m.p < 0.3 ? "warn" : "",
    "data-csv": `${m.cost ? "−" + moneyFull(m.cost) : "0c"} p ${m.p == null ? "?" : pct(m.p)}${srcWords ? " · " + srcWords : ""}` },
    m.cost ? ["−", money(m.cost)] : money(0),
    h("span", { class: "sub" }, ` p ${m.p == null ? "?" : pct(m.p)}`), srcWords ? h("span", { class: "sr-only" }, ` (${srcWords})`) : null);
}
// Profit on the Crafting page: when the result was valued at the shrunk price (thin history here),
// both prices and the effective sample size are shown.
function craftProfitCell(r) {
  const sh = r.shrink;
  const dep = r.deposit_risk && r.deposit_risk.known && r.deposit_risk.cost ? ` Includes −${moneyText(r.deposit_risk.cost)} expected deposit cost.` : "";
  if (!sh) return dep ? h("span", { title: dep.trim() }, money(r.profit)) : money(r.profit);
  return h("span", { title: `Valued at the shrunk price ${moneyText(sh.unit_value)} instead of ${moneyText(sh.raw_unit_value)} each: only a little history here, so the price is weighed against other houses and similar items (${sh.n_eff_days} effective days of evidence; own weight ${pct((sh.weights || {}).own ?? 0)}). At the raw price: ${moneyText(sh.raw_profit)}. The budget plan uses the same price.${dep} ${sh.basis || ""}`, style: { cursor: "help" } },
    money(r.profit), h("div", { class: "sub nowrap" }, "shrunk ", money(sh.unit_value), " ← ", money(sh.raw_unit_value), ` · n≈${sh.n_eff_days}d`));
}
// a saved plan's line: its data was this old when saved, and the plan has aged since
const savedAge = (x, p) => ({ age: x.age == null || !p.saved_at ? (p.saved_at ? (Date.now() - p.saved_at) / 1000 : null) : x.age + (Date.now() - p.saved_at) / 1000,
  why: "Prices from when you saved the plan." });
// Your own reagent costs (setting user_costs, {item id: copper per unit}), used by Crafting's "My acquisition
// costs" before the AH price (GB-123 / decision 14). Names come from the item finder, kept in this browser.
async function userCostCount() {
  try { return Object.keys((await api("/api/settings")).user_costs || {}).length; } catch { return 0; }
}
function userCostsCard(settings) {
  let costs = { ...(settings.user_costs || {}) };
  const names = store.get("costs.names", {});
  const body = h("div"), msg = h("span", { class: "note" });
  const save = (next, what) => saveControl(() => post("/api/settings", { user_costs: next }), { what,
    ok: (x) => { costs = { ...(x.user_costs || {}) }; paint(); msg.textContent = "Saved."; },
    set: (v) => { costs = { ...(v || {}) }; paint(); }, prev: { ...costs }, reload: async () => (await api("/api/settings")).user_costs });
  function paint() {
    const ids = Object.keys(costs).sort((a, b) => (names[a] || a).localeCompare(names[b] || b));
    body.replaceChildren(ids.length ? table([
      { key: "id", label: "Item", render: (r) => h("span", {}, qname(names[r.id] || null, null, r.id), h("span", { class: "sub" }, " #" + r.id)) },
      { key: "cost", label: "Your cost each", num: true, render: (r) => h("input", { type: "text", value: fmtGold(r.cost), style: { width: "90px" }, "data-cost": r.id,
        onchange: (e) => save({ ...costs, [r.id]: e.target.value.trim() }, "cost of " + (names[r.id] || "item " + r.id)) }) },
      { key: "x", label: "", render: (r) => h("button", { title: "Remove", onclick: () => { const next = { ...costs }; delete next[r.id]; save(next, "remove cost"); } }, "✕") }],
      ids.map((id) => ({ id, cost: costs[id] })), { id: "usercosts", limit: 500 })
      : h("p", { class: "note" }, "No costs yet. Add the reagents you farm or buy cheaper than the AH; Crafting Profits then offers “My acquisition costs”."));
  }
  const price = h("input", { type: "text", placeholder: "e.g. 1g 50s", class: "w-90", "aria-label": "Price paid per unit" });
  let picked = null;
  const pickedEl = h("span", { class: "sub" });
  const picker = itemPicker((it) => { picked = it; pickedEl.textContent = (it.name || "item") + " #" + it.item_id; });
  const add = h("button", { onclick: () => {
    if (!picked) { msg.textContent = "Pick an item first."; return; }
    if (!price.value.trim()) { msg.textContent = "Enter what one costs you."; return; }
    if (picked.name) { names[picked.item_id] = picked.name; store.set("costs.names", names); }
    save({ ...costs, [picked.item_id]: price.value.trim() }, "add cost").then((x) => { if (x) { price.value = ""; picked = null; pickedEl.textContent = ""; } });
  } }, "Add");
  paint();
  return card(["My acquisition costs", info("What a reagent really costs you (farmed, bought cheaper, made yourself). Crafting Profits uses it with “My acquisition costs”; items without one are priced from the AH as usual.")],
    body, h("div", { class: "row gap-8 ai-c wrap mt-6" }, picker, pickedEl, price, add, msg));
}
route("crafting", "Crafting Profits", async (arg) => {
  if (!state.market) return noMarket();
  // #/crafting/<recipe id> (the Desk's and Best actions' "Open"): that recipe is selected and scrolled into view,
  // on the first list that has it; the tab and profession you chose are not saved over (Stage 4, H3)
  const focusId = /^\d+$/.test(arg || "") ? +arg : null;
  let focusPending = focusId !== null;
  const focusNote = h("div", {});
  const ch = await charSelect("craft.char");
  // "My acquisition costs" only once you have entered some (Settings -> My acquisition costs): with none it
  // priced exactly like "Current AH cost" under another label (GB-123, decision 14)
  const myCosts = await userCostCount();
  const methods = [["current", "Current AH cost"], ["historical", "30-day median cost"], ...(myCosts ? [["user", `My acquisition costs (${myCosts})`]] : [])];
  const wantMethod = store.get("craft.method", "current");
  const method = h("select", {}, methods.map(([v, l]) => h("option", { value: v, selected: v === (methods.some((m) => m[0] === wantMethod) ? wantMethod : "current") }, l)));
  const capital = h("input", { type: "text", placeholder: "e.g. 500g", value: store.get("craft.capital", ""), class: "w-90" });
  const sellDays = h("select", {}, [[1, "1 day"], [3, "3 days"], [7, "a week"]].map(([v, l]) => h("option", { value: v, selected: v === store.get("craft.selldays", 3) }, l)));
  const maxShare = h("input", { type: "number", min: 5, max: 100, step: 5, value: store.get("craft.share", 50), class: "w-60" });
  const useHeld = h("input", { type: "checkbox", checked: store.get("craft.held", true) });
  const maxCrafts = h("input", { type: "number", min: 1, step: 1, placeholder: "no limit", value: store.get("craft.maxcrafts", 20), class: "w-70" });
  const unverified = h("input", { type: "checkbox", checked: store.get("craft.unverified", false) });
  // recipes you took out of the plan / swapped in (kept while you plan; cleared by "Reset swaps")
  const swaps = { exclude: new Set(store.get("craft.exclude", [])), prefer: new Set(store.get("craft.prefer", [])) };
  const saveSwaps = () => { store.set("craft.exclude", [...swaps.exclude]); store.set("craft.prefer", [...swaps.prefer]); };
  const replan = () => { saveSwaps(); planning = true; load(); };
  const planEl = h("div", {});
  const crafts = h("input", { type: "number", min: 1, value: store.get("craft.n", 5), class: "w-70", onchange: () => store.set("craft.n", Math.max(1, +crafts.value || 1)) });
  // materials for N crafts of a recipe; AH ones get a price limit 5% over the price this page used
  function craftEntries(r) {
    const n = Math.max(1, +crafts.value || 1);
    const here = houseOf(state.market);
    const out = { add: [], made: [] };
    for (const x of r.reagents) {
      if (x.unit_cost == null) continue;
      if (x.method === "crafted_cost") { out.made.push(nm(x.item_id)); continue; }
      // your own cost (you farm it or get it cheaper): not an AH buy at 105% of that cost, which the game
      // could never fill (TAB-APPC-019)
      if (x.method === "user") { (out.own = out.own || []).push(nm(x.item_id)); continue; }
      const vendor = x.method === "vendor";
      out.add.push({ group: "craft", id: x.item_id, name: nm(x.item_id), q: x.quantity * n, max: vendor ? x.unit_cost : Math.ceil(x.unit_cost * 1.05),
        from: vendor ? "vendor" : here, to: "", why: `${n}× ${r.name}`.slice(0, 60) });
    }
    return out;
  }
  const craftButton = (r) => {
    if (!r.complete) return "";
    return h("button", { class: "primary", style: { padding: "2px 8px" }, title: "Add this recipe's materials for the number of crafts in the toolbar", onclick: (e) => {
      e.stopPropagation(); const c = craftEntries(r);
      if (!c.add.length) { toast(`Nothing to buy for ${r.name}` + (c.made.length ? `. Make these yourself first: ${c.made.join(", ")}` : "") + ((c.own || []).length ? `. Your own cost: ${c.own.join(", ")}` : "")); return; }
      if (!cartAddMany(c.add)) return;
      toast(`Added materials for ${Math.max(1, +crafts.value || 1)}× ${r.name}` + (c.made.length ? `. Make these yourself first: ${c.made.join(", ")}` : "")
        + ((c.own || []).length ? `. Not added (your own cost): ${c.own.join(", ")}` : ""));
    } }, "+ Cart");
  };
  const tabsEl = h("div", { class: "tabs", role: "tablist", "aria-label": "Recipe lists" });
  const out = h("div", {}, loading());
  let data = null, real = { items: {}, recipes: {} }, tab = store.get("craft.tab", "best_immediate");
  const profSel = h("select", {}, h("option", { value: "" }, "All professions"));
  const summary = h("div", {});
  const ofProf = (rows) => (rows || []).filter((r) => !profSel.value || r.profession === profSel.value);
  const TABS = [["best_immediate", "Immediate profit"], ["best_bulk", "Bulk"], ["best_low_capital", "Low capital"], ["best_high_capital", "High capital"], ["unprofitable", "Unprofitable"], ["incomplete", "Missing prices"], ["undervalued_materials", "Undervalued materials"]];
  const nm = (id) => (data && data.item_names[String(id)]) || "item " + id;
  function show() {
    if (focusPending && data) {
      focusPending = false;
      const has = (k, all) => k !== "undervalued_materials" && (all ? (data[k] || []) : ofProf(data[k])).some((r) => r.recipe_id === focusId);
      let k = has(tab) ? tab : TABS.map((t) => t[0]).find((x) => has(x));
      if (!k && profSel.value) { k = TABS.map((t) => t[0]).find((x) => has(x, true)); if (k) profSel.value = ""; }
      if (k) tab = k;
      focusNote.replaceChildren(k ? "" : stateNote("info", [`The recipe you opened (#${focusId}) is not in these lists. `,
        "It may need a price that is missing now, or another character than the one chosen above knows it."], { tag: "Not found", attrs: { "data-focus-missing": "1" } }));
    }
    tabsEl.replaceChildren(...TABS.map(([k, l]) => h("button", { type: "button", role: "tab", "aria-selected": tab === k ? "true" : "false", class: tab === k ? "on" : "", onclick: () => { tab = k; store.set("craft.tab", k); show(); } }, l, " ", h("span", { class: "sub" }, `(${(k === "undervalued_materials" ? (data[k] || []) : ofProf(data[k])).length})`))));
    const bp = (data.by_profession || []).filter((p) => !profSel.value || p.profession === profSel.value);
    const miss = (data.missing_items || []).filter((m) => !profSel.value || m.professions.includes(profSel.value));
    summary.replaceChildren(bp.length ? card(["Recipes by profession", info("Recipes come from your characters' profession windows (addon): open each profession once per character. A recipe lands in Missing prices when one of its materials or its result has no price yet: no listing now, no 30-day history, no vendor price, and (for parts) no recipe of yours to make it.")],
      table([{ key: "profession", label: "Profession" }, { key: "recipes", label: "Recipes", num: true }, { key: "profitable", label: "Profitable", num: true },
        { key: "unprofitable", label: "Unprofitable", num: true }, { key: "missing_prices", label: "Missing prices", num: true }], bp, { id: "craftprof", limit: 20 }),
      miss.length ? h("p", { class: "note" }, "Prices most often missing (search these at the AH, or scan, to price more recipes): ",
        miss.slice(0, 8).map((m) => `${m.name || "item " + m.item_id} (${m.recipes})`).join(", ")) : null)
      : emptyPanel("No recipes yet. Open each profession window in game once per character (addon), then Save now."));
    if (tab === "undervalued_materials") {
      out.replaceChildren(table([{ key: "item_id", label: "Material", render: (r) => nm(r.item_id) }, { key: "market_value", label: "Now", num: true, render: (r) => money(r.market_value) },
        { key: "median_30d", label: "30d median", num: true, render: (r) => money(r.median_30d) }, { key: "discount", label: "Discount", num: true, render: (r) => pct(r.discount) },
        { key: "observed_at", label: "Seen", render: (r) => fresh(r.observed_at) }], data.undervalued_materials, { id: "underv", trust: true, empty: "No reagents trade 20%+ below their 30-day median." }));
      return;
    }
    out.replaceChildren(table([
      // the reasons not to trust a row yet, as chips (Overhaul slice 3): price checks, market flags, an unknown recipe
      { key: "name", label: "Recipe", wrap: true, render: (r) => h("span", { class: "why-cell" }, r.name, priceChecks(r.checks), craftEventPill(r),
        (r.reasons || []).length ? whyChip(r.reasons.length === 1 ? "market flag" : `${r.reasons.length} market flags`, "Market flags: " + r.reasons.join("; ") + ".", "warn", { "data-market-flags": String(r.reasons.length) }) : null,
        r.known === false ? whyChip("not known", "None of your characters knows this recipe (it comes from the shared recipe database). Learn it before crafting.", "warn") : null) },
      { key: "profession", label: "Profession", prio: 2 },     // the Profession filter above says it (UI review M8)
      { key: "material_cost", label: "Materials", num: true, render: (r) => money(r.material_cost) },
      { key: "net_revenue", label: "Net revenue", num: true, prio: 2, render: (r) => money(r.net_revenue), tip: "Sale value minus AH cut (and deposit if known)" },
      { key: "profit", label: "Profit", num: true, tip: "After the AH cut and the expected deposit cost; thin outputs at the shrunk price (raw price and effective sample size below it)", render: craftProfitCell },
      { key: "deposit_risk", label: "Deposit*", num: true, tip: "Expected deposit cost (already taken off Profit). Hover for the formula and what it rests on.", sortVal: (r) => r.deposit_risk && r.deposit_risk.known ? r.deposit_risk.cost : -1, render: (r) => depositCell(r.deposit_risk) },
      { key: "margin", label: "Margin", num: true, prio: 2, render: (r) => pct(r.margin) },
      { key: "roi", label: "ROI", num: true, render: (r) => pct(r.roi) },
      { key: "break_even_unit_price", label: "Break-even", num: true, prio: 2, render: (r) => money(r.break_even_unit_price) },
      { key: "liquidity_units_per_day", label: "Sells/day", num: true, tip: "Estimated units sold per day of what it makes", render: (r) => rateCell(r.liquidity_units_per_day, r, r.demand_lo80 != null ? `Estimate. Likely ${r.demand_lo80}–${r.demand_hi80} a day; demand trust: ${r.demand_trust || "unknown"}` : null) },
      realisedCol((r) => real.recipes[r.recipe_id], "unit sold", { prio: 2 }),
      { key: "cart", label: "", render: craftButton }], ofProf(data[tab]), { id: "craft." + tab, trust: true, stickyLast: true, prioWide: true, wrapClass: "fit-table", selected: focusId === null ? null : (r) => r.recipe_id === focusId, detail: (r) => r.explain.replace(/ x item (\d+) @/g, (_, id) => ` x ${nm(id)} @`) + (r.reasons.length ? "\n\nMarket flags: " + r.reasons.join("; ") : "")
          + ((r.checks || []).length ? "\n\nPrice checks: " + r.checks.map((c) => c.detail).join("; ") : ""),
        // a tab that is empty because every recipe lacks a price says so, not "open your profession windows"
        // (TAB-APPC-013)
        empty: tab === "incomplete" ? "Every recipe is fully priced."
          : (ofProf(data.incomplete || []).length ? `No priced recipes in this list: ${ofProf(data.incomplete).length} recipe(s) are missing prices (stale or unscanned): see the Missing prices tab.`
            : "No recipes in this list. Recipes come from your characters' profession windows (addon).") }), xsCreditsOf(data));
    if (focusId !== null) scrollToSelected(out);
  }
  // the raid badge: what it makes is in an upcoming event's playbook, else one of its materials is
  function craftEventPill(r) {
    const fl = data && data.event_flags;
    const o = (r.outputs || []).find((x) => fl && fl[String(x.item_id)]);
    if (o) return [" ", eventPill(fl, o.item_id)];
    const m = (r.reagents || []).find((x) => fl && fl[String(x.item_id)]);
    return m ? [" ", eventPill(fl, m.item_id)] : null;
  }
  // your saved crafting plan: stays until you plan new crafts or clear it
  let saved = null, planning = false;
  const savedEl = h("div", {});
  function paintSaved() {
    if (!saved) { savedEl.replaceChildren(); return; }
    const p = saved;
    const total = p.crafts.reduce((a, c) => a + c.crafts, 0), made = p.crafts.reduce((a, c) => a + (c.made || 0), 0);
    const done = total > 0 && made >= total;
    savedEl.replaceChildren(card([`Your crafting plan${done ? " ✓ done" : ""}`, info("The plan you saved, with progress: crafts the addon logged since you saved it (0.10.1+) and materials bought from the cart. It stays here until you plan new crafts or clear it; prices below are from when you saved it.")],
      h("div", { class: "sub" }, `Saved ${age(p.saved_at)} · budget ${moneyText(p.budget)} · materials ${moneyText(p.spend)} · expected profit ${moneyText(p.profit)} · crafted ${made} of ${total}`),
      h("h4", { class: "m-h4b" }, "Crafts"),
      table([{ key: "name", label: "Recipe" }, { key: "profession", label: "Profession" },
        { key: "crafts", label: "Planned", num: true },
        { key: "made", label: "Made", num: true, render: (c) => h("span", { class: c.made >= c.crafts ? "pill good" : "" }, `${c.made || 0} / ${c.crafts}`) },
        { key: "units", label: "Makes", num: true, render: (c) => `${c.units} ${c.output_name || ""}` },
        { key: "crafter", label: "Crafted by", render: (c) => c.crafter || h("span", { class: "sub" }, "no character knows it yet") },
        { key: "profit", label: "Expected profit", num: true, render: (c) => money(c.profit) }], p.crafts, { id: "savedcrafts", trust: { of: (c) => savedAge(c, p) } }),
      h("h4", { class: "m-h4b" }, "Materials"),
      table([{ key: "name", label: "Material", render: (m) => h("a", { href: "#/item/" + m.item_id }, m.name || String(m.item_id)) },
        { key: "buy", label: "To buy", num: true },
        { key: "bought", label: "Bought", num: true, render: (m) => m.buy ? h("span", { class: m.bought >= m.buy ? "pill good" : "" }, `${m.bought || 0} / ${m.buy}`) : "have them" },
        { key: "source", label: "From", render: (m) => m.source === "vendor" ? "vendor" : "AH" },
        { key: "pay_up_to", label: "Pay up to", num: true, render: (m) => money(m.pay_up_to) },
        { key: "for", label: "For", render: (m) => (m.for || []).map((f) => `${f.crafts}× ${f.recipe}`).join(", ") },
          { key: "send_to", label: "Send to", render: (m) => sendTo(m) },
        { key: "in_cart", label: "", render: (m) => m.buy && !m.in_cart ? h("span", { class: "sub" }, "not in cart") : "" }], p.shopping, { id: "savedshop", trust: { of: (m) => m.source === "vendor" ? vendorLineTrust(m) : savedAge(m, p) } }),
      h("div", { class: "row end gap-6 mt-8" },
        h("button", { onclick: async () => { if (!await confirmBox("Clear your crafting plan? The cart keeps its items.", "Clear plan", { title: "Crafting plan" })) return; try { await post("/api/craft-plan/clear", {}); saved = null; paintSaved(); } catch (e) { toast(e.message); } } }, "Clear plan"),
        h("button", { title: "Put this plan's materials back in the cart (e.g. after clearing the cart)", onclick: async () => {
          const keys = planToCart({ shopping: p.shopping.filter((m) => m.buy > 0 && !m.in_cart) }, (id) => String(id));
          toast(Object.keys(keys).length ? "Materials added to the cart again." : "All of this plan's materials are already in the cart."); setTimeout(loadSaved, 800);
        } }, "Add materials to cart"),
        h("button", { class: "primary", title: "Plan new crafts with the budget in the toolbar. Your saved plan stays until you save the new one.", onclick: () => {
          if (!capital.value.trim()) { capital.focus(); toast("Enter a budget for materials in the toolbar first."); return; }
          planning = true; load();
        } }, "Plan new crafts"))));
  }
  async function loadSaved() {
    try { saved = (await apiFetch("/api/craft-plan")).plan; } catch { saved = null; }
    paintSaved();
  }

  async function load() {
    store.set("craft.char", ch.value); store.set("craft.method", method.value); store.set("craft.capital", capital.value);
    store.set("craft.selldays", +sellDays.value); store.set("craft.share", +maxShare.value); store.set("craft.held", useHeld.checked); store.set("craft.unverified", unverified.checked);
    store.set("craft.maxcrafts", maxCrafts.value ? Math.max(1, Math.round(+maxCrafts.value)) : "");
    out.replaceChildren(loading("Pricing recipes…"));
    try {
      const cap = capital.value ? parseMoney(capital.value) : "";
      if (capital.value && !cap) { out.replaceChildren(emptyPanel("Couldn't read the budget. Use e.g. 500g, 120g 50s or 25000 (copper).")); return; }
      const plan = cap && (planning || !saved);
      const realP = realisedHistory();
      data = await api("/api/crafting?" + mq(`&method=${method.value}&character=${ch.value}&capital=${cap}` + (plan ? `&budget=${cap}&sell_days=${sellDays.value}&max_share=${Math.min(100, Math.max(5, +maxShare.value || 50)) / 100}&use_held=${useHeld.checked ? 1 : 0}&unverified=${unverified.checked ? 1 : 0}&exclude=${[...swaps.exclude].join(",")}&prefer=${[...swaps.prefer].join(",")}${maxCrafts.value ? `&max_crafts=${Math.max(1, Math.round(+maxCrafts.value))}` : ""}&profession=${encodeURIComponent(profSel.value || store.get("craft.prof", ""))}` : "")));
      real = await realP;
      planEl.replaceChildren(data.budget_plan ? budgetCard(data.budget_plan) : "");
      if (data.budget_plan) planEl.scrollIntoView({ block: "nearest" });
      const keep = profSel.value || store.get("craft.prof", "");
      profSel.replaceChildren(h("option", { value: "" }, "All professions"), ...(data.by_profession || []).map((p) => h("option", { value: p.profession, selected: p.profession === keep }, `${p.profession} (${p.recipes})`)));
      show();
    } catch (e) { out.replaceChildren(errorBox(e)); }
  }
  [ch, method].forEach((x) => x.addEventListener("change", load));
  profSel.addEventListener("change", () => { store.set("craft.prof", profSel.value); if (data && data.budget_plan) { planning = true; load(); } else if (data) show(); });
  [sellDays, useHeld, maxCrafts, unverified].forEach((x) => x.addEventListener("change", () => { if (capital.value && (planning || !saved)) load(); }));
  // demand for a planned craft's output: estimated sales a day (upper bound) and how long your share takes
  function demandCell(c) {
    const cls = { high: "ok", medium: "", low: "warn", "none seen": "bad", unknown: "warn" }[c.demand_level] ?? "";
    const per = c.demand_per_day != null ? rateCell(c.demand_per_day, c, null, { lead: "~", unit: "/day" }) : null;
    const days = c.days_to_sell != null ? ` · ~${c.days_to_sell < 1 ? "<1" : Math.round(c.days_to_sell)} day${c.days_to_sell >= 1.5 ? "s" : ""}` : "";
    const tip = c.demand_per_day == null ? "No sales estimate for this item yet (too few scans of it). Planned at 3 crafts at most unless you swap it in."
      : `Estimated ${xsRateText(c.demand_per_day, c, " sold a day")} on this house${c.demand_lo80 != null ? ` (likely ${c.demand_lo80}–${c.demand_hi80}, trust: ${c.demand_trust})` : ""}. Planned on the low end. `
        + (c.days_to_sell != null ? `Selling ${c.units} at your share of that (measured, else assumed from the competing listings, 25% at most) takes about ${c.days_to_sell} days.` : "");
    return h("span", { title: tip, class: "nowrap" }, h("span", { class: "pill " + cls }, c.demand_level), per ? " " : "", per, days);
  }
  function swapControl(c, p) {
    const alts = (p.alternatives || []).filter((a) => a.recipe_id !== c.recipe_id);
    const sel = h("select", { title: "Replace this craft with another recipe", style: { maxWidth: "150px" }, onchange: () => {
      const id = +sel.value; if (!id) return;
      swaps.exclude.add(c.recipe_id); swaps.prefer.delete(c.recipe_id);
      swaps.prefer.add(id); swaps.exclude.delete(id); replan();
    } }, h("option", { value: "" }, alts.length ? "Swap for…" : "Nothing to swap"),
      ...alts.map((a) => h("option", { value: a.recipe_id },
        `${a.name} · ${moneyText(a.profit_per_craft)}/craft · demand ${a.demand_level}${a.checks.some((x) => x.level === "block") ? " · unverified" : ""}`)));
    return h("span", { class: "row gap-4 nowrap-flex" }, sel,
      h("button", { title: "Remove from the plan; the budget goes to the next best craft", onclick: () => {
        swaps.exclude.add(c.recipe_id); swaps.prefer.delete(c.recipe_id); replan(); } }, "✕"));
  }
  function swapNotes(p) {
    if (!(p.removed || []).length && !swaps.prefer.size) return null;
    return h("p", { class: "note" },
      (p.removed || []).length ? ["Removed: ", ...p.removed.map((r, i) => h("span", {}, i ? ", " : "", r.name, " ",
        h("a", { href: "javascript:void 0", onclick: () => { swaps.exclude.delete(r.recipe_id); replan(); } }, "(put back)")))] : null,
      " ", h("a", { href: "javascript:void 0", onclick: () => { swaps.exclude.clear(); swaps.prefer.clear(); replan(); } }, "Reset swaps"),
      swaps.prefer.size ? " · Swapped-in recipes are planned first (still within demand, max crafts and profit)." : null);
  }
  function budgetCard(p) {
    const nmb = (id) => (data.item_names || {})[String(id)] || "item " + id;
    const addAll = async () => {
      if (saved && !await confirmBox("Replace your saved crafting plan with this one?", "Replace", { title: "Crafting plan" })) return;
      const keys = planToCart(p, nmb);
      try {
        const r = await post("/api/craft-plan", { plan: { ...p, market_id: state.market,
          crafts: p.crafts.map((c) => ({ ...c, output_name: nmb(c.output_item) })),
          shopping: p.shopping.map((m) => ({ ...m, name: m.name || nmb(m.item_id), cart_keys: keys[m.item_id] || [] })) } });
        saved = r.plan; planning = false;
        paintSaved(); planEl.replaceChildren();
        toast("Plan saved and its materials added to the cart (Crafting materials). Send to game from the Cart page.");
      } catch (e) { toast(e.message); }
    };
    return card([`Budget plan: ${fmtGold(p.budget)} of materials`, info("The crafts that return the most per gold, one craft at a time, buying each material from the real listings cheapest first (bigger orders pay the higher listings). Each recipe stops at what the market takes in your selling window (your share of the low end of estimated sales per day: measured, else assumed from the competing listings, 25% at most; 3 crafts when unknown), at the max share of the budget, or when the next craft wouldn't profit. Materials you already hold come off the shopping list. Estimates from the latest scan.")],
      h("div", { class: "metric-row" },
        metric("Buy materials for", money(p.spend)),
        metric("Left over", money(p.left)),
        metric(["Expected profit ", estTag()], money(p.profit)),
        metric("Crafts", String(p.crafts.reduce((a, c) => a + c.crafts, 0)))),
      p.crafts.length ? h("div", {},
        h("h4", { class: "m-h4" }, "What to craft"),
        table([{ key: "name", label: "Recipe", render: (c) => h("span", {}, c.name, priceChecks(c.checks)) }, { key: "profession", label: "Profession" }, { key: "crafts", label: "Crafts", num: true },
          { key: "units", label: "Makes", num: true, render: (c) => `${c.units} ${nmb(c.output_item)}` },
          { key: "cost", label: "Materials", num: true, render: (c) => money(c.cost) },
          { key: "net", label: "Sells for (after cut)", num: true, render: (c) => money(c.net) },
          { key: "profit", label: "Profit", num: true, render: (c) => h("span", { class: "up" }, money(c.profit)) },
          { key: "impact", label: "Impact*", num: true, tip: "Estimated price drop from selling this many into the market (already taken off Profit). An estimate: see the item page for its basis.", sortVal: (c) => c.impact_known === false ? null : c.impact ? c.impact.cost : 0, render: (c) => c.impact_known === false || (c.impact && c.impact.cost == null)
            ? h("span", { class: "sub", "data-impact": "unknown", title: (c.impact && c.impact.basis) || "No sales estimate: impact not estimated (nothing taken off Profit for it)" }, "not estimated") : impactCell(c.impact) },
          { key: "deposit_risk", label: "Deposit*", num: true, tip: "Expected deposit cost of listing what this line makes (already taken off Profit)", sortVal: (c) => c.deposit_risk && c.deposit_risk.known ? c.deposit_risk.cost : -1, render: (c) => depositCell(c.deposit_risk) },
          { key: "demand_per_day", label: "Demand", num: true, sortVal: (c) => c.demand_per_day ?? -1, render: (c) => demandCell(c) },
          { key: "crafter", label: "Crafted by", render: (c) => c.crafter ? h("span", { title: c.crafters.length > 1 ? "Also known by: " + c.crafters.slice(1).join(", ") : "" }, c.crafter + (c.crafters.length > 1 ? ` +${c.crafters.length - 1}` : "")) : h("span", { class: "sub" }, "no character knows it yet") },
          { key: "capped_by", label: "Stopped by", render: (c) => c.capped_by || "budget / price" },
          { key: "swap", label: "", render: (c) => swapControl(c, p) }], p.crafts, { id: "craftbudget", trust: true }),
        xsTableCredits(p.crafts, p.credits),
        swapNotes(p), craftCapitalSection(p),
        h("h4", { class: "m-h4" }, "Shopping list"),
        table([{ key: "name", label: "Material", render: (s) => h("a", { href: "#/item/" + s.item_id }, s.name || nmb(s.item_id)) },
          { key: "need", label: "Need", num: true }, { key: "have", label: "You have", num: true },
          { key: "buy", label: "Buy", num: true, render: (s) => h("strong", {}, String(s.buy)) },
          { key: "source", label: "From", render: (s) => s.source === "vendor" ? "vendor" : s.not_listed_now ? h("span", { class: "warn", title: "Not listed right now: costed at its usual price" }, "AH (not listed now)") : "AH" },
          { key: "pay_up_to", label: "Pay up to", num: true, render: (s) => money(s.pay_up_to) },
          { key: "est_cost", label: "Est. cost", num: true, render: (s) => money(s.est_cost) },
          { key: "send_to", label: "Send to", render: (s) => sendTo(s) },], p.shopping, { id: "craftshop", trust: { of: (s) => s.source === "vendor" ? vendorLineTrust(s) : {} } }),
        h("div", { class: "row end mt-8" },
          h("button", { class: "primary", onclick: addAll }, saved ? "Replace my plan & add to cart" : "Save plan & add to cart")))
        : emptyState("Nothing worth crafting with this budget right now: no fully priced recipe makes money at the prices you'd pay."),
      p.skipped.some((x) => x.check) ? h("p", { class: "note warn" },
        `Held back, price not verified (${p.skipped.filter((x) => x.check).length}): `,
        ...p.skipped.filter((x) => x.check).slice(0, 5).map((x, i) => h("span", { title: x.why, style: { cursor: "help", textDecoration: "underline dotted" } }, (i ? ", " : "") + x.recipe)),
        `. Their sell price has nothing to check it against (too little history, or far above other auction houses). Tick "Include unverified" to plan them anyway.`) : null,
      p.skipped.some((x) => !x.check) ? h("p", { class: "note" }, "Left out: " + p.skipped.filter((x) => !x.check).slice(0, 6).map((x) => `${x.recipe} (${x.why})`).join("; ")) : null,
      p.limited.length ? h("p", { class: "note" }, "Not planned: " + p.limited.slice(0, 6).map((x) => `${x.recipe} (${x.why})`).join("; ")) : null,
      p.step_cap_note ? h("p", { class: "note" }, p.step_cap_note) : null);
  }
  loadSaved().then(load);
  return h("div", {}, filterBar(h("label", {}, "Character", ch), h("label", {}, "Profession", profSel), h("label", {}, "Reagent valuation", method), h("label", { title: "How much gold to spend on materials. The budget plan picks what to craft and what to buy." }, "Budget for materials", capital),
      h("label", { title: "Plan only as much as the market takes in this time" }, "Sell within", sellDays),
      h("label", { title: "Most of the budget for one recipe" }, "Max per recipe %", maxShare),
      h("label", { title: "The most crafts of one recipe the plan suggests: how many you're willing to make and sell. Empty = no limit (demand still caps it)." }, "Max crafts", maxCrafts),
      h("label", { title: "Take what your characters already hold (bags, bank, mail) off the shopping list" }, useHeld, " Use what I have"),
      h("label", { title: "Also plan recipes whose sell price can't be checked (marked 'unverified'): too little history here, or far above other auction houses" }, unverified, " Include unverified"),
      h("label", { title: "+ Cart adds the materials for this many crafts" }, "Crafts", crafts), h("button", { class: "primary", onclick: () => { planning = !!capital.value.trim(); load(); } }, "Apply")),
    savedEl, planEl,
    // profits first, in one titled panel with its lists as tabs; coverage by profession folded below (Stage 6, M7)
    panel(["Recipe profits", info("Click a row for the full calculation with each price's source and age. Materials not listed right now use their 30-day median, and parts you can make yourself use their own material cost; each line says which. Missing prices are never treated as zero. * Demand is an estimate.")],
      { class: "craft-lists wrap-head" }, h("div", { class: "craft-tabs" }, tabsEl), focusNote, out),
    h("details", { class: "fold-sec", "data-fold": "craft-coverage", open: store.get("craft.coverage", false) ? true : null,
      ontoggle: (e) => store.set("craft.coverage", !!e.currentTarget.open) },
      h("summary", {}, h("span", { class: "fold-title" }, "Coverage by profession"), h("span", { class: "sub" }, "recipes priced, profitable and missing prices per profession")), summary),
    trainerPaybackCard(),
    craftMorePanel());
});

// Trainer recipes you don't know yet (/api/crafting/trainer-payback): what one craft makes here, and how many crafts
// (and about how many days of sales) pay back the training fee. Loaded when opened.
function trainerPaybackCard() {
  const body = h("div", {});
  let loaded = false;
  const load = async () => {
    body.replaceChildren(loading());
    try {
      const d = await api("/api/crafting/trainer-payback?" + mq());
      body.replaceChildren(
        d.rows.length ? table([
          { key: "name", label: "Recipe", fixed: true, render: (r) => h("span", {}, r.name, h("div", { class: "sub" }, r.profession + (r.req_skill ? ` · skill ${r.req_skill}` : ""))) },
          { key: "train_cost", label: "Training", num: true, render: (r) => money(r.train_cost) },
          { key: "profit", label: "Profit/craft*", num: true, tip: "Estimate here, if it sells: after the cut, materials and expected deposit loss", render: (r) => r.profit == null ? h("span", { class: "muted", title: r.why || "" }, "n/a") : pnl(r.profit) },
          { key: "payback_crafts", label: "Pays back in", num: true, render: (r) => r.payback_crafts == null ? h("span", { class: "muted" }, r.profit != null && r.profit <= 0 ? "never (loses money)" : "n/a") : `${r.payback_crafts} craft${r.payback_crafts === 1 ? "" : "s"}` },
          { key: "payback_days_est", label: "≈ days*", num: true, tip: "Crafts to pay back ÷ estimated sales a day here", render: (r) => r.payback_days_est == null ? umbNum(null) : umbNum(r.payback_days_est, 1) }],
          d.rows, { id: "trainer-payback", limit: 50, trust: true }) : emptyState(d.note || "Nothing to learn that the recipe database can price."),
        d.rows.length ? h("p", { class: "note" }, "* ", d.basis, ". Not a guaranteed return.") : null);
    } catch (e) { body.replaceChildren(errorBox(e)); }
  };
  return h("details", { class: "fold-sec", "data-fold": "trainer-payback", ontoggle: (e) => { if (e.currentTarget.open && !loaded) { loaded = true; load(); } } },
    h("summary", {}, h("span", { class: "fold-title" }, "Trainer recipes: payback"), h("span", { class: "sub" }, "what learning a recipe you don't know yet would earn back, at this house")), body);
}

// ── 6. Profession planner ────────────────────────────────────────────────────
route("planner", "Profession Planner", async () => {
  if (!state.market) return noMarket();
  state.chars = state.chars || await api("/api/characters");
  const byLevel = state.chars.slice().sort((a, b) => (b.level || 0) - (a.level || 0));
  const ch = h("select", {}, h("option", { value: "" }, "No character (just plan)"),
    byLevel.map((c) => h("option", { value: c.character_id, selected: String(c.character_id) === String(store.get("plan.char", "")) }, `${c.name} (${c.level ?? "?"})`)));
  const PROFS = ["Alchemy", "Blacksmithing", "Cooking", "Enchanting", "Engineering", "First Aid", "Leatherworking", "Mining", "Tailoring", "Poisons"];
  const prof = h("select", {}, PROFS.map((p) => h("option", { value: p, selected: p === store.get("plan.prof", "Enchanting") }, p === "Mining" ? "Mining (smelting + nodes)" : p)));
  const current = h("input", { type: "number", min: 1, max: 300, placeholder: "auto", value: store.get("plan.cur", ""), class: "w-70",
    title: "Your skill now. Empty: the character's skill in this profession, or 1 if they don't have it (planning a new profession)." });
  const target = h("input", { type: "number", min: 2, max: 300, value: store.get("plan.target", 150), class: "w-70" });
  const credit = h("select", { title: "What to do with what you make: its value comes off each craft's cost, and the route picks recipes by that net cost. Disenchant: weapons/armour of uncommon+ quality, valued at the expected materials' prices here. Best: the highest of vendor, AH and disenchant, per item." },
    [["none", "Keep them (no credit)"], ["vendor", "Sell to a vendor"], ["ah", "Sell on the AH"], ["de", "Disenchant them"], ["best", "Best of these (per item)"]].map(([v, l]) => h("option", { value: v, selected: v === store.get("plan.credit", "vendor") }, l)));
  const knownOnly = h("input", { type: "checkbox", checked: store.get("plan.known", false) });
  const objective = h("select", { title: "Cheapest: least gold. Fewest crafts: least clicking (usually costs more). Balanced: per point, a recipe's cost vs the cheapest plus its crafts vs the fewest — a middle route." },
    [["gold", "Cheapest"], ["crafts", "Fewest crafts"], ["balanced", "Balanced"]].map(([v, l]) => h("option", { value: v, selected: v === store.get("plan.objective", "gold") }, l)));
  let removed = new Set(store.get("plan.removed", []));
  const out = h("div");
  const COL = { red: "bad", orange: "warn", yellow: "", green: "ok", grey: "" };
  const colourPill = (c) => h("span", { class: "pill " + (COL[c] ?? ""), "data-skill": c }, c);
  const bandsTxt = (b) => h("span", { class: "nowrap" }, h("span", { class: "sk-orange" }, b[0]), " ", h("span", { class: "sk-yellow" }, b[1]), " ", h("span", { class: "sk-green" }, b[2]), " ", h("span", { class: "sk-grey" }, b[3]));
  async function load() {
    store.set("plan.char", ch.value); store.set("plan.prof", prof.value); store.set("plan.target", target.value);
    store.set("plan.cur", current.value); store.set("plan.credit", credit.value); store.set("plan.known", knownOnly.checked);
    store.set("plan.removed", [...removed]); store.set("plan.objective", objective.value);
    knownOnly.disabled = !ch.value;
    out.replaceChildren(loading("Planning the cheapest route…"));
    try {
      const d = await api("/api/leveling?" + mq(`&character=${ch.value}&profession=${encodeURIComponent(prof.value)}&target=${target.value}`
        + `&current=${current.value || ""}&credit=${credit.value}&known_only=${knownOnly.checked && ch.value ? 1 : 0}&exclude=${[...removed].join(",")}&objective=${objective.value}`));
      if (!current.value) current.placeholder = String(d.current);
      if (!d.plan) {
        out.replaceChildren(emptyPanel(d.note));
        // the recipe database is on its way: look again by itself (the page cache clears when it lands)
        if (d.downloading && view().contains(out)) setTimeout(() => { if (view().contains(out)) { clientCacheClear(); load(); } }, 8000);
        return;
      }
      const p = d.plan;
      const who = ch.value ? (d.has_profession ? `${ch.selectedOptions[0].text.replace(/ \(.*/, "")} has ${prof.value} at ${d.current}` : `${ch.selectedOptions[0].text.replace(/ \(.*/, "")} doesn't have ${prof.value}: planned from ${d.current}`) : `Planned from ${d.current}`;
      const legs = p.legs.map((l) => ({ ...l, range: `${l.skill_from}–${l.skill_to}` }));
      const shopCart = () => {
        const here = houseOf(state.market);
        const adds = d.shopping.filter((m) => m.source !== "craft it" && Math.max(0, m.buy - (m.have || 0)) > 0).map((m) => ({
          group: "craft", id: m.item_id, name: m.name, q: Math.max(0, m.buy - (m.have || 0)), max: m.unit || 1,
          from: m.source === "vendor" ? "vendor" : here, to: "", why: `${prof.value} ${d.current}→${target.value}` }));
        const took = adds.length ? cartAddMany(adds) : 0;
        if (!adds.length) toast("Nothing to buy: you have it all.");
        else if (took) toast(`${took}${took < adds.length ? " of " + adds.length : ""} materials added to the cart (Crafting materials).`);
      };
      out.replaceChildren(
        h("div", { class: "metric-row" },
          metric("Skill", `${d.current} → ${p.target}`, who),
          metric(["Expected cost", estTag()], p.reachable ? money(p.total_cost) : "—", [p.reachable ? ["materials ", money(p.materials_cost), " · learning ", money(p.learn_cost)] : `Can't get past ${p.blocked_at}: no priced recipe gives points there`, p.reachable && p.gross_cost !== undefined ? h("div", { title: "Gross = materials for the expected crafts; credit = what the made items are worth with your 'What you make' choice (only down to zero per craft); net = gross − credit" },
              "gross ", money(p.gross_cost), " − made items ", money(p.credit_total), " = net ", money(p.net_cost)) : null], { tip: "Materials minus what the items you make are worth (see the toolbar), plus learning costs (recipe items from the AH; trainer fees once the addon has seen the trainer). Expected values: luck changes how many crafts each point takes." }),
          metric("Crafts", String(Math.round(p.crafts ?? p.legs.reduce((a, l) => a + l.expected_crafts, 0))), `${p.legs.filter((l) => l.kind !== "gather").length} recipe steps, in order` + (p.gather_points ? ` · ${p.gather_points} points from mining nodes` : "")),
          metric("Recipes", String(d.recipes_in_database), `in the ${prof.value} database · ${d.excluded.length} left out`)),
        d.profession_note ? h("p", { class: "note" }, d.profession_note) : null,
        d.recipe_source ? h("p", { class: "note" }, d.recipe_source.note) : null,
        p.ranks.length ? h("p", { class: "note" }, "Train the next rank before you pass its cap: ", ...p.ranks.map((r, i) => h("span", {}, i ? " · " : "", h("strong", {}, r.rank), ` (cap ${r.cap}, train from ${r.train_at}, level ${r.level})`)), ". Classic rules; Forever's trainer may differ.") : null,
        card(["Route", info("For each skill point, the recipe that fits the Route choice in the toolbar (cheapest, fewest crafts or balanced). Mining: steps marked as nodes use standard Classic node skills. Colour = how the recipe looks when you start it. Thresholds are orange/yellow/green/grey from Forever's own game data. A learn skill marked ~ is estimated (the game data doesn't carry trainer requirements): open the trainer once and the addon records the real one.")],
          table([{ key: "range", label: "Skill", sortVal: (l) => l.skill_from },
            { key: "recipe_name", label: "Craft", render: (l) => l.kind === "gather" ? h("span", { title: l.learn_note || "" }, h("strong", {}, l.recipe_name), " ", colourPill(l.colour), h("span", { class: "sub" }, " no smelt gives points here: level by mining these nodes")) : h("span", { title: "Recipe (spell) id " + l.recipe_id }, l.recipe_name, " ", colourPill(l.colour), l.alt ? h("span", { class: "sub", title: "Standard Classic node skills, not Forever's data" }, " " + l.alt) : "") },
            { key: "expected_crafts", label: "Crafts", num: true, render: (l) => l.kind === "gather" ? "—" : String(l.expected_crafts) },
            { key: "cost_per_craft", label: "Materials/craft", num: true, render: (l) => l.kind === "gather" ? "—" : money(l.cost_per_craft) },
            { key: "expected_cost", label: "Net cost", num: true, render: (l) => l.kind === "gather" ? "your time" : money(l.expected_cost), tip: "Materials for the expected crafts, less what the made items are worth (your 'What you make' choice)" },
            { key: "made", label: "Made → credit", sortVal: (l) => l.credit_total || 0, render: (l) => madeCell(l), tip: "What each craft makes and what it's worth to you; the 'What you make' table below has every value and its basis" },
            { key: "bands", label: "Colours", render: (l) => bandsTxt(l.bands) },
            { key: "learn", label: "Learn", render: (l) => l.kind === "gather" ? h("span", { class: "sub", title: l.learn_note || "" }, "node colours: Classic values") : h("span", { title: l.learn_note || "" }, l.learn === "known" ? "known" : l.learn === "auto" ? "with the profession" : l.learn === "item" ? ["recipe item ", money(l.learn_cost)] : [l.orange_estimated ? `trainer (~${l.bands[0]})` : `trainer (${l.bands[0]})`, l.learn_cost ? [" ", money(l.learn_cost)] : ""]) },
            { key: "reagents", label: "Materials", render: (l) => h("span", { class: "sub" }, Object.entries(l.reagents).map(([i, q]) => `${q}× ${(d.shopping.find((m) => String(m.item_id) === i) || {}).name || "item " + i}`).join(", ")) },
            { key: "x", label: "", render: (l) => l.kind === "gather" ? "" : h("button", { title: "Leave this recipe out and re-plan", onclick: () => { removed.add(l.recipe_id); load(); } }, "✕") }],
            legs, { id: "lvlroute", trust: { row: (l) => l.kind === "gather" ? { conf: null, basis: null, age: null } : trustCombine(Object.keys(l.reagents || {}).map((i) => d.shopping.find((m) => String(m.item_id) === i))) }, sort: { key: "range", asc: true }, empty: "No route." }),
          removed.size ? h("p", { class: "note" }, `Left out by you: ${removed.size} recipe${removed.size > 1 ? "s" : ""}. `, h("a", { href: "javascript:void 0", onclick: () => { removed = new Set(); load(); } }, "Put them all back")) : null),
        madeCard(legs),
        card(["Shopping list", info("Expected quantities for the whole route (round up a little for bad luck). 'You have' counts what your characters hold in bags, bank and mail. Vendor items use the price the addon saw, else the game's usual vendor price.")],
          table([{ key: "name", label: "Material", render: (m) => h("a", { href: "#/item/" + m.item_id }, m.name) },
            { key: "qty", label: "Expected", num: true }, { key: "have", label: "You have", num: true },
            { key: "buy", label: "Buy", num: true, render: (m) => h("strong", {}, String(Math.max(0, m.buy - (m.have || 0)))) },
            { key: "source", label: "From" }, { key: "unit", label: "Each", num: true, render: (m) => money(m.unit) },
            { key: "cost", label: "Cost", num: true, render: (m) => h("span", {}, money(m.cost), m.estimate ? h("span", { class: "sub", title: m.note || "" }, " est.") : "") }], d.shopping, { id: "lvlshop", trust: { of: (m) => m.source === "vendor" ? { basis: "vendor", conf: m.conf ?? 0.95 } : {} }, empty: "Nothing to buy." }),
          h("div", { class: "row end mt-8" }, h("button", { class: "primary", onclick: shopCart }, "Add to cart"))),
        card("How it's worked out", h("ul", {}, d.assumptions.map((a) => h("li", {}, a)))),
        d.excluded.length ? card(["Left out", info("Recipes the planner couldn't use. Recipe items that aren't on the AH (drops, quests, limited vendors) are left out because their cost can't be known; materials with no price leave their recipe out rather than counting them as free.")],
          table([{ key: "name", label: "Recipe" }, { key: "why", label: "Why" },
            { key: "x", label: "", render: (e) => e.why === "you removed it" ? h("button", { onclick: () => { removed.delete(e.recipe_id); load(); } }, "Put back") : "" }], d.excluded, { id: "lvlexcl" })) : null,
        card(["Recipe colours", info("If the game shows different colours for a recipe than the database, enter them here with the recipe's spell id (hover a route row's recipe to see it). They replace the database's colours for planning. Leave all four empty and Save to go back to the database's.")],
          h("form", { class: "inline", onsubmit: saveBands }, rid, ...band, h("button", {}, "Save"),
            h("button", { type: "button", title: "Remove your colours for this recipe: the database's come back", onclick: (e) => { band.forEach((b) => { b.value = ""; }); saveBands(e); } }, "Reset to database"))));
    } catch (e) { out.replaceChildren(errorBox(e)); }
  }
  const USED = { vendor: "vendor", ah: "AH", de: "disenchant" };
  const priceTip = (basis, at) => (basis || "") + (at ? ` · ${age(at)} (${new Date(at).toLocaleString()})` : "");
  function madeCell(l) {
    const m = l.made;
    if (!m) return l.kind === "gather" ? "" : h("span", { class: "sub" }, "makes nothing");
    return h("span", {}, `${m.qty > 1 ? m.qty + "× " : ""}${m.name}`, " ",
      m.used ? h("span", { class: "sub", title: "Counted per craft (only down to a zero cost)" }, USED[m.used], " ", money(m.counted)) : h("span", { class: "sub" }, m.mode === "none" ? "kept" : "no credit"),
      m.de && m.de.needs && (m.used === "de" || m.mode === "de") ? h("span", { class: "pill warn ml-4" }, m.de.needs) : "");
  }
  function madeCard(legs) {
    const rows = legs.filter((l) => l.made);
    if (!rows.length) return null;
    const val = (x, extra) => x && x.value ? h("span", { title: priceTip(x.basis, x.observed_at) }, money(x.value), extra || "") : h("span", { class: "muted" }, "no data");
    return card(["What you make", info("Per step: the item each craft makes and its value sold to a vendor (game data), on the AH (after the cut) and disenchanted (the expected materials × their price here; materials of unknown price add nothing). 'Used' is what your 'What you make' choice counted. Values are per craft; expected materials are for the step's expected crafts. Hover a value for its source and age.")],
      table([{ key: "range", label: "Skill", sortVal: (l) => l.skill_from },
        { key: "made", label: "Made item", render: (l) => h("a", { href: "#/item/" + l.made.item_id }, `${l.made.qty > 1 ? l.made.qty + "× " : ""}${l.made.name}`) },
        { key: "dem", label: "Disenchants into (expected)", render: (l) => {
          const de = l.made.de;
          if (!de.eligible) return h("span", { class: "sub" }, de.why);
          return h("span", { class: "sub", title: (de.band || "") + " · " + (de.table || "") }, de.materials.map((x, i) => h("span", { title: priceTip(x.basis, x.observed_at) },
            i ? ", " : "", `${(x.expected * l.expected_crafts).toFixed(1)}× ${x.name}`, x.unit ? [" @ ", money(x.unit)] : h("span", { class: "muted" }, " (no price)"))),
            de.needs ? h("span", { class: "pill warn ml-4" }, de.needs) : "",
            de.rates ? [" ", DE.ratesTag(de.rates)] : "");
        } },
        { key: "de", label: "Disenchant", num: true, sortVal: (l) => l.made.de.value, render: (l) => l.made.de.eligible ? (l.made.de.value ? h("span", { title: l.made.de.basis + " · " + l.made.de.table }, money(l.made.de.value), l.made.de.unpriced.length ? h("span", { class: "sub" }, " partial") : "") : h("span", { class: "muted", title: l.made.de.basis }, "no price")) : h("span", { class: "muted" }, "—") },
        { key: "vendor", label: "Vendor", num: true, sortVal: (l) => (l.made.vendor || {}).value, render: (l) => val(l.made.vendor) },
        { key: "ah", label: "AH", num: true, sortVal: (l) => (l.made.ah || {}).value, render: (l) => l.made.ah ? val(l.made.ah) : h("span", { class: "muted", title: l.made.ah_note }, "no data") },
        { key: "sells", label: "Expected to sell", num: true, sortVal: (l) => (l.made.sell_through || {}).fraction, tip: "The share of the units this plan makes that is expected to sell on the AH (its demand here and what's listed cheaper); the AH credit counts only that share, the rest at the vendor price",
          render: (l) => { const st = l.made.sell_through; if (!st) return h("span", { class: "muted" }, "—");
            return h("span", { title: st.basis }, st.fraction == null ? h("span", { class: "pill warn" }, "no demand data") : `${Math.round(st.fraction * 100)}% of ${st.units}`); } },
        { key: "used", label: "Used", render: (l) => l.made.used ? h("strong", {}, USED[l.made.used]) : h("span", { class: "sub" }, l.made.mode === "none" ? "kept (no credit)" : "no credit: no value known") },
        { key: "gross_cost", label: "Gross", num: true, render: (l) => money(l.gross_cost), tip: "Materials for the step's expected crafts" },
        { key: "credit_total", label: "Credit", num: true, render: (l) => money(l.credit_total), tip: "What the made items are worth for the step (only down to zero per craft)" },
        { key: "expected_cost", label: "Net cost", num: true, render: (l) => h("strong", {}, money(l.expected_cost)) }],
        rows, { id: "lvlmade", sort: { key: "range", asc: true } }),
      h("p", { class: "note" }, rows[0].made.de.table ? `Disenchant results: ${rows[0].made.de.table}. ` : "", "Disenchant values are averages: a single disenchant can give less (or a shard). Each made item's rates are labelled: your own (from your disenchants of that band), blended with typical, or typical. Materials are valued after the AH cut, or at full market value when you have (or are levelling) Enchanting and may keep them."));
  }
  const rid = h("input", { type: "number", placeholder: "recipe (spell) id", class: "w-130", "aria-label": "Recipe (spell) id" });
  const band = ["orange", "yellow", "green", "grey"].map((k) => h("input", { type: "number", placeholder: k, class: "w-80", "aria-label": "Skill level where the recipe turns " + k }));
  async function saveBands(e) {
    e.preventDefault();
    if (!String(rid.value).trim()) { toast("Enter the recipe (spell) id first."); return; }
    try {
      const r = await post(`/api/recipes/${rid.value}/bands`, { orange: band[0].value, yellow: band[1].value, green: band[2].value, grey: band[3].value });
      // say what happened (TAB-APPC-015): saved, or every field empty = back to the recipe database's colours
      toast(r.reset ? `Recipe ${rid.value}: your colours removed${r.bands ? ` (back to ${r.bands.join(" / ")})` : ""}.` : `Recipe ${rid.value}: colours saved (${band.map((b) => b.value).join(" / ")}).`);
      load();
    }
    catch (err) { toast(err.message); }
  }
  [ch, prof, credit, knownOnly, objective].forEach((x) => x.addEventListener("change", () => { if (x === ch || x === prof) current.value = ""; load(); }));
  load();
  return h("div", { class: "grid" }, filterBar(h("label", {}, "Character", ch), h("label", {}, "Profession", prof),
    h("label", {}, "From skill", current), h("label", {}, "To", target), h("label", {}, "What you make", credit), h("label", {}, "Route", objective),
    h("label", { title: "Only recipes this character already knows (otherwise every recipe, including ones to learn)" }, knownOnly, " Only recipes I know"),
    h("button", { class: "primary", onclick: load }, "Plan")), out);
});

// ── 7. Farming rankings ──────────────────────────────────────────────────────
route("farming", "Farming Rankings", async () => {
  if (!state.market) return noMarket();
  const d = await api("/api/farming?" + mq());
  const r = d.rankings;
  const T = [["highest_gph", "Highest GPH"], ["low_level", "Low level"], ["mid_level", "Mid level"], ["level_60", "Level 60"], ["cloth", "Cloth"], ["profession_materials", "Profession mats"], ["raw_gold", "Raw gold"]];
  const cols = [{ key: "zone", label: "Zone" }, { key: "median_net_gph", label: "Net GPH (estimate)", num: true, render: (x) => h("span", { title: x.gph_label || null }, money(x.median_net_gph), estTag("est"),
      x.sessions_incomplete_value ? h("span", { class: "pill warn", "data-value-incomplete": "1", title: `${x.sessions_incomplete_value} session(s) here have loot with no AH or vendor price, left out of the value: the estimate is low by their worth` }, "value incomplete") : null), tip: "Estimate: median over your sessions of coin + items at TODAY'S market value − AH cut − consumables (assumes the loot sells)" },
    { key: "realized_gph", label: "Realised GPH (actual)", num: true, render: (x) => realisedGphCell(x.realized_gph, x.sold_share, x.realised_note),
      tip: "What actually came in over your sessions here whose sales are matched well enough to show a figure (the same rule as Recorded sessions below): " + (d.realized_basis || "") },
    { key: "median_raw_gph", label: "Raw coin GPH", num: true, prio: 2, render: (x) => money(x.median_raw_gph), tip: "Observed looted coin only" },
    { key: "sessions", label: "Sessions", num: true, prio: 3 }, { key: "hours", label: "Hours", num: true, prio: 3 }, { key: "category", label: "Type", prio: 2, render: (x) => FARM_CATEGORY[x.category] || FARM_RULE(x.category) },
    { key: "levels", label: "Levels", prio: 2, render: (x) => x.levels.join(", ") || "?" }, { key: "evidence", label: "Evidence", cls: "wrap-cell", prio: 2, render: (x) => `${x.sessions} recorded session${x.sessions === 1 ? "" : "s"}; loot valued at today's prices` }, { key: "data_as_of", label: "Prices", render: (x) => fresh(x.data_as_of) }];
  // the rankings in one titled panel with its tabs (Stage 6); the tab you chose is kept under its old key (farm.tab)
  return h("div", { class: "grid" }, h("p", { class: "note m-0" }, r.note),
    panel(["Zone rankings", estTag("estimates")], { id: "farm", storeKey: "farm.tab", tabs: T.map(([k, l]) => ({ key: k, label: l,
      render: () => table(cols, r[k], { id: "farm." + k, label: "Zone rankings: " + l, wrapClass: "wrap-heads", trust: { of: () => ({ confTip: "How many of your sessions back it: n / (n + 2), at most 0.85" }) }, empty: "No recorded sessions in this category. Record sessions in game with /gi start and /gi stop." }) })) }),
    card(["Recorded sessions", info("Estimated = the loot at today's market price, assuming all of it sells. Realised so far = what really came in: " + (d.realized_basis || "") + " Projected = realised so far plus the units you still hold, at your own past sale prices. The three are never mixed. Click a row for the audit: every sale matched to the session, with its mail and rule.")],
      farmingSessionsTable(d.sessions || [])));
});

// The recorded sessions: the three GPH figures of `sessions[].gph` side by side and never mixed (estimate /
// actual / estimate), the fate of the loot and the match confidence. A row opens the audit
// (GET /api/farming/realised): each attributed sale with its source mail, rule, units and proceeds.
const FARM_RULE = (k) => String(k || "").replace(/_/g, " ");
// What most of a zone's loot was (farming/engine.py TRADE_GOODS), in words (audit M9, review M7)
const FARM_CATEGORY = { cloth: "Cloth", leather: "Leather", metal_stone: "Metal & stone", cooking: "Cooking", herb: "Herbs", elemental: "Elemental", other: "Other loot", raw_gold: "Coin only" };
function farmLootLine(x) {
  const r = x.realized || {}, g = x.gph || {};
  const sold = r.units_sold, unsold = g.unsold_units ?? r.unsold_units, unknown = g.unknown_units ?? r.unknown_units;
  if (sold == null && unsold == null && unknown == null) return h("span", { class: "muted", title: "No loot record for this session" }, "n/a");
  const n = (v) => (v == null ? "?" : String(v));
  return h("span", { title: r.units_looted != null ? `${r.units_looted} unit(s) looted` + (r.units_crafted ? `, ${r.units_crafted} crafted` : "") + (r.units_disenchanted ? `, ${r.units_disenchanted} disenchanted` : "") : null },
    `${n(sold)} sold, ${n(unsold)} unsold, ${n(unknown)} unknown`);
}
function farmEstimateCell(x) {
  const g = x.gph || {};
  const v = g.gph_theoretical ?? x.gph_theoretical;
  if (v == null) return noData("No per-hour estimate for this session", "n/a");
  const unval = x.unvalued_items || [];
  return h("span", { class: "nowrap", title: (g.theoretical_label || x.gph_label || "") + (unval.length ? `. ${unval.length} item type(s) have no AH or vendor price and are left out of the value: the estimate is low by their worth.` : "") },
    money(v), estTag("estimate"), x.value_complete === false || unval.length ? h("span", { class: "pill warn", "data-value-incomplete": "1" }, `${unval.length || "some"} unvalued`) : null);
}
// One realised-GPH cell for the Rankings (zone) and the Recorded sessions (session) tables (UI review H2): the same
// rule on both (farming/realized.by_zone pools only sessions whose own figure is shown); no figure = the note
// instead, never a number; a figure with nothing sold yet says "coin only", not "0% sold".
function realisedGphCell(v, share, note) {
  if (v == null) return h("span", { class: "muted realised-note", "data-realised-note": "1", "data-csv": note ? "none yet: " + note : "none yet" }, h("span", {}, "none yet"), note ? info(note) : null);
  // the sold share on its own line under the figure, so the column stays narrow (Stage 6, review M7)
  const soldBit = share == null ? null : share === 0 ? h("div", { class: "sub", "data-coin-only": "1" }, "coin only (no sales yet)")
    : share < 1 ? h("div", { class: "sub" }, `${pct(share)} sold`) : null;
  return h("span", { class: "nowrap realised-val", "data-realised": String(v) }, money(v), actTag("actual"), note ? info(note) : null, soldBit);
}
function farmRealisedCell(x) {
  const g = x.gph || {};
  return realisedGphCell(g.gph_realised_so_far, g.sold_share, g.gph_realised_so_far == null ? (g.realised_note || g.realised_label || "no realised figure") : null);
}
function farmProjectedCell(x) {
  const g = x.gph || {};
  if (g.gph_realised_projected == null) return tipped(h("span", { class: "muted", "data-projected": "none", "aria-label": "not projected" }, "–"), g.projected_reason || "not projected");
  return h("span", { class: "nowrap", title: g.projected_label || null }, money(g.gph_realised_projected), estTag("estimate"));
}
function farmingSessionsTable(rows) {
  return table([
    { key: "zone", label: "Zone" }, { key: "hours", label: "Hours", num: true, prio: 3 },
    { key: "raw_gold", label: "Coin looted (observed)", num: true, prio: 2, render: (x) => money(x.raw_gold) },
    { key: "item_value", label: "Item value (market)", num: true, render: (x) => money(x.item_value) },
    { key: "est_ah_fees", label: "AH fees", num: true, render: (x) => money(x.est_ah_fees) },
    { key: "gph_raw", label: "Raw GPH", num: true, render: (x) => money(x.gph_raw), tip: "Observed looted coin per hour" },
    { key: "gph_theoretical", label: "Estimated GPH", num: true, sortVal: (x) => (x.gph || {}).gph_theoretical ?? x.gph_theoretical, render: farmEstimateCell,
      tip: "Estimate: the loot at today's market price, assuming all of it sells" },
    { key: "gph_realised_so_far", label: "Realised so far", num: true, sortVal: (x) => (x.gph || {}).gph_realised_so_far, render: farmRealisedCell,
      tip: "Actual: coin looted + matched AH sales after the cut + vendor sales during the session − consumables, per hour" },
    { key: "gph_realised_projected", label: "Projected", num: true, sortVal: (x) => (x.gph || {}).gph_realised_projected, render: farmProjectedCell,
      tip: "Estimate: realised so far + the units still held, at your own median sale price. A dash: not projected (hover for why)" },
    { key: "loot", label: "Loot", cls: "wrap-cell", prio: 2, sortVal: (x) => (x.realized || {}).units_sold, render: farmLootLine, tip: "What happened to the looted units: sold on the AH, still held, or no record" },
    { key: "match", label: "Match", prio: 3, sortVal: (x) => (x.gph || {}).confidence, render: (x) => { const g = x.gph || {}; return g.confidence_label ? h("span", { title: g.confidence != null ? `Match confidence ${g.confidence.toFixed(2)} (share of the loot, by ${g.share_basis || "value"}, whose fate is recorded, weighted by how each sale was matched)` : null }, g.confidence_label) : h("span", { class: "muted" }, "n/a"); },
      tip: "How sure the sales-to-session matching is" },
    { key: "item_value_priced_share", label: "Priced", num: true, render: (x) => pct(x.item_value_priced_share) }], rows,
    { id: "sessions", wrapClass: "wrap-heads", pick: true, hide: ["item_value", "est_ah_fees", "gph_raw", "item_value_priced_share"], label: "Recorded farming sessions",
      trust: { of: () => ({ confTip: "One session: n / (n + 2) = 0.33" }) }, detail: farmSessionAudit,
      empty: "No recorded sessions yet. Record one in game with /gi start and /gi stop." });
}
// The audit of one session, loaded when its row is opened.
function farmSessionAudit(x) {
  const box = h("div", { class: "detail-box farm-audit" }, loading("Loading the audit of this session…"));
  const load = async () => {
    box.replaceChildren(loading("Loading the audit of this session…"));
    let d;
    try { d = await api("/api/farming/realised?" + mq("&session=" + encodeURIComponent(x.session_id))); } catch (e) { box.replaceChildren(...retryBox(e, load)); return; }
    box.replaceChildren(...farmAuditView(d, x));
  };
  load();
  return box;
}
function farmAuditView(d, x) {
  const s = d.session || {}, g = d.gph || {}, rules = d.rules || {};
  const fig = (label, v, tag, why) => h("div", { class: "stat" }, h("div", { class: "stat-label" }, label), h("div", { class: "stat-value" }, v == null ? h("span", { class: "why" }, why || "n/a") : [money(v), "/h ", tag]));
  const nameOf = (r) => r.name || "Item " + r.item_id;
  const sales = d.sales || [], vendor = d.vendor || [], items = d.items || [];
  return [
    h("div", { class: "stat-strip" },
      fig("Estimated GPH", g.gph_theoretical, estTag("estimate")),
      fig("Realised so far", g.gph_realised_so_far, actTag("actual"), g.realised_note),
      fig("Projected", g.gph_realised_projected, estTag("estimate"), g.projected_reason)),
    h("ul", { class: "note-list" }, [g.theoretical_label, g.realised_label, g.projected_label].filter(Boolean).map((t) => h("li", {}, t))),
    h("h4", { class: "m-h4" }, "What happened to the loot"),
    items.length ? table([
      { key: "name", label: "Item", render: (r) => h("span", { "data-item": String(r.item_id), tabindex: 0 }, nameOf(r)) },
      { key: "looted", label: "Looted", num: true }, { key: "sold", label: "Sold", num: true },
      { key: "proceeds", label: "Proceeds (after cut)", num: true, render: (r) => money(r.proceeds) },
      { key: "crafted", label: "Crafted", num: true }, { key: "disenchanted", label: "Disench.", num: true },
      { key: "unsold", label: "Still held", num: true }, { key: "unknown", label: "Unknown", num: true }], items, { id: "farm-audit-items", label: "Loot of this session by item" })
      : emptyState("No loot recorded for this session"),
    h("h4", { class: "m-h4" }, `Sales matched to this session (${sales.length})`, actTag("actual")),
    sales.length ? table([
      { key: "sold_at", label: "Sold", render: (r) => r.sold_at ? h("span", { title: new Date(r.sold_at).toLocaleString() }, age(r.sold_at)) : "n/a" },
      { key: "name", label: "Item", render: (r) => h("span", { "data-item": String(r.item_id), tabindex: 0 }, nameOf(r)) },
      { key: "units", label: "Units", num: true, render: (r) => r.sale_units && r.sale_units !== r.units ? `${r.units} of ${r.sale_units}` : String(r.units) },
      { key: "proceeds", label: "Proceeds", num: true, render: (r) => r.proceeds == null ? noData("The sale mail had no amount", "no amount") : money(r.proceeds) },
      { key: "source", label: "Source", render: (r) => h("code", {}, r.source || "auction mail") },
      { key: "rule", label: "Rule", render: (r) => h("span", { title: ((rules[r.rule] || {}).meaning || "") + (r.rule_weight != null ? ` (weight ${r.rule_weight})` : "") }, FARM_RULE(r.rule)) }],
      sales, { id: "farm-audit-sales", label: "Sales matched to this session" })
      : emptyState("No AH sale matched to this session yet", g.realised_note || "Sales are read from your auction mail when the addon saves."),
    h("h4", { class: "m-h4" }, "Not attributed"),
    h("ul", { class: "note-list" },
      h("li", {}, "Vendor money during the session not counted (above the vendor value of the unaccounted loot): ", s.vendor_sales_unattributed == null ? noData("Not in this answer", "not known") : money(s.vendor_sales_unattributed)),
      s.units_sold_no_amount ? h("li", {}, `${s.units_sold_no_amount} unit(s) sold with no amount in the mail: counted as sold, not as income.`) : null,
      s.units_sold_by_other_character ? h("li", {}, `${s.units_sold_by_other_character} unit(s) sold by another of your characters (a transfer is inferred, not recorded).`) : null,
      h("li", { class: "muted" }, "AH sales that no session explains are not listed here.")),
    h("h4", { class: "m-h4" }, `Vendor transactions counted (${vendor.length})`),
    vendor.length ? table([
      { key: "at", label: "When", render: (r) => r.at ? h("span", { title: new Date(r.at).toLocaleString() }, age(r.at)) : "n/a" },
      { key: "amount", label: "Amount", num: true, render: (r) => money(r.amount) },
      { key: "source", label: "Source", render: (r) => h("code", {}, r.source) },
      { key: "rule", label: "Rule", render: (r) => h("span", { title: (rules[r.rule] || {}).meaning || "" }, FARM_RULE(r.rule)) }], vendor, { id: "farm-audit-vendor", label: "Vendor transactions counted for this session" })
      : h("p", { class: "sub" }, "None during this session."),
    (d.assumptions || x.assumptions || []).length ? h("details", {}, h("summary", {}, "Assumptions"), noteLines([...(x.assumptions || []), ...(d.assumptions || [])])) : null];
}

// ── 8. Farming routes ────────────────────────────────────────────────────────
// Route drawn in the world map's proportions (3:2), with a coordinate grid matching the in-game map.
function routeMapSvg(d) {
  const NS = "http://www.w3.org/2000/svg";
  const el = (tag, attrs, text) => { const e = document.createElementNS(NS, tag); for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v); if (text !== undefined) e.textContent = text; return e; };
  const X = (x) => x * 1.5, Y = (y) => y;
  const svg = el("svg", { viewBox: "-6 -6 162 112", class: "route-map" });
  const defs = el("defs", {});
  const mk = el("marker", { id: "rt-arrow", viewBox: "0 0 10 10", refX: "5", refY: "5", markerWidth: "4", markerHeight: "4", orient: "auto-start-reverse" });
  mk.append(el("path", { d: "M0,0 L10,5 L0,10 z", class: "rt-gold" }));
  defs.append(mk); svg.append(defs);
  svg.append(el("rect", { x: 0, y: 0, width: 150, height: 100, class: "rt-land", "stroke-width": "0.3" }));
  for (let g = 10; g < 100; g += 10) {
    svg.append(el("line", { x1: X(g), y1: 0, x2: X(g), y2: 100, class: "rt-grid", "stroke-width": "0.2" }));
    svg.append(el("line", { x1: 0, y1: Y(g), x2: 150, y2: Y(g), class: "rt-grid", "stroke-width": "0.2" }));
    svg.append(el("text", { x: X(g), y: -1.5, "font-size": "2.2", class: "rt-text", "text-anchor": "middle" }, String(g)));
    svg.append(el("text", { x: -1.5, y: Y(g) + 0.8, "font-size": "2.2", class: "rt-text", "text-anchor": "end" }, String(g)));
  }
  for (const p of d.points) {
    const c = el("circle", { cx: X(p.x), cy: Y(p.y), r: "0.7", class: p.kind === "object" ? "rt-node" : "rt-mob", opacity: "0.55" });
    c.append(el("title", {}, `${p.name || p.ref_id} (${p.x.toFixed(1)}, ${p.y.toFixed(1)}), seen ${p.sightings}x`)); svg.append(c);
  }
  const st = d.stops || [];
  for (let i = 0; i < st.length; i++) {
    const a = st[i], b = st[(i + 1) % st.length];
    if (st.length > 1) svg.append(el("line", { x1: X(a.x), y1: Y(a.y), x2: X((a.x + b.x) / 2), y2: Y((a.y + b.y) / 2), class: "rt-path", "stroke-width": "0.6", "marker-end": "url(#rt-arrow)", opacity: "0.95" }),
      el("line", { x1: X((a.x + b.x) / 2), y1: Y((a.y + b.y) / 2), x2: X(b.x), y2: Y(b.y), class: "rt-path", "stroke-width": "0.6", opacity: "0.95" }));
  }
  for (const s of st) {
    const g = el("g", {});
    g.append(el("circle", { cx: X(s.x), cy: Y(s.y), r: "2.6", class: s.n === 1 ? "rt-stop first" : "rt-stop", "stroke-width": "0.5" }));
    g.append(el("text", { x: X(s.x), y: Y(s.y) + 0.95, "font-size": "2.6", "font-weight": "700", class: "rt-stop-n", "text-anchor": "middle" }, String(s.n)));
    g.append(el("title", {}, `Stop ${s.n}${s.n === 1 ? " (start)" : ""}: ${s.what} · ${s.spots} spot(s) · ${s.x.toFixed(1)}, ${s.y.toFixed(1)}`));
    svg.append(g);
  }
  if (d.zone) svg.append(el("text", { x: 2, y: 4, "font-size": "3", class: "rt-text" }, d.zone));
  return svg;
}

route("routes", "Farming Routes", async () => {
  // filters: character level range, unknown-level mobs, only sources with drop data
  const charSel = await charSelect("route.char", true);
  charSel.firstChild.textContent = "Any level";
  const rf = store.get("route.filters", { min: "", max: "", unknown: true, drops: false });
  const lvMin = h("input", { type: "number", min: 1, max: 100, placeholder: "min", value: rf.min, class: "w-70" });
  const lvMax = h("input", { type: "number", min: 1, max: 100, placeholder: "max", value: rf.max, class: "w-70" });
  const unknownChk = h("input", { type: "checkbox", checked: rf.unknown });
  const dropsChk = h("input", { type: "checkbox", checked: rf.drops });
  const filterQS = () => {
    store.set("route.filters", { min: lvMin.value, max: lvMax.value, unknown: unknownChk.checked, drops: dropsChk.checked });
    return `level_min=${lvMin.value}&level_max=${lvMax.value}&unknown_level=${unknownChk.checked ? 1 : 0}&drops_only=${dropsChk.checked ? 1 : 0}&${mq()}`;
  };
  const filtersOn = () => lvMin.value !== "" || lvMax.value !== "" || dropsChk.checked;
  const [world, ev] = await Promise.all([api("/api/world?" + filterQS()), api("/api/everloot").catch(() => null)]);
  const sync = ev && ev.sync;
  const syncNote = () => {
    if (!ev) return null;
    if (!ev.enabled) return "Everloot sync is turned off (GOLDINTEL_EVERLOOT=0).";
    if (!sync) return "Downloading positions from Everloot starts about a minute after Gold Intel starts.";
    const done = sync.total ? ` ${Math.min(100, Math.round(100 * sync.offset / sync.total))}% (${sync.offset.toLocaleString()} of ${sync.total.toLocaleString()} records)` : "";
    return sync.state === "complete" ? `Everloot positions up to date (last full pass ${age(sync.finished_at)}).`
      : `Downloading positions from Everloot${done ? ":" + done : ""}. ${/^Everloot unavailable \(/.test(sync.message || "") ? "Everloot unreachable right now; retrying next hour." : sync.message || "Runs hourly."}${ev.has_key ? "" : " A free Everloot API key (EVERLOOT_API_KEY in settings.env) makes this much faster."}`;
  };
  const syncBtn = ev && ev.enabled ? h("button", { onclick: async (e) => { e.target.disabled = true; try { await post("/api/everloot/sync", {}); toast("Everloot sync started."); } catch (err) { toast(err.message); } } }, "Sync now") : null;
  const sourcesCard = card(["Where positions come from", info("Positions are never invented. Everloot: player-reported mob and node sightings (CC BY-SA 4.0). Your addon (0.4.0+): where you stood when you looted a node or mob.")],
    h("p", { class: "note" }, syncNote()), syncBtn,
    ev && ev.attribution ? h("p", { class: "note" }, "Everloot data: CC BY-SA 4.0, everloot.app") : null);
  if (!world.maps.length && !filtersOn()) {
    return h("div", { class: "grid" }, emptyPanel("No positions yet. They arrive from Everloot in the background, and from your own looting once the addon is updated to 0.4.0 (save with the popup or /reload)."), sourcesCard);
  }
  const mapName = (m) => m.name || `Map ${m.map_id} (no name yet)`;
  const mapSel = h("select", {});
  function fillMaps(maps) {
    let cur = store.get("route.map", "");
    if (!maps.some((m) => String(m.map_id) === String(cur))) cur = maps.length ? String(maps[0].map_id) : "";
    mapSel.replaceChildren(...(maps.length ? maps.map((m) => h("option", { value: m.map_id, selected: String(m.map_id) === cur },
      `${mapName(m)} · ${m.things} mobs/nodes · ${m.with_drops} with drop data`)) : [h("option", { value: "" }, "no maps match these filters")]));
  }
  fillMaps(world.maps);
  const filter = h("input", { type: "text", placeholder: "Filter, e.g. node, Peacebloom, Scorpid", value: store.get("route.filter", "") });
  const list = h("div"), out = h("div"), evalOut = h("div");
  const w = h("input", { type: "number", placeholder: "map width (yd)", value: store.get("route.w", ""), class: "w-130" });
  const hh = h("input", { type: "number", placeholder: "map height (yd)", value: store.get("route.h", ""), class: "w-130" });
  const sp = h("input", { type: "number", placeholder: "speed (yd/s)", value: store.get("route.sp", ""), class: "w-110" });
  const gs = h("input", { type: "number", placeholder: "e.g. 5", value: store.get("route.gs", ""), class: "w-90" });
  const ks = h("input", { type: "number", placeholder: "e.g. 20", value: store.get("route.ks", ""), class: "w-90" });
  let chosen = new Set(store.get("route.refs", []));
  let things = [];
  const ref = (x) => `${x.kind}:${x.ref_id}`;
  function showList() {
    const q = filter.value.trim().toLowerCase();
    store.set("route.filter", filter.value);
    const rows = things.filter((x) => !q || `${x.name || ""} ${x.kind} ${x.ref_id}`.toLowerCase().includes(q));
    list.replaceChildren(table([
      { key: "pick", label: "", render: (x) => h("input", { type: "checkbox", "aria-label": "Include " + (x.name || x.kind + " " + x.ref_id) + " in the route", checked: chosen.has(ref(x)), onclick: (e) => { e.stopPropagation(); e.target.checked ? chosen.add(ref(x)) : chosen.delete(ref(x)); store.set("route.refs", [...chosen]); } }) },
      { key: "name", label: "Name", render: (x) => x.name || (x.kind === "object" ? `object ${x.ref_id}` : `npc ${x.ref_id}`) },
      { key: "kind", label: "Kind", render: (x) => x.kind === "object" ? "node/object" : "mob" },
      { key: "min_level", label: "Level", render: (x) => {
          if (!x.min_level) return "";
          const lv = x.min_level === x.max_level ? String(x.min_level) : `${x.min_level}–${x.max_level}`;
          return x.level_source === "reported"
            ? h("span", { class: "muted", title: "Reported by other players (Everloot): can be wrong or from before Forever changed the zone. Target or mouse over it in game and Gold Intel records the real level." }, lv + " ?")
            : h("span", { title: "As you saw it in game" }, lv);
        } },
      { key: "materials", label: "Drops", render: (x) => x.materials && x.materials.length
          ? x.materials.slice(0, 3).map((m) => `${m.name || "item " + m.item_id} ${pct(m.rate)}`).join(", ") : h("span", { class: "muted" }, x.coin ? "coins only so far" : "no drop data yet") },
      { key: "coin", label: "Coin/kill", num: true, sortVal: (x) => x.coin ? x.coin.avg : -1, render: (x) => !x.coin ? ""
          : h("span", { class: x.coin.used ? "" : "muted", title: `Your average over ${x.coin.kills} looted corpses (your share in groups)${x.coin.used ? "" : " · too few kills to count yet"}` }, moneyText(Math.round(x.coin.avg))) },
      { key: "value_per_visit", label: "Value/visit*", num: true, render: (x) => x.value_per_visit === null ? "n/a" : money(Math.round(x.value_per_visit)) },
      { key: "points", label: "Spots", num: true },
      { key: "sources", label: "Positions" }], rows, { id: "world", limit: 300, empty: "Nothing matches the filter.",
        detail: (x) => (x.materials || []).length ? "What it drops (per kill/gather):\n" + x.materials.map((m) =>
          `- ${m.name || "item " + m.item_id}: ${pct(m.rate, 1)} of loot windows${m.avg_qty ? `, ${m.avg_qty} per drop` : ""} · ${m.source}, ${m.sample} windows${m.used ? "" : " (too few to count)"} · worth ${moneyText(m.unit_value)} each (${m.value_basis})`).join("\n")
          + (x.coin ? `\n- Coins: ${moneyText(Math.round(x.coin.avg))} a kill · your loot, ${x.coin.kills} kills${x.coin.used ? "" : " (too few to count)"}` : "")
          : x.coin ? `Coins: ${moneyText(Math.round(x.coin.avg))} a kill · your loot, ${x.coin.kills} kills${x.coin.used ? "" : " (too few to count)"}. No item drop data yet.`
          : "No drop data yet. Everloot rates download in the background; your own loot is recorded by the addon (0.5.0+)." }));
  }
  async function loadMap() {
    if (!mapSel.value) { things = []; list.replaceChildren(emptyState("No mobs or nodes match these filters. Widen the level range, include unknown-level mobs, or untick “only with drop data” (drop rates arrive in the background from Everloot and from your own looting).")); return; }
    store.set("route.map", mapSel.value);
    list.replaceChildren(loading());
    const d = await api("/api/world?map_id=" + mapSel.value + "&" + filterQS());
    things = d.things;
    showList();
  }
  async function applyFilters() {
    const d = await api("/api/world?" + filterQS());
    fillMaps(d.maps);
    out.replaceChildren(); evalOut.replaceChildren();
    await loadMap();
  }
  charSel.addEventListener("change", () => {
    store.set("route.char", charSel.value);
    const c = (state.chars || []).find((x) => String(x.character_id) === charSel.value);
    if (c && c.level) { lvMin.value = Math.max(1, c.level - 3); lvMax.value = c.level + 3; } else { lvMin.value = ""; lvMax.value = ""; }
    applyFilters();
  });
  [lvMin, lvMax].forEach((x) => x.addEventListener("change", applyFilters));
  [unknownChk, dropsChk].forEach((x) => x.addEventListener("change", applyFilters));
  async function plan() {
    store.set("route.w", w.value); store.set("route.h", hh.value); store.set("route.sp", sp.value); store.set("route.gs", gs.value); store.set("route.ks", ks.value);
    const refs = [...chosen].filter((r) => things.some((x) => ref(x) === r));
    if (!refs.length) { out.replaceChildren(emptyState("Tick at least one mob or node on this map.")); return; }
    out.replaceChildren(loading());
    try {
      const d = await api(`/api/farming/route?map_id=${mapSel.value}&refs=${encodeURIComponent(refs.join(","))}&w=${w.value}&h=${hh.value}&speed=${sp.value}&gather_s=${gs.value}&kill_s=${ks.value}&${mq()}`);
      if (!d.route) { out.replaceChildren(emptyState(d.note)); return; }
      const mapLabel = mapSel.selectedOptions[0] ? mapSel.selectedOptions[0].textContent.split(" · ")[0] : "";
      const routeName = (d.zone || mapLabel) + ": " + [...new Set(d.points.map((p) => p.name).filter(Boolean))].slice(0, 2).join(", ");
      const showBtn = h("button", { class: "primary", onclick: async () => {
        showBtn.disabled = true;
        try {
          await post("/api/farming/route/active", { map_id: +mapSel.value, refs, name: routeName, w: w.value, h: hh.value, speed: sp.value });
          toast("Route sent to the addon. In WoW: Save now (or /reload), then /gi route.");
          paintActive();
        } catch (err) { toast(err.message); }
        showBtn.disabled = false;
      } }, "Show in game");
      out.replaceChildren(
        h("div", { class: "row gap-10 ai-c wrap mb-8" }, showBtn,
          h("span", { class: "note" }, "Draws this route on WoW's own world map and guides you stop by stop with the game's waypoint arrow.")),
        routeMapSvg(d),
        h("p", { class: "note" }, `${d.stops.length} stops covering ${d.points.length} spots (from ${d.raw_sightings} sightings), in walking order; the loop returns to stop 1. Loop length: ${d.route.distance_yards !== null ? d.route.distance_yards.toLocaleString() + " yd" : d.route.distance_map_units + " map units"}${d.route.minutes_per_loop !== null ? ` · ~${d.route.minutes_per_loop} min per loop` : ""}. ${(d.route.assumptions || []).join("; ")}.`),
        table([{ key: "n", label: "Stop", num: true }, { key: "what", label: "What's there" }, { key: "spots", label: "Spots", num: true },
          { key: "x", label: "Coordinates", render: (r) => `${r.x.toFixed(1)}, ${r.y.toFixed(1)}`, sortVal: (r) => r.n }], d.stops, { id: "stops", limit: 40 }));
      evalOut.replaceChildren(routeEvaluation(d.evaluation));
    } catch (e) { out.replaceChildren(errorBox(e)); }
  }
  mapSel.addEventListener("change", () => { loadMap(); out.replaceChildren(); evalOut.replaceChildren(); });
  filter.addEventListener("input", showList);
  loadMap();
  const activeBar = h("div");
  async function paintActive() {
    let a = null;
    try { a = (await apiFetch("/api/farming/route/active")).active; } catch { /* ignore */ }
    if (!a) { activeBar.replaceChildren(); return; }
    activeBar.replaceChildren(h("div", { class: "card", style: { display: "flex", gap: "12px", alignItems: "center", flexWrap: "wrap", padding: "10px 14px" } },
      h("span", { class: "pill ok" }, "in game"),
      h("span", {}, `${a.name} · ${a.stops} stops · set ${age(a.set_at)}`),
      h("span", { class: "note" }, "In WoW: Save now (or /reload), then /gi route or the Route tab. The route also shows on your world map."),
      h("button", { style: { marginLeft: "auto" }, onclick: () => saveControl(() => post("/api/farming/route/active", { clear: true }),
        { what: "stop showing", ok: () => paintActive(), set: () => paintActive() }) }, "Stop showing")));
  }
  paintActive();
  return h("div", { class: "grid" }, activeBar,
    card(["Mobs & nodes", info("Level filter applies to mobs; gathering nodes have no level and always show. Choosing a character sets the range to its level −3 to +3; edit it freely.")],
      filterBar(h("label", {}, "Character", charSel), h("label", {}, "Mob level from", lvMin), h("label", {}, "to", lvMax),
        h("label", { class: "fd-row gap-6 ai-c as-end" }, unknownChk, "Include mobs with unknown level"),
        h("label", { class: "fd-row gap-6 ai-c as-end" }, dropsChk, "Only with drop data")),
      filterBar(h("label", {}, "Map", mapSel), h("label", {}, "Search", filter)), list),
    h("div", {},
      card(["Route", info("Nearest-neighbour + 2-opt loop through recorded positions. Nearby sightings are merged into one spot. Length is in yards when the map size is known (yours, or Everloot's player-reported map bounds); time needs your speed too (run ≈ 7 yd/s, 60% mount ≈ 11 yd/s).")],
        filterBar(h("label", {}, "Map width (yd)", w), h("label", {}, "Map height (yd)", hh), h("label", {}, "Speed (yd/s)", sp),
          h("label", {}, "Sec. per gather", gs), h("label", {}, "Sec. per kill", ks),
          h("button", { class: "primary", onclick: plan }, "Plan route")),
        h("p", { class: "note" }, "Leave map size empty to use Everloot's map bounds when known."), out)),
    evalOut,
    h("p", { class: "note" }, "* Value/visit = expected value of one kill or gather: drop rate × stack size × the item's value (AH after cut, or vendor, whichever is higher). Click a row for its drop table."),
    sourcesCard);
});

function routeEvaluation(ev) {
  if (!ev) return null;
  const k = (title, v, sub) => metric([title], v, sub);
  const kpis = h("div", { class: "metric-row" },
    k("Value per loop (estimate)", money(ev.loop_value), ev.coin_per_loop ? `materials + ${moneyText(ev.coin_per_loop)} coin from one pass` : "expected materials from one pass"),
    k("Minutes per loop", ev.loop_minutes ?? "n/a", ev.loop_minutes ? `${ev.travel_minutes} travel + ${ev.action_minutes} gathering/killing` : "needs map size, speed and seconds per action"),
    k("Gold per hour (estimate)", ev.gold_per_hour !== null ? money(ev.gold_per_hour) : "n/a", "if every spot has a spawn each loop"),
    k("Your sessions in this zone", ev.your_sessions_here ? h("span", {}, money(ev.your_sessions_here.median_gph), "/h") : "none", ev.your_sessions_here ? `median of ${ev.your_sessions_here.sessions} recorded session(s) — reality check` : "record a farming session with the addon to compare"));
  const mats = card(["Materials this route farms", info("Expected quantity and value per loop. Drop rates come from your own loot (addon) or Everloot, whichever has more loot windows.")],
    table([
      { key: "name", label: "Item", render: (m) => qname(m.name, m.quality, String(m.item_id)) },
      { key: "per_loop_qty", label: "Per loop", num: true, render: (m) => m.per_loop_qty ? m.per_loop_qty.toFixed(1) : "–" },
      { key: "unit_value", label: "Worth each", num: true, render: (m) => money(m.unit_value) },
      { key: "value_basis", label: "Valued at" },
      { key: "per_loop_value", label: "Value/loop", num: true, render: (m) => money(Math.round(m.per_loop_value)) }],
      ev.materials, { id: "routemats", sort: { key: "per_loop_value", asc: false }, detail: (m) => "Dropped by:\n- " + m.from.join("\n- "),
        empty: "No drop data for these mobs/nodes yet." }));
  const notes = card(["Assumptions and gaps"], h("ul", { class: "note" }, ...ev.notes.map((n) => h("li", {}, n))));
  return h("div", { class: "grid" }, kpis, mats, notes);
}

// ── 9. Ledger ────────────────────────────────────────────────────────────────
// Total gold over time from per-character snapshots (pure): at each snapshot, the sum of every character's
// latest known balance. It starts once each character in the history has been seen, so the total never
// jumps just because a character's first snapshot arrived.
function balanceTotal(history) {
  const rows = (history || []).filter((r) => r && r.copper !== null && r.copper !== undefined).slice().sort((a, b) => a.observed_at - b.observed_at);
  const chars = new Set(rows.map((r) => r.character_id)), last = new Map(), out = [];
  for (const r of rows) {
    last.set(r.character_id, r.copper);
    if (last.size < chars.size) continue;
    const total = [...last.values()].reduce((a, b) => a + b, 0);
    if (out.length && out[out.length - 1][0] === r.observed_at) out[out.length - 1][1] = total; else out.push([r.observed_at, total]);
  }
  return out;
}
const STRATEGY_LABEL = { flip: "Flip", cross: "Neutral ⇄ Faction", craft: "Craft", disenchant: "Disenchant", vendor_ah: "Vendor → AH", ah_vendor: "AH → vendor",
  swing: "Swing", shuffle: "Shuffle", event: "Event", item: "Item page", upgrade: "Upgrade" };
// Profit by strategy as horizontal bars: what the trades you added to the cart made once sold (track record).
function strategyProfitBars(t, labels) {
  const rows = (t.strategies || []).filter((s) => s.resolved > 0 && s.realised !== null && s.realised !== undefined)
    .map((s) => ({ label: (labels || {})[s.strategy] || STRATEGY_LABEL[s.strategy] || s.strategy, value: s.realised, text: pnl(s.realised) }))
    .sort((a, b) => b.value - a.value);
  return hbarChart(rows, { empty: "No sold trades yet: add trades to the cart, buy and sell them, and each strategy's realised profit shows here." });
}
route("ledger", "Gold Ledger", async () => {
  const ch = await charSelect("ledger.char");
  ch.firstChild.textContent = "All characters";
  const out = h("div", {}, loading());
  async function load() {
    store.set("ledger.char", ch.value);
    out.replaceChildren(loading());
    try {
      const [d, sl] = await Promise.all([api("/api/ledger?days=90&character=" + ch.value), api("/api/sales?days=30").catch(() => null)]);
      // a period's net is signed (pnl: sign, arrow, colour); with no transaction in it there is nothing to report,
      // not a gold "0c" (audit L7)
      const s = (x, t) => metric(t, x.transactions === 0 ? null : pnl(x.net), x.transactions === 0 ? "no transactions recorded" : ["in ", money(x.income), " · out ", money(x.expense)], { why: "No transactions recorded in this period" });
      const daily = d.range.daily.map((r) => [Date.parse(r.day), r.income]);
      const exp = d.range.daily.map((r) => [Date.parse(r.day), r.expense]);
      // your own balances: the total in gold (your series), each character in a neutral series colour; never the
      // profit / loss colours, which mean rise and fall (Stage 9)
      const palette = ["var(--info)", "var(--violet)", "var(--teal)", "var(--orange)", "var(--silver)", "var(--copper)"];
      const names = Object.fromEntries(d.balances.map((b) => [b.character_id, b.name]));
      const byChar = {};
      for (const r of d.balance_history) (byChar[r.character_id] = byChar[r.character_id] || []).push([r.observed_at, r.copper]);
      const balSeries = Object.entries(byChar).map(([cid, pts], i) => ({ name: names[cid] || "char " + cid, color: palette[i % palette.length], points: pts }));
      const groups = Object.entries(d.lifetime.by_group);
      const total = balanceTotal(d.balance_history);
      if (balSeries.length > 1 && total.length) balSeries.unshift({ name: "All characters", color: "var(--gold)", points: total });
      else if (balSeries.length === 1) balSeries[0].color = "var(--gold)";
      out.replaceChildren(h("div", { class: "grid" },
        h("div", { class: "metric-row" }, s(d.day, "Last 24 h"), s(d.week, "7 days"), s(d.month, "30 days"), s(d.lifetime, "Lifetime")),
        salesCard(sl, ch.value ? " (all characters)" : ""),
        h("div", { class: "grid g2" }, card(["Income vs expenditure (90 days)", info("Recorded money in and out per day. A day with no recorded transaction is a gap in the line, not a zero.")],
          lineChart([{ name: "Income", color: "var(--up)", points: daily }, { name: "Expenses", color: "var(--down)", points: exp }], { zero: true, days: true, gap: 1.5 * DAY_MS, ranges: true, id: "ledger-io", label: "Income and expenses per day" })),
          card(["Gold balance over time", info("From the addon's snapshots of each character's gold. The total starts once every character has been seen, and only changes when a snapshot arrives.")],
            lineChart(balSeries, { ranges: true, id: "ledger-bal", label: "Gold balance over time", empty: "Needs at least two gold snapshots from the addon." }))),
        h("div", { class: "grid g2" }, card(["Lifetime by category", info("Transfers between your own characters and cross-source duplicates are excluded.")],
          hbarChart(groups.map(([k, v]) => { const x = k.endsWith("(in)") ? v : -v; return { label: k, value: x, text: pnl(x) }; }).sort((a, b) => b.value - a.value), { empty: "No transactions recorded yet." }),
          h("p", { class: "note" }, `${d.lifetime.duplicates_excluded} duplicate(s) excluded · ${d.lifetime.low_confidence_transactions} transaction(s) with an inferred category`)),
          card("Balances", table([{ key: "name", label: "Character" }, { key: "copper", label: "Gold", num: true, render: (r) => money(r.copper) }, { key: "observed_at", label: "Observed", render: (r) => fresh(r.observed_at, 24) }],
            ch.value ? d.balances.filter((b) => String(b.character_id) === String(ch.value)) : d.balances, { id: "bal" }))),
        card("Recent transactions", table([{ key: "occurred_at", label: "When", render: (r) => new Date(r.occurred_at).toLocaleString(), sortVal: (r) => r.occurred_at },
          { key: "character", label: "Character", prio: 3 }, { key: "category", label: "Category", wrap: true }, { key: "amount", label: "Amount", num: true, render: (r) => money(r.amount) },
          { key: "source", label: "Source", prio: 2 }, { key: "confidence", label: "Conf.", num: true, prio: 3, render: (r) => conf(r.confidence) }, { key: "duplicate_of", label: "Dup of", prio: 2, render: (r) => r.duplicate_of ?? "" },
          // a manual entry made by mistake can be removed (TAB-APPC-006); imported rows can't
          { key: "tx_id", label: "", render: (r) => r.source === "manual" ? h("button", { title: "Remove this manual entry", onclick: async (e) => {
            e.stopPropagation();
            if (!await confirmBox(`Remove the manual entry ${r.category} ${moneyText(r.amount)}?`, "Remove", { title: "Remove ledger entry" })) return;
            try { await post(`/api/ledger/manual/${r.tx_id}/delete`, {}); toast("Manual entry removed."); load(); } catch (x) { toast("Couldn't remove it: " + x.message); } } }, "Remove") : "" },
          restockCol((r) => r.item_id ? { id: r.item_id, q: Math.abs(r.quantity || 0) || 1 } : null)], d.recent, { id: "tx" })),
        lazyCard(["Realised profit by strategy", info("What the trades you added to the cart made once sold, per strategy (from your auction mail). The same figures as the Trading Desk's track record.")],
          async () => strategyProfitBars(await api("/api/track-record"))),
        card("Manual adjustment", manualForm())));
    } catch (e) { out.replaceChildren(errorBox(e)); }
  }
  function manualForm() {
    const amt = h("input", { type: "text", placeholder: "-2g 50s or 10g" }), cat = h("select", {}, ["adjustment", "auction_sale", "auction_purchase", "vendor_sale", "vendor_purchase", "crafting_expense", "consumable", "repair", "training"].map((c) => h("option", { value: c }, c)));
    const err = h("div", { class: "field-error", role: "alert" });
    return h("div", {}, h("form", { class: "inline", novalidate: true, onsubmit: async (e) => {
      e.preventDefault();
      const v = amt.value.trim(), copper = parseMoney(v.replace(/^[-−]/, ""));
      const bad = !v ? "Enter an amount, e.g. 10g, or -2g 50s for money out." : !(copper > 0) ? "Couldn't read that amount. Use e.g. 10g, 1g 20s, -2g 50s or 12000 (copper)." : null;
      err.textContent = bad || ""; amt.setAttribute("aria-invalid", bad ? "true" : "false");
      if (bad) return;
      try { await post("/api/ledger/manual", { amount: v.replace(/^−/, "-"), category: cat.value, character_id: ch.value || null }); load(); }
      catch (x) { err.textContent = "Couldn't add: " + x.message; } } },
      h("label", {}, "Amount ", amt), h("label", {}, "Category ", cat), h("button", {}, "Add")), err,
      h("p", { class: "note" }, "The sign follows the category: sales and other income are money in, purchases, repairs, training and other costs money out (type the amount either way). Only an adjustment uses the sign you type (-2g 50s = money out)."));
  }
  ch.addEventListener("change", load);
  load();
  return h("div", {}, filterBar(h("label", {}, "Character", ch)), out);
});

// ── Restock from the ledger and the portfolio (user request 2026-12-10) ──────────────────────────────────────
// A row that names an item gets the cart button. The entry is built like the item page's "+ Cart" (group "item",
// bought at the row's house, or the house selected at the top when the row has none; sell = the 30-day median; the
// live price and when it was seen). The most it pays each comes from data: the item's current sell quote at that
// house after that house's AH cut (the break-even of the buy plan's estimate, buyPlanProfit), one copper under it,
// so a resale at the quote still leaves a profit before deposits. No sell quote or no known cut = no button, with
// the reason in a tooltip; nothing is guessed. Quotes are read once per item and house (4 at a time).
const restockCache = new Map();
let restockBusy = 0;
const restockWait = [];
function restockQuote(itemId, market) {
  const k = itemId + "@" + market;
  if (!restockCache.has(k)) restockCache.set(k, new Promise((res, rej) => {
    const go = () => { restockBusy++; api("/api/items/" + encodeURIComponent(itemId) + "?market=" + encodeURIComponent(market) + "&days=7")
      .then(res, rej).finally(() => { restockBusy--; const n = restockWait.shift(); if (n) n(); }); };
    if (restockBusy < 4) go(); else restockWait.push(go);
  }));
  return restockCache.get(k);
}
// -> { entry } or { why } (pure: the item payload, the row's quantity and house)
function restockEntry(d, itemId, qty, market, name) {
  const a = (d && d.analysis) || {};
  const sell = d && d.sell_quote && d.sell_quote.value;
  const here = ((d && d.houses) || []).find((x) => x.here) || {};
  const cut = here.cut_rate;
  if (!(sell > 0)) return { why: "No sell quote for this item at " + marketLabel(market) + ": no price to set a limit from." };
  if (cut === null || cut === undefined) return { why: "This house's AH cut isn't known: no limit can be worked out." };
  const max = Math.ceil(sell * (1 - cut)) - 1;
  if (!(max > 0)) return { why: "The sell quote after the AH cut leaves no price that could still profit." };
  const price = a.live && a.market_value ? a.market_value : null;
  return { entry: { group: "item", ...cartId(String(itemId)), name: a.name || (d.meta || {}).name || name, q: Math.max(1, Math.round(qty || 1)), max,
    from: houseOf(market), to: "", sell: a.hist_median_30d || 0, ...(price ? { price, seen: a.observed_at } : {}),
    why: "restock: at most the sale value after the cut" },
    basis: `Pays at most ${moneyFull(max)} each: the sell quote ${moneyFull(sell)} (${d.sell_quote.label || "sell quote"}) less the ${pct(cut)} AH cut at ${marketLabel(market)}, one copper under break-even. Deposits not included. An estimate, not a guaranteed resale.` };
}
function restockCell(itemId, qty, market, name) {
  if (!itemId) return h("span", { class: "muted", title: "No item on this row" }, "");
  const m = market || state.market;
  if (!m) return h("button", { type: "button", disabled: true, title: "Choose a house at the top first: the limit depends on its prices and AH cut" }, "+ Cart");
  const slot = h("span", { class: "restock", "data-restock": String(itemId), "data-csv": "" }, h("span", { class: "muted" }, "…"));
  restockQuote(itemId, m).then((d) => {
    const r = restockEntry(d, itemId, qty, m, name);
    if (!r.entry) { slot.replaceChildren(h("button", { type: "button", disabled: true, title: r.why, "aria-label": "Restock not possible: " + r.why }, "+ Cart")); return; }
    const b = Cart.button(r.entry);
    slot.title = r.basis;
    slot.replaceChildren(b);
  }).catch((e) => { if (e.name !== "AbortError") slot.replaceChildren(h("button", { type: "button", disabled: true, title: "Couldn't read the item's prices: " + e.message }, "+ Cart")); });
  return slot;
}
const restockCol = (get) => ({ key: "_restock", label: "", render: (r) => { const x = get(r); return x ? restockCell(x.id, x.q, x.market, x.name) : ""; } });

function salesCard(sl, scope = "") {
  if (!sl) return null;
  const t = sl.totals;
  const head = ["Auction sales (30 days)" + scope, info(sl.note)];
  if (!sl.items.length) return card(head, emptyState("No auction mail yet. With addon 0.7.0+, sales, purchases and expired auctions are recorded when you open your mailbox; save (/gi save) to send them here."));
  return card(head,
    h("div", { class: "metric-row" },
      metric("Sold", `${t.sold.toLocaleString()} units`, `${t.sales} sales`),
      metric(["Received (after AH cut) ", actTag()], money(t.net), ["cut ", money(t.cut)]),
      metric("Sell-through", t.sell_through == null ? null : pct(t.sell_through), `${t.expired} expired`, { why: "Nothing listed in this window" }),
      metric("Bought on the AH", t.bought ? money(t.paid) : null, `${t.bought} units`, { why: "No AH purchase in your mail in this window" })),
    table([
      { key: "name", label: "Item", render: (r) => r.item_id ? qname(r.name, null, String(r.item_id)) : (r.name || "?") },
      { key: "sold", label: "Sold", num: true },
      { key: "avg_unit", label: "Avg price", num: true, render: (r) => money(r.avg_unit) },
      { key: "net", label: "Received", num: true, render: (r) => money(r.net) },
      { key: "expired", label: "Expired", num: true },
      { key: "sell_through", label: "Sell-through", num: true, render: (r) => r.sell_through == null ? "" : pct(r.sell_through) },
      { key: "last_sale", label: "Last sale", render: (r) => r.last_sale ? age(r.last_sale) : "", sortVal: (r) => r.last_sale || 0 },
      restockCol((r) => r.item_id ? { id: r.item_id, q: r.sold || r.bought || 1, name: r.name } : null)],
      sl.items, { id: "sales", sort: { key: "net", asc: false }, stickyLast: true }));
}

// ── 10. Portfolio ────────────────────────────────────────────────────────────
route("portfolio", "Investment Portfolio", async () => {
  const d = await api("/api/portfolio");
  const open = d.positions.filter((r) => r.status === "open"), closed = d.positions.filter((r) => r.status !== "open");
  const STATUS = { open: "open", sold: "sold", written_off: "written off" };
  const sellBox = async (r) => {
    const v = await askBox("Close position: " + (r.name || "item " + r.item_key), [
      { key: "status", label: "What happened", value: "sold", options: [["sold", "Sold"], ["written_off", "Written off (used, lost, worthless)"]] },
      { key: "quantity", label: `How many (of ${r.quantity})`, type: "number", value: String(r.quantity), min: 1, width: "100px",
        check: (x) => { const n = Math.round(+x); return Number.isInteger(+x) && n >= 1 && n <= r.quantity ? null : `Enter a whole number from 1 to ${r.quantity}.`; } },
      { key: "unit_sale", label: "Price per unit", placeholder: "e.g. 1g 20s", value: r.current_value && r.quantity ? fmtGold(r.current_value / r.quantity) : "",
        hint: "Ignored for a write-off.", check: (x, all) => all.status === "written_off" || parseMoney(x) > 0 || String(x).trim() === "0" ? null : "Couldn't read that price. Use e.g. 1g 20s or 12000 (copper)." },
      { key: "sold_via", label: "That price is", value: "ah", options: [["ah", "the AH price (the house's cut comes off)"], ["net", "what I received (after any cut)"]] }],
      "Close position", "The realised result (what came in minus what you paid) is recorded on the closed position.");
    if (!v) return;
    try {
      const res = await post(`/api/portfolio/${r.position_id}/close`, { status: v.status, quantity: Math.round(+v.quantity),
        unit_sale: v.status === "sold" ? String(parseMoney(v.unit_sale)) : "0", sold_via: v.sold_via });
      toast("Closed: realised " + moneyText(res.realized));
      render({ quiet: true });
    } catch (e) { toast("Couldn't close: " + e.message); }
  };
  const del = async (r) => {
    if (!await confirmBox(`Remove ${r.name || "item " + r.item_key} × ${r.quantity} from the portfolio? Use this for a position entered by mistake; for a sale use Close.`, "Remove", { title: "Remove position" })) return;
    try { await post(`/api/portfolio/${r.position_id}/delete`, {}); render({ quiet: true }); } catch (e) { toast("Couldn't remove: " + e.message); }
  };
  const actions = (r) => h("span", { class: "row gap-4" },
    r.status === "open" ? h("button", { onclick: (e) => { e.stopPropagation(); sellBox(r); }, "aria-label": "Close or sell " + (r.name || "item " + r.item_key) }, "Close…") : null,
    h("button", { title: "Remove (entered by mistake)", "aria-label": "Remove " + (r.name || "item " + r.item_key), onclick: (e) => { e.stopPropagation(); del(r); } }, "✕"));
  const base = [{ key: "name", label: "Item", render: (r) => qname(r.name, null, r.item_key) }, { key: "quantity", label: "Qty", num: true }, { key: "unit_cost", label: "Unit cost", num: true, render: (r) => money(r.unit_cost) },
    { key: "cost", label: "Cost", num: true, render: (r) => money(r.cost) }];
  // the add form: errors next to the field, not only in a toast
  const err = h("div", { class: "field-error", role: "alert" });
  const pick = h("span", { class: "sub" }, "");
  let picked = null;
  const finder = itemPicker((it) => { picked = it; pick.textContent = (it.name || "item " + it.item_id) + " #" + it.item_id; err.textContent = ""; });
  const qty = h("input", { type: "number", min: 1, step: 1, placeholder: "qty", "aria-label": "Quantity", class: "w-80" });
  const cost = h("input", { type: "text", placeholder: "unit cost e.g. 12s", "aria-label": "Unit cost", class: "w-140" });
  const submit = async (e) => {
    e.preventDefault();
    const n = +qty.value, c = parseMoney(cost.value);
    const bad = !picked ? "Pick the item first (type its name or id)." : !(Number.isInteger(n) && n > 0) ? "Quantity: a whole number, 1 or more."
      : !(c > 0 || cost.value.trim() === "0") ? "Unit cost: e.g. 12s, 1g 20s or 12000 (copper)." : null;
    err.textContent = bad || "";
    for (const [el, on] of [[qty, /Quantity/.test(bad || "")], [cost, /Unit cost/.test(bad || "")]]) el.setAttribute("aria-invalid", on ? "true" : "false");
    if (bad) return;
    try { await post("/api/portfolio", { market_id: state.market, item_key: String(picked.item_id), quantity: n, unit_cost: String(c) }); render({ quiet: true }); }
    catch (x) { err.textContent = "Couldn't add: " + x.message; }
  };
  return h("div", { class: "grid" },
    h("div", { class: "metric-row" }, metric(["Open cost basis", actTag("paid")], money(d.open_cost)), metric(["Open value (live prices)", estTag()], money(d.open_value_live), d.note),
      metric(["Unrealized", estTag()], money(d.unrealized_live ?? (d.open_value_live - d.open_cost)), "Before AH cut; stale positions excluded" + (d.open_unpriced ? ` (${d.open_unpriced})` : "")),
      metric(["Realised", actTag(), info("Closed positions: what came in (after the AH cut) minus what you paid. Write-offs count as a loss of their cost.")], money(d.realized_total ?? 0), `${closed.length} closed position${closed.length === 1 ? "" : "s"}`)),
    card("Open positions", table(base.concat([{ key: "current_value", label: "Value now (estimate)", num: true, render: (r) => money(r.current_value) },
      { key: "unrealized", label: "Unrealized (estimate)", num: true, render: (r) => money(r.unrealized) }, { key: "price_observed_at", label: "Price seen", render: (r) => fresh(r.price_observed_at) },
      { key: "act", label: "", render: actions }, restockCol((r) => ({ id: baseId(r.item_key), q: r.quantity, market: r.market_id, name: r.name }))]), open, { id: "pos", trust: true, empty: "No open positions. Add items you're holding as investments below." })),
    closed.length ? card("Closed positions", table(base.concat([{ key: "status", label: "Result", render: (r) => STATUS[r.status] || r.status },
      { key: "unit_sale", label: "Got per unit", num: true, render: (r) => r.status === "sold" ? money(r.unit_sale) : "" },
      { key: "realized", label: "Realised (actual)", num: true, render: (r) => h("span", { class: (r.realized ?? 0) >= 0 ? "up" : "down" }, money(r.realized)) },
      { key: "closed_at", label: "Closed", render: (r) => r.closed_at ? new Date(r.closed_at).toLocaleDateString() : "", sortVal: (r) => r.closed_at || 0 },
      { key: "act", label: "", render: actions }, restockCol((r) => ({ id: baseId(r.item_key), q: r.quantity, market: r.market_id, name: r.name }))]), closed, { id: "pos.closed", sort: { key: "closed_at", asc: false } })) : null,
    card("Add position", h("form", { class: "inline", novalidate: true, onsubmit: submit },
      h("label", {}, "Item ", finder), pick, h("label", {}, "Qty ", qty), h("label", {}, "Unit cost ", cost), h("button", { class: "primary" }, "Add")), err,
      h("p", { class: "sub" }, "Added at the market selected at the top: " + (state.market ? marketLabel(state.market) : "none"))));
});

// ── 11. Characters ───────────────────────────────────────────────────────────
const WORTH_BASIS = { ah_now: ["ok", "AH now"], ah_median: ["warn", "30-day median"], ah_last_seen: ["warn", "last seen"], vendor: ["", "vendor"] };
route("characters", "Characters", async () => {
  let d;
  try { d = await api("/api/characters/worth?" + mq()); }
  catch { d = { characters: await api("/api/characters"), account: null }; }     // an older app: no values
  state.chars = d.characters;
  if (!state.chars.length) return emptyPanel("No characters yet. Install the addon, log in, and click Save now (or /reload) in game. Your data appears here automatically.");
  const A = d.account;
  const basisPill = (b, r) => b ? h("span", { class: "pill " + WORTH_BASIS[b][0], title: (A && A.basis_labels[b]) + (r && r.price_observed_at ? " · observed " + age(r.price_observed_at) : "") }, WORTH_BASIS[b][1])
    : h("span", { class: "pill bad", title: "No AH price at this house and no vendor price: not counted in the totals" }, "unpriced");
  const basisLine = (by) => Object.entries(by || {}).sort((x, y) => y[1] - x[1]).map(([b, v]) => `${WORTH_BASIS[b] ? WORTH_BASIS[b][1] : b} ${moneyText(v)}`).join(" · ");
  const acct = A ? card(["Account net worth", info(A.note)],
    figs([["Net worth", money(A.net_worth), ["gold + stock ", estTag()], { key: true, lg: true }],
      ["Gold", money(A.gold), `on ${A.gold_known} of ${A.characters} character${A.characters === 1 ? "" : "s"}`],
      ["Stock", money(A.stock_value), basisLine(A.by_basis) || "nothing priced"],
      A.unpriced_types ? ["Unpriced", h("span", { class: "warn" }, String(A.unpriced_types)), "item types (not counted)"] : null]),
    h("p", { class: "note" }, `Valued at ${A.market_id ? marketLabel(A.market_id) : "no market"} (a character's home house when it has one). `, A.note)) : null;
  return h("div", { class: "grid" }, acct, h("div", { class: "grid g2" }, state.chars.map((c) => {
    const w = c.worth;
    const inv = (c.inventory || []).slice();
    return card([`${c.name}`, h("span", { class: "pill" }, `${c.level ?? "?"} ${c.race ?? ""} ${c.class ?? ""} · ${c.faction ?? "?"}`)],
      figs([["Gold", money(c.gold), ["observed ", age(c.gold_observed_at)]],
        w ? ["Stock at market", inv.length ? money(w.stock_value) : money(null), w.unpriced_rows ? `${w.unpriced_rows} unpriced` : "", { title: basisLine(w.by_basis) }] : null,
        w ? ["Net worth", money(w.net_worth), w.net_worth === null ? "no gold or bags seen yet" : w.gold_known ? "gold + stock" : "stock only: gold not seen yet"] : null]),
      h("div", { class: "sub" }, `${c.known_recipes} known recipes · ${c.sessions} farming sessions · 30-day net `, money(c.income_30d)),
      table([{ key: "name", label: "Profession" }, { key: "skill", label: "Skill", num: true, render: (p) => `${p.skill} / ${p.max_skill}` }, { key: "observed_at", label: "Seen", render: (p) => p.observed_at > 1e11 ? age(p.observed_at) : "unknown" }], c.professions, { id: "prof" + c.character_id, empty: "No professions recorded." }),
      h("details", {}, h("summary", {}, `Inventory (${inv.length} item types${w && inv.length ? ", worth " + moneyText(w.stock_value) + (w.unpriced_rows ? ` + ${w.unpriced_rows} unpriced` : "") : ""})`),
        table([{ key: "location", label: "Where", prio: 3 },
          { key: "name", label: "Item", wrap: true, sortVal: (r) => r.name || "", render: (r) => h("a", { href: "#/item/" + r.item_id }, qname(r.name, r.quality, String(r.item_id))) },
          { key: "quantity", label: "Qty", num: true },
          ...(w ? [{ key: "unit_value", label: "Each", num: true, render: (r) => r.unit_value === null ? h("span", { class: "sub" }, "–") : money(r.unit_value) },
            { key: "value", label: "Value", num: true, tip: "What the whole stack is worth at market", render: (r) => r.value === null ? h("span", { class: "sub" }, "unpriced") : money(r.value) },
            { key: "basis", label: "Basis", prio: 2, sortVal: (r) => r.basis || "z", render: (r) => basisPill(r.basis, r) }] : [])],
          inv, { id: "inv" + c.character_id, trust: !!w ? { cls: "wrap-col" } : false, sort: w ? { key: "value", asc: false } : null })));
  })));
});

// Minimal, safe Markdown for advisor answers (text nodes only — never innerHTML).
function mdInline(text) {
  const out = [];
  const re = /(\*\*([^*]+)\*\*|`([^`]+)`|\[unverified\]|(?<![\w*])\*([^*\n]+)\*(?!\w))/g;
  let pos = 0, m;
  while ((m = re.exec(text))) {
    if (m.index > pos) out.push(text.slice(pos, m.index));
    if (m[2] !== undefined) out.push(h("strong", {}, mdInline(m[2])));
    else if (m[3] !== undefined) out.push(h("code", {}, m[3]));
    else if (m[0] === "[unverified]") out.push(h("span", { class: "unverified", title: "This amount was not found in your data" }, "unverified"));
    else out.push(h("em", {}, m[4]));
    pos = re.lastIndex;
  }
  if (pos < text.length) out.push(text.slice(pos));
  return out;
}
function renderMarkdown(src) {
  const nodes = [];
  let list = null, para = [];
  const flushPara = () => { if (para.length) { nodes.push(h("p", {}, mdInline(para.join(" ")))); para = []; } };
  const flushList = () => { if (list) { nodes.push(list); list = null; } };
  for (const raw of String(src).split("\n")) {
    const line = raw.trimEnd();
    let m;
    if (!line.trim()) { flushPara(); flushList(); continue; }
    if ((m = line.match(/^\s*#{1,6}\s+(.*)$/))) { flushPara(); flushList(); nodes.push(h("h4", {}, mdInline(m[1].replace(/\*\*/g, "")))); continue; }
    if ((m = line.match(/^\s*(?:[-*•]|\d+[.)])\s+(.*)$/))) {
      flushPara();
      const ordered = /^\s*\d/.test(line);
      const nested = /^\s{2,}/.test(line) && list;
      if (!list || (!nested && (list.tagName === "OL") !== ordered)) { flushList(); list = h(ordered ? "ol" : "ul", {}); if (ordered) list.start = parseInt(line, 10) || 1; }
      list.append(h("li", { class: nested ? "sub" : "" }, mdInline(m[1])));
      continue;
    }
    if (list && /^\s+/.test(raw) || (list && /^\*\*/.test(line))) { list.lastChild.append(h("br"), ...mdInline(line.trim())); continue; }
    flushList(); para.push(line.trim());
  }
  flushPara(); flushList();
  return nodes;
}

// ── 12. Advisor ──────────────────────────────────────────────────────────────
route("advisor", "AI Gold Advisor", async () => {
  const ch = await charSelect("adv.char", false);
  const meta = await api("/api/meta");
  // "" = your saved risk preference (Preferences below); a pick here overrides it for this question
  const prof = h("select", {}, [h("option", { value: "" }, "from preferences")].concat(meta.profiles.map((p) => h("option", { value: p, selected: p === store.get("adv.profile", "") }, p.replace("_", " ")))));
  let conv = store.get("adv.conv", null);
  const log = h("div", { class: "chat" });
  const box = h("textarea", { rows: 2, class: "w-full", "aria-label": "Ask the advisor", placeholder: "e.g. What should I flip today? How much is Linen Cloth worth? What should I do with 500 gold?" });
  const stats = h("p", { class: "note" });
  const showStats = async () => {
    try {
      const m = await api("/api/advisor/metrics?last=50");
      stats.textContent = m.answers ? `Last ${m.answers} answer(s): median ${(m.latency_ms.p50 / 1000).toFixed(1)} s, ${m.tool_calls_per_answer} tool calls each, ${m.tool_failures} tool failure(s), ${m.grounding_removed} unsupported suggestion(s) removed${m.tokens ? `, ${m.tokens.input + m.tokens.output} tokens` : ""}.` : "";
    } catch { stats.textContent = ""; }
  };
  // credits: the answer's top-level `credits` [{text, url}] (present only when a tool result it used carried
  // TradeSkillMaster / Umbral Market figures; docs/EXTERNAL_SALES.md): visible links under the answer, nothing otherwise
  const addMsg = (role, text, metaInfo, credits) => {
    const m = h("div", { class: "msg " + role + (role === "assistant" ? " md" : "") });
    if (role === "assistant") m.append(...renderMarkdown(text)); else m.append(String(text));
    const cr = role === "assistant" ? xsCredits(credits, { lead: "Figures from:", cls: "adv-credits" }) : null;
    if (cr) m.append(cr);
    if (metaInfo) m.append(h("div", { class: "meta" }, metaInfo));
    log.append(m); log.scrollTop = log.scrollHeight;
    return m;
  };
  const metaLine = (r) => `${r.mode === "llm" ? "AI model" : r.mode === "llm_context" ? "AI model (data fetched by Gold Intel)" : r.mode === "rule_based_fallback" ? `AI model unavailable${r.ai_note ? " (" + r.ai_note + ")" : ""} — answered from data (see Settings → AI model)` : "Rule-based (no AI model configured)"} · tools: ${r.tool_calls.map((t) => t.name).join(", ") || "none"}${r.grounding.unverified.length ? ` · ${r.grounding.unverified.length} unverified figure(s)` : " · all figures checked against your data"}${r.grounding.removed_suggestions ? ` · ${r.grounding.removed_suggestions} unsupported suggestion(s) removed` : ""}`;
  if (conv) {
    try { for (const m of await api("/api/advisor/history?conversation_id=" + conv)) if (m.role !== "tool") addMsg(m.role, m.content, null, m.credits); } catch { /* new conversation */ }
  }
  let asking = false;           // one question at a time: two in flight started two conversations (TAB-APPA-020)
  const askBtn = h("button", { class: "primary" }, "Ask");
  async function send(e) {
    e && e.preventDefault();
    const text = box.value.trim(); if (!text || asking) return;
    asking = true; askBtn.disabled = true;
    box.value = ""; addMsg("user", text);
    store.set("adv.char", ch.value); store.set("adv.profile", prof.value);
    // the model's draft streams in (figures marked until checked); the grounded answer replaces it
    const wait = h("div", { class: "loading" }, "Analysing your data…"); log.append(wait);
    const draft = h("div", { class: "msg assistant md dim" });
    try {
      const body = { message: text, conversation_id: conv, character_id: ch.value || null, market_id: state.market || null, stream: true };
      if (prof.value) body.profile = prof.value;
      let r = await post("/api/advisor/chat", body);
      if (r.job_id) {
        conv = r.conversation_id; store.set("adv.conv", conv);
        for (;;) {
          await new Promise((res) => setTimeout(res, 400));
          const v = await api("/api/advisor/stream?job=" + r.job_id);
          wait.textContent = v.stage === "reading data" ? `Reading your data (${v.tools.join(", ")})…` : v.stage === "writing" ? "Writing…" : v.stage === "checking figures" ? "Checking every figure against your data…" : "Analysing your data…";
          if (v.draft) { draft.replaceChildren(...renderMarkdown(v.draft), h("div", { class: "meta" }, v.draft_note)); if (!draft.isConnected) log.insertBefore(draft, wait); }
          if (v.done) { if (v.error) throw new Error(v.error); r = v.result; break; }
        }
      }
      conv = r.conversation_id; store.set("adv.conv", conv); wait.remove(); draft.remove();
      addMsg("assistant", r.answer, metaLine(r), r.credits);
    } catch (err) { wait.remove(); draft.remove(); addMsg("assistant", "Error: " + err.message); }
    finally { asking = false; askBtn.disabled = false; showStats(); }
  }
  box.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) send(e); });
  // preferences: only what you set here, never guessed from the chat
  const pr = await api("/api/advisor/preferences").catch(() => null);
  const prefsBox = pr ? (() => {
    const p = pr.preferences;
    const risk = h("select", {}, [h("option", { value: "" }, "not set")].concat(pr.risks.map((x) => h("option", { value: x, selected: p.risk === x }, x))));
    const cap = h("input", { type: "text", size: 8, placeholder: "e.g. 200g", value: p.capital_limit ? `${Math.floor(p.capital_limit / 10000)}g ${Math.floor(p.capital_limit / 100) % 100}s ${p.capital_limit % 100}c` : "" });
    const solo = h("input", { type: "checkbox", checked: !!p.solo });
    const focus = h("select", {}, pr.focus.map((x) => h("option", { value: x, selected: p.focus === x }, x.replace("_", " "))));
    const msg = h("span", { class: "note" });
    const save = h("button", { onclick: async (e) => {
      e.preventDefault();
      try { await post("/api/advisor/preferences", { risk: risk.value || null, capital_limit: cap.value.trim() || null, solo: solo.checked, focus: focus.value }); msg.textContent = "Saved."; }
      catch (err) { msg.textContent = "Not saved: " + err.message; }
    } }, "Save");
    return h("details", {}, h("summary", {}, "Preferences"), filterBar(h("label", {}, "Risk", risk), h("label", {}, "Capital limit", cap), h("label", {}, "Solo", solo), h("label", {}, "Focus", focus), save, msg));
  })() : "";
  showStats();
  return h("div", {}, filterBar(h("label", {}, "Character", ch), h("label", {}, "Investment profile", prof),
    h("button", { onclick: () => { conv = null; store.set("adv.conv", null); log.replaceChildren(); } }, "New conversation")),
    prefsBox,
    h("p", { class: "note" }, "Choose a free local model (Ollama) or an API model in Settings → AI model. The advisor reads only your imported data through tools. Every gold amount, percentage and quantity in an answer is checked against your data; suggestions that rely on figures not in your data are removed. While the model writes you see its draft; the checked answer replaces it."),
    log, h("form", { onsubmit: send }, box, h("div", { class: "row mt-6" }, askBtn)), stats);
});

// ── 5c. Profession Shuffles ──────────────────────────────────────────────────
route("shuffles", "Profession Shuffles", async (arg) => {
  if (!state.market) return noMarket();
  // #/shuffles/<main input item> (the Desk's "Open"): that shuffle is selected and scrolled into view (Stage 4, H3)
  const focusItem = arg ? String(arg) : null;
  const sf = store.get("shuffle.filters", { depth: "3", roi: "5", de: true, batch: "100" });
  const charSel = await charSelect("shuffle.char", true);
  charSel.firstChild.textContent = "All my characters";
  const depth = h("select", {}, [1, 2, 3, 4].map((d) => h("option", { value: d, selected: String(d) === sf.depth }, d + (d === 1 ? " step" : " steps"))));
  const roi = h("input", { type: "number", min: 0, step: 1, value: sf.roi, class: "w-70" });
  const de = h("input", { type: "checkbox", checked: sf.de });
  const batch = h("input", { type: "number", min: 1, value: sf.batch, class: "w-80" });
  const multiOnly = h("input", { type: "checkbox", checked: !!sf.multi });
  const demandSel = h("select", {}, [["any", "Any (incl. unknown)"], ["known", "Known demand only"], ["low", "Low or better"], ["medium", "Medium or better"], ["high", "High"]]
    .map(([v, l]) => h("option", { value: v, selected: v === (sf.demand || "any") }, l)));
  const out = h("div", {}, loading());
  let names = {};
  const nm = (id) => names[String(id)] || "item " + id;
  const KIND = { ah: "buy on AH", vendor_buy: "buy from vendor", craft: "craft", disenchant: "disenchant", sell: "sell on AH", vendor: "sell to vendor" };

  const demandRank = (d) => ({ unknown: -1, "none seen": 0, low: 1, medium: 2, high: 3 })[d.level] ?? 3;   // vendor = unlimited
  function shuffleDemand(d, n) {
    const cls = { high: "ok", medium: "ok", low: "warn", "none seen": "bad", unknown: "" }[d.level] ?? "ok";
    const days = d.inputs_per_day ? Math.round((n / d.inputs_per_day) * 10) / 10 : null;
    // the demand level is the shuffle's "why / why not" chip: the whole demand sentence on hover and focus
    return h("span", { class: "why-cell" }, whyChip(d.level, demandText(d, n), cls, { "data-shuffle-demand": d.level }),
      d.inputs_per_day !== null ? h("span", { class: "muted" }, ` ~${d.inputs_per_day} inputs/d`, xsMark(d.demand_external), days !== null ? ` · ${days}d for ${n}` : "") : null);
  }
  function demandText(d, n) {
    const input = d.input_listed ? ` ${d.input_listed} of the input listed now${d.input_demand_per_day ? `, ~${d.input_demand_per_day} bought per day` : ""}.` : "";
    if (d.level === "unknown") return `Demand: unknown for ${nm(d.bottleneck_item)} (needs Blizzard data or 2+ full scans within 48h).${input}`;
    if (d.level.startsWith("unlimited")) return `Demand: everything ends at a vendor, so there's no market limit.${input}`;
    return `Demand: the markets can absorb about ${d.inputs_per_day} inputs per day (bottleneck: ${nm(d.bottleneck_item)}, assuming you win ${pct(d.share)} of its estimated sales). A batch of ${n} would take about ${Math.round(n / d.inputs_per_day * 10) / 10} day(s) to sell.${input}`;
  }

  // phones: the figures the dropped columns carry, under the main input (not in the CSV: the columns are)
  function shuffleNarrow(r, n) {
    return h("div", { class: "narrow-only sub shuf-narrow", "data-narrow-figures": "1", "data-csv": "" },
      "Profit / run ", money(Math.round(r.profit_per_run)), ` · ROI ${pct(r.roi)} · Profit / ${n} `, money(Math.round(r.profit_per_unit * n)), " · Cost each ", money(Math.round(r.buy.value)),
      h("div", { class: "kpi-trust" }, trustBadge(r, { compact: true })));
  }
  function chain(r) {               // one-line summary of the main path
    const parts = [];
    let p = r;
    while (p) {
      if (p.kind === "craft") parts.push(`${p.recipe}`);
      else if (p.kind === "disenchant") parts.push("Disenchant");
      else if (p.kind === "sell") parts.push(`sell ${nm(p.item)} (AH)`);
      else if (p.kind === "vendor") parts.push(`vendor ${nm(p.item)}`);
      p = p.children && p.children.length ? p.children.slice().sort((a, b) => b.value * (b.qty || 1) - a.value * (a.qty || 1))[0] : null;
    }
    return parts.join(" → ");
  }

  function tree(p, mult, depth, lines) {   // indented step list for `mult` units of p.item
    const pad = "  ".repeat(depth);
    const q = (x) => (Math.round(x * 100) / 100).toLocaleString();
    if (p.kind === "craft") {
      const crafts = mult / p.uses;
      lines.push(`${pad}• Craft ${p.recipe} ×${q(crafts)} (${p.profession}${p.known_by ? ", known by " + p.known_by : ""}) using ${q(mult)} ${nm(p.item)}`);
      for (const o of p.other_reagents || []) lines.push(`${pad}    + ${q(crafts * o.qty)} ${nm(o.item)} — ${KIND[o.kind]} @ ${moneyText(o.value)} each`);
      for (const c of p.children || []) tree(c, crafts * (c.qty || 1), depth + 1, lines);
    } else if (p.kind === "disenchant") {
      lines.push(`${pad}• Disenchant ${q(mult)} ${nm(p.item)} (Everloot averages per disenchant)`);
      for (const c of p.children || []) tree(c, mult * (c.qty || 1), depth + 1, lines);
    } else if (p.kind === "sell") {
      lines.push(`${pad}• Sell ${q(mult)} ${nm(p.item)} on the AH @ ${moneyText(p.price)} (${p.basis}) − ${pct(p.cut)} cut = ${moneyText(mult * p.value)}${p.demand_per_day ? ` · demand ${xsRateText(p.demand_per_day, p)}` : ""}`);
    } else if (p.kind === "vendor") {
      lines.push(`${pad}• Sell ${q(mult)} ${nm(p.item)} to a vendor @ ${moneyText(p.price)} = ${moneyText(mult * p.value)}`);
    }
    return lines;
  }

  // everything a shuffle buys for n of its main input: the input, the other reagents of every craft, and
  // the materials of crafted reagents (Arcanite Bar, Thorium Bar...) down to what you buy (server: r.buys)
  function shuffleBuys(r, n) {
    const here = houseOf(state.market);
    const route = `→ ${chain(r.route)}`;
    if (!r.buys) return [];
    return r.buys.map((b) => {
      const q = Math.max(1, Math.ceil(b.qty * n - 1e-9));
      const forTxt = b.start ? route : `for ${b.for.join(", ")} ${route}`;
      return { group: "shuffle", id: b.item, name: nm(b.item), q, max: b.kind === "vendor_buy" ? Math.round(b.value) : Math.ceil(b.value * 1.05),
        from: b.kind === "vendor_buy" ? "vendor" : here, to: "", why: forTxt.slice(0, 60), price: Math.round(b.value),
        ...(b.observed_at ? { seen: b.observed_at } : {}),
        // the shuffle's whole expected profit sits on its main input's line (spread over that line's units,
        // which can include more of the same item used as a reagent further down)
        ...(b.start ? { profit: Math.round(r.profit_per_unit * n / q) } : {}) };
    });
  }
  function shoppingText(r, n) {
    const q = (x) => (Math.round(x * 100) / 100).toLocaleString();
    const lines = ["", `Shopping list for ${n} ${nm(r.start_item)} (what + Cart adds):`];
    for (const b of r.buys || []) lines.push(`  • ${Math.ceil(b.qty * n - 1e-9).toLocaleString()} ${nm(b.item)} — ${KIND[b.kind]} @ ${moneyText(b.value)}${b.start ? " (main input)" : b.for.length ? " for " + b.for.join(", ") : ""}`);
    const inter = (r.crafts || []).filter((c) => c.intermediate);
    if (inter.length) {
      lines.push("Make first (from the materials above):");
      for (const c of inter) lines.push(`  • ${c.recipe} ×${q(c.crafts * n)} → ${q(c.makes * n)} ${nm(c.item)} (${c.profession}${c.known_by ? ", " + c.known_by : ""})`);
    }
    return lines;
  }
  async function load() {
    const f = { depth: depth.value, roi: roi.value, de: de.checked, batch: batch.value, multi: multiOnly.checked, demand: demandSel.value };
    store.set("shuffle.filters", f); store.set("shuffle.char", charSel.value);
    out.replaceChildren(loading("Searching craft and disenchant chains…"));
    try {
      const d = await api(`/api/shuffles?${mq()}&character=${charSel.value}&depth=${f.depth}&min_roi=${(+f.roi || 0) / 100}&disenchant=${f.de ? 1 : 0}`);
      names = d.names;
      const n = Math.max(1, +f.batch || 100);
      const shown = d.shuffles.filter((r) => (!multiOnly.checked || r.steps > 1) && demandRank(r.demand) >= ({ any: -2, known: 0, low: 1, medium: 2, high: 3 }[f.demand || "any"]));
      const isFocus = (r) => focusItem !== null && String(r.start_item) === focusItem;
      const missing = focusItem !== null && !shown.some(isFocus);
      out.replaceChildren(
        missing ? stateNote("info", [`The shuffle you opened (${nm(focusItem)}) is not in this list`,
          d.shuffles.some(isFocus) ? ": the Multi-step or Demand filter above hides it." : ": with these filters (steps, minimum ROI, disenchanting, character) or today's prices it does not show a profit."],
          { tag: "Not found", attrs: { "data-focus-missing": "1" } }) : null,
        h("p", { class: "note" }, `${d.recipes_known} known recipes, ${d.starts_considered} starting items checked, ${d.shuffles.length} profitable shuffle(s). ` +
          (d.enchanters.length ? `Disenchanting via ${d.enchanters.join(", ")} (${d.disenchant_bands} Everloot bands).` : "No enchanter among your characters: disenchant routes are off.") +
          ` AH cut ${pct(d.cut_rate)}. Click a row for every step. * One run = one craft of the first recipe (or one disenchant).`),
        table([
          // below 1024 px the route and the professions stack under the main input (.shuf-stack) and their columns are
          // dropped, so the table fits at 768 without scrolling sideways; on a phone the key figures and the trust chip
          // stack there too (.narrow-only, as the Desk's narrowFigures) and their columns are dropped (.narrow-hide)
          { key: "start_item", label: "Main input", wrap: true, render: (r) => h("div", { class: "shuf-main" },
              h("a", { href: "#/item/" + r.start_item }, qname(names[String(r.start_item)], null, String(r.start_item))),
              h("div", { class: "shuf-stack sub", "data-shuffle-stack": "1", "data-csv": "" }, chain(r.route), r.professions.length ? h("div", {}, "Needs " + r.professions.join(", ")) : null),
              shuffleNarrow(r, n)) },
          { key: "buy", label: "Cost each", num: true, cls: "narrow-hide", sortVal: (r) => r.buy.value, render: (r) => h("span", { title: KIND[r.buy.kind] }, money(Math.round(r.buy.value))) },
          { key: "route", label: "Route", wrap: true, prio: 3, cls: "shuf-wide", sortVal: (r) => r.steps, render: (r) => chain(r.route) },
          { key: "professions", label: "Needs", prio: 3, cls: "shuf-wide", render: (r) => r.professions.join(", ") },
          { key: "steps", label: "Steps", num: true, prio: 2, tip: "Conversions in the chain (the route shows each)" },
          { key: "profit_per_run", label: "Profit / run*", num: true, cls: "narrow-hide", render: (r) => money(Math.round(r.profit_per_run), { compact: true }) },
          { key: "deposit_risk", label: "Deposit*", num: true, prio: 2, tip: "Expected deposit cost of listing one run's output on the AH (already taken off Profit per run)", sortVal: (r) => r.deposit_risk && r.deposit_risk.known ? r.deposit_risk.cost : -1, render: (r) => depositCell(r.deposit_risk && r.deposit_risk.lines && r.deposit_risk.lines.length === 1 ? r.deposit_risk.lines[0] : r.deposit_risk) },
          { key: "roi", label: "ROI", num: true, cls: "narrow-hide", render: (r) => pct(r.roi) },
          { key: "batch", label: `Profit / ${n}`, num: true, cls: "narrow-hide", tip: `Profit for ${n} of the main input`, sortVal: (r) => r.profit_per_unit, render: (r) => money(Math.round(r.profit_per_unit * n), { compact: true }) },
          { key: "demand", label: "Demand", wrap: true, prio: 3, sortVal: (r) => r.demand.inputs_per_day ?? (r.demand.level.startsWith("unlimited") ? 1e9 : -1), render: (r) => shuffleDemand(r.demand, n) },
          { key: "sells", label: "You end up selling", wrap: true, prio: 2, sortVal: (r) => r.sells.length, render: (r) => h("span", {}, ...r.sells.flatMap((x, i) => [i ? ", " : "",
            `${(Math.round(x.qty * n * 10) / 10).toLocaleString()} ${nm(x.item)}`, x.demand_per_day ? [" (", rateCell(x.demand_per_day, x, null, { lead: "~", unit: "/d" }), ")"] : null])) },
          { key: "cart", label: "", render: (r) => h("button", { class: "primary", style: { padding: "2px 8px" }, title: `Add what this shuffle buys for a batch of ${n}`, onclick: (e) => {
              e.stopPropagation(); const b = shuffleBuys(r, n); if (!b.length) return toast("This result has no shopping list: refresh the page (the app may be older than this page)");
              const took = cartAddMany(b); const inter = (r.crafts || []).filter((c) => c.intermediate).length;
              if (took) toast(`${addedOf(took, b.length)} for ${n} ${nm(r.start_item)}${inter ? `, incl. materials for ${inter} intermediate craft${inter === 1 ? "" : "s"}` : ""}`); } }, "+ Cart") }],
          shown,
          { id: "shuffles", trust: { cls: "wrap-col narrow-hide" }, hide: ["steps"], prioWide: true, wrapClass: "fit-table shuf-table", sort: { key: "profit_per_run", asc: false }, selected: focusItem === null ? null : isFocus,
            detail: (r) => [`For ${n} ${nm(r.start_item)} bought at ${moneyText(r.buy.value)} each (${KIND[r.buy.kind]}${r.buy.basis ? ", " + r.buy.basis : ""}) = ${moneyText(r.buy.value * n)}:`,
              ...tree(r.route, n, 0, []), ...shoppingText(r, n), "", `Expected profit: ${moneyText(r.profit_per_unit * n)} (${pct(r.roi)} ROI). Estimates from current prices — check them before buying a large batch.`,
              demandText(r.demand, n),
              ...d.notes.map((x) => "- " + x)].join("\n"),
            empty: "No profitable shuffles with current prices and your known recipes. Recipes come from the addon (open each profession window once); disenchant data downloads from Everloot in the background." }),
        xsTableCredits(shown, d.credits));
      if (focusItem !== null) scrollToSelected(out);
    } catch (e) { out.replaceChildren(errorBox(e)); }
  }
  [charSel, depth, de, multiOnly, demandSel].forEach((x) => x.addEventListener("change", load));
  [roi, batch].forEach((x) => x.addEventListener("change", load));
  load();
  return h("div", { class: "grid" },
    filterBar(h("label", {}, "Recipes of", charSel), h("label", {}, "Up to", depth), h("label", {}, "Min ROI %", roi),
      h("label", {}, "Batch size", batch), h("label", { class: "fd-row gap-6 ai-c as-end" }, de, "Include disenchanting"),
      h("label", {}, "Demand", demandSel),
      h("label", { class: "fd-row gap-6 ai-c as-end", title: "Single crafts are also on Crafting Profits" }, multiOnly, "Multi-step only")),
    panel(["Shuffles", estTag("estimates"), info("Shuffles turn something you can buy into something worth more through a chain of conversions you can actually do: crafting with recipes your characters know, and disenchanting if one of them is an enchanter (e.g. ore → bars → gear → disenchant → enchanting materials). Each row is one chain, after the AH cut, starting from the input you spend most on.")], {}, out));
});

// ── Alerts (deals announced once) ────────────────────────────────────────────
const DEAL_KIND = { buy_signal: ["ok", "BUY signal"], price_alert: ["warn", "Price alert"], vendor_flip: ["ok", "Vendor flip"], undercut: ["bad", "Undercut"], test: ["", "Test"] };
// A top-bar button when a newer version is out: Windows (installer) or Mac (git checkout: one click
// pulls the new code, updates the addon in your WoW folder and restarts the app).
async function installAppUpdate(latest, u = {}) {
  const mac = u.mode === "git";
  const what = mac ? `${u.behind} update${u.behind === 1 ? "" : "s"}` : `Gold Intel ${latest}`;
  const notes = mac && u.notes ? "\n\nWhat's new:\n" + u.notes.split("\n").slice(0, 12).join("\n") : "";
  if (!await confirmBox(mac ? `Install ${what} now?${notes}\n\nGold Intel first backs up your database, tests the new version, then restarts by itself and updates the in-game addon too; if the new version doesn't start, it goes back to this one. Your data and keys are kept.`
    : `Install ${what} now?\n\nIt takes about a minute. Gold Intel closes, updates and reopens by itself; your data and keys are kept.`, "Install", { title: "App update" })) return;
  // the header's wheel follows the steps from here (and the page reloads once the new version answers)
  if (!mac) {
    try { await post("/api/app-update/install", {}); toast("Downloading the update… Gold Intel will close and reopen in about a minute."); }
    catch (e) { toast(e.message); }
    kickUpdatePoll();
    return;
  }
  try { await post("/api/app-update/install", {}); } catch (e) { toast(e.message); return; }
  toast("Updating… the steps show at the top of the page. Gold Intel restarts by itself and this page reloads.");
  kickUpdatePoll();
}
// after an update: say what the game needs (once)
function showUpdateResult(u) {
  const r = u && u.last_install;
  if (!r || r.seen) return;
  const a = r.addon || {};
  const game = a.state === "ok" ? (a.restart_wow ? ` The addon (${a.version}) adds new files: quit and restart WoW to load it.` : ` In WoW, type /reload to load addon ${a.version}.`)
    : a.state === "no_wow" ? " The addon wasn't copied: the app doesn't know where WoW is (run macos/install.command once)." : a.state === "error" ? ` The addon couldn't be copied (${a.error}).` : "";
  toast("Gold Intel updated." + game, { label: "OK", fn: () => post("/api/app-update/seen", {}).catch(() => {}) });
}
async function paintAppUpdate(again = true) {
  let u;
  try { u = await apiFetch("/api/app-update"); } catch { return; }
  showUpdateResult(u);
  // A stale result starts a fresh check in the background; look again once it has had time to finish.
  if (again && u.enabled && (!u.checked_at || Date.now() - u.checked_at > 15 * 60_000)) setTimeout(() => paintAppUpdate(false), 8000);
  let el = $("#app-update-pill");
  if (!u.enabled || !u.newer) { if (el) el.remove(); return; }
  if (!el) { el = h("button", { id: "app-update-pill", class: "pill-button" }); $("#freshness").before(el); }
  el.textContent = u.mode === "git" ? `⬆ Update available (${u.behind})` : `⬆ Update to ${u.latest}`;
  el.title = u.mode === "git" ? "What's new:\n" + (u.notes || "") : "A new version of Gold Intel is available";
  el.onclick = () => installAppUpdate(u.latest, u);
}

const dealsToMarkSeen = (deals) => (deals || []).filter((r) => !r.seen_at).map((r) => r.alert_key);
async function paintDealBadge() {
  try {
    const d = await api("/api/deals");
    // the count sits on the sidebar's Alerts link and on the top bar's bell
    for (const a of [document.querySelector('#nav-list a[href="#/alerts"]'), $("#top-alerts")]) {
      if (!a) continue;
      let b = a.querySelector(".nav-badge");
      if (d.unseen && !b) { b = h("span", { class: "nav-badge" }); a.append(b); }
      if (b) { if (d.unseen) b.textContent = d.unseen > 99 ? "99+" : d.unseen; else b.remove(); }
      a.setAttribute("aria-label", d.unseen ? `Alerts (${d.unseen} new)` : "Alerts");
    }
  } catch { /* ignore */ }
}
route("alerts", "Alerts", async () => {
  const d = await api("/api/deals");
  // only the deals shown here are marked seen (GB-116): older unseen ones beyond the newest 200 stay unseen
  const shownUnseen = dealsToMarkSeen(d.deals);
  if (shownUnseen.length) { post("/api/deals/seen", { keys: shownUnseen }).then(paintDealBadge).catch(() => {}); }
  const older = d.unseen - shownUnseen.length;
  return h("div", { class: "grid" },
    older > 0 ? h("p", { class: "note" }, `${older} older unseen deal(s) aren't shown (the newest ${d.deals.length} are); they stay unseen.`) : null,
    h("p", { class: "note" }, "Deals found as soon as new data arrives (shared data, Blizzard sync or your addon save), announced once: BUY signals, your price alerts, AH listings below vendor price, vendor items that beat the AH, and your own auctions that someone undercut. New ones also arrive as a desktop notification (and on Discord if you set it up) — see Settings → Notifications."),
    card(["Deals and alerts", info("Deals found when new data arrives, newest first. Each is announced once.")], table([
      { key: "created_at", label: "When", sortVal: (r) => r.created_at, render: (r) => h("span", { class: r.seen_at ? "" : "unseen" }, age(r.created_at)) },
      { key: "kind", label: "Type", render: (r) => { const [c, l] = DEAL_KIND[r.kind] || ["", r.kind]; return h("span", { class: "pill " + c }, l); } },
      { key: "title", label: "Deal", wrap: true, render: (r) => r.item_key ? h("span", {}, h("a", { href: "#/item/" + r.item_key }, r.title), " ", eventPill(d.event_flags, String(r.item_key).split("|")[0])) : r.title },
      { key: "detail", label: "Details", wrap: "wide", prio: 3 },
      { key: "notified", label: "Sent to", prio: 2, render: (r) => r.notified || "dashboard" }],
      d.deals, { id: "deals", sort: { key: "created_at", asc: false }, empty: "No deals yet. They're checked as soon as new data arrives." })));
});

// ── Vendor flips (both directions) ───────────────────────────────────────────
// ── Opportunities board (services/opportunities.py): every strategy on one list, the same measure ─────────
route("sharedsales", "Shared Sales", async () => {
  if (!state.market) return noMarket();
  const days = store.get("sharedsales.days", 14);
  const d = await api(`/api/shared-sales/items?${mq()}&days=${days}`);
  const f = store.get("sharedsales.filters", { q: "", minSellers: 2, mineOnly: false });
  const body = h("div");
  const dayLabel = (n) => n === 1 ? "today and yesterday" : `last ${n} days`;
  const kpiCard = (label, value, sub) => metric([label], value, sub);
  const draw = () => {
    store.set("sharedsales.filters", f);
    const ql = f.q.trim().toLowerCase();
    const rows = d.rows.filter((r) => (!ql || String(r.name || r.item_key).toLowerCase().includes(ql))
      && r.sellers >= f.minSellers && (!f.mineOnly || r.mine > 0));
    const search = h("input", { type: "search", value: f.q, placeholder: "Find an item", class: "w-200", "aria-label": "Find an item" });
    search.addEventListener("input", () => { f.q = search.value; drawSoon(); });
    const daySel = h("select", { "aria-label": "Sold within" }, ...d.window_options.map((n) => h("option", { value: n, selected: n === d.days }, dayLabel(n))));
    daySel.addEventListener("change", () => { store.set("sharedsales.days", +daySel.value); render({ quiet: true }); });
    const sellSel = h("select", { "aria-label": "Sold by at least" }, ...[[2, "2+ players"], [3, "3+ players"], [5, "5+ players"]].map(([v, t]) => h("option", { value: v, selected: f.minSellers === v }, t)));
    sellSel.addEventListener("change", () => { f.minSellers = +sellSel.value; draw(); });
    const mineBox = h("input", { type: "checkbox", checked: f.mineOnly });
    mineBox.addEventListener("change", () => { f.mineOnly = mineBox.checked; draw(); });
    body.replaceChildren(
      h("div", { class: "grid g4" },
        kpiCard("Items", String(d.items), dayLabel(d.days)),
        kpiCard("Units sold", String(d.units), "by sharing players"),
        kpiCard("Gold traded", money(d.gross), "units × median price"),
        kpiCard("Last download", d.fetched_at ? age(d.fetched_at) : "never", d.use ? "updates hourly" : "Use shared sales is off")),
      !d.use || !d.url ? h("p", { class: "note warn" }, "Shared sales downloads are off or not set up: turn on Use shared sales in Settings → Shared sales.") : null,
      card(["Sold by other players at this house", info(d.note + " " + d.min_contributors_note + ".")],
        h("div", { class: "row gap-10 wrap ai-c mb-8" },
          search, daySel, sellSel, h("label", { class: "row gap-4 ai-c" }, mineBox, "Items I sold too"),
          h("span", { class: "sub" }, `${rows.length} of ${d.rows.length}`)),
        table([
          { key: "name", label: "Item", render: (r) => r.item_id ? h("a", { href: "#/item/" + r.item_id }, qname(r.name, r.quality, r.item_key)) : r.item_key },
          { key: "units", label: "Units", num: true },
          { key: "units_per_day", label: "Per day", num: true },
          { key: "median_unit", label: "Sold at (median)", num: true, render: (r) => money(r.median_unit) },
          { key: "low", label: "Range", num: true, render: (r) => r.low === r.high ? money(r.low) : h("span", {}, money(r.low), " – ", money(r.high)) },
          { key: "cheapest", label: "Listed now", num: true, render: (r) => r.cheapest ? money(r.cheapest) : "—" },
          { key: "scan", label: "Gap scan", num: true, render: (r) => r.scan ? h("span", { title: `${r.scan.players} player(s)' addon scan after Blizzard's last update` }, money(r.scan.unit), " · " + age(r.scan.at)) : "" },
          { key: "sellers", label: "Players", num: true },
          { key: "days_with_sales", label: "Days sold", num: true },
          { key: "mine", label: "You sold", num: true, render: (r) => r.mine ? String(r.mine) : "" },
          { key: "gross", label: "Gold traded", num: true, render: (r) => money(r.gross) }],
          rows, { id: "sharedsales", sort: { key: "gross", asc: false },
                  empty: d.rows.length ? "No item matches these filters." : "No shared sales at this house in this window yet. Items show once 2 or more players who share sales sold them on the same day." })));
  };
  let t = null;
  const drawSoon = () => { clearTimeout(t); t = setTimeout(draw, 150); };
  draw();
  return body;
});

// The board ranks every strategy's rows by gold per day WITHOUT your limits; Best actions (the opportunity layer)
// applies them. A row the layer rejects (its `ineligible` list) or that needs a recipe is marked on the board and
// in Your plan with the layer's own reasons, so the two panels never give opposite instructions (UI review H6).
// The board's order is not changed. gateIndex(best) -> Map(id -> { why, reasons }).
function gateIndex(best, boardId) {
  const m = new Map();
  for (const r of (best && best.ineligible) || []) m.set(r.id, { why: "fails your limits", reasons: r.reasons || [] });
  for (const r of (best && best.needs_recipe) || []) if (r && r.id && !m.has(r.id)) m.set(r.id, { why: "needs a recipe", reasons: ["none of your characters knows the recipe"] });
  // every row the layer saw, when its answer lists all of them (all eligible rows shown): a board row outside it was
  // not evaluated (the board can be an earlier build than Best actions), which is said, never read as a pass
  const acts = (best && best.actions) || [];
  const complete = !!best && (best.eligible == null || best.eligible <= acts.length);
  m.seen = complete ? new Set([...acts.map((r) => r.id), ...m.keys(), ...((best && best.unranked) || [])]) : null;
  // the same build as the board (0.25.0: one build, one build_id): the layer evaluated every board row, so a row
  // missing from its lists passed; only a different build keeps the "not checked" verdict
  if (boardId && best && best.build_id === boardId) m.seen = null;
  return m;
}
// The verdict for one board row: rejected (with reasons), not evaluated, or null (passes / unknown).
const gateOf = (idx, id) => !idx ? null : idx.get(id) || (idx.seen && !idx.seen.has(id)
  ? { why: "not checked against your limits", reasons: ["Best actions did not evaluate this row (the board may be from an earlier build; refresh the prices to rebuild it)"], unseen: true } : null);
// The one short reason a row fails your limits, for a chip ("fails: stale 68 h", "fails: confidence 0.03 < 0.40");
// the gates' full reasons go in its tip. Reasons are the layer's own "<gate>: <detail>" lines (eligibility.py); the
// cause that blocks most (stale data, then confidence...) is named first, "+N" counts the others.
const GATE_ORDER = ["fresh", "confidence", "profit", "risk_adjusted", "capital", "trade_share", "days", "access_buy", "access_sell", "recipe", "level"];
function gateShort(reasons) {
  const by = {};
  for (const x of reasons || []) { const m = /^(\w+): ([^]*)$/.exec(String(x)); if (m && by[m[1]] === undefined) by[m[1]] = m[2]; }
  const keys = Object.keys(by);
  const g = GATE_ORDER.find((k) => by[k] !== undefined) || keys[0];
  if (!g) return (reasons || []).length ? String(reasons[0]).slice(0, 40) : "a check";
  const t = by[g];
  let m;
  const s = g === "fresh" ? ((m = /([\d.]+) h old/.exec(t)) ? `stale ${Math.round(+m[1])} h` : "stale data")
    : g === "confidence" ? ((m = /confidence ([\d.]+) \(minimum ([\d.]+)\)/.exec(t)) ? `confidence ${m[1]} < ${m[2]}` : "low confidence")
    : g === "days" ? ((m = /^([\d.]+) days.*\(limit ([\d.]+)\)/.exec(t)) ? `${m[1]} d > ${m[2]} d` : "too slow to sell")
    : g === "trade_share" ? ((m = /^(\d+%) of your gold \(limit (\d+%)\)/.exec(t)) ? `${m[1]} of your gold > ${m[2]}` : "too big for one trade")
    : ({ capital: "not enough gold", access_buy: "no character there", access_sell: "no character there", recipe: "recipe not known",
         level: "level too low", risk_adjusted: "loses after risk", profit: "no profit" })[g] || g.replace(/_/g, " ");
  return s + (keys.length > 1 ? ` +${keys.length - 1}` : "");
}
// The chip on a board row or plan entry that Best actions does not recommend: one short reason, and every reason in
// words on hover AND keyboard focus (tipped). Rows stay one or two lines.
function gateLine(g) {
  if (!g) return null;
  const short = g.unseen ? "not checked" : g.why === "needs a recipe" ? "needs a recipe" : "fails: " + gateShort(g.reasons);
  const full = g.why.replace(/^./, (x) => x.toUpperCase()) + (g.reasons.length ? ": " + g.reasons.map((x) => String(x).replace(/^(\w+): (?=\1\b)/, "")).join("; ") : "") + ".";
  const el = whyChip(short, full, "warn", { "data-gate-fail": "1" });
  el.classList.add("gate-chip");
  return el;
}
// Your plan's entries are matched to board rows by strategy and key (the board's id is "<kind>:<key>:<buy>><sell>").
const gateFor = (idx, kind, key) => { if (!idx || key == null) return null; const pre = `${kind}:${key}:`; for (const [id, g] of idx) if (id.startsWith(pre)) return g; return null; };

// A board row's confidence as every surface shows it: conf_effective (aged to now by the server, 0.24.0), else the
// build's conf (an older server). Its trust record for the badge: that figure, the data's age, stale when past 12 h.
const rowConf = (r) => (r.conf_effective !== undefined ? r.conf_effective : r.conf ?? null);
const boardTrust = (r) => ({ conf: rowConf(r), age: (r.conf_basis || {}).age_s ?? null, flags: [...(r.stale ? ["stale"] : []), "estimate"] });
function confBasisTip(r) {
  const b = r.conf_basis;
  if (!b || b.built == null) return null;
  return b.decay != null && b.decay < 1 ? `Built at ${(+b.built).toFixed(2)}, aged ×${b.decay} to now (the trust model's age factor)` : "As the strategy's page rates it now";
}
// Days until the gold is back; a figure that rests on an assumption says so in words ("assumed"), not an asterisk.
function daysCell(r) {
  if (r.days === null || r.days === undefined) return noData("No estimate of the days until it sells", "n/a");
  const note = r.days_note;
  const el = h("span", { class: "nowrap", "data-csv": note ? `${r.days} (${note})` : String(r.days) }, `${r.days} d`,
    note ? h("small", { class: "days-note" }, /^assumed/.test(note) ? " assumed" : " est.") : null,
    xsMark(r.demand_external));          // the days rest on a sales rate that is TSM's or blended with it
  return note ? tipped(el, `${r.days} days until the gold is back: ${note}`) : el;
}
// The board and its track record, as the Trading Desk's panels: { board, record, setGates(best) } (nodes + a hook).
async function opportunitiesParts() {
  const d = await api("/api/opportunities?" + mq());
  const f = store.get("opp.filters", { kinds: {}, maxCost: "", minConf: 0, maxDays: "", sort: "gpd" });
  const kinds = Object.keys(d.labels || {});
  const body = h("div");
  const label = (k) => (d.labels || {})[k] || k;
  const placeName = (m) => m === "vendor" ? "a vendor" : (houseOf(m) || m || "").replace(/^./, (x) => x.toUpperCase());
  const cartLine = oppCartLine;
  let gates = null, gateErr = null;          // Best actions' verdicts (null until its answer arrives)
  const draw = () => {
    store.set("opp.filters", f);
    const maxCost = f.maxCost === "" ? null : parseMoney(f.maxCost);
    const maxDays = f.maxDays === "" ? null : +f.maxDays;
    const on = kinds.filter((k) => f.kinds[k] !== false);
    let rows = d.rows.filter((r) => on.includes(r.kind) && (maxCost == null || r.cost <= maxCost)
      && (rowConf(r) == null || rowConf(r) >= f.minConf) && (maxDays == null || r.days <= maxDays));
    const key = f.sort === "gpd_k" ? "gpd_k" : f.sort === "p10" ? "p10" : f.sort === "profit" ? "profit" : "gpd";
    rows = rows.slice().sort((a, b) => (b[key] - a[key]) || (b.gpd - a.gpd));
    const chips = h("div", { class: "chips", role: "group", "aria-label": "Strategies shown" }, ...kinds.map((k) => {
      const n = (d.counts || {})[k] || 0;
      const b = h("button", { class: "chip" + (f.kinds[k] === false ? "" : " on"), disabled: !n, "aria-pressed": f.kinds[k] === false ? "false" : "true",
        onclick: () => { f.kinds[k] = f.kinds[k] === false; draw(); } }, `${label(k)} ${n}`);
      return b;
    }));
    const costIn = h("input", { type: "text", value: f.maxCost, placeholder: "any", class: "w-90" });
    costIn.addEventListener("change", () => { const v = costIn.value.trim(); if (v && parseMoney(v) == null) { costIn.value = f.maxCost; toast("Couldn't read " + v); return; } f.maxCost = v; draw(); });
    const daysIn = h("input", { type: "number", min: "0", step: "0.5", value: f.maxDays, placeholder: "any", class: "w-70" });
    daysIn.addEventListener("change", () => { f.maxDays = daysIn.value; draw(); });
    const confSel = h("select", {}, ...[[0, "any"], [0.4, "0.40+ (Medium)"], [0.6, "0.60+"], [0.75, "0.75+ (High)"]].map(([v, t]) => h("option", { value: v, selected: +f.minConf === v }, t)));
    confSel.addEventListener("change", () => { f.minConf = +confSel.value; draw(); });
    const sortSel = h("select", {}, ...[["gpd", "Gold per day"], ["gpd_k", "Per 1,000g tied up"], ["p10", "Worst likely"], ["profit", "Total profit"]]
      .map(([v, t]) => h("option", { value: v, selected: f.sort === v }, t)));
    sortSel.addEventListener("change", () => { f.sort = sortSel.value; draw(); });
    const failing = gates ? rows.filter((r) => gateOf(gates, r.id)).length : 0;
    // phones (UI review H2, as Best actions' narrowFigures): the strategy, gold per day and the trust chip stack under
    // the item, where the Strategy, Gold/day and Trust columns are dropped (.narrow-hide); not in the CSV (data-csv "")
    const boardNarrow = (r) => h("div", { class: "narrow-only sub board-narrow", "data-narrow-figures": "1", "data-csv": "" },
      h("a", { class: "pill", href: "#/" + r.page }, r.label), " Gold/day ", h("b", {}, money(r.gpd)),
      h("div", { class: "kpi-trust" }, trustBadge(boardTrust(r), { compact: true, confTip: confBasisTip(r) })));
    // one line: what the order means and how it relates to Best actions; the method is behind the panel's info dot
    body.replaceChildren(
      h("p", { class: "sub m-0 mb-8", "data-board-basis": "1" }, "Ranked by gold per day, ", h("strong", {}, "without your limits"), ".",
        gates ? (failing ? ` ${failing} row${failing === 1 ? "" : "s"} shown here ${failing === 1 ? "is" : "are"} not recommended there (or not checked): marked beside the item.` : " No row shown here is rejected by Best actions.")
          : gateErr ? h("span", { class: "warn" }, ` Could not check these rows against your limits (${gateErr}).`) : " Checking these rows against your limits…"),
      filterBar(chips, h("span", { class: "spacer" }),
        field("Sort by", sortSel), field("Spend up to", costIn, "Rows that cost more than this are hidden (e.g. 50g)"),
        field("Back within (days)", daysIn), field("Confidence", confSel)),
      table([
        { key: "label", label: "Strategy", cls: "strat-col narrow-hide", render: (r) => h("a", { class: "pill", href: "#/" + r.page }, r.label) },
        { key: "name", label: "Item and plan", render: (r) => h("div", { class: "plan-cell" },
          h("div", { class: "plan-name" }, r.kind === "craft" ? h("a", { href: oppPageHref(r) }, r.name || "recipe " + r.item_key) : h("a", { href: "#/item/" + r.item_key }, r.name || "item " + r.item_key),
            gateLine(gateOf(gates, r.id))),
          h("div", { class: "sub plan-line", title: `${r.plan} (${placeName(r.buy_at)} → ${placeName(r.sell_at)})` }, r.plan),
          r.record ? h("div", { class: "sub " + (r.record.factor < 0.8 ? "warn" : ""), title: `Ranked at ${Math.round(r.record.factor * 100)}% of its gold per day` },
            `Track record: delivered ${Math.round(r.record.delivered * 100)}% of predicted over ${r.record.resolved} trades`) : null,
          r.pooled ? h("div", { class: "sub " + (r.pooled.above_limit ? "warn" : "ok"), title: "Other Gold Intel players' addon scan, taken after Blizzard's last update of the house: newer than your data. One player's scan can't be checked by anyone else." },
            `${r.pooled.players} player${r.pooled.players === 1 ? "" : "s"} saw `, money(r.pooled.unit), ` ${age(r.pooled.at)}` +
            (r.pooled.above_limit ? ": above your buy limit, the deal may be gone" : ": still under your buy limit")) : null,
          boardNarrow(r)) },
        { key: "gpd", label: "Gold/day", num: true, cls: "narrow-hide", render: (r) => h("b", {}, money(r.gpd)) },
        // column priority (UI review H2): Profit and Worst likely from 1024 px, Days from 760 px; Gold/day and Trust
        // always show (on a phone they stack under the item, boardNarrow), so the sticky action never covers them
        { key: "profit", label: "Profit", num: true, prio: 2, render: (r) => money(r.profit) },
        { key: "p10", label: "Worst likely", num: true, prio: 2, tip: "If the sale price comes in at the low end of its usual swings (an estimate, not a floor)",
          render: (r) => h("span", { class: r.p10 < 0 ? "bad" : "" }, money(r.p10)) },
        { key: "days", label: "Days", num: true, prio: 3, render: daysCell },
        { key: "cost", label: "Spend", num: true, render: (r) => money(r.cost) },
        { key: "gpd_k", label: "Per 1,000g", num: true, tip: "Gold per day for each 1,000g it ties up", render: (r) => money(Math.round(r.gpd_k * 10000)) },
        // the one confidence every surface shows: aged to now, with the data's age; stale never reads High (0.24.0)
        { key: "conf", label: "Trust", cls: "narrow-hide", tip: "Confidence of the row's data now (aged since the board was built) and how old the data is; the number (0 to 1) on hover",
          sortVal: rowConf, render: (r) => trustBadge(boardTrust(r), { compact: true, confTip: confBasisTip(r) }) },

        { key: "cart", label: "", render: (r) => r.cart ? Cart.button(cartLine(r)) : h("a", { class: "btn", href: oppPageHref(r), title: `Open ${r.name || "this row"} on its page (selected there)` }, "Open") }],
        rows, { id: "opp", sort: null, stickyLast: true, wrapClass: "opp-board", pick: true, hide: ["gpd_k", "cost"], rowClass: (r) => (gateOf(gates, r.id) ? "gate-failed" : "") + (r.stale ? " t-deemph" : ""),
          empty: d.total ? "Nothing matches these filters." : "No profitable trades found for this house right now (see each strategy's page for why)." }),
      // how the board measures sits behind the info control, not as a paragraph under the table (Stage 4)
      h("p", { class: "sub mt-6", "data-board-method": "1" }, `${rows.length} of ${d.total} shown. How the board measures `,
        info([d.measure ? String(d.measure).replace(/^./, (x) => x.toUpperCase()) + "." : null, ...(d.notes || [])].filter(Boolean).join(" ") || "No method notes from the board.")),
      Object.keys(d.errors || {}).length ? h("div", { class: "flag sev-warn" }, "Left out (an error): ", Object.entries(d.errors).map(([k, e]) => `${label(k)}: ${e}`).join("; ")) : null,
      xsCreditsOf(d));
  };
  draw();
  const record = h("div", {}, loading());
  api("/api/track-record").then((t) => {
    const label2 = (k) => (d.labels || {})[k] || ({ event: "Event", item: "Item page", upgrade: "Upgrade" })[k] || k;
    record.replaceChildren(t.strategies.some((s) => s.resolved > 0) ? h("div", { class: "mb-12" }, h("h4", { class: "m-0 mb-8" }, "Realised profit by strategy"), strategyProfitBars(t, d.labels)) : null,
      t.strategies.length ? table([
      { key: "strategy", label: "Strategy", render: (r) => label2(r.strategy) },
      { key: "predictions", label: "Trades added", num: true },
      { key: "resolved", label: "With sales", num: true },
      { key: "predicted", label: "Predicted", num: true, render: (r) => money(r.predicted) },
      { key: "realised", label: "Made", num: true, render: (r) => money(r.realised) },
      { key: "delivered", label: "Delivered", num: true, render: (r) => r.delivered == null ? "" : h("span", { class: r.delivered < 0.8 ? "warn" : "good" }, Math.round(r.delivered * 100) + "%") },
      { key: "hit_rate", label: "Units at a profit", num: true, render: (r) => r.hit_rate == null ? "" : Math.round(r.hit_rate * 100) + "%" },
      { key: "factor", label: "Board", render: (r) => r.factor == null ? h("span", { class: "muted" }, `needs ${t.min_resolved}`) : Math.round(r.factor * 100) + "%" }],
      t.strategies, { id: "record" })
      : h("p", { class: "muted" }, "Nothing yet: add trades to the cart, buy and sell them, and their outcome shows here."),
      h("p", { class: "note" }, ...t.notes.map((n) => n + " ")));
  }).catch((e) => record.replaceChildren(errorBox(e)));
  const setGates = (best, err) => { gates = best ? gateIndex(best, d.build_id) : null; gateErr = best ? null : (err || "no answer"); draw(); };
  return { board: h("div", { id: "opp-board" }, body, h("p", { class: "sub" }, d.from_store ? "Ready from the last build " : "Built ", age(d.built_at), ".")), record, setGates, data: d };
}

// ── Best actions (GET /api/opportunities/best; docs/OPPORTUNITY_LAYER.md): the top eligible trades by the
// risk-adjusted score, each with its score parts, the reason for its rank and its stop conditions, and the
// rows left out with their reasons. Scores and stops are estimates: never shown as a target or a guarantee.
const OPP_RISK = [["bold", "Bold"], ["balanced", "Balanced"], ["cautious", "Cautious"]];
const OPP_OBJECTIVE = [["gold_per_day", "Gold per day"], ["capital", "Return on gold tied up"], ["time", "Gold per hour of my time"]];
// The gates you can set (server ranges: min_conf 0-1, max_days 0.01-365, max_trade_share 0.0001-1). The share is
// edited as a percentage; the others as the server stores them (the "why not" reasons use the same numbers).
const OPP_GATES = [
  { pref: "min_conf", label: "Minimum confidence", short: "Min. conf.", unit: "", min: 0, max: 1, step: 0.05,
    explain: "trades whose data confidence (0 to 1) is below this are listed under Not recommended.",
    toBox: (v) => Math.round(v * 100) / 100, fromBox: (n) => n, text: (v) => (Math.round(v * 100) / 100).toFixed(2) },
  { pref: "max_days", label: "Longest wait", short: "Max. days", unit: "days", min: 0.01, max: 365, step: "any",
    explain: "trades expected to take longer than this to bring the gold back are not recommended.",
    toBox: (v) => Math.round(v * 100) / 100, fromBox: (n) => n, text: (v) => `${Math.round(v * 100) / 100} days` },
  { pref: "max_trade_share", label: "Most of my gold in one trade", short: "Max. per trade", unit: "%", min: 0.01, max: 100, step: 1,
    explain: "a trade that would tie up more than this share of your gold is not recommended (checked only when your gold is known).",
    toBox: (v) => Math.round(v * 10000) / 100, fromBox: (n) => Math.round(n * 100) / 10000, text: (v) => `${Math.round(v * 10000) / 100}%` },
];
// A score in its own unit, never styled as money that will arrive (UI review M5): "≈ 4g 12s a day · risk-adjusted
// score" in a neutral colour, the unit spelled out (docs/OPPORTUNITY_LAYER.md: the score is in gold a day, an hour
// of your time, or a ratio for the capital objective). It ranks trades; it is not an income.
function scoreFigure(score, unit, opts = {}) {
  if (score === null || score === undefined) return noData("No score: a term of it is unknown", "unranked");
  const m = /^copper (.*)$/.exec(unit || "");
  const what = opts.bare ? null : h("small", { class: "score-what" }, " · risk-adjusted score");
  return h("span", { class: "score-val nowrap", "data-score": String(score), "data-csv": m ? `${moneyText(score)} ${m[1]} (risk-adjusted score)` : `${score} ${unit || ""} (risk-adjusted score)` },
    "≈ ", m ? money(score) : String(score), " ", h("small", {}, m ? m[1] : unit || ""), what);
}
const oppWhen = (ms) => new Date(ms).toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
// The four stop conditions as lines; an unknown stop says why (stops.unknown[name]), never 0.
function stopLines(stops) {
  const s = stops || {}, why = s.unknown || {};
  const unknown = (label, name) => h("li", { class: "muted", "data-stop": name }, `${label}: unknown` + (why[name] ? ` (${why[name]})` : ""));
  const extra = (x) => [...(x.notes || []), x.note].filter(Boolean).map((n) => h("div", { class: "sub warn" }, n));
  const mb = s.max_buy, ms = s.min_sell, ex = s.expires, q = s.queue;
  return h("ul", { class: "stop-list", "aria-label": "Stop conditions" },
    mb ? h("li", { "data-stop": "max_buy", title: mb.basis || null }, "Walk away if you would pay more than ", money(mb.value), ` per ${mb.per || "unit"}`,
      mb.now != null ? [" (now ", money(mb.now), mb.headroom_pct != null ? `, ${pct(mb.headroom_pct)} headroom` : "", ")"] : null, extra(mb)) : unknown("Highest price to pay", "max_buy"),
    ms ? h("li", { "data-stop": "min_sell", title: ms.basis || null }, "Walk away if it would sell under ", money(ms.value), " each",
      ms.now != null ? [" (now ", money(ms.now), ms.margin_pct != null ? `, ${pct(ms.margin_pct)} above that` : "", ")"] : null, extra(ms)) : unknown("Lowest price to sell at", "min_sell"),
    ex ? h("li", { "data-stop": "expires", class: ex.expired ? "warn" : null, title: ex.basis || null },
      ex.expired ? h("strong", {}, "Data expired: ") : null, ex.expired ? `the prices were current until ${oppWhen(ex.value)}. Rescan before acting.` : `Rescan after ${oppWhen(ex.value)}: the prices are from ${age(ex.observed_at)}`
        + (ex.source ? ` (${String(ex.source).replace(/_/g, " ")})` : "") + ".", extra(ex)) : unknown("When the data expires", "expires"),
    q ? h("li", { "data-stop": "queue", title: q.basis || null }, `Walk away if more than ${q.value} more unit(s) undercut you`,
      q.cheaper_now != null ? ` (${q.cheaper_now} cheaper now, ${q.rate_per_day ?? "?"} sold a day, limit ${q.max_days ?? "?"} days)` : "", ". Estimate.", extra(q)) : unknown("Queue", "queue"));
}
// The score, term by term (each in gold or days), then what else the same gold could do.
function scorePartsTable(a, unit) {
  const p = a.score_parts || {}, oc = a.opportunity_cost;
  const u = p.unit || unit;
  const row = (label, value, note) => h("li", {}, h("div", { class: "row between gap-8" }, h("span", {}, label), h("span", { class: "nowrap" }, value)), note ? h("div", { class: "sub ws-normal" }, note) : null);
  const num = (v, d = 2) => v == null ? noData("Unknown", "unknown") : String(Math.round(v * 10 ** d) / 10 ** d);
  return h("ul", { class: "score-parts", "aria-label": "Score breakdown" },
    [
      row("Expected profit", p.ev == null ? noData("Unknown", "unknown") : money(p.ev), "the strategy page's own estimate"),
      row("− Risk haircut", p.risk_haircut == null ? noData("Unknown", "unknown") : ["−", money(p.risk_haircut)],
        `λ ${p.lambda ?? "?"} (${p.risk || "?"}) × (expected − worst likely ${p.p10 == null ? "unknown" : moneyText(p.p10)})`),
      row("= After risk", p.ce == null ? noData("Unknown", "unknown") : money(p.ce), "certainty equivalent"),
      row("÷ Time", p.t == null ? noData(p.unranked || "Unknown", "unknown") : num(p.t, 3), [p.t_unit, p.t_basis ? ` (${p.t_basis})` : ""].filter(Boolean).join("")),
      row("× Data quality", num(p.q), `confidence ${num(p.conf)}` + (p.delivered != null ? ` × delivered ${num(p.delivered)}` : "") + (p.delivered_basis ? `; ${p.delivered_basis}` : "")),
      row(h("b", {}, "= Score"), h("b", {}, scoreFigure(p.score ?? a.score, u)), p.unranked ? p.unranked : "rounded to 2 significant figures: an estimate built from estimates"),
      oc ? row("Opportunity cost", oc.value == null ? noData(oc.reason || "Unknown", "unknown") : scoreFigure(oc.value, u, { bare: true }), oc.reason || "") : null]);
}
function bestActionDetail(a, unit) {
  const el = a.eligibility || {}, fu = a.funding, plan = (a.opp && a.opp.action) || a.plan;
  return h("div", { class: "detail-box" },
    plan || (a.opp && a.opp.rank_reason) ? h("div", { class: "detail-why", "data-detail-why": "1" }, plan ? h("div", {}, h("b", {}, "Plan: "), plan) : null,
      a.opp && a.opp.rank_reason ? h("div", { class: "sub" }, "Why here: " + a.opp.rank_reason) : null) : null,
    h("div", {}, h("h4", { class: "m-0 mb-8" }, "Score parts"), scorePartsTable(a, unit)),
    h("div", {}, h("h4", { class: "m-h4" }, "Stop conditions"), stopLines(a.stops),
      a.cost != null ? h("div", { class: "sub", "data-spend": "1" }, "Spend: ", money(a.cost), a.qty ? ` for ${a.qty} unit${a.qty === 1 ? "" : "s"}` : "", ".") : null,
      fu ? h("div", { class: "sub" + (fu.fits === false ? " warn" : "") }, fu.fits === false ? "Does not fit your gold after the actions above. " : "", fu.note || "", fu.left_after != null ? [" Left after: ", money(fu.left_after), "."] : null) : null,
      (el.not_applied || []).length ? h("div", { class: "sub" }, "Not checked: " + el.not_applied.join("; ") + ".") : null,
      a.days_note ? h("div", { class: "sub" }, "Days: " + a.days_note + ".") : null));
}
const oppCartLine = (r) => {
  const c = r.cart;
  if (!c) return null;
  const to = c.to === "vendor" ? "vendor" : c.to ? houseOf(c.to) : "";
  return { group: c.group, ...cartId(c.item_key), name: r.name, q: c.q, max: Math.ceil(+c.max || 0),
           from: c.from === "vendor" ? "vendor" : houseOf(c.from), to, sell: c.sell || 0, why: r.label + ": " + String(r.plan || "").slice(0, 60),
           // the board's expected profit per unit: what the track record compares the outcome with
           ...(c.q > 0 ? { profit: Math.round(r.profit / c.q) } : {}),
           // the confidence shown on the row, kept with the prediction for the confidence calibration
           ...(rowConf(r) != null ? { rconf: rowConf(r) } : {}) };
};
// Pure renderer of the route's payload. `unrankedWhy`: [{ reason, n }] for rows the objective can't rank.
function bestActionsView(d, unrankedWhy) {
  const acts = d.actions || [], unit = d.score_unit, cap = d.capital || {}, prefs = d.prefs || {};
  const inel = d.ineligible || [], needs = d.needs_recipe || [], unranked = d.unranked || [];
  // the row's trust: its confidence (the one every surface shows, conf_effective), and the age, basis and flags of the
  // data behind it; an expired row (its scan is past the limit) is stale: the badge says so and the row steps down (M4)
  const isExpired = (r) => !!(r.stops && r.stops.expires && r.stops.expires.expired);
  const trustOfAct = (r) => { const o = r.opp || {}; return { conf: r.conf_effective ?? r.conf ?? o.confidence, age: o.age_s, observed_at: o.observed_at, basis: o.basis,
    flags: [...(o.flags || []), "estimate", ...(isExpired(r) || r.stale ? ["stale"] : [])] }; };
  // the decision figures under the action, shown only on narrow screens where the columns are hidden: the numbers stack (H5, D11)
  const narrowFigures = (r) => h("div", { class: "narrow-only sub", "data-narrow-figures": "1", "data-csv": "" },
    "Expected ", pnl(r.profit), " · Worst likely ", pnl(r.p10), ` · ${r.days ?? "n/a"} d · Spend `, money(r.cost), " · Score ", scoreFigure(r.score, unit, { bare: true }),
    h("div", { class: "kpi-trust" }, trustBadge(trustOfAct(r))));
  // stop conditions in one line of words (the drill-down has them in full)
  const stopsText = (r) => {
    const s = r.stops || {}, bits = [];
    const exact = (c) => money(c).textContent;           // a walk-away price is exact copper, never rounded
    if (s.max_buy) bits.push("buy ≤ " + exact(s.max_buy.value));
    if (s.min_sell) bits.push("sell ≥ " + exact(s.min_sell.value));
    if (s.expires) bits.push(s.expires.expired ? "data expired: rescan" : "rescan after " + oppWhen(s.expires.value));
    if (s.queue) bits.push(`≤ ${s.queue.value} more undercutting`);
    return bits.length ? "Stop if: " + bits.join(" · ") + "." : "Stop conditions: unknown (open the row for why).";
  };
  // the row's plan, why it ranks here and its stops, on hover and keyboard focus of the dot (and in the drill-down)
  const whyDot = (r) => {
    const plan = (r.opp && r.opp.action) || r.plan || "";
    const text = [plan ? "Plan: " + plan + "." : null, r.opp && r.opp.rank_reason ? "Why here: " + r.opp.rank_reason : null, stopsText(r)].filter(Boolean).join("\n");
    const dot = info(text);
    dot.setAttribute("data-reason", "1"); dot.setAttribute("data-stops", "1");
    return dot;
  };
  const expired = acts.filter(isExpired).length;
  // "Why not" comes right after the trade: it is the point of this list, and stays on-screen on a phone (H5)
  // phones (0.24.1): the profit and the spend stack under the trade (.narrow-only) and those columns are dropped; the
  // trade and its reasons wrap (.left-out), so the table fits at 390 px without scrolling sideways
  const leftOut = (rows, id, caption) => table([
    { key: "name", label: "Trade", render: (r) => h("div", {}, h("span", { "data-opp-id": r.id || null }, r.page ? h("a", { href: oppPageHref(r) }, r.name || r.id) : (r.name || r.id), " ", h("span", { class: "sub" }, (r.label || String(r.kind || "").replace(/_/g, " ")))),
      h("div", { class: "narrow-only sub", "data-narrow-figures": "1", "data-csv": "" }, "Expected ", money(r.profit), " · Spend ", money(r.cost))) },
    { key: "reasons", label: "Why not", sortVal: (r) => (r.reasons || []).length, render: (r) => (r.reasons || []).length
      ? h("ul", { class: "reason-list" }, r.reasons.map((x) => h("li", {}, x))) : h("span", { class: "muted" }, "no reason given") },
    { key: "profit", label: "Expected profit*", num: true, cls: "narrow-hide", render: (r) => money(r.profit) },
    { key: "cost", label: "Spend", num: true, cls: "narrow-hide", render: (r) => money(r.cost) }],
    rows, { id, caption, limit: 100, wrapClass: "left-out" });
  // nothing eligible: the reasons that block most rows, counted by check (the layer's own `failed` gates)
  const blockers = () => {
    const n = new Map();
    for (const r of inel) for (const g of new Set(r.failed || (r.reasons || []).map((x) => String(x).split(":")[0]))) n.set(g, (n.get(g) || 0) + 1);
    const words = { fresh: "prices are stale (past the 12 h a scan stays current): rescan the house in game", confidence: "confidence below your minimum",
      days: "take longer to sell than your limit", capital: "cost more than your gold", trade_share: "need too much of your gold in one trade",
      access_buy: "are bought where none of your characters trades", access_sell: "sell where none of your characters trades", recipe: "need a recipe you don't know",
      level: "need a higher level", risk_adjusted: "lose money after your risk setting", profit: "show no profit" };
    const rank = (g) => { const i = GATE_ORDER.indexOf(g); return i < 0 ? 99 : i; };     // a tie: the root cause (stale data) first
    return [...n].sort((a, b) => (b[1] - a[1]) || (rank(a[0]) - rank(b[0]))).slice(0, 3).map(([g, k]) => h("li", { "data-blocker": g }, `${k} row${k === 1 ? "" : "s"}: ${words[g] || g.replace(/_/g, " ")}`));
  };
  return [
    prefs.notes && prefs.notes.length ? h("p", { class: "note warn" }, prefs.notes.join(" ")) : null,
    cap.copper == null ? h("p", { class: "note", "data-capital": "unknown" }, h("strong", {}, "Your gold is not known: the capital gates were not checked. "), cap.basis || "")
      : h("p", { class: "sub m-0 mb-6", "data-capital": "known" }, "Gold counted: ", money(cap.copper), cap.per_trade_cap != null ? [" · at most ", money(cap.per_trade_cap), " a trade"] : null,
        cap.basis ? tipped(h("span", { class: "sub" }, " · basis"), cap.basis) : "", cap.observed_at ? [" · observed ", age(cap.observed_at)] : "",
        // an old gold count is said, not shown as current (UI review L5)
        cap.observed_at && Date.now() - cap.observed_at > STALE_PANEL_MS ? [" ", h("span", { class: "pill warn", "data-capital-stale": "1", title: "Your gold was last counted this long ago: log in with the addon so the capital limits use today's gold." }, "old count")] : null),
    expired ? staleState(`Stale: the scan behind ${expired} of these is past its limit. Rescan before acting.`) : null,
    acts.length ? table([
      { key: "name", label: "Action", sortVal: (r) => r.score_rank, render: (r) => h("div", { class: "act-cell" },
        h("span", { class: "act-line" },
          r.score_rank != null ? h("b", { class: "act-rank" }, `#${r.score_rank}`) : null, h("a", { class: "pill", href: "#/" + r.page }, r.label || r.kind),
          r.kind === "craft" ? h("a", { class: "act-name", href: oppPageHref(r) }, r.name || "recipe " + r.item_key) : h("a", { class: "act-name", href: "#/item/" + r.item_key }, r.name || "item " + r.item_key),
          isExpired(r) ? tipped(h("span", { class: "pill warn", "data-expired": "1" }, "data expired"), "The scan behind this row is past its limit: the prices may have moved. Rescan this house in game before acting; its place in the list is from the old prices.") : null,
          whyDot(r), h("span", { class: "act-plan" }, (r.opp && r.opp.action) || r.plan || "")),
        narrowFigures(r)) },
      trustCol({ row: trustOfAct, cls: "narrow-hide", label: "Conf." }),
      { key: "profit", label: h("span", {}, "Expected", estTag("est.")), num: true, cls: "narrow-hide", tip: "Expected profit after the AH cut, sell-through and deposits: an estimate, not a guaranteed sale", render: (r) => pnl(r.profit) },
      { key: "p10", label: "Worst likely*", num: true, cls: "narrow-hide", tip: "If the sale price comes in at the low end of its usual swings (an estimate, not a floor)", render: (r) => pnl(r.p10) },
      { key: "days", label: "Days", num: true, cls: "narrow-hide", render: daysCell },
      { key: "score", label: "Score (risk-adj.)*", num: true, cls: "narrow-hide", tip: `Ranking score in ${unit || "its unit"}: expected profit less a risk haircut, per day (or per gold tied up, or per hour), scaled by data quality. It ranks trades; it is not income, a target or a promise`, sortVal: (r) => (r.score_parts || {}).raw ?? r.score, render: (r) => scoreFigure(r.score, unit, { bare: true }) },
      { key: "cart", label: "", render: (r) => isExpired(r) ? h("a", { class: "btn", href: "#/" + r.page, "data-rescan": "1", title: "Rescan first: the data behind this row has expired" }, "Rescan first")
        : r.cart ? Cart.button(oppCartLine(r)) : h("a", { class: "btn", href: oppPageHref(r), title: `Open ${r.name || "this row"} on its page (selected there)` }, "Open") }],
      acts, { id: "best-actions", trust: { row: trustOfAct }, sort: null, stickyLast: true, arrows: true, wrapClass: "act-table",
        rowClass: (r) => (isExpired(r) ? "expired" : ""), detail: (r) => bestActionDetail(r, unit), caption: "Best actions now, best score first. Arrow keys move between rows, Enter opens one, Escape closes it." })
      : h("div", { class: "state empty-state", "data-empty-reason": "1" }, h("div", { class: "state-title" }, "No action is recommended right now"),
        // the list is called "Not recommended" on screen, not the payload's "ineligible" (UI review L4)
        h("div", {}, d.empty_reason ? d.empty_reason.replace(/\(see ineligible\)/, inel.length ? "(see Not recommended below)" : "").replace(/\s+$/, "").replace(/^./, (x) => x.toUpperCase()) + "." : "No reason given."),
        inel.length ? h("ul", { class: "blockers", "aria-label": "What blocks most rows" }, blockers()) : null,
        (unrankedWhy || []).filter((w) => w.n).map((w) => h("div", { "data-unranked-why": "1" }, `${w.n} row(s): ${w.reason}`)),
        unranked.length && !(unrankedWhy || []).length ? h("div", {}, `${unranked.length} row(s) could not be ranked under this objective.`) : null,
        h("a", { href: "#/desk", "data-full-list": "1", onclick: (e) => { const b = document.getElementById("opp-board"); if (b) { e.preventDefault(); b.scrollIntoView({ block: "start", behavior: reducedMotion() ? "auto" : "smooth" }); } } },
          "See every opportunity on the full board")),
    acts.length ? xsCreditsOf(d) : null,
    acts.length ? h("p", { class: "sub m-0 mt-6" }, `${acts.length} of ${d.eligible ?? acts.length} eligible shown. Click a row (or Enter) for its score parts and stop conditions.`
      + (unranked.length ? ` ${unranked.length} more could not be ranked under this objective.` : "")) : null,
    inel.length ? h("details", { "data-list": "ineligible" }, h("summary", {}, `Not recommended (${inel.length}): rows that fail a check, and why`),
      h("p", { class: "sub" }, "Each of these would show a profit on its strategy page but fails a check; the reasons are the checks' own."), leftOut(inel, "best-ineligible", "Trades not recommended, with the reasons")) : null,
    needs.length ? h("details", { "data-list": "needs_recipe" }, h("summary", {}, `Needs a recipe (${needs.length})`),
      table([{ key: "name", label: "Craft", render: (r) => r.name || r.id },
        { key: "profit", label: "Expected profit*", num: true, render: (r) => money(r.profit) },
        { key: "score_if_learned", label: "Score if learned*", num: true, render: (r) => r.score_if_learned == null ? h("span", { class: "muted" }, "n/a") : scoreFigure(r.score_if_learned, unit, { bare: true }) },
        { key: "cost", label: "Spend", num: true, render: (r) => money(r.cost) }], needs, { id: "best-needs", caption: "Crafts whose recipe none of your characters knows", limit: 100 })) : null,
    Object.keys(d.errors || {}).length ? h("div", { class: "flag sev-warn ws-normal" }, "Left out (an error): " + Object.entries(d.errors).map(([k, e]) => `${k}: ${e}`).join("; ")) : null,
    timeModelNote(d.time_model),
    (d.notes || []).length ? h("details", { "data-list": "notes" }, h("summary", {}, "How Best actions ranks and checks"), noteLines(d.notes)) : null];
}
// How "your time" is measured for the per-hour objective (timing.py summary): each action's seconds, how many
// records back it and the basis, or why it is unknown. Shown folded; the figures are the payload's own.
function timeModelNote(tm) {
  if (!tm || !tm.actions) return null;
  const rows = Object.entries(tm.actions).map(([k, m]) => ({ action: k.replace(/_/g, " "), ...m }));
  return h("details", { "data-list": "time_model" }, h("summary", {}, "How your time per action is measured"),
    rows.length ? table([{ key: "action", label: "Action" },
      { key: "seconds", label: "Seconds each", num: true, render: (m) => m.seconds == null ? noData(m.reason || "No records", "unknown") : h("span", {}, String(Math.round(m.seconds * 10) / 10), m.estimate ? estTag() : null) },
      { key: "n", label: "Records", num: true }, { key: "basis", label: "Basis", render: (m) => h("span", { class: "ws-normal" }, m.basis || "") }], rows, { id: "best-time-model", label: "Time per action", sort: null }) : null,
    noteLines(tm.notes));
}
function bestActionsPanel(opts = {}) {
  const body = h("div", {}, loading("Ranking the best actions…"));
  const sel = (opts, label) => h("select", { "aria-label": label }, opts.map(([v, t]) => h("option", { value: v }, t)));
  const risk = sel(OPP_RISK, "Risk"), objective = sel(OPP_OBJECTIVE, "Objective");
  risk.value = "balanced"; objective.value = "gold_per_day";
  const gold = h("input", { type: "text", class: "w-90", placeholder: "e.g. 500g", value: store.get("opp.capital", ""), "aria-label": "Your gold" });
  const goldField = field("My gold", gold, "Only used when the app has no gold snapshot from the addon: the capital checks run against this amount. Kept in this browser.");
  // The three gates of the opportunity layer (opp.min_conf, opp.max_days, opp.max_trade_share), saved in your
  // settings. The box shows the value in force; "default" = the risk setting's own limit. Empty box = default.
  const gates = OPP_GATES.map((g) => {
    const input = h("input", { type: "number", class: "w-70", min: g.min, max: g.max, step: g.step, "aria-label": g.label + (g.unit ? ` (${g.unit})` : ""),
      "aria-describedby": "opp-gate-" + g.pref });
    const src = h("span", { class: "sub m-0", "data-gate-basis": g.pref });
    return { ...g, input, src };
  });
  const gateNote = h("ul", { class: "gate-notes", "aria-label": "What the limits do" },
    gates.map((g) => h("li", { id: "opp-gate-" + g.pref }, h("b", {}, g.label), ": ", g.explain, " ", g.src)));
  const showGates = (p) => {
    for (const g of gates) {
      const v = p[g.pref];
      if (document.activeElement !== g.input) g.input.value = v == null ? "" : String(g.toBox(v));
      const b = ((p.basis || {})[g.pref]) || "";
      g.src.textContent = v == null ? "(not known)" : b === "default" ? `Now ${g.text(v)}: the default for this risk setting.`
        : b.startsWith("setting") ? `Now ${g.text(v)}: your setting (empty the box to go back to the default).` : `Now ${g.text(v)}.`;
      g.input.placeholder = b === "default" && v != null ? String(g.toBox(v)) : "default";
      g.input.dataset.saved = g.input.value;
    }
  };
  let seq = 0, lastData = null;
  async function load() {
    const my = ++seq;
    body.replaceChildren(loading("Ranking the best actions…"));
    try {
      const entered = gold.value.trim() && !moneyUnreadable(gold.value) ? parseMoney(gold.value) : null;
      const d = await api("/api/opportunities/best?" + mq("&n=5" + (entered != null ? "&capital=" + entered : "")));
      if (my !== seq) return;
      const p = d.prefs || {};
      if (p.risk) risk.value = p.risk;
      if (p.objective) objective.value = p.objective;
      showGates(p);
      if (opts.onPrefs) opts.onPrefs(p);
      goldField.classList.toggle("is-hidden", !((d.capital || {}).copper == null || entered != null));
      let why = Array.isArray(d.unranked_reasons) ? d.unranked_reasons : null;   // the server's own reasons (0.21.x)
      if (!why && !(d.actions || []).length && (d.unranked || []).length) {
        // the reason each row can't be ranked is on the board's rows (score_parts.unranked)
        try {
          const b = await api("/api/opportunities?" + mq("&rank=score&objective=" + encodeURIComponent(p.objective || objective.value)));
          const ids = new Set(d.unranked), by = new Map();
          for (const r of b.rows || []) { const t = ids.has(r.id) && r.score_parts && r.score_parts.unranked; if (t) by.set(t, (by.get(t) || 0) + 1); }
          why = [...by].map(([reason, n]) => ({ reason, n }));
        } catch { /* the payload's own empty_reason stays */ }
        if (my !== seq) return;
      }
      body.replaceChildren(...bestActionsView(d, why));
      if (opts.onLoaded) opts.onLoaded(d);
      if (opts.onData) opts.onData(d, null);
    } catch (e) { if (my === seq) { body.replaceChildren(...retryBox(e, load)); if (opts.onData) opts.onData(null, e.message); } }
  }
  const savePref = (el, key, what) => el.addEventListener("change", () => {
    const prev = el.dataset.saved || null;
    saveControl(() => post("/api/settings", { [key]: el.value }), { what, ok: () => { el.dataset.saved = el.value; toast("Saved."); load(); },
      set: (v) => { if (v) el.value = v; }, prev, reload: async () => (await api("/api/settings"))[key] });
  });
  savePref(risk, "opp.risk", "risk preference"); savePref(objective, "opp.objective", "objective");
  for (const g of gates) g.input.addEventListener("change", () => {
    const raw = g.input.value.trim(), prev = g.input.dataset.saved || "";
    let v = null;
    if (raw !== "") {
      const n = Number(raw);
      if (!Number.isFinite(n) || n < g.min || n > g.max) { toast(`${g.label}: enter a number from ${g.min} to ${g.max}${g.unit ? " " + g.unit : ""}, or leave it empty for the default.`); g.input.value = prev; return; }
      v = g.fromBox(n);
    }
    saveControl(() => post("/api/settings", { ["opp." + g.pref]: v }), { what: g.label.toLowerCase(), ok: () => { toast(v === null ? "Back to the default." : "Saved."); load(); },
      set: () => { g.input.value = prev; }, prev });
  });
  gold.addEventListener("change", () => {
    const v = gold.value.trim();
    if (moneyUnreadable(v)) { toast("Couldn't read " + v + ": enter an amount like 500g"); gold.value = store.get("opp.capital", ""); return; }
    store.set("opp.capital", v); load();
  });
  if (state.market) load(); else body.replaceChildren(noMarket());
  // the limits in force, in one line; the controls and what each does open below it (a disclosure, keyboard native)
  const summaryText = h("span", { class: "limits-sum", "data-limits-summary": "1" });
  const paintSummary = (p) => {
    const g = (k) => { const x = OPP_GATES.find((y) => y.pref === k); return p[k] == null || !x ? "?" : x.text(p[k]); };
    summaryText.textContent = `${(OPP_RISK.find(([v]) => v === p.risk) || [0, "Balanced"])[1]} · ${(OPP_OBJECTIVE.find(([v]) => v === p.objective) || [0, "Gold per day"])[1].toLowerCase()} · min. conf. ${g("min_conf")} · ≤ ${g("max_days")} · ≤ ${g("max_trade_share")} a trade`;
  };
  paintSummary({ risk: risk.value, objective: objective.value });
  opts.onPrefs = paintSummary;
  const limits = h("details", { class: "limits", "data-limits": "1" }, h("summary", {}, h("span", { class: "limits-label" }, "Your limits"), summaryText),
    h("div", { class: "limits-body" }, filterBar(field("Risk", risk, "How much of the gap between the expected and the worst likely profit is taken off. Saved in your settings."),
      field("Rank by", objective, "What the score is measured in. Saved in your settings."),
      ...gates.map((g) => field(g.short, h("span", { class: "row ai-c gap-4 nowrap" }, g.input, g.unit ? h("span", { class: "sub m-0" }, g.unit) : null), g.explain + " Saved in your settings.")),
      goldField), gateNote));
  // Start session: the eligible actions into the cart, best first (the addon's Home "Guided session" rules,
  // sessionPlan); nothing is bought here: the cart is a list the addon works through one press at a time
  const sessionOut = h("div", { class: "session-out", role: "status", "aria-live": "polite" });
  const startBtn = h("button", { type: "button", "data-start-session": "1", disabled: true,
    title: "Puts the eligible actions below into your cart, best first. Nothing is bought: at the Auction House the addon searches and buys each line one press at a time." }, "Start session");
  startBtn.addEventListener("click", () => {
    if (!lastData) return;
    const plan = sessionPlan(lastData.actions || [], (e) => !!Cart.find(e));
    const n = plan.add.length ? cartAddMany(plan.add.map((x) => x.line)) : 0;
    sessionOut.replaceChildren(sessionReport(plan, n));
    toast(n ? `${addedOf(n, plan.add.length, "trade")} to the cart. Nothing is bought until you press Buy in game.` : "Nothing new to add: see why under Best actions.");
  });
  // primary (gold) only when there is something to start: a disabled button is a plain one
  opts.onLoaded = (d) => { lastData = d; const on = !!(d && (d.actions || []).length); startBtn.disabled = !on; startBtn.classList.toggle("primary", on); sessionOut.replaceChildren(); };
  return panel(["Best actions now", estTag("estimates"), info("Unlike the board below (every row by gold per day, no limits), this applies your limits. The trades you can do now that score best after your risk setting: expected profit, less a haircut for the worst likely outcome, per day (or per gold tied up, or per hour), scaled by how good the data is. Each row gives the reason for its place and when to walk away (the dot, or open the row). Estimates for ranking: never a target or a guaranteed profit.")],
    { class: "best-actions", tools: [opts.freshness || null, startBtn].filter(Boolean) }, limits, sessionOut, body);
}

// The "Start session" plan (the addon's Home "Guided session", Selling.lua ns.guidePlan / ns.guideStart): in the
// list's order (best score first), each action with a cart line (a buy limit and a quantity: not crafts or shuffles,
// whose cart is the recipe's reagents) goes into the cart; an item already in the cart keeps its line as it is. On
// top of the addon's rules the web also skips what its own list marks: data expired or stale (rescan first) and an
// action your gold no longer covers after the ones above. -> { add: [{ row, line }], skip: [{ row, why }] }
const SESSION_STEPS = 8;              // the addon's GUIDE_STEPS
function sessionPlan(actions, inCart) {
  const add = [], skip = [];
  for (const r of actions || []) {
    const c = r.cart;
    const why = add.length >= SESSION_STEPS ? `the session holds ${SESSION_STEPS} trades at most`
      : r.stops && r.stops.expires && r.stops.expires.expired || r.stale ? "data expired: rescan the house first"
      : !c ? `${(r.label || r.kind || "this trade").toLowerCase()}: its cart is the recipe's reagents (open its page)`
      : !(+c.q >= 1) || !(+c.max > 0) ? "no quantity or price limit to buy under"
      : r.funding && r.funding.fits === false ? "not enough gold left after the actions above" : null;
    if (why) { skip.push({ row: r, why }); continue; }
    const line = oppCartLine(r);
    if (inCart && inCart(line)) { skip.push({ row: r, why: "already in your cart (its line is kept as it is)" }); continue; }
    add.push({ row: r, line });
  }
  return { add, skip };
}
function sessionReport(plan, took) {
  const nm = (r) => r.name || r.item_key || r.id;
  return h("div", { class: "session-report", "data-session-report": "1" },
    h("div", {}, h("b", {}, took ? `Added ${took} trade${took === 1 ? "" : "s"} to the cart` : "Nothing added"),
      took ? [": ", plan.add.slice(0, took).map((x) => nm(x.row)).join(", "), ". "] : ". ",
      "Nothing is bought here: in game, press Search next and Buy for each line (one press each). ", h("a", { href: "#/cart" }, "Open the cart")),
    plan.skip.length ? h("ul", { class: "reason-list", "aria-label": "Skipped" }, plan.skip.map((x) => h("li", { "data-skip": "1" }, `Skipped ${nm(x.row)}: ${x.why}`))) : null,
    h("button", { type: "button", class: "link-btn", onclick: (e) => { const r = e.currentTarget.closest(".session-out"); if (r) r.replaceChildren(); } }, "Dismiss"));
}

route("vendorflips", "Vendor Flips", async () => {
  if (!state.market) return noMarket();
  const d = await api("/api/vendor-flips?" + mq());
  return h("div", { class: "grid" },
    card(["Buy on the AH, sell to a vendor", info("Listings in your latest full scan priced below what a vendor pays. Buy them before someone else does.")],
      d.scan_stale ? h("div", { class: "flag sev-warn" }, "Stale: ", d.ah_to_vendor_note || `your latest full scan is ${age(d.scan_at)}: scan again`)
        : h("p", { class: "note" }, d.scan_at ? ["From your full scan ", age(d.scan_at), "."] : "Needs a full scan of this house."),
      table([
        { key: "name", label: "Item", render: (r) => h("a", { href: "#/item/" + r.item_id }, qname(r.name, r.quality, String(r.item_id))) },
        { key: "units", label: "Units", num: true },
        { key: "cheapest", label: "Cheapest", num: true, render: (r) => money(r.cheapest) },
        { key: "max_unit", label: "Buy up to", num: true, render: (r) => money(r.max_unit) },
        { key: "vendor_sell", label: "Vendor pays", num: true, render: (r) => money(r.vendor_sell) },
        { key: "cost", label: "Cost", num: true, render: (r) => money(r.cost) },
        { key: "profit", label: "Profit", num: true, render: (r) => money(r.profit) },
        { key: "roi", label: "ROI", num: true, render: (r) => r.roi === null ? "n/a" : pct(r.roi) },
        { key: "cart", label: "", render: (r) => Cart.button({ group: "vendor", id: r.item_id, name: r.name, q: r.units, max: Math.ceil(r.max_unit), from: houseOf(state.market), to: "vendor", sell: r.vendor_sell }) }],
        d.ah_to_vendor, { id: "tovendor", trust: true, sort: { key: "profit", asc: false },
          // a stale scan isn't searched at all (TAB-APPB-017): don't say "nothing listed"
          empty: d.scan_stale ? "Not checked: " + (d.ah_to_vendor_note || "your latest full scan is too old") + "." : !d.scan_at ? "Needs a full scan of this house." : "Nothing listed below vendor price in the latest scan." }),
      (d.ah_to_vendor_doubtful || []).length ? h("div", {},
        h("h4", {}, "Vendor price in doubt (not offered as trades)"),
        h("p", { class: "note" }, "These look like AH → vendor flips only if the vendor price below is right. Each says why it's in doubt. Check the price at a vendor in game, then save: once your client confirms it, the row moves back up (or drops out if the vendor pays less)."),
        table([
          { key: "name", label: "Item", render: (r) => h("a", { href: "#/item/" + r.item_id }, qname(r.name, r.quality, String(r.item_id))) },
          { key: "units", label: "Units", num: true },
          { key: "cheapest", label: "Cheapest", num: true, render: (r) => money(r.cheapest) },
          { key: "vendor_sell", label: "Vendor price on file", num: true, render: (r) => h("span", { title: r.vendor_basis === "client" ? "from your WoW client" : "from the game files" }, money(r.vendor_sell)) },
          { key: "vendor_checked_at", label: "Client confirmed", render: (r) => r.vendor_checked_at ? age(r.vendor_checked_at) : "never" },
          { key: "vendor_doubt", label: "Why in doubt", render: (r) => h("span", { class: "sub warn ws-normal" }, r.vendor_doubt) }],
          d.ah_to_vendor_doubtful, { id: "tovendor-doubt", sort: { key: "units", asc: false } })) : null),
    card(["Buy from a vendor, sell on the AH", info(`Unlimited-stock vendor items that actually sell on the AH for more than they cost after the ${pct(d.cut_rate)} cut. Sell price = what the item left the AH at over the last 7 days (auctions bought, or cancelled, between hourly snapshots), never above today's asking price. Vendor prices come from the addon (open merchants) or Everloot.`)],
      table([
        { key: "name", label: "Item", render: (r) => h("span", {}, h("a", { href: "#/item/" + r.item_id }, r.name || "item " + r.item_id), r.warn ? whyChip("check", r.warn, "warn") : null) },
        { key: "vendor_price", label: "Vendor price", num: true, render: (r) => money(r.vendor_price) },
        { key: "ah_value", label: "Sells for", num: true, render: (r) => h("span", { title: `${r.basis}; asking now ${moneyText(r.ask)}` }, money(r.ah_value)) },
        { key: "profit_per_unit", label: "Profit each", num: true, render: (r) => money(r.profit_per_unit) },
        { key: "sold_per_day", label: "Sells/day", num: true, tip: "Estimated units sold per day (the item's page shows the range and how sure it is)", render: (r) => rateCell(r.sold_per_day, r) },
        { key: "profit_per_day", label: "Profit/day*", num: true, render: (r) => money(r.profit_per_day) },
        { key: "suggest_units", label: "Stock", num: true, render: (r) => h("span", { title: "about 3 days of sales at 25% of the pace" }, String(r.suggest_units)) },
        { key: "supply_days", label: "Stock listed", num: true, render: (r) => r.supply_days == null ? "" : h("span", { title: `${r.units_listed ?? 0} listed ÷ ${xsRateText(r.sold_per_day, r)}` }, r.supply_days + " d") },
        { key: "cheapest_age_h", label: "Cheapest up for", num: true, render: (r) => r.cheapest_age_h == null ? "" : h("span", { class: r.cheapest_age_h >= 24 ? "warn" : "" }, Math.round(r.cheapest_age_h) + " h") },
        { key: "cart", label: "", render: (r) => Cart.button({ group: "vendor_ah", id: r.item_id, name: r.name, q: r.suggest_units || 1, max: r.vendor_price, from: "vendor", to: houseOf(state.market), sell: r.ah_value }) }],
        d.vendor_to_ah, { id: "fromvendor", trust: true, sort: { key: "profit_per_day", asc: false }, empty: "No vendor item currently sells on the AH for more than it costs." }),
      xsCreditsOf(d),
      (d.vendor_to_ah_skipped || []).length ? h("div", { class: "sub" }, "Skipped: " + d.vendor_to_ah_skipped.map((r) => `${r.reason} (${r.count})`).join(" · ")) : null,
      h("p", { class: "note" }, "Sells/day: estimated units sold per day (bought out of stacks, or gone before they could expire, weighted for cancels). Profit/day assumes you get your share of sales (measured from your own auctions where known; otherwise assumed from the number of competing listings, 25% at most) of those sales.")),
    h("p", { class: "note" }, d.notes.join(" · ")));
});

// Settings: the one-off rebuild of the raw listings table (~25% less disk). It locks the database for
// minutes on a big one, so it only runs when started here.
// Settings → Database health (D6; GET/POST /api/db/health, docs/API.md): size, empty space, the WAL, statistics,
// integrity, the slowest statement shapes, the plan check and the scan archive, with the three upkeep actions.
// "Details" asks ?full=1 (table and index sizes, every checked plan): it reads every page, so only on request.
function dbHealthCard() {
  const body = h("div", {}, loading("Checking the database…"));
  const mb = (n) => n == null ? "?" : n >= 1000 ? (n / 1000).toFixed(1) + " GB" : (Math.round(n * 10) / 10) + " MB";
  const when = (ms) => ms ? age(ms) : "never";
  let full = false, busy = "", last = null, msg = "";
  const act = async (what, label) => {
    busy = what; msg = ""; paint(last);
    try {
      const r = await post("/api/db/health", { do: what });
      const res = r.result || {};
      msg = what === "integrity" ? (res.started === false ? "An integrity check is already running." : "Integrity check started in the background; its result appears here when it finishes.")
        : what === "checkpoint" ? (res.busy ? "Checkpoint ran, but a reader was busy: part of the WAL is still there. Try again in a moment." : `Checkpoint done: WAL ${mb(res.before_mb)} → ${mb(res.after_mb)}.`)
        : `${label} done.`;
      last = r.health || last; busy = "";
      if (full) { try { last = await apiFetch("/api/db/health?full=1"); } catch { /* the short report stays */ } }
      paint(last);
      if (last && last.integrity_running) poll();
    } catch (e) { busy = ""; msg = `${label} failed: ${e.message}`; paint(last); }
  };
  const load = async () => {
    try { last = await apiFetch("/api/db/health" + (full ? "?full=1" : "")); paint(last); if (last.integrity_running) poll(); }
    catch (e) { body.replaceChildren(errorBox(e), h("button", { type: "button", class: "mt-8", onclick: load }, "Try again")); }
  };
  function poll() { pollWhile(body, () => apiFetch("/api/db/health" + (full ? "?full=1" : "")), (d) => { last = d; paint(d); }, (d) => d.integrity_running, 5000); }
  function paint(d) {
    if (!d) return;
    const integ = d.integrity, att = d.integrity_attempt;
    const integText = d.integrity_running ? h("span", { class: "pill warn" }, "checking…")
      : integ ? h("span", { class: "pill st " + (integ.ok ? "ok" : "bad"), title: (integ.problems || []).join("\n") }, integ.ok ? "ok" : `${(integ.problems || []).length} problem(s)`)
        : h("span", { class: "pill st bad", title: "No full integrity check has finished yet" }, "never checked");
    const btn = (what, label, tip) => h("button", { type: "button", disabled: !!busy || (what === "integrity" && d.integrity_running), title: tip, "data-do": what, onclick: () => act(what, label) }, busy === what ? label + "…" : label);
    const arch = d.archive;
    body.replaceChildren(
      (d.advice || []).length ? h("ul", { class: "health-advice", "aria-label": "Advice" }, d.advice.map((a) => h("li", { "data-advice": a.id }, a.text)))
        : h("div", { class: "health-ok" }, "Nothing needs doing: no advice for this database right now."),
      statStrip([
        ["Size", mb(d.size_mb), "The database file"],
        ["Empty space", `${mb(d.free_mb)} (${d.free_pct ?? 0}%)`, "Pages left empty by pruning; Compact returns them to the disk"],
        ["WAL", `${mb(d.wal_mb)} / ${mb(d.wal_limit_mb)}`, "The write-ahead log now, and what SQLite cuts it back to after a checkpoint"],
        ["Statistics", when(d.analyzed_at), "When the query statistics (ANALYZE) were last refreshed"],
        ["Integrity", [integText, integ ? h("span", { class: "sub ml-6" }, when(integ.at)) : null], "The last finished full integrity check"],
        ["Plan check", d.plans ? ((d.plans.findings || []).length ? h("span", { class: "warn" }, `${d.plans.findings.length} of ${d.plans.checked} scan a table`) : `${d.plans.checked} ok`) : null, "Busy read queries checked for using an index"],
        ["SQLite", `${d.sqlite || "?"} · ${d.journal_mode || "?"}`, `page size ${d.page_size}, auto-vacuum ${d.auto_vacuum}`]]),
      att && att.ok === null ? h("div", { class: "sub" }, `The last integrity check stopped early ${when(att.at)}` + (att.stopped ? ` (${att.stopped})` : "") + ` after ${att.seconds}s.`) : null,
      integ && !integ.ok && (integ.problems || []).length ? h("div", { class: "flag sev-danger ws-normal" }, "Integrity problems: " + integ.problems.slice(0, 5).join("; ")) : null,
      h("div", { class: "row gap-8 wrap mt-10" },
        btn("checkpoint", "Checkpoint", "Fold the write-ahead log into the database file (waits up to 2 s for readers)"),
        btn("analyze", "Refresh statistics", "Sampled ANALYZE: a few seconds; helps the database pick the right index"),
        btn("integrity", "Check integrity", "Full integrity check in the background (interrupted after 10 minutes)"),
        h("button", { type: "button", "aria-pressed": full ? "true" : "false", disabled: !!busy, title: "Table and index sizes and every checked plan: reads the whole file (seconds on a big database)",
          onclick: () => { full = !full; body.replaceChildren(loading(full ? "Reading every page…" : "Checking the database…")); load(); } }, full ? "Hide details" : "Details"),
        h("span", { class: "sub m-0", role: "status" }, msg, msg ? "" : `Checked ${when(d.at)}.`)),
      d.upkeep ? h("div", { class: "sub" }, `Automatic upkeep ${when(d.upkeep.at)}` + (d.upkeep.checkpoint ? `: checkpoint ${d.upkeep.checkpoint.mode}${d.upkeep.checkpoint.busy ? " (a reader was busy)" : ""}, WAL ${mb(d.upkeep.checkpoint.before_mb)} → ${mb(d.upkeep.checkpoint.after_mb)}` : "") + ".") : null,
      h("h4", {}, `Slowest queries (over ${Math.round(d.slow_ms)} ms)`),
      (d.slow || []).length ? table([
        { key: "sql", label: "Statement", render: (r) => h("span", { class: "sql", title: r.sql }, shortText(r.sql, 160)) },
        { key: "count", label: "Times", num: true },
        { key: "total_ms", label: "Total", num: true, render: (r) => Math.round(r.total_ms).toLocaleString() + " ms" },
        { key: "avg_ms", label: "Average", num: true, render: (r) => Math.round(r.avg_ms).toLocaleString() + " ms" },
        { key: "max_ms", label: "Slowest", num: true, render: (r) => Math.round(r.max_ms).toLocaleString() + " ms" },
        { key: "last_at", label: "Last", render: (r) => when(r.last_at) },
        { key: "where", label: "Where", sortVal: (r) => Object.keys(r.where || {}).length, render: (r) => h("span", { class: "sub ws-normal", title: Object.entries(r.where || {}).map(([k, n]) => `${k}: ${n}`).join("\n") },
          Object.entries(r.where || {}).sort((a, b) => b[1] - a[1]).slice(0, 2).map(([k, n]) => `${k} ×${n}`).join(", ")) }],
        d.slow, { id: "db-slow", sort: { key: "total_ms", asc: false } })
        : h("div", { class: "sub" }, "No statement has been slower than that."),
      (d.plans && (d.plans.findings || []).length) ? [h("h4", {}, "Queries that read a whole table"),
        table([{ key: "name", label: "Query" }, { key: "source", label: "In" }, { key: "full_scans", label: "Scans", render: (r) => (r.full_scans || []).join(", ") },
          { key: "plan", label: "Plan", render: (r) => h("span", { class: "sql" }, (r.plan || []).join(" · ")) }], d.plans.findings, { id: "db-plans" })] : null,
      arch ? [h("h4", {}, "Scan archive"), h("div", { class: "sub" }, arch.files ? `${arch.files} file(s), ${mb((arch.bytes || 0) / 1048576)}: ${(arch.rows || 0).toLocaleString()} raw listings in ${arch.batches} batch(es), up to ${arch.last_archived_day || "?"}` : "Nothing archived yet.",
        (arch.sources || []).length ? ` Sources: ${arch.sources.join(", ")}.` : ""), h("div", { class: "sub pii" }, arch.path || "")] : null,
      (d.strict_tables || []).length ? h("div", { class: "sub" }, `Type-checked (STRICT) tables: ${d.strict_tables.join(", ")}.`) : null,
      full && d.tables ? h("div", { class: "grid g2 mt-10" },
        h("div", {}, h("h4", { class: "m-0 mb-8" }, "Biggest tables"), table([{ key: "name", label: "Table" }, { key: "mb", label: "Size", num: true, render: (r) => mb(r.mb) }], d.tables, { id: "db-tables", sort: { key: "mb", asc: false }, empty: "No table sizes (dbstat is not available in this SQLite)." })),
        h("div", {}, h("h4", { class: "m-0 mb-8" }, "Biggest indexes"), table([{ key: "name", label: "Index" }, { key: "table", label: "On" }, { key: "mb", label: "Size", num: true, render: (r) => mb(r.mb) }], d.indexes || [], { id: "db-indexes", sort: { key: "mb", asc: false }, empty: "No index sizes." }))) : null,
      full && d.plans && d.plans.all ? h("details", {}, h("summary", {}, `All ${d.plans.all.length} checked query plans`),
        table([{ key: "name", label: "Query" }, { key: "source", label: "In" }, { key: "plan", label: "Plan", render: (r) => h("span", { class: "sql" }, (r.plan || []).join(" · ")) }], d.plans.all, { id: "db-plans-all" })) : null);
  }
  load();
  return card(["Database health", info("How the database file is doing, and three upkeep actions. Compact (the card above) is the one that returns empty space to the disk.")], body);
}
// Settings: the shared data pipeline's health (GET /api/pipeline/health). "unknown" is drawn as unknown
// (neutral, with what is not known), never as healthy.
const PIPE_STATUS = { healthy: ["pill st ok", "healthy"], degraded: ["pill st warn", "degraded"], failing: ["pill st bad", "failing"],
  unknown: ["pill st", "unknown"], off: ["pill", "off"] };
const pipeStrip = (pairs) => { const el = statStrip(pairs); el.classList.add("wide"); return el; };
function pipelineHealthView(d) {
  const [cls, word] = PIPE_STATUS[d.status] || PIPE_STATUS.unknown;
  const hrs = (ms) => ms == null ? null : (Math.round(ms / 360000) / 10) + " h";
  const when = (ms) => ms ? h("span", { title: new Date(ms).toLocaleString() }, age(ms)) : null;
  const sync = d.sync || {}, fetch1 = d.fetch || {}, fr = d.freshness || {}, cov = d.coverage_24h, integ = d.integrity || {}, imp = d.import || {}, rec = d.recovery || {}, man = d.manifest || {}, par = d.parity || {}, miss = d.missing || {}, hist = d.history || {};
  const reasons = d.reasons || [];
  const banner = d.status === "healthy" ? h("div", { class: "health-ok" }, "The shared data pipeline is healthy: nothing needs doing.")
    : d.status === "off" ? h("div", { class: "health-unknown" }, reasons.length ? reasons.join("; ") : "Shared data is switched off.")
      : h("ul", { class: "health-advice" + (d.status === "failing" ? " bad" : d.status === "unknown" ? " unknown" : ""), "aria-label": "Reasons" },
        (reasons.length ? reasons : ["No reason given."]).map((r) => h("li", {}, String(r).replace(/^./, (x) => x.toUpperCase()))));
  const failRows = [...(integ.open || []).map((x) => ({ ...x, _what: "integrity check failed" })), ...(integ.open_transport || []).map((x) => ({ ...x, _what: "download failed" }))];
  const houseRows = (d.houses || []).flatMap((hs) => Object.entries(hs.scopes || {}).map(([scope, s]) => ({ ...s, scope, house: hs.name || "house " + hs.house_id, house_id: hs.house_id, used: hs.imported_by_this_app })));
  const COV = { hourly: ["pill st ok", "hourly"], gaps: ["pill st warn", "gaps"], broken: ["pill st bad", "broken"], none: ["pill st bad", "none"] };
  return [
    h("div", { class: "row gap-8 wrap ai-c mb-8" }, h("span", { class: cls, "data-pipeline": d.status || "unknown", title: "Status of the shared data pipeline" }, word),
      h("span", { class: "sub m-0" }, d.repo ? `Data repo ${d.repo}` : "No data repo set", d.enabled === false ? " · shared data off" : "", d.checked_at ? [" · status worked out ", age(d.checked_at)] : null)),
    banner,
    (d.unknown || []).length ? h("p", { class: "sub", "data-unknown": "1" }, "Not known: " + d.unknown.map((u) => String(u).replace(/[._]/g, " ")).join(", ") + ". These are not counted as fine.") : null,
    pipeStrip([
      ["Last good fetch", fetch1.last_success_at ? when(fetch1.last_success_at) : null, fetch1.source ? "From the " + fetch1.source : "When the data repo last got data from Blizzard: not known yet"],
      ["Last check", sync.at ? [when(sync.at), " ", h("span", { class: "pill" + (sync.state === "error" ? " bad" : sync.state === "ok" ? " ok" : "") }, sync.state || "unknown")] : (sync.state === "never" ? noData("This app has not checked the data repo yet", "never") : null), sync.error || "When this app last looked at the data repo"],
      ["Newest snapshot", fr.newest_snapshot_at ? [when(fr.newest_snapshot_at), ...(fr.state && fr.state !== "unknown" ? [" ", h("span", { class: "pill" + (fr.state === "fresh" ? " ok" : fr.state === "dead" ? " bad" : " warn") }, fr.state)] : [])] : null, "The newest snapshot the data repo lists"],
      ["Coverage 24 h", cov ? `${cov.scopes_hourly} of ${cov.scopes_hourly + cov.scopes_with_gaps + cov.scopes_broken + cov.scopes_without} hourly` : null, cov ? "House scopes this app imports with a snapshot every hour of the last 24" : "Not known until a manifest has been read"],
      ["Largest gap 24 h", cov ? hrs(cov.largest_gap_ms) : null, "The longest stretch without a snapshot; demand can't be measured across more than 12 h"],
      ["Import", imp.state && imp.state !== "unknown" ? [imp.state, ...(imp.at ? [" · ", when(imp.at)] : [])] : null, "The last import of shared data into this database"],
      // a count of open failures means something only once the manifest was read and valid; before that it is
      // unknown, not "0 open" (review M8)
      ["Integrity", man.validation === "valid" ? `${(integ.open || []).length} open` : null, man.validation === "valid" ? `Files that failed their checksum or format check: ${integ.recovered ?? 0} recovered, ${integ.expired ?? 0} lost`
        : "Not known: the data repo's manifest has not been read and checked yet, so no file could be checked against it"],
      ["Manifest", man.validation && man.validation !== "unknown" ? String(man.validation).replace(/_/g, " ") : null, man.reason || "Whether the data repo's manifest was read and is valid"],
      ["Classifier", par.demand_classifier && par.demand_classifier !== "unknown" ? par.demand_classifier : null, "Whether this app and the data repo use the same sales classifier"]]),
    cov ? h("div", { class: "sub", "data-coverage": "1" }, `Snapshot coverage, last 24 h: ${cov.scopes_hourly} hourly, ${cov.scopes_with_gaps} with gaps, ${cov.scopes_broken} broken, ${cov.scopes_without} with none (house scopes this app imports: ${cov.houses_imported} of ${cov.houses_listed} houses).`) : null,
    // the error once: not again under the strip when a reason above already says it (review M8)
    sync.error && !reasons.some((r) => String(r).includes(sync.error)) ? h("div", { class: "flag sev-warn ws-normal" }, "Last check failed: " + sync.error) : null,
    (miss.houses || []).length || (miss.scopes || []).length ? h("div", { class: "flag sev-warn ws-normal", "data-missing": "1" },
      (miss.houses || []).length ? `Houses with no snapshot: ${miss.houses.join(", ")}. ` : "",
      (miss.scopes || []).length ? `Missing scopes: ${miss.scopes.map((x) => `house ${x.house_id} ${x.scope}`).join(", ")}.` : "") : null,
    failRows.length ? [h("h4", {}, `Open failures (${failRows.length})`),
      table([{ key: "path", label: "File", render: (r) => h("span", { class: "sql", title: r.path }, shortText(r.path, 60)) }, { key: "_what", label: "Problem" },
        { key: "reason", label: "Reason", render: (r) => h("span", { class: "ws-normal" }, r.reason || "") }, { key: "count", label: "Times", num: true },
        { key: "last_at", label: "Last", render: (r) => r.last_at ? age(r.last_at) : "" }], failRows, { id: "pipe-fail", caption: "Shared data files that failed" })] : null,
    h("div", { class: "sub", "data-recovery": "1" }, `Recovery: ${String(rec.state || "unknown").replace(/_/g, " ")}`
      + (rec.open_failures != null ? ` · ${rec.open_failures} open, ${rec.recovered ?? 0} recovered, ${rec.lost ?? 0} lost` : "") + (rec.last_recovered_at ? ` · last recovered ${age(rec.last_recovered_at)}` : "") + (rec.how ? `. ${rec.how}.` : ".")),
    hist.state ? h("div", { class: "sub" }, `Daily history: ${hist.state}` + (hist.days_published != null ? ` · ${hist.days_published} day(s) published` : "")
      + ((hist.gaps || []).length ? ` · missing days on ${hist.gaps.length} house(s)` : "") + ((hist.not_imported || []).length ? ` · not imported yet on ${hist.not_imported.length} house(s)` : "") + ".") : null,
    houseRows.length ? h("details", {}, h("summary", {}, `Coverage by house and scope (${houseRows.length})`),
      table([{ key: "house", label: "House" }, { key: "scope", label: "Scope" },
        { key: "coverage", label: "Coverage 24 h", render: (r) => { const [c, w] = COV[r.coverage] || ["pill", r.coverage || "unknown"]; return h("span", { class: c }, w); } },
        { key: "hours_with_snapshot", label: "Hours with a snapshot", num: true, render: (r) => r.hours_with_snapshot ?? "n/a" },
        { key: "largest_gap_ms", label: "Largest gap", num: true, render: (r) => hrs(r.largest_gap_ms) ?? "n/a" },
        { key: "last_fetch_ok_at", label: "Last fetch ok", render: (r) => r.last_fetch_ok_at ? h("span", { title: r.last_fetch_ok_basis || null }, age(r.last_fetch_ok_at)) : h("span", { class: "muted" }, "unknown") },
        { key: "not_imported", label: "Not imported", num: true, render: (r) => r.used ? (r.not_imported ?? "n/a") : h("span", { class: "muted", title: "A house none of your markets uses" }, "not used") },
        { key: "last_error", label: "Last error", render: (r) => h("span", { class: "ws-normal" }, r.last_error || "") }],
        houseRows, { id: "pipe-houses", caption: "Snapshot coverage for each house and scope" })) : null,
    (d.thresholds || {}).basis ? h("p", { class: "note" }, "Basis: " + d.thresholds.basis + ".") : null];
}
function pipelineHealthCard() {
  const body = h("div", {}, loading("Checking the shared data pipeline…"));
  const load = async () => {
    body.replaceChildren(loading("Checking the shared data pipeline…"));
    try { body.replaceChildren(...pipelineHealthView(await apiFetch("/api/pipeline/health?" + mq())),
      h("div", { class: "row gap-8 mt-10 ai-c" }, h("button", { type: "button", onclick: load, title: "Read the pipeline's state again" }, "Check again"),
        h("a", { href: "#/datahealth", "data-health-link": "1" }, "Data health: gaps per house and what they affect"))); }
    catch (e) { body.replaceChildren(...retryBox(e, load)); }
  };
  load();
  return card(["Shared data pipeline", info("How the shared data reaches this app: the data repo's last successful fetch from Blizzard, how complete the last 24 hours of snapshots are, what is missing, and files that failed a check and whether they were recovered. Unknown means not known, not fine.")], body);
}

function dbCompactCard() {
  const body = h("div", {}, "Checking…");
  const mb = (n) => n == null ? "?" : n >= 1000 ? (n / 1000).toFixed(1) + " GB" : n + " MB";
  async function load(d) {
    try { d = d || await apiFetch("/api/db-compact"); } catch (e) { body.replaceChildren(errorBox(e)); return; }
    const r = d.result;
    const last = r ? h("div", { class: "sub" }, r.error ? `Last compact failed: ${r.error}`
      : `Last compact ${age(r.at)}: ${mb(r.before_mb)} → ${mb(r.after_mb)} in ${r.seconds}s (${(r.steps || []).join(", ")})${r.vacuum && !r.vacuum_s ? " · " + r.vacuum : ""}`) : null;
    const short = d.disk_free_mb != null && d.disk_free_mb < d.need_free_mb;
    body.replaceChildren(
      h("div", {}, `Database: ${mb(d.size_mb)}, of which ${mb(d.free_mb)} is empty space left by pruning. `
        + (d.has_stats ? `Query statistics collected ${d.analyzed_at ? age(d.analyzed_at) : "earlier"}.` : "No query statistics yet (pages may read more than they need).")),
      h("div", { class: "sub" }, "Compacting refreshes the statistics and rewrites the file so pages read less from disk. "
        + "It takes a few minutes on a big database; imports and syncs wait meanwhile (they catch up after), so start it when you're not scanning."),
      short ? h("div", { class: "flag sev-warn" }, `Needs about ${mb(d.need_free_mb)} free disk; ${mb(d.disk_free_mb)} free. Statistics will still be refreshed.`) : "",
      d.old_index ? h("div", { class: "flag sev-warn" }, "This database still has the old, wider raw-listings index: Compact recommended (about 25% less disk). "
        + "Lookups already use the narrow index built at start-up.") : "",
      d.requested ? h("div", { class: "sub" }, "Compacting… background imports and syncs are paused until it finishes"
        + (d.workers_paused ? " (paused now)" : "") + "; your own saves wait their turn and are retried. This card updates when it's done.")
        : h("button", { onclick: () => saveControl(() => post("/api/db-compact", {}), { what: "Compact", ok: (x) => { load(x); poll(); },
            set: () => load(), prev: null }) }, "Compact database now"),
      last || "");
  }
  function poll() { pollWhile(body, () => apiFetch("/api/db-compact"), load, (d) => d.requested, 10000); }
  load();
  return card("Compact database", body);
}

// Settings: database backups (made before updates, migrations and Compact, and daily) and restore.
function backupsCard() {
  const body = h("div", {}, "Checking…");
  const mb = (n) => n == null ? "?" : n >= 1000 ? (n / 1000).toFixed(1) + " GB" : n + " MB";
  const REASON = { "pre-update": "before an app update", "pre-migrate": "before a database upgrade", "pre-compact": "before Compact", daily: "daily", manual: "by you" };
  async function load(d) {
    try { d = d || await apiFetch("/api/backups"); } catch (e) { body.replaceChildren(errorBox(e)); return; }
    if (!d.enabled) { body.replaceChildren(h("p", { class: "note" }, "Backups need a database file (this copy runs in memory).")); return; }
    const msg = h("span", { class: "note" });
    const last = d.last, hl = d.health || {};
    const keep = h("input", { type: "number", min: 1, max: 50, value: d.keep, class: "w-56" });
    body.replaceChildren(
      h("div", { class: "sub" }, `Kept: the newest ${d.keep}, beside the database in ${d.dir}. Disk free: ${mb(d.disk_free_mb)}.`),
      hl.ok === false ? h("div", { class: "flag sev-danger" }, `The database check found a problem: ${hl.detail}. Restore a backup below.`) : null,
      last && last.state === "skipped" ? h("div", { class: "flag sev-warn" }, `Last backup skipped ${age(last.at)}: ${last.detail || last.reason}. Free some disk space.`) : null,
      last && last.state === "error" ? h("div", { class: "flag sev-warn" }, `Last backup failed ${age(last.at)}: ${last.detail}`) : null,
      d.last_restore && d.last_restore.state === "ok" ? h("div", { class: "sub" }, `Restored ${age(d.last_restore.at)}${d.last_restore.restored ? " from " + d.last_restore.restored : " (started fresh)"}; the replaced file is kept as ${d.last_restore.kept_old_as || "?"}.`) : null,
      d.restore_pending ? h("div", { class: "flag sev-warn" }, "A restore is waiting for Gold Intel to restart.") : null,
      d.backups.length ? table([{ key: "created_at", label: "Made", render: (r) => age(r.created_at) }, { key: "reason", label: "Why", render: (r) => REASON[r.reason] || r.reason },
        { key: "mb", label: "Size", num: true, render: (r) => mb(r.mb) },
        { key: "name", label: "", render: (r) => h("button", { onclick: async () => {
          if (!await confirmBox(`Restore the backup made ${age(r.created_at)}?\n\nEverything recorded since then (scans, sales, settings) is replaced by the backup. The current database is kept beside it, renamed. Gold Intel restarts.`, "Restore", { title: "Restore backup" })) return;
          try { const x = await post("/api/backups/restore", { name: r.name }); toast(x.message || "Restoring… Gold Intel restarts."); } catch (e) { msg.textContent = e.message; }
        } }, "Restore") }], d.backups, { id: "backups", limit: 10 })
        : h("p", { class: "note" }, "No backups yet."),
      h("div", { class: "row gap-8 ai-c wrap mt-6" },
        d.busy ? h("span", { class: "note" }, "Writing a backup… (Gold Intel keeps working meanwhile)")
          : h("button", { onclick: async () => { try { load(await post("/api/backups/create", {})); poll(); } catch (e) { msg.textContent = e.message; } } }, "Back up now"),
        h("label", {}, "Keep ", keep, " ", h("button", { onclick: async () => { try { load(await post("/api/backups/keep", { keep: Number(keep.value) })); } catch (e) { msg.textContent = e.message; } } }, "Save")),
        msg));
  }
  function poll() { pollWhile(body, () => apiFetch("/api/backups"), load, (d) => d.busy, 3000); }
  load();
  return card(["Backups", info("A copy of the database is written before each app update, before a database upgrade, before Compact and once a day, while the app keeps running. Skipped (with a warning here) when free disk is short. Restore replaces the database by a backup after a restart; the current file is kept, renamed.")], body);
}

// ── My auctions ──────────────────────────────────────────────────────────────
// A listing's status on My Auctions: sold, ended, undercut, not compared, or cheapest (a pill; the reason on hover).
const auctionStatus = (r) => r.status === "sold" ? h("span", { class: "pill ok" }, "sold") : r.status === "ended" ? h("span", { class: "pill", title: "Past its time left: no longer listed (expired, or sold and the mail not read yet)" }, "ended") : r.undercut ? h("span", { class: "pill bad", title: `${r.units_ahead ?? "?"} unit(s) listed cheaper` }, "undercut " + moneyText(r.undercut_by))
        // not compared with the market (no current listings data, or gear listed as several variants): not "cheapest" (TAB-APPB-009)
        : r.compared === false ? h("span", { class: "pill warn", title: r.variant_note || "No current listings of this item at this house to compare with (scan it)" }, "no market data")
        : h("span", { class: "pill" }, "cheapest");
route("myauctions", "My Auctions", async () => {
  const d = await api("/api/my-auctions");
  if (!d.auctions.length) return emptyPanel("No auctions recorded yet. " + d.note);
  const chars = [...new Set(d.auctions.map((a) => a.character))];
  const who = h("select", {}, h("option", { value: "" }, "All characters"), chars.map((c) => h("option", { value: c }, c)));
  const only = h("select", {}, [["", "All"], ["undercut", "Undercut only"], ["active", "Active"], ["ended", "Ended"], ["sold", "Sold (in the mailbox)"]].map(([v, l]) => h("option", { value: v }, l)));
  const tbl = h("div");
  function paint() {
    const rows = d.auctions.filter((a) => (!who.value || a.character === who.value)
      && (!only.value || (only.value === "undercut" ? a.undercut : a.status === only.value)));
    // one house for every row shown: said once above the table instead of a column (Overhaul slice 3)
    const houseOfRow = (r) => (r.market_id ? marketLabel(r.market_id) : r.house);
    const oneHouse = rows.length > 1 && rows.every((r) => houseOfRow(r) === houseOfRow(rows[0])) ? houseOfRow(rows[0]) : null;
    tbl.replaceChildren(oneHouse ? h("p", { class: "sub m-0 mb-6", "data-one-house": "1" }, "Every auction shown is at ", h("b", {}, oneHouse), ".") : null, table([
      { key: "name", label: "Item", wrap: true, render: (r) => h("a", { href: "#/item/" + r.item_id }, r.name || String(r.item_id)) },
      { key: "character", label: "Character", prio: 3 },
      ...(oneHouse ? [] : [{ key: "house", label: "House", prio: 2, wrap: true, render: houseOfRow }]),
      { key: "quantity", label: "Qty", num: true },
      { key: "unit", label: "Your price", num: true, tip: "Your price each", render: (r) => money(r.unit) },
      { key: "cheapest", label: "Cheapest", num: true, tip: "The cheapest listing now", render: (r) => money(r.cheapest) },
      // the status with the time left beside it (one column, Overhaul slice 3)
      { key: "undercut", label: "Status", sortVal: (r) => r.status === "sold" ? 2 : r.status === "ended" ? 3 : r.undercut ? 0 : r.compared === false ? 0.5 : 1, render: (r) => h("span", { class: "nowrap" }, auctionStatus(r),
        r.time_left_h != null && r.status !== "sold" && r.status !== "ended" ? h("span", { class: "sub m-0", title: "Time left on the listing" }, ` ${r.time_left_h} h`) : null) },
      { key: "time_left_h", label: "Time left", num: true, prio: 3, render: (r) => r.time_left_h == null ? "" : r.time_left_h + " h" },
      { key: "units_ahead", label: "Ahead", num: true, prio: 2, tip: "Units listed cheaper than yours" },
      { key: "net", label: "Pays*", num: true, prio: 3, tip: "After the AH cut. Sold: what the sale paid (actual). Active: what it pays if it sells at your price (estimate).", render: (r) => r.net == null ? "" : h("span", {}, money(r.net), r.status === "sold" ? actTag("sold") : estTag("est")) },
      { key: "cost_each", label: "Paid each", num: true, prio: 2, render: (r) => money(r.cost_each) },
      { key: "expected_profit", label: "Profit*", num: true, tip: "Sold: the actual profit. Active: the expected profit if it sells at your price (an estimate)", render: (r) => r.expected_profit == null ? "" : h("span", { class: "nowrap" }, pnl(r.expected_profit), r.status === "sold" ? actTag() : estTag("est")) },
      { key: "deposit_risk", label: "Deposit*", num: true, prio: 2, tip: "Expected deposit cost: this listing's deposit is lost if it expires, and each relist pays another (taken off Expected profit)", sortVal: (r) => r.deposit_risk && r.deposit_risk.known ? r.deposit_risk.cost : -1, render: (r) => r.status === "sold" ? "" : depositCell(r.deposit_risk) },
      { key: "days_to_sell", label: "Days*", num: true, prio: 3, tip: "Days to sell: units listed cheaper plus yours, at your share of the low end of estimated sales (measured, else assumed from the competing listings, 25% at most)" },
      { key: "seen_at", label: "Seen", prio: 3, render: (r) => age(r.seen_at) }],
      rows, { id: "myauctions", hide: ["time_left_h", "seen_at"], trust: { of: (r) => r.status === "sold" ? { why: "Sold: the amount is what your auction mail says came in." } : {} }, sort: { key: "undercut", asc: true } }));
  }
  [who, only].forEach((x) => x.addEventListener("change", paint));
  paint();
  return h("div", { class: "grid" },
    h("div", { class: "metric-row" },
      metric("Active auctions", String(d.active), `${d.undercut} undercut`),
      metric(["Would pay", estTag(), info("What your active auctions pay if they sell at your price, after the AH cut.")], money(d.listed_value)),
      metric(["Sold, in the mailbox", actTag()], money(d.sold_waiting)),
      metric(["Expected profit", estTag()], money(d.expected_profit),
        d.deposit_cost ? h("span", { title: DEPOSIT_FORMULA }, "expected deposit cost −", money(d.deposit_cost), " (estimate)") : "",
        { tip: "For items the Flip Tracker knows what you paid for, after the expected deposit cost where it can be estimated." })),
    filterBar(h("label", {}, "Character", who), h("label", {}, "Show", only)),
    card(["Your auctions", info(d.note)], tbl));
});

// ── Disenchanting ────────────────────────────────────────────────────────────
route("disenchant", "Disenchanting", async () => {
  if (!state.market) return noMarket();
  const minRoi = h("input", { type: "number", min: 0, step: 5, value: store.get("de.roi", 10), class: "w-70" });
  const kind = h("select", {}, [["", "Weapons & armour"], ["weapon", "Weapons"], ["armour", "Armour"]].map(([v, l]) => h("option", { value: v, selected: v === store.get("de.kind", "") }, l)));
  const maxSkill = h("input", { type: "number", min: 1, max: 300, placeholder: "any", value: store.get("de.skill", ""), class: "w-70", title: "Your Enchanting skill: hide items you can't disenchant yet" });
  const out = h("div", {}, loading());
  const QN = { 2: "uncommon", 3: "rare", 4: "epic" };
  async function load() {
    store.set("de.roi", minRoi.value); store.set("de.kind", kind.value); store.set("de.skill", maxSkill.value);
    out.replaceChildren(loading("Pricing disenchants…"));
    try {
      const d = await api("/api/disenchant?" + mq(`&min_roi=${Math.max(0, +minRoi.value || 0) / 100}`));
      if (d.note) { out.replaceChildren(emptyPanel(d.note)); return; }
      const sk = +maxSkill.value || 0;
      const rows = d.rows.filter((r) => (!kind.value || r.kind === kind.value) && (!sk || (r.skill ?? 0) <= sk));
      const tot = rows.reduce((a, r) => a + r.profit, 0), cost = rows.reduce((a, r) => a + r.cost, 0);
      out.replaceChildren(
        h("div", { class: "metric-row" },
          metric("Items worth disenchanting", String(rows.length), `from the scan ${age(d.scan_at)}`),
          metric("Buy them all for", money(cost), `${rows.reduce((a, r) => a + r.units, 0)} items`),
          metric(["Expected profit", estTag(), info("Average outcome over many disenchants, materials sold at their market value after the AH cut. Few disenchants can come out lower (or higher, with a shard).")], money(tot), `ROI ${cost ? pct(tot / cost) : "n/a"}`),
          card(["Disenchant data", info("Typical rates come from this source. Where you've disenchanted enough items of a band yourself, your own rates are used (blended below that); Settings: Use my disenchant rates.")], h("div", { class: "sub" }, d.table),
            d.rates_used ? h("div", { class: "sub" }, `Rates on these rows: ${d.rates_used.yours || 0} your own · ${d.rates_used.blended || 0} blended · ${d.rates_used.typical || 0} typical` + (d.my_rates === false ? " (your rates are off in Settings)" : "")) : null,
            !d.has_enchanter ? h("div", { class: "sub warn" }, "None of your characters has Enchanting yet.") : null)),
        card(["Buy to disenchant", info("Weapons and armour listed below what disenchanting them is worth. 'Buy ≤' leaves your minimum return; click a row for the materials.")],
          table([
            { key: "name", label: "Item", render: (r) => qname(r.name, r.quality, r.item_key) },
            { key: "cart", label: "", render: (r) => Cart.button({ group: "disenchant", ...cartId(r.item_key || r.item_id), name: r.name, q: r.units, max: r.buy_below, from: houseOf(state.market), to: "", sell: r.de_net, why: `disenchant (skill ${r.skill ?? "?"})`,
              ...(r.units ? { price: r.cost / r.units, profit: r.profit_each } : {}) }) },
            { key: "kind", label: "Type", render: (r) => `${QN[r.quality] || ""} ${r.kind}` },
            { key: "item_level", label: "iLvl", num: true },
            { key: "skill", label: "Skill", num: true, tip: "Enchanting skill needed to disenchant it (Classic rule)" },
            { key: "cheapest", label: "Cheapest", num: true, render: (r) => money(r.cheapest) },
            { key: "buy_below", label: "Buy ≤", num: true, render: (r) => money(r.buy_below) },
            { key: "units", label: "Worth buying", num: true, render: (r) => `${r.units} / ${r.listed}` },
            { key: "de_net", label: "Disenchant value", num: true, tip: "Average materials per disenchant, after the AH cut", render: (r) => money(r.de_net) },
            { key: "rates", label: "Rates", tip: "Which disenchant rates the value uses: your own (n disenchants of this band), blended with typical, or typical", render: (r) => r.rates_source ? DE.ratesTag({ source: r.rates_source, label: r.rates, n: r.rates_n, weight: r.rates_weight }) : "" },
            { key: "profit", label: "Profit", num: true, render: (r) => h("span", { class: "up" }, money(r.profit)) },
            { key: "roi", label: "ROI", num: true, render: (r) => pct(r.roi) },
            { key: "vendor_better", label: "", render: (r) => r.vendor_better ? whyChip("vendor it", `A vendor pays ${moneyText(r.vendor_sell)}: more than disenchanting.`, "warn") : "" }],
            rows, { id: "detable", trust: true, sort: { key: "profit", asc: false }, empty: "Nothing on the AH right now is worth more disenchanted than it costs.",
              detail: (r) => `${r.band} (${r.rates || "typical"}). Disenchants into:\n` + r.materials.map((m) => `  ${DE.qty(m) ? DE.qty(m) + " " : ""}${m.name || m.item_id} ${DE.chance(m)} · ${m.per} a disenchant @ ${m.unit ? moneyText(m.unit) : "no price"}`).join("\n") })),
        h("p", { class: "note" }, d.notes.join(" · ") + "."));
    } catch (e) { out.replaceChildren(errorBox(e)); }
  }
  [minRoi, kind, maxSkill].forEach((x) => x.addEventListener("change", load));
  load();
  return h("div", { class: "grid" }, filterBar(h("label", {}, "Min ROI %", minRoi), h("label", {}, "Show", kind),
    h("label", {}, "My Enchanting skill", maxSkill), h("button", { class: "primary", onclick: load }, "Refresh")), out);
});

// ── Upgrades for you: AH gear that beats what a character wears, for its class and build ──────
route("upgrades", "Upgrades for you", async () => {
  const charSel = h("select", {});
  const slot = h("select", {}, [["", "All slots"], ["head", "Head"], ["neck", "Neck"], ["shoulder", "Shoulder"], ["back", "Back"],
    ["chest", "Chest"], ["wrist", "Wrist"], ["hands", "Hands"], ["waist", "Waist"], ["legs", "Legs"], ["feet", "Feet"],
    ["finger", "Rings"], ["trinket", "Trinkets"], ["weapon", "Main & off hand"], ["main_hand", "Main hand"], ["off_hand", "Off hand"],
    ["ranged", "Ranged / relic"]].map(([v, l]) => h("option", { value: v, selected: v === store.get("up.slot", "") }, l)));
  const maxPrice = h("input", { type: "text", placeholder: "any", value: store.get("up.max", ""), class: "w-80", title: "Most you'd pay, e.g. 25g" });
  const discOnly = h("input", { type: "checkbox", checked: !!store.get("up.disc", false) });
  const neutral = h("input", { type: "checkbox", checked: !!store.get("up.neutral", false) });
  const house = h("select", { title: "Which auction house to search" }, [["home", "My character's faction AH"], ["top", "The market picked at the top"]].map(([v, l]) => h("option", { value: v, selected: v === store.get("up.house", "home") }, l)));
  const ahead = h("select", { title: "Also show items you can wear in a few levels" }, [0, 1, 2, 3].map((n) => h("option", { value: n, selected: n === +store.get("up.ahead", 0) }, n ? `up to level +${n}` : "my level")));
  const out = h("div", {}, loading());
  let lastChars = null;
  const fmtStat = (k, labels) => labels[k] || (k === "weapon_dps" ? "Weapon DPS" : k);
  const signed = (v) => (v > 0 ? "+" : "") + (Math.round(v * 100) / 100);
  function diffText(d, labels) {
    const e = Object.entries(d || {}).sort((a, b) => Math.abs(b[1]) - Math.abs(a[1]));
    return e.length ? e.map(([k, v]) => `${signed(v)} ${fmtStat(k, labels)}`).join(", ") : "–";
  }
  function weightsCard(d) {
    const ch = d.character;
    const keys = [...new Set([...Object.keys(d.default_weights || {}), ...Object.keys(d.weights || {}), "str", "agi", "sta", "int", "spi"])];
    const inputs = {};
    const grid = h("div", { class: "row wrap gap-8" }, keys.map((k) => {
      inputs[k] = h("input", { type: "number", step: "any", value: d.weights[k] ?? "", placeholder: "0", class: "w-70" });
      return h("label", { title: `default ${d.default_weights[k] ?? "–"}` }, fmtStat(k, d.stat_labels) + " ", inputs[k]);
    }));
    const save = async (reset) => {
      const w = {};
      if (!reset) for (const [k, el] of Object.entries(inputs)) if (el.value !== "" && Number.isFinite(+el.value)) w[k] = +el.value;
      try { await post("/api/upgrades/weights", { class: ch.class, spec: ch.spec, weights: reset ? null : w }); toast(reset ? "Back to the default weights" : "Weights saved"); load(); }
      catch (e) { toast("Couldn't save: " + e.message); }
    };
    return card([`Stat weights: ${ch.spec || "?"} ${ch.class ? ch.class.toLowerCase() : ""}`, info("Points per 1 of each stat (Hit/Crit: per 1%; weapon DPS: per 1 DPS). " + d.weights_label + ".")],
      h("p", { class: "sub" }, d.weights_source === "yours" ? "Your weights for this spec." : "Community default weights (approximate Classic-era values, not measured on Forever) — edit them to match your build."),
      grid, h("div", { class: "row mt-8" }, h("button", { class: "primary", onclick: () => save(false) }, "Save weights"),
        d.weights_source === "yours" ? h("button", { onclick: () => save(true) }, "Reset to defaults") : null));
  }
  function statsCheckCard(c, labels) {
    if (!c || c.error) return c && c.error ? h("p", { class: "note" }, "Stats check failed: " + c.error) : null;
    const head = ["Stats check: game vs game files", info(c.basis)];
    if (!c.compared) return card(head, h("p", { class: "sub" }, c.variants_in_game ? `${c.variants_in_game} item variants seen in game, none of them a plain item that's also in the game files yet.` : "No in-game item stats yet: scan the AH with the updated addon (it reads the stats of the gear it sees), then import."));
    const fmt = (o) => Object.entries(o || {}).map(([k, v]) => `${v} ${fmtStat(k, labels)}`).join(", ") || "none";
    return card(head,
      h("p", {}, `${c.compared} items compared, ${c.matching} match (${pct(c.matching / c.compared)}).` + (c.mismatched ? ` Differ: ${Object.entries(c.by_stat).map(([k, n]) => `${fmtStat(k, labels)} ${n}`).join(", ")}.` : "")),
      c.mismatches.length ? table([{ key: "name", label: "Item", render: (r) => qname(r.name || "Item " + r.item_id, null, r.item_id) },
        { key: "game_files", label: "Game files", render: (r) => h("span", { class: "sub" }, fmt(r.game_files)) },
        { key: "in_game", label: "In game", render: (r) => h("span", { class: "sub" }, fmt(r.in_game)) },
        { key: "differs", label: "Differs", render: (r) => r.differs.map((k) => fmtStat(k, labels)).join(", ") }], c.mismatches, { id: "upcheck" }) : null);
  }
  async function load() {
    store.set("up.slot", slot.value); store.set("up.max", maxPrice.value); store.set("up.disc", discOnly.checked);
    store.set("up.neutral", neutral.checked); store.set("up.ahead", +ahead.value); store.set("up.house", house.value);
    out.replaceChildren(loading("Comparing AH gear with what you wear…"));
    if (moneyUnreadable(maxPrice.value)) { out.replaceChildren(UNREADABLE_MONEY("max price")); return; }
    const mp = maxPrice.value.trim() ? parseMoney(maxPrice.value) : null;
    const qs = new URLSearchParams({ character_id: charSel.value || store.get("up.char", ""), slot: slot.value, neutral: neutral.checked ? 1 : 0,
      discount_only: discOnly.checked ? 1 : 0, level_ahead: ahead.value, ...(mp ? { max_price: mp } : {}), ...(house.value === "top" && state.market ? { market: state.market } : {}) });
    try {
      const d = await api("/api/upgrades?" + qs.toString());
      if (!d.character) { out.replaceChildren(emptyPanel(d.note || "No characters yet.")); return; }
      if (JSON.stringify(d.characters) !== lastChars) {
        lastChars = JSON.stringify(d.characters);
        charSel.replaceChildren(...d.characters.map((c) => h("option", { value: c.character_id, selected: c.character_id === d.character.character_id }, `${c.name} (${c.level ?? "?"} ${c.class ? c.class.toLowerCase() : "?"})`)));
      }
      store.set("up.char", d.character.character_id);
      const ch = d.character, L = d.stat_labels;
      const exN = Object.values(d.excluded || {}).reduce((a, b) => a + b, 0);
      const gear = table([
        { key: "slot_name", label: "Slot", sortVal: (r) => r.slot },
        { key: "name", label: "Wearing", render: (r) => qname(r.name, r.quality, r.item_id) },
        { key: "score", label: "Score", num: true, tip: "Weighted stats with your weights", render: (r) => r.score === null ? h("span", { class: "muted", title: r.basis }, "unknown") : String(r.score) },
        { key: "basis", label: "Stats from", render: (r) => h("span", { class: "sub", title: r.basis }, r.stats_source || r.basis) },
        { key: "stats", label: "Stats", render: (r) => h("span", { class: "sub" }, Object.entries(r.stats || {}).map(([k, v]) => `${v} ${fmtStat(k, L)}`).concat(r.dps ? [`${r.dps} DPS`] : []).join(", ") || "–") }],
        d.gear, { id: "upgear", sort: { key: "slot_name", asc: true }, empty: "No gear recorded yet for this character." });
      const bySlot = {};
      for (const r of d.rows || []) (bySlot[r.slot_name] = bySlot[r.slot_name] || []).push(r);
      const cols = [
        { key: "name", label: "Item", render: (r) => h("span", {}, qname(r.name, r.quality, r.item_key), r.flags.length ? h("span", { class: "pill warn ml-6" }, r.flags.join(", ")) : null) },
        { key: "cart", label: "", render: (r) => Cart.button({ group: "upgrade", ...cartId(r.item_key || r.item_id), name: r.name, q: 1, max: r.price, from: r.house || houseOf(r.market_id), to: "", sell: 0,
            market: r.market_id, why: `upgrade: ${r.slot_name} (+${r.gain})`.slice(0, 60), price: r.price, seen: r.observed_at }) },
        { key: "gain", label: "Upgrade", num: true, tip: "Weighted stats of this item minus what you wear in that slot",
          render: (r) => h("span", { class: "up", title: `${r.score} vs ${r.current_score} (${r.replaces ? r.replaces.name || "your item" : "empty slot"}${r.replaces_also ? " + " + (r.replaces_also.name || "off hand") : ""}). Stats: ${r.stats_basis}.` +
            (r.unscored.length ? ` Not scored: ${r.unscored.join(", ")}.` : "") + "\n" + Object.entries(r.parts).map(([k, [a, w, p]]) => `${a} ${fmtStat(k, L)} × ${w} = ${p}`).join("\n") }, "+" + r.gain) },
        { key: "diff", label: "Stat change", render: (r) => h("span", { class: "sub" }, diffText(r.diff, L)), sortVal: (r) => r.gain },
        { key: "stats_source", label: "Stats", tip: "Where this item's stats come from: in game = what the game showed the addon for this exact item (scan, bags, gear); game files = Forever's client data",
          render: (r) => h("span", { class: "pill" + (r.stats_source === "in game" ? " ok" : ""), title: r.stats_basis + (r.stats_at ? ` (read ${age(r.stats_at)})` : "") }, r.stats_source || "?") },
        { key: "replaces", label: "Replaces", render: (r) => r.replaces ? h("span", { class: "sub" }, (r.replaces.name || "Item " + r.replaces.item_id) + (r.replaces_also ? " + " + (r.replaces_also.name || "off hand") : "") + (r.note ? ` (${r.note})` : "")) : h("span", { class: "sub" }, "empty slot" + (r.note ? ` (${r.note})` : "")) },
        { key: "price", label: "Price", num: true, tip: "Cheapest buyout in the newest full scan", render: (r) => money(r.price) },
        { key: "typical", label: "Typical", num: true, tip: "30-day median of the item's daily market value at that house", render: (r) => r.typical ? h("span", { title: r.typical_basis }, money(r.typical)) : h("span", { class: "muted", title: r.typical_basis }, "no history") },
        { key: "discount", label: "Discount", num: true, tip: "1 − price ÷ typical", render: (r) => r.discount === null ? h("span", { class: "muted" }, "n/a") : h("span", { class: r.discount > 0 ? "up" : "down" }, pct(r.discount)) },
        { key: "per_gold", label: "Per gold", num: true, tip: "Upgrade points per gold of price", render: (r) => String(r.per_gold) },
        { key: "house", label: "House", render: (r) => HOUSE_NAME[r.house] || r.house || "" },
        { key: "listing_age_h", label: "Listed", num: true, tip: "How long the cheapest listing has been up (by auction id)", render: (r) => r.listing_age_h === null ? "–" : `${r.listing_age_h} h` }];
      const slotCards = Object.entries(bySlot).sort((a, b) => a[1][0].slot - b[1][0].slot).map(([nm, rows]) =>
        card([`${nm}`, info("Ranked by upgrade per gold.")], table(cols, rows, { id: "upslot", trust: true, sort: { key: "per_gold", asc: false } })));
      const exList = Object.entries(d.excluded || {}).sort((a, b) => b[1] - a[1]).map(([k, v]) => `${v} ${k}`).join(" · ");
      out.replaceChildren(
        h("div", { class: "grid g4" },
          metric("Character", ch.name, `Level ${ch.level || "?"} ${ch.race || ""} ${ch.class ? ch.class.toLowerCase() : ""}`),
          card(["Build", info(ch.spec_basis || "")], h("div", { class: "kpi" }, ch.spec || "?"), h("div", { class: "sub" }, ch.spec_basis), ch.talents_at ? h("div", { class: "sub" }, `talents seen ${age(ch.talents_at)}`) : null),
          metric("Upgrades found", String(d.counts ? d.counts.upgrades : 0), `showing ${(d.rows || []).length}; gear seen ${d.gear_at ? age(d.gear_at) : "never"}`),
          metric(["Left out", info("Items not shown, by reason. Nothing is scored without its stats: unknown stats are left out, never guessed.")], String(exN), exList || "none")),
        (d.notes || []).length ? h("div", { class: "card", style: { borderColor: "var(--warn)" } }, d.notes.map((n) => h("p", { class: "note" }, n))) : null,
        h("p", { class: "note" }, (d.markets || []).map((m) => `${HOUSE_NAME[m.house] || m.name}: ${m.scan_at ? "scan " + age(m.scan_at) : "no recent scan"}`).join(" · ")),
        slotCards.length ? slotCards : emptyPanel("No upgrades on the AH right now with these filters."),
        (d.vary || []).length ? card(["Stats vary by suffix", info("Random-suffix items (\"of the Bear\"…) you can use whose exact suffix the addon hasn't seen in game yet: listed, not scored. The addon reads the stats of every weapon/armour it sees in an AH scan or your bags; after your next scan and import they're scored.")],
          table([{ key: "name", label: "Item", render: (r) => qname(r.name, r.quality, r.item_key) }, { key: "slot_group", label: "Slot" },
            { key: "stats_source", label: "Stats", render: (r) => h("span", { class: "sub" }, r.stats_source || "stats vary") },
            { key: "req_level", label: "Level", num: true }, { key: "price", label: "Price", num: true, render: (r) => money(r.price) }, { key: "house", label: "House", render: (r) => HOUSE_NAME[r.house] || "" },
            { key: "cart", label: "", render: (r) => Cart.button({ group: "upgrade", id: r.item_id, name: r.name, q: 1, max: r.price, from: r.house || houseOf(r.market_id), to: "", sell: 0, market: r.market_id, why: "upgrade? stats vary by suffix", price: r.price }) }],
            d.vary, { id: "upvary", trust: true, sort: { key: "price", asc: true } })) : null,
        card(["What you wear", info("From the addon: your equipped items per slot. Stats: what the game showed the addon for your exact item (in game), else Forever's client data (game files).")], gear),
        weightsCard(d),
        statsCheckCard(d.stats_check, L),
        h("p", { class: "note" }, (d.basis || []).join(" ")));
    } catch (e) { out.replaceChildren(errorBox(e)); }
  }
  charSel.addEventListener("change", () => { store.set("up.char", charSel.value); load(); });
  [slot, discOnly, neutral, ahead, house].forEach((x) => x.addEventListener("change", load));
  maxPrice.addEventListener("change", load);
  load();
  return h("div", { class: "grid" }, filterBar(h("label", {}, "Character ", charSel), h("label", {}, "House ", house), h("label", {}, "Slot ", slot),
    h("label", {}, "Max price ", maxPrice), h("label", {}, discOnly, " below typical price only"), h("label", {}, neutral, " include Neutral AH"),
    h("label", {}, "Levels ", ahead), h("button", { class: "primary", onclick: load }, "Refresh")), out);
});

// ── Shopping list ────────────────────────────────────────────────────────────
route("shopping", "Shopping List", async () => {
  if (!state.market) return noMarket();
  const recipes = await api("/api/recipe-names");
  // the app's saved list is what the game shows: it is the source. This browser's copy is only a fallback
  // when the app can't be read, and nothing is saved back until you edit the list (GB-018)
  let list = store.get("shopping.list", []), craftOn = store.get("shopping.craft", true);
  const heldChk = h("input", { type: "checkbox", checked: store.get("shopping.held", true) });
  try {
    const sv = await apiFetch("/api/shopping-saved");
    if (sv && Array.isArray(sv.items)) { list = sv.items.map((w) => ({ rid: +w.rid, n: +w.n })); craftOn = sv.craft !== false; }
  } catch { /* shown from this browser; saved to the app only after an edit */ }
  const pick = h("select", {}, h("option", { value: "" }, "Choose a recipe…"), ...recipes.map((r) => h("option", { value: r.recipe_id }, `${r.name} (${r.profession})`)));
  const qty = h("input", { type: "number", min: 1, value: 1, class: "w-80" });
  const craftChk = h("input", { type: "checkbox", checked: craftOn });
  const listEl = h("div"), out = h("div");
  const rname = (id) => (recipes.find((r) => r.recipe_id === id) || {}).name || "recipe " + id;
  let saveTimer;
  const saveServer = () => {                  // the in-game AH panel shows this list too
    clearTimeout(saveTimer);
    saveTimer = setTimeout(() => apiFetch("/api/shopping-list/save", { method: "POST", body: JSON.stringify({ items: list, craft: craftChk.checked }) })
      .catch((e) => toast("Couldn't save the shopping list in the app (the game won't show this change yet): " + e.message)), 800);
  };
  // edited: the list changed by you (then saved to the app); painting it on open saves nothing
  function paintList(edited) {
    store.set("shopping.list", list);
    if (edited) saveServer();
    listEl.replaceChildren(...(list.length ? list.map((w, i) => h("div", { class: "row gap-8 my-4 ai-c" },
      h("input", { type: "number", min: 1, value: w.n, style: { width: "70px" }, onchange: (e) => { w.n = Math.max(1, +e.target.value || 1); paintList(true); compute(); } }),
      h("span", {}, "× " + rname(w.rid)),
      h("button", { onclick: () => { list.splice(i, 1); paintList(true); compute(); } }, "Remove"))) : [emptyState("Add the crafts you plan to make.")]));
  }
  async function compute() {
    store.set("shopping.craft", craftChk.checked); store.set("shopping.held", heldChk.checked);
    if (!list.length) { out.replaceChildren(); return; }
    out.replaceChildren(loading("Pricing materials…"));
    try {
      const d = await api(`/api/shopping-list?${mq()}&items=${list.map((w) => w.rid + ":" + w.n).join(",")}&craft=${craftChk.checked ? 1 : 0}&held=${heldChk.checked ? 1 : 0}`);
      const nm = (id) => d.names[String(id)] || "item " + id;
      const heldTip = (r) => Object.entries(r.held_by || {}).map(([k, v]) => `${k}: ${v}`).join(" · ");
      out.replaceChildren(
        h("div", { class: "grid g3" },
          metric("Materials cost", money(d.total_cost), (d.complete === false ? "some lines are estimates (see the badges)" : "buying everything below")
            + (d.held_used ? ` · ${d.held_used} units from what you hold` : "")),
          metric(["Products worth", estTag()], money(d.produce_net), `after the ${pct(d.cut_rate)} AH cut`),
          card(["Expected profit", estTag()], h("div", { class: "kpi" }, d.complete === false ? money(null) : money(d.expected_profit ?? (d.produce_net - d.total_cost))),
            h("div", { class: "sub" }, d.complete === false ? (d.profit_note || "no expected profit: not everything can be bought now") : "estimate at current prices; assumes it sells"),
            h("div", { class: "kpi-trust" }, trustBadge(d)))),
        card("Buy", table([
          { key: "item", label: "Material", render: (r) => h("a", { href: "#/item/" + r.item }, nm(r.item)) },
          { key: "qty", label: "Buy", num: true },
          { key: "held_used", label: "You hold", num: true, render: (r) => r.held_used ? h("span", { class: "pii", title: heldTip(r) }, String(r.held_used)) : "" },
          { key: "source", label: "Where", render: (r) => h("span", { class: "pill " + (r.source === "vendor" || r.source === "held" ? "ok" : "") }, r.source === "held" ? "you hold it" : r.source) },
          { key: "max_unit", label: "Pay at most", num: true, render: (r) => r.max_unit ? money(r.max_unit) : "n/a" },
          { key: "total", label: "Total", num: true, render: (r) => money(r.total) },
          { key: "units_listed", label: "Listed now", num: true, render: (r) => r.units_listed ?? "n/a" },
          { key: "from_listings", label: "Based on", render: (r) => r.source === "AH" ? (r.from_listings ? "current listings" : (r.ah_basis || "") + " × qty") : r.source === "vendor" ? "vendor price" : r.source === "held" ? "nothing to buy" : "no price" }],
          d.buy, { id: "shopbuy", trust: { of: (r) => r.source === "vendor" ? { basis: "vendor", conf: 0.95 } : {} } })),
        card(["Crafts", info("Your crafts, plus intermediate materials that are cheaper to craft yourself than to buy (only with recipes your characters know).")], table([
          { key: "recipe", label: "Recipe" }, { key: "crafts", label: "Times", num: true },
          { key: "profession", label: "Profession" }, { key: "known_by", label: "Known by", render: (r) => h("span", { class: "pii" }, r.known_by || "not known by your characters") },
          { key: "kind", label: "Why", render: (r) => r.kind === "intermediate" ? `makes ${r.qty} ${nm(r.makes)}: ${moneyText(r.cost_each)} each vs ${r.buy_each ? moneyText(r.buy_each) : "n/a"} to buy` : "requested" }],
          d.crafts, { id: "shopcrafts" })),
        d.missing_recipes.length ? h("p", { class: "error" }, "Unknown recipes skipped: " + d.missing_recipes.join(", ")) : null,
        h("p", { class: "note" }, d.notes.join(" · ")));
    } catch (e) { out.replaceChildren(errorBox(e)); }
  }
  const add = () => { const rid = +pick.value; if (!rid) return; const n = Math.max(1, +qty.value || 1);
    const ex = list.find((w) => w.rid === rid); if (ex) ex.n += n; else list.push({ rid, n }); paintList(true); compute(); };
  craftChk.addEventListener("change", () => { saveServer(); compute(); });
  heldChk.addEventListener("change", compute);
  paintList(false); compute();
  return h("div", { class: "grid" },
    filterBar(h("label", {}, "Recipe", pick), h("label", {}, "Times", qty), h("button", { class: "primary", onclick: add }, "Add"),
      h("label", { class: "fd-row gap-6 ai-c as-end" }, craftChk, "Craft materials myself when cheaper"),
      h("label", { class: "fd-row gap-6 ai-c as-end", title: "Bags and bank of your characters at this house" }, heldChk, "Use what I hold"),
      h("button", { onclick: () => { list = []; paintList(true); compute(); } }, "Clear")),
    card("Planned crafts", listEl), out);
});

// ── My items ─────────────────────────────────────────────────────────────────
route("myitems", "My Items", async () => {
  const d = await api("/api/my-items?" + mq());
  return h("div", { class: "grid" },
    h("div", { class: "grid g3" },
      metric("Worth at today's prices", money(d.total_value), "bags, bank and your auctions, all characters"),
      metric("Change over 7 days", d.change_7d === null ? "n/a" : trend(d.change_7d), "same items, last week's prices"),
      metric(["If you sell it all", info("Each item sold the better way: on the AH after the " + pct(d.cut_rate) + " cut (deposit excluded) or to a vendor. An estimate, not a guarantee: big stacks take time to sell.")], money(d.best_total), `${d.to_auction} items to auction · ${d.to_vendor} to vendor` + (d.enchanter ? ` · ${d.to_disenchant} to disenchant` : ""))),
    h("p", { class: "note" }, "Locations recorded: " + (d.locations.join(", ") || "none yet (open bags, bank and the AH in game)")),
    card("Your items", table([
      { key: "name", label: "Item", render: (r) => h("a", { href: "#/item/" + r.item_id }, qname(r.name, r.quality, String(r.item_id))) },
      { key: "total", label: "Qty", num: true },
      { key: "unit_value", label: "Each", num: true, render: (r) => money(r.unit_value) },
      { key: "basis", label: "Valued at" },
      { key: "value", label: "Value", num: true, render: (r) => money(r.value) },
      { key: "trend_7d", label: "7d", num: true, render: (r) => trend(r.trend_7d) },
      { key: "signal", label: "Signal", render: (r) => r.signal ? h("span", { class: "sig " + r.signal }, r.signal.replace("_", " ")) : "" },
      { key: "verdict", label: "Sell where", render: (r) => !r.verdict ? "" : h("span", {
          class: "pill " + (r.verdict === "auction" ? "ok" : ""),
          title: r.verdict === "auction" ? `${moneyText(r.net_each)} each after the cut` + (r.over_vendor ? `, ${moneyText(r.over_vendor)} more than a vendor` : "")
            : r.verdict === "disenchant" ? `materials worth ~${moneyText(r.disenchant_net)} after the cut (average outcome)` : "a vendor pays at least as much as the AH after the cut" },
          r.verdict === "auction" ? "Auction" : r.verdict === "disenchant" ? "Disenchant" : "Vendor") },
      { key: "days_to_sell", label: "Days to sell*", num: true, render: (r) => r.days_to_sell ?? "" },
      { key: "where", label: "Where", sortVal: (r) => Object.keys(r.where).length, render: (r) => h("span", { class: "pii" }, Object.entries(r.where).map(([k, v]) => `${k}: ${v}`).join(" · ")) }],
      d.items, { id: "myitems", trust: true, sort: { key: "value", asc: false }, empty: "Nothing recorded yet. The addon records bags at login/logout, the bank when you open it and your auctions when you open the AH." })),
    h("p", { class: "note" }, "* Days to sell the quantity you hold, assuming you capture your share of sales (measured from your own auctions where known; otherwise assumed from the number of competing listings, 25% at most) of estimated demand (the estimate counts cancellations as sales, so it's optimistic)."));
});

// ── Inventory health: days of cover, aged stock, return per strategy ─────────
route("stockhealth", "Inventory Health", async () => {
  const d = await api("/api/inventory-health?" + mq());
  const s = d.summary;
  const dayLabel = (day) => day === null || day === undefined ? "" : new Date(day * 86400000).toLocaleDateString(undefined, { month: "short", day: "numeric" });
  const cover = (r) => r.days_of_cover_you === null ? h("span", { class: "muted", title: r.no_demand_seen ? "No sales seen on this house in the last two weeks" : "No demand estimate for this item on this house" }, r.no_demand_seen ? "no sales seen" : "n/a")
    : h("span", { class: r.overstocked ? "down" : r.demand_label === "poor" ? "muted" : "", title: `${r.days_of_cover} days at the whole house's sizing demand (${xsRateText(r.sizing_per_day, r)}, ${r.demand_label} estimate${r.demand_label === "poor" ? ": few or far-apart snapshots, treat as a rough guess" : ""})` },
        String(r.days_of_cover_you) + (r.demand_label === "poor" ? " ?" : ""));
  return h("div", { class: "grid" },
    h("div", { class: "grid g4" },
      metric(["Held, valued", info("Bags, bank, mail and your auctions on every character (latest record per place), at this house's latest daily market value or the vendor price.")], money(s.value), `${s.items} items` + (s.unvalued_items ? ` · ${s.unvalued_items} with no price` : "") + (s.held_recorded_at ? ` · bags recorded ${age(s.held_recorded_at)}` : "")),
      metric(["Overstocked", info(`More than ${d.overstock_days} days of cover at your ${pct(d.share)} share of sales.`)], money(s.overstocked_value), `${s.overstocked_items} item(s): sell down or stop buying`),
      metric(["Aged positions", info(`Flip and Craft Tracker stock held more than ${d.aged_days} days.`)], money(s.aged_cost), `${s.aged_positions} position(s) at cost · ${moneyText(s.open_cost)} open in total`),
      card(["Best strategy", info("Highest realised return per day your gold was tied up (profit ÷ gold-days), from your trackers.")],
        ...(() => {
          const best = d.strategies.filter((x) => x.roi_per_day !== null).sort((a, b) => b.roi_per_day - a.roi_per_day)[0];
          return best ? [h("div", { class: "kpi" }, best.label.split(" (")[0]), h("div", { class: "sub" }, `${pct(best.roi_per_day, 2)} a day · ${pct(best.roi)} over ${best.avg_days_held} days held`)]
            : [h("div", { class: "kpi" }, "n/a"), h("div", { class: "sub" }, "no completed trades with known holding time yet")];
        })())),
    card(["Return per strategy", info("Realised results over the last " + d.days + " days. Vendored and disenchanted: what you entered as got back, minus what those units cost.")],
      table([
        { key: "label", label: "Strategy" },
        { key: "trades", label: "Trades", num: true },
        { key: "units", label: "Units", num: true },
        { key: "cost", label: "Cost", num: true, render: (r) => r.trades ? money(r.cost) : "" },
        { key: "profit", label: "Profit", num: true, render: (r) => r.trades ? money(r.profit) : h("span", { class: "muted" }, "none") },
        { key: "roi", label: "ROI", num: true, render: (r) => r.roi === null ? "n/a" : trend(r.roi) },
        { key: "avg_days_held", label: "Days held", num: true, render: (r) => r.avg_days_held ?? "" },
        { key: "roi_per_day", label: "Per day", num: true, render: (r) => r.roi_per_day === null ? "" : pct(r.roi_per_day, 2), tip: "Profit per gold per day held" },
        { key: "wins", label: "Wins", num: true, render: (r) => r.trades ? `${r.wins}/${r.trades - r.unknown_cost}` : "" }],
        d.strategies, { id: "health.strat" })),
    card(["Aged stock", info("Your open Flip and Craft Tracker positions, oldest first. Cost is what you paid (flips) or the materials (crafts).")],
      table([
        { key: "name", label: "Item", render: (r) => h("a", { href: "#/item/" + r.item_id }, r.name || "Item " + r.item_id) },
        { key: "source", label: "From", render: (r) => r.source === "flip" ? "Flip Tracker" : "Craft Tracker" },
        { key: "qty", label: "Qty", num: true },
        { key: "on_ah", label: "On AH", num: true },
        { key: "cost", label: "Cost", num: true, render: (r) => money(r.cost) },
        { key: "days_held", label: "Days held", num: true, render: (r) => h("span", { class: r.aged ? "down" : "" }, String(r.days_held ?? "")) },
        { key: "expected_profit", label: "Expected profit (est.)", num: true, render: (r) => money(r.expected_profit) }],
        d.aged, { id: "health.aged", empty: "No open positions. The Flip and Craft Trackers fill from your auction mail and crafts (addon 0.7.0+)." })),
    card(["Days of cover", info("What you hold ÷ how many sell a day on this house (sizing demand, the low end of the estimate). The number shown is at your share of sales; hover for the whole house.")],
      table([
        { key: "name", label: "Item", render: (r) => h("a", { href: "#/item/" + r.item_id }, qname(r.name, r.quality, String(r.item_id))) },
        { key: "qty", label: "Held", num: true },
        { key: "on_ah", label: "On AH", num: true },
        { key: "value", label: "Value", num: true, render: (r) => money(r.value) },
        { key: "value_basis", label: "Valued at", render: (r) => r.value_basis === "AH" ? `AH ${dayLabel(r.price_day)}` : (r.value_basis || h("span", { class: "muted" }, "no price")) },
        { key: "sizing_per_day", label: "Sells/day (low)", num: true, render: (r) => rateCell(r.sizing_per_day, r) },
        { key: "days_of_cover_you", label: "Days of cover", num: true, sortVal: (r) => r.days_of_cover_you ?? -1, render: cover }],
        d.items, { id: "health.cover", sort: { key: "value", asc: false }, limit: 200, empty: "Nothing recorded yet. The addon records bags at login/logout, the bank when you open it and your auctions when you open the AH." }),
      xsTableCredits(d.items, d.credits)),
    h("p", { class: "note" }, d.notes.join(" · ")));
});

// ── Signal scorecard ─────────────────────────────────────────────────────────
route("scorecard", "Signal Scorecard", async () => {
  if (!state.market) return noMarket();
  const d = await api("/api/scorecard?" + mq());
  const st = { win: "ok", loss: "bad", pending: "", "no data": "" };
  return h("div", { class: "grid" },
    h("div", { class: "grid g3" },
      card(`Up after ${d.horizon_days} days`, h("div", { class: "kpi" }, d.hit_rate === null ? "n/a" : pct(d.hit_rate)), h("div", { class: "sub" }, `${d.wins} of ${d.evaluated} signals, judged at the horizon after the cut` + (d.hindsight_rate == null ? "" : ` (hindsight best: ${pct(d.hindsight_rate)}, optimistic)`))),
      card(`Median return after ${d.horizon_days} days`, h("div", { class: "kpi" }, d.median_return === null ? "n/a" : trend(d.median_return)), h("div", { class: "sub" }, `after the ${pct(d.cut_rate)} cut`)),
      metric("Signals recorded", String(d.signals.length), "from the Alerts feature")),
    h("p", { class: "note" }, d.note),
    card("Recorded signals", table([
      { key: "at", label: "Signal", sortVal: (r) => r.at, render: (r) => new Date(r.at).toLocaleDateString() },
      { key: "title", label: "Item", render: (r) => h("a", { href: "#/item/" + r.item_key }, r.title) },
      { key: "entry", label: "Price then", num: true, render: (r) => money(r.entry) },
      { key: "price_at_horizon", label: `After ${d.horizon_days}d`, num: true, render: (r) => money(r.price_at_horizon) },
      { key: "best_price", label: "Best within (hindsight)", num: true, render: (r) => money(r.best_price ?? r.best_so_far) },
      { key: "return_at_horizon", label: "Return", num: true, render: (r) => r.return_at_horizon === undefined ? "" : trend(r.return_at_horizon) },
      { key: "status", label: "Result", render: (r) => h("span", { class: "pill " + (st[r.status] || "") }, r.status) }],
      d.signals, { id: "scorecard", sort: { key: "at", asc: false }, empty: "No BUY signals recorded yet. They're recorded by the Alerts feature from now on." })),
    scorecardRulesCard(),
    confCalCard(),
    undercutValidationCard(),
    externalSalesCheckCard(),
    fusionShadowCard());
});

// "Does confidence predict results?" (services/calibration.py, GET /api/confidence-calibration): High / Medium / Low rows
// scored on the replay and on your realised trades, side by side, with per-bucket verdicts. Read-only: nothing here
// changes a ranking (the opt-in adjustment is the setting opp.calibrate, realised evidence only).
const CAL_VERDICT = { well_ordered: "ok", overconfident: "bad", underconfident: "warn", not_enough: "plain" };
const CAL_ORDER = { yes: ["ok", "clearly in order"], in_order: ["plain", "in order (overlapping)"], no: ["bad", "out of order"],
  unclear: ["warn", "unclear"], not_enough: ["plain", "not enough data"] };
const CAL_LEVEL = { High: "ok", Medium: "warn", Low: "bad" };
function confCalTable(side, realised, minN) {
  const ci = (c) => c ? `${pct(c[0], 1)} to ${pct(c[1], 1)}` : "n/a";
  const range = (b) => b.lo === null ? `below ${b.hi.toFixed(2)}` : b.hi === null ? `${b.lo.toFixed(2)}+` : `${b.lo.toFixed(2)} to ${b.hi.toFixed(2)}`;
  const cols = [
    { key: "bucket", label: "Confidence", fixed: true, render: (b) => h("span", {}, h("span", { class: "pill " + (CAL_LEVEL[b.bucket] || "") }, b.bucket), h("div", { class: "sub" }, range(b))) },
    { key: "n", label: realised ? "Trades" : "Signals", num: true, render: (b) => b.n < minN ? h("span", { title: `${minN} needed for a verdict` }, `${b.n}`, h("span", { class: "sub" }, ` of ${minN}`)) : String(b.n) },
    { key: "hit_rate", label: "Made money", num: true, render: (b) => b.n ? pct(b.hit_rate) : "n/a" },
    // the mean and its 90% range in one cell (two lines), so both sides fit next to each other at 1440 px
    { key: "mean_net", label: "Mean net return (90% range)", num: true, wrap: true, render: (b) => h("span", {}, trend(b.mean_net),
      h("div", { class: "sub" }, b.n < 5 ? "too few for a range" : ci(b.net_ci90))) },
    ...(realised ? [{ key: "delivered", label: "Delivered", num: true, prio: 2, render: (b) => b.delivered == null ? "n/a" : h("span", { title: "realised profit ÷ predicted profit of the units sold" }, pct(b.delivered)) }] : []),
    { key: "verdict", label: "Verdict", wrap: true, render: (b) => { const v = side.verdicts[b.bucket] || {}; return whyChip(v.verdict || "n/a", v.reason || "", CAL_VERDICT[v.code] || "plain"); } }];
  return table(cols, side.buckets, { id: realised ? "calreal" : "calreplay" });
}
function confCalSide(side, realised, minN) {
  const sum = side.summary || {};
  const chip = (m, label) => { const s = sum[m]; if (!s) return null; const [k, t] = CAL_ORDER[s.code] || ["plain", s.code];
    return whyChip(`${label}: ${t}`, s.text + (s.steps && s.steps.length ? ` (${s.steps.join(", ")})` : ""), k); };
  const meta = realised
    ? `${side.predictions} cart prediction(s), ${side.resolved} with an outcome; ${side.without_conf} of those recorded no confidence (left out, not counted as Low).`
    : side.available ? `${side.signals} signal(s) (one per item and day; ${side.raw_signals} rule firings) over the last ${side.days} days, ${side.items} item(s).` : side.error;
  let body;
  if (!side.available) body = emptyState("The replay couldn't run.", side.error || "");
  else if (!side.signals) body = emptyState(realised ? "No realised trades with a confidence yet." : "No replayed signals.",
    realised ? "Lines added to the cart from now on record their confidence; outcomes come from your purchase and sale mail."
      : "Not enough daily history at this house for the rules to fire: the replay needs the rules' history plus the horizon.");
  else body = confCalTable(side, realised, minN);
  const dec = side.deciles_shown ? h("details", {}, h("summary", {}, "Finer bins (0.1 wide)"),
    table([{ key: "bucket", label: "Confidence" }, { key: "n", label: "n", num: true },
      { key: "hit_rate", label: "Made money", num: true, render: (b) => pct(b.hit_rate) },
      { key: "mean_net", label: "Mean net return", num: true, render: (b) => trend(b.mean_net) },
      { key: "net_ci90", label: "90% range", num: true, render: (b) => b.net_ci90 ? `${pct(b.net_ci90[0], 1)} to ${pct(b.net_ci90[1], 1)}` : "n/a" }],
    side.deciles, { id: realised ? "calrealdec" : "calreplaydec" })) : null;
  return h("section", { class: "cal-side", "aria-label": side.label, "data-cal": realised ? "realised" : "replay" },
    h("h4", { class: "mb-4" }, side.label),
    side.signals ? h("div", { class: "chip-row" }, chip("hit_rate", "Hit rate"), chip("mean_net", "Return")) : null,
    body, h("p", { class: "note" }, meta), dec);
}
function confCalCard() {
  const body = h("div", {}, loading("Checking confidence against results…"));
  const load = async () => {
    body.replaceChildren(loading("Checking confidence against results…"));
    try {
      const d = await api("/api/confidence-calibration?" + mq());
      const c = d.calibration || {};
      body.replaceChildren(
        h("p", { class: "note" }, `Do rows the app rates High do better than Medium and Low? Scored ${d.horizon_days} day(s) after the signal, after the AH cut. `
          + `A verdict needs ${d.min_replay} replayed signals or ${d.min_realised} realised trades per bucket; below that the numbers show and nothing is claimed.`),
        h("div", { class: "grid g2 cal-grid" }, confCalSide(d.replay, false, d.min_replay), confCalSide(d.realised, true, d.min_realised)),
        h("p", { class: "note", "data-cal-adjust": c.enabled ? "on" : "off" },
          `Adjusting confidence from these results is opt-in (setting ${c.setting}): ${c.enabled ? "on" : "off"}. `
          + (c.eligible ? `Your realised trades are enough to adjust: ${c.reason}.` : `Not enough realised trades to adjust: ${c.reason}.`)
          + " It never uses the replay, never raises a confidence, and every adjusted row says so."),
        h("p", { class: "note" }, ...(d.notes || []).map((n) => h("span", {}, "· " + n + " "))));
    } catch (e) {
      body.replaceChildren(errorBox(e), h("button", { onclick: load }, "Try again"));
    }
  };
  load();
  return card(["Does confidence predict results?", info("Each recommendation carries a confidence (High 0.70+, Medium 0.40+, Low below). This checks whether higher-confidence rows actually made more money: on a replay of past daily prices (rough) and on your own trades from the cart. Confidence rates the data behind a price; it never promises a profit.")], body);
}

// Scorecard v2: per rule, after fees, against a random pick from the same pool (flipping/scorecard.py)
function scorecardRulesCard() {
  const body = h("div", {}, loading("Scoring rules…"));
  (async () => {
    try {
      const d = await api("/api/scorecard/rules?" + mq());
      const ci = (c) => c ? `${pct(c[0], 1)} to ${pct(c[1], 1)}` : "n/a";
      const vcls = { loses: "bad", worse_than_random: "warn", beats_random: "ok", profitable: "ok" };
      const cols = [
        { key: "value", label: "Rule / tag", render: (r) => r.dimension === "rule" ? h("strong", {}, r.value) : `${r.dimension}: ${r.value}` },
        { key: "n", label: "Signals", num: true },
        { key: "hit_rate", label: "Hit rate", num: true, render: (r) => pct(r.hit_rate) },
        { key: "mean_net", label: "Net return", num: true, render: (r) => r.mean_net === null ? "n/a" : trend(r.mean_net) },
        { key: "net_ci90", label: "90% range", prio: 2, render: (r) => r.n < 5 ? "too few" : ci(r.net_ci90) },
        { key: "mean_baseline", label: "Random pick", num: true, prio: 2, render: (r) => r.mean_baseline === null ? "n/a" : trend(r.mean_baseline) },
        { key: "mean_excess", label: "vs random", num: true, render: (r) => r.mean_excess === null ? "n/a" : trend(r.mean_excess) },
        { key: "verdict", label: "Verdict", wrap: true, render: (r) => h("span", { class: "pill pill-wrap " + (vcls[r.verdict_code] || "") }, r.demoted ? "demoted: " + r.verdict : r.verdict) }];
      const dem = Object.values(d.demoted || {});
      const hist = d.history || {};
      const side = (x) => x ? `${x.n} signal(s), net ${x.mean_net === null ? "n/a" : pct(x.mean_net, 1)}` : "none";
      const pcols = [
        { key: "rule", label: "Rule", render: (r) => h("strong", {}, r.rule) },
        { key: "source", label: "Scored on", render: (r) => h("span", { class: "pill " + (r.source === "live" ? "ok" : "warn"), title: r.source === "live" ? "Your recorded BUY signals" : `Simulated on past daily prices: switches to your recorded signals at ${d.min_signals} (${r.live_needed} more needed)` }, r.source_label) },
        ...cols.slice(1),
        { key: "live_signals", label: "Recorded | replayed", wrap: true, prio: 3, render: (r) => h("span", { class: "sub" }, `${side(r.live)} | ${side(r.replay)}`) }];
      body.replaceChildren(
        h("h4", { class: "mb-4" }, "Per rule (primary result)"),
        table(pcols, d.primary || [], { id: "scprimary", empty: `No rule has signals yet: no data. Daily prices at this house: ${hist.days || 0} day(s) over ${hist.span_days || 0}; the replay needs ${hist.replay_needs_days || "?"}+ days (most rules more: 7 to 30 days of history plus the ${d.horizon_days}-day horizon)${hist.replay_in_days ? `, so about ${hist.replay_in_days} more day(s)` : ""}.` }),
        h("p", { class: "note" }, `Each rule is scored on your own recorded signals once it has ${d.min_signals}+ of them; until then on the walk-forward replay over past daily prices (simulated, rough), with its sample size. Daily prices here: ${hist.days || 0} day(s).`),
        h("p", { class: "note" }, `${d.evaluated} recorded signal(s) older than ${d.horizon_days} days scored (${d.pending} still pending), after the ${pct(d.cut_rate)} cut`
          + `${d.evaluated ? `; the deposit you paid was known for ${d.deposit_known}` : ""}. A verdict needs ${d.min_signals}+ signals.`),
        dem.length ? h("p", { class: "note warn" }, "Demoted (ranked last and hidden on the Flipping page, no alerts): "
          + dem.map((x) => `${x.dimension} ${x.value} (${x.n} signals, ${x.source}, net ${pct(x.mean_net, 1)})`).join("; ")) : null,
        h("h4", { style: { margin: "8px 0 4px" } }, "Recorded signals"),
        table(cols, d.rules, { id: "scrules", empty: "No recorded BUY signals old enough to score yet." }),
        h("h4", { class: "m-h4" }, `Replay of the last ${d.replay_days || 0} days (simulated, rough)`),
        table(cols, d.replay, { id: "screplay", empty: "Not enough daily history at this house to replay the rules." }),
        h("p", { class: "note" }, ...d.notes.map((n) => h("span", {}, "· " + n + " "))));
    } catch (e) { body.replaceChildren(errorBox(e)); }
  })();
  return card(["Which rules make gold (Scorecard v2)", info("Each rule's signals scored after the AH cut (and the deposit you paid, when known), and compared with picking a random item of similar price at the same house on the same days.")], body);
}

// Capital-time ranking (flipping/capital.py): profit per gold per day, quarter-Kelly sizes, test buys.
function capitalTable(r, extraCols = [], trustRow = null) {
  const e = r.estimate || {};
  const g = r.gold_snapshot || {};
  return h("div", {},
    figs([["Bankroll" + (r.bankroll_source === "entered" ? " (entered)" : " (gold snapshot)"), r.bankroll ? money(r.bankroll) : noData("No gold snapshot and nothing entered", "unknown"),
        r.bankroll_source === "entered" ? (g.copper ? `snapshot: ${moneyText(g.copper)}` : "") : (g.observed_at ? `${g.characters} character(s), oldest ${age(g.observed_at)}` : g.note || "")],
      [`Win probability (${e.p_basis})`, pct(e.p), e.p_label], [`Loss on a losing trade (${e.loss_basis})`, pct(e.loss), e.loss_label],
      ["Suggested spend", money(r.spent), `expected profit ${moneyText(r.expected_profit)} (estimate) · caps ${pct(r.max_item_pct)}/item, ${pct(r.max_group_pct)}/group`]]),
    table([
      { key: "name", label: "Item", render: (x) => h("span", {}, x.name || x.key, x.direction ? h("span", { class: "sub" }, " " + x.direction) : "",
          x.test_buy ? h("span", { class: "pill warn", title: x.test_reason }, " test buy") : "") },
      ...extraCols,
      { key: "profit_per_gold_day", label: "Profit / gold / day", num: true, sortVal: (x) => x.profit_per_gold_day ?? -1e9, render: (x) => x.profit_per_gold_day === null ? h("span", { class: "sub", title: "no days-to-sell estimate" }, "speed unknown") : pct(x.profit_per_gold_day, 1) },
      { key: "roi", label: "Return (b)", num: true, render: (x) => pct(x.roi) },
      { key: "days", label: "Days to sell*", num: true, render: (x) => x.days ?? "n/a" },
      { key: "edge", label: "Edge", num: true, render: (x) => x.edge === null ? "n/a" : h("span", { class: x.edge > 0 ? "up" : "down", title: "p x b - (1 - p) x a" }, pct(x.edge, 1)) },
      { key: "kelly_used", label: "¼-Kelly", num: true, render: (x) => h("span", { title: `full Kelly ${pct(x.kelly_full, 1)} of the bankroll` }, pct(x.kelly_used, 1)) },
      { key: "group_label", label: "Group" },
      { key: "suggested_units", label: "Buy", num: true, render: (x) => h("strong", { title: x.full_units ? `up to ${x.full_units} once it sells` : "" }, `${x.suggested_units} of ${x.units}`) },
      { key: "suggested_cost", label: "Cost", num: true, render: (x) => money(x.suggested_cost) },
      { key: "limited_by", label: "Limited by" }], r.rows, { id: "capitalrank", trust: trustRow ? { row: trustRow } : true, sort: { key: "profit_per_gold_day", asc: false }, empty: "Nothing to rank." }),
    r.left_out ? h("p", { class: "note" }, r.left_out) : null,
    h("p", { class: "note" }, ...r.notes.map((n) => h("span", {}, "· " + n + " "))));
}

function capitalRankCard(getStrategy) {
  const cfg = store.get("capitalrank", { source: "flips", bankroll: "", item: 10, group: 30 });
  const src = h("select", {}, [["flips", "Flipping opportunities"], ["cross", "Neutral ⇄ Faction flips"]].map(([v, l]) => h("option", { value: v, selected: v === cfg.source }, l)));
  const bank = h("input", { type: "text", placeholder: "from gold snapshot", value: cfg.bankroll, class: "w-130" });
  const item = h("input", { type: "number", min: 1, max: 100, value: cfg.item, class: "w-60" });
  const group = h("input", { type: "number", min: 1, max: 100, value: cfg.group, class: "w-60" });
  const demoted = h("input", { type: "checkbox" });
  const body = h("div", {}, h("p", { class: "note" }, "Ranks by profit per gold per day and sizes each buy with a quarter of the Kelly fraction, capped per item and per item group. Press Rank."));
  async function run(e) {
    if (e) e.preventDefault();
    store.set("capitalrank", { source: src.value, bankroll: bank.value, item: +item.value || 10, group: +group.value || 30 });
    body.replaceChildren(loading("Ranking…"));
    try {
      const b = bank.value.trim() ? parseMoney(bank.value) : "";
      const r = await api("/api/capital-rank?" + mq(`&source=${src.value}&strategy=${getStrategy()}&bankroll=${b || ""}&item_pct=${Math.min(100, Math.max(1, +item.value || 10)) / 100}&group_pct=${Math.min(100, Math.max(1, +group.value || 30)) / 100}${demoted.checked ? "&demoted=1&check=1" : ""}`));
      body.replaceChildren(capitalTable(r));
    } catch (err) { body.replaceChildren(errorBox(err)); }
  }
  return card(["Rank by gold per day (¼-Kelly sizing)", info("Profit per gold per day = expected profit ÷ (gold tied up × days to sell): fast small margins can beat slow big ones. Sizes use your liquid gold (latest gold snapshot) unless you enter a bankroll. The win probability comes from your own Flip Tracker history; with too little history a stated conservative default is used and every buy becomes a small test buy.")],
    h("form", { class: "inline", onsubmit: run }, h("label", {}, "From ", src), h("label", {}, "Bankroll ", bank), h("label", {}, "Max per item % ", item),
      h("label", {}, "Max per group % ", group), h("label", { title: "Include rows from demoted rules (Flipping) or with returns over 300% (Neutral/Faction)" }, demoted, " include demoted / suspect"),
      h("button", { class: "primary" }, "Rank")), body);
}

function craftCapitalSection(p) {
  const body = h("div");
  const btn = h("button", { title: "Rank these crafts by profit per gold per day and size them with quarter-Kelly", onclick: async () => {
    body.replaceChildren(loading());
    try {
      const r = await post("/api/capital-rank/crafts", { crafts: p.crafts.map((c) => ({ recipe_id: c.recipe_id, name: c.name, crafts: c.crafts, cost: c.cost, profit: c.profit, output_item: c.output_item, days_to_sell: c.days_to_sell })) });
      body.replaceChildren(capitalTable(r, [], (x) => p.crafts.find((c) => String(c.recipe_id) === String(x.key)) || x));
    } catch (e) { body.replaceChildren(errorBox(e)); }
  } }, "Rank by gold per day (¼-Kelly)");
  return h("div", { class: "mt-8" }, btn, body);
}

// ── Settings cards: notifications, remote view, streamer mode ───────────────
function notifyCard() {
  const body = h("div", {}, loading());
  (async () => {
    const c = await api("/api/alert-settings");
    const chk = (k, label) => h("label", { class: "fd-row gap-6 ai-c flex my-4" },
      h("input", { type: "checkbox", checked: c[k], "data-setting": k, onchange: (e) => { const el = e.target;
        saveControl(() => post("/api/alert-settings", { [k]: el.checked }), { what: label, ok: (r) => { el.checked = !!r[k]; toast("Saved."); },
          set: (v) => { el.checked = !!v; }, prev: !el.checked, reload: async () => (await api("/api/alert-settings"))[k] }); } }), label);
    const minp = h("input", { type: "text", value: fmtGold(c.min_profit), style: { width: "90px" }, "data-setting": "min_profit", onchange: (e) => {
      const prev = c.min_profit;
      saveControl(() => post("/api/alert-settings", { min_profit: e.target.value }), { what: "minimum profit",
        ok: (r) => { c.min_profit = r.min_profit; minp.value = fmtGold(r.min_profit); toast("Saved."); },
        set: (v) => { minp.value = fmtGold(v); }, prev, reload: async () => (await api("/api/alert-settings")).min_profit }); } });
    body.replaceChildren(chk("enabled", "Look for deals after each scan"), chk("mac", "Desktop notification (Mac or Windows)"),
      chk("discord", c.discord_configured ? "Discord message (webhook saved)" : "Discord message (add the webhook URL under API keys)"),
      chk("buy_signals", "BUY signals"), chk("price_alerts", "My price alerts"), chk("vendor_flips", "Vendor flips"),
      chk("undercuts", "My auctions undercut (once per auction each time it happens)"),
      h("label", { class: "flex gap-6 ai-c" }, "Minimum vendor-flip profit", minp),
      h("button", { onclick: async () => { try { const r = await post("/api/deals/test", {}); toast([r.sent.length ? "Sent to: " + r.sent.join(", ") + "." : "", (r.failed || []).join(". "), !r.sent.length && !(r.failed || []).length ? "Nothing sent — enable a channel first." : ""].filter(Boolean).join(" ")); }
        catch (e) { toast("Test not sent: " + e.message); } } }, "Send a test"));
  })().catch((e) => body.replaceChildren(errorBox(e)));
  return card(["Notifications", info("Each deal is announced once. Discord: in your server, Channel settings → Integrations → Webhooks → New webhook → Copy URL, then paste it under API keys.")], body);
}
function remoteCard() {
  const body = h("div", {}, loading());
  async function paint(r, pin) {
    body.replaceChildren(
      h("p", {}, r.enabled ? (r.running ? h("span", { class: "pill ok" }, "On") : h("span", { class: "pill bad" }, "Couldn't start (port in use?)")) : h("span", { class: "pill" }, "Off"),
        r.enabled && r.url ? [" Open ", h("strong", {}, r.url), " on your phone or tablet (same Wi-Fi)."] : ""),
      pin ? h("p", {}, "PIN: ", h("strong", { style: { fontSize: "20px", letterSpacing: ".2em" } }, pin), h("span", { class: "note" }, "  — shown only now; pair each device with it" + (r.pin_expires_at ? " before " + new Date(r.pin_expires_at).toLocaleTimeString() : "") + ".")) : null,
      r.enabled && !pin && !r.pin_active ? h("p", { class: "note" }, "The PIN has expired (paired devices stay paired). Make a new PIN to pair another device.") : null,
      r.bind_note ? h("p", { class: "note warn" }, r.bind_note) : null,
      r.enabled ? h("p", { class: "note" }, `${r.paired_devices} device(s) paired. Remote devices can only look, never change anything.`) : null,
      r.warning ? h("p", { class: "note warn" }, r.warning) : null,
      h("div", { class: "row gap-8" },
        h("button", { class: r.enabled ? "" : "primary", onclick: () => change({ enabled: !r.enabled }, r.enabled ? "turn off" : "turn on") }, r.enabled ? "Turn off" : "Turn on"),
        r.enabled ? h("button", { onclick: () => change({ enabled: true, new_pin: true }, "new PIN") }, "New PIN (unpairs devices)") : null));
  }
  // a failed change says so and shows what the server has now (GB-037)
  const change = (payload, what) => saveControl(() => post("/api/remote", payload), { what, ok: (x) => paint(x, x.pin),
    set: (x) => x && paint(x), reload: () => api("/api/remote") });
  api("/api/remote").then((r) => paint(r)).catch((e) => body.replaceChildren(errorBox(e)));
  return card(["Remote view", info("A read-only copy of the dashboard for other devices on your home network. Your computer's firewall may ask once whether Gold Intel (or Python) can accept incoming connections: allow it for private networks.")], body);
}
function streamerCard() {
  const c = h("input", { type: "checkbox", checked: !!store.get("streamer", false), onchange: (e) => { store.set("streamer", e.target.checked); applyStreamer(); } });
  return card(["Streamer mode", info("Blurs gold amounts, character names and folder paths so you can share your screen. Hover to peek.")],
    h("label", { class: "flex gap-6 ai-c" }, c, "Blur gold amounts and names"));
}

// ── 12b. Gold Guides ─────────────────────────────────────────────────────────
const GUIDE_CATS = { farming: "Farming", dungeon: "Dungeon farm", gathering: "Gathering", fishing: "Fishing", crafting: "Crafting",
  flipping: "Flipping", auction_house: "Auction House", vendor_flip: "Vendor flip", strategy: "Strategy", warning: "Warning" };
const GUIDE_STATUS = { active: ["ok", "Active"], caution: ["warn", "Caution"], exploit_banned: ["bad", "Exploit · accounts suspended"],
  nerfed: ["warn", "Nerfed"], unreviewed: ["", "New · not reviewed"] };
const APP_LINKS = { routes: "Farming → Routes", farming: "Farming → Rankings", crafting: "Crafting → Profits", flips: "Flips", auction: "Market Scanner", ledger: "Gold & P&L" };

route("guides", "Gold Guides", async () => {
  const gf = store.get("guides.filters", { q: "", cat: "", state: "", char: "" });
  const q = h("input", { type: "text", placeholder: "Search titles, creators, summaries", value: gf.q, class: "w-240" });
  const cat = h("select", {}, h("option", { value: "" }, "All topics"), Object.entries(GUIDE_CATS).map(([v, l]) => h("option", { value: v, selected: v === gf.cat }, l)));
  const stateSel = h("select", {}, [["", "All (not hidden)"], ["new", "New"], ["saved", "Saved"], ["tried", "Tried"], ["hidden", "Hidden"]].map(([v, l]) => h("option", { value: v, selected: v === gf.state }, l)));
  const charSel = await charSelect("guides.char", true);
  charSel.firstChild.textContent = "Any level";
  const list = h("div", { class: "grid" }, loading());
  const side = h("div", { class: "grid" });
  let data = null;

  async function load() {
    store.set("guides.filters", { q: q.value, cat: cat.value, state: stateSel.value });
    store.set("guides.char", charSel.value);
    const c = (state.chars || []).find((x) => String(x.character_id) === charSel.value);
    const qs = new URLSearchParams({ q: q.value, category: cat.value, state: stateSel.value, level: c && c.level ? c.level : "", hidden: stateSel.value === "hidden" ? "1" : "" });
    try { data = await api("/api/guides?" + qs + "&" + mq()); } catch (e) { list.replaceChildren(errorBox(e)); return; }
    list.replaceChildren(...(data.guides.length ? data.guides.map(guideCard) : [emptyPanel("No guides match. New videos from followed channels arrive automatically.")]));
    paintSide();
  }

  async function setState(g, body) {
    try { await post("/api/guides/state", { guide_id: g.guide_id, ...body }); toast("Saved."); load(); } catch (e) { toast(e.message); }
  }

  function guideCard(g) {
    const [scls, slabel] = GUIDE_STATUS[g.status] || ["", g.status];
    const check = h("div");
    const notes = h("textarea", { rows: 2, style: { width: "100%", display: g.user_notes ? "" : "none", marginTop: "8px" }, placeholder: "Your notes (saved when you click away)",
      onchange: () => setState(g, { notes: notes.value }) }, g.user_notes || "");
    const level = g.level_min || g.level_max ? `Level ${g.level_min ?? "?"}${g.level_max && g.level_max !== g.level_min ? "–" + g.level_max : ""}` : null;
    const d = g.details || {};
    return h("div", { class: "card guide" + (g.status === "exploit_banned" ? " danger" : "") },
      h("div", { class: "row between gap-10 ai-start" },
        h("div", {},
          h("a", { href: g.url, target: "_blank", rel: "noopener", class: "guide-title" }, g.title),
          h("div", { class: "sub" }, [g.creator || "you added", g.published_at ? new Date(g.published_at).toLocaleDateString() : null, g.kind].filter(Boolean).join(" · "))),
        h("div", { class: "row gap-6 wrap end" },
          g.category ? h("span", { class: "pill" }, GUIDE_CATS[g.category] || g.category) : null,
          level ? h("span", { class: "pill" }, level) : null,
          h("span", { class: "pill " + scls }, slabel),
          g.user_state !== "new" ? h("span", { class: "pill ok" }, g.user_state) : null)),
      g.claimed_gph ? h("p", { class: "note" }, h("strong", {}, `Creator's claim: ~${Math.round(g.claimed_gph / 10000)}g/hour`), g.claim_note ? ` (${g.claim_note.replace(/^creator's claim:?\s*/i, "")})` : "", g.user_gph ? ` · You measured: ${moneyText(g.user_gph)}/hour` : "") : (g.user_gph ? h("p", { class: "note" }, `You measured: ${moneyText(g.user_gph)}/hour`) : null),
      g.summary ? h("p", {}, g.summary) : null,
      g.how_to_check ? h("p", { class: "note" }, "Check it here: ", g.how_to_check) : null,
      (d.links || []).length ? h("div", { class: "row gap-6 wrap" }, ...d.links.map((l) => h("a", { class: "pill", href: "#/" + l }, APP_LINKS[l] || l))) : null,
      h("div", { class: "row gap-6 mt-8 wrap" },
        (d.items || []).length || (d.zones || []).length || d.check ? h("button", { class: "primary", onclick: () => runCheck(g, check) }, "Check with my data") : null,
        h("button", { onclick: () => setState(g, { state: g.user_state === "saved" ? "new" : "saved" }) }, g.user_state === "saved" ? "Unsave" : "Save"),
        h("button", { onclick: async () => {
          const v = await askBox("I tried it: " + (g.title || "this guide"), [{ key: "gph", label: "What did it make you per hour? (optional)", value: g.user_gph ? moneyText(g.user_gph) : "", placeholder: "e.g. 35g",
            hint: "Leave empty to skip.", check: (x) => !String(x).trim() || parseMoney(String(x).replace(/\s*\/\s*h(our)?$/i, "")) ? null : "Couldn't read that amount. Use e.g. 35g or 12g 50s." }], "Save");
          if (v === null) return;
          const t = v.gph.trim(); setState(g, { state: "tried", ...(t ? { user_gph: t } : {}) }); } }, "I tried it"),
        h("button", { onclick: () => { notes.style.display = notes.style.display === "none" ? "" : "none"; } }, "Notes"),
        h("button", { onclick: () => setState(g, { state: g.user_state === "hidden" ? "new" : "hidden" }) }, g.user_state === "hidden" ? "Unhide" : "Hide"),
        g.origin === "feed" && g.status === "unreviewed" ? h("button", { onclick: () => setState(g, { status: "active" }) }, "Mark reviewed") : null,
        g.status !== "exploit_banned" ? h("button", { title: "Flag as a bug/exploit farm (ban risk)", onclick: () => setState(g, { status: "exploit_banned" }) }, "Flag exploit") : null),
      notes, check);
  }

  async function runCheck(g, el) {
    el.replaceChildren(loading("Checking your market…"));
    try {
      const c = await api(`/api/guides/check?id=${encodeURIComponent(g.guide_id)}&${mq()}`);
      const parts = [];
      if (c.items.length) parts.push(h("h4", {}, "Items in this guide — your market now"), table([
        { key: "name", label: "Item", render: (r) => r.found ? h("a", { href: "#/item/" + r.item_id }, qname(r.name, r.quality, String(r.item_id))) : h("span", { class: "muted" }, `${r.name} (not seen yet)`) },
        { key: "market_value", label: "AH now", num: true, render: (r) => r.found ? (r.market_value ? money(r.market_value) : "n/a") : "" },
        { key: "median_30d", label: "30-day median", num: true, render: (r) => r.median_30d ? money(r.median_30d) : "n/a" },
        { key: "net_after_cut", label: `After ${pct(c.cut_rate)} cut`, num: true, render: (r) => r.net_after_cut ? money(r.net_after_cut) : "n/a" },
        { key: "vendor_sell", label: "Vendor pays", num: true, render: (r) => r.vendor_sell ? money(r.vendor_sell) : "n/a" },
        { key: "trend_7d", label: "7-day trend", num: true, render: (r) => r.trend_7d === null || r.trend_7d === undefined ? "n/a" : pct(r.trend_7d) },
        { key: "demand_per_day", label: "Sells/day", num: true, render: (r) => rateCell(r.demand_per_day, r) },
        { key: "observed_at", label: "Data", render: (r) => r.observed_at ? fresh(r.observed_at) : "" }], c.items, { id: "gcheck" }), xsTableCredits(c.items, c.credits));
      if (c.zones.length) parts.push(h("p", { class: "note" }, "Zones: ", ...c.zones.flatMap((z, i) => [i ? ", " : "",
        z.map_id ? h("a", { href: "#/routes", onclick: () => store.set("route.map", String(z.map_id)) }, z.name + " (open in Farming Routes)") : z.name,
        z.your_sessions ? ` · ${z.your_sessions} of your sessions` : ""])));
      if (c.claimed_gph || c.your_result) parts.push(h("p", { class: "note" },
        c.claimed_gph ? `Claimed ~${Math.round(c.claimed_gph / 10000)}g/h` : "", c.claimed_gph && c.your_result ? " vs " : "",
        c.your_result ? `your recorded sessions there: ${moneyText(c.your_result.median_gph)}/h (median of ${c.your_result.sessions})` : (c.claimed_gph ? " · no sessions of yours there yet — /gi start in game to measure it" : "")));
      if (c.vendor_flips) parts.push(h("h4", {}, "Vendor items that beat the AH right now"), table([
        { key: "name", label: "Item", render: (r) => h("a", { href: "#/item/" + r.item_id }, r.name || "item " + r.item_id) },
        { key: "vendor_price", label: "Vendor price", num: true, render: (r) => money(r.vendor_price) },
        { key: "ah_value", label: "AH value", num: true, render: (r) => money(r.ah_value) },
        { key: "basis", label: "Basis" },
        { key: "profit_per_unit", label: "Profit/unit after cut", num: true, render: (r) => money(r.profit_per_unit) },
        { key: "roi", label: "ROI", num: true, render: (r) => r.roi === null ? "n/a" : pct(r.roi) },
        { key: "demand_per_day", label: "Sells/day", num: true, render: (r) => rateCell(r.demand_per_day, r) }],
        c.vendor_flips, { id: "vflips", sort: { key: "profit_per_unit", asc: false }, empty: "No vendor item currently sells on your AH for more than it costs (needs vendor prices from the addon or Everloot, and AH prices)." }),
        xsTableCredits(c.vendor_flips, c.credits));
      if (!parts.length) parts.push(h("p", { class: "note" }, "Nothing in this guide can be checked automatically yet."));
      parts.push(h("p", { class: "note" }, "* Demand is an upper-bound estimate (see Reading the numbers)."));
      el.replaceChildren(h("div", { class: "card mt-8" }, ...parts));
    } catch (e) { el.replaceChildren(errorBox(e)); }
  }

  function paintSide() {
    const followUrl = h("input", { type: "text", placeholder: "Paste a YouTube channel or video link", class: "w-full", "aria-label": "Channel or video link to follow" });
    const msg = h("div", { class: "note" });
    const follow = async (e) => {
      e.preventDefault(); msg.textContent = "Looking up the channel…";
      try { const s = await post("/api/guides/follow", { url: followUrl.value }); msg.textContent = `Following ${s.name}. New videos appear within a minute.`; followUrl.value = ""; setTimeout(load, 1500); }
      catch (err) { msg.textContent = err.message; }
    };
    const toggle = async (src, on) => { try { await post("/api/guides/follow", { source_key: src.source_key, follow: on }); load(); } catch (e) { toast(e.message); } };
    const yt = data.sources.filter((s) => s.platform === "youtube");
    const followed = yt.filter((s) => s.follow), suggested = yt.filter((s) => !s.follow);
    const f = data.feed;
    side.replaceChildren(
      card(["Channels you follow", info("Gold Intel checks each followed channel's public YouTube feed every few hours and adds new WoW Forever gold videos here, marked “New · not reviewed”. Only the title, link, date and a short excerpt of the description are kept.")],
        h("form", { onsubmit: follow }, followUrl, h("div", { class: "row mt-6 gap-6" }, h("button", { class: "primary" }, "Follow"),
          h("button", { type: "button", onclick: async () => { try { await post("/api/guides/refresh", {}); toast("Checking for new videos…"); setTimeout(load, 8000); } catch (e) { toast(e.message); } } }, "Check now"))), msg,
        ...followed.map((s) => h("div", { class: "row between my-4 gap-6" },
          h("span", { title: s.last_error || "" }, s.name, s.last_error ? h("span", { class: "pill bad ml-6" }, "error") : null),
          h("button", { onclick: () => toggle(s, false) }, "Unfollow"))),
        f ? h("p", { class: "note" }, `Last check ${age(f.at)}: ${f.added} new video(s) from ${f.channels_checked} channel(s)${f.search_enabled ? ` and ${f.searches} YouTube search(es)` : ""}.`) : h("p", { class: "note" }, "First check runs about a minute after Gold Intel starts."),
        f && !f.search_enabled ? h("p", { class: "note" }, "Optional: add a free YouTube Data API key in Settings → API keys to also search all of YouTube for new WoW Forever gold videos.") : null),
      suggested.length ? card(["Suggested channels", info("Found by YouTube search; not followed until you choose.")],
        ...suggested.slice(0, 15).map((s) => h("div", { class: "row between my-4" }, h("a", { href: s.url, target: "_blank" }, s.name), h("button", { onclick: () => toggle(s, true) }, "Follow")))) : null,
      card(["Add a guide yourself"], addLinkForm()),
      h("p", { class: "note" }, data.about || ""));
  }

  function addLinkForm() {
    const url = h("input", { type: "text", placeholder: "https://… (video or article)", class: "w-full", "aria-label": "Guide address (video or article)" });
    const title = h("input", { type: "text", placeholder: "Title (optional)", class: "w-full mt-6", "aria-label": "Guide title (optional)" });
    return h("form", { onsubmit: async (e) => { e.preventDefault(); try { const g = await post("/api/guides/link", { url: url.value, title: title.value }); url.value = title.value = ""; toast(g.already ? `Already in your guides: “${g.title}” (it's in Saved).` : "Added to Saved."); load(); } catch (err) { toast(err.message); } } },
      url, title, h("button", { class: "primary mt-6" }, "Add"));
  }

  [cat, stateSel, charSel].forEach((x) => x.addEventListener("change", load));
  let t; q.addEventListener("input", () => { clearTimeout(t); t = setTimeout(load, 300); });
  load();
  return h("div", { class: "grid" },
    filterBar(h("label", {}, "Search", q), h("label", {}, "Topic", cat), h("label", {}, "For character", charSel), h("label", {}, "Show", stateSel)),
    h("p", { class: "note" }, "Gold-making guides from WoW Forever creators, with a one-click check against your own market. Summaries are ours (from titles, descriptions and chapters) — watch the original for the full method. Gold-per-hour figures are the creator's claims until you measure them yourself."),
    h("div", { class: "guides-layout" }, list, side));
});

// ── 13. Settings ─────────────────────────────────────────────────────────────
function aiCard(settings) {
  const cfg = settings.llm || { provider: "none" };
  const prov = h("select", { "aria-label": "AI provider" }, [["none", "None (rule-based answers)"], ["ollama", "Ollama (free, runs on this computer)"],
    ["anthropic", "Claude (Anthropic API key)"], ["openai", "OpenAI-compatible (API key)"]]
    .map(([v, l]) => h("option", { value: v, selected: v === cfg.provider }, l)));
  const model = h("input", { type: "text", list: "ollama-models", "aria-label": "Model name", placeholder: "qwen3:8b", value: cfg.model || "", class: "w-200" });
  const list = h("datalist", { id: "ollama-models" });
  const status = h("div", { class: "note" }, "Checking…");
  async function check() {
    try {
      const st = await api("/api/advisor/status");
      list.replaceChildren(...(st.installed_models || []).map((m) => h("option", { value: m })));
      const pill = h("span", { class: "pill " + (st.ready ? "ok" : "bad") }, st.ready ? "ready" : "not ready");
      const extra = st.provider === "ollama" && st.running ? ` · installed: ${(st.installed_models || []).join(", ") || "none"}` : "";
      const rec = st.provider === "ollama" && st.recommended_model && st.recommended_model !== st.model
        ? h("div", {}, `This computer has ${st.memory_gb} GB of memory, enough for ${st.recommended_model}, which gives noticeably more accurate advice. `,
            (st.installed_models || []).some((m) => m.startsWith(st.recommended_model)) ? "It's installed — choose it above and Save."
              : h("span", {}, "Run ", h("code", {}, "ollama pull " + st.recommended_model), " in Terminal, then choose it above and Save."))
        : null;
      status.replaceChildren(pill, " ", `${st.provider}${st.model ? " · " + st.model : ""}${extra}`, st.note ? h("div", {}, st.note) : null, rec);
    } catch (e) { status.textContent = e.message; }
  }
  async function save(e) {
    e.preventDefault();
    try { await post("/api/settings", { llm: { provider: prov.value, model: model.value.trim() || null } }); status.textContent = "Saved."; check(); }
    catch (err) { status.textContent = err.message; }
  }
  check();
  // Privacy (GI-086): what a cloud provider receives, a switch to turn cloud providers off, and a purge of
  // the other players' names older versions kept from auction mail.
  const priv = h("div", { class: "note" });
  async function paintPrivacy(p) {
    try { p = p || await api("/api/privacy"); } catch (e) { priv.textContent = e.message; return; }
    const allow = h("input", { type: "checkbox", checked: p.cloud_llm_allowed, disabled: p.cloud_llm_forced_off,
      onchange: () => saveControl(() => post("/api/settings", { "privacy.cloud_llm": allow.checked }), { what: "cloud AI switch",
        ok: () => { paintPrivacy(); check(); }, set: (x) => paintPrivacy(x || { ...p }), reload: () => api("/api/privacy") }) });
    priv.replaceChildren(
      h("p", {}, p.disclosure),
      h("label", { class: "flex gap-6 ai-c" }, allow,
        p.cloud_llm_forced_off ? "Cloud AI providers are turned off on this computer (GOLDINTEL_NO_CLOUD_LLM=1)" : "Allow cloud AI providers (Claude, OpenAI-compatible services)"),
      p.stored_player_names ? h("p", {}, `${p.stored_player_names} auction mail(s) from older versions still hold other players' names. `,
        h("button", { type: "button", onclick: () => saveControl(() => post("/api/privacy/purge-names", {}), { what: "forget names",
          ok: (x) => paintPrivacy(x), set: (x) => paintPrivacy(x || p), reload: () => api("/api/privacy") }) }, "Forget them"),
        " They are replaced by a keyed code that can't be turned back into a name without this computer's secret file."
        + " Backups made before that still contain the names: you can delete them afterwards.") : null,
      // GB-109: backups made before the purge still hold the names; deleting them is a separate, confirmed choice
      p.backups_with_names ? h("p", {}, `${p.backups_with_names} backup(s) made before you forgot the names still contain them. `,
        h("button", { type: "button", onclick: async () => {
          if (!await confirmBox(`Delete every backup made before now (${p.backups_with_names} or more)? You can't restore them afterwards. A new backup is made by the next daily run or Settings -> Back up now.`, "Delete backups", { title: "Delete old backups" })) return;
          await saveControl(() => post("/api/privacy/purge-names", { purge_backups: true, confirm: true }), { what: "delete backups",
            ok: (x) => paintPrivacy(x), set: (x) => paintPrivacy(x || p), reload: () => api("/api/privacy") });
        } }, "Also delete backups older than now")) : null);
  }
  paintPrivacy();
  return card(["AI model", info("Used by the AI Advisor. With Ollama everything stays on this computer. API keys for Claude/OpenAI go in settings.env, never in the database.")],
    h("form", { class: "inline", onsubmit: save }, prov, model, list, h("button", { class: "primary" }, "Save"), h("button", { type: "button", onclick: check }, "Check")),
    status, priv,
    h("p", { class: "note" }, "Ollama setup: install from ollama.com, open it, then run ", h("code", {}, "ollama pull qwen3:14b"), " in Terminal (or qwen3:8b on Macs with 8 GB of memory). Qwen models handle the advisor's data tools best; others still work through a fallback."));
}

function addonDataCard() {
  const body = h("div", {}, loading());
  async function load(r) {
    let st = r;
    try { st = st || await apiFetch("/api/addon-data"); } catch (e) { body.replaceChildren(errorBox(e)); return; }
    const msg = h("span", { class: "note" });
    const counts = st.markets ? Object.entries(st.markets).map(([k, n]) => `${k[0].toUpperCase() + k.slice(1)} ${n.toLocaleString()}`).join(" · ") : "";
    body.replaceChildren(
      h("div", { class: "row gap-8 ai-c wrap" },
        st.state === "ok" ? h("span", { class: "pill ok" }, "written") : st.state === "error" ? h("span", { class: "pill bad" }, "problem")
          : h("span", { class: "pill warn" }, st.state === "no_addon" ? "addon not found" : "not written yet"),
        st.written_at ? h("span", {}, "Updated ", age(st.written_at), counts ? ` · items: ${counts}` : "") : null,
        h("button", { onclick: async () => { msg.textContent = "Writing…"; try { load(await post("/api/addon-data", {})); } catch (e) { msg.textContent = e.message; } } }, "Write now"),
        msg),
      st.state === "error" ? h("div", { class: "note" }, st.error) : null,
      st.state === "no_addon" ? h("div", { class: "note" }, "Install the Gold Intel addon (and log in once) so Gold Intel can find your AddOns folder.") : null,
      h("p", { class: "note" }, "Prices, demand, signals, flips, your shopping list and crafting profit for the addon's tooltips, AH panel and profession window. It's rewritten when prices change; WoW reads it when you log in or save (/gi save), so in game you see the data as of your last save."));
  }
  load();
  return card(["In-game data", info("GoldIntelData.lua in your GoldIntel addon folder. Addons can't fetch data while WoW runs, so the app writes this file and WoW loads it on login and on every UI reload.")], body);
}

function speedCard() {
  const body = h("div", {}, loading());
  (async () => {
    let p;
    try { p = await apiFetch("/api/perf"); } catch (e) { body.replaceChildren(errorBox(e)); return; }
    body.replaceChildren(
      h("div", { class: "sub" }, `In-game file: last build ${p.jobs.in_game_file_seconds ?? "?"} s (${p.jobs.in_game_file_where || "not built yet"}) · price-history top-up: ${p.jobs.backfill || "idle"}`),
      p.slow.length ? table([{ key: "path", label: "Page data" }, { key: "seconds", label: "Seconds", num: true }, { key: "kb", label: "KB", num: true },
        { key: "at", label: "When", render: (r) => age(r.at) }], p.slow, { id: "slowreq", limit: 15 })
        : h("p", { class: "note" }, "No slow requests since the app started (anything over 1 second is listed here)."));
  })();
  return card(["Speed", info("Requests that took over a second since the app started, slowest pages first. Send a screenshot of this if pages feel slow.")], body);
}

function appUpdateCard() {
  const body = h("div", {}, loading());
  const box = card(["App updates", info("Windows: new versions are published by the Gold Intel build, checked hourly and when the app opens, verified against their checksum (and, once Gold Intel is code-signed, its signature) and installed when you say yes. Mac: the app checks GitHub hourly and shows when an update is out. Update now backs up your database, moves to the new release (never over files you changed by hand), tests it in the background, copies the new addon into your WoW folder and restarts; if the new version fails its test or doesn't start, Gold Intel goes back to the version you had. Your data, keys and settings are kept either way.")], body);
  async function load(r) {
    let u = r;
    try { u = u || await apiFetch("/api/app-update"); } catch (e) { body.replaceChildren(errorBox(e)); return; }
    if (!u.enabled && u.disabled_reason) { body.replaceChildren(h("p", { class: "note" }, u.disabled + " Remove that setting to check for updates.")); return; }
    if (!u.enabled) { box.remove(); return; }
    const mac = u.mode === "git";
    const msg = h("span", { class: "note" });
    const res = u.last_result;
    if (u.state && !updState) updState = u.state;
    body.replaceChildren(
      h("div", { class: "row gap-8 ai-c wrap" },
        h("span", {}, mac ? `Version ${u.current || "?"}${u.addon_version ? ` · addon ${u.addon_version}` : ""}` : `Installed: ${u.current}`),
        u.newer ? h("span", { class: "pill warn" }, mac ? `${u.behind} update${u.behind === 1 ? "" : "s"} available` : `${u.latest} available`) : u.latest ? h("span", { class: "pill ok" }, "up to date") : null,
        u.newer ? h("button", { class: "primary", onclick: () => installAppUpdate(u.latest, u) }, "Update now") : null,
        h("button", { onclick: async () => { msg.textContent = "Checking…"; try { load(await post("/api/app-update/check", {})); paintAppUpdate(); } catch (e) { msg.textContent = e.message; } } }, "Check now"),
        msg),
      u.checked_at ? h("div", { class: "sub" }, "Last checked ", age(u.checked_at), u.error ? ` · couldn't reach GitHub (${u.error})` : "") : null,
      h("div", { class: "upd-phases", "aria-live": "polite" }, updPhaseItems(updState || u.state)),
      res && res.state === "rolled_back" ? h("div", { class: "flag sev-warn" }, `The last update was undone ${age(res.at)}: ${res.reason}. Gold Intel went back to the version you had (${res.to.slice(0, 7)}).`) : null,
      res && res.state === "rollback_failed" ? h("div", { class: "flag sev-danger" }, `The last update failed and couldn't be undone automatically (${res.error}). Ask for help.`) : null,
      mac && u.auto_notice ? h("div", { class: "flag sev-warn" }, "Automatic updates are now OFF by default, for safety: updates install only when you click Update now. Tick the box below if you want them to install by themselves again (only while Gold Intel is idle).") : null,
      mac ? h("label", { class: "row gap-6 ai-c mt-6" },
        h("input", { type: "checkbox", checked: !!u.auto, onchange: async (e) => { try { load(await post("/api/app-update/auto", { on: e.target.checked })); } catch (err) { msg.textContent = err.message; } } }),
        `Install updates by themselves when Gold Intel is idle (dashboard not used for ${u.auto_idle_min || 15} minutes; database backed up first; then type /reload in WoW)`) : null,
      mac ? h("label", { class: "row gap-6 ai-c mt-6" }, "Updates from ",
        h("select", { onchange: async (e) => { try { load(await post("/api/app-update/channel", { channel: e.target.value })); } catch (err) { msg.textContent = err.message; } } },
          h("option", { value: "release", selected: u.channel !== "branch" }, "releases only (tags like v1.2.3)"),
          h("option", { value: "branch", selected: u.channel === "branch" }, `every change on ${u.branch || "the tracked branch"} (testers)`)),
        u.require_signed ? h("span", { class: "pill ok" }, "signed only") : null) : null,
      mac && u.info ? h("div", { class: "sub" }, u.info) : null,
      u.dirty ? h("p", { class: "note warn" }, "Some Gold Intel files were changed by hand, so an update could stop with an error. Undo those changes, or ask for help.") : null,
      u.newer && u.notes ? h("pre", { class: "note ws-pre" }, u.notes) : null);
  }
  load();
  return box;
}

function hubCard() {
  const body = h("div", {}, loading());
  async function load(result) {
    let st;
    try { st = await api("/api/hub"); } catch (e) { body.replaceChildren(errorBox(e)); return; }
    const input = h("input", { type: "text", "aria-label": "Shared data repository (owner/name)", value: st.repo || "", placeholder: "owner/name, e.g. jjansendev/Gold-Intel-Database", class: "w-320", disabled: st.from_env });
    const msg = h("span", { class: "note" });
    const last = st.last || {};
    // the shared data is "old" when the repo's newest snapshots are over 2 h old, even if the last check worked
    const repoAgeH = last.manifest_at ? (Date.now() - last.manifest_at) / 3.6e6 : null;
    const stale = st.enabled && last.state === "ok" && repoAgeH !== null && repoAgeH > 2;
    wrap.classList.toggle("stale", !!stale);
    const pill = !st.enabled ? h("span", { class: "pill" }, "off")
      : stale ? h("span", { class: "pill warn", title: `The data repo's newest snapshots are ${repoAgeH.toFixed(1)} h old (its GitHub job runs late sometimes; Blizzard publishes every 1-10 h). Prices may be behind.` }, `data ${repoAgeH < 48 ? repoAgeH.toFixed(1) + " h" : Math.round(repoAgeH / 24) + " d"} old`)
      : last.state === "ok" ? h("span", { class: "pill ok" }, "working")
      : last.state === "error" ? h("span", { class: "pill bad" }, "problem") : h("span", { class: "pill warn" }, "waiting");
    const act = async (payload, text) => {
      msg.textContent = text;
      try { const r = await post("/api/hub", payload); load(r.result); } catch (e) { msg.textContent = e.message; }
    };
    const info1 = last.state === "ok"
      ? [h("div", { class: "sub" }, "Data repo updated ", age(last.manifest_at), " · checked ", age(last.at), ` · ${last.listed} snapshots available, ${last.new_files} new last check (${(last.accepted || 0).toLocaleString()} observations)`,
          last.items_updated ? ` · ${last.items_updated} item names` : "", last.remaining ? ` · ${last.remaining} more next check` : ""),
         (last.errors || []).length ? h("div", { class: "note" }, "Some files failed: " + last.errors.slice(0, 3).join("; ")) : null,
         (last.repo_errors || []).length ? h("div", { class: "note" }, "The data repo's last run reported: " + last.repo_errors.slice(0, 3).join("; ")) : null]
      : last.state === "error" ? [h("div", { class: "note" }, last.error, " (", age(last.at), ")")] : [];
    body.replaceChildren(
      stale ? h("div", { class: "note warn" }, `The shared data is ${age(last.manifest_at).replace(" ago", "")} old (over 2 h): the repo's last run is late. Prices on every page are from then; Check now looks again.`) : null,
      h("div", { class: "row gap-8 ai-c wrap" }, pill, input,
        h("button", { class: "primary", disabled: st.from_env, onclick: async () => {
          // a different repo is trusted for every price, item name and recipe: say so and ask first
          const repo = input.value.trim(), payload = { repo, enabled: true, sync_now: true };
          if (repo && repo !== (st.repo || "") && repo !== st.default_repo) {
            if (!await confirmBox(`Use ${repo} as your data repo?\n\nGold Intel will import its prices, item names, vendor prices and recipes, and they reach your deals, cart and in-game buy limits. Only use a repo you trust.`, "Use this repo", { title: "Change data repo" })) return;
            payload.confirm = true;
          }
          act(payload, "Saving and checking…");
        } }, "Save"),
        st.enabled ? h("button", { onclick: () => act({ sync_now: true }, "Checking…") }, "Check now") : null,
        st.enabled && !st.from_env ? h("button", { onclick: () => act({ enabled: false }, "Turning off…") }, "Turn off") : null, msg),
      ...info1,
      result && result.state === "ok" ? h("div", { class: "note" }, `Imported ${result.new_files} new snapshot(s).`) : null,
      hubHousesLine(st, act),
      st.enabled && st.repo && st.default_repo && st.repo !== st.default_repo ? h("div", { class: "note warn" }, `Not the default data repo: prices and recipes come from ${st.repo}.`) : null,
      h("p", { class: "note" }, "Every Blizzard auction house, every hour, with no API keys: a GitHub Action fetches the snapshots into a public repo and Gold Intel downloads the new ones every 15 minutes. ",
        st.local_keys ? "You also have Blizzard keys saved: while the data repo is current, the local hourly Blizzard sync is skipped so the same data isn't fetched twice; it takes over if the repo goes stale for 2 hours. " : "",
        st.from_env ? "Set by GOLDINTEL_HUB in settings.env. " : "",
        "Data from the Blizzard Battle.net API; not affiliated with Blizzard."));
  }
  const wrap = card(["Shared data repo", info("A public GitHub repo (owner/name) whose workflow saves hourly Blizzard auction snapshots. Files are checked against their sha256 before import and stored exactly like a local Blizzard sync, so nothing is counted twice. The card turns amber when the repo's newest data is over 2 hours old.")], body);
  load();
  return wrap;
}

// Shared sales (sources/shared_sales.py): opt-in upload of your own sales totals, download of the pooled ones
function sharedSalesCard() {
  const body = h("div", {}, loading());
  async function load() {
    let st;
    try { st = await api("/api/shared-sales"); } catch (e) { body.replaceChildren(errorBox(e)); return; }
    const msg = h("span", { class: "note" });
    const act = async (payload, text) => {
      msg.textContent = text;
      try { await post("/api/shared-sales", payload); await load(); } catch (e) { msg.textContent = e.message; }
    };
    const url = h("input", { type: "text", "aria-label": "Shared sales server address", value: st.url || "", placeholder: "https://goldintel-shared.<you>.workers.dev", class: "w-340", disabled: st.url_from_env });
    const share = h("input", { type: "checkbox", checked: st.share, disabled: !st.url });
    const use = h("input", { type: "checkbox", checked: st.use });
    const sc = st.scans || {}, scLast = sc.last || {}, scUp = scLast.upload || {};
    const shareScans = h("input", { type: "checkbox", checked: st.share_scans, disabled: !st.url });
    shareScans.addEventListener("change", async () => {
      if (shareScans.checked && !await confirmBox(`Share your gap scans?\n\nBlizzard updates each house about once an hour. When one of your complete addon scans is taken ${sc.gap_min || 20} minutes or more after Blizzard's last update, Gold Intel sends the collector at ${st.url}: the house, the scan's time, Blizzard's update time, and per item the lowest unit price, units listed and listings. All of that is public on the auction house; no character, gold or bags are sent. Other players see it until Blizzard's next update.`, "Share my gap scans", { title: "Gap scans" })) { shareScans.checked = false; return; }
      act({ share_scans: shareScans.checked }, shareScans.checked ? "Sharing gap scans…" : "Stopped sharing gap scans.");
    });
    share.addEventListener("change", async () => {
      if (share.checked && !await confirmBox(`Share your auction sales?\n\nEvery hour Gold Intel sends the collector at ${st.url} one line per house, item and day of the last ${st.days} days: units sold and the gross price. No character names, buyers, gold or times. A house/item/day is published only when 2 or more players sold it: with just two sharers, the other one can work out your sales of that item on that day. You can see exactly what is sent with "Show what's sent", and turn this off at any time.`, "Share my sales", { title: "Shared sales" })) { share.checked = false; return; }
      act({ share: share.checked }, share.checked ? "Sharing…" : "Stopped sharing.");
    });
    use.addEventListener("change", () => act({ use: use.checked }, use.checked ? "Downloading…" : "Not using shared sales."));
    const last = st.last || {}, up = last.upload || {}, down = last.download || {};
    const pill = !st.url ? h("span", { class: "pill" }, "not set up")
      : (up.state === "error" || down.state === "error") ? h("span", { class: "pill bad" }, "problem")
      : last.at ? h("span", { class: "pill ok" }, "working") : h("span", { class: "pill warn" }, "waiting");
    const preview = h("div");
    body.replaceChildren(
      h("div", { class: "row gap-8 ai-c wrap" }, pill, url,
        h("button", { class: "primary", disabled: st.url_from_env, onclick: () => act({ url: url.value.trim(), sync_now: true }, "Saving…") }, "Save"),
        st.url ? h("button", { onclick: () => act({ sync_now: true }, "Checking…") }, "Check now") : null, msg),
      h("label", { class: "row gap-6 ai-c" }, share, `Share my sales (off by default · ${st.would_send} line(s) ready from the last ${st.days} days)`),
      h("label", { class: "row gap-6 ai-c" }, shareScans, `Share my gap scans (off by default · scans taken ${sc.gap_min || 20}+ min after Blizzard's update · ${sc.would_send || 0} ready)`),
      h("label", { class: "row gap-6 ai-c" }, use, "Use shared sales and gap scans (download what other players sold and saw)"),
      scLast.at ? h("div", { class: "sub" }, "Gap scans: last check ", age(scLast.at),
        scUp.state === "ok" && scUp.sent ? ` · sent ${scUp.sent} scan(s)` : scUp.state === "error" ? ` · upload failed: ${scUp.error}` : "",
        ` · ${sc.rows || 0} item(s) from other players on file`, sc.newest_at ? ", newest " + age(sc.newest_at) : "") : null,
      last.at ? h("div", { class: "sub" }, "Last check ", age(last.at),
        up.state === "ok" && up.sent ? ` · sent ${up.sent} line(s), ${up.accepted || 0} accepted` : up.state === "error" ? ` · upload failed: ${up.error}` : "",
        down.state ? ` · ${st.rows} shared line(s) on file` : "",
        down.state === "error" || down.state === "partial" ? ` · download: ${Object.values(down.errors || {})[0] || down.error || "failed"}` : "") : null,
      h("div", { class: "row gap-8" },
        h("button", { onclick: async () => {
          try {
            const p = await api("/api/shared-sales/preview");
            preview.replaceChildren(...[p.rows.length ? table([
              { key: "0", label: "House" }, { key: "1", label: "Item", render: (r) => (p.names[String(r[1])] || "item " + r[1]) },
              { key: "2", label: "Day", render: (r) => new Date(r[2] * 864e5).toISOString().slice(0, 10) },
              { key: "3", label: "Units", num: true }, { key: "4", label: "Gross", num: true, render: (r) => money(r[4]) }], p.rows)
              : h("p", { class: "muted" }, "Nothing to send: no auction sales in the last " + p.days + " days."),
              (p.scans || []).length ? h("p", { class: "note" }, "Gap scans ready: " + p.scans.map((x) => `${x.house}, scan ${age(x.scan_at)}, ${x.items} item(s) (${p.scan_fields.join(", ")})`).join(" · ")) : null].filter(Boolean));
          } catch (e) { preview.replaceChildren(errorBox(e)); }
        } }, "Show what's sent"),
        st.registered ? h("button", { onclick: () => act({ new_id: true }, "A new anonymous id is used from the next upload.") }, "New anonymous id") : null),
      preview,
      h("p", { class: "note" }, "Blizzard's data shows what's listed, never what sold. Players who share pool their sales here: once 2 or more sold an item at a house on a day, everyone sees how many they sold and at what price (Item page → Shared sales). ",
        "The collector is Gold Intel's own small Cloudflare service (collector/README.md); with Share off, Gold Intel only downloads from it. Clear the address and Save to stop using it."));
  }
  load();
  return card(["Shared sales", info("Opt-in. Sales: house, item id, UTC day, units sold and gross copper from your sale mail, for the last 14 days. Gap scans (a separate opt-in): per item the lowest price, units and listings your addon scan saw between Blizzard updates. Never sent: characters, buyers, gold, bags. Your install is a random id with no account.")], body);
}

// ── Demand calibration: your sell-through, share of sales and the classifier's measured weights ──
const BAND_LABEL = { early_near: "Gone early, near the cheapest price", early_high: "Gone early, 20%+ above the cheapest" };
const VERDICT_LABEL = { early_near: "gone early, near cheapest", early_high: "gone early, 20%+ above", cancel_proven: "proven cancel (cheaper unit stayed)", ambiguous: "could have expired", too_far: "snapshots 12 h+ apart" };

function shareText(sb, share, th) {
  if (!sb) return "25% (assumed)";
  const th1 = th || { min_share_auctions: 10, min_share_listed_h: 24 };
  const basis = `${sb.auctions} auction(s) with a known outcome, ${Math.round(sb.listed_h || 0)} h listed, ${sb.sold_units} sold`;
  if (sb.source === "yours") return `${pct(share, 1)} (measured: ${basis})${sb.over ? " · you sold more than the estimate says sold in total: the estimate is low here" : ""}`;
  const how = sb.source === "listings" && sb.label ? sb.label : "assumed";     // "assumed from N competing listings"
  return `${pct(share)} (${how}) · measured so far: ${sb.measured == null ? "nothing yet" : pct(sb.measured, 1)} from ${basis}; used from ${th1.min_share_auctions} auctions and ${th1.min_share_listed_h} h listed`;
}

function mySalesCard(key) {
  const body = h("div", {}, loading());
  api("/api/item-sales?" + mq("&item=" + encodeURIComponent(key))).then((d) => {
    if (!d.auctions_ended) {
      body.replaceChildren(h("div", { class: "sub" }, `No sale, expiry or cancellation mail for this item at this house in ${d.days} days: no data. Your share of sales: `, shareText(d.share_basis, d.share, d.thresholds), "."));
      return;
    }
    body.replaceChildren(
      figs([["Sell-through", pct(d.sell_through), `${d.sales} sold of ${d.auctions_ended} ended (${d.expired} expired, ${d.cancelled} cancelled)`],
        ["Average sale price", money(d.avg_sale_unit), `each, over ${d.sold_units} unit(s) in ${d.sales} sale(s), before the AH cut`],
        ["Last sale mail", d.last_at ? age(d.last_at) : null, null, { why: "No sale mail read yet" }]]),
      d.linked ? h("div", { class: "sub" }, `Linked to Blizzard snapshots: ${d.linked.exact_ids} by auction id, ${d.linked.matched_from_history} matched from history (no id; unambiguous matches only). Sell-through and the average use every mail above, linked or not.`) : null,
      h("div", { class: "sub" }, "Your share of this house's sales (sizing, days to sell): ", shareText(d.share_basis, d.share, d.thresholds),
        d.estimate_per_day != null ? [" · estimated sales here ", rateCell(d.estimate_per_day, d, null, { lead: "~", unit: "/day" }), " (an estimate)"] : ""),
      // the payload's top-level credits when TSM's figures shaped "estimated sales here" (visible links)
      d.estimate_per_day != null ? xsCreditsOf(d, { lead: "Estimated sales here use figures from:" }) : null,
      h("p", { class: "note" }, d.note));
  }).catch((e) => body.replaceChildren(errorBox(e)));
  return card(["Your sales at this house (30 days)", info("From your auction mail at this house: like TSM's sale rate and average sale price. Your share = what you sold / the estimated sales here while you had it listed (from your auctions the addon recorded, 0.10.7+).")], body);
}

function calibrationCard() {
  const body = h("div", {}, loading());
  const fmtW = (x) => x == null ? "no data" : x.toFixed(2);
  async function load(msgText) {
    let d;
    try { d = await api("/api/calibration"); } catch (e) { body.replaceChildren(errorBox(e)); return; }
    const t = d.totals, th = d.thresholds;
    const msg = h("span", { class: "note" }, msgText || "");
    body.replaceChildren(
      table([{ key: "band", label: "Early removal", render: (r) => BAND_LABEL[r.band] || r.band },
        { key: "default", label: "Default", num: true, render: (r) => r.default.toFixed(2) },
        { key: "fitted", label: "Measured", num: true, render: (r) => r.n ? h("span", { title: `80% range ${fmtW(r.lo80)}–${fmtW(r.hi80)}` }, `${fmtW(r.fitted)} (n=${r.n})`) : "no data (n=0)" },
        { key: "n", label: "Exact id matches", num: true, render: (r) => `${r.sold} sold · ${r.cancelled} cancelled` + (r.expired ? ` · ${r.expired} expired` : "") },
        { key: "history", label: "Matched from history", num: true, render: (r) => r.history ? h("span", { title: "Past mail matched to a Blizzard snapshot listing (no auction id): unambiguous matches only" }, `${r.history.sold} sold · ${r.history.cancelled} cancelled` + (r.history.expired ? ` · ${r.history.expired} expired` : "")) : "n/a" },
        { key: "with_history", label: "Measured with history", num: true, render: (r) => r.with_history && r.with_history.n ? h("span", { title: `80% range ${fmtW(r.with_history.lo80)}–${fmtW(r.with_history.hi80)}` }, `${fmtW(r.with_history.fitted)} (n=${r.with_history.n})`) : "no data (n=0)" },
        { key: "in_use", label: "In use", num: true, render: (r) => { const src = r.in_use_source || (r.used ? "exact_ids" : "default"); return h("span", { class: "pill " + (src === "exact_ids" ? "ok" : src === "with_history" ? "warn" : ""), title: src === "exact_ids" ? "measured on your auctions tracked by id" : src === "with_history" ? `measured on exact id matches plus matches from history (exact ids alone have fewer than ${th.min_band_n})` : `default until ${th.min_band_n} of your auctions in this band have a known outcome (sold or cancelled), exact or matched from history` }, r.in_use.toFixed(2) + (src === "exact_ids" ? " measured" : src === "with_history" ? " measured (incl. history)" : " default")); } }],
        d.bands, { id: "calib" }),
      d.history ? h("div", { class: "sub" }, `Matched from history (past mail without auction ids): ${d.history.matched} used (${d.history.sold} sold, ${d.history.expired} expired, ${d.history.cancelled} cancelled; ${d.history.high_confidence} high confidence = price matched)`
        + ` · left out: ${d.history.ambiguous} ambiguous, ${d.history.no_match} no fitting listing, ${d.history.no_evidence} no snapshots around them` + (d.history.pending ? ` · ${d.history.pending} waiting for the next snapshot` : "")
        + (d.history.superseded ? ` · ${d.history.superseded} now exact id matches` : "")) : null,
      h("div", { class: "sub" }, `Your auctions recorded with ids: ${t.tracked}` + (t.since ? ` (since ${new Date(t.since).toLocaleDateString()})` : "")
        + ` · outcome known: ${t.labelled} (${t.sold} sold, ${t.expired} expired, ${t.cancelled} cancelled) · found in Blizzard snapshots: ${t.in_snapshots} · classified: ${t.classified}`),
      h("div", { class: "sub" }, `Share of sales: measured for ${d.shares.items} item/house pair(s), in use for ${d.shares.used} (needs ${th.min_share_auctions}+ auctions and ${th.min_share_listed_h}+ h listed in ${th.share_window_days} days); everything else uses ${pct(th.default_share)}.`),
      d.confusion.length ? table([{ key: "snap_class", label: "Classifier said", render: (r) => VERDICT_LABEL[r.snap_class] || r.snap_class },
        { key: "outcome", label: "What really happened", render: (r) => r.outcome || "not known yet" }, { key: "n", label: "Auctions", num: true }], d.confusion, { id: "calibconf" }) : null,
      h("div", { class: "row gap-8 ai-c" },
        h("button", { onclick: async () => { msg.textContent = "Recomputing…"; try { await post("/api/calibration/refresh", {}); load("Recomputed."); } catch (e) { msg.textContent = e.message; } } }, "Recompute now"),
        d.last ? h("span", { class: "sub" }, "last run ", age(d.last.at)) : null, msg),
      d.history ? h("p", { class: "note" }, d.history.note + " " + d.history.shares_note) : null,
      h("p", { class: "note" }, `The demand estimate counts a listing that vanished before it could have expired as a sale with a weight: the chance it was bought rather than cancelled. The defaults are guesses. Your own auctions (the addon records their ids, 0.10.7+) are matched to your sale / expiry / cancellation mail and to the Blizzard snapshots they were in, which measures that chance. A measured weight replaces the default once ${th.min_band_n} of your auctions in that band have a known outcome (shrunk toward the default as if it were ${th.prior_k} more); it applies to snapshot pairs imported after that. Open your mailbox in game so the outcomes get recorded.`));
  }
  load();
  return card(["Demand calibration", info("Measured on your own auctions, never on made-up data. Every measured number shows how many of your auctions it rests on.")], body);
}

function ownSyncCard() {
  const body = h("div", {}, loading());
  async function load(msgText) {
    let d;
    try { d = await api("/api/own-sync"); } catch (e) { body.replaceChildren(errorBox(e)); return; }
    const msg = h("span", { class: "note" }, msgText || "");
    const pill = { off: ["", "off"], no_keys: ["warn", "needs Blizzard keys"], no_characters: ["warn", "no characters yet"], due: ["warn", "will fetch"], idle: ["ok", "your houses are current"] }[d.state] || ["", d.state];
    const last = d.last || {};
    const act = async (payload, text) => { msg.textContent = text; try { await post("/api/own-sync", payload); load(payload.run_now ? "Started: it runs in the background." : "Saved."); } catch (e) { msg.textContent = e.message; } };
    body.replaceChildren(
      h("div", { class: "row gap-8 ai-c wrap" },
        h("span", { class: "pill " + pill[0] }, pill[1]),
        h("label", {}, h("input", { type: "checkbox", checked: d.enabled, onchange: (e) => act({ enabled: e.target.checked }, "Saving…") }), " Fetch my houses myself when the shared data is over ", String(d.stale_after_min), " min old"),
        d.enabled && d.has_keys ? h("button", { onclick: () => act({ run_now: true }, "Starting…") }, "Run now") : null, msg),
      table([{ key: "market_id", label: "House", render: (r) => marketLabel(r.market_id) },
        { key: "house_ids", label: "Blizzard house", render: (r) => r.house_ids.length ? r.house_ids.join(", ") : "not matched" },
        { key: "latest_at", label: "Newest snapshot", render: (r) => fresh(r.latest_at, 1.25) },
        { key: "why", label: "Next hourly run", render: (r) => (r.action === "fetch" ? (d.enabled && d.has_keys ? "fetch: " : "would fetch: ") : r.action === "fresh" ? "skip: " : "") + r.why }],
        d.houses, { id: "ownsync", empty: "No characters imported yet: import the addon's saved data first." }),
      last.at ? h("div", { class: "sub" }, "Last run ", age(last.at), last.fetched && last.fetched.length ? ` · fetched ${last.fetched.map((f) => marketLabel(f.market_id)).join(", ")} (${(last.accepted || 0).toLocaleString()} listings, ${last.batches || 0} new snapshot(s))` : " · nothing to fetch",
        (last.errors || []).length ? " · problems: " + last.errors.slice(0, 2).join("; ") : "") : null,
      h("p", { class: "note" }, "Demand needs snapshots about an hour apart, and the shared repo often runs hours late. With Blizzard API keys saved (API keys card) the hourly sync downloads just your houses (your characters' faction houses and the neutral house) when their newest snapshot is too old, and pairs them for demand like any other snapshot. ",
        d.has_keys ? "" : "No Blizzard keys saved, so nothing is fetched. ", d.sync_running ? "" : "The hourly sync starts when Blizzard keys are saved."));
  }
  load();
  return card(["Own-house sync", info("Only your own houses, only when the shared data is behind: about 6 downloads an hour at most. Data from the Blizzard Battle.net API.")], body);
}

// Which houses the shared data import covers (sources/hub.py HouseFilter)
function hubHousesLine(st, act) {
  const last = st.last || {};
  const box = h("input", { type: "checkbox", checked: !!st.all_houses,
    onchange: () => act({ all_houses: box.checked }, "Saving…") });
  const skipped = last.skipped_houses || [];
  return h("div", { class: "note" },
    h("label", { title: "Off: only houses matched to your markets are imported (plus unmatched houses while an addon scan needs matching). Saves most of the CPU and disk of a sync." },
      box, " Import all 15 houses, including ones you don't trade on"),
    !st.all_houses && skipped.length ? ` · last check skipped ${last.skipped_files || 0} snapshot(s) and ${last.skipped_history || 0} history file(s) of ${skipped.length} unused house(s)` : "");
}

function keysCard() {
  const body = h("div", {}, loading());
  async function load() {
    let st;
    try { st = await api("/api/secrets"); } catch (e) { body.replaceChildren(errorBox(e)); return; }
    const rows = Object.entries(st.keys).map(([name, k]) => {
      const input = h("input", { type: k.hint === null && name !== "BLIZZARD_CLIENT_ID" ? "password" : "text", autocomplete: "off", "aria-label": name,
        placeholder: k.set ? (k.hint ? `saved (…${k.hint}) — type to replace` : "saved — type to replace") : "not set", style: { width: "300px" } });
      const msg = h("span", { class: "note" });
      async function save(value) {
        msg.textContent = "Saving…";
        try {
          const r = await post("/api/secrets", { name, value });
          msg.textContent = value ? "Saved." + (r.blizzard_sync_started ? " Blizzard sync started." : "") : "Removed.";
          input.value = "";
          setTimeout(load, 800);
        } catch (e) { msg.textContent = e.message; }
      }
      return h("div", { class: "row", style: { gap: "8px", margin: "6px 0", alignItems: "center", flexWrap: "wrap" } },
        h("span", { class: "w-220" }, k.label),
        h("span", { class: "pill " + (k.set ? "ok" : "") }, k.set ? `set · ${k.source}` : "not set"),
        input,
        h("button", { class: "primary", onclick: () => input.value.trim() && save(input.value.trim()) }, "Save"),
        k.set && k.source !== "environment" ? h("button", { onclick: () => save("") }, "Remove") : null, msg);
    });
    body.replaceChildren(...rows,
      h("p", { class: "note" }, `Saved in your ${st.store}, outside the Gold Intel folder, so updates never touch them. Values are never shown again or sent anywhere except the service they belong to. Blizzard sync starts as soon as both Blizzard fields are saved (hourly).`));
  }
  load();
  return card(["API keys", info("Blizzard API: hourly auction data and demand estimates (develop.battle.net → API Access → create a client). Everloot: optional free key for faster position downloads. Claude/OpenAI: only if you use them for the AI Advisor.")], body);
}

// Data sources: your own houses first; every other Blizzard house folded into one line you can open
const CANONICAL_MARKET = /^forever\.[a-z]+\.[a-z]+\.(alliance|horde|neutral)$/;
// The scheduled Blizzard sync's last result (GB-124): a failing hourly sync was visible only in the server log.
function scheduledSyncLine(r) {
  if (!r) return null;
  if (r.error) return h("div", { class: "flag sev-warn", role: "alert" }, `Scheduled Blizzard sync failed ${r.at ? age(r.at) : ""}: ${r.error}. The data shown may be older than you expect; details in the server log.`);
  const what = r.batches !== undefined ? `${r.batches} snapshot(s)` + (r.accepted !== undefined ? `, ${r.accepted.toLocaleString()} listings, ${r.alerts_fired || 0} alert(s)` : " of your own houses")
    : r.reason || r.state || (r.fetched !== undefined ? `${r.fetched} house(s) fetched` : "done");
  return h("div", { class: "sub" }, `Scheduled Blizzard sync ${r.at ? age(r.at) : "ran"}: ${what}.`);
}
function dataSourcesCard(st) {
  const homes = new Set((state.chars || []).map((c) => c.home_market_id).filter(Boolean));
  const mine = (m) => CANONICAL_MARKET.test(m) || m === state.market || homes.has(m);
  const cols = [{ key: "market_id", label: "Market", wrap: true, render: (r) => h("span", { title: r.market_id }, marketLabel(r.market_id)) }, { key: "source", label: "Source", render: (r) => h("span", { title: r.source }, SOURCE_LABEL[r.source] || r.source) }, { key: "scope", label: "Scope", prio: 3 },
    { key: "batches", label: "Batches", num: true }, { key: "at", label: "Latest", render: (r) => fresh(r.at) }];
  const src = st.sources || [];
  const used = src.filter((r) => mine(r.market_id)), other = src.filter((r) => !mine(r.market_id));
  const houses = new Set(other.map((r) => r.market_id));
  const newest = Math.max(0, ...other.map((r) => r.at || 0));
  return card(["Data sources", info("Your houses (your own markets and the one selected at the top). Other Blizzard houses are shared data you don't trade on: kept for a while for history and house matching, folded into one line.")],
    used.length || !other.length ? table(cols, used, { id: "src", empty: "Nothing imported yet." }) : h("div", { class: "sub" }, "None of your own houses has data yet."),
    scheduledSyncLine(st.last_scheduled_sync),
    h("p", { class: "sub", "data-xs-pointer": "1" }, "TSM's sales figures (via Umbral Market, and TSM's region file): opt-in in ", h("a", { href: "#/settingssync" }, "Settings → Sync & sharing"), "."),
    other.length ? h("details", { class: "unused" }, h("summary", {}, `${houses.size} other house${houses.size === 1 ? "" : "s"} you don't trade on (${other.length} source${other.length === 1 ? "" : "s"}, newest `, age(newest), ")"),
      table(cols, other, { id: "src-other" })) : null);
}

// Settings → Blizzard houses (GET /api/houses; sources/house_match.py): each Blizzard house with its status, the best
// and runner-up candidate and the evidence still missing, in the payload's own words. Confirm and Undo never act on
// the first click: they fetch the plan (POST without "yes"), show what would move, and only an explicit second click
// sends yes:true. Nothing is confirmed automatically from here.
const HOUSE_STATUS = {
  confirmed: ["ok", "confirmed by you"], matched: ["ok", "matched (automatic)"], matched_before_audit: ["ok", "matched (before the audit trail)"],
  eligible: ["warn", "evidence complete: not filed yet"], collecting: ["warn", "collecting evidence"], blocked: ["bad", "blocked"],
  provisional: ["", "provisional"], undone: ["warn", "undone by you"],
};
const HOUSE_AUDIT_KIND = { evidence: "evidence", promote: "filed (automatic)", demote: "taken out (automatic)", confirm: "confirmed by you", undo: "undone by you", reject: "rejected" };
function housePlanBody(r, kind) {
  const pl = r.plan || {}, ev = r.evidence;
  const list = (items, cls) => (items || []).length ? h("ul", { class: "note-list" + (cls ? " " + cls : "") }, items.map((t) => h("li", {}, t))) : null;
  return [
    h("p", { class: "modal-text", "data-plan-text": "1" }, pl.text || (kind === "undo" ? "Nothing to undo." : "No plan text was returned.")),
    (r.errors || []).length ? h("div", { class: "error ws-normal", role: "alert" }, h("strong", {}, "Not allowed: "), r.errors.join("; ")) : null,
    (r.warnings || []).length ? h("div", { class: "note warn" }, h("strong", {}, "Check first: "), list(r.warnings)) : null,
    ev ? h("div", { class: "sub" }, `Evidence for ${ev.market}: ${ev.supports} supporting scan(s) on ${ev.support_days} day(s), ${ev.contradictions} contradicting`
      + (ev.best_overlap != null ? `, best overlap ${pct(ev.best_overlap)}` : "") + ".", ev.missing && ev.missing.length ? list(ev.missing.map((m) => "Missing: " + m)) : null) : null];
}
// One house change at a time (UI review H1): a second click while a plan is loading or a dialog is open does nothing.
const houseBusy = new Set();
async function houseChange(kind, house, market, after, btn) {
  if (houseBusy.has(house)) return;
  houseBusy.add(house);
  const label = btn ? btn.textContent : null;
  const busy = (on, text) => { if (!btn) return; btn.disabled = on; btn.setAttribute("aria-busy", on ? "true" : "false"); btn.textContent = on ? text : label; };
  try {
    const path = kind === "undo" ? "/api/houses/undo" : "/api/houses/confirm";
    const body = kind === "undo" ? { house } : { house, market };
    busy(true, "Loading plan…");
    let plan;
    try { plan = await post(path, body); } catch (e) { toast("Could not get the plan: " + e.message); return; }
    busy(true, kind === "undo" ? "Undo…" : "Confirm…");
    const can = plan.ok !== false && !(plan.errors || []).length && (kind === "undo" ? (plan.plan || {}).state === "applied" : (plan.plan || {}).state !== "already");
    // warnings in the plan ("Check first") must be acknowledged before the step is enabled; nothing is ever confirmed
    // automatically, the step has no Enter default (not a primary/submit button) and the first focus is on Cancel
    const ack = can && (plan.warnings || []).length ? h("input", { type: "checkbox", "data-ack": "house-warnings" }) : null;
    const go = await modal(kind === "undo" ? `Undo ${house}?` : `File ${house} under ${market}?`,
      [...housePlanBody(plan, kind), ack ? h("label", { class: "row gap-6 ai-c mt-6 modal-ack" }, ack, "I have checked the warnings above") : null],
      can ? [{ label: "Cancel", value: false }, { label: kind === "undo" ? "Undo it" : "Confirm and move the data", value: true, danger: true, requires: ack }]
        : [{ label: "Close", value: false }], { focus: "cancel" });
    // the button was disabled while the dialog was open, so the dialog could not give the focus back to it
    if (!go) { busy(false); if (btn && btn.isConnected) btn.focus(); return; }
    busy(true, kind === "undo" ? "Undoing…" : "Moving the data…");
    try {
      const res = await post(path, { ...body, yes: true });
      if (res.applied) toast(kind === "undo" ? `${house} taken out of ${res.market || "the market"}.` : `${house} filed under ${market}.`);
      else toast("Nothing changed: " + ([...(res.errors || []), ...(res.warnings || [])].join("; ") || "the server did not apply it"));
    } catch (e) { toast("Not changed: " + e.message); }
    after();
  } finally { houseBusy.delete(house); busy(false); }
}
function housesView(d, reload) {
  const houses = d.houses || [], audit = d.audit || [];
  const markets = ((state.status || {}).markets || []).map((m) => m.market_id);
  const statusCell = (r) => { const [cls, word] = HOUSE_STATUS[r.status] || ["", String(r.status || "unknown").replace(/_/g, " ")];
    return h("span", { class: "nowrap" }, h("span", { class: "pill " + cls, "data-house-status": r.status }, word), r.disputed ? [" ", h("span", { class: "pill bad", title: "Your latest scan does not match this house" }, "disputed")] : null); };
  const actions = (r) => {
    if (r.market) return h("button", { type: "button", class: "danger-ghost", title: "Moves this house's data back out of the market (asks first)", "data-do": "house-undo", onclick: (e) => houseChange("undo", r.house, null, reload, e.currentTarget) }, "Undo…");
    const opts = [...new Set([...(r.pairs || []).map((p) => p.market), r.candidate, ...markets].filter(Boolean))];
    if (!opts.length) return h("span", { class: "muted" }, "no market to confirm against");
    const sel = h("select", { "aria-label": `Market to file ${r.house} under` }, opts.map((m) => h("option", { value: m, selected: m === r.candidate }, m === r.candidate ? m + " (best candidate)" : m)));
    return h("span", { class: "row gap-4 nowrap" }, sel, h("button", { type: "button", "data-do": "house-confirm", onclick: (e) => houseChange("confirm", r.house, sel.value, reload, e.currentTarget) }, "Confirm…"));
  };
  return [
    houses.length ? table([
      { key: "house", label: "Blizzard house", render: (r) => h("span", { title: r.house_market || null }, r.house, r.name ? h("div", { class: "sub" }, r.name) : null,
        h("div", { class: "narrow-only mt-6", "data-csv": "" }, statusCell(r), h("div", { class: "mt-6" }, actions(r)))) },        // on a phone the action is here, not two scroll-widths away (H5)
      { key: "status", label: "Status", render: statusCell },
      { key: "market", label: "Filed under / candidate", render: (r) => r.market ? h("span", {}, r.market)
        : r.candidate ? h("span", {}, r.candidate, h("div", { class: "sub" }, "runner-up: " + (r.runner_up || "unknown"))) : h("span", { class: "muted" }, "no candidate yet") },
      { key: "text", label: "Evidence", render: (r) => h("span", { class: "ws-normal" }, r.text || "") },
      { key: "_act", label: "", cls: "narrow-hide", render: actions }], houses, { id: "houses-map", label: "Blizzard houses and the market each is filed under", sort: null })
      : emptyState("No Blizzard house known yet", "Houses appear after a Blizzard sync. Each is matched to your market by comparing its listings with your own in-game scans."),
    h("h4", { class: "m-h4" }, "Latest decisions and evidence"),
    audit.length ? table([
      { key: "at", label: "When", sortVal: (r) => r.at, render: (r) => h("span", { title: new Date(r.at).toLocaleString() }, age(r.at)) },
      { key: "kind", label: "What", render: (r) => HOUSE_AUDIT_KIND[r.kind] || r.kind },
      { key: "actor", label: "By", render: (r) => r.actor === "user" ? "you" : "automatic" },
      { key: "house", label: "House" }, { key: "market_id", label: "Market" },
      { key: "overlap", label: "Overlap", num: true, render: (r) => r.overlap == null ? h("span", { class: "muted" }, "–") : pct(r.overlap) }],
      audit.slice(0, 10), { id: "houses-audit", label: "House mapping audit trail, newest first", sort: null })
      : h("p", { class: "sub" }, "No decision or evidence recorded yet.")];
}
function houseCard(st) {
  const body = h("div", {}, loading("Loading the Blizzard houses…"));
  const load = async () => {
    body.replaceChildren(loading("Loading the Blizzard houses…"));
    try { const d = await api("/api/houses"); body.replaceChildren(...housesView(d, load)); }
    catch (e) { body.replaceChildren(...retryBox(e, load)); }
  };
  load();
  const hm = st && st.house_match;
  return card(["Blizzard houses", info("Blizzard's API numbers its houses without saying which realm type they belong to. Gold Intel compares each house's listings with your own in-game scans from around the same time; a house is filed under your market only after enough independent scans agree, or when you confirm it here. Every change is recorded and can be undone. Confirm and Undo show what would move first; nothing changes until you confirm that.")],
    body, hm && (hm.report || []).length ? h("details", {}, h("summary", {}, "Latest scan comparison"),
      table([{ key: "market", label: "Your market" }, { key: "house", label: "Blizzard house" },
        { key: "overlap", label: "Shared listings", num: true, render: (r) => r.overlap === null ? "n/a" : pct(r.overlap) },
        { key: "result", label: "Result" }], hm.report.flatMap((e) => (e.candidates || [{ house: "—", overlap: null }]).map((c) => ({ market: e.market, result: e.result, ...c }))), { id: "houses" })) : null);
}

function backfillCard(st) {
  const b = st.ahfyi_backfill;
  const msg = h("div", { class: "note" });
  const body = b
    ? [h("div", { class: "row" }, h("span", { class: "pill " + (b.state === "idle" ? "ok" : /stopped/.test(b.state) ? "bad" : "warn") }, b.state),
        h("span", {}, `${b.done} / ${b.total} items · ${b.days} days of history added · ${b.errors} errors`)),
       h("div", { class: "sub" }, "Last run ", age(b.finished_at || b.started_at), b.markets && b.markets.length ? " · markets: " + b.markets.join(", ") : "")]
    : [h("div", { class: "sub" }, "No backfill has run yet. It starts about 20 seconds after the app starts, then hourly.")];
  return card(["Price history from auctionhouse.fyi", info("Fetches 7 days of daily history and the latest price for items seen in your markets, busiest first, at about 48 requests/minute (their anonymous limit is 60). Your own scans always win for any day.")],
    ...body,
    h("div", { class: "row mt-8" }, h("button", { onclick: async () => {
      try { await post("/api/backfill/ahfyi", {}); msg.textContent = "Started. Progress updates here; tools refresh automatically as history arrives."; }
      catch (e) { msg.textContent = e.message; } } }, "Fetch history now")), msg);
}

// "Use my disenchant rates" (disenchanting/rates.py): on by default; your rates are used per band once you have
// enough disenchants of it (blended with typical below that). Every disenchant value follows it, in game too.
function deRatesCard(settings) {
  const on = h("input", { type: "checkbox", checked: settings["de.my_rates"] !== false });
  const minN = h("input", { type: "number", min: 5, max: 500, value: settings["de.min_n"] ?? 20, class: "w-70" });
  const m = h("span", { class: "note" });
  const save = (body, what, set, prev, key) => saveControl(() => post("/api/settings", body), { what, ok: () => { m.textContent = "Saved. The game gets it with the next data file."; },
    set, prev, reload: async () => (await api("/api/settings"))[key] });
  on.addEventListener("change", () => save({ "de.my_rates": on.checked }, "Use my disenchant rates", (v) => { on.checked = v !== false; }, !on.checked, "de.my_rates"));
  minN.addEventListener("change", () => save({ "de.min_n": Math.round(+minN.value) || 20 }, "disenchants per band", (v) => { minN.value = v ?? 20; }, settings["de.min_n"], "de.min_n"));
  return card(["Disenchant rates", info("What an item disenchants into, everywhere (item tooltips, the Item page, the Disenchant finder, the Profession Planner, the game's tooltip and Item intel): per item band, your own rates from your recorded disenchants (Disenchant Tracker) once you have enough of that band; below that they're blended with typical (your weight n / (n + 20)); with none, or with this off, typical rates.")],
    h("label", { class: "row gap-6 ai-c" }, on, "Use my disenchant rates"),
    h("label", { class: "row gap-6 ai-c mt-6" }, "Your rates alone from ", minN, " disenchants per band"), m,
    h("p", { class: "note" }, "Rates are averages over many disenchants: one disenchant can give more or less. See them per band on the ", h("a", { href: "#/detracker" }, "Disenchant Tracker"), "."));
}
// Settings in five groups, each a tab of the Settings entry in NAV (Stage 8, audit M5); #/settings stays the first one.
// Every card is the same as before, only grouped; no stored value changes.
// ── 0.25.0 wave B pages: weekly patterns, missed deals, alts & idle stock, session plan, data health, undercut model
// validation. Read-only evidence pages: every figure is the payload's own (never a 0 for a missing value), every
// economic figure carries its evidence class, confidence and data age where the payload has them, and nothing here
// acts in game. Shared pieces first. ─────────────────────────────────────────────────────────────────────────────
// Evidence class (verified / observed / calculated / estimate / speculative): a word chip, the meaning in its tip.
const EVIDENCE = {
  verified: ["ev-obs", "verified", "Checked in the game client."],
  observed: ["ev-obs", "observed", "Read from Blizzard's auction data or your own addon data."],
  "observed pattern": ["ev-obs", "observed pattern", "A rhythm seen in 4 or more weeks of this house's prices."],
  calculated: ["ev-calc", "calculated", "Arithmetic on observed values; the inputs are estimates where they say so."],
  estimate: ["ev-est", "estimate", "A model's projection from current or past prices, not a recorded result."],
  speculative: ["ev-spec", "speculative", "Rests on an assumption about other players or an unverified game mechanic."],
  // TSM users' recorded sales (Umbral Market / TSM's files): observed by someone else, never checked here
  third_party: ["ev-obs", "observed (third-party sample)", "TradeSkillMaster users' recorded sales: a sample of the market (only TSM users, only what their addon saw), not every sale, and not checked in game."],
};
function evidenceTag(cls) {
  if (!cls) return noData("No evidence class given", "n/a");
  const [c, word, tip] = EVIDENCE[cls] || ["ev-calc", String(cls), ""];
  return tipped(h("span", { class: "pill ev " + c, "data-evidence": String(cls), role: "note", "aria-label": `Evidence: ${word}. ${tip}` }, word), "Evidence: " + word + ". " + tip);
}
const hoursText = (x) => x == null ? "n/a" : x < 1 ? Math.max(1, Math.round(x * 60)) + " min" : (Math.round(x * 10) / 10) + " h";
const msHours = (ms) => ms == null ? null : ms / 3600000;
const SVG_NS = "http://www.w3.org/2000/svg";
function svgEl(tag, attrs, text) {
  const e = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs || {})) if (v !== null && v !== undefined && v !== false) e.setAttribute(k, v);
  if (text !== undefined && text !== null) e.textContent = String(text);
  return e;
}
// A chart's numbers as a table, one click away (the chart's accessible alternative).
const chartTable = (summary, cols, rows, id, opts = {}) => h("details", { class: "chart-alt", "data-chart-table": id },
  h("summary", {}, summary), table(cols, rows, { id, label: summary, ...opts }));
// "Not live": a page reading an older payload says so once, in the stale note.
const oneLine = (s) => s ? String(s).replace(/^./, (x) => x.toUpperCase()) : "";
// a payload sentence that names a market by its id ("house forever.us.pvp.horde stale 92 h") reads its label instead
const houseWords = (s) => oneLine(String(s || "").replace(/\bforever\.[a-z]+\.[\w-]+(\.(alliance|horde|neutral))?\b/g, (m) => marketLabel(m)));

// ── Weekly patterns (services/patterns.py; docs/WEEKLY_PATTERNS.md) ─────────────────────────────────────────────
const WEEK_DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const WEEK_VIEW = { day_of_week: "Day of week", hour_of_week: "Hour of week" };
const WEEK_DEPOSIT = "The deposit depends on the item's vendor price and the listing length, and Forever's deposit formula is not confirmed.";
// what history there is against what a pattern needs: "14 of 21 days"
function weekHistory(hist, minWeeks) {
  const need = (minWeeks || 3) * 7, x = hist || {};
  const of = (n) => n == null ? null : n >= need ? `${n} days` : `${n} of ${need} days`;
  return [["Daily history", of(x.daily_days), `Days with a daily market value (UTC days). A weekday pattern needs ${minWeeks || 3}+ weeks behind every weekday.`],
    ["Hourly history", of(x.hourly_days), "Days with hourly values from complete Blizzard snapshots (kept 31 days, so hour-of-week patterns reach 4 weeks at most)."],
    ["Weeks needed", `${minWeeks || 3}+ per bucket`, "Each bucket (a weekday, or a block of hours) counts only with this many weeks behind it."]];
}
const bucketPick = (prof) => prof && (prof.pattern || null);
// the buy and sell windows are picked on the same weeks the spread is then measured on (in-sample), so a reported
// spread leans high (UI review M4); said wherever a pattern is shown. The evidence word is the payload's own.
const weekInSample = () => h("p", { class: "note", "data-week-insample": "1" }, h("b", {}, "In-sample. "),
  "The spread is measured on the same weeks it was chosen from, so it can overstate the effect.");
const weekVerdict = (prof) => !prof || !prof.verdict ? "" : prof.verdict === "pattern" ? "A pattern that beats noise" : oneLine(prof.verdict);
// one weekly profile in words, for the chart's accessible name
function weekSummary(prof, label, minWeeks) {
  const b = (prof && prof.buckets) || [];
  const ok = b.filter((x) => x.rel !== null && x.weeks >= minWeeks);
  if (!ok.length) return `${label}: not enough weeks in any bucket (${minWeeks} needed; the best-covered has ${prof ? prof.max_bucket_weeks ?? 0 : 0}).`;
  const lo = ok.reduce((a, x) => (x.rel < a.rel ? x : a)), hi = ok.reduce((a, x) => (x.rel > a.rel ? x : a));
  return `${label}, price against the centred 7-day median: cheapest ${lo.label} ${signedPct(lo.rel)} (${lo.weeks} weeks), dearest ${hi.label} ${signedPct(hi.rel)} (${hi.weeks} weeks). `
    + `${ok.length} of ${b.length} buckets have ${minWeeks}+ weeks; the others are greyed. ${prof.verdict ? weekVerdict(prof) + "." : ""}`;
}
// 7 bars around a zero line: dearer up, cheaper down, the value written on each bar; a bucket with fewer than
// minWeeks weeks is greyed and says its weeks. The buy and sell days of a reported pattern are marked in words.
function weekBarsChart(prof, minWeeks) {
  const b = (prof && prof.buckets) || [], pat = bucketPick(prof);
  const max = Math.max(0.01, ...b.filter((x) => x.rel !== null).map((x) => Math.abs(x.rel)));
  const step = 56, W = step * b.length, mid = 76, half = 46, H = 172;
  const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, class: "chart wk-chart", style: `max-width:${W}px`, role: "img", "aria-label": weekSummary(prof, "Day of week", minWeeks), "data-week-chart": "day" });
  svg.append(svgEl("line", { class: "axis", x1: 0, x2: W, y1: mid, y2: mid }));
  b.forEach((x, i) => {
    const cx = i * step + step / 2, v = x.rel, ok = v !== null && x.weeks >= minWeeks;
    const g = svgEl("g", { "data-bucket": x.bucket, "data-thin": ok ? null : "1" });
    g.append(svgEl("title", {}, `${x.label}: ${v === null ? "no value" : signedPct(v) + " vs the 7-day median"} · ${x.weeks} week(s)` + (ok ? "" : ` (fewer than ${minWeeks}: not used)`)));
    if (v === null) g.append(svgEl("rect", { class: "wk-bar none", x: cx - 16, y: mid - 1, width: 32, height: 2 }));
    else {
      const hh = Math.max(2, Math.round(half * Math.abs(v) / max)), y = v < 0 ? mid : mid - hh;
      g.append(svgEl("rect", { class: "wk-bar " + (ok ? (v < 0 ? "low" : v > 0 ? "high" : "zero") : "thin"), x: cx - 16, y, width: 32, height: hh, rx: 2 }));
      g.append(svgEl("text", { class: "wk-val" + (ok ? "" : " thin"), x: cx, y: v < 0 ? y + hh + 12 : y - 4, "text-anchor": "middle" }, signedPct(v)));
    }
    if (pat && (x.bucket === pat.buy_bucket || x.bucket === pat.sell_bucket)) g.append(svgEl("text", { class: "wk-mark", x: cx, y: 12, "text-anchor": "middle" }, x.bucket === pat.buy_bucket ? "buy" : "sell"));
    g.append(svgEl("text", { x: cx, y: H - 20, "text-anchor": "middle", class: "wk-lab" }, x.label));
    g.append(svgEl("text", { x: cx, y: H - 6, "text-anchor": "middle", class: "wk-weeks" + (ok ? "" : " thin") }, `${x.weeks} wk`));
    svg.append(g);
  });
  return svg;
}
// Hour of week: 7 rows (days) by 24 / block columns; each cell tinted by its level (cheaper / dearer), its value
// written in the cell when there is room, greyed under minWeeks, the buy and sell windows outlined and lettered.
function weekHeatmap(prof, blockHours, minWeeks) {
  const b = (prof && prof.buckets) || [], pat = bucketPick(prof);
  const cols = Math.max(1, Math.round(24 / (blockHours || 6))), roomy = cols <= 8;
  const cw = roomy ? 70 : Math.max(14, Math.floor(588 / cols)), ch = 26, left = 40, top = 18;
  const W = left + cols * cw, H = top + 7 * ch + 2;
  const max = Math.max(0.01, ...b.filter((x) => x.rel !== null && x.weeks >= minWeeks).map((x) => Math.abs(x.rel)));
  const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, class: "chart wk-chart wk-heat", style: `max-width:${W}px`, role: "img", "aria-label": weekSummary(prof, "Hour of week", minWeeks), "data-week-chart": "hour" });
  for (let c = 0; c < cols; c++) {
    if (!roomy && (c * blockHours) % 6) continue;
    svg.append(svgEl("text", { x: left + c * cw + (roomy ? cw / 2 : 0), y: 12, "text-anchor": roomy ? "middle" : "start", class: "wk-lab" }, String(c * blockHours).padStart(2, "0") + ":00"));
  }
  for (let d = 0; d < 7; d++) svg.append(svgEl("text", { x: 0, y: top + d * ch + ch / 2 + 4, class: "wk-lab" }, WEEK_DAYS[d]));
  for (const x of b) {
    const d = Math.floor(x.bucket / cols), c = x.bucket % cols, v = x.rel, ok = v !== null && x.weeks >= minWeeks;
    const pick = pat && (x.bucket === pat.buy_bucket ? "buy" : x.bucket === pat.sell_bucket ? "sell" : null);
    const cls = v === null ? "none" : !ok ? "thin" : v < 0 ? "low" : v > 0 ? "high" : "zero";
    const g = svgEl("g", { "data-bucket": x.bucket, "data-thin": ok ? null : "1" });
    g.append(svgEl("title", {}, `${x.label}: ${v === null ? "no value" : signedPct(v) + " vs the 7-day median"} · ${x.weeks} week(s)` + (ok ? "" : ` (fewer than ${minWeeks}: not used)`) + (pick ? ` · ${pick} window` : "")));
    g.append(svgEl("rect", { class: "wk-cell " + cls + (pick ? " wk-pick" : ""), x: left + c * cw + 1, y: top + d * ch + 1, width: cw - 2, height: ch - 2, rx: 2,
      "fill-opacity": ok ? (0.12 + 0.3 * Math.abs(v) / max).toFixed(2) : null }));
    if (roomy) g.append(svgEl("text", { x: left + c * cw + cw / 2, y: top + d * ch + ch / 2 + 4, "text-anchor": "middle", class: "wk-val" + (ok ? "" : " thin") },
      (pick ? (pick === "buy" ? "B " : "S ") : "") + (v === null ? "–" : ok ? signedPct(v) : `${x.weeks} wk`)));
    svg.append(g);
  }
  return svg;
}
const weekBucketCols = (minWeeks, pat) => [
  { key: "label", label: "Bucket" },
  { key: "rel", label: "Vs 7-day median", num: true, render: (x) => x.rel === null ? noData("No value in this bucket", "n/a") : signedPct(x.rel) },
  { key: "weeks", label: "Weeks", num: true },
  { key: "_use", label: "Used", render: (x) => x.rel === null || x.weeks < minWeeks ? h("span", { class: "muted" }, `no: fewer than ${minWeeks} weeks`)
    : pat && x.bucket === pat.buy_bucket ? "buy window" : pat && x.bucket === pat.sell_bucket ? "sell window" : "yes" }];
// a reported pattern in figures: when to buy and sell, the spread, the net after the cut (90% intervals), weeks
function weekPatternFigs(p, cut) {
  const ci = (x) => x ? `90%: ${signedPct(x[0])} to ${signedPct(x[1])}` : "no interval";
  const t = p.typical || {};
  return figs([["Buy in", p.buy_window, WEEK_VIEW[p.view] || p.view],
    ["Sell in", p.sell_window, p.hold_days != null ? `about ${p.hold_days} day(s) later` : null],
    ["Spread", [signedPct(p.spread), estTag()], ci(p.spread_ci90)],
    ["Net after the cut", [signedPct(p.net_after_cut), estTag()], `${ci(p.net_ci90)} · after the ${pct(cut)} AH cut · deposit not included`],
    t.buy_unit != null ? ["Typical buy / sell", h("span", {}, money(t.buy_unit), " / ", money(t.sell_unit)), "estimate: " + (t.basis || "")] : null,
    ["Evidence", evidenceTag(p.evidence), `${p.weeks} week(s) behind the pair · shuffle test p = ${p.p}`, { trust: p }]]);
}
function weeklyProfileView(d) {
  const minW = d.min_weeks || 3;
  const dow = d.day_of_week || {}, how = d.hour_of_week || {};
  const head = d.status === "not_enough_weeks"
    ? stateNote("info", [oneLine(d.note || "not enough weeks yet") + "."], { tag: "Too early", attrs: { "data-week-status": "not_enough_weeks" } })
    : d.status === "no_pattern" ? stateNote("info", [h("b", {}, "No weekly pattern. "), "Tested: no rhythm in this item's prices beats noise (or it is under 2% best to worst). Buy or sell on any day."], { tag: "Tested", attrs: { "data-week-status": "no_pattern" } })
      : d.status === "no_data" ? emptyState("No price history for this item at this house.", "Weekly patterns need daily and hourly prices; they build up as scans arrive.")
        : null;
  const best = d.best;
  return h("div", { class: "wk-profile", "data-week-status": d.status },
    head,
    statStrip(weekHistory(d.history, minW)),
    best ? h("div", { class: "wk-best", "data-week-best": "1" }, h("h4", {}, "Pattern: ", WEEK_VIEW[best.view] || best.view), weekPatternFigs(best, d.cut), weekInSample()) : null,
    d.status === "no_data" ? null : [
      h("h4", { class: "wk-h" }, "Day of week ", h("span", { class: "sub m-0" }, "(UTC days)")),
      weekBarsChart(dow, minW),
      h("div", { class: "sub" }, weekVerdict(dow) + (dow.p != null ? ` · shuffle test p = ${dow.p}` : "")),
      chartTable("Day of week as a table", weekBucketCols(minW, bucketPick(dow)), dow.buckets || [], "wk-dow"),
      h("h4", { class: "wk-h" }, "Hour of week ", h("span", { class: "sub m-0" }, `(${d.block_hours} h blocks, ${d.tz || "your zone"})`)),
      weekHeatmap(how, d.block_hours || 6, minW),
      h("div", { class: "sub" }, weekVerdict(how) + (how.p != null ? ` · shuffle test p = ${how.p}` : "")),
      chartTable("Hour of week as a table", weekBucketCols(minW, bucketPick(how)), how.buckets || [], "wk-how"),
      h("div", { class: "wk-legend", "aria-hidden": "true" }, h("span", { class: "wk-key low" }), " cheaper than usual ", h("span", { class: "wk-key high" }), " dearer ",
        h("span", { class: "wk-key thin" }), ` fewer than ${minW} weeks (not used)`, best ? [" ", h("span", { class: "wk-key pick" }), " buy (B) / sell (S) window"] : null)],
    h("p", { class: "note", "data-week-deposit": "1" }, h("b", {}, "Deposit not included. "), `Spreads are after the ${pct(d.cut)} AH cut. ` + WEEK_DEPOSIT),
    h("p", { class: "note", "data-week-fp": "1" }, "Each view is a shuffle test at p ≤ 0.01: about 1 test in 100 passes by chance, so a pattern on one item can be luck. "
      + "The 90% interval and the 2% minimum cut such hits further but do not remove them. " + (d.caveat || "")),
    d.data_as_of ? h("div", { class: "sub" }, "Newest data ", age(d.data_as_of), " · ", d.method || "") : null);
}
function weeklyProfileCard(key) {
  const title = ["Weekly pattern", estTag(), info("Is this item regularly cheaper on some days or hours of the week and dearer on others? Each day or block of hours is compared with the median of the 7 days around it, week by week; a pattern is reported only when it beats shuffling the labels within each week (p ≤ 0.01), clears 2% and its 90% interval stays above 0, over 3+ weeks per bucket. After the AH cut; the deposit is not included.")];
  return lazyCard(title, async () => weeklyProfileView(await api("/api/items/" + encodeURIComponent(key) + "/weekly?" + mq(tzQuery()))));
}
function patternsView(d) {
  const minW = d.min_weeks || 3;
  const counts = `${d.items ?? 0} item(s) checked, ${d.tested} profile(s) tested, ${d.permutation_tested} through the shuffle test, ${d.significant} beat noise, ${d.unprofitable_after_cut} did not survive the ${pct(d.cut)} AH cut.`;
  const fp = h("p", { class: "note", "data-week-fp": "1" }, h("b", {}, "Expected false positives: about " + d.expected_false_positives + ". "),
    `${d.permutation_tested} shuffle test(s) at p ≤ 0.01 means about 1 in 100 passes by chance; the 90% interval and the 2% minimum cut such hits further but do not remove them.`);
  const dep = h("p", { class: "note", "data-week-deposit": "1" }, h("b", {}, "Deposit not included. "), `Net is after the ${pct(d.cut)} AH cut. ` + WEEK_DEPOSIT);
  let body;
  if (d.status === "not_enough_weeks") {
    body = [stateNote("info", [oneLine(d.note || "not enough weeks yet") + ". Nothing is invented from a week or two of data: patterns appear here once every bucket has " + minW + "+ weeks."], { tag: "Too early", attrs: { "data-week-status": "not_enough_weeks" } }),
      statStrip(weekHistory(d.history, minW))];
  } else if (d.status === "no_pattern") {
    body = [emptyState("No weekly pattern at this house that beats noise and survives the AH cut.", counts, { attrs: { "data-week-status": "no_pattern" } }), statStrip(weekHistory(d.history, minW))];
  } else {
    body = [h("div", { class: "mb-8" }, statStrip(weekHistory(d.history, minW))),
      table([
        { key: "name", label: "Item", fixed: true, clip: true, render: (r) => itemLink(r.item_key, r.name) },
        { key: "net_after_cut", label: "Net after cut", num: true, tip: `After the ${pct(d.cut)} AH cut, before the deposit (not included)`, render: (r) => h("span", {}, trend(r.net_after_cut), h("div", { class: "sub" }, r.net_ci90 ? `${signedPct(r.net_ci90[0])} to ${signedPct(r.net_ci90[1])}` : "no interval")) },
        { key: "buy_window", label: "Buy in", render: (r) => h("span", {}, r.buy_window, h("div", { class: "sub" }, r.view === "hour_of_week" ? `hour of week (${d.tz})` : "day of week (UTC)")) },
        { key: "sell_window", label: "Sell in", render: (r) => h("span", {}, r.sell_window, h("div", { class: "sub" }, r.hold_days != null ? `about ${r.hold_days} d later` : "")) },
        { key: "spread", label: "Spread", num: true, prio: 2, render: (r) => h("span", {}, signedPct(r.spread), h("div", { class: "sub" }, r.spread_ci90 ? `${signedPct(r.spread_ci90[0])} to ${signedPct(r.spread_ci90[1])}` : "")) },
        { key: "_typ", label: "Typical buy / sell", num: true, prio: 2, sortVal: (r) => (r.typical || {}).net_unit ?? null, render: (r) => { const t = r.typical || {}; return t.buy_unit == null ? noData("No recent daily value", "n/a") : h("span", { title: "Estimate: " + (t.basis || "") }, money(t.buy_unit), " / ", money(t.sell_unit)); } },
        { key: "evidence", label: "Evidence", sortVal: (r) => r.weeks, render: (r) => h("span", {}, evidenceTag(r.evidence), h("div", { class: "sub" }, `${r.weeks} week(s) · p = ${r.p}`)) }],
      d.patterns, { id: "patterns", trust: true, wrapClass: "fit-table fit-sub", label: "Weekly patterns at this house", sort: { key: "net_after_cut", asc: false },
        detail: (r) => `${WEEK_VIEW[r.view]}: buy in ${r.buy_window} (${signedPct(r.buy_rel)}), sell in ${r.sell_window} (${signedPct(r.sell_rel)}). Shuffle test p = ${r.p}; ${r.weeks} week(s). Deposit not included: ${r.deposit_note ? r.deposit_note.replace(/^not included: /, "") : WEEK_DEPOSIT}.` }),
      h("p", { class: "sub" }, counts), weekInSample()];
  }
  return panel(["Weekly patterns", estTag(), info("Items that are regularly cheaper on some days (or hours) of the week and dearer on others, after the AH cut, only where the rhythm beats noise over 3+ weeks per bucket. Days are UTC days; hours are in your time zone. Click a row for the detail; each item's page shows its full weekly profile.")],
    { class: "wk-house", tools: [d.data_as_of ? h("span", { class: "sub nowrap" }, "Newest data ", age(d.data_as_of)) : null].filter(Boolean) },
    ...body, fp, dep, h("p", { class: "note" }, d.caveat || ""));
}
route("patterns", "Weekly patterns", async () => {
  if (!state.market) return noMarket();
  return h("div", { class: "grid" }, patternsView(await api("/api/patterns?" + mq(tzQuery()))));
});

// ── Missed deals (services/missed.py; docs/MISSED_DEALS.md) ──────────────────────────────────────────────────────
const DEAL_STATUS = { missed: ["bad", "missed", "Gone, and no look of yours fell between its first sighting and the snapshot that found it gone."],
  vanished: ["warn", "vanished", "Gone. There is no record of when you looked, so it is not called missed."],
  seen: ["ok", "seen", "A look of yours fell while it was there, or you opened its alert in time."],
  unclear: ["", "unclear", "Your only look came after its last sighting but before it was found gone."],
  live: ["ok", "still listed", "Still there at the latest snapshot."],
  unknown: ["", "unknown", "No later evidence either way."] };
const DEAL_FAMILY = { flip: "Flip", ah_vendor: "AH → vendor", vendor_ah: "Vendor → AH", cross: "Neutral ⇄ Faction", disenchant: "Disenchant", swing: "Swing" };
const MISSED_DAYS = [[1, "1 day"], [7, "7 days"], [14, "14 days"], [30, "30 days"]];
const profitSum = (p) => !p ? noData("Not known: no record of when you looked", "not known")
  : p.sum == null ? noData(p.unknown ? `${p.unknown} deal(s) without a profit estimate` : "No deals", "n/a")
    : h("span", {}, money(p.sum), h("div", { class: "sub" }, `${p.known} priced` + (p.unknown ? `, ${p.unknown} not` : "")));
// "Est. profit missed" sums only the missed deals that carry a profit estimate: when some have none the figure is
// partial and says so ("· 2 of 3 priced"); when none has one it is not known, never 0 (UI review L6)
function missedProfitMetric(d) {
  const t = d.totals || {};
  let priced = 0, unpriced = 0, counted = false;
  for (const s of d.strategies || []) { const p = s.missed_profit; if (p) { counted = true; priced += p.known || 0; unpriced += p.unknown || 0; } }
  if (!counted) for (const x of d.deals || []) if (x.status === "missed") { counted = true; if (x.profit == null) unpriced++; else priced++; }
  const all = priced + unpriced;
  const sub = "at the prices then, not today's; not what you could have made";
  const value = t.missed_profit == null ? null : !t.missed ? "none"
    : counted && !priced ? noData(`None of the ${t.missed} missed deal(s) has a profit estimate`, "not known") : money(t.missed_profit);
  const part = counted && t.missed && priced && unpriced ? h("b", { "data-missed-priced": `${priced}/${all}` }, `partial: ${priced} of ${all} priced · `) : null;
  return metric(["Est. profit missed", estTag()], value, [part, sub], { why: "Not known" });
}
function missedView(d, days, reload) {
  const known = !!(d.looks && d.looks.known);
  const gone = known ? "missed" : "vanished";
  const seg = h("div", { class: "seg", role: "group", "aria-label": "Window" }, MISSED_DAYS.map(([v, l]) =>
    h("button", { type: "button", class: v === days ? "on" : "", "aria-pressed": v === days ? "true" : "false", onclick: () => reload(v) }, l)));
  const t = d.totals || {};
  const banner = known ? null : stateNote("info", [d.looks && d.looks.note ? oneLine(d.looks.note) + ". " : [h("b", {}, "No record of when you looked: "), "deals that vanished are listed as vanished, not as missed. "],
    "Opening this dashboard, opening an alert, an addon scan or opening the AH in game all count as a look."], { tag: "Vanished, not missed", attrs: { "data-looks": "unknown" } });
  const fastest = (d.fastest || []);
  const fastPanel = panel(["Vanish fastest", info("Strategies whose deals disappear fastest, by median lifetime (from the first sighting to the snapshot that found the deal gone: an upper bound at snapshot resolution). Checking that often catches every deal that lasts that long or longer (about half, by this upper-bound measure) and some of the shorter ones. Needs 3+ vanished deals per strategy.")],
    { class: "missed-fast" },
    fastest.length ? h("ol", { class: "fast-list" }, fastest.map((f) => h("li", { "data-fast": f.strategy },
      h("b", {}, f.strategy), `: half are gone within ${hoursText(f.median_lifetime_h)} (${f.lifetimes_measured} measured). `,
      `Check about every ${hoursText(f.check_every_h)}, or let an alert tell you: `, h("a", { href: "#/settingskeys" }, "set up alerts")))) :
      emptyState("Not enough vanished deals to measure how fast they go.", "A strategy needs 3+ vanished deals in the window; try a longer window."),
    h("p", { class: "note" }, "Alerts are pushed when new data lands (desktop or Discord, Settings → Keys, AI & alerts): faster than visiting the dashboard more often."));
  const stratCols = [
    { key: "strategy", label: "Strategy", fixed: true },
    { key: "deals", label: "Deals", num: true },
    { key: "live", label: "Still listed", num: true, prio: 3 },
    ...(known ? [{ key: "seen", label: "Seen", num: true, prio: 2 }, { key: "unclear", label: "Unclear", num: true, prio: 3 }] : []),
    { key: "vanished", label: known ? "Gone" : "Vanished", num: true },
    ...(known ? [{ key: "missed", label: "Missed", num: true, render: (r) => r.missed == null ? noData("Not known", "not known") : String(r.missed) }] : []),
    { key: known ? "_mp" : "_vp", label: known ? "Est. profit missed" : "Est. profit vanished", num: true, tip: "Estimated at the prices when each deal was seen, not today's; the gold the deals advertised, not what you could have made",
      sortVal: (r) => ((known ? r.missed_profit : r.vanished_profit) || {}).sum ?? null, render: (r) => profitSum(known ? r.missed_profit : r.vanished_profit) },
    { key: "median_lifetime_h", label: "Median life", num: true, render: (r) => r.median_lifetime_h == null ? noData("Needs 3+ vanished deals", "n/a") : "≤ " + hoursText(r.median_lifetime_h) },
    { key: "fastest_lifetime_h", label: "Fastest", num: true, prio: 2, render: (r) => r.fastest_lifetime_h == null ? "n/a" : "≤ " + hoursText(r.fastest_lifetime_h) },
    { key: "evidence", label: "Evidence", prio: 3, render: (r) => evidenceTag(r.evidence) }];
  // Item, then what happened (Status, Lasted, Est. profit): those stay in view at 390 px; First seen, Buy at most and
  // Why gone have the lowest priority and fold first (UI review M6). The table still sorts newest first.
  const dealCols = [
    { key: "name", label: "Item", fixed: true, clip: true, render: (r) => itemLink(r.item_key, r.name) },
    { key: "status", label: "Status", render: (r) => { const [k, w, tip] = DEAL_STATUS[r.status] || ["", r.status, ""]; return tipped(h("span", { class: "pill " + k, "data-deal-status": r.status }, w), tip); } },
    { key: "lifetime_h", label: "Lasted", num: true, tip: "From the first sighting to the snapshot that found it gone: an upper bound at snapshot resolution", render: (r) => r.lifetime_h == null ? (r.status === "live" ? "still listed" : "n/a") : h("span", { title: `at least ${hoursText(r.lifetime_min_h)} (to its last sighting)` }, "≤ " + hoursText(r.lifetime_h)) },
    { key: "profit", label: "Est. profit then", num: true, tip: "The source's own estimate at the prices when it was seen, not today's", render: (r) => r.profit == null ? noData(oneLine(r.profit_basis) || "No profit estimate", "unknown") : h("span", { title: oneLine(r.profit_basis) }, softPnl(r.profit, "estimate at the prices then")) },
    { key: "strategy_label", label: "Strategy", render: (r) => r.strategy_label || DEAL_FAMILY[r.family] || r.family },
    { key: "first_seen", label: "First seen", prio: 2, sortVal: (r) => r.first_seen, render: (r) => h("span", { title: new Date(r.first_seen).toLocaleString() }, age(r.first_seen)) },
    { key: "buy_max", label: "Buy at most", num: true, prio: 2, render: (r) => money(r.buy_max) },
    { key: "gone_reason", label: "Why gone", wrap: true, prio: 2, render: (r) => r.gone_reason || "" }];
  return h("div", { class: "grid", "data-missed": known ? "known" : "unknown" },
    h("div", { class: "row wrap gap-8 ai-c" }, seg, h("span", { class: "sub m-0" }, `${d.snapshots} complete snapshot(s) in the window` + (d.latest_snapshot ? ", newest " + age(d.latest_snapshot) : "")), trustBadge(d)),
    banner,
    h("div", { class: "metric-row" },
      metric("Deals in the window", String(t.deals ?? 0), `from ${Object.entries(d.sources || {}).filter(([k, v]) => k !== "replayed" && v).map(([k, v]) => `${v} ${k}`).join(", ") || "no source"}`),
      metric(known ? "Gone" : "Vanished", t.vanished == null ? null : String(t.vanished), "bought, expired, cancelled or no longer eligible"),
      // without a record of your looks nothing is called missed: those two figures are left out, not shown as 0
      known ? metric("Missed", t.missed == null ? null : String(t.missed), `of ${t.vanished ?? 0} gone, no look of yours in time`) : null,
      known ? missedProfitMetric(d) : null),
    fastPanel,
    h("div", { class: "missed-top" },
      panel(["By strategy", info("Each deal counted once (one buy house, item and kind), however many snapshots, alerts or board rows saw it.")], { flush: true },
        table(stratCols, d.strategies || [], { id: "missed-strat", wrapClass: "fit-table", label: "Deals by strategy", empty: "No deals in this window.", trust: { row: (r) => ({ conf: r.conf, age: d.age, flags: ["estimate"] }) } }))),
    panel([known ? "Deals" : "Deals that vanished", info("Newest first. Click a row for where each sighting came from and why it ended.")], {},
      table(dealCols, d.deals || [], { id: "missed-deals", wrapClass: "fit-table", label: known ? "Deals" : "Deals that vanished", sort: { key: "first_seen", asc: false }, pageSize: 50,
        empty: d.note ? oneLine(d.note) + "." : "No deals recorded in this window.",
        detail: (r) => `${r.sightings} sighting(s) from ${(r.sources || []).join(", ")}; first ${new Date(r.first_seen).toLocaleString()}, last alive ${new Date(r.last_alive).toLocaleString()}` + (r.gone_at ? `, found gone ${new Date(r.gone_at).toLocaleString()} (${r.gone_reason})` : "") + `. Profit: ${r.profit_basis || "n/a"}.` })),
    h("p", { class: "note", "data-missed-caveat": "1" }, h("b", {}, "Estimates at the prices then. "), d.caveat || "", " Summing them gives the gold the deals advertised, not what you could have made: your gold, demand and the other buyers limit that."));
}
route("missed", "Missed deals", async () => {
  if (!state.market) return noMarket();
  const host = h("div", {});
  const load = async (days) => {
    store.set("missed.days", days);
    host.replaceChildren(loading("Reading the deals…"));
    try {
      const d = await api("/api/missed-deals?" + mq("&days=" + days));
      host.replaceChildren(d.status === "no_data" ? emptyPanel(oneLine(d.note || "No house with data yet") + ".", "Deals are recorded from alerts, the Opportunities board and replays as scans arrive.") : missedView(d, days, load));
    } catch (e) { host.replaceChildren(...retryBox(e, () => load(days))); }
  };
  const days0 = store.get("missed.days", 7);
  const d = await api("/api/missed-deals?" + mq("&days=" + days0));
  host.replaceChildren(d.status === "no_data" ? emptyPanel(oneLine(d.note || "No house with data yet") + ".", "Deals are recorded from alerts, the Opportunities board and replays as scans arrive.") : missedView(d, days0, load));
  return host;
});

// ── Alts & idle stock (services/alts.py; docs/ALT_OPPORTUNITIES.md) ─────────────────────────────────────────────
const ALT_KIND = { mats_to_alt: "Materials to an alt", wrong_house: "Wrong house", idle_stock: "Idle stock" };
const PHASE_WORD = { ah: "Auction house", post: "Auction house: post", mailbox: "Mailbox", vendor: "Vendor", craft: "Craft", travel: "Travel" };
// one press per AH action: the marker on every step that touches the auction house (never automated)
const onePress = () => tipped(h("span", { class: "pill one-press", "data-one-press": "1", role: "note", "aria-label": "One press per action: you press once in game for each auction" }, icon("tag"), " 1 press each"),
  "One hardware press per auction, by you in game. Nothing is bought, posted or mailed by the app.");
const stepWhere = (w) => /^forever\./.test(String(w || "")) ? marketLabel(w) : PHASE_WORD[w] || w || "";
function altSteps(steps) {
  return h("ol", { class: "alt-steps" }, (steps || []).map((s) => h("li", { "data-phase": s.phase },
    h("span", { class: "sub m-0" }, (PHASE_WORD[s.phase] || s.phase) + (s.where && s.where !== s.phase ? " · " + stepWhere(s.where) : "") + " · "),
    houseWords(s.text), s.presses ? h("span", { class: "sub m-0" }, ` (${s.presses} press${s.presses === 1 ? "" : "es"})`) : null, s.one_press_each ? [" ", onePress()] : null)));
}
function altCalc(r) {
  const c = r.calculation || {};
  const rows = Object.entries(c).filter(([k, v]) => k !== "formula" && (typeof v === "number" || typeof v === "string")).map(([k, v]) =>
    h("li", {}, k.replace(/_/g, " ") + ": ", /unit|cut|cost|revenue|value|proceeds/.test(k) && typeof v === "number" && !/rate/.test(k) ? money(v) : /rate/.test(k) && typeof v === "number" ? pct(v, 1) : String(v)));
  const held = (c.held_at_opportunity_cost || []).map((m) => h("li", {}, `held: ${m.quantity} × item ${m.item_id} at `, money(m.unit), ` (${m.basis}${m.house ? ", " + marketLabel(m.house) : ""})`));
  const bought = (c.bought || []).map((m) => h("li", {}, `bought: ${m.quantity ?? "?"} × ${m.name || "item " + m.item_id} at `, money(m.unit)));
  return [c.formula ? h("p", { class: "m-0" }, h("b", {}, "Formula: "), c.formula) : null, h("ul", { class: "note-list" }, ...rows, ...held, ...bought)];
}
function altDetail(r) {
  const tr = r.transfer || {};
  return h("div", { class: "alt-detail", "data-alt-detail": r.id },
    h("div", { class: "grid g2" },
      h("div", {}, h("h4", {}, "Steps"), altSteps(r.steps),
        r.time && r.time.minutes == null ? h("p", { class: "sub" }, "Time not measured: " + (r.time.reason || "no timing of yours yet") + ".") : null),
      h("div", {}, h("h4", {}, "How it is worked out"), ...altCalc(r),
        h("p", { class: "m-0", "data-transfer": tr.method || "" }, h("b", {}, "Transfer: "), tr.cost == null ? "cost not known, not taken off. " : ["", money(tr.cost), " taken off. "], tr.cost_note || tr.note || ""),
        (r.assumptions || []).length ? [h("h4", {}, "Assumptions"), h("ul", { class: "note-list" }, r.assumptions.map((a) => h("li", {}, a)))] : null)));
}
const altTrust = (r) => ({ conf: r.conf, age: r.data_age_s, flags: r.flags || [] });
// The "All" tab mixes profits with idle-stock proceeds, which are not a profit: profit rows sort among themselves by
// net gain, and idle stock always follows them, largest proceeds first (UI review L7). The table's sort leaves rows
// without a sort value (null) at the end, in the order given, in both directions; idle stock (and a profit row
// without a figure) is put in that order here. A single-kind tab sorts on its own figure.
const ALT_IDLE_LAST = (a, b) => (a.kind === "idle_stock") - (b.kind === "idle_stock") || (a.kind === "idle_stock"
  ? (b.net_proceeds ?? -Infinity) - (a.net_proceeds ?? -Infinity) : (a.net_profit == null) - (b.net_profit == null) || (b.net_profit ?? 0) - (a.net_profit ?? 0));
function altsTable(rows, kind = "all") {
  if (kind === "all") rows = rows.slice().sort(ALT_IDLE_LAST);
  return table([
    { key: "label", label: "Opportunity", fixed: true, render: (r) => h("span", {}, r.item_id ? itemLink(r.item_id, r.name) : (r.name || ""), h("div", { class: "sub" }, ALT_KIND[r.kind] || r.label)) },
    { key: "_chars", label: "Characters", wrap: true, prio: 2, render: (r) => (r.characters || []).map((c) => c.name + (c.role ? ` (${c.role})` : "")).join(", ") },
    { key: "net_profit", label: "Net gain / proceeds", num: true, tip: "Profit rows: the gain over the simple alternative, after cuts. Idle stock: what selling brings in after the cut (proceeds, not profit). Under All, idle stock is listed after the profit rows (largest proceeds first), never sorted in among them",
      sortVal: (r) => r.kind === "idle_stock" ? (kind === "idle_stock" ? r.net_proceeds ?? null : null) : r.net_profit ?? null,
      render: (r) => r.kind === "idle_stock" ? h("span", { "data-idle": "1", title: oneLine(r.net_profit_reason) }, money(r.net_proceeds), estTag("proceeds"), h("div", { class: "sub" }, r.expected_gold_per_day == null ? "gold/day n/a" : [money(r.expected_gold_per_day), " a day"]))
        : r.net_profit == null ? noData(oneLine(r.net_profit_reason) || "Not computed", "n/a") : h("span", {}, r.evidence_class === "speculative" ? softPnl(r.net_profit) : pnl(r.net_profit), estTag()) },
    { key: "p10", label: "Worst likely", num: true, prio: 2, render: (r) => r.kind === "idle_stock" ? h("span", { class: "muted" }, "not a profit") : r.p10 == null ? noData("No worst case", "n/a") : pnl(r.p10) },
    { key: "capital", label: "Gold tied up", num: true, prio: 3, render: (r) => money(r.capital) },
    { key: "days", label: "Days", num: true, prio: 3, render: (r) => r.days == null ? "n/a"
      : h("span", { class: "nowrap" }, String(r.days), xsMark(r.demand_external || (r.demand && r.demand.demand_external))) },
    { key: "_time", label: "Time", num: true, prio: 3, render: (r) => r.time && r.time.minutes != null ? `${r.time.minutes} min` : h("span", { class: "muted", title: (r.time && r.time.reason) || "Not measured" }, "untimed") },
    { key: "evidence_class", label: "Evidence", render: (r) => evidenceTag(r.evidence_class) }],
  rows, { id: "alts", trust: { row: altTrust }, label: "Gold you hold but aren't using", sort: { key: "net_profit", asc: false }, detail: altDetail, arrows: true, empty: "Nothing of this kind right now." });
}
function altsView(d, f, reload) {
  if (!d.available) {
    return h("div", { class: "grid" }, emptyState("Needs what your characters hold: no inventory from the addon yet.", oneLine(d.unavailable_reason || "") + (d.unavailable_reason ? ". " : ""), { card: true, role: "status", attrs: { "data-alts": "unavailable" } }),
      panel("Set up the addon", {}, h("ol", { class: "note-list", "data-addon-help": "1" },
        h("li", {}, "Install the GoldIntel addon (", h("a", { href: "#/settingssync" }, "Settings → Sync & sharing"), " shows where the data file is read from)."),
        h("li", {}, "Log in on each character and open the bags, the bank and the mailbox once; open the auction house for your auctions."),
        h("li", {}, "Type /gi save (or log out); the dashboard imports the file by itself."),
        h("li", {}, "Come back here: materials an alt can craft, stock that sells better at another house and stock you have not listed show up.")),
        h("p", { class: "note" }, "Until then nothing is counted: this page shows no 0 for what it cannot see.")));
  }
  const kinds = [["all", "All"], ...(d.kinds || Object.keys(ALT_KIND)).map((k) => [k, ALT_KIND[k] + (d.counts && d.counts[k] != null ? ` (${d.counts[k]})` : "")])];
  const who = h("select", { "aria-label": "Character", onchange: (e) => reload({ ...f, character: e.target.value }) },
    h("option", { value: "" }, "All characters"), (d.characters || []).map((c) => h("option", { value: String(c.id), selected: String(c.id) === String(f.character || "") }, c.name + (c.home ? ` (${marketLabel(c.home)})` : ""))));
  const sk = Object.entries(d.skipped || {}).flatMap(([k, m]) => Object.entries(m || {}).map(([why, n]) => `${ALT_KIND[k] || k}: ${n} skipped (${why})`));
  const inv = d.inventory || {};
  const any = (d.rows || []).length > 0;
  return h("div", { class: "grid", "data-alts": "available" },
    filterBar(field("Character ", who), h("span", { class: "sub m-0" }, inv.newest_at ? ["Inventory recorded ", age(inv.newest_at), ` · ${inv.characters} character(s)`] : "")),
    any ? panel(["Gold you already hold", info("What you hold but aren't using: materials an alt's profession turns into more gold than selling them, stock that sells for more at another house you reach, and stock held 14+ days with no listing. Profits are the gain over the simple alternative (selling at home), after cuts; idle stock shows what selling brings in, not a profit. Click a row for the steps, the formula and the assumptions.")],
      { tabs: kinds.map(([k, l]) => ({ key: k, label: l, render: () => altsTable((d.rows || []).filter((r) => k === "all" || r.kind === k), k) })), storeKey: "alts.kind", class: "alts-panel" })
      : emptyState(oneLine(d.empty_reason || "Nothing found in what your characters hold now") + ".", "This changes as your bags, bank and mail change (the addon records them).", { card: true, role: "status", attrs: { "data-alts-empty": "1" } }),
    sk.length ? h("p", { class: "note", "data-skipped": "1" }, "Left out: " + sk.join("; ") + ".") : null,
    any ? xsCreditsOf(d) : null,
    h("ul", { class: "note-list" }, (d.notes || []).map((n) => h("li", {}, n))));
}
route("alts", "Alts & idle stock", async () => {
  const f = { character: store.get("alts.char", "") };
  const host = h("div", {});
  const q = (x) => "/api/alts" + (x.character ? "?characters=" + encodeURIComponent(x.character) : "");
  const reload = async (x) => {
    store.set("alts.char", x.character || "");
    host.replaceChildren(loading("Reading what your characters hold…"));
    try { host.replaceChildren(altsView(await api(q(x)), x, reload)); } catch (e) { host.replaceChildren(...retryBox(e, () => reload(x))); }
  };
  host.replaceChildren(altsView(await api(q(f)), f, reload));
  return host;
});

// ── Session plan (services/session_plan.py; docs/SESSION_PLANNER.md) ─────────────────────────────────────────────
const PLAN_CODE = { time: "time", gold: "gold", bag_space: "bag space", overlap: "same stock", untimed: "untimed", characters: "characters", no_profit: "no profit" };
const PLAN_NO_AUTO = "No automation; one press per AH action.";
// The checklist's ticks: yours, on this screen only (kept in this browser). They never send, buy, post or mail
// anything. A tick belongs to the step itself (its action, phase, place, character and words: planStepId), not to its
// number: a re-plan renumbers the steps, and a tick must not move to another step (UI review M5). Changing the
// plan's inputs (minutes, gold, bag slots, characters, untimed, house) starts a fresh checklist.
const fnv1a = (s) => { let x = 0x811c9dc5; for (let i = 0; i < s.length; i++) { x ^= s.charCodeAt(i); x = Math.imul(x, 0x01000193) >>> 0; } return x.toString(16).padStart(8, "0"); };
const planStepId = (s) => fnv1a([s.action_id ?? "", s.phase ?? "", s.where ?? "", s.character ?? "", s.text ?? ""].join("␟"));
const PlanTicks = {
  KEY: "plan.ticks",
  mem: null,
  // ticks for these inputs (a signature string); other inputs' ticks are dropped
  get(sig) {
    if (this.mem && this.mem.sig === sig) return this.mem.ids;
    let v = null; try { v = store.get(this.KEY, null); } catch { v = null; }
    const same = v && typeof v === "object" && v.sig === sig && Array.isArray(v.ids);
    this.mem = { sig, ids: new Set(same ? v.ids : []) };
    if (!same) { try { store.set(this.KEY, { sig, ids: [] }); } catch { /* in memory only */ } }
    return this.mem.ids;
  },
  set(sig, id, on) { const s = this.get(sig); if (on) s.add(id); else s.delete(id); try { store.set(this.KEY, { sig, ids: [...s] }); } catch { /* in memory only */ } },
};
// the inputs one plan was asked for, as one string (the ticks' scope)
const planInputsSig = (x) => JSON.stringify([x.market || "", x.minutes || "", x.gold ?? "", x.bag_slots || "", (x.characters || []).slice().sort(), !!x.untimed]);
function planChecklist(d, sig) {
  const acts = new Map((d.actions || []).map((a) => [a.id, a]));
  sig = sig || planInputsSig({ market: d.market_id, ...(d.inputs || {}) });
  const ticks = PlanTicks.get(sig);
  const out = [];
  let group = null, list = null;
  const done = h("span", { class: "sub m-0", role: "status", "data-plan-done": "1" });
  const work = (d.steps || []).filter((s) => s.phase !== "travel");
  const count = () => { done.textContent = `${work.filter((s) => ticks.has(planStepId(s))).length} of ${work.length} steps ticked`; };
  for (const s of d.steps || []) {
    if (s.phase === "travel") {
      out.push(h("div", { class: "plan-travel", role: "separator", "aria-label": houseWords(s.text), "data-plan-travel": "1" }, h("span", {}, houseWords(s.text)), s.minutes_note ? h("span", { class: "sub m-0" }, " · " + s.minutes_note) : null));
      group = null; continue;
    }
    const g = (s.phase_label || PHASE_WORD[s.phase] || s.phase) + (s.where && /^forever\./.test(s.where) ? " · " + marketLabel(s.where) : "");
    if (g !== group) { group = g; list = h("ul", { class: "plan-list", "aria-label": g }); out.push(h("h4", { class: "plan-group" }, g), list); }
    const a = acts.get(s.action_id) || {};
    const id = `plan-step-${s.n}`, sid = planStepId(s);
    const box = h("input", { type: "checkbox", id, checked: ticks.has(sid), onchange: (e) => { PlanTicks.set(sig, sid, e.target.checked); li.classList.toggle("ticked", e.target.checked); count(); } });
    const li = h("li", { class: "plan-step" + (ticks.has(sid) ? " ticked" : ""), "data-step": s.n, "data-step-id": sid },
      box, h("label", { for: id }, houseWords(s.text), s.character ? h("span", { class: "sub m-0" }, ` · ${s.character}`) : null),
      h("span", { class: "plan-meta" },
        s.one_press_each ? onePress() : null,
        s.minutes != null ? h("span", { class: "pill", title: s.minutes_basis || "" }, `~${s.minutes} min`, estTag()) : h("span", { class: "pill", title: s.minutes_basis || "Not measured" }, "untimed"),
        a.evidence_class ? evidenceTag(a.evidence_class) : null,
        a.conf !== undefined ? trustBadge({ conf: a.conf, age: a.data_age_s, flags: a.flags || [] }, { compact: true }) : null));
    list.append(li);
  }
  count();
  return h("div", { class: "plan-check", "data-plan-checklist": "1" }, h("div", { class: "row wrap gap-8 ai-c mb-8" }, done,
    h("span", { class: "sub m-0" }, "Ticks are yours: kept in this browser only; they don't buy, post or mail anything.")), ...out);
}
function planTotals(d) {
  const t = d.totals || {}, ep = t.expected_profit || {}, b = t.basis || {};
  // one "estimate" tag for the panel: every figure in it is one (UI review L8)
  const slotsGiven = (d.inputs || {}).bag_slots != null;
  return panel(["Totals", estTag()], { class: "plan-totals" },
    h("div", { class: "metric-row flat" },
      metric("Expected profit (p50)", pnl(ep.p50), oneLine(b.p50 || ""), { flat: true, key: true }),
      metric("Worst likely (p10)", pnl(ep.p10), oneLine(b.p10 || ""), { flat: true }),
      metric("Minutes", t.minutes == null ? null : `${t.minutes} of ${t.minutes_available}`, t.untimed_actions ? `${t.untimed_actions} action(s) untimed: not in the total` : t.time_complete ? "every action timed (your pace)" : "", { flat: true }),
      metric("Gold tied up", money(t.capital), t.gold_left == null ? "no gold budget applied" : ["left: ", money(t.gold_left)], { flat: true }),
      // free slots the user left blank read "not given", not "no data" (UI review L8)
      metric("Bag slots left", t.bag_slots_left != null ? String(t.bag_slots_left) : !slotsGiven ? noData("You left Free bag slots blank, so bag space was not checked", "not given") : null,
        t.bag_slots_left == null ? (slotsGiven ? "not worked out" : "bag space not checked") : "", { flat: true, why: "Bag slots left were not worked out" }),
      t.proceeds_from_held_stock ? metric(["From held stock", estTag("proceeds")], money(t.proceeds_from_held_stock), "selling what you own: proceeds, not profit", { flat: true }) : null),
    h("p", { class: "note", "data-p10-note": "1" }, h("b", {}, "p10: "), oneLine(ep.p10_note || "") + "."),
    t.minutes_route_note ? h("p", { class: "sub" }, oneLine(t.minutes_route_note) + ".") : null,
    (t.bag_space_unchecked || []).length ? h("p", { class: "sub" }, `Bag space not checked for ${t.bag_space_unchecked.length} action(s).`) : null);
}
function planLeftOut(d) {
  return panel(["Left out", info("Actions the plan did not take, and why. Each code says which budget or rule kept it out.")], { flush: true },
    table([
      { key: "name", label: "Action", fixed: true, render: (r) => h("span", {}, r.item_key ? itemLink(r.item_key, r.name) : r.name || r.id, h("div", { class: "sub" }, ALT_KIND[r.kind] || CART_GROUPS[r.kind] || STRATEGY_LABEL[r.kind] || r.kind || "")) },
      { key: "code", label: "Why", render: (r) => whyChip(PLAN_CODE[r.code] || r.code, oneLine(r.reason || ""), r.code === "no_profit" ? "bad" : "warn", { "data-code": r.code }) },
      { key: "p50", label: "Expected profit", num: true, render: (r) => r.p50 == null ? noData("No profit figure", "n/a") : h("span", {}, pnl(r.p50), estTag()) },
      { key: "minutes", label: "Minutes", num: true, prio: 2, render: (r) => r.minutes == null ? h("span", { class: "muted" }, "untimed") : String(r.minutes) },
      { key: "capital", label: "Gold needed", num: true, prio: 3, render: (r) => money(r.capital) }],
    d.left_out || [], { id: "plan-left", label: "Actions left out of the plan", empty: "Nothing was left out." }));
}
function planView(d, sig) {
  const srcs = d.sources || {}, ba = srcs.best_actions || {}, al = srcs.alts || {};
  const errs = Object.entries(d.errors || {});
  const empty = !(d.steps || []).length;
  return h("div", { class: "grid", "data-plan": empty ? "empty" : "ok" },
    errs.length ? stateNote("stale", errs.map(([k, v]) => `${k}: ${v}`).join("; ") + ". The plan is made from the other source.", { tag: "Partly read" }) : null,
    empty ? emptyState(oneLine(d.empty_reason || "Nothing fits right now") + ".",
      [ba.empty_reason ? `Best actions: ${ba.empty_reason}.` : null, al.available === false ? `Between your characters: ${al.unavailable_reason || "not available"}.` : null].filter(Boolean).join(" ") || "Try more minutes or more gold, or include untimed actions.", { card: true, role: "status" })
      : h("div", { class: "plan-layout" }, panel(["Checklist", info("In order: buy at each auction house (yours first), then the mailbox, vendors, crafting, then post at each house. A line marks each change of house. Tick as you go.")], { class: "plan-panel" }, planChecklist(d, sig)), planTotals(d)),
    (d.left_out || []).length ? planLeftOut(d) : null,
    h("ul", { class: "note-list" }, (d.notes || []).map((n) => h("li", {}, n))),
    h("p", { class: "sub", "data-plan-build": d.build_id || "" }, "Board build ", h("code", {}, d.build_id || "none"), d.built_at ? [" · built ", age(d.built_at)] : " · no build yet",
      ` · ${ba.eligible ?? 0} eligible Best action(s), ${al.rows ?? 0} between-characters row(s)`));
}
route("sessionplan", "Session plan", async () => {
  if (!state.market) return noMarket();
  const saved = store.get("plan.inputs", {}) || {};
  const out = h("div", { "aria-live": "polite" });
  const err = h("span", { class: "field-error", id: "plan-min-err", role: "alert" });
  const minutes = h("input", { type: "number", min: 1, max: 600, step: 1, required: true, value: saved.minutes || "", "aria-describedby": "plan-min-err", inputmode: "numeric", class: "w-num" });
  const gold = h("input", { type: "text", placeholder: "your gold (from the addon)", value: saved.gold || "", "aria-describedby": "plan-gold-hint", class: "w-gold" });
  const goldHint = h("span", { class: "sub m-0", id: "plan-gold-hint" }, "Blank: the gold all your characters carry (from the addon).");
  const slots = h("input", { type: "number", min: 0, step: 1, value: saved.bag_slots || "", placeholder: "optional", class: "w-num" });
  const untimed = h("input", { type: "checkbox", checked: !!saved.untimed });
  const chars = h("select", { multiple: true, size: 3, "aria-label": "Characters online (none chosen: all)" });
  const charsReady = api("/api/characters").then((cs) => { state.chars = cs; chars.replaceChildren(...(cs || []).map((c) => h("option", { value: String(c.character_id), selected: (saved.characters || []).includes(String(c.character_id)) }, `${c.name} (${marketLabel(c.home_market_id)})`))); }).catch(() => {});
  const run = async (e) => {
    if (e) e.preventDefault();
    const m = String(minutes.value).trim();
    if (!m || !(+m >= 1 && +m <= 600)) { minutes.setAttribute("aria-invalid", "true"); err.textContent = "Enter the minutes you have (1 to 600)."; minutes.focus(); return; }
    minutes.removeAttribute("aria-invalid"); err.textContent = "";
    const g = String(gold.value).trim();
    const gc = g ? parseMoney(g) : null;
    if (g && !gc && gc !== 0) { gold.setAttribute("aria-invalid", "true"); err.textContent = "Couldn't read the gold. Use e.g. 250g or 12g 50s."; gold.focus(); return; }
    gold.removeAttribute("aria-invalid");
    const sel = [...chars.querySelectorAll("option")].filter((o) => o.selected).map((o) => o.value);
    store.set("plan.inputs", { minutes: m, gold: g, bag_slots: String(slots.value).trim(), untimed: untimed.checked, characters: sel });
    const qs = "&minutes=" + encodeURIComponent(m) + (gc != null ? "&gold=" + gc : "") + (String(slots.value).trim() ? "&bag_slots=" + encodeURIComponent(String(slots.value).trim()) : "")
      + (sel.length ? "&characters=" + sel.join(",") : "") + (untimed.checked ? "&allow_untimed=1" : "");
    out.replaceChildren(loading("Building your plan…"));
    try {
      const d = await api("/api/session-plan?" + mq(qs));
      const inp = d.inputs || {};
      if (!g && inp.gold != null) gold.placeholder = moneyText(inp.gold) + " (your gold)";
      // the gold read from the addon is every character's, even when only some are chosen as online (UI review L5)
      goldHint.textContent = !g && inp.gold != null && sel.length
        ? "All your characters' gold, not only the ones chosen" + (inp.gold_basis ? ": " + inp.gold_basis : "") + "."
        : inp.gold_basis ? oneLine(inp.gold_basis) + "." : "";
      out.replaceChildren(planView(d, planInputsSig({ market: state.market, minutes: m, gold: gc, bag_slots: String(slots.value).trim(), characters: sel, untimed: untimed.checked })));
    } catch (x) { out.replaceChildren(...retryBox(x, run)); }
  };
  const form = h("form", { class: "plan-form", onsubmit: run, "aria-label": "Plan a session" },
    h("label", {}, h("span", {}, "Minutes ", h("span", { class: "req", "aria-hidden": "true" }, "*")), minutes),
    h("label", {}, h("span", {}, "Gold"), gold),
    h("label", {}, h("span", {}, "Free bag slots"), slots),
    h("label", { class: "plan-chars" }, h("span", {}, "Characters online"), chars),
    h("label", { class: "plan-untimed" }, untimed, " Include untimed actions"),
    h("button", { class: "primary", type: "submit" }, "Plan my session"), err, goldHint);
  // the saved plan runs again once the character list is in, so the characters you chose are asked for (not all)
  if (saved.minutes) charsReady.then(() => run());
  else out.replaceChildren(emptyState("Enter the minutes you have.", "The plan picks what fits your time and gold, in an order that saves trips."));
  return h("div", { class: "grid" },
    stateNote("info", [h("b", {}, PLAN_NO_AUTO + " "), "The plan is a checklist you work through yourself; the app buys, posts and mails nothing."], { tag: "You do every step", attrs: { "data-no-auto": "1" } }),
    panel(["Plan a session", info("For the minutes and gold you have: the best actions that fit, between-characters moves, and held stock to sell, in an order with fewer trips. Times are your own measured pace; actions the addon has not timed are left out unless you include them.")], {}, form),
    out);
});

// ── Data health (services/data_health.py; docs/DATA_HEALTH.md) ───────────────────────────────────────────────────
const HEALTH_STATUS = { healthy: ["pill st ok", "healthy"], degraded: ["pill st warn", "degraded"], failing: ["pill st bad", "failing"], unknown: ["pill st", "unknown"] };
const FRESH_STATE = { live: ["pill st ok", "live"], aging: ["pill st warn", "aging"], stale: ["pill st bad", "stale"], unknown: ["pill st", "unknown"] };
const SEV_KIND = { failing: "bad", degraded: "warn", info: "plain" };
const healthPill = (s) => { const [c, w] = HEALTH_STATUS[s] || HEALTH_STATUS.unknown; return h("span", { class: c, "data-health": s || "unknown" }, w); };
// 7 days of clock hours in one strip: a filled cell = a complete scan that hour, an outlined cell = none; cells in
// missing ranges the payload did not list (it lists the 20 largest) are hatched "not listed", never drawn as scanned.
function scanStrip(cad, checkedAt) {
  const H = 3600000, total = cad.hours_in_window || 168, last = Math.floor((checkedAt - 1) / H), first = last - total + 1;
  const miss = new Set();
  for (const r of cad.missing_ranges || []) for (let t = Math.floor(r.from / H); t < Math.floor(r.to / H); t++) miss.add(t);
  const partial = (cad.missing_ranges_total || 0) > (cad.missing_ranges || []).length;
  const svg = svgEl("svg", { viewBox: `0 0 ${total * 4} 20`, class: "scan-strip", role: "img", preserveAspectRatio: "none", "data-scan-strip": "1",
    "aria-label": `Last ${total} hours: ${cad.hours_with_scan} with a scan, ${cad.hours_missing} without, in ${cad.missing_ranges_total} gap(s); largest gap ${hoursText(msHours(cad.largest_gap_ms))}.` + (partial ? ` Only the ${(cad.missing_ranges || []).length} largest gaps are listed; the rest are drawn as not listed.` : "") });
  const ticks = [];
  for (let i = 0; i < total; i++) {
    const t = first + i, cls = miss.has(t) ? "gap" : partial ? "unlisted" : "scan";
    svg.append(svgEl("rect", { class: "ss-cell " + cls, x: i * 4 + 0.5, y: cls === "gap" ? 16 : cls === "unlisted" ? 8 : 0, width: 3, height: cls === "gap" ? 4 : cls === "unlisted" ? 12 : 20, "data-h": cls === "gap" ? "gap" : null }));
    const dt = new Date(t * H);
    if (dt.getHours() === 0) ticks.push(h("span", { style: { left: (i / total * 100) + "%" } }, dt.toLocaleDateString(undefined, { weekday: "short" })));
  }
  return h("div", { class: "scan-strip-box" }, svg, h("div", { class: "hours-x", "aria-hidden": "true" }, ...ticks),
    h("div", { class: "wk-legend", "aria-hidden": "true" }, h("span", { class: "ss-key scan" }), " scan ", h("span", { class: "ss-key gap" }), " no scan",
      partial ? [" ", h("span", { class: "ss-key unlisted" }), " smaller gaps (not listed)"] : null),
    (cad.missing_ranges || []).length ? chartTable(`Gaps as a table (${(cad.missing_ranges || []).length} of ${cad.missing_ranges_total})`, [
      { key: "from", label: "From", sortVal: (r) => r.from, render: (r) => new Date(r.from).toLocaleString(undefined, { weekday: "short", hour: "2-digit", minute: "2-digit" }) },
      { key: "to", label: "To", render: (r) => new Date(r.to).toLocaleString(undefined, { weekday: "short", hour: "2-digit", minute: "2-digit" }) },
      { key: "hours", label: "Hours", num: true }], cad.missing_ranges, "dh-gaps") : null);
}
function healthCount(label, n, items, render, why) {
  if (n == null) return h("div", { class: "dh-count", "data-count": label }, h("b", {}, label + ": "), noData(why || "The check could not run: unknown, not none", "unknown"));
  if (!n) return h("div", { class: "dh-count", "data-count": label }, h("b", {}, label + ": "), "none");
  return h("details", { class: "dh-count", "data-count": label }, h("summary", {}, h("b", {}, label + ": "), String(n) + (items.length < n ? ` (${items.length} listed)` : "")),
    h("ul", { class: "note-list" }, items.map((x) => h("li", {}, ...[].concat(render(x))))));
}
function houseHealthCard(hs, checkedAt) {
  const ns = hs.newest_scan, fr = hs.freshness || {}, cad = hs.cadence_7d || {};
  const [fc, fw] = FRESH_STATE[fr.state] || FRESH_STATE.unknown;
  return panel([marketLabel(hs.market_id), hs.provisional ? h("span", { class: "pill warn" }, "provisional") : null], { class: "dh-house", tools: [healthPill(hs.status)] },
    h("div", { class: "row wrap gap-8 ai-c mb-8" }, h("span", { class: fc, "data-fresh": fr.state || "unknown", title: fr.rule || "" }, fw),
      ns ? h("span", { class: "sub m-0" }, "newest scan ", age(ns.at), ns.source ? ` (${SOURCE_LABEL[ns.source] || ns.source})` : "") : h("span", { class: "sub m-0" }, "no complete scan in 7 days")),
    scanStrip(cad, checkedAt),
    statStrip([["Hours with a scan", cad.hours_with_scan == null ? null : `${cad.hours_with_scan} of ${cad.hours_in_window}`],
      ["Largest gap", cad.largest_gap_ms == null ? null : hoursText(msHours(cad.largest_gap_ms))],
      ["Usual interval", cad.median_interval_ms == null ? null : hoursText(msHours(cad.median_interval_ms))],
      ["Gaps over " + hoursText(msHours(cad.demand_gap_limit_ms)), cad.gaps_over_demand_limit == null ? null : String(cad.gaps_over_demand_limit), "No sales are measured across a gap this long"]]),
    h("div", { class: "dh-counts" },
      healthCount("Source disagreements", (hs.source_disagreement || {}).count, (hs.source_disagreement || {}).recent || [], (x) => [itemLink(x.item_key, null), ` ${dayDate(x.day)}: ${x.detail}`]),
      healthCount("Price jumps", (hs.price_jumps || {}).count, (hs.price_jumps || {}).items || [], (x) => [itemLink(x.item_key, x.name), ` ${x.kind === "price_spike" ? "spike" : "crash"} ${signedPct(x.change, 0)}: `, money(x.value), " vs 30-day median ", money(x.median_30d)]),
      healthCount("Structural breaks", (hs.structural_breaks || {}).count, (hs.structural_breaks || {}).items || [], (x) => [itemLink(x.item_key, x.name), x.day != null ? ` on ${dayDate(x.day)}` : ""])),
    (hs.effects || []).length ? h("ul", { class: "dh-effects" }, hs.effects.map((e) => h("li", { "data-effect": e.code }, whyChip(e.severity, e.affects_recommendations ? "Affects recommendations" : "Recorded only: does not change recommendations", SEV_KIND[e.severity] || "plain"), " ", houseWords(e.how)))) : null);
}
function dataHealthView(d) {
  const st = d.status || "unknown";
  const eff = d.affecting_recommendations || [];
  const imp = d.import_failures || {}, ad = d.addon || {};
  const banner = st === "healthy" ? h("div", { class: "health-ok", "data-health-banner": "healthy" }, "Every check passed: nothing here changes a recommendation.")
    : h("div", { "data-health-banner": st },
      h("ul", { class: "health-advice" + (st === "failing" ? " bad" : st === "unknown" ? " unknown" : ""), "aria-label": "What affects recommendations now" },
        (eff.length ? eff : [{ code: "unknown", how: st === "unknown" ? "not every check has an answer, so this is not called healthy" : "no finding listed" }]).map((e) => h("li", { "data-effect": e.code, class: "sev-" + (e.severity || "unknown") }, e.severity ? whyChip(e.severity, e.affects_recommendations === false ? "Recorded only" : "Affects recommendations", SEV_KIND[e.severity] || "plain") : null, houseWords(e.how)))));
  return h("div", { class: "grid", "data-data-health": st },
    h("div", { class: "row wrap gap-8 ai-c" }, healthPill(st), h("span", { class: "sub m-0" }, `Data health over ${d.window_days} days · checked ${age(d.checked_at)}`),
      (d.stale_houses || []).length ? h("span", { class: "pill st bad" }, `${d.stale_houses.length} stale house(s)`) : null),
    banner,
    (d.unknown || []).length ? h("p", { class: "sub", "data-unknown": "1" }, "Not known: " + d.unknown.map((u) => String(u).replace(/_/g, " ")).join(", ") + ". Unknown is not counted as healthy.") : null,
    (d.houses || []).length ? h("div", { class: "grid g2 dh-houses" }, d.houses.map((x) => houseHealthCard(x, d.checked_at))) : emptyPanel("No house has a complete scan in the last 7 days.", "Scan the auction house in game, then /gi save, or turn on shared data (Settings → Sync & sharing)."),
    h("div", { class: "grid g2" },
      panel(["Import failures", info("Shared-data files that failed to import: integrity (the file itself is bad; the same bytes fail again) or transport (download or network; retried on every sync).")], {},
        h("div", { class: "row wrap gap-8 ai-c mb-8" }, h("span", { class: "pill" + (imp.state === "failed" ? " bad" : imp.state === "ok" ? " ok" : ""), "data-import-state": imp.state || "unknown" }, imp.state ? String(imp.state).replace(/_/g, " ") : "unknown"),
          h("span", { class: "sub m-0" }, imp.last_import_at ? ["last import ", age(imp.last_import_at)] : "no import recorded")),
        h("p", { class: "m-0" }, oneLine(imp.how || "") + "."),
        [...(imp.integrity || []).map((x) => ({ ...x, _cls: "integrity" })), ...(imp.transport || []).map((x) => ({ ...x, _cls: "transport" }))].length
          ? table([{ key: "path", label: "File", render: (r) => h("span", { class: "sql", title: r.path }, shortText(r.path, 48)) }, { key: "_cls", label: "Class" }, { key: "reason", label: "Reason", wrap: true }, { key: "count", label: "Times", num: true }],
            [...(imp.integrity || []).map((x) => ({ ...x, _cls: "integrity" })), ...(imp.transport || []).map((x) => ({ ...x, _cls: "transport" }))], { id: "dh-imp", label: "Import failures" }) : null,
        h("p", { class: "sub" }, `Recovery: ${String(imp.recovery || "unknown").replace(/_/g, " ")}` + (imp.recovered != null ? ` · ${imp.recovered} recovered, ${imp.lost ?? 0} lost` : "") + "."),
        h("p", { class: "sub" }, "Pipeline detail: ", h("a", { href: "#/settings" }, "Settings → Data → Shared data pipeline"), ".")),
      panel(["Addon", info("Your own data from the GoldIntel addon: characters, bags, recipes, vendor prices, learned deposits and your sales. The file's path is never shown here.")], {},
        h("div", { class: "row wrap gap-8 ai-c mb-8" }, h("span", { class: "pill" + (ad.watch_state === "error" ? " bad" : ad.last_import_at ? " ok" : ""), "data-addon-state": ad.watch_state || (ad.last_import_at ? "ok" : "none") }, ad.watch_state === "error" ? "import error" : ad.last_import_at ? "imported" : "not imported"),
          h("span", { class: "sub m-0" }, ad.last_import_at ? ["last import ", age(ad.last_import_at)] : "no addon file imported yet")),
        h("p", { class: "m-0" }, oneLine(ad.how || "") + "."),
        ad.error ? h("p", { class: "flag sev-warn ws-normal" }, ad.error) : null,
        statStrip([["Characters", ad.characters == null ? null : String(ad.characters)], ...Object.entries(ad.newest_scan_by_house || {}).map(([m, x]) => ["Addon scan · " + marketLabel(m), age(x.at)])]))),
    externalSalesHealthPanel((d.pipeline || {}).external_sales));
}
route("datahealth", "Data health", async () => dataHealthView(await api("/api/data/health")));

// ── Undercut model validation (market/undercut_validation.py; docs/UNDERCUT_VALIDATION.md) on the Scorecard,
// next to "Does confidence predict results?": both check a model against what really happened. ────────────────
const UV_STATUS = { supported: ["ok", "supported"], not_supported: ["bad", "not supported"], insufficient: ["warn", "not enough evidence"],
  no_realised_postings: ["plain", "no realised postings"], no_comparable_postings: ["plain", "nothing comparable"] };
function undercutValidationView(d) {
  const [k, w] = UV_STATUS[d.status] || ["plain", String(d.status || "unknown").replace(/_/g, " ")];
  const c = d.counts || {}, ds = d.days_to_sell, ex = d.expiry;
  const ci = (x, f) => x ? `${f(x[0])} to ${f(x[1])}` : "n/a";
  const num = (v, dp = 2) => v == null ? "n/a" : (+v).toFixed(dp);
  const sgn = (v, dp = 2) => v == null ? "n/a" : (v > 0 ? "+" : "") + (+v).toFixed(dp);
  const rule = String(d.decision_rule || "").replace(/^switch on only if:\s*/, "").split(/;\s*(?:and\s+)?/).filter(Boolean);
  const why = Object.entries(c.why_not || {});
  return h("div", { class: "uv", "data-uv-status": d.status || "unknown" },
    stateNote("info", [h("b", {}, "Model is off. "), `The undercut model is ${d.model_switched_on ? "on" : "off"}: post prices and days to sell use the fixed queue. This check never switches it on; the decision rule below must hold first.`], { tag: "Off", attrs: { "data-uv-off": "1" } }),
    h("div", { class: "row wrap gap-8 ai-c mb-8" }, whyChip(w, oneLine(d.verdict || ""), k, { "data-uv-verdict": d.status || "" }), d.estimate ? estTag() : null,
      d.weeks != null ? h("span", { class: "sub m-0" }, `${d.weeks} week(s), ${d.weeks_improved} improved`) : null),
    h("p", { class: "m-0" }, oneLine(d.verdict || "") + "."),
    d.needs ? h("p", { class: "sub" }, "Needs: " + d.needs + ".") : null,
    statStrip([["Realised postings", c.realised == null ? null : String(c.realised)], ["Comparable", c.comparable == null ? null : String(c.comparable)],
      ["Cancelled (not used)", c.cancelled == null ? null : String(c.cancelled)], ["Not comparable", c.not_comparable == null ? null : String(c.not_comparable)]]),
    why.length ? h("p", { class: "sub", "data-uv-why-not": "1" }, "Not comparable because: ", why.map(([r, n]) => `${String(r).replace(/_/g, " ")} (${n})`).join(", "), ".") : null,
    ds || ex ? table([
      { key: "m", label: "Measure", fixed: true },
      { key: "fixed", label: "Fixed queue", num: true },
      { key: "undercut", label: "Undercut model", num: true },
      { key: "actual", label: "Actual", num: true },
      { key: "imp", label: "Improvement (90% range)", num: true, wrap: true }], [
      ds ? { m: `Days to sell, mean (${ds.n_sold} sold)`, fixed: num(ds.predicted_mean_fixed), undercut: num(ds.predicted_mean_undercut), actual: num(ds.actual_mean), imp: "" } : null,
      ds ? { m: "Days to sell, mean absolute error", fixed: num(ds.mae_fixed), undercut: num(ds.mae_undercut), actual: "", imp: `${sgn(ds.improvement_mean)} d (${ci(ds.improvement_interval, (x) => sgn(x))})` } : null,
      ex ? { m: `Expiry rate (${ex.expired} of ${ex.n})`, fixed: pct(ex.predicted_rate_fixed, 1), undercut: pct(ex.predicted_rate_undercut, 1), actual: `${pct(ex.actual_rate, 1)} (${ci(ex.actual_interval, (x) => pct(x, 1))})`, imp: "" } : null,
      ex ? { m: "Expiry Brier score", fixed: "", undercut: "", actual: "", imp: `${sgn(ex.brier_improvement_mean, 3)} (${ci(ex.brier_improvement_interval, (x) => sgn(x, 3))})` } : null].filter(Boolean),
    { id: "uv-compare", label: "Fixed queue against the undercut model" }) : null,
    (d.per_week || []).length ? h("details", { "data-uv-weeks": "1" }, h("summary", {}, `Per week (${d.per_week.length}; each a held-out test: nothing is fitted)`),
      table([{ key: "week_start_day", label: "Week of", sortVal: (r) => r.week_start_day, render: (r) => dayDate(r.week_start_day) },
        { key: "sold", label: "Sold", num: true }, { key: "done", label: "Sold or expired", num: true },
        { key: "days_improvement", label: "Days error better by", num: true, render: (r) => r.days_improvement == null ? "n/a" : h("span", { class: r.days_improvement > 0 ? "up" : r.days_improvement < 0 ? "down" : "" }, sgn(r.days_improvement) + " d") },
        { key: "brier_improvement", label: "Brier better by", num: true, render: (r) => r.brier_improvement == null ? "n/a" : sgn(r.brier_improvement, 3) }],
      d.per_week, { id: "uv-weeks", label: "Undercut model per week" })) : null,
    h("details", { "data-uv-rule": "1" }, h("summary", {}, "Decision rule"), h("ol", { class: "note-list" }, rule.map((r) => h("li", {}, oneLine(r))))),
    h("p", { class: "note" }, "Improvement = fixed-queue error minus undercut-model error: above 0 means the undercut model was closer. Intervals: 90%, block bootstrap over weeks. An estimate from your own postings, never a guarantee."));
}
function undercutValidationCard() {
  const body = h("div", {}, loading("Checking the undercut model against your postings…"));
  const load = async () => {
    body.replaceChildren(loading("Checking the undercut model against your postings…"));
    try { body.replaceChildren(undercutValidationView(await api("/api/undercut/validation?" + mq()))); } catch (e) { body.replaceChildren(...retryBox(e, load)); }
  };
  load();
  return card(["Is the undercut model right?", info("The undercut model slows the predicted days to sell when new, cheaper stock keeps arriving below your price. It is off. This compares it with the fixed queue on your own auctions that sold or expired (tracked by the addon), as of each posting.")], body);
}

// ── External sales: TSM users' recorded sales, via Umbral Market (per house) and TSM's region file ─────────────────
// (sources/external_sales.py, sources/external_sales_view.py; docs/EXTERNAL_SALES.md). Opt-in, both sources off by
// default, and the figures stay on this computer. Pure renderers of the payloads: every figure is the payload's own
// (missing stays missing, never 0). Wherever one of these numbers shows, the payload's `credits` show beside it as
// visible links (xsCredits). Evidence class: "observed (third-party sample)", never "verified".
// Every payload that shows such a number now carries its own `credits` (list payloads once at the top level, the
// signals payload's demand under external.credits): no fixed fallback credits are kept here.
// A list row's demand rate (market/demand.external_keys): `demand_external` says how TSM's figures shaped it.
// [short meaning, the whole meaning] of each kind; the mark is "ext" with the meaning in its tooltip and accessible name.
const XS_MARK = {
  house: ["TSM's figure used", "External: this rate is TradeSkillMaster users' recorded sales at this house (via Umbral Market), used because your own estimate was missing, no sale was seen, or its range was too wide. Its 80% range is assumed (0.5× to 2×), not measured."],
  prior: ["TSM blended in", "External: TradeSkillMaster users' recorded sales at this house (via Umbral Market) are blended into Gold Intel's own estimate as a weak prior."],
  flag_house: ["disagrees with TSM house", "Gold Intel's own estimate, flagged: TradeSkillMaster users' recorded sales at this house (via Umbral Market) are 5× or more away from its range. No number was changed."],
  flag: ["disagrees with TSM region", "Gold Intel's own estimate, flagged: it is 5× or more away from TradeSkillMaster's region sold per day (a sample of TSM users' sales)."] };
// Readable text of the external caveat codes that change no number on their own (market/demand.annotate): shown
// wherever an estimate's caveats render (xsDemandBits, the Neutral ⇄ Faction demand pill). [chip, whole meaning].
const XS_CAVEAT = {
  external_none_recorded: ["TSM users recorded no sales", "TSM users recorded no sales: evidence only, not used as the rate"],
  own_floor: ["raised to your own sales", "raised to your own recorded sales"] };
// The XS_CAVEAT codes an estimate carries, as [code, chip, sentence] (the payload's own text after the meaning).
function xsCaveats(d) {
  const out = [];
  for (const c of (d && d.caveats) || []) {
    const code = typeof c === "string" ? c : c && c.code;
    if (!XS_CAVEAT[code] || out.some((x) => x[0] === code)) continue;
    const own = typeof c === "string" ? "" : oneLine(c.text || "");
    out.push([code, XS_CAVEAT[code][0], XS_CAVEAT[code][1] + (own ? ` (${own})` : "") + "."]);
  }
  return out;
}
// The "ext" mark of a rate (null when the rate is Gold Intel's own and unflagged).
function xsMark(kind) {
  const m = XS_MARK[kind];
  if (!m) return null;
  // left out of a CSV (data-csv ""): the number stays numeric; the table's export adds an External column instead
  return h("span", { class: "xs-mark", role: "img", "aria-label": `ext: ${m[0]}. ${m[1]}`, title: m[1], "data-xs-mark": kind, "data-csv": "" }, "ext");
}
// THE renderer of a demand rate in a list cell (core/tests/test_xs_marker_guard.py checks every sold_per_day goes through
// it): the rate, its "ext" mark when the row's demand_external is set, n/a when unknown (never 0).
// opts.lead / opts.unit: text before / after the number ("~", "/day"); the mark stays out of the CSV (data-csv "").
function rateCell(v, r, tip, opts = {}) {
  if (v == null) return h("span", { class: "sub", title: "No sales estimate" }, "n/a");
  const k = r && r.demand_external;
  return h("span", { class: "nowrap" + (k ? " xs-rate" : ""), title: tip || null, "data-xs-rate": k || null }, (opts.lead || "") + perDay(v) + (opts.unit || ""), xsMark(k));
}
// A payload's top-level credits once per page or table (null when no row is external).
const xsCreditsOf = (d, opts) => xsCredits(d && d.credits, opts);
// The demand_external kinds a row carries: its own, its demand markers' (Neutral ⇄ Faction sell / buy side, alts'
// demand) and its sell lines' (shuffles). Only known kinds count.
function xsKindsOf(r) {
  if (!r || typeof r !== "object") return [];
  const out = [];
  const add = (k) => { if (typeof k === "string" && XS_MARK[k]) out.push(k); };
  add(r.demand_external);
  for (const m of [r.sell_demand, r.buy_demand, r.demand]) if (m && typeof m === "object") add(m.demand_external);
  for (const x of Array.isArray(r.sells) ? r.sells : []) add(x && x.demand_external);
  return out;
}
// The kind of a full or brief demand estimate (item page, signals): its own demand_external, else read from its
// method and external layer (market/demand.external_kind): substitute → house, prior → prior, a 5×+ gap to TSM's
// per-house figure → flag_house, a 5×+ gap to TSM's region figure → flag.
function xsKindOfEstimate(e) {
  if (!e || typeof e !== "object") return null;
  if (XS_MARK[e.demand_external]) return e.demand_external;
  const eu = e.external_use || {};
  return e.method === "external_house" || eu.mode === "substitute" ? "house" : eu.mode === "prior" ? "prior"
    : (e.external_house_check || {}).flag ? "flag_house" : (e.external_check || {}).flag ? "flag" : null;
}
// The provider credits as /api/external-sales/status states them, once read (null until then, or when it can't be
// read). Exactly two keys are read: `credits` {umbral: {text, url}, tsm: {text, url}} (both providers, whatever is
// on) and `credits_table` {sources: {umbral, tsm}, by_kind: {house, prior, flag_house, flag: [{text, url}]}}, the
// kind → credits mapping (sources/external_read.KIND_SOURCE). (`credits_enabled`, the sources that are on, is not a
// mapping and is not read here.) Only https links with a text are taken; a kind whose list has none is left out.
let xsCreditTable = null, xsCreditLoad = null;
function xsReadCreditTable(st) {
  if (!st || typeof st !== "object") return null;
  const ok = (c) => c && typeof c === "object" && !Array.isArray(c) && c.text && /^https:\/\//.test(String(c.url || "")) ? { text: String(c.text), url: String(c.url) } : null;
  const t = st.credits && typeof st.credits === "object" && !Array.isArray(st.credits) ? st.credits : {};
  const ct = st.credits_table && typeof st.credits_table === "object" ? st.credits_table : {};
  const srcs = ct.sources && typeof ct.sources === "object" ? ct.sources : {};
  const bk = ct.by_kind && typeof ct.by_kind === "object" ? ct.by_kind : {};
  const byKind = {};
  for (const k of Object.keys(XS_MARK)) {
    const list = (Array.isArray(bk[k]) ? bk[k] : []).map(ok).filter(Boolean);
    if (list.length) byKind[k] = list;
  }
  const out = { umbral: ok(t.umbral) || ok(srcs.umbral), tsm: ok(t.tsm) || ok(srcs.tsm), byKind };
  return out.umbral || out.tsm || Object.keys(byKind).length ? out : null;
}
function xsLoadCreditTable() {
  if (!xsCreditLoad) xsCreditLoad = api("/api/external-sales/status").then((st) => { xsCreditTable = xsReadCreditTable(st); return xsCreditTable; })
    .catch(() => { xsCreditLoad = null; return null; });
  return xsCreditLoad;
}
// THE credits of rows whose payload carries none (bare-array payloads such as /api/items, and pages whose payload has
// no `credits`): from the rows' kinds. Once the status payload is read (xsLoadCreditTable), its `credits_table.by_kind`
// says which credits each kind needs. Offline fallback (the status payload not read yet, or a kind it does not list):
// "house" / "prior" / "flag_house" (Umbral's per-house figure, which is TSM's) → both credits; "flag" (TSM's region
// figure) → TradeSkillMaster's only, with the texts of its keyed `credits`, else these constants (docs/EXTERNAL_SALES.md
// "Credit shown"). No external row → []. Umbral's credit first, each link once.
function xsCreditsForRows(rows) {
  const kinds = new Set((rows || []).flatMap(xsKindsOf));
  if (!kinds.size) return [];
  const t = xsCreditTable || {}, bk = t.byKind || {};
  const umbral = t.umbral || { text: "Data by Umbral Market", url: "https://umbralmarket.com/forever" };
  const tsm = t.tsm || { text: "Pricing data from TradeSkillMaster", url: "https://tradeskillmaster.com" };
  const all = [];
  for (const k of ["house", "prior", "flag_house", "flag"]) {
    if (!kinds.has(k)) continue;
    all.push(...(bk[k] || (k === "flag" ? [tsm] : [umbral, tsm])));
  }
  const seen = new Set(), out = all.filter((c) => !seen.has(c.url) && seen.add(c.url));
  return out.sort((a, b) => (/umbralmarket\./.test(b.url) ? 1 : 0) - (/umbralmarket\./.test(a.url) ? 1 : 0));
}
// The credits under one table, only when one of ITS rows is external: the payload's own when it has them, else
// xsCreditsForRows. Shown at once with what is known and redrawn when the status payload's texts arrive.
function xsTableCredits(rows, payloadCredits, opts) {
  if (!(rows || []).some((r) => xsKindsOf(r).length)) return null;
  const own = (payloadCredits || []).length ? payloadCredits : null;
  const first = own || xsCreditsForRows(rows);
  if (!first.length) return null;
  const slot = h("div", { class: "xs-credit-slot", "data-xs-row-credits": own ? "payload" : "rows" }, xsCredits(first, opts));
  if (!own && !xsCreditTable) xsLoadCreditTable().then((t) => { if (t) slot.replaceChildren(xsCredits(xsCreditsForRows(rows), opts) || ""); });
  return slot;
}
// A demand rate inside a sentence or tooltip (plain text, where no mark can show): "~2.5/day", with the mark's
// short meaning when TSM's figures shaped it.
const xsRateText = (v, r, unit = "/day") => v == null ? "n/a" : `~${perDay(v)}${unit}` + (r && XS_MARK[r.demand_external] ? ` (ext: ${XS_MARK[r.demand_external][0]})` : "");
const XS_STALE_H = 72;                    // the item card calls a figure stale past this (external_read attaches up to 3 days)
const XS_STATE = { off: ["pill", "off"], ok: ["pill st ok", "working"], never: ["pill st", "not downloaded yet"], degraded: ["pill st warn", "degraded"],
  failing: ["pill st bad", "failing"], rate_limited: ["pill st warn", "rate limited"] };
const XS_SOURCE = { umbral: "Umbral Market: TSM sales per house, hourly", tsm: "TradeSkillMaster: region sales, daily" };
const XS_SCOPE = { "umbral:house": "TSM via Umbral · this house", "tsm:region": "TradeSkillMaster · region", "tsm:realm": "TradeSkillMaster · realm" };
const XS_METHOD = { lifecycle_v2: "Gold Intel: inferred from snapshots", removed_early_upper_bound: "Gold Intel: listings removed early (upper bound)",
  scan_churn_upper_bound: "Gold Intel: your scans (upper bound)", external_house: "external: TSM via Umbral (house), assumed range" };
const XS_HOUSE_LABEL = "external: TSM via Umbral (house), assumed range";
const xsMethod = (m) => XS_METHOD[m] || (m ? String(m).replace(/_/g, " ") : "no estimate");
const xsHours = (hrs) => hrs == null ? null : hrs < 48 ? `${Math.round(hrs)} h` : `${Math.round(hrs / 24)} d`;
const xsRatio = (x) => x == null ? "n/a" : (+x).toFixed(2) + "×";
// The credits as visible links ("Data by Umbral Market · Pricing data from TradeSkillMaster"); https only.
function xsCredits(credits, opts = {}) {
  const seen = new Set();
  const list = (credits || []).filter((c) => c && c.text && /^https:\/\//.test(String(c.url || "")) && !seen.has(c.url) && seen.add(c.url));
  if (!list.length) return null;
  return h("p", { class: "xs-credits" + (opts.cls ? " " + opts.cls : ""), "data-credits": "1" }, opts.lead ? h("span", { class: "sub m-0" }, opts.lead, " ") : null,
    ...list.map((c, i) => [i ? h("span", { class: "xs-sep", "aria-hidden": "true" }, " · ") : null,
      h("a", { href: c.url, target: "_blank", rel: "noopener noreferrer", "data-credit": c.url }, c.text)]));
}
// A demand estimate's external evidence (market/demand.annotate): the per-house substitute, the weak prior and the
// region disagreement as why-chips, with the numbers from before the external layer. Works on the full estimate
// (item page), the brief one (external-sales item payload) and on caveat codes alone (signals). null when none.
function xsDemandBits(d, opts = {}) {
  if (!d) return null;
  const cav = d.caveats || [];
  const cText = (code) => { const x = cav.find((y) => y && (typeof y === "string" ? y : y.code) === code); return x === undefined ? null : (typeof x === "string" ? "" : x.text || ""); };
  const eu = d.external_use || {}, be = d.before_external, ec = d.external_check || {}, hc = d.external_house_check || {};
  const house = d.method === "external_house" || eu.mode === "substitute" || cText("external_house") !== null;
  const prior = eu.mode === "prior" || cText("external_prior") !== null;
  const disagrees = !!ec.flag || !!hc.flag || cText("external_disagrees") !== null;
  const vsHouse = !!hc.flag && !ec.flag;           // the gap is to TSM's per-house figure (flag_house), not the region's
  const extra = xsCaveats(d);                       // external_none_recorded, own_floor: no number of their own
  if (!house && !prior && !disagrees && !extra.length) return null;
  const beText = be ? "Gold Intel's own estimate before it: " + (be.units_per_day == null ? "none"
    : `~${perDay(be.units_per_day)} a day` + (be.lo80 != null && be.hi80 != null ? ` (80% range ${perDay(be.lo80)}–${perDay(be.hi80)})` : "")) + `, ${be.label || "unrated"}` : null;
  // opts.words: the method in a sentence, no chip (the External sales card: the Demand card above already has the chip)
  if (opts.words) {
    const said = [
      house ? `Method in use: ${XS_HOUSE_LABEL}. TSM users' recorded sales at this house (via Umbral Market) stand in for Gold Intel's own estimate; the 80% range is assumed (0.5× to 2× the figure), not measured.` : null,
      prior ? `Method in use: Gold Intel's own estimate, with TSM users' recorded sales at this house blended in as a weak prior${eu.weight != null ? ` (${pct(eu.weight, 1)} of the estimate)` : ""}.` : null,
      disagrees ? (vsHouse ? `Gold Intel's own estimate is flagged: TSM users' recorded sales at this house are 5× or more away from its range${hc.ratio != null ? ` (${hc.ratio}×)` : ""}; no number was changed.`
        : `Gold Intel's own estimate is 5× or more away from TSM's region sold per day${ec.ratio != null ? ` (${ec.ratio}×)` : ""}.`) : null,
      ...extra.map((x) => x[2].replace(/^./, (c) => c.toUpperCase()))].filter(Boolean);
    return h("div", { class: "xs-demand", "data-xs-demand": "1" },
      h("p", { class: "sub m-0", "data-xs-method-words": [house ? "external_house" : null, prior ? "external_prior" : null, disagrees ? "external_disagrees" : null, ...extra.map((x) => x[0])].filter(Boolean).join(" ") }, said.join(" ")),
      opts.before && beText && (house || prior) ? h("div", { class: "sub", "data-xs-before": "1" }, beText + ".") : null);
  }
  const chips = [
    house ? whyChip(XS_HOUSE_LABEL, [oneLine(cText("external_house") || d.caveat || (/^external:/.test(d.basis || "") ? d.basis : null) || "TSM users' recorded sales at this house (via Umbral Market) stand in for Gold Intel's own estimate") + ".",
      "The 80% range is assumed (0.5× to 2× the figure), not measured.", beText ? beText + "." : "Gold Intel had no estimate of its own."], "warn", { "data-xs-chip": "external_house" }) : null,
    prior ? whyChip("TSM prior blended in", [oneLine(cText("external_prior") || "blended with TSM users' recorded sales at this house as a weak prior") + ".",
      eu.weight != null ? `Its share of the estimate: ${pct(eu.weight, 1)}.` : null, beText ? beText + "." : null], "plain", { "data-xs-chip": "external_prior" }) : null,
    disagrees ? whyChip((vsHouse ? "disagrees with TSM house" : "disagrees with TSM region") + ((vsHouse ? hc.ratio : ec.ratio) != null ? ` (${vsHouse ? hc.ratio : ec.ratio}×)` : ""),
      oneLine(cText("external_disagrees") || (vsHouse ? hc.text : ec.text) || (vsHouse ? "TSM users' recorded sales at this house are 5× or more away from this estimate's range" : "this estimate is 5× or more away from TSM's region sold per day")),
      "warn", { "data-xs-chip": "external_disagrees" }) : null,
    ...extra.map(([code, chip, said]) => whyChip(chip, said, "plain", { "data-xs-chip": code })),
    opts.noEv ? null : evidenceTag("third_party")];
  const credits = (d.external && d.external.credits) || [];       // the payload's own (estimate / signals demand)
  return h("div", { class: "xs-demand", "data-xs-demand": "1" }, h("div", { class: "row wrap gap-6 ai-c" }, ...chips),
    opts.before && beText && (house || prior) ? h("div", { class: "sub", "data-xs-before": "1" }, beText + ".") : null,
    opts.noCredits ? null : xsCredits(credits));
}

// ── Settings → Sync & sharing: the two sources, the evidence switch and the realm slug (POST /api/settings) ──
// Forever AH (sources/forever_ah.py): a second auction source, opt-in. Its status per house, and the switch.
const FAH_CREDIT = { text: "Auction data from Forever AH · Blizzard Battle.net API", url: "https://forever-ah.com" };
function foreverAhSettingsCard() {
  const body = h("div", {}, loading());
  async function load(note) {
    let st;
    try { st = await api("/api/foreverah/status"); } catch (e) { body.replaceChildren(...retryBox(e, () => load())); return; }
    const msg = h("span", { class: "note", role: "status" }, note || "");
    const box = h("input", { type: "checkbox", checked: !!st.on, "data-fah-toggle": "1", "aria-describedby": "fah-terms" });
    box.addEventListener("change", async () => {
      msg.textContent = "Saving…"; box.disabled = true;
      try { await post("/api/foreverah/settings", { on: box.checked }); await load(box.checked ? "Saved. The first download starts within a minute, in the background." : "Saved. Nothing more is requested.");
        const nb = body.querySelector("[data-fah-toggle]"); if (nb) nb.focus(); }
      catch (e) { box.checked = !box.checked; box.disabled = false; msg.textContent = "Couldn't save: " + e.message; }
    });
    const houses = Object.entries(st.houses || {});
    body.replaceChildren(
      h("div", { class: "row wrap gap-8 ai-c" }, h("label", { class: "row gap-6 ai-c" }, box, h("b", {}, "Use Forever AH")), msg),
      h("p", { class: "note", id: "fah-terms" }, h("b", {}, "What it does: "), "once an hour per house you follow, Forever AH's market list and its deals (under market value, under vendor price); an item's daily history when you open its Forever AH tab. ",
        "Requests are spaced a second apart, as Forever AH asks. Its numbers are shown beside Umbral Market's as a cross-check and never uploaded or shared."),
      xsCredits([st.credit || FAH_CREDIT], { lead: "Credit:" }),
      st.index_error ? h("p", { class: "flag sev-warn ws-normal" }, "Couldn't read Forever AH's house list: " + st.index_error.error) : null,
      st.on && houses.length ? table([
        { key: "m", label: "House", fixed: true, render: (r) => marketLabel(r[0]) },
        { key: "at", label: "Last read", render: (r) => r[1].ok_at ? fresh(r[1].ok_at, 2) : umbNum(null) },
        { key: "items", label: "Items", num: true, render: (r) => r[1].items == null ? umbNum(null) : umbNum(r[1].items) },
        { key: "c", label: "Complete", render: (r) => r[1].complete === false ? h("span", { class: "warn", title: r[1].reason || "" }, "partial") : r[1].complete ? "yes" : umbNum(null) },
        { key: "e", label: "Problem", render: (r) => r[1].error || r[1].why || r[1].reason || "" }], houses, { id: "fah-houses", limit: 50 })
        : st.on ? h("p", { class: "sub" }, "No house read yet.") : null);
  }
  load();
  return panel(["Forever AH (second source)", info("A second view of the same auction houses, from forever-ah.com. Opt-in. Used to cross-check Umbral Market, for deals and movers, and for daily price history.")], {}, body);
}

function externalSalesSettingsCard() {
  const body = h("div", {}, loading());
  async function load(note) {
    let st;
    try { st = await api("/api/external-sales/status"); } catch (e) { body.replaceChildren(...retryBox(e, () => load())); return; }
    const src = st.sources || {};
    const msg = h("span", { class: "note", role: "status", "data-xs-msg": "1" }, note || "");
    const save = (payload, what) => saveControl(() => post("/api/settings", payload), { what,
      ok: () => load(Object.values(payload).some((v) => v === true) && Object.keys(payload).some((k) => k.startsWith("external_sales."))
        ? "Saved. Downloads start within a minute, in the background." : "Saved."),
      set: () => load(), prev: null });
    const any = Object.values(src).some((v) => v && v.enabled);
    const row = (key) => {
      const v = src[key] || {};
      const box = h("input", { type: "checkbox", checked: !!v.enabled, "data-xs-toggle": key, "aria-describedby": "xs-terms-" + key });
      box.addEventListener("change", () => { msg.textContent = "Saving…"; save({ ["external_sales." + key]: box.checked }, XS_SOURCE[key]); });
      const [pc, pw] = XS_STATE[v.state] || ["pill st", v.state ? String(v.state).replace(/_/g, " ") : "unknown"];
      const attr = v.attribution && typeof v.attribution === "object" ? (v.attribution.attribution || v.attribution.terms || null) : null;
      const credits = key === "umbral" ? [v.credit, (src.tsm || {}).credit] : [v.credit];
      return h("div", { class: "xs-src", "data-xs-source": key },
        h("div", { class: "row wrap gap-8 ai-c" }, h("label", { class: "row gap-6 ai-c xs-toggle" }, box, h("b", {}, XS_SOURCE[key])),
          h("span", { class: pc, "data-xs-state": v.state || "unknown" }, pw)),
        h("p", { class: "note xs-terms", id: "xs-terms-" + key, "data-xs-terms": key }, h("b", {}, "Terms: "), v.terms || "not given"),
        xsCredits(credits, { lead: "Credit:" }),
        attr ? h("p", { class: "sub", "data-xs-attribution": key }, "The source's own notice: ", shortText(attr, 300)) : null,
        v.enabled ? statStrip([["Last good", v.age_h == null ? null : `${xsHours(v.age_h)} ago`, v.last_ok ? "Last good download: " + new Date(v.last_ok).toLocaleString() : "No download has worked yet"],
          ["Rows", v.rows == null ? null : Number(v.rows).toLocaleString(), "Rows stored (kept 35 days)"],
          ["Failing", (v.failing || []).length ? v.failing.join(", ") : "none", "Houses or files whose last download failed"]]) : null,
        v.enabled && v.cadence ? h("p", { class: "sub" }, "Cadence: " + v.cadence + ".") : null,
        v.enabled && v.message ? h("p", { class: "flag sev-warn ws-normal" }, v.message) : null,
        v.enabled && v.blocked_until && v.blocked_until > Date.now() ? h("p", { class: "sub" }, "Rate limited: no request until ", new Date(v.blocked_until).toLocaleTimeString(), ".") : null);
    };
    const dem = h("input", { type: "checkbox", checked: st.demand_external_setting !== false, "data-xs-toggle": "demand", "aria-describedby": "xs-demand-what" });
    dem.addEventListener("change", () => { msg.textContent = "Saving…"; save({ "demand.external": dem.checked }, "Use as demand evidence"); });
    const slug = h("input", { type: "text", value: st.realm_slug || "", placeholder: "empty = region file only", class: "w-220", "aria-label": "TSM realm slug",
      "aria-describedby": "xs-slug-hint", autocomplete: "off", spellcheck: "false", "data-xs-slug": "1" });
    const slugErr = h("span", { class: "note warn", role: "alert", id: "xs-slug-err" });
    const saveSlug = async (e) => {
      e.preventDefault();
      slugErr.textContent = ""; slug.removeAttribute("aria-invalid");
      try { await post("/api/settings", { "tsm.realm_slug": slug.value.trim() }); await load("Saved."); }
      catch (err) { slug.setAttribute("aria-invalid", "true"); slug.setAttribute("aria-errormessage", "xs-slug-err"); slugErr.textContent = "Not saved: " + err.message; }
    };
    body.replaceChildren(
      stateNote("info", [h("b", {}, "Stays on this computer; never shared. "), "The figures are never uploaded to the shared-sales collector, the shared data repo or the in-game data file."], { tag: "Local only", attrs: { "data-xs-local": "1" } }),
      row("umbral"), row("tsm"),
      any ? h("div", { class: "xs-src", "data-xs-demand-toggle": "1" },
        h("label", { class: "row gap-6 ai-c" }, dem, h("b", {}, "Use as demand evidence")),
        h("p", { class: "note", id: "xs-demand-what" }, "On: TSM's per-house sold per day stands in where Gold Intel's own estimate is poor or missing and is a weak prior otherwise; region figures only flag large gaps. Off: the figures are shown but change no number.")) : null,
      h("form", { class: "xs-src", onsubmit: saveSlug },
        h("label", { class: "row wrap gap-8 ai-c" }, h("b", {}, "TSM realm slug"), slug, h("button", { type: "submit" }, "Save")), slugErr,
        h("p", { class: "note", id: "xs-slug-hint" }, "Only needed for TSM's per-realm files. Leave it empty to use the region file; Gold Intel never guesses it.")),
      h("div", { class: "row wrap gap-8 ai-c" }, h("a", { href: "#/datahealth" }, "Download health: Data health"), msg));
  }
  load();
  return card(["External sales data (TSM)", info("Optional, both off by default. TradeSkillMaster's sales figures come from what its users' addons recorded selling: a sample of the market, not every sale. Blizzard's data only shows what is listed, so Gold Intel otherwise infers sales from listings that disappear (sales, cancels and expiries look alike).")], body);
}

// ── Item page: the External sales card (GET /api/external-sales/item/{key}) ──
// credits: the card's (the payload's) credits; a TSM-only series' CSV carries TradeSkillMaster's alone
function xsTrend(history, credits = []) {
  const keys = Object.keys(history || {}).filter((k) => (history[k] || []).length);
  if (!keys.length) return null;
  const cols = [{ key: "day", label: "Day (UTC)", sortVal: (r) => r.day, render: (r) => dayDate(r.day) },
    { key: "sold_per_day", label: "Sold/day", num: true, render: (r) => r.sold_per_day == null ? noData("Not in this day's file", "n/a") : perDay(r.sold_per_day) },
    { key: "sale_rate", label: "Sale rate", num: true, render: (r) => r.sale_rate == null ? noData("Not in this day's file", "n/a") : pct(r.sale_rate, 1) },
    { key: "avg_sale", label: "Avg sale", num: true, render: (r) => money(r.avg_sale) },
    { key: "market_value", label: "Market value", num: true, prio: 3, render: (r) => money(r.market_value) }];
  return h("div", { class: "grid g2 xs-trend", "data-xs-trend": "1" }, keys.map((k) => {
    const rows = history[k], name = (XS_SCOPE[k] || k) + ": sold a day";
    const n = rows.filter((r) => r.sold_per_day != null).length;
    return h("div", { "data-xs-series": k }, h("h4", { class: "mb-4" }, XS_SCOPE[k] || k, h("span", { class: "sub m-0" }, ` · ${rows.length} day(s) stored`)),
      lineChart([{ name, color: k === "umbral:house" ? "var(--intel)" : "var(--text-2)", points: rows.map((r) => [r.day * DAY_MS, r.sold_per_day ?? null]) }],
        { mini: true, fmt: perDay, xfmt: UTC_DAY, gap: 1.5 * DAY_MS, label: `${name}, last 35 days (${n} day(s) with a figure)`,
          empty: "Not enough days to chart yet: a trend needs two or more stored days." }),
      chartTable(`${XS_SCOPE[k] || k} by day, as a table (${rows.length})`, cols, rows.slice().reverse(), "xs-hist-" + k.replace(":", "-"), { credits: xsSeriesCredits(k, credits) }));
  }));
}
function xsEstimateFig(label, e, opts = {}) {
  if (!e || e.units_per_day == null) return [label, null, e ? "no estimate" : "not computed", { why: "No sales estimate for this item here" }];
  return [label, `~${perDay(e.units_per_day)}/day`,
    [e.lo80 != null && e.hi80 != null ? `80% ${perDay(e.lo80)}–${perDay(e.hi80)}${e.method === "external_house" ? " (assumed)" : ""} · ` : "", h("span", { class: "pill " + ({ good: "ok", rough: "warn", poor: "bad" }[e.label] || "") }, e.label || "unrated"),
      h("div", { class: "sub m-0", "data-xs-method": e.method || "" }, xsMethod(e.method)), opts.extra || null]];
}
// The credits of one stored series: Umbral's per-house figures (TSM's) carry both; TSM's own files TradeSkillMaster's.
const xsSeriesCredits = (k, credits) => {
  const all = credits || [];
  const tsm = all.filter((c) => c && /tradeskillmaster\./.test(String(c.url || "")));
  return String(k).startsWith("umbral") || !tsm.length ? all : tsm;
};
function externalSalesItemView(d, name) {
  const en = d.enabled || {};
  const setLink = h("a", { href: "#/settingssync" }, "Settings → Sync & sharing");
  if (!en.umbral && !en.tsm) return emptyState("External sales figures are off.", ["Turn on TSM's sales figures (via Umbral Market per house, or TSM's region file) in ", setLink, ". Off by default; the figures stay on this computer."], { attrs: { "data-xs-state": "off" } });
  if (d.variant) {
    const b = baseId(d.item_key);
    return emptyState("No external figures for this variant.", ["TSM and Umbral publish figures for base items only, and Gold Intel never folds a variant into its base item. ",
      b ? h("a", { href: "#/item/" + b }, "Open the base item") : null], { attrs: { "data-xs-state": "variant" } });
  }
  const hist = d.history || {};
  const hasHist = Object.values(hist).some((x) => (x || []).length);
  if (!d.house && !d.region && !hasHist) {
    return emptyState("No external figures for this item yet.", [en.umbral && !d.house_ref ? "This market has no known Blizzard house, so Umbral's per-house figures can't be matched to it. " : "",
      "TSM users may have recorded no sales of it, or the first download has not run yet. Download state: ", setLink, "."], { attrs: { "data-xs-state": "none" } });
  }
  const figsRows = [d.house ? { ...d.house, _k: "umbral:house" } : null, d.region ? { ...d.region, _k: "tsm:region" } : null].filter(Boolean);
  const stale = figsRows.filter((f) => f.age_h != null && f.age_h > XS_STALE_H);
  const lastHist = (k) => { const a = hist[k] || []; return a.length ? a[a.length - 1] : null; };
  const oldHouse = !d.house && lastHist("umbral:house"), oldRegion = !d.region && lastHist("tsm:region");
  const fs = (f, k) => (f.field_scope || {})[k] ? ` (${f.field_scope[k]})` : "";
  const nameEl = d.umbral_item_url && /^https:\/\//.test(d.umbral_item_url)
    ? h("a", { href: d.umbral_item_url, target: "_blank", rel: "noopener noreferrer", "data-xs-item-link": "1" }, name || "item " + d.item_key, " on Umbral Market")
    : h("span", {}, name || "item " + d.item_key);
  const used = d.estimate_in_use, own = d.own_estimate;
  const credits = (d.credits || []).length ? d.credits : figsRows.flatMap((f) => f.credits || []);
  return h("div", { class: "xs-item-body", "data-xs-state": stale.length || oldHouse || oldRegion ? "stale" : "ok" },
    h("div", { class: "row wrap gap-8 ai-c mb-8" }, h("span", { class: "xs-name" }, nameEl), evidenceTag("third_party"),
      d.external_in_use ? whyChip("in use", "With \"Use as demand evidence\" on, these figures change the estimate in use (see below).", "plain", { "data-xs-inuse": "1" })
        : whyChip("shown only", "These figures change no number here: Gold Intel's own estimate is in use.", "plain", { "data-xs-inuse": "0" })),
    stale.length ? staleState(`${stale.map((f) => XS_SCOPE[f._k]).join(" and ")}: older than ${XS_STALE_H} h (${stale.map((f) => xsHours(f.age_h)).join(", ")}). TSM may not have updated, or the download is failing (Data health).`) : null,
    oldHouse || oldRegion ? staleState([oldHouse ? `The newest per-house figure is from ${dayDate(oldHouse.day)}` : null, oldRegion ? `the newest region figure is from ${dayDate(oldRegion.day)}` : null].filter(Boolean).join("; ")
      + ": older than 3 days, so it is not shown as current or used. The trend below still has it.") : null,
    figs([xsEstimateFig("Gold Intel's own estimate", own), xsEstimateFig("Estimate in use", used)]),
    xsDemandBits(used, { noCredits: true, before: true, noEv: true, words: true }),
    figsRows.length ? table([
      { key: "_k", label: "Source", fixed: true, render: (f) => h("span", {}, XS_SCOPE[f._k] || f._k) },
      { key: "sold_per_day", label: "Sold/day", num: true, tip: "Units a day TSM users recorded selling: a sample, not every sale", render: (f) => f.sold_per_day == null ? noData("Not in the source's file", "n/a") : h("span", {}, perDay(f.sold_per_day), h("span", { class: "sub m-0" }, fs(f, "sold_per_day"))) },
      { key: "sale_rate", label: "Sale rate", num: true, tip: "Share of TSM users' auctions of it that sold, over all prices they posted at (region-wide)", render: (f) => f.sale_rate == null ? noData("Not in the source's file", "n/a") : h("span", {}, pct(f.sale_rate, 1), h("span", { class: "sub m-0" }, fs(f, "sale_rate"))) },
      { key: "avg_sale", label: "Avg sale", num: true, prio: 2, tip: "Average price TSM users sold at: shown, not used in any calculation", render: (f) => h("span", {}, money(f.avg_sale), f.avg_sale != null ? h("span", { class: "sub m-0" }, fs(f, "avg_sale")) : null) },
      { key: "age_h", label: "Age", num: true, render: (f) => f.age_h == null ? noData("The source gave no update time", "unknown") : f.age_h > XS_STALE_H ? h("span", { class: "flag sev-warn" }, xsHours(f.age_h) + " · stale") : xsHours(f.age_h) }],
      figsRows, { id: "xs-figs", label: "External sales figures", credits }) : null,
    xsTrend(hist, credits),
    d.note ? h("p", { class: "note" }, d.note) : null,
    xsCredits(credits));
}
function externalSalesCard(key, name) {
  const body = h("div", {}, loading("Loading external sales figures…"));
  const load = async () => {
    body.replaceChildren(loading("Loading external sales figures…"));
    try { body.replaceChildren(externalSalesItemView(await api("/api/external-sales/item/" + encodeURIComponent(key) + "?" + mq()), name)); }
    catch (e) { body.replaceChildren(...retryBox(e, load)); }
  };
  load();
  return panel(["External sales", info("TradeSkillMaster's sales figures for this item (TSM users' recorded sales: a sample, not every sale) next to Gold Intel's own estimate, which is inferred from listings that disappeared. Per-house figures come via Umbral Market; region figures from TSM's public file. The trend is every day stored in the last 35 days.")],
    { class: "xs-item" }, body);
}

// ── Data health: the downloads' own block (pipeline.external_sales; sources/external_sales.health_section) ──
function externalSalesHealthPanel(xs) {
  const st = xs && xs.status ? xs.status : "unknown";
  const [cls, word] = PIPE_STATUS[st] || PIPE_STATUS.unknown;
  const reasons = (xs && xs.reasons) || [];
  const srcs = Object.entries((xs && xs.sources) || {});
  const fails = ((xs && xs.failures) || []).slice().reverse();
  return panel(["External sales downloads", info("TSM's sales figures via Umbral Market (per house, hourly) and TSM's region file (daily): opt-in, apart from the shared data pipeline. Off means nothing is downloaded and no number uses them. Unknown is never counted as healthy.")],
    { class: "xs-health", tools: [h("span", { class: cls, "data-xs-health": st }, word)] },
    !xs ? h("div", { class: "health-unknown" }, "Not reported by the server: unknown, not healthy.")
      : st === "off" ? h("div", { class: "health-unknown" }, "Both sources are off: nothing is downloaded and no number uses third-party sales.")
        : st === "healthy" ? h("div", { class: "health-ok" }, "Every source that is on downloaded recently.")
          : h("ul", { class: "health-advice" + (st === "failing" ? " bad" : st === "unknown" ? " unknown" : ""), "aria-label": "External sales: reasons" },
            (reasons.length ? reasons : [st === "unknown" ? "Not known yet: not counted as healthy" : "No reason given"]).map((r) => h("li", {}, oneLine(r)))),
    srcs.length ? table([
      { key: "_k", label: "Source", fixed: true, render: (r) => h("span", { title: XS_SOURCE[r._k] || null }, r._k === "umbral" ? "Umbral Market (house)" : r._k === "tsm" ? "TSM (region)" : r._k) },
      { key: "state", label: "State", render: (r) => { const [c, w] = XS_STATE[r.state] || ["pill st", r.state || "unknown"]; return h("span", { class: c }, w); } },
      { key: "age_h", label: "Last good download", num: true, render: (r) => !r.enabled ? "" : r.age_h == null ? noData("No download has worked yet", "never") : `${xsHours(r.age_h)} ago` },
      { key: "rows", label: "Rows", num: true, prio: 3, render: (r) => r.rows == null ? noData() : Number(r.rows).toLocaleString() },
      { key: "failing", label: "Failing", wrap: true, render: (r) => (r.failing || []).length ? h("span", { class: "flag sev-warn ws-normal" }, r.failing.join(", ")) : "none" }],
      srcs.map(([k, v]) => ({ ...v, _k: k })), { id: "xs-health", label: "External sales sources" }) : null,
    fails.length ? h("details", { "data-xs-failures": "1" }, h("summary", {}, `Recent failures (${fails.length})`),
      table([{ key: "at", label: "When", sortVal: (r) => r.at, render: (r) => r.at ? age(r.at) : "unknown" },
        { key: "source", label: "Source", render: (r) => r.source === "umbral" ? "Umbral Market" : r.source === "tsm" ? "TradeSkillMaster" : r.source || "" },
        { key: "what", label: "What" }, { key: "cls", label: "Class", render: (r) => String(r.cls || "").replace(/_/g, " ") },
        { key: "error", label: "Error", wrap: true }], fails, { id: "xs-fail", label: "External sales download failures" })) : null,
    xsCredits(xs && xs.credits),
    h("p", { class: "sub" }, "Turn sources on or off: ", h("a", { href: "#/settingssync" }, "Settings → Sync & sharing"), "."));
}

// ── Scorecard: is Gold Intel's inferred "sold a day" biased? (GET /api/external-sales/check) ──
// On the Scorecard next to the other model checks (confidence calibration, undercut model): it judges a model
// (demand inference) against an outside sample, not the freshness of a data feed (that is Data health).
const XS_LABEL_ROW = { all: "All items", good: "Trust good", rough: "Trust rough", poor: "Trust poor" };
function externalSalesCheckView(d) {
  const set = h("a", { href: "#/settingssync" }, "Settings → Sync & sharing");
  if (d.state === "off") return emptyState("Umbral Market is off.", ["The check compares Gold Intel's own estimates with TSM's per-house sales. Turn Umbral Market on in ", set, "."], { attrs: { "data-xs-check": "off" } });
  if (d.state !== "ok") return h("div", { "data-xs-check": d.state || "unknown" }, emptyState(oneLine(d.why || (d.state === "no_overlap" ? "no item has both a Gold Intel estimate and a TSM per-house figure" : "nothing to compare")) + ".",
    d.state === "no_data" ? ["Downloads run hourly once Umbral Market is on; their state is in ", set, "."] : null), xsCredits(d.credits));
  const st = d.stats || {}, a = st.all || {}, minN = d.min_n_for_verdict || 30;
  const enough = (a.n || 0) >= minN && !!d.verdict;
  const sk = d.skipped || {};
  return h("div", { "data-xs-check": "ok" },
    h("div", { class: "row wrap gap-8 ai-c mb-8" },
      enough ? whyChip(oneLine(d.verdict), d.meaning, "plain", { "data-xs-verdict": "1" })
        : whyChip("insufficient", `${a.n || 0} of the ${minN} items needed for a verdict.`, "plain", { "data-xs-verdict": "insufficient" }),
      evidenceTag("calculated"), h("span", { class: "sub m-0" }, `${d.house_ref ? d.house_ref + " · " : ""}${d.external_items ?? "?"} item(s) with a TSM figure · checked ${age(d.checked_at)}`)),
    table([
      { key: "_k", label: "Items", fixed: true, render: (r) => XS_LABEL_ROW[r._k] || r._k },
      { key: "n", label: "n", num: true, render: (r) => r.n < minN ? h("span", { title: `${minN} needed for a verdict` }, String(r.n), h("span", { class: "sub m-0" }, ` of ${minN}`)) : String(r.n) },
      { key: "median_ratio", label: "Median own / TSM", num: true, render: (r) => r.median_ratio == null ? noData("No item to compare", "n/a") : xsRatio(r.median_ratio) },
      { key: "p25_ratio", label: "25–75% band", num: true, render: (r) => r.p25_ratio == null ? noData("No item to compare", "n/a") : `${xsRatio(r.p25_ratio)} – ${xsRatio(r.p75_ratio)}` },
      { key: "spearman", label: "Spearman", num: true, tip: "Rank correlation: near 1, both order items alike", render: (r) => r.spearman == null ? noData("Needs 3+ items with some spread", "n/a") : (+r.spearman).toFixed(2) },
      { key: "share_over_2x", label: "Over 2×", num: true, prio: 2, render: (r) => r.share_over_2x == null ? "n/a" : pct(r.share_over_2x) },
      { key: "share_under_half", label: "Under 0.5×", num: true, prio: 2, render: (r) => r.share_under_half == null ? "n/a" : pct(r.share_under_half) }],
      ["all", "good", "rough", "poor"].filter((k) => st[k]).map((k) => ({ ...st[k], _k: k })), { id: "xs-check", label: "Gold Intel's estimate against TSM's per-house sales" }),
    h("p", { class: "sub", "data-xs-skipped": "1" }, "Left out: ", [["no_own_estimate", "no own estimate"], ["own_prior_only", "no sale seen by Gold Intel"], ["external_zero", "TSM figure is 0"], ["own_zero", "own estimate is 0"]]
      .map(([k, l]) => `${l}: ${sk[k] ?? "n/a"}`).join(" · "), "."),
    (d.largest_gaps || []).length ? h("details", { "data-xs-gaps": "1" }, h("summary", {}, `Largest gaps (${d.largest_gaps.length})`),
      table([{ key: "item_key", label: "Item", clip: true, sortVal: (r) => r.name || r.item_key, render: (r) => itemLink(r.item_key, r.name || null) },
        { key: "own", label: "Gold Intel/day", num: true, render: (r) => perDay(r.own) }, { key: "external", label: "TSM/day", num: true, render: (r) => perDay(r.external) },
        { key: "ratio", label: "Ratio", num: true, render: (r) => xsRatio(r.ratio) }, { key: "label", label: "Trust", render: (r) => r.label || "unrated" }],
      d.largest_gaps, { id: "xs-gaps", label: "Largest gaps between Gold Intel and TSM" })) : null,
    h("p", { class: "note" }, d.meaning || ""),
    xsCredits(d.credits));
}
function externalSalesCheckCard() {
  const body = h("div", {}, loading("Comparing with TSM's per-house sales…"));
  const load = async () => {
    body.replaceChildren(loading("Comparing with TSM's per-house sales…"));
    try { body.replaceChildren(externalSalesCheckView(await api("/api/external-sales/check?" + mq()))); } catch (e) { body.replaceChildren(...retryBox(e, load)); }
  };
  load();
  return card(["Is the sales inference biased?", info("Gold Intel's own sales estimate (third-party figures off) against TSM users' recorded sales at this house (via Umbral Market), over the items that have both. A gap is a question about both numbers: TSM's figure is a sample of its users' sales, not every sale. A verdict needs 30 items.")], body);
}

// ── Scorecard: the sales-rate fusion filter in SHADOW mode (GET /api/demand/fused; services/fusion_shadow.py,
// docs/SALES_FUSION.md). Beside the other model checks. A pure renderer of the payload: every number is the payload's
// own (missing stays n/a, never 0), the evidence class is "estimate", and nothing here feeds any other number.
// States: building (the background pre-build is making it; the card polls), error, empty (no demand rows),
// insufficient (house biases not learned), stale (built from older data, or the newest snapshot is old), ready.
const FZ_SOURCE = { inference: "listing inference", tsm_house: "TSM (house, via Umbral)", own_share: "your sales ÷ share", own_floor: "your sales (floor)",
  shared_floor: "shared sales (floor)", certain: "certain sales (floor)", tsm_zero: "TSM recorded none", prior: "prior" };
const FZ_LABEL_CLS = { good: "ok", rough: "warn", poor: "bad" };
const FZ_MEANING = "Shadow: computed beside the current estimate for comparison only. No number Gold Intel uses (sizing, rankings, days to sell, the in-game file) reads it.";
const fzLabel = (l, pre = "") => l ? h("span", { class: "pill " + (FZ_LABEL_CLS[l] || ""), "data-fz-label": l }, pre + l) : null;
// a rate with its 80% range under it; n/a when the model gave none
function fzRate(e, which) {
  if (!e || e.units_per_day == null) return noData(which === "current" ? "The current model has no estimate from these rows" : "No fused estimate", "n/a");
  // stacked (the figure, its range under it) so two rate columns fit a phone without scrolling sideways
  return h("div", { class: "fz-rate", "data-fz-rate": which }, h("div", { class: "nowrap" }, perDay(e.units_per_day) + "/day"),
    e.lo80 != null && e.hi80 != null ? h("div", { class: "sub m-0 nowrap fz-range" }, `80% ${perDay(e.lo80)}–${perDay(e.hi80)}`) : null);
}
// the top sources by their share of the evidence (weights), named in words
const fzSources = (w) => Object.entries(w || {}).filter(([, v]) => v != null && v >= 0.005).sort((a, b) => b[1] - a[1]).slice(0, 3)
  .map(([k, v]) => `${FZ_SOURCE[k] || String(k).replace(/_/g, " ")} ${pct(v)}`).join(" · ") || "n/a";
// the constraints that bound the estimate (a floor it was raised to, or one that pushed the filter)
function fzConstraints(cs) {
  const b = (cs || []).filter((c) => c && (c.clamped || (c.binding_days || 0) > 0));
  if (!b.length) return h("span", { class: "sub m-0" }, "none binding");
  return b.map((c) => `${FZ_SOURCE[c.code] || String(c.code).replace(/_/g, " ")}${c.per_day != null ? ` ≥ ${perDay(c.per_day)}/day` : ""}${c.clamped ? " (raised to it)" : ""}${c.binding_days ? ` · ${c.binding_days} d binding` : ""}`).join("; ");
}
function fusionShadowView(d, retry) {
  const when = (ms) => ms ? age(ms) : "unknown";
  const meaning = h("p", { class: "note", "data-fz-meaning": "1" }, oneLine(d.meaning || FZ_MEANING));
  if (d.status === "building") return h("div", { "data-fz-state": "building" },
    loading("Building the fused estimates in the background (about 10 s on a big house). This card updates on its own."), meaning);
  if (d.status === "error") return h("div", { "data-fz-state": "error" },
    h("div", { class: "error", role: "alert" }, "The fusion run failed: " + oneLine(d.error || "unknown error") + ". No number changed: it is a shadow model."),
    retry ? h("button", { type: "button", onclick: retry }, "Try again") : null, meaning);
  if (d.status !== "ready") return h("div", { "data-fz-state": "unknown" }, emptyState("Unknown state: " + String(d.status || "none") + "."), meaning);
  const items = d.items || [], hs = d.house || {}, sw = d.switch_rule || {}, sm = d.summary || {};
  const inf = hs.inf || {}, tsm = hs.tsm || {}, both = (hs.n_with_inference_and_tsm || 0) > 0;
  const learned = !!inf.learned || !!tsm.learned;
  const stay = sw.verdict !== "switch_allowed";
  const head = h("div", { class: "row wrap gap-8 ai-c mb-8" },
    whyChip("shadow", FZ_MEANING, "plain", { "data-fz-shadow": "1" }), evidenceTag("estimate"),
    whyChip(stay ? "stay in shadow" : "switch allowed", (sw.reasons || []).join(" ") || sw.rule || "", stay ? "plain" : "warn", { "data-fz-verdict": sw.verdict || "stay_shadow" }),
    h("span", { class: "sub m-0" }, `${d.items_total ?? items.length} item(s), last ${d.days} days · built ${when(d.built_at)}${d.house_area ? " · " + d.house_area : ""}`));
  const states = [
    d.stale ? staleState(`Built ${when(d.built_at)} from older data${d.rebuilding ? "; a rebuild is running in the background" : ""}.`) : null,
    d.data_stale ? staleState(`The newest snapshot behind these estimates was taken ${when(d.data_as_of)}.`) : null,
    d.stale && d.error ? h("div", { class: "error", role: "alert" }, "The last rebuild failed: " + oneLine(d.error) + ". Showing the previous run.") : null];
  if (!items.length) return h("div", { "data-fz-state": "empty" }, head, ...states,
    emptyState("No demand rows.", `Fusion needs paired Blizzard snapshots of this house (demand rows) in the last ${d.days} days. Import or sync snapshots a few hours apart.`), meaning);
  const sentence = (key, b) => h("li", { "data-fz-bias": key }, h("span", { class: "pill " + (b.learned ? "ok" : "warn"), "data-fz-learned": b.learned ? "1" : "0" }, b.learned ? "learned" : "not learned"), " ", oneLine(b.text || "no estimate") + ".");
  const house = h("ul", { class: "note-list fz-house", "aria-label": "House biases" },
    inf.text ? sentence("inf", inf) : null,
    d.tsm_used || both ? sentence("tsm", tsm) : h("li", { "data-fz-bias": "tsm" }, h("span", { class: "pill", "data-fz-learned": "na" }, "no data"), " TSM: no per-house figures in this run, so TSM's share of sales here is not estimated."),
    both && hs.inf_over_tsm ? sentence("inf_over_tsm", hs.inf_over_tsm) : null);
  const notesAll = items.map((it) => ((it.fused || {}).notes || []).join(" "));
  const sharedNote = notesAll.length && notesAll.every((n) => n === notesAll[0]) ? notesAll[0] : null;
  const cols = [
    { key: "item_key", label: "Item", clip: true, fixed: true, sortVal: (r) => r.name || r.item_key, render: (r) => itemLink(r.item_key, r.name || null) },
    { key: "current", label: "Current", num: true, tip: "The current model (Gamma-Poisson on the listing inference) on the same rows: units a day and its 80% range", sortVal: (r) => (r.current || {}).units_per_day ?? -1,
      render: (r) => h("div", {}, fzRate(r.current, "current"), r.current ? h("div", { class: "sub m-0" }, fzLabel(r.current.label)) : null) },
    { key: "fused", label: "Fused", num: true, tip: "The fusion filter: units a day, its 80% range, the label of the level and (rank) of the ranking against other items here", sortVal: (r) => (r.fused || {}).units_per_day ?? -1,
      render: (r) => h("div", {}, fzRate(r.fused, "fused"), h("div", { class: "sub m-0" }, fzLabel((r.fused || {}).label)),
        (r.fused || {}).label_ranking ? h("div", { class: "sub m-0" }, fzLabel(r.fused.label_ranking, "rank ")) : null) },
    { key: "ratio", label: "Fused ÷ current", num: true, prio: 3, sortVal: (r) => r.current && r.current.units_per_day ? (r.fused || {}).units_per_day / r.current.units_per_day : null,
      render: (r) => r.current && r.current.units_per_day && (r.fused || {}).units_per_day != null ? (r.fused.units_per_day / r.current.units_per_day).toFixed(2) + "×" : noData("No current estimate to compare", "n/a") },
    { key: "weights", label: "Top sources", wrap: true, prio: 2, tip: "Each source's share of the evidence behind the fused number", sortVal: (r) => ((r.fused || {}).weights || {}).inference ?? -1, render: (r) => fzSources((r.fused || {}).weights) },
    { key: "constraints", label: "Binding constraints", wrap: true, prio: 3, sortVal: (r) => ((r.fused || {}).constraints || []).length, render: (r) => fzConstraints((r.fused || {}).constraints) }];
  if (!sharedNote) cols.push({ key: "notes", label: "Notes", wrap: true, prio: 3, render: (r) => ((r.fused || {}).notes || []).join(" ") || "" });
  return h("div", { "data-fz-state": learned ? (d.stale || d.data_stale ? "stale" : "ready") : "insufficient" }, head, ...states, meaning,
    learned ? null : h("p", { class: "note warn", "data-fz-insufficient": "1" }, h("b", {}, "Insufficient: "),
      "biases not learned: no own sales with a known share. The level rests on the priors, so the fused ranges stay wide; the ranking label can still be useful."),
    h("h4", { class: "mb-4" }, "What the filter learned about this house"), house,
    sm.median_fused_over_current != null ? h("p", { class: "sub", "data-fz-summary": "1" }, `Median fused ÷ current ${(+sm.median_fused_over_current).toFixed(2)}×; ${sm.current_inside_fused80 == null ? "n/a" : pct(sm.current_inside_fused80)} of the current estimates fall inside the fused 80% range.`) : null,
    sm.honesty ? h("p", { class: "sub", "data-fz-honesty": "1" }, oneLine(sm.honesty) + ".") : null,
    // a note every row shares is said once (not when it only repeats the Insufficient line above)
    sharedNote && !(!learned && /^biases not learned/.test(sharedNote)) ? h("p", { class: "sub", "data-fz-shared-note": "1" }, "Every row: " + sharedNote.replace(/\.$/, "") + ".") : null,
    table(cols, items, { id: "fz-items", label: "Current against fused sales a day", sort: { key: "fused", asc: false }, credits: d.tsm_used ? d.credits : null,
      total: d.items_total, limit: 200 }),
    d.tsm_used ? xsCredits(d.credits, { lead: "TSM figures used in the fusion:" }) : null,
    h("details", { "data-fz-switch": "1" }, h("summary", {}, `Switch rule: ${stay ? "stay in shadow" : "switch allowed"}`),
      (sw.reasons || []).length ? h("ul", { class: "note-list" }, sw.reasons.map((r) => h("li", {}, oneLine(r)))) : null,
      h("p", { class: "note" }, "The fused model may replace the current one only when: " + String(sw.rule || "it does better on held-out weeks of your own sales").replace(/\.$/, "") + ".")));
}
function fusionShadowCard() {
  const body = h("div", {}, loading("Loading the sales-rate fusion…"));
  const req = () => api("/api/demand/fused?" + mq("&days=14&limit=200"));
  const show = (d) => body.replaceChildren(fusionShadowView(d, load));
  async function load() {
    body.replaceChildren(loading("Loading the sales-rate fusion…"));
    let d;
    try { d = await req(); } catch (e) { body.replaceChildren(...retryBox(e, load)); return; }
    show(d);
    if (d.status === "building" || (d.status === "ready" && d.rebuilding)) pollWhile(body, req, show, (x) => x.status === "building" || (x.status === "ready" && x.rebuilding), 4000);
  }
  load();
  return card(["Sales-rate fusion (shadow)", info("A second model of units sold a day: one filter that weighs the listing inference, TSM's per-house figures, your own sales and the shared sales by how noisy each is, and learns each source's bias at this house. It runs in shadow: shown here next to the current estimate, never used for any number. Details: docs/SALES_FUSION.md.")], body);
}

// ── Settings → Sync & sharing: the shadow fusion's opt-in key on the item payloads (demand.fusion_shadow) ──
function fusionShadowSettingsCard(settings) {
  const msg = h("span", { class: "note", role: "status", "data-fz-msg": "1" });
  const box = h("input", { type: "checkbox", checked: (settings || {})["demand.fusion_shadow"] === true, "data-fz-toggle": "1", "aria-describedby": "fz-what" });
  box.addEventListener("change", () => {
    msg.textContent = "Saving…";
    const want = box.checked;
    saveControl(() => post("/api/settings", { "demand.fusion_shadow": want }), { what: "sales-rate fusion (shadow)",
      ok: (x) => { box.checked = (x || {})["demand.fusion_shadow"] === true; msg.textContent = "Saved."; },
      set: (v) => { box.checked = v === true; msg.textContent = "Not saved."; }, prev: !want,
      reload: async () => (await api("/api/settings"))["demand.fusion_shadow"] });
  });
  return card(["Sales-rate fusion (shadow)", info("An experimental second model of units sold a day (docs/SALES_FUSION.md). It changes no number whatever this setting says.")],
    h("label", { class: "row gap-6 ai-c" }, box, h("b", {}, "Add the shadow fused estimate to item data")),
    h("p", { class: "note", id: "fz-what" }, "Off by default. On: the item page's and the item signals' demand data (API) also carry a separate ", h("code", {}, "fused"),
      " estimate. Sizing, rankings, days to sell and the in-game file never read it. The comparison itself is always on the ", h("a", { href: "#/scorecard" }, "Signal Scorecard"), "."),
    msg);
}

async function settingsView(group) {
  const [st, settings] = await Promise.all([api("/api/status"), api("/api/settings")]);
  const ruleset = h("select", {}, ["pvp", "normal", "rp", "rppvp"].map((r) => h("option", { value: r, selected: r === (settings.ruleset || "pvp") }, r)));
  const msg = h("div", { class: "note" });
  const rmsg = h("span", { class: "note" });
  const file = h("input", { type: "file", accept: ".lua,.csv,.json", "aria-label": "File to import" });
  const fmt = h("select", { "aria-label": "File format" }, [["savedvariables", "GoldIntel.lua (addon export)"], ["csv", "CSV observations"], ["json", "JSON observations"], ["blizzard_api", "Blizzard API response"], ["ahfyi", "auctionhouse.fyi book"]].map(([v, l]) => h("option", { value: v }, l)));
  const obsAt = h("input", { type: "datetime-local" });
  // CSV/JSON: a partial batch unless this is ticked (a few rows must not become the house's full scan: TAB-APPA-005)
  const fullScan = h("input", { type: "checkbox" });
  async function doImport(e) {
    e.preventDefault();
    if (!file.files[0]) { msg.textContent = "Choose a file first."; return; }
    msg.textContent = "Importing…";
    try {
      const buf = await file.files[0].arrayBuffer();
      const path = fmt.value === "savedvariables" ? "/api/import/savedvariables" : `/api/import/observations?format=${fmt.value}&${mq()}${obsAt.value ? "&observed_at=" + Date.parse(obsAt.value) : ""}${fullScan.checked && (fmt.value === "csv" || fmt.value === "json") ? "&complete=1" : ""}`;
      const r = await api(path, { method: "POST", body: buf, raw: true });
      msg.textContent = "Imported: " + JSON.stringify(r, (k, v) => (Array.isArray(v) && v.length > 5 ? v.slice(0, 5) : v));
      // the markets the import made and each house's faction (new cart lines need it): fetched again now,
      // not left null until a reload (GB-068); this page and its message stay on screen
      state.chars = null; clientCacheClear();
      api("/api/status?full=0").then((st) => { state.status = st; paintChrome(); }).catch(() => { state.status = null; });
    } catch (err) { msg.textContent = "Import failed: " + err.message; }
  }
  const tok = h("input", { type: "password", "aria-label": "Access token", placeholder: "only if the server requires one", value: store.get("token", "") });
  const tmsg = h("span", { class: "note" });             // the token card's own message (TAB-APPA-007)
  const groups = {
    settings: () => [
    h("div", { class: "grid g2" },
      card("Your realm type", h("form", { class: "inline", onsubmit: (e) => { e.preventDefault();
        // its own message (its "Saved." showed in the Import card's), and the saved value back on failure (GB-037)
        saveControl(() => post("/api/settings", { ruleset: ruleset.value }), { what: "realm type", ok: (x) => { ruleset.value = x.ruleset || ruleset.value; rmsg.textContent = "Saved."; },
          set: (v) => { ruleset.value = v || "pvp"; rmsg.textContent = "Not saved."; }, prev: settings.ruleset, reload: async () => (await api("/api/settings")).ruleset }); } },
        h("label", {}, "Ruleset ", ruleset), h("button", {}, "Save"), rmsg),
        h("p", { class: "note" }, "Addon scans are filed under forever.<region>.<ruleset>.<faction>. Neutral (Blackwater) houses are detected from the zone name — unverified.")),
      card("Import data", h("form", { class: "inline", onsubmit: doImport }, fmt, file, h("label", {}, "Observed at (if not in file) ", obsAt),
        h("label", { title: "CSV/JSON only. Ticked: the file lists every auction at the house, so items missing from it count as sold out and it becomes the latest full scan. Unticked: only the items in the file are updated." }, fullScan, " complete scan of the house"),
        h("button", { class: "primary" }, "Import")), msg,
        h("p", { class: "note" }, "SavedVariables are parsed as data only — never executed. Re-importing the same file changes nothing."))),
    h("div", { class: "grid g2" },
      dataSourcesCard(st),
      card("Addon diagnostics", table([{ key: "check_name", label: "Feature" }, { key: "ok", label: "Status", render: (r) => r.ok ? h("span", { class: "pill ok" }, "available")
        : (String(r.detail || "").startsWith("optional") ? h("span", { class: "pill", title: "Older API used only as a fallback; not needed on this client" }, "fallback not needed") : h("span", { class: "pill bad" }, "unavailable")) }, { key: "detail", label: "Missing" }, { key: "client_build", label: "Client" }], st.diagnostics, { id: "diag", empty: "Import an addon export to see which game APIs your client supports." }))),
    dbHealthCard(),
    pipelineHealthCard(),
    h("div", { class: "grid g2" },
      card("Access token", h("form", { class: "inline", onsubmit: (e) => { e.preventDefault(); store.set("token", tok.value); tmsg.textContent = "Token saved in this browser."; } }, tok, h("button", {}, "Save"), tmsg),
        h("p", { class: "note" }, "Needed only when the server is bound to a non-local address with GOLDINTEL_API_TOKEN."))),
    ],
    "settingssync": () => [addonDataCard(), hubCard(), sharedSalesCard(), externalSalesSettingsCard(), foreverAhSettingsCard(), fusionShadowSettingsCard(settings), ownSyncCard(), houseCard(st)],
    "settingskeys": () => [keysCard(), notifyCard(), remoteCard(), streamerCard(), aiCard(settings)],
    "settingscosts": () => [userCostsCard(settings), deRatesCard(settings), calibrationCard()],
    "settingsmaint": () => [
    h("div", { class: "grid g2" }, dbCompactCard(), backupsCard()),
    h("div", { class: "grid g2" }, card("Data quality", table([{ key: "kind", label: "Issue" }, { key: "n", label: "Count", num: true }], st.quality_issues, { id: "dq", empty: "No data-quality issues recorded." }),
        (st.recent_rejections || []).length ? h("div", {}, h("h4", {}, "Rows imports refused (last 7 days)"),
          table([{ key: "reason", label: "Why" }, { key: "n", label: "Rows", num: true }, { key: "last_at", label: "Latest", render: (r) => age(r.last_at) }],
            st.recent_rejections, { id: "dq-rej" })) : null), backfillCard(st)),
    appUpdateCard(), speedCard(),
    card("Attribution", h("p", { class: "note" }, "Market data: your own scans, Blizzard Game Data API, auctionhouse.fyi (player-contributed scans; price history uses their daily 'last' value). Game facts (drops, vendors, positions): Everloot, CC BY-SA 4.0. World of Warcraft and game data © Blizzard Entertainment. Not affiliated with Blizzard."))],
  };
  // only the open group's cards are built (each loads its own data)
  return h("div", { class: "grid", "data-settings-group": group }, ...groups[group]());
}
route("settings", "Settings & Data", async () => settingsView("settings"));
route("settingssync", "Settings: Sync & sharing", async () => settingsView("settingssync"));
route("settingskeys", "Settings: Keys, AI & alerts", async () => settingsView("settingskeys"));
route("settingscosts", "Settings: Costs & rates", async () => settingsView("settingscosts"));
route("settingsmaint", "Settings: Maintenance", async () => settingsView("settingsmaint"));

boot();
