# Bug hunt rules (binding for every bug-hunt agent)

## Target
- A frozen snapshot of main at commit f739b56, in `/home/claude/bughunt/src`. Audit this copy only.
- Never edit anything under `src/`. Read-only means no edits to source, config, schema, dependencies or tests.
- You may write:
  - your report(s) in `/home/claude/bughunt/reports/`;
  - scratch files, logs and reproduction scripts in `/home/claude/bughunt/work/<your-name>/`. Reproduction scripts and tests live there, never in src.
- You may run existing tests, linters, type checkers, `tools/luarun.py`, the mock client, benchmarks and the app server.
  - Use a port in 8871..8879 (assigned below), never 8765.
  - Use only database COPIES in `/home/claude/bughunt/work/<your-name>/`. Never open `/tmp/dv2.db` or `/tmp/prof/audit-base.db` directly; copy them first.
  - Disk is limited: at most one DB copy at a time (they are about 1.5 GB), and delete it when done.
- Never run anything that touches the network beyond what the existing test suite does.

## Evidence available (`/home/claude/bughunt/evidence/`)
- `server.log` and `console.log`: the user's real app logs from their Mac, up to 2026-11-28 16:50 local.
- `GoldIntelData.lua`: the real data file the app last wrote for the game.
- `inst.sha`: sha1 of the files of the user's INSTALLED addon (0.12.0), checked against the snapshot. Data.lua, Shell.lua and Tabs.lua differ, because the installed build predates the last merges (followups/tab work). Everything else listed matches.
- `screenshot-myauctions.png`: the My auctions & trackers tab in the real client, today.

## Client (target platform)
- WoW: Forever 1.60.1, `## Interface: 16001`. This is a Classic-era client on a modern engine with the C_AuctionHouse commodity AH.
- The user's real SavedVariables (WTF) were NOT accessible (access denied). Do not claim facts about them.
- Prior research on the client API is in:
  - `src/docs/RELEASE_CHECKLIST.md` (C-01..C-22 in-client checks)
  - `src/docs/ADDON_SETUP.md`, `src/docs/ARCHITECTURE.md`
  - `/home/claude/audit2/addon.md`, `/home/claude/audit2/integration.md`
- Where API availability or payloads cannot be proven from the code, docs or evidence, classify the finding POTENTIAL or UNVERIFIED and add it as an in-client check. Never assume Retail or other Classic behaviour.

## Already known (do not re-report as new; reference them as KNOWN)
- **Prior audit:** `/home/claude/audit2/AUDIT_MASTER_REPORT.md` (GI-001..GI-115). Current status is in `/home/claude/audit2/ISSUE_STATUS.md`, but that file is partly stale: many entries are now done on main.
  - Before calling a GI issue open, verify it against the snapshot.
  - If a GI issue is still broken, report it as a REGRESSION or STILL-OPEN, citing the GI id.
- **In-flight fixes, being fixed right now on other branches:**
  - Tab table column overlap and clipping (Tabs.lua `place()`), and resizable/scalable windows.
  - My auctions doubled rows (the live/app merge fails) and the app's owned-auction unit price divided by quantity twice.

  Record these as `KNOWN-IN-FLIGHT` with a one-line reference only. Do report any NEW defect you find nearby.

## Finding format (every finding)
- **ID:** `<AREA>-NNN`. Areas: ADD (addon), APP (companion), INT (integration), ENG (engine), DB, SEC, PERF, EDGE.
- **Title.**
- **Severity:** Critical / High / Medium / Low / Info.
  - Critical: data loss or corruption, money-losing recommendation, crash of a core workflow, or a security hole with practical impact.
- **Classification:** CONFIRMED / HIGH CONFIDENCE / POTENTIAL / UNVERIFIED.
  - CONFIRMED needs a reproduction you ran, or conclusive code analysis. Say which.
- **Location:** exact file path(s) and line number(s) in the snapshot.
- **Reproduction steps:** for a reproduction you ran, include the script path under `work/` and its output.
- **Expected behaviour** and **actual behaviour**.
- **Evidence.**
- **Impact.**
- **Suggested fix:** one or two sentences only. Do NOT implement it.
- **Never fabricate a reproduction result.** If you didn't run it, say so.

## Completeness
- Keep a per-file inspection register in your report's appendix: file → status (inspected / partially / excluded + reason) → findings.
- Don't stop at a number of bugs; cover every file in your scope.

## Ports
| Agent | Port |
|---|---|
| inventory | 8871 |
| addoncore | 8872 |
| addonui | 8873 |
| companion | 8874 |
| integration | 8875 |
| engine | 8876 |
| dbperf | 8877 |
| security | 8878 |
| edge | 8879 |
