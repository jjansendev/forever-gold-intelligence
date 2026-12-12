// 0.26.0: the Desk answers while the app catches up on new data: "building" (no finished Desk yet) or the last
// finished Desk marked as of its build. Both say so in words and refresh by themselves.
// Usage: node tools/web_test/test_desk_budget.js
"use strict";
const assert = require("assert");
const { loadApp } = require("./load_app");

const tests = [];
const test = (name, fn) => tests.push([name, fn]);

test("building: a status note in words and a loading state, no error", () => {
  const c = loadApp();
  const v = c.run(`(() => { const n = deskBuilding({ status: "building", retry_s: 15, note: "the app is busy" });
    return { b: n.hasAttribute ? n.hasAttribute("data-desk-building") : !!n.attrs, text: n.textContent }; })()`);
  assert.ok(/Building the Desk/.test(v.text) && /refreshes by itself/.test(v.text), v.text);
});

test("stale: says as of when, and that figures are as of then", () => {
  const c = loadApp();
  const v = c.run(`(() => { const n = deskStaleNote({ built_at: Date.now() - 3 * 3600e3, age_s: 10800, rebuilding: true,
    note: "a new one is on its way" }); return n.textContent; })()`);
  assert.ok(v.includes("As of 3.0 h ago") && v.includes("as of then"), v);
});

let failed = 0;
for (const [name, fn] of tests) {
  try { fn(); console.log("ok  ", name); } catch (e) { failed++; console.log("FAIL", name, "\n   ", e.message); }
}
console.log(`${tests.length - failed}/${tests.length} passed`);
process.exit(failed ? 1 : 0);
