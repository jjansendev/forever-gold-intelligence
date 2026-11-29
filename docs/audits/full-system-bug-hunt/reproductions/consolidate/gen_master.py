import sys; sys.path.insert(0,'.')
from findings import F, OBS, OBS_UNNUMBERED, RAW_IDS
from collections import Counter
def cl(c):
    for k in ["CONFIRMED","HIGH CONFIDENCE","POTENTIAL","UNVERIFIED"]:
        if c.startswith(k): return k
def esc(s): return s.replace("|","\\|")
rows=[]
for n,f in enumerate(F,1):
    cid,al,title,area,sev,cls,loc,rep,xr,st,note,gi,ph=f
    rows.append(dict(gb=f"GB-{n:03d}",cid=cid,al=", ".join(al) or "—",title=title,area=area,sev=sev,cls=cls,loc=loc,rep=rep,xr=xr or "—",st=st,note=note,gi=gi or "—",ph=ph))
import json; json.dump(rows,open("rows.json","w"),indent=0)
out=[]
w=out.append
w("# 10 — Master bug register (all reports, deduplicated)\n")
w("Agent: consolidate. Snapshot audited: `/home/claude/bughunt/src` (main @ f739b56, read-only). Status on main checked against `/home/claude/forever-gold-intelligence` at `1ee9d57` (read-only: `git log`, `git diff f739b56 HEAD`, code read; no tests were run on main).")
w("Sources: 01, 02a, 02b, 03, 04, 05, 06, 07, 08, 09, 11 (and AUDIT_PROGRESS). Every row below comes from one of those reports; nothing was added that a reporter did not find. Generator: `work/consolidate/findings.py` + `gen_master.py`.\n")
nraw=sum(len(v) for v in RAW_IDS.values()); nal=sum(len(f[1]) for f in F)
w("## 1. Deduplication summary\n")
w(f"- **Raw numbered findings across all reports: {nraw}** ({', '.join(f'{k}: {len(v)}' for k,v in RAW_IDS.items())}). 03's unnumbered Info items I-2 and I-3 are counted and given ids APP-I2/APP-I3; I-1, I-4, I-5 are not defects of their own (merged / no defect / known-in-flight). 11 reuses APP-908 and adds no new ids.")
w(f"- **Merged as duplicates (aliases): {nal}.**")
w(f"- **Non-defect observations (measurements, 'no defect found'), kept without a GB id: {len(OBS)}** (§4).")
w(f"- **Canonical defects: {len(F)}** → GB-001 … GB-{len(F):03d}, sorted by priority (real-world impact on this user: money-losing actions and data loss first, then integrity/sync, numbers, security, performance, UX, tests/CI).\n")
w("### 1.1 Merges (each verified by reading the cited snapshot code)\n")
w("| Alias | Canonical | Verification | Severity decision |")
w("|---|---|---|---|")
merges=[
("ADD-506","ADD-010","Both cite `Extras.lua:202` `ns.on(\"MAIL_CLOSED\", function() prep = nil end)` running before `local pending, prep` at :308; read in snapshot.","Low (both Low)"),
("INT-009","ADD-001","Both cite `Bounds.lua:19-26` `ackTime()` with `type(ack) ~= \"number\"` against the format-2 `{t,skip}` ack; read in snapshot.","Medium (both Medium)"),
("INT-004","ADD-002","Both describe k counted within one pass (`Mail.lua:112-117`, `occurrences[base]`) plus `mailSeen`; read in snapshot. INT-005 (bucket drift) is a different mechanism and stays separate.","Medium (both Medium)"),
("ADD-011","INT-006","Both cite `Selling.lua:102-120` filtering on `r.t > since` (estimated arrival) instead of the read time `rt`; read in snapshot.","Medium (INT-006) over Low (ADD-011): lost deposits on the expiry rule"),
("APP-002","DB-001","Both cite `backup.py:232-248` hashing `repr(MIGRATIONS)` (function addresses); read in snapshot.","High (DB-001) over Medium (APP-002)"),
("APP-007","DB-002","Both cite `variants.py:123-148` backup before the stamp, started from `server.py:2375-2394`, with the same log lines.","Medium (both)"),
("INT-001","APP-003","Same save path: `app.js` posts the whole `this.items`; `server.py:1704-1711` `gone = set(prev) - items` → `cart.done` tombstones. APP-003 trigger = failed load (empty list), INT-001 trigger = stale list. One fix (send the keys the page saw / per-line edits) covers both.","High (both High)"),
("SEC-003","EDGE-004","SEC-003 (non-finite/huge numbers, unhashable keys, `_int` missing OverflowError at `importer.py:78-82`) is the numeric subset of EDGE-004's poison-record fuzz (30/73 shapes abort the import).","Medium (EDGE-004) over Low"),
("SEC-011","INT-014","Both cite `datafile.py:717-742` `to_lua` writing `repr(float)` (inf/nan) and `[{k}]` for bool keys (bool is an int); read in snapshot.","Low (both Low)"),
("SEC-015","APP-901","Both cite `.dockerignore:9` (`addon`) vs `Dockerfile:14` COPY of the TOC.","Medium: APP-901 said High, SEC-015 Info; no data loss and the user runs the Mac app, so High is not justified for this user"),
("PERF-007","DB-006","PERF-007 says itself it is the performance view of DB-006 (`writer.py:135-155`, `refresh_rollups` one turn).","Medium (both)"),
("INT-012","ENG-006","Both cite `calibration.py:43,332-337` hard-coded `DURATIONS_S`; read in snapshot.","Low (both); classification HIGH CONFIDENCE (INT-012) for the code defect, effect POTENTIAL (ENG-006) until C-01"),
("APP-008","SEC-004","Both cite `/healthz` answered before the `try` at `server.py:1995-1996` (read in snapshot); SEC-004 adds the missing `handle_error` override and old log content.","Low (both)"),
("DB-901","DB-016","Overlap on `ingest_batch` / `ingest_rejection` never deleted; DB-901 adds orphan and write-only tables. One growth/orphan item.","Low (DB-901 Low part) over Info (DB-016)"),
]
for a,c,v,s in merges: w(f"| {a} | {c} | {esc(v)} | {esc(s)} |")
w("\n### 1.2 Related but kept separate (different code, different fix)\n")
rel=[
("ADD-002 / INT-005","k-per-pass loss vs 10-minute bucket drift (double count): opposite effects, different trigger. Same area of `Mail.lua`; a stable mail identity would fix both."),
("APP-003 / APP-014 / INT-002 / INT-003 / EDGE-009","five different cart paths (whole-list save; re-check overwrite; importer skips known keys; bought counters pruned; cart-full refusal)."),
("APP-011 / APP-013","`state.status = null` after import vs `houseOf()`'s silent 'horde' default: two lines of code, both needed."),
("SEC-008 / EDGE-013","notification exit code ignored for mac (plus escape-then-truncate bug) and windows: separate code blocks in `alerts.py`."),
("ENG-007 / INT-013","refunded deposit grossed into the cost floor vs ceil rounding of `cb`: both in `posting.py`, different lines and effects."),
("ADD-004 / ENG-006","addon measures the wrong auction's duration vs app ignores learned durations in calibration."),
("ADD-009 / ENG-016","own listing taken as the market price: addon sniper vs app My auctions."),
("DB-002 / EDGE-003","DB-002's note that rotation deletes before writing is EDGE-003 (canonical there); DB-002's own defect is the repeated re-key backup."),
("PERF-001 / DB-016","inventory_snapshot growth is listed in DB-016; PERF-001 owns the quadratic queries it feeds."),
("EDGE-005 / EDGE-006 / APP-018 / APP-019","four different start-path defects of the 'two processes, one DB' chain (09 C5)."),
("INT-008 / KNOWN-IN-FLIGHT doubled rows","INT-008 is the root cause of the doubled rows; its My-auctions part is fixed on main, the crafting and mail-plan parts are not."),
]
w("| IDs | Why separate |"); w("|---|---|")
for a,b in rel: w(f"| {a} | {esc(b)} |")
w("\n## 2. Master table\n")
w("Severity = highest justified among aliases (note in §1.1). Classification = the reporter's, with the evidence type. Status on main: OPEN unless stated; 'FIXED/PARTLY FIXED SINCE SNAPSHOT' only where verified by reading the main code (`git diff f739b56 HEAD`). Phase = roadmap phase in 12.\n")
w("| GB | Canonical | Aliases | Title | Area | Sev | Classification | Location (snapshot) | Reporter | Cross-refs | Prior audit | Status on main | Ph |")
w("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
for r in rows:
    w(f"| {r['gb']} | {r['cid']} | {r['al']} | {esc(r['title'])} | {r['area']} | {r['sev']} | {esc(r['cls'])} | {esc(r['loc'])} | {r['rep']} | {esc(r['xr'])} | {esc(r['gi'])} | {esc(r['st'])} | {r['ph']} |")
w("\n### 2.1 Notes on individual rows\n")
for r in rows:
    if r['note']: w(f"- **{r['gb']} ({r['cid']}):** {r['note']}")
w("\n## 3. Totals (canonical defects)\n")
sev=Counter(r['sev'] for r in rows); clsc=Counter(cl(r['cls']) for r in rows)
w("| Severity | Count |"); w("|---|---|")
for k in ["Critical","High","Medium","Low","Info"]: w(f"| {k} | {sev[k]} |")
w(f"| **Total** | **{len(rows)}** |\n")
w("| Classification | Count |"); w("|---|---|")
for k in ["CONFIRMED","HIGH CONFIDENCE","POTENTIAL","UNVERIFIED"]: w(f"| {k} | {clsc[k]} |")
w("\nClassification counts use the reporter's headline class. Where a reporter wrote 'CONFIRMED mechanism / POTENTIAL trigger' (EDGE-004, DB-007) it is counted CONFIRMED; 'POTENTIAL (logic CONFIRMED in mock)' (ADD-003, ADD-006, ADD-007, ADD-004) is counted POTENTIAL.\n")
ar=Counter(r['area'].split('/')[0].split(' ')[0] for r in rows)
w("| Area (first listed) | Count |"); w("|---|---|")
for k,v in sorted(ar.items()): w(f"| {k} | {v} |")
w("\n## 4. Observations without a GB id (not defects)\n")
w("| ID | Report | What | Related |"); w("|---|---|---|---|")
for o in OBS: w(f"| {o[0]} | {o[1]} | {esc(o[2])} | {o[3] or '—'} |")
for o in OBS_UNNUMBERED: w(f"| {o[0]} | 03 | {esc(o[1])} | {o[2] or '—'} |")
open("/home/claude/bughunt/reports/10_MASTER_BUG_REGISTER.md","w").write("\n".join(out)+"\n")
print(len(out))
tail=open("tail10.md").read()
gb={r['cid']:r['gb'] for r in rows}
import re
tail=re.sub(r"\| see §2 \| ([A-Z]+-\d+) \|", lambda m: f"| {gb[m.group(1)]} | {m.group(1)} |", tail)
open("/home/claude/bughunt/reports/10_MASTER_BUG_REGISTER.md","a").write(tail)
