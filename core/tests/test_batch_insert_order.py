"""0.26.x: a batch's rows are inserted in item order. Every reader orders a house's rows by (item, time, obs_id),
and each item's rows keep their relative order, so what the readers see is unchanged."""
from goldintel.db.repository import SQLiteRepository
from goldintel.markets import Market
from goldintel.models import ObservationIn

M = "forever.us.pvp.horde"


def test_rows_per_item_keep_their_order_and_nothing_is_lost():
    repo = SQLiteRepository()
    repo.upsert_market(Market(M, "us", "pvp", "horde", "faction", False))
    obs = [ObservationIn(item_id=iid, quantity=1 + i, unit_buyout=100 + i, auction_ref=f"r{i}")
           for i, iid in enumerate([3, 1, 2, 1, 3, 2, 1, 1, 3, 2])]
    res = repo.write_batch(source="blizzard_api", content_sha256="x", market_id=M, observed_at=1_000, complete=True,
                           observations=obs, rejections=[], scope="items")
    assert res.accepted == len(obs)
    got = [(r["item_key"], r["auction_ref"]) for r in repo.query(
        "SELECT item_key, auction_ref FROM auction_observation ORDER BY item_key, observed_at, obs_id")]
    want = sorted(((o.item_key, o.auction_ref) for o in obs), key=lambda t: t[0])   # stable: input order per item
    assert got == want
