"""Static scan of the Python test suite: per test function, assert count, skip/xfail, wall clock, sleeps, mocks."""
import ast, sys, re, pathlib, collections
root = pathlib.Path("/home/claude/bughunt/src/core/tests")
WALL = {"time", "monotonic", "perf_counter", "now_ms", "sleep"}
rows = []
tot = collections.Counter()
for p in sorted(root.glob("test_*.py")):
    src = p.read_text(); tree = ast.parse(src)
    fns = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test")]
    f_noassert, f_skip, f_wall, f_sleep, f_mp, f_weak = [], [], [], [], [], []
    for f in fns:
        seg = ast.get_source_segment(src, f) or ""
        asserts = sum(isinstance(n, ast.Assert) for n in ast.walk(f))
        raises = len(re.findall(r"pytest\.raises|assertRaises", seg))
        calls_check = len(re.findall(r"\bcheck\(|_assert|expect\(|assert_\w+\(", seg))
        if asserts + raises + calls_check == 0:
            f_noassert.append(f.name)
        decos = " ".join(ast.get_source_segment(src, d) or "" for d in f.decorator_list)
        if re.search(r"skip|xfail", decos) or re.search(r"pytest\.(skip|xfail)\(", seg):
            f_skip.append(f.name)
        if re.search(r"\btime\.(time|monotonic|perf_counter)\(|\bnow_ms\(\)|datetime\.now\(|\bclock\(\)", seg) and not re.search(r"clock\s*=\s*lambda", seg):
            f_wall.append(f.name)
        if re.search(r"\btime\.sleep\(|\.wait\(\s*[0-9.]", seg):
            f_sleep.append(f.name)
        if re.search(r"monkeypatch\.setattr|mock\.|MagicMock|patch\(", seg):
            f_mp.append(f.name)
        for n in ast.walk(f):
            if isinstance(n, ast.Assert):
                t = n.test
                if isinstance(t, ast.Constant) and t.value:
                    f_weak.append(f.name + ":assert-True")
                elif isinstance(t, ast.BoolOp) and isinstance(t.op, ast.Or) and any(isinstance(v, ast.Constant) and v.value for v in t.values):
                    f_weak.append(f.name + ":or-True")
    mod_skip = bool(re.search(r"pytestmark\s*=.*skip|pytest\.skip\(.*allow_module_level", src))
    perf = bool(re.search(r"mark\.perf", src))
    rows.append((p.name, len(fns), f_noassert, f_skip, f_wall, f_sleep, f_mp, f_weak, mod_skip, perf))
for r in rows:
    print(f"{r[0]:40s} tests={r[1]:3d} noassert={len(r[2])} skip={len(r[3])} wall={len(r[4])} sleep={len(r[5])} mock={len(r[6])} weak={len(r[7])} modskip={r[8]} perf={r[9]}")
print("\nNO-ASSERT:", [(r[0], r[2]) for r in rows if r[2]])
print("\nSKIP:", [(r[0], r[3]) for r in rows if r[3]])
print("\nWEAK:", [(r[0], r[7]) for r in rows if r[7]])
print("\nSLEEP:", [(r[0], r[5]) for r in rows if r[5]])
print("\nTOTAL tests", sum(r[1] for r in rows))
