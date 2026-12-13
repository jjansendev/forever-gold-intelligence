"""Shareable price cards (embeds.py): every form carries the source credit and the price's age; Umbral's row is
used (and credited, with its item link) when it is held for the house."""
from __future__ import annotations

import pytest

from goldintel import embeds
from goldintel.services import Services
from test_external_sales import M, NOW, _repo


def _svc(monkeypatch):
    return Services(_repo(monkeypatch), lambda: NOW)


def test_umbral_rows_are_credited_with_the_item_link(monkeypatch):
    svc = _svc(monkeypatch)
    svc.repo.conn.execute("INSERT INTO umbral_item (market_id, item_id, name, minp, mkt, med, qty, n, chg24, scanned_at, "
                          "fetched_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)", (M, 2589, "Linen Cloth", 30, 35, 48, 24000, 510, -2.0,
                                                                         NOW - 20 * 60_000, NOW))
    svc.repo.commit()
    c = embeds.item_card(svc, M, "2589", NOW)
    j = c["json"]
    assert j["prices_copper"]["lowest"] == 30 and j["age_ms"] == 20 * 60_000 and j["stale"] is False
    assert j["credits"] == [{"text": "Data by Umbral Market", "url": "https://umbralmarket.com/forever"}]
    assert j["item_url"] == "https://umbralmarket.com/forever/item/2589"
    assert "Data by Umbral Market <https://umbralmarket.com/forever>" in c["text"] and "20 min ago" in c["text"]
    assert "[Linen Cloth](https://umbralmarket.com/forever/item/2589)" in c["markdown"]
    assert "[Data by Umbral Market](https://umbralmarket.com/forever)" in c["markdown"]
    assert "not a promise" in j["note"]


def test_old_prices_are_marked_stale(monkeypatch):
    svc = _svc(monkeypatch)
    svc.repo.conn.execute("INSERT INTO umbral_item (market_id, item_id, minp, mkt, scanned_at, fetched_at) VALUES "
                          "(?,?,?,?,?,?)", (M, 4306, 900, 1000, NOW - 5 * 3_600_000, NOW))
    svc.repo.commit()
    c = embeds.item_card(svc, M, "4306", NOW)
    assert c["json"]["stale"] is True and "stale: check in game" in c["text"]


def test_no_price_is_not_found_and_bad_ids_are_refused(monkeypatch):
    svc = _svc(monkeypatch)
    with pytest.raises(embeds.NotFound):
        embeds.item_card(svc, M, "424242", NOW)
    with pytest.raises(embeds.NotFound):
        embeds.item_card(svc, M, "abc", NOW)
