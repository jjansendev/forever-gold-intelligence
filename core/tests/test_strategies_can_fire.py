"""GI-014 / ENG-001: every flip strategy offered in the UI can produce an opportunity on a realistic, good
market, and the confidence behaves (market/quote.py). Before, a live price's confidence was capped at
0.95 x 0.625 = 0.594, so "conservative" and "commodity" (minimum 0.6) could never fire.

Market (SYNTHETIC): official Blizzard commodity snapshots every 3 hours for 31 days (the shared data's
own-house sync and the data repo come every 1-10 h), 30 listings x 20 at ~1000c with fresh auction ids
each snapshot (so demand can be estimated), and today a deep batch of listings 40% under the median."""
import json

import pytest

from goldintel.db.repository import SQLiteRepository
from goldintel.flipping.engine import STRATEGIES
from goldintel.ingest.service import IngestService
from goldintel.market import analysis as AN
from goldintel.market.history import DAY_MS
from goldintel.markets import canonical_market
from goldintel.services import Services

NOW = 1_795_000_000_000 + 12 * 3_600_000
H = 3_600_000
M = "forever.us.pvp.horde"
IT = 9_600_001


@pytest.fixture(scope="module")
def market():
    AN.invalidate()
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    ing = IngestService(repo, clock=lambda: NOW)
    nid = [1]

    def snap(ts, price, n=30, q=20, cheap=0):
        auctions = []
        for i in range(n):
            auctions.append({"id": nid[0], "item": {"id": IT}, "quantity": q, "unit_price": price + (i % 4),
                             "time_left": "VERY_LONG"})
            nid[0] += 1
        for i in range(cheap):
            auctions.append({"id": nid[0], "item": {"id": IT}, "quantity": q, "unit_price": 600 + (i % 3),
                             "time_left": "VERY_LONG"})
            nid[0] += 1
        ing.import_bytes("blizzard_api", json.dumps({"auctions": auctions}).encode(), market_id=M, observed_at=ts,
                         scope="commodities")

    for d in range(31, 0, -1):
        for h in range(0, 24, 3):
            snap(NOW - d * DAY_MS - h * H, 1000 + (d % 3))
    for h in (9, 6, 3):                                  # earlier today, the usual price
        snap(NOW - h * H, 1000)
    snap(NOW - 600_000, 1000, cheap=30)                  # 10 min ago: 600 units 40% under the median
    svc = Services(repo, clock=lambda: NOW)
    svc.refresh_rollups(NOW - 40 * DAY_MS)
    return svc


def test_an_ideal_market_reaches_every_strategys_confidence(market):
    a = AN.analyse_item(market.repo, market.h, M, str(IT), NOW)
    assert a.live and a.days_of_history >= 30 and a.snapshots_24h >= 4
    assert a.confidence >= max(s.min_confidence for s in STRATEGIES.values()), (a.confidence, a.confidence_parts)
    assert a.confidence > 0.594                           # the old structural cap is gone


@pytest.mark.parametrize("strategy", sorted(STRATEGIES))
def test_every_strategy_can_return_rows(market, strategy):
    f = market.flips(M, strategy, short_history=False)
    opps = [o for o in f["opportunities"] if o["item_key"] == str(IT)]
    assert opps, (strategy, f["rejection_reasons"])
    o = opps[0]
    assert o["buy_below"] >= 600 and o["units_available"] > 0 and o["expected_net_profit"] > 0
    # the shared trust fields on every row
    for k in ("quote", "conf", "age", "basis", "flags"):
        assert k in o
    assert o["basis"] == "live" and o["conf"] == o["confidence"] and o["age"] == 600


def test_one_snapshot_or_a_thin_market_scores_lower():
    """Same formula, worse evidence: fewer snapshots, a thin book, a short history, poor demand."""
    from goldintel.market.quote import score
    base = dict(source="blizzard_api", snapshots_24h=8, thin=False, age_ms=600_000, window_ms=2 * H, days=31,
                demand_label="rough", volatility=0.01)
    best, _ = score(**base)
    for worse in ({"snapshots_24h": 1}, {"thin": True}, {"days": 3}, {"demand_label": "poor"},
                  {"volatility": 0.3}, {"age_ms": 8 * H}, {"source": "addon"}):
        assert score(**{**base, **worse})[0] < best, worse


def test_scorecard_replay_uses_the_live_trust_models_confidence(market):
    """GI-048 remainder: the replay gates each day's signal on the confidence the shared trust model
    (market/quote.py score) gives that day's price, not a fixed 'fresh live price' number (which,
    on the old scale, kept the conservative and commodity strategies from ever firing in the replay)."""
    from goldintel.flipping import scorecard as SC
    from goldintel.market.quote import score
    from goldintel.market.stats import volatility
    a = AN.analyse_item(market.repo, market.h, M, str(IT), NOW)
    today = NOW // DAY_MS
    d = today - 1
    row = market.repo.one("SELECT snapshots, sources, listings, units_listed FROM price_daily WHERE market_id=? "
                          "AND item_key=? AND day=?", (M, str(IT), d))
    cover = {r["day"]: ((r["sp"] or 0) / H, r["n"] or 0) for r in market.repo.query(
        "SELECT day, SUM(span_ms) sp, SUM(pairs) n FROM demand2_daily WHERE market_id=? AND item_key=? GROUP BY day",
        (M, str(IT)))}
    label = SC.demand_label_at(cover, d)
    assert label == a.demand.get("label") and label is not None     # the same trust label as the live model
    assert SC.demand_label_at({}, d) is None and SC.demand_label_at({d - 1: (4.0, 1)}, d) == "poor"
    assert SC.demand_label_at({d - k: (24.0, 12) for k in range(1, 8)}, d) == "good"
    assert SC.demand_label_at({d - 1: (20.0, 4)}, d) == "rough"
    past = [r["market_value"] for r in market.repo.query(
        "SELECT market_value FROM price_daily WHERE market_id=? AND item_key=? AND day>=? AND day<? ORDER BY day",
        (M, str(IT), d - 30, d))]
    vol = volatility(past)
    got = SC.replay_confidence((row["snapshots"], row["sources"].split(",")[0]), False, len(past), vol, cover, d)
    exp, _ = score(source="blizzard_api", snapshots_24h=row["snapshots"], thin=False, age_ms=0,
                   window_ms=__import__("goldintel.market.history", fromlist=["x"]).STALE_AFTER_MS["blizzard_api"],
                   days=len(past), demand_label=label, volatility=vol, basis="live")
    assert got == exp
    assert got >= STRATEGIES["conservative"].min_confidence             # what the live engine gives: it can fire
    assert abs(got - a.confidence) < 0.1                                # close to today's live confidence
    thin = SC.replay_confidence((row["snapshots"], "blizzard_api"), True, len(past), vol, cover, d)
    short = SC.replay_confidence((row["snapshots"], "blizzard_api"), False, 3, vol, cover, d)
    assert thin < got and short < got
