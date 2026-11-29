"""Lua static wiring scan of addon/GoldIntel: TOC vs files, defined-but-never-referenced functions
(ns.*, locals, methods, globals), ns.* fields referenced but never assigned, events registered vs handled,
SavedVariables keys written vs read."""
import re, sys, json
from pathlib import Path
SRC = Path("/home/claude/bughunt/src")
AD = SRC / "addon/GoldIntel"
toc = [l.strip() for l in (AD/"GoldIntel.toc").read_text().splitlines() if l.strip() and not l.startswith("#")]
files = sorted(p.name for p in AD.glob("*.lua"))
print("TOC entries:", len(toc), "lua files:", len(files))
print("in dir not in TOC:", [f for f in files if f not in toc])
print("in TOC not in dir:", [f for f in toc if f not in files])
def strip(t):
    t = re.sub(r"--\[(=*)\[.*?\]\1\]", "", t, flags=re.S)
    t = re.sub(r"--[^\n]*", "", t)
    return t
srcs = {f: strip((AD/f).read_text()) for f in files}
raw = {f: (AD/f).read_text() for f in files}
tests = {p.name: strip(p.read_text()) for p in (SRC/"tools/addon_test").rglob("*.lua")}
xml = (AD/"Bindings.xml").read_text()
allsrc = "\n".join(srcs.values()) + xml
alltest = "\n".join(tests.values())
defs = []
for f, t in srcs.items():
    for i, line in enumerate(t.splitlines(), 1):
        for m in re.finditer(r"\bfunction\s+([A-Za-z_][\w.:]*)\s*\(", line):
            defs.append((f, i, m.group(1), "fn"))
        for m in re.finditer(r"\b((?:ns|[A-Z]\w*)\.[\w.]+)\s*=\s*function\b", line):
            defs.append((f, i, m.group(1), "assign"))
        for m in re.finditer(r"\blocal\s+function\s+(\w+)", line):
            defs.append((f, i, m.group(1), "local"))
res = []
for f, i, name, kind in defs:
    leaf = re.split(r"[.:]", name)[-1]
    if kind == "local":
        n = len(re.findall(r"\b" + re.escape(leaf) + r"\b", srcs[f]))
        if n <= 1: res.append((f, i, "local " + name, "UNREFERENCED"))
        continue
    # count references to the leaf name anywhere (field access, method call, string for _G lookups)
    n = len(re.findall(r"[.:]\s*" + re.escape(leaf) + r"\b|\b" + re.escape(leaf) + r"\b", allsrc))
    nt = len(re.findall(r"\b" + re.escape(leaf) + r"\b", alltest))
    if n <= 1:
        res.append((f, i, name, "test-only" if nt else "UNREFERENCED"))
for r in res: print("%-16s %5d %-50s %s" % r)
print("candidates", len(res))
# ns.X referenced but never assigned anywhere
assigned = set(re.findall(r"\bns\.(\w+)\s*=", allsrc)) | set(re.findall(r"\bfunction\s+ns\.(\w+)", allsrc)) \
    | set(re.findall(r"\bfunction\s+ns\.(\w+)[.:]", allsrc))
used = {}
for f, t in srcs.items():
    for i, line in enumerate(t.splitlines(), 1):
        for m in re.finditer(r"\bns\.(\w+)", line):
            used.setdefault(m.group(1), []).append(f"{f}:{i}")
missing = {k: v for k, v in used.items() if k not in assigned}
print("ns.* USED BUT NEVER ASSIGNED:")
for k, v in sorted(missing.items()): print("  ", k, v[:6])
json.dump({"toc": toc, "files": files, "dead": res, "missing_ns": missing}, open("/home/claude/bughunt/work/inventory/luadead.json", "w"), indent=1)
