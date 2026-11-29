import json,re
rows=json.load(open("rows.json"))
by={r['cid']:r for r in rows}
alias={}
for r in rows:
    for a in r['al'].split(", "):
        if a!="—": alias[a]=r
a=open("/home/claude/bughunt/reports/02a_ADDON_CORE.md").read()
b=open("/home/claude/bughunt/reports/02b_ADDON_UI.md").read()
def demote(t):  # shift headings down two levels so the appendix nests
    return re.sub(r"^(#{1,4}) ", lambda m: "#"*(len(m.group(1))+2)+" ", t, flags=re.M)
def esc(s): return s.replace("|","\\|")
add_ids=[f"ADD-{i:03d}" for i in range(1,23)]+[f"ADD-{i}" for i in range(501,526)]+["ADD-901","ADD-902","ADD-903"]
o=[];w=o.append
w("# 02 — Addon bug register (WoW: Forever 1.60.1, Interface 16001)\n")
w("Consolidated by the consolidate agent from **02a_ADDON_CORE.md** (agent addoncore: non-UI Lua, data and AH request paths) and **02b_ADDON_UI.md** (agent addonui: frames, tabs, interactions), plus the addon wiring findings ADD-901..903 from **01_REPOSITORY_INVENTORY.md** §12. Snapshot `src/` @ f739b56 (read-only). IDs are kept as the agents assigned them; the GB id is the master register id (10_MASTER_BUG_REGISTER.md). Both source reports are reproduced in full as Appendix A and Appendix B, so no content (API compatibility tables, event table, per-frame checklist, screenshot review, SavedVariables lifecycle, inspection registers, in-client checks) is lost.\n")
w("Status on main = checked against `/home/claude/forever-gold-intelligence` @ 1ee9d57 by reading the code (see 10 §5-6). The user's **installed** addon (0.12.0) predates the snapshot for Data.lua, Shell.lua and Tabs.lua (`evidence/inst.sha`); 02a and 02b found that every finding below applies to the installed build as well.\n")
w("## 1. Baseline (both agents)\n")
w("- `python3 tools/luarun.py`: 232 passed, 0 failed (Lua 5.4 with the 5.1 emulation layer); `tools/lua_lint.py`: 0 problems (02a, 02b).")
w("- Real `evidence/GoldIntelData.lua` parses through the real Data.lua: 6,439 Alliance + 4,644 Neutral items, recipes, drops, cost bases, both format-2 acks; tooltips render for every item (02a t01).")
w("- Reproduction harnesses: `work/addoncore/run.py` + `harness.lua` (t01..t09), `work/addonui/run.py` + `harness.lua` (r01..r13; fires OnShow like the client).\n")
w("## 2. Unified addon register\n")
w("| ID | GB | Title | Sev | Classification | Location | From | Status on main |")
w("|---|---|---|---|---|---|---|---|")
cnt={}
for i in add_ids:
    if i in by:
        r=by[i]; w(f"| {i} | {r['gb']} | {esc(r['title'])} | {r['sev']} | {esc(r['cls'])} | {esc(r['loc'])} | {r['rep']} | {esc(r['st'])} |")
        cnt[r['sev']]=cnt.get(r['sev'],0)+1
    elif i in alias:
        r=alias[i]; w(f"| {i} | {r['gb']} | **duplicate of {r['cid']}** — see that row | — | — | — | — | — |")
