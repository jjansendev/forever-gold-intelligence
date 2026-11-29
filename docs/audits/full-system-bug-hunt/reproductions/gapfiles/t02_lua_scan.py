import re, pathlib
for p in sorted(pathlib.Path("/home/claude/bughunt/src/tools/addon_test").rglob("*.lua")):
    s = p.read_text()
    tests = len(re.findall(r"^function T\.[A-Za-z]\w*", s, re.M))
    exp = len(re.findall(r"\bexpect\w*\(", s))
    skip = len(re.findall(r"skip", s, re.I))
    clock = len(re.findall(r"os\.time\(|os\.clock\(|GetTime", s))
    print(f"{str(p.relative_to(p.parents[1] if p.parent.name=='tabs' else p.parent)):40s} T={tests:3d} expect={exp:4d} skipword={skip} clock={clock}")
