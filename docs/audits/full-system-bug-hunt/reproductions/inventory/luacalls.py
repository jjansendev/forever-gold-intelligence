"""Calls on addon namespaces (ns.x(), D.x(), A.x(), Sh.x(), T.x(), I.x(), M.x(), S.x(), B.x()) whose field
is never defined anywhere in the addon (function def, assignment, or table-constructor key)."""
import re, glob
from pathlib import Path
AD = Path("/home/claude/bughunt/src/addon/GoldIntel")
def strip(t):
    t = re.sub(r"--\[(=*)\[.*?\]\1\]", "", t, flags=re.S); return re.sub(r"--[^\n]*", "", t)
src = {p.name: strip(p.read_text()) for p in AD.glob("*.lua")}
alls = "\n".join(src.values())
defined = set(re.findall(r"function\s+[\w.]*[.:](\w+)\s*\(", alls)) | set(re.findall(r"[.](\w+)\s*,?\s*[\w.,\s]*=\s*[^=]", alls)) \
    | set(re.findall(r"[{,]\s*(\w+)\s*=", alls)) | set(re.findall(r"\b(\w+)\s*=\s*function", alls))
# multi-assign: ns.a, ns.b = x, y
for m in re.finditer(r"((?:\b\w+\.\w+\s*,\s*)+\b\w+\.\w+)\s*=[^=]", alls):
    defined |= set(re.findall(r"\.(\w+)", m.group(1)))
NS = r"(?:ns|ns\.data|D|A|Sh|T|I|M|S|B|ns\.ah|ns\.tabs|ns\.ui|ns\.shell|ns\.sell|ns\.sniper|ns\.route|ns\.scan|ns\.mail|ns\.intel)"
bad = {}
for f, t in src.items():
    for i, line in enumerate(t.splitlines(), 1):
        for m in re.finditer(r"\b" + NS + r"[.:](\w+)\s*\(", line):
            if m.group(1) not in defined:
                bad.setdefault(m.group(1), []).append(f"{f}:{i}")
for k, v in sorted(bad.items()): print(k, v)
print("undefined call targets:", len(bad))
