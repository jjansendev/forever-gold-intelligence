"""Recount severities, classifications and areas of the master table (10 §2)."""
import collections, re
txt = open('/home/claude/bughunt/reports/10_MASTER_BUG_REGISTER.md').read()
txt = txt[txt.index('## 2. Master table'):txt.index('### 2.1')]
rows = [l for l in txt.split('\n') if re.match(r'\| GB-\d{3} \|', l)]
seen, sev, cls, area = set(), collections.Counter(), collections.Counter(), collections.Counter()
for l in rows:
    c = [x.strip() for x in re.split(r'(?<!\\)\|', l.strip().strip('|'))]
    if c[0] in seen:
        continue
    seen.add(c[0])
    if c[5] == '—':
        continue
    sev[c[5]] += 1
    k = c[6]
    if not any(k.startswith(x) for x in ('HIGH CONFIDENCE', 'CONFIRMED', 'POTENTIAL', 'UNVERIFIED')): print('odd class', c[0], k[:60])
    cls[next((x for x in ('HIGH CONFIDENCE', 'CONFIRMED', 'POTENTIAL', 'UNVERIFIED') if k.startswith(x)), k[:25])] += 1
    area[c[4].split('/')[0].split(' ')[0]] += 1
print(len(seen), sum(sev.values()), dict(sev), dict(cls), dict(sorted(area.items())))
