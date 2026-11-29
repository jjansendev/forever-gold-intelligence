import sys; sys.path.insert(0,'.')
from findings import F, OBS, RAW_IDS
from collections import Counter
raw=[i for v in RAW_IDS.values() for i in v]
print("raw",len(raw),"dup raw",[k for k,c in Counter(raw).items() if c>1])
canon=[f[0] for f in F]; aliases=[a for f in F for a in f[1]]; obs=[o[0] for o in OBS]
allc=canon+aliases+obs
print("canon",len(canon),"aliases",len(aliases),"obs",len(obs),"sum",len(allc))
print("missing",sorted(set(raw)-set(allc))); print("extra",sorted(set(allc)-set(raw)))
print("dups",[k for k,c in Counter(allc).items() if c>1])
print(Counter(f[4] for f in F))
def cl(c):
    for k in ["CONFIRMED","HIGH CONFIDENCE","POTENTIAL","UNVERIFIED"]:
        if c.startswith(k): return k
    return "?"+c
print(Counter(cl(f[5]) for f in F))
print(Counter(f[12] for f in F))
print([f[0] for f in F if not f[9].startswith("OPEN")])
