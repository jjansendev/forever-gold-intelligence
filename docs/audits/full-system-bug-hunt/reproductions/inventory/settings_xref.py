import re, sys
from pathlib import Path
SRC = Path("/home/claude/bughunt/src")
reads, writes = {}, {}
for f in (SRC/"core/goldintel").rglob("*.py"):
    t = f.read_text()
    rel = str(f.relative_to(SRC))
    for m in re.finditer(r'get_setting\(\s*f?["\']([^"\']+)["\']', t):
        reads.setdefault(m.group(1), set()).add(rel)
    for m in re.finditer(r'(?:set_setting|_set_setting|put_setting)\(\s*f?["\']([^"\']+)["\']', t):
        writes.setdefault(m.group(1), set()).add(rel)
    for m in re.finditer(r'(?:SELECT|DELETE)[^"\']*setting[^"\']*key\s*(?:=|LIKE)\s*\'([^\']+)\'', t):
        reads.setdefault(m.group(1), set()).add(rel + "(sql)")
js = (SRC/"web/app.js").read_text()
jskeys = set(re.findall(r'post\("/api/settings",\s*\{\s*"?([\w.]+)"?\s*:', js))
print("WRITTEN, NEVER READ (by literal key):")
for k in sorted(writes):
    if k not in reads and "{" not in k: print("  ", k, sorted(writes[k]))
print("READ, NEVER WRITTEN (python literal):")
for k in sorted(reads):
    if k not in writes: print("  ", k, sorted(reads[k]))
print("app.js /api/settings keys:", jskeys)
print("all keys", len(set(reads)|set(writes)))