w("")
w("Duplicates inside the addon register: **ADD-506 = ADD-010** (same `Extras.lua:202` global `prep`; canonical ADD-010). Cross-report duplicates: **ADD-001 = INT-009**, **ADD-002 = INT-004**, **ADD-011 = INT-006** (canonical INT-006, Medium).\n")
n=sum(cnt.values())
w(f"Counts (canonical addon ids, ADD-506 and ADD-011 counted under their canonical rows): {n} — " + ", ".join(f"{k} {cnt.get(k,0)}" for k in ['Critical','High','Medium','Low','Info'])+".\n")
w("## 3. Addon-side defects reported by other agents\n")
w("These live (fully or partly) in addon Lua but were reported by integration, edge or engine; listed so the addon owner sees them.\n")
w("| ID | GB | Title | Sev | Addon location | From |"); w("|---|---|---|---|---|---|")
for i in ["INT-006","INT-003","INT-002","INT-008","INT-007","INT-013","INT-015","INT-019","INT-020","EDGE-009","EDGE-012","EDGE-015","EDGE-016","ENG-007"]:
    r=by[i]; locs="; ".join(x for x in r['loc'].split("; ") if "addon/" in x or x.split(":")[0].endswith(".lua")) or r['loc']
    w(f"| {i} | {r['gb']} | {esc(r['title'])} | {r['sev']} | {esc(locs)} | {r['rep']} |")
