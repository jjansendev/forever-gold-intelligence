"""GB-030 (INT-007): GoldIntelData.vendor ("Vendor sells for" in game, shown per unit) is the price per
unit from each vendor's latest observation, as the app's vendor_buy_prices() gives it, not the price
per purchase (a stack of 200 arrows) and not the MIN over every observation ever."""
import sys
from pathlib import Path

from goldintel.companion import datafile


def test_vendor_section_is_per_unit_and_latest():
    sys.path.insert(0, str(Path(__file__).parent))
    from test_cross_ah import build
    svc = build()
    repo = svc.repo
    repo.add_vendor_price(3076, "Ammo vendor", 2512, 10, 200, False, 1_000, "addon")       # 10c per 200 arrows
    repo.add_vendor_price(3076, "Ammo vendor", 2515, 45, 200, False, 1_000, "addon")
    # an old, cheaper observation at the same vendor no longer counts; the latest one does
    repo.add_vendor_price(4000, "Cloth vendor", 2320, 5, 1, False, 1_000, "addon")
    repo.add_vendor_price(4000, "Cloth vendor", 2320, 9, 1, False, 2_000, "addon")
    repo.add_vendor_price(4001, "Limited", 9999, 100, 1, True, 2_000, "addon")             # limited stock: out
    repo.conn.commit()
    v = datafile.build(svc)["vendor"]
    assert v[2512] == 1, "10c / 200 rounded up, per unit"
    assert v[2515] == 1
    assert v[2320] == 9, "latest per vendor, not the MIN ever"
    assert 9999 not in v
    assert v == {k: p for k, (p, _s, _t) in repo.vendor_buy_prices().items()}
