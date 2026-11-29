import re, itertools, sys
from difflib import SequenceMatcher
P = sys.argv[1]
rows = []
for ln in open(P):
    if ln.startswith("| GB-"):
        c = [x.strip() for x in re.split(r"(?<!\\)\|", ln.strip().strip("|"))]
        if len(c) >= 13: rows.append(c)
def locs(s):
    out = set(); cur = None
    for part in re.split(r";\s*", s):
        m = re.match(r"([\w./-]+\.(?:py|lua|js|xml|sql|yml|toc|command|sh|swift|md))(?::([\d,\- ]+))?", part.strip())
        if not m: continue
        f = m.group(1).split("/")[-1]
        for rng in (m.group(2) or "").split(","):
            rng = rng.strip()
            if not rng: continue
            a, _, b = rng.partition("-")
            try: a = int(a); b = int(b) if b else a
            except: continue
            out.add((f, a, b))
    return out
L = {r[0]: locs(r[7]) for r in rows}
T = {r[0]: r[3] for r in rows}
pairs = []
for x, y in itertools.combinations(rows, 2):
    a, b = x[0], y[0]
    ov = [(f, s, e) for (f, s, e) in L[a] for (g, s2, e2) in L[b] if f == g and s <= e2 + 3 and s2 <= e + 3]
    sim = SequenceMatcher(None, T[a].lower(), T[b].lower()).ratio()
    if ov or sim > 0.55:
        pairs.append((a, b, sim, sorted(set(o[0] + ":" + str(o[1]) for o in ov))[:3]))
for p in pairs: print(f"{p[0]} {p[1]} sim={p[2]:.2f} overlap={p[3]}\n   {T[p[0]][:110]}\n   {T[p[1]][:110]}")
print(len(rows), "rows;", len(pairs), "candidate pairs")