w("\n## 4. KNOWN-IN-FLIGHT (reference only) and status now\n")
w("- Tabs.lua `place()` column overlap/clipping; resizable/scalable windows → **FIXED SINCE SNAPSHOT (865b9c7)** on main (Tabs.lua geometry rewrite, new Windows.lua). Not verified in the client.")
w("- My auctions doubled rows; app owned-auction unit price ÷ quantity twice → **FIXED SINCE SNAPSHOT (b5c2345)** on main (TabAuctions `TA.isMine` by GUID/bare name and `matchLive`; app `market/owned.py`). The name mismatch behind it (INT-008) remains for Crafting and the mail plan.\n")
w("## 5. Where the required tables are\n")
w("| Content | Location in this file |"); w("|---|---|")
w("| API compatibility table, non-UI APIs (evidence key D/F/S/A5/M) | Appendix A, \"API compatibility table (Interface 16001)\" |")
w("| API compatibility table, UI files | Appendix B, \"WoW API compatibility (UI files)\" |")
w("| Event table | Appendix A, \"Event table\" |")
w("| Press gate analysis (one AH request per press) | Appendix A, \"Press.lua: does every AH request come from exactly one press?\" |")
w("| SavedVariables lifecycle, growth, serialisation; TOC and data-file consumption | Appendix A |")
w("| Prior GI issues verified on the snapshot | Appendix A, \"Prior issues verified on the snapshot\" |")
w("| Screenshot review | Appendix B, \"Screenshot review\" |")
w("| Per-frame / per-tab interaction checklist | Appendix B |")
w("| Per-file inspection registers | §6 (merged) and both appendices (originals) |")
w("| Proposed in-client checks | §7 (merged) and both appendices |\n")
w("## 6. Merged per-file inspection register (addon)\n")
reg=[
("GoldIntel.toc","inspected (02a: boot under mock; 02b)","—; `## Author: (you)` placeholder (Info, 02b)"),
("Bindings.xml","inspected (02a, 02b)","ADD-509 (behaviour)"),
("Core.lua","inspected (02a t01,t05); 02b context 80-312","ADD-020; stale header (02a)"),
("Press.lua","inspected, every request site traced (02a; test_press, t07)","ADD-013, ADD-014"),
("Diagnostics.lua","inspected (02a t01)","—"),
("GoldIntelData.lua","inspected: stub + real evidence file (02a t01)","ADD-001 (ack shape)"),
("Data.lua","inspected (02a t01,t02,t07)","ADD-012, ADD-017, ADD-902, ADD-903"),
("Bounds.lua","inspected (02a t02)","ADD-001, ADD-017, ADD-018 (policy)"),
("Collectors.lua","inspected (02a t05)","ADD-005, ADD-021, ADD-022"),
("Scanner.lua","inspected (02a t07 b)","ADD-008"),
("AHButton.lua","inspected (02a)","GI-031 KNOWN (fixed on main, b5c2345)"),
("Selling.lua","inspected (02a t06, t07 c); 02b context 586-608, 830-850","ADD-007, ADD-011(=INT-006), ADD-013, ADD-014; ADD-509 path"),
("Sniper.lua","inspected (02a t07 a)","ADD-009, ADD-016, ADD-017, ADD-019"),
("Mail.lua","inspected (02a t03)","ADD-002, ADD-015"),
("Deposits.lua","inspected (02a t09)","ADD-004, ADD-007, ADD-017"),
("Farming.lua","inspected (02a)","ADD-903 (dead fn, 01)"),
("World.lua","inspected (02a)","ADD-018"),
("Gear.lua","inspected (02a)","—"),
("Professions.lua","inspected, data path (02a); panel frames not separately listed by 02b","(ADD-005 upstream)"),
("Helpers.lua","inspected (02a)","—"),
("Tooltip.lua","inspected: data path (02a t01) + hook/rendering (02b r07)","ADD-009 (consumer), ADD-507"),
("AHPanel.lua","inspected: request/data paths (02a t06,t08) + UI side (02b r11)","ADD-003, ADD-006, ADD-511, ADD-901, ADD-903"),
("Extras.lua","inspected: mail data paths (02a t04,t05) + frames (02b r06)","ADD-010 (=ADD-506), ADD-523"),
("Options.lua","inspected (02b); slash subcommands (02a)","ADD-518"),
("Shell.lua","inspected, all lines (02b r01,r02,r04,r05,r07,r09,r10,r11)","ADD-501, 502, 504, 505, 507, 509, 510, 511, 513, 515, 903"),
("Style.lua","inspected (02b)","ADD-507, ADD-517"),
("UI.lua","inspected (02b r12)","ADD-512, ADD-515"),
("Tabs.lua","inspected (02b r03, r08)","ADD-503, 507, 508, 521"),
("TabDeals.lua","inspected (02b)","ADD-516 (refusal status)"),
("TabCraft.lua","inspected (02b r13)","ADD-516, ADD-525"),
("TabAuctions.lua","inspected (02b)","ADD-503, 514, 515, 520, 522"),
("TabIntel.lua","inspected (02b r08)","ADD-508, ADD-516"),
("RouteMap.lua","inspected (02b)","ADD-519"),
("README.md (addon)","not listed in 02a or 02b register","GAP (documentation only)"),
]
w("| File | Status / tests | Findings |"); w("|---|---|---|")
for f,s,fi in reg: w(f"| `addon/GoldIntel/{f}` | {esc(s)} | {esc(fi)} |")
w("\nOther agents also read addon files for their scope (04 integration contract readers, 05 engine maths duplicates, 08 timers, 09 edge sweeps); see AUDIT_PROGRESS.md for the combined per-file view.\n")
w("## 7. In-client checks proposed by the addon agents (merged)\n")
for c in ["C-24: commodity search row grouping (`numOwnerItems`) — ADD-003 (02a)",
"C-01 with an owned-list read just after a post — ADD-004 (02a)",
"Open a profession link from chat, then `/gi recipe <name>` — ADD-005 (02a)",
"Does AUCTION_HOUSE_CLOSED fire before PLAYER_LOGOUT on `/reload` at the AH? — ADD-006 (02a)",
"Is the global `GetItemInfoInstant` present? — ADD-012 (02a)",
"Does AUCTION_HOUSE_THROTTLED_MESSAGE_DROPPED exist? — ADD-013 (02a)",
"At the AH on My auctions & trackers, after visiting Sell, press the bound Next key: expected no post — ADD-509 (02b)",
"Does ERR_AUCTION_SOLD_S fire on Forever when an auction sells while online? — ADD-523 (02b)",
"Start a route, /reload: does the user waypoint persist without the tracker? — ADD-519 (02b)",
"Background 97% vs 50%: is the tracker readable through the window? — ADD-524 (02b)",
"Save-prompt button: one /reload per click with 'cast on key down' on and off (02b)"]: w(f"- {c}")
w("\n---\n\n# Appendix A — 02a_ADDON_CORE.md (verbatim, headings shifted)\n")
w(demote(a))
w("\n---\n\n# Appendix B — 02b_ADDON_UI.md (verbatim, headings shifted)\n")
w(demote(b))
open("/home/claude/bughunt/reports/02_ADDON_BUGS.md","w").write("\n".join(o)+"\n")
print(cnt, n)
