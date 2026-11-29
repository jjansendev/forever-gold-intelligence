import sys, os, re, collections
sys.path.insert(0, os.path.dirname(__file__))
from progress_common import split, key
def cat(p):
    b = os.path.basename(p); ext = b.rsplit(".", 1)[-1] if "." in b else ""
    if p.startswith(("core/tests/", "tools/addon_test/")): return "tests"
    if ext in ("png", "ico", "gz") or p.startswith("core/goldintel/data/") or p.endswith("library.json"): return "assets"
    if p.startswith(".github/") or p.startswith("data-repo/.github/") or b in ("Dockerfile", "installer.iss", "release_decide.sh", "start-mac.command") \
       or b.startswith("requirements") or (p.startswith("macos/") and ext in ("command", "sh")) or b.endswith(".spec"): return "build"
    if ext == "md" or p.startswith("docs/"): return "docs"
    if b in (".gitignore", ".dockerignore", ".env.example", "ruff.toml", "render.yaml", "pyproject.toml", "mypy-baseline.txt") or ext in ("toc", "cfg", "ini", "toml", "yaml", "yml", "txt", "plist"): return "config"
    return "source"
agg = collections.OrderedDict()
for ln in open("/home/claude/bughunt/reports/AUDIT_PROGRESS.md"):
    s = split(ln.rstrip("\n"))
    if not s: continue
    d, f, r = s; comp, owner, st, tests, finds, rem = r
    p = f if d == "/" else f"{d}/{f}"
    k = (d, comp, cat(p))
    a = agg.setdefault(k, collections.Counter())
    a["files"] += 1; a[key(p, st, rem)] += 1
    t = tests.replace("wiring scan (inventory)", "").strip(" ;—")
    if t: a["tested"] += 1
    if finds.strip() not in ("—", ""): a["withfind"] += 1
cols = ["inspected", "tests: run + assertions reviewed", "partially", "executed", "excluded", "gap"]
print("| Directory | Subsystem | Category | Files | Inspected fully | Tests run + assertions reviewed | Partially | Executed only | Excluded | Never | Files with tests/repros run | Files with findings |")
print("|---|---|---|---|---|---|---|---|---|---|---|---|")
tot = collections.Counter()
for (d, comp, c), a in sorted(agg.items()):
    print(f"| `{d}` | {comp} | {c} | {a['files']} | " + " | ".join(str(a.get(x, 0)) for x in cols) + f" | {a['tested']} | {a['withfind']} |")
    tot.update(a)
print(f"| **all** | | | **{tot['files']}** | " + " | ".join(f"**{tot.get(x,0)}**" for x in cols) + f" | **{tot['tested']}** | **{tot['withfind']}** |")
bycat = collections.Counter()
for (d, comp, c), a in agg.items():
    bycat[(c, "files")] += a["files"]
    for x in cols: bycat[(c, x)] += a.get(x, 0)
print("\n| Category | Files | " + " | ".join(cols) + " |\n|---|---|" + "---|" * len(cols))
for c in ("source", "tests", "config", "build", "docs", "assets"):
    print(f"| {c} | {bycat[(c,'files')]} | " + " | ".join(str(bycat[(c, x)]) for x in cols) + " |")
