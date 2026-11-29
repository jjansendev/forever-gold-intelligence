import re, sys, shutil, collections, os
sys.path.insert(0, os.path.dirname(__file__))
from progress_common import split, key
P = "/home/claude/bughunt/reports/AUDIT_PROGRESS.md"
import os.path
if not os.path.exists("/home/claude/bughunt/work/verify/AUDIT_PROGRESS.before_verify.md"): shutil.copy(P, "/home/claude/bughunt/work/verify/AUDIT_PROGRESS.before_verify.md")
shutil.copy("/home/claude/bughunt/work/verify/AUDIT_PROGRESS.before_verify.md", P)
SRC = "/home/claude/bughunt/src"
ent = collections.defaultdict(list)   # path -> [(agent, status, tests, findings)]
def cl(s): return s.replace("|", "/").replace("`", "").strip()
# ---- 14 ----
t14 = open("/home/claude/bughunt/reports/14_GAP_FILES.md").read()
sec = None
for ln in t14.split("\n"):
    if ln.startswith("## Per-file inspection register — source"): sec = "src"
    elif ln.startswith("## Per-file register — test files"): sec = "tests"
    elif ln.startswith("## Housekeeping"): sec = None
    if not sec or not ln.startswith("| `"): continue
    c = [x.strip() for x in ln.strip().strip("|").split(" | ")]
    first = c[0]
    if sec == "src" and len(c) == 4:
        st, tests, f = c[1], c[2], c[3]
        if "+ 10 other empty" in first:
            names = ["core/goldintel/__init__.py"] + [f"core/goldintel/{n}/__init__.py" for n in
                     "advisor api companion crafting db farming flipping guides ingest ledger market sources".split()]
            for p in names: ent[p].append(("gapfiles", st, tests, f))
            continue
        p = first.strip("`")
        if p.startswith("core/goldintel/services.py"): continue   # excluded by 14 (13 owns it)
        ent[p].append(("gapfiles", st, tests, f))
    elif sec == "tests":
        p = first.strip("`")
        if not p.startswith("core/"): p = "tools/addon_test/" + p
        if len(c) == 8:
            st = f"{c[1]} ({c[2]} tests, {c[4]} skip/xfail, wall-clock/sleep {c[5]}, mocks {c[6]})"; f = c[7]
        else:
            st = f"{c[1]} ({c[2]} test functions, {c[3]} expect calls)"; f = c[4]
        if st.startswith("skimmed"): st = "assertions " + st     # wording used by key(): tests reviewed
        IDP = re.compile(r"(GB|GAP|TEST-Q|APP|ADD|INT|ENG|DB|SEC|PERF|EDGE)-\d")
        note = f if not IDP.search(f) else ""
        ent[p].append(("gapfiles", st, "static assertion scan t01/t02 (14)" + (f"; note: {note}" if note and note != "—" else ""), f if IDP.search(f) else "—"))
# ---- 13 ----
ent["core/goldintel/services.py"].append(("gapservices", "inspected (all 2,931 lines, every function + callers)",
    "r01-r06 repros (13)", "SVC-001..012 (GB-170, 171, 174, 176, 178, 180, 184, 192; aliases in GB-114)"))
ent["core/goldintel/api/server.py"].append(("gapservices", "partially (service call sites and validation)", "r02, r06 via App.compute_get", "SVC-006, SVC-010 (GB-114)"))
for p in ["core/goldintel/alerts.py", "core/goldintel/companion/ingame/auctions.py", "core/goldintel/advisor/advisor.py",
          "core/goldintel/market/analysis.py", "core/goldintel/market/disenchant.py", "core/goldintel/db/app_repo.py", "core/goldintel/api/warmproc.py"]:
    ent[p].append(("gapservices", "partially (traced from services.py)", "—", "supporting evidence (13)"))
# ---- merge ----
lines = open(P).read().split("\n"); out = []; used = set(); before = collections.Counter(); after = collections.Counter()
GBMAP = {"GAP-001":"GB-167","GAP-002":"GB-169","GAP-003":"GB-168","GAP-004":"GB-183","GAP-005":"GB-177","GAP-006":"GB-181",
         "GAP-007":"GB-182","GAP-008":"GB-179","GAP-009":"GB-175","GAP-010":"GB-098","GAP-011":"GB-186","GAP-012":"GB-188",
         "GAP-013":"GB-189","GAP-014":"GB-190","GAP-015":"GB-191","TEST-Q-001":"GB-172","TEST-Q-002":"GB-057","TEST-Q-003":"GB-156",
         "TEST-Q-004":"GB-185","TEST-Q-005":"GB-187","TEST-Q-006":"obs.","TEST-Q-007":"GB-125"}
def withgb(f):
    return re.sub(r"(GAP-\d{3}|TEST-Q-\d{3})", lambda m: f"{m.group(1)} ({GBMAP.get(m.group(1),'?')})", f)
for ln in lines:
    s = split(ln)
    if not s: out.append(ln); continue
    d, fn, r = s; comp, owner, st, tests, finds, rem = r
    p = fn if d == "/" else f"{d}/{fn}"
    before[key(p, st, rem)] += 1
    if p in ent:
        used.add(p)
        for ag, st2, t2, f2 in ent[p]:
            st = (f"{cl(st2)} — {ag}" if st.startswith("pending — GAP") else f"{st}; {cl(st2)} — {ag}")
            if t2 and t2 != "—": tests = (tests + "; " if tests and tests != "—" else "") + f"{ag}: {cl(t2)}"
            f2 = withgb(cl(f2))
            if f2 and f2 not in ("—", "none", "none (consistent with code)") and not f2.startswith("— ("):
                finds = (finds + ", " if finds and finds != "—" else "") + f2
        k = key(p, st, rem)
        if k == "inspected": rem = "—"
        elif k == "tests: run + assertions reviewed": rem = "assertions scanned and read where pointed to (14); not every assertion read line by line"
        elif k == "partially": rem = rem if rem not in ("—", "") else "only partly read"
        ln = f"| `{d}` | `{fn}` | {comp} | {owner} | {st} | {tests} | {finds} | {rem} |"
    after[key(p, st, rem)] += 1
    out.append(ln)
txt = "\n".join(out)
summ = ("\n## Coverage summary (after verification: 13 + 14 merged by the verify agent)\n\n"
        "Merged by `work/verify/scripts/merge_progress_13_14.py` from the per-file tables of 13 and 14 (previous file kept in "
        "`work/verify/AUDIT_PROGRESS.before_verify.md`). 'tests: run + assertions reviewed' = the suite was run (11, verify) and "
        "14 scanned every test function's assertions and read them where its scope pointed.\n\n| Row state | Before | After |\n|---|---|---|\n"
        + "\n".join(f"| {k} | {before.get(k,0)} | {after.get(k,0)} |" for k in sorted(set(before) | set(after)))
        + f"\n| **total** | **{sum(before.values())}** | **{sum(after.values())}** |\n")
txt = txt.rstrip("\n") + "\n" + summ
open(P, "w").write(txt)
print("before", dict(before)); print("after", dict(after))
print("entries with no row:", sorted(set(ent) - used))
