"""Predicted against actual (services/track_record.py): cart lines record their expected profit; purchase and
sale mail decide what they made; the Opportunities board ranks a strategy on what it delivered."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from make_sample_db import build as make_db  # noqa: E402

from goldintel.api.server import App  # noqa: E402
from goldintel.services import opportunities as opp  # noqa: E402
from goldintel.services import track_record as tr  # noqa: E402

H = "forever.us.pvp.horde"
N = "forever.us.pvp.neutral"
DAY = 86_400_000


@pytest.fixture
def app(tmp_path):
    return App(make_db(str(tmp_path / "s.db")))


def _cart(app, lines):
    return app.dispatch("POST", "/api/cart", {}, json.dumps({"items": lines}).encode())


def _mail(repo, kind, market, item, qty, gross, at, i):
    cid = repo.upsert_character("Seller", "us", faction="horde")
    repo.conn.execute("""INSERT INTO auction_mail (character_id, kind, occurred_at, market_id, item_id, item_name, quantity,
                         gross, cut, net, counterparty, fingerprint) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                      (cid, kind, at, market, item, "x", qty, gross, int(gross * 0.05) if kind == "sale" else 0,
                       int(gross * 0.95) if kind == "sale" else None, "B", f"tr{i}"))
    repo.commit()


def test_a_cart_line_records_its_prediction_once(app):
    s = app.services()
    line = {"k": "p1", "id": 9000005, "q": 4, "max": 342, "from": "neutral", "to": "horde", "group": "cross", "sell": 415,
            "name": "Sample Herb", "profit": 120}
    _cart(app, [line])
    _cart(app, [line])                                          # saved again: no second prediction
    rows = s.repo.query("SELECT * FROM trade_prediction")
    assert len(rows) == 1 and rows[0]["strategy"] == "cross" and rows[0]["profit_unit"] == 120 and rows[0]["qty"] == 4


def test_outcomes_come_from_purchase_and_sale_mail(app):
    s = app.services()
    now = s.clock()
    s.repo.conn.execute("INSERT INTO trade_prediction (k, created_at, strategy, item_id, buy_house, sell_house, qty, buy_price, sell_unit, profit_unit, basis) VALUES ('p1', ?, 'cross', 9000005, 'neutral', 'horde', 4, 342, 415, 120, 'x')",
                        (now - 3 * DAY,))
    s.repo.commit()
    _mail(s.repo, "purchase", N, 9000005, 4, 4 * 300, now - 3 * DAY + 3_600_000, 1)
    _mail(s.repo, "sale", H, 9000005, 3, 3 * 380, now - DAY, 2)
    out = tr.outcomes(s.repo, now)[0]
    assert out["units_sold"] == 3 and out["state"] == "partly sold"
    assert out["predicted"] == 360                              # 3 sold x 120 predicted
    assert out["realised"] == 3 * (int(380 * 0.95)) - 900 or abs(out["realised"] - (3 * 361 - 900)) <= 3
    summ = tr.summary(s.repo, now)["strategies"][0]
    assert summ["resolved"] == 1 and summ["delivered"] == round(out["realised"] / 360, 3) and summ["factor"] is None


def test_a_strategy_that_over_promises_ranks_on_what_it_delivered(app, monkeypatch):
    s = app.services()
    base = opp.build(s, H)
    cross = next(r for r in base["rows"] if r["kind"] == "cross")
    monkeypatch.setattr(tr, "factors", lambda repo, now: {"cross": {"factor": 0.5, "delivered": 0.5, "resolved": 12, "hit_rate": 0.6}})
    b = opp.build(s, H)
    c = next(r for r in b["rows"] if r["kind"] == "cross")
    assert c["record"]["delivered"] == 0.5 and c["rank_gpd"] == round(cross["gpd"] * 0.5) and c["gpd"] == cross["gpd"]
    assert [r["rank_gpd"] for r in b["rows"]] == sorted((r["rank_gpd"] for r in b["rows"]), reverse=True)


def test_a_trade_never_bought_is_not_an_outcome(app):
    s = app.services()
    now = s.clock()
    s.repo.conn.execute("INSERT INTO trade_prediction (k, created_at, strategy, item_id, buy_house, sell_house, qty, buy_price, sell_unit, profit_unit, basis) VALUES ('p9', ?, 'flip', 9000003, 'horde', 'horde', 7, 14, 18, 3, 'x')",
                        (now - 20 * DAY,))
    s.repo.commit()
    out = tr.outcomes(s.repo, now)[0]
    assert out["state"] == "not bought" and out["units_sold"] == 0
    assert tr.summary(s.repo, now)["strategies"][0]["resolved"] == 0


def test_the_api_names_the_items(app):
    s = app.services()
    s.repo.conn.execute("INSERT INTO trade_prediction (k, created_at, strategy, item_id, buy_house, sell_house, qty, buy_price, sell_unit, profit_unit, basis) VALUES ('p2', ?, 'flip', 9000003, 'horde', 'horde', 7, 14, 18, 3, 'x')", (s.clock(),))
    s.repo.commit()
    out = app.dispatch("GET", "/api/track-record", {}, b"")
    assert out["recent"][0]["name"] == "Sample Vial" and out["strategies"][0]["strategy"] == "flip"
