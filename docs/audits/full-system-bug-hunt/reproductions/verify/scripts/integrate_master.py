import re, sys, shutil, collections
sys.path.insert(0, "/home/claude/bughunt/work/verify/scripts")
from newrows import NEW, ALIASES
P = "/home/claude/bughunt/reports/10_MASTER_BUG_REGISTER.md"
shutil.copy(P, "/home/claude/bughunt/work/verify/10_MASTER.before.md")
txt = open(P).read()
assert "GB-167" not in txt, "already integrated"
lines = txt.split("\n")
SPLIT = re.compile(r"(?<!\\)\|")
def cells(ln): return [x.strip() for x in SPLIT.split(ln.strip().strip("|"))]
def join(c): return "| " + " | ".join(c) + " |"
out = []
for ln in lines:
    if ln.startswith("| GB-"):
        c = cells(ln)
        if len(c) == 13:
            gb = c[0]
            if gb in ALIASES:
                al, loc = ALIASES[gb]
                c[2] = ", ".join(([] if c[2] in ("—", "") else [c[2]]) + al)
                c[7] = c[7] + loc
                if gb == "GB-045":
                    c[3] = c[3] + "; Item intel detail panel likewise scrolls back to its first line on every refresh (ADD-508): same Tabs.lua SetRows offset reset"
            if gb == "GB-016":
                c[6] = c[6].replace("30/73 abort", "26/73 abort (verify re-run; 09 wrote 30, its own e03.out shows 26)")
            if gb == "GB-055":
                c[6] = "HIGH CONFIDENCE (code; verify: BrowseResultInfo.totalQuantity semantics on Forever UNVERIFIED, in-client check V-01) [was CONFIRMED (code analysis)]"
            if gb == "GB-130":
                c = [gb, c[1], "—", "MERGED into GB-045 (verify, §1.3): " + c[3], c[4], "—", "— (merged)", c[7], c[8], "GB-045", c[10], c[11], c[12]]
            ln = join(c)
            out.append(ln)
            if gb == "GB-166":
                for r in NEW: out.append(join(list(r)))
            continue
    out.append(ln)
txt = "\n".join(out)
# recompute totals from the table
rows = [cells(l) for l in txt.split("\n") if l.startswith("| GB-") and len(cells(l)) == 13]
live = [r for r in rows if r[5] != "—"]
sev = collections.Counter(r[5] for r in live)
def klass(s):
    for k in ("CONFIRMED", "HIGH CONFIDENCE", "POTENTIAL", "UNVERIFIED"):
        if s.upper().startswith(k): return k
    return "?" + s
cls = collections.Counter(klass(r[6]) for r in live)
area = collections.Counter(re.split(r"[ /(]", r[4])[0] for r in live)
tot = len(live)
sev_tbl = "| Severity | Count |\n|---|---|\n" + "\n".join(f"| {k} | {sev.get(k,0)} |" for k in ("Critical","High","Medium","Low","Info")) + f"\n| **Total** | **{tot}** |"
cls_tbl = "| Classification | Count |\n|---|---|\n" + "\n".join(f"| {k} | {cls.get(k,0)} |" for k in ("CONFIRMED","HIGH CONFIDENCE","POTENTIAL","UNVERIFIED"))
area_tbl = "| Area (first listed) | Count |\n|---|---|\n" + "\n".join(f"| {k} | {v} |" for k, v in sorted(area.items()))
m = re.search(r"## 3\. Totals \(canonical defects\)\n(.*?)\n## 4\.", txt, re.S)
old = m.group(1)
new3 = ("\n**Updated by the verify agent (15_COMPLETENESS_VERIFICATION.md) after integrating 13 and 14:** "
        f"{tot} canonical defects (GB-001 … GB-192; GB-130 retired, merged into GB-045). Counts below are recomputed "
        "from the table by `work/verify/scripts/integrate_master.py` with the same headline-class rule as before.\n\n"
        + sev_tbl + "\n\n" + cls_tbl + "\n\n" + area_tbl +
        "\n\nBefore verification (consolidate): 166 = 1 Critical / 6 High / 45 Medium / 88 Low / 26 Info; 134 CONFIRMED / 10 HIGH CONFIDENCE / 19 POTENTIAL / 3 UNVERIFIED.\n\n"
        "Classification counts use the reporter's headline class (verify changes in §1.3). Where a reporter wrote 'CONFIRMED mechanism / POTENTIAL trigger' (EDGE-004, DB-007) it is counted CONFIRMED; 'POTENTIAL (logic CONFIRMED in mock)' (ADD-003, ADD-006, ADD-007, ADD-004, GAP-002) is counted POTENTIAL.\n\n")
txt = txt.replace(old, new3)
open(P, "w").write(txt)
print(tot, dict(sev), dict(cls), dict(area))
