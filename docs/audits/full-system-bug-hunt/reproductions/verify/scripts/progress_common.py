import re
ROW = re.compile(r"^\| `([^`]*)` \| `([^`]*)` \| (.*) \|$")
def split(ln):
    m = ROW.match(ln)
    if not m: return None
    rest = [x.strip() for x in m.group(3).split(" | ")]
    if len(rest) != 6: return None
    return m.group(1), m.group(2), rest
def key(path, status, rem):
    is_test = path.startswith("core/tests/") or path.startswith("tools/addon_test/")
    segs = [s.strip() for s in status.split(";")]
    if status.startswith("pending — GAP"): return "gap"
    if any(s.startswith("inspected") for s in segs): return "inspected"
    if is_test and "assertions" in status: return "tests: run + assertions reviewed"
    if any(s.startswith("executed") for s in segs): return "executed"
    if any(s.startswith(("partially", "grep-audited", "timers", "skimmed")) for s in segs): return "partially"
    if any(s.startswith("excluded") for s in segs): return "excluded"
    return "other:" + status[:30]
