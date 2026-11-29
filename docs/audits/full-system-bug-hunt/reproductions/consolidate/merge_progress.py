import sys, os, re
sys.path.insert(0, '.')
from registers import E
SRC = "/home/claude/bughunt/src"
P = "/home/claude/bughunt/reports/AUDIT_PROGRESS.md"
lines = open("AUDIT_PROGRESS.before.md").read().split("\n")
by = {}
for p, ag, st, t, f in E: by.setdefault(p, []).append((ag, st, t, f))
used = set()
RANK = [("inspected", 4), ("executed", 3), ("partially", 2), ("timers", 2), ("grep-audited", 1), ("excluded", 0)]
def rank(st):
    for k, v in RANK:
        if st.startswith(k): return v
    return 0
def cell(s): return s.replace("|", "/")
out = []; stats = {}
for ln in lines:
    m = re.match(r"^\| `([^`]*)` \| `([^`]*)` \| ([^|]*) \| ([^|]*) \| ([^|]*) \| ([^|]*) \| ([^|]*) \| ([^|]*) \|$", ln)
    if not m:
        out.append(ln); continue
    d, fn, comp, owner, st0, t0, f0, r0 = [x.strip() for x in m.groups()]
    path = fn if d == "/" else f"{d}/{fn}"
    ents = by.get(path, [])
    if ents: used.add(path)
    is_test = path.startswith("core/tests/") or path.startswith("tools/addon_test/test_")
    st0_inspected = st0.startswith("inspected")
    if ents:
        best = max(rank(e[1]) for e in ents)
        groups = {}
        for ag, st, t, f in ents: groups.setdefault(st, []).append(ag)
        status = "; ".join(f"{st} — {', '.join(dict.fromkeys(ags))}" for st, ags in sorted(groups.items(), key=lambda x: -rank(x[0])))
        if st0_inspected: status = f"{st0} — inventory; " + status
        tests = [t0] if t0 and t0 != "—" else []
        for ag, st, t, f in ents:
            if t: tests.append(f"{ag}: {t}")
        if is_test and not any("pytest" in x or "luarun" in x for x in tests):
            tests.append("full suite run by inventory (11 §1)")
        finds = [] if f0 in ("—", "") else [f0]
        for ag, st, t, f in ents:
            if f and f not in ("—",) and f not in finds: finds.append(f)
        if best >= 4 or st0_inspected: rem = "—" if r0 in ("—", "full inspection by owner") else r0
        elif best == 3: rem = "test assertions not reviewed by any agent"
        elif best >= 2: rem = "only partly read: no agent read the whole file"
        elif best == 1: rem = "only grep-audited: business logic not reviewed"
        else: rem = "excluded only (reason in Status): no agent inspected it"
        key = "inspected" if (best >= 4 or st0_inspected) else ("executed" if best == 3 else ("partially" if best >= 1 else "excluded"))
    else:
        status, tests, finds = st0, ([t0] if t0 else []), ([] if f0 in ("—", "") else [f0])
        if st0_inspected:
            rem = r0; key = "inspected"
        elif is_test:
            status = "executed (suite) — test code not reviewed"
            tests = [x for x in tests] + ["pytest full suite 1063 passed / 1 failed (APP-908) / 2 skipped, or luarun 232 passed (11 §1)"]
            rem = "test assertions not reviewed by any agent"; key = "executed"
        else:
            sz = os.path.getsize(os.path.join(SRC, path)) if os.path.exists(os.path.join(SRC, path)) else None
            status = "pending — GAP"
            binary = path.rsplit(".", 1)[-1] in ("png", "ico", "gz")
            rem = "GAP: no agent inspected this file" + (" (empty file)" if sz == 0 else "") + (" (binary/data asset, no code)" if binary else "")
            key = "gap"
    stats[key] = stats.get(key, 0) + 1
    out.append(f"| `{d}` | `{fn}` | {comp} | {owner} | {cell(status)} | {cell('; '.join(tests) or '—')} | {cell(', '.join(finds) or '—')} | {cell(rem)} |")
txt = "\n".join(out)
txt = txt.replace("Inventory's own rows are filled in (wiring/coverage pass).",
  "**Update (consolidate agent, after all reports):** the Status / Tests performed / Findings / Remaining columns were filled from the per-file inspection registers of 02a, 02b, 03, 04, 05, 06, 07, 08 and 09 (merge script `work/consolidate/merge_progress.py` + `registers.py`; the original seed is kept in `work/consolidate/AUDIT_PROGRESS.before.md`). Status lists every agent that touched the file with its level (inspected / executed / partially / grep-audited / excluded). Rows that no agent inspected are marked **pending — GAP**; test files that were only run are marked **executed (suite) — test code not reviewed**. The §Coverage summary at the end counts them.\n\nInventory's own rows are filled in (wiring/coverage pass).")
txt = txt.rstrip("\n") + "\n\n## Coverage summary (after consolidation)\n\n| Row state | Files |\n|---|---|\n" + "\n".join(f"| {k} | {v} |" for k, v in sorted(stats.items())) + f"\n| **total** | **{sum(stats.values())}** |\n"
open(P, "w").write(txt + ("" if txt.endswith("\n") else "\n"))
print(stats)
print("register paths with no row:", sorted(set(by) - used))
