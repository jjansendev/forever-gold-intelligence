import json, re
from pathlib import Path
SRC = Path("/home/claude/bughunt/src")
R = json.load(open("routes.json"))
tests = {p.name: p.read_text() for p in (SRC/"core/tests").glob("*.py")}
lit = {}
for n, t in tests.items():
    for m in re.finditer(r'["\'](/api/[^"\'?\s]*)', t):
        p = re.sub(r"\{[^}]*\}", "1", m.group(1)).rstrip("/")
        lit.setdefault(p, set()).add(n)
    for m in re.finditer(r'f["\'](/api/[^"\'?\s]*)', t):
        p = re.sub(r"\{[^}]*\}", "1", m.group(1)).rstrip("/"); lit.setdefault(p, set()).add(n)
rows = []
for m, pat, h in R["routes"]:
    rx = re.compile(pat)
    tf = sorted({f for p, fs in lit.items() if rx.match(p) or rx.match(p + "1") for f in fs})
    # also prefix-literal (e.g. "/api/items/" + key)
    if not tf:
        tf = sorted({f for p, fs in lit.items() if len(p) > 6 and pat.startswith("^" + p) for f in fs})
    ui = R["used"].get(f"{m} {pat}", [])
    rows.append((m, pat, h, ui, tf))
json.dump(rows, open("routes_full.json", "w"), indent=1)
print("routes without any test literal:", [(m, p) for m, p, h, ui, tf in rows if not tf])
print("routes only in test_routes_all:", len([1 for *_, tf in rows if tf == ["test_routes_all.py"]]))
