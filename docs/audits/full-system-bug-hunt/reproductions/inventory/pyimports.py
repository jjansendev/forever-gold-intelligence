"""Module import graph of core/goldintel: modules never imported by production code (orphans), imported only
by tests, and the entry points (cli, api.server main, windows launcher, data-repo)."""
import ast, re, json
from pathlib import Path
SRC = Path("/home/claude/bughunt/src"); PKG = SRC/"core/goldintel"
mods = {}
for p in PKG.rglob("*.py"):
    rel = p.relative_to(SRC/"core").with_suffix("")
    name = ".".join(rel.parts)
    if name.endswith(".__init__"): name = name[:-9]
    mods[name] = p
def imports(p, modname):
    t = p.read_text(); out = set()
    tree = ast.parse(t)
    pkg = modname if p.name == "__init__.py" else modname.rsplit(".", 1)[0]
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names: out.add(a.name)
        elif isinstance(n, ast.ImportFrom):
            base = n.module or ""
            if n.level:
                parts = pkg.split(".")
                parts = parts[:len(parts) - (n.level - 1)]
                base = ".".join(parts + ([base] if base else []))
            out.add(base)
            for a in n.names: out.add(base + "." + a.name)
    # __import__("goldintel.x", ...) and importlib strings
    for m in re.finditer(r'["\'](goldintel(?:\.\w+)+)["\']', t): out.add(m.group(1))
    return out
prod_users = {m: set() for m in mods}; test_users = {m: set() for m in mods}
for m, p in mods.items():
    for i in imports(p, m):
        if i in mods and i != m: prod_users[i].add(m)
extra = list((SRC/"windows").glob("*.py")) + list((SRC/"tools").glob("*.py")) + list((SRC/"data-repo").glob("*.py"))
for p in extra:
    for i in imports(p, "x.x"):
        if i in mods: prod_users[i].add(str(p.relative_to(SRC)))
for p in (SRC/"core/tests").rglob("*.py"):
    for i in imports(p, "tests.x"):
        if i in mods: test_users[i].add(p.name)
for m in sorted(mods):
    if m.endswith("__init__") or not m.count("."): continue
    if not prod_users[m]:
        print(("TEST-ONLY " if test_users[m] else "ORPHAN    ") + m, sorted(test_users[m])[:4])
json.dump({m: sorted(v) for m, v in prod_users.items()}, open("/home/claude/bughunt/work/inventory/pyimports.json", "w"), indent=1)
