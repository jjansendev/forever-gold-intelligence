"""Vulture-like scan: every def/class in core/goldintel (+windows, data-repo, tools); count name references
(AST Name/Attribute + string mentions for getattr/route tables) in production code vs tests."""
import ast, re, sys, json
from pathlib import Path
SRC = Path("/home/claude/bughunt/src")
prod_files = [p for p in (SRC/"core/goldintel").rglob("*.py")] + list((SRC/"windows").glob("*.py")) + \
    list((SRC/"data-repo").glob("*.py")) + list((SRC/"tools").glob("*.py"))
test_files = list((SRC/"core/tests").rglob("*.py"))
def refs(files):
    names = {}
    for f in files:
        t = f.read_text()
        tree = ast.parse(t)
        for n in ast.walk(tree):
            if isinstance(n, ast.Name): names[n.id] = names.get(n.id, 0) + 1
            elif isinstance(n, ast.Attribute): names[n.attr] = names.get(n.attr, 0) + 1
            elif isinstance(n, ast.alias): names[n.name.split(".")[-1]] = names.get(n.name.split(".")[-1], 0) + 1
            elif isinstance(n, ast.Constant) and isinstance(n.value, str):
                for w in re.findall(r"[A-Za-z_]\w+", n.value): names[w] = names.get(w, 0) + 1
    return names
P = refs(prod_files); T = refs(test_files)
out = []
for f in prod_files:
    tree = ast.parse(f.read_text())
    rel = str(f.relative_to(SRC))
    def visit(node, cls=None):
        for n in ast.iter_child_nodes(node):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = n.name
                if name.startswith("__") and name.endswith("__"): continue
                if cls and name in ("do_GET","do_POST","do_HEAD","do_OPTIONS","log_message","setUp","run","handle"): continue
                if name == "main": continue
                if any(isinstance(d, ast.Name) and d.id in ("property",) or (isinstance(d, ast.Attribute) and d.attr in ("setter",)) for d in n.decorator_list):
                    pass
                p = P.get(name, 0); t = T.get(name, 0)
                # definition itself is not counted by ast.Name; but recursion counts
                if p == 0:
                    out.append((rel, n.lineno, (cls + "." if cls else "") + name, "test-only" if t else "UNREFERENCED"))
                if isinstance(n, ast.ClassDef): visit(n, name)
    visit(tree)
for o in sorted(out): print("%-50s %5d %-45s %s" % o)
print(len(out))
json.dump(out, open("/home/claude/bughunt/work/inventory/pydead.json","w"), indent=1)
