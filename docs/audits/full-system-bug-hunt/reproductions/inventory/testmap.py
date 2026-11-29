"""Test file -> goldintel modules it imports (directly, incl. __import__ strings) and API routes it hits;
Lua test file -> addon files it names / ns.* it calls."""
import ast, re, json
from pathlib import Path
SRC = Path("/home/claude/bughunt/src")
out = {}
for p in sorted((SRC/"core/tests").glob("*.py")):
    t = p.read_text(); mods = set()
    for n in ast.walk(ast.parse(t)):
        if isinstance(n, ast.ImportFrom) and n.module and n.module.startswith("goldintel"):
            mods.add(n.module.replace("goldintel.", ""))
            for a in n.names:
                if (SRC/"core"/(n.module.replace(".", "/") + "/" + a.name + ".py")).exists():
                    mods.add(n.module.replace("goldintel.", "") + "." + a.name)
        elif isinstance(n, ast.Import):
            for a in n.names:
                if a.name.startswith("goldintel"): mods.add(a.name.replace("goldintel.", ""))
    mods |= {m.replace("goldintel.", "") for m in re.findall(r'["\'](goldintel\.[\w.]+)["\']', t)}
    routes = sorted(set(re.findall(r'["\'](/api/[\w/\-{}]*)', t)))
    lua = "luarun" in t or "ingame_harness" in t
    out[p.name] = {"lines": t.count("\n"), "tests": len(re.findall(r"^def test_", t, re.M)), "mods": sorted(mods), "routes": routes, "lua": lua}
lua = {}
ad = {f.stem: f.read_text() for f in (SRC/"addon/GoldIntel").glob("*.lua")}
for p in sorted((SRC/"tools/addon_test").glob("test_*.lua")):
    t = p.read_text()
    n = len(re.findall(r"^function T\.(\w+)|^\s*(\w+)\s*=\s*function\s*\(ns", t, re.M))
    lua[p.name] = {"lines": t.count("\n"), "tests": n}
json.dump({"py": out, "lua": lua}, open("/home/claude/bughunt/work/inventory/testmap.json", "w"), indent=1)
tot = sum(v["tests"] for v in out.values()); print("py test functions (def test_):", tot, "files", len(out))
print("lua test funcs (approx):", sum(v["tests"] for v in lua.values()), "files", len(lua))
allmods = set()
for p in (SRC/"core/goldintel").rglob("*.py"):
    r = p.relative_to(SRC/"core/goldintel").with_suffix("")
    if r.name != "__init__": allmods.add(".".join(r.parts))
imported = set()
for v in out.values(): imported |= set(v["mods"])
print("modules never imported directly by any test:", sorted(allmods - imported))
