"""What you actually sell at, and the price to post at (market/selling.py). Data: SYNTHETIC."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from make_sample_db import build as make_db  # noqa: E402

from goldintel.db.repository import SQLiteRepository  # noqa: E402
from goldintel.market.selling import best_post_price, sell_ratios  # noqa: E402
from goldintel.market.stats import Listing  # noqa: E402
from goldintel.services import Services  # noqa: E402
from goldintel.services import opportunities as opp  # noqa: E402

H = "forever.us.pvp.horde"
DAY = 86_400_000


def test_best_price_sells_first_when_the_queue_is_long():
    ls = [Listing(420, 2, 1), Listing(500, 30, 3), Listing(900, 5, 1)]
    out = best_post_price(ls, 1, 6.3, 0.05, market_value=433)
    assert out["best"]["price"] == 419 and out["best"]["units_ahead"] == 0
    assert all(c["price"] != 899 or not c["ok"] for c in out["candidates"])      # 37 ahead: weeks


def test_best_price_goes_higher_when_the_cheap_listings_are_few():
    ls = [Listing(300, 1, 1), Listing(600, 1, 1), Listing(610, 40, 4)]
    out = best_post_price(ls, 2, 40.0, 0.05, market_value=600)
    assert out["best"]["price"] == 600, out["best"]               # 1 ahead at 600: worth waiting for
    assert best_post_price(ls, 2, None, 0.05) is None


def test_no_price_within_a_week_says_so():
    ls = [Listing(100, 500, 50)]
    out = best_post_price(ls, 10, 0.2, 0.05)
    assert out["best"] is None and "within" in out["why"]


def _sale(repo, item, qty, unit, at, i):
    cid = repo.upsert_character("Seller", "us", faction="horde")
    repo.conn.execute("""INSERT INTO auction_mail (character_id, kind, occurred_at, market_id, item_id, item_name, quantity,
                         gross, counterparty, fingerprint) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                      (cid, "sale", at, H, item, "x", qty, qty * unit, "B", f"s{i}"))


def test_your_sales_set_the_ratio_and_the_board_uses_it(tmp_path):
    repo = SQLiteRepository(make_db(str(tmp_path / "s.db")))
    svc = Services(repo)
    now = svc.clock()
    base = opp.build(svc, H)
    herb = next(r for r in base["rows"] if r["kind"] == "cross" and r["item_key"] == "9000005")
    mv = {r["day"]: r["market_value"] for r in repo.query(
        "SELECT day, market_value FROM price_daily WHERE market_id=? AND item_key='9000005' AND market_value>0", (H,))}
    days = sorted(mv)[-3:]
    for i, d in enumerate(days):
        _sale(repo, 9000005, 2, int(mv[d] * 0.9), d * DAY + 3_600_000, i)
    repo.commit()
    r = sell_ratios(repo, H, ["9000005"], now)["9000005"]
    assert r["basis"] == "your sales" and r["n"] == 3 and abs(r["ratio"] - 0.9) <= 0.01
    b = opp.build(svc, H)
    h2 = next(x for x in b["rows"] if x["kind"] == "cross" and x["item_key"] == "9000005")
    revenue = herb["profit"] + herb["cost"]
    assert h2["profit_at_market"] == herb["profit"]
    assert abs(h2["profit"] - (herb["profit"] - revenue * (1 - r["ratio"]))) <= 1
    assert h2["sell_ratio_basis"] == "your sales"


def test_item_page_has_the_post_price(tmp_path):
    svc = Services(SQLiteRepository(make_db(str(tmp_path / "s.db"))))
    d = svc.item_detail(H, "9000005")
    assert d["post_price"]["best"]["price"] > 0 and d["post_price"]["units"] >= 1


def test_shared_sales_raise_a_low_demand_estimate_to_their_floor(tmp_path):
    from goldintel.market import demand as dm
    repo = SQLiteRepository(make_db(str(tmp_path / "s.db")))
    now = Services(repo).clock()
    today = now // DAY
    before = dm.estimate(repo, H, "9000005", now)
    floor = round((before["lo80"] + 10) * 14)                      # well above the snapshot estimate's low end
    repo.conn.executemany("INSERT INTO community_sales VALUES (?,?,?,?,?,?,?,?,?)",
                          [(H, "9000005", today - i, 2, floor // 7, 400, 380, 420, now) for i in range(7)])
    repo.commit()
    after = dm.estimate(repo, H, "9000005", now)
    per_day = round((floor // 7) * 7 / 14, 1)
    assert after["shared_floor"]["per_day"] == per_day
    assert after["lo80"] == per_day and after["sizing_per_day"] >= per_day and after["units_per_day"] >= per_day
    assert "share their sales" in after["caveat"]
    m = dm.estimate_market(repo, H, now)["9000005"]
    assert m["lo80"] == per_day, "the bulk path (data file, pages) agrees"
    # a floor under the estimate changes nothing
    repo.conn.execute("DELETE FROM community_sales")
    repo.conn.execute("INSERT INTO community_sales VALUES (?,?,?,?,?,?,?,?,?)", (H, "9000005", today, 2, 1, 400, 380, 420, now))
    repo.commit()
    low = dm.estimate(repo, H, "9000005", now)
    assert low["lo80"] == before["lo80"] and low["units_per_day"] == before["units_per_day"]
