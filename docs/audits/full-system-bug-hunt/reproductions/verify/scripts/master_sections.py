P = "/home/claude/bughunt/reports/10_MASTER_BUG_REGISTER.md"
t = open(P).read()
assert "### 1.3" not in t
sec13 = """### 1.3 Integration of 13_GAP_SERVICES and 14_GAP_FILES, and verify-agent changes

Added by the **verify** agent (`15_COMPLETENESS_VERIFICATION.md`). Raw new items: 34 (SVC-001..012, GAP-001..015, TEST-Q-001..007) plus 1 found by verify while checking TEST-Q-001 against the real CI (VER-001). Result: **26 new canonical defects GB-167 … GB-192**, 6 merged into existing ids, 2 merged with each other, 1 kept as an observation (§4), and 1 existing duplicate merged (GB-130 → GB-045). Every merge was checked by reading the snapshot code.

| Item | Decision | Verification (snapshot code read) |
|---|---|---|
| SVC-006 | alias of GB-114 (APP-009) | `services.py:357,364,374` `q.isdigit()` then `int(q)`: an unvalidated input answered 500, the same class and fix (validate, answer 400) as GB-114 |
| SVC-010 | alias of GB-114 | `api/server.py:671` passes `strategy` unchecked → `services.py:757` `STRATEGIES[strategy]` KeyError → 500 |
| GAP-010 | alias of GB-098 (DB-015) | `api/server.py:1749-1751` `set_setting` (commits itself, `app_repo.py:46-49`) outside `_user_write`, like `test_notify` at 1318-1325 |
| TEST-Q-002 | alias of GB-057 | `test_strategy_v2.py:227` asserts `cost_floor(900,0.05,50)==1000`, the formula GB-057 reports; the fix must change the test |
| TEST-Q-003 | alias of GB-156 | `test_tabs.lua:142` expects Z→A on the first click; still present on main |
| TEST-Q-007 | alias of GB-125 | `test_ahpanel.lua:98`, `test_press.lua:162` assert `quickScanBlocked` is written; nothing reads it (`AHPanel.lua:380` only writer) |
| SVC-004 | merged into SVC-003 → GB-184 | same function and line (`services.py:99` key from raw `args`/`kwargs`); one fix (canonical bound key) covers both |
| SVC-011 | merged into SVC-002 → GB-170 | same rows (`services.py:592-603`): neither projects `seen_at + time_left`; one fix (compute `ends`/remaining) covers both |
| TEST-Q-006 | observation, no GB id (§4) | missing regression tests for GAP-001/002/003/004/005/007: not a defect of its own |
| GB-130 (ADD-508) | merged into GB-045 (ADD-503); GB-130 retired | both are `Tabs.lua:437-441` `tb:SetRows`: `if not same then self.offset = 0` for any new rows table; TabAuctions memo key changes every minute/AH result (127-131), TabIntel builds a new `lines` table each refresh (165-171). One fix in SetRows (keep offset unless the caller resets) fixes both |
| VER-001 | new → GB-173 | `tools/addon_test/tabharness.lua:41` `load(SCRIPT, "script")`; real Lua 5.1 `load` takes a function (`compat51.lua:23` says so). CI installs liblua5.1 and `luarun.py:29-36` prefers it, so 11 tab tests fail in every CI run (GitHub logs) |

Classification and count changes made by verify (evidence in 15 §2):

| GB | Change | Reason |
|---|---|---|
| GB-172 (TEST-Q-001) | HIGH CONFIDENCE → **CONFIRMED** | Real GitHub Actions logs: `assert 1 >= 30` in `test_migrations.py:63` in runs 46193603242 (at f739b56) and 46194998979; Windows nightly 46167638960 failed on the same test and its build job was skipped |
| GB-055 (ADD-019) | CONFIRMED → **HIGH CONFIDENCE** | the defect needs `BrowseResultInfo.totalQuantity` to span several prices; that payload is not proven for Forever by code, docs or evidence (RULES.md); new in-client check V-01 |
| GB-016 (EDGE-004) | count corrected 30/73 → **26/73** | verify re-ran `e03_sv_fuzz.py`: 26 whole-import aborts; the reporter's own `e03.out` also shows 26 FAIL lines (the 4 extra are scan-level failures, which are isolated) |
| GB-045 | absorbs GB-130 | see above |

No other classification changed: every re-run reproduction matched (15 §2).

"""
t = t.replace("## 2. Master table", sec13 + "## 2. Master table", 1)
t = t.replace("- **Canonical defects: 166** → GB-001 … GB-166,",
              "- **Update (verify): canonical defects now 191** (GB-001 … GB-192, GB-130 retired) after integrating 13/14 (§1.3).\n- **Canonical defects (consolidate): 166** → GB-001 … GB-166,", 1)
notes = """- **GB-130 (ADD-508):** retired, merged into GB-045 by verify (§1.3).
- **GB-167 … GB-192:** added by verify from 13/14 (§1.3); ordered among themselves by priority, not interleaved with GB-001 … GB-166. Their priority relative to the older rows is in the top 20 of 15 / 00.
- **GB-172 / GB-173:** together they make the CI 'Tests' job fail on every push and block the Windows release gate; fixing only one leaves CI red.
"""
t = t.replace("\n## 3. Totals", "\n" + notes + "\n## 3. Totals", 1) if "### 2.1 Notes" in t else t
t = t.replace("| 03 I-5 | 03 | KNOWN-IN-FLIGHT My Auctions doubled rows / unit price | see KNOWN-IN-FLIGHT |",
              "| 03 I-5 | 03 | KNOWN-IN-FLIGHT My Auctions doubled rows / unit price | see KNOWN-IN-FLIGHT |\n| TEST-Q-006 | 14 | No regression tests for GAP-001/002/003/004/005/007 (test gaps, not defects) | GB-167, GB-168, GB-169, GB-183, GB-177, GB-182 |", 1)
open(P, "w").write(t)
print("ok")
