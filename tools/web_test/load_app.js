// Load web/app.js into a fresh node `vm` context with the tiny DOM (dom.js), without starting it
// (the trailing `boot();` is left out). Returns the context: its top-level functions are properties;
// `ctx.run(code)` evaluates code in the same global scope, which also sees app.js's const/let
// bindings (Cart, clientCache, state, ...). `ctx.fetchRoutes` maps "METHOD /path" (or a RegExp test
// on "METHOD /path?query") to a handler (body) => {status, json}; every request is recorded in
// `ctx.requests`. Timers run for real; `ctx.flush()` waits for pending promises and short timers.
"use strict";
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const dom = require("./dom");

const APP = path.join(__dirname, "..", "..", "web", "app.js");

function loadApp() {
  const src = fs.readFileSync(process.env.GI_APP_JS || APP, "utf8");   // GI_APP_JS: test another copy (e.g. before a fix)
  const body = src.replace(/\nboot\(\);\s*$/, "\n");
  if (body === src) throw new Error("load_app.js: web/app.js no longer ends with boot();");
  const document = dom.makeDocument();
  const storage = new Map();
  const requests = [];
  const routes = [];
  const ctx = {
    console, clearTimeout, clearInterval,
    // the page's timers never keep node running after the tests (polls, retries)
    setTimeout: (...a) => { const t = setTimeout(...a); if (t.unref) t.unref(); return t; },
    setInterval: (...a) => { const t = setInterval(...a); if (t.unref) t.unref(); return t; }, structuredClone, URLSearchParams, URL,
    AbortController, Promise, JSON, Math, Date, Intl, Number, String, Array, Object, Error, Map, Set, RegExp,
    document, Node: dom.Node, Element: dom.Element, Text: dom.Text, Event: dom.Event, HTMLElement: dom.Element,
    CSS: { escape: (s) => String(s).replace(/["\\]/g, "\\$&") },
    localStorage: { getItem: (k) => (storage.has(k) ? storage.get(k) : null), setItem: (k, v) => storage.set(k, String(v)),
      removeItem: (k) => storage.delete(k) },
    location: { hash: "#/overview", reload() { ctx.reloaded = (ctx.reloaded || 0) + 1; } },
    history: { replaceState() {} },
    navigator: { clipboard: { writeText: async () => {} } },
    scrollTo() {}, scrollY: 0, confirm: () => true,
    requests,
  };
  ctx.window = ctx;
  ctx.addEventListener = () => {};
  ctx.removeEventListener = () => {};
  ctx.on = (method, pattern, handler) => routes.unshift({ method, pattern, handler });
  ctx.fetch = async (url, opts = {}) => {
    const method = opts.method || "GET";
    const req = { method, url: String(url), body: opts.body ? JSON.parse(opts.body) : undefined };
    requests.push(req);
    const r = routes.find((x) => x.method === method && (x.pattern instanceof RegExp ? x.pattern.test(req.url) : req.url.split("?")[0] === x.pattern));
    let out = r ? await r.handler(req) : (req.url.startsWith("/api/csrf") ? { status: 200, json: { token: "t" } } : { status: 404, json: { error: "no stub for " + method + " " + url } });
    if (out && out.throws) throw new Error(out.throws);
    out = { status: 200, ...out };
    return { ok: out.status < 400, status: out.status, json: async () => out.json, headers: { get: (h) => (out.headers || {})[h] || null } };
  };
  vm.createContext(ctx);
  vm.runInContext(body, ctx, { filename: "web/app.js" });
  ctx.run = (code) => vm.runInContext(code, ctx);
  ctx.flush = (ms = 20) => new Promise((res) => setTimeout(res, ms));
  ctx.text = (el) => (el ? el.textContent : "");
  return ctx;
}

module.exports = { loadApp };
