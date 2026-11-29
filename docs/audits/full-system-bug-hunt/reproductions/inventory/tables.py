"""schema.sql tables / indexes / views / triggers, and for each table the production files that read or
write it (FROM/JOIN/INTO/UPDATE/DELETE FROM + plain mention), flagging tables no code touches."""
import re, json
from pathlib import Path
SRC = Path("/home/claude/bughunt/src")
sql = (SRC/"core/goldintel/db/schema.sql").read_text()
objs = []
for m in re.finditer(r"CREATE\s+(TABLE|UNIQUE INDEX|INDEX|VIEW|TRIGGER|VIRTUAL TABLE)\s+IF NOT EXISTS\s+(\w+)(?:\s+ON\s+(\w+))?", sql):
    objs.append((m.group(1), m.group(2), m.group(3), sql[:m.start()].count("\n") + 1))
tables = [o for o in objs if o[0] == "TABLE"]
code = {}
for p in list((SRC/"core/goldintel").rglob("*.py")) + list((SRC/"tools").glob("*.py")) + list((SRC/"data-repo").glob("*.py")):
    code[str(p.relative_to(SRC))] = p.read_text()
tests = "\n".join(p.read_text() for p in (SRC/"core/tests").rglob("*.py"))
rows = []
for _, t, _, ln in tables:
    rx = re.compile(r"(?:FROM|JOIN|INTO|UPDATE|TABLE)\s+" + t + r"\b|['\"]" + t + r"['\"]", re.I)
    users = sorted(f for f, s in code.items() if rx.search(s))
    w = sorted(f for f, s in code.items() if re.search(r"(?:INSERT(?:\s+OR\s+\w+)?\s+INTO|UPDATE|REPLACE\s+INTO)\s+" + t + r"\b", s, re.I))
    r = sorted(f for f, s in code.items() if re.search(r"(?:FROM|JOIN)\s+" + t + r"\b", s, re.I))
    rows.append({"table": t, "line": ln, "users": users, "writers": w, "readers": r, "tests": bool(re.search(r"\b" + t + r"\b", tests))})
idx = [o for o in objs if o[0] != "TABLE"]
print("tables", len(tables), "indexes/other", len(idx))
for r in rows:
    flag = "" if r["writers"] and r["readers"] else ("  <-- NEVER WRITTEN" if not r["writers"] else "") + ("  <-- NEVER READ" if not r["readers"] else "")
    print(f'{r["table"]:28} L{r["line"]:<4} w={len(r["writers"])} r={len(r["readers"])}{flag}')
json.dump({"tables": rows, "indexes": idx}, open("/home/claude/bughunt/work/inventory/tables.json", "w"), indent=1)
