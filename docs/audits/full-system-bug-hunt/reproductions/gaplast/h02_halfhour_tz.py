"""LAST: price_hourly slots are UTC hours; in a :30/:45 zone each slot is labelled with the local hour
it starts in, so 'buy at 5' means 05:30-06:30 local (India, Newfoundland, Adelaide, Nepal...)."""
import sys, datetime as dt
sys.path.insert(0, "/home/claude/bughunt/src/core")
from goldintel.market.hours import tz_from, _local_map
for name, off in (("Asia/Kolkata", None), (None, 330), ("America/St_Johns", None), ("Asia/Kathmandu", None)):
    tz, label = tz_from(name, off)
    h0 = 20775 * 24
    m = _local_map(h0, h0 + 2, tz)
    for h, (od, lh) in m.items():
        s = dt.datetime.fromtimestamp(h * 3600, tz); e = dt.datetime.fromtimestamp((h + 1) * 3600, tz)
        print(f"{label:18} UTC slot {h % 24:02d}:00-{h % 24 + 1:02d}:00 -> bucket {lh:2d}  (really {s:%H:%M}-{e:%H:%M} local)")
