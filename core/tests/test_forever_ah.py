"""Forever AH as a second source (sources/forever_ah.py): opt-in, paced, hourly per house, partial reads never turned
into zeros, deals netted with the house cut, history stored apart from your own days, never published."""
from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from goldintel.sources import external_sales as xs
from goldintel.sources import forever_ah as fa
from goldintel.sources.http import HttpClient, Response
from test_external_sales import M, NOW, _repo

ISO = datetime.fromtimestamp(NOW / 1000 - 1800, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
SNAP = (NOW // 1000 - 1800) * 1000
HOUSES = [{"house_key": 9, "region": "us", "ruleset_id": 2, "house_id": 0, "name": "All Auction Houses",
           "last_snapshot": ISO, "house_type": "unified"},
          {"house_key": 50, "region": "us", "ruleset_id": 2, "house_id": 113, "name": "Horde Auction House",
           "last_snapshot": ISO, "house_type": "real"},
          {"house_key": 18, "region": "eu", "ruleset_id": 2, "house_id": 113, "name": "Horde Auction House",
           "last_snapshot": ISO, "house_type": "real"}]


def item(iid, name="x", q="COMMON", sell=10):
    return {"item_id": iid, "name": name, "quality": q, "item_class": "Trade Goods", "item_subclass": "Cloth",
            "item_level": 5, "item_class_id": 7, "item_subclass_id": 5, "required_level": 0, "sell_price": sell,
            "purchase_price": None, "purchase_quantity": None, "has_icon": True}


def row(iid, mn, p10, med, qty=20, chg=5.0, mv=None, spd=3.0, **kw):
    return {"item": item(iid, **kw), "current": {"ts": ISO, "min_unit": mn, "p10_unit": p10, "median_unit": med,
            "mean_unit": med, "quantity": qty, "listings": qty // 2}, "prev_median_unit": None if med is None else med - 1,
            "prev_min_unit": mn, "median_change_pct": chg, "min_change_pct": 0.0,
            "stats": {"market_value": mv or p10, "historical_value": p10, "trend_pct": 1.0, "days_seen": 14, "sold_per_day": spd}}


class Net:
    def __init__(self, rows, paging=True):
        self.rows, self.paging, self.calls = rows, paging, []
        self.status: dict[str, int] = {}

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append((url, headers))
        for frag, code in self.status.items():
            if frag in url:
                return Response(code, b'{"error":"x"}', {"retry-after": "60"})
        if url.endswith("/v1/houses"):
            return Response(200, json.dumps(HOUSES).encode())
        if "/market" in url:
            from urllib.parse import parse_qs, urlparse
            qs = parse_qs(urlparse(url).query)
            lim, off = int(qs["limit"][0]), int(qs["offset"][0])
            part = self.rows[off:off + lim] if self.paging else self.rows[:lim]
            return Response(200, json.dumps({"house": HOUSES[1], "as_of": ISO, "change_window_hours": 24,
                                             "total": len(self.rows), "rows": part}).encode())
        if "/deals" in url:
            mode = "vendor" if "mode=vendor" in url else "market"
            rows = [{"item": item(2589), "house_key": 50, "house_id": 113, "house_name": "Horde", "quantity": 4, "count": 1,
                     "buyout": 400, "unit_buyout": 100, "time_left": "LONG", "market_value": 200, "sell_price": 150,
                     "sold_per_day": 3.0, "discount_pct": 50.0, "profit": 85, "resale_unit": 190, "sellable_profit": 80,
                     "days_to_sell": 1.0},
                    {"item": {"name": "no id"}, "unit_buyout": 5}]
            return Response(200, json.dumps({"house": HOUSES[1], "as_of": ISO, "mode": mode, "total": 2, "rows": rows}).encode())
        if "/history" in url:
            day = 86_400
            pts = [{"ts": datetime.fromtimestamp(NOW / 1000 - k * day, timezone.utc).strftime("%Y-%m-%dT00:00:00Z"),
                    "min_unit": 90 + k, "p10_unit": 95, "median_unit": 110 + k, "mean_unit": 120, "quantity": 30, "listings": 9}
                   for k in (5, 3, 1)] + [{"ts": "bad"}]
            return Response(200, json.dumps({"points": pts, "resolution": "day"}).encode())
        return Response(404, b'{"error":"not found"}')


class Clock:
    def __init__(self):
        self.t, self.slept = 0.0, []

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


def client(net):
    c = Clock()
    return fa.Client(HttpClient(net, retries=0, sleep=lambda s: None, max_wait_s=30), sleep=c.sleep, clock=c), c


def _setup(monkeypatch, n=3, paging=True):
    repo = _repo(monkeypatch)
    repo.set_setting(fa.SETTING, True)
    repo.commit()
    rows = [row(2589, 100, 105, 120, mv=150), row(4306, 900, 950, 1000, chg=-20.0), row(7001, 5, 5, 5, qty=1, chg=300.0)]
    rows += [row(10000 + i, 50, 50, 50) for i in range(n - 3)]
    return repo, Net(rows, paging)


def test_off_by_default_makes_no_request(monkeypatch):
    repo = _repo(monkeypatch)
    net = Net([])
    cl, _ = client(net)
    assert fa.sync(repo, now=NOW, client=cl) == {"state": "off"}
    assert fa.fetch_item_history(repo, M, 2589, NOW, client=cl) == {"state": "off"}
    assert net.calls == []


def test_a_house_is_read_once_an_hour_paced_and_named(monkeypatch):
    repo, net = _setup(monkeypatch)
    cl, clock = client(net)
    out = fa.sync(repo, now=NOW, client=cl)
    assert out["houses"] == [{"market_id": M, "items": 3, "complete": True}]
    urls = [u for u, _ in net.calls]
    assert urls[0].endswith("/v1/houses") and "/houses/50/market?" in urls[1]          # the real US house 113
    assert sum("/deals?" in u for u in urls) == 2
    assert all(h["User-Agent"].startswith("GoldIntel/") for _, h in net.calls)
    assert len(clock.slept) == len(urls) - 1 and all(abs(s - fa.GAP_S) < 1e-9 for s in clock.slept)
    # within the hour: nothing requested again; forced: again
    n = len(net.calls)
    fa.sync(repo, now=NOW + 30 * 60_000, client=client(net)[0])
    assert len(net.calls) == n
    fa.sync(repo, now=NOW + fa.HOUSE_EVERY_MS, client=client(net)[0])
    assert len(net.calls) > n


def test_rows_keep_unknowns_and_quality_is_mapped(monkeypatch):
    repo, net = _setup(monkeypatch)
    net.rows.append({"item": {"name": "no id"}, "current": {}})
    net.rows.append(row(8000, None, None, None, qty=0, chg=None, spd=None))
    fa.sync(repo, now=NOW, client=client(net)[0])
    r = {x["item_id"]: x for x in fa.item_rows(repo, 2589, NOW)}[2589]
    assert (r["min_unit"], r["p10_unit"], r["median_unit"], r["quality"], r["vendor_sell"]) == (100, 105, 120, 1, 10)
    assert r["snapshot_at"] == SNAP and r["fetched_at"] == NOW and r["stale"] is False
    e = repo.one("SELECT * FROM foreverah_item WHERE item_id=8000")
    assert e["min_unit"] is None and e["median_unit"] is None and e["sold_per_day"] is None
    assert fa.status(repo, NOW)["houses"][M]["bad"] == 1


def test_paging_that_is_not_understood_stops_and_keeps_what_it_had(monkeypatch):
    repo, net = _setup(monkeypatch, n=fa.PAGE + 20, paging=False)
    fa.sync(repo, now=NOW, client=client(net)[0])
    st = fa.status(repo, NOW)["houses"][M]
    assert st["complete"] is False and "paging not understood" in st["reason"]
    assert st["items"] == fa.PAGE and st["total"] == fa.PAGE + 20
    # a later complete read replaces the house; a partial one leaves older rows with their older time
    repo.conn.execute("INSERT INTO foreverah_item (market_id, item_id, snapshot_at, fetched_at) VALUES (?,?,?,?)",
                      (M, 424242, SNAP - 9_000_000, NOW - 9_000_000))
    repo.commit()
    fa.sync(repo, now=NOW + fa.HOUSE_EVERY_MS, client=client(net)[0])
    assert repo.one("SELECT snapshot_at FROM foreverah_item WHERE item_id=424242")["snapshot_at"] == SNAP - 9_000_000
    net.paging = True
    fa.sync(repo, now=NOW + 2 * fa.HOUSE_EVERY_MS, client=client(net)[0])
    assert repo.one("SELECT 1 FROM foreverah_item WHERE item_id=424242") is None
    assert repo.one("SELECT COUNT(*) n FROM foreverah_item")["n"] == fa.PAGE + 20


def test_a_429_stops_the_cycle_and_is_recorded(monkeypatch):
    repo, net = _setup(monkeypatch)
    net.status = {"/market": 429}
    out = fa.sync(repo, now=NOW, client=client(net)[0])
    assert out["state"] == "rate_limited" and "rate limited" in fa.status(repo, NOW)["houses"][M]["error"]
    assert repo.one("SELECT COUNT(*) n FROM foreverah_item")["n"] == 0


def test_a_house_forever_ah_does_not_list_is_skipped_with_the_reason(monkeypatch):
    repo, net = _setup(monkeypatch)
    HOUSES_SAVED = list(HOUSES)
    try:
        HOUSES[:] = [h for h in HOUSES if h["region"] != "us" or h["house_type"] != "real"]
        out = fa.sync(repo, now=NOW, client=client(net)[0])
    finally:
        HOUSES[:] = HOUSES_SAVED
    assert out["skipped"] == [M] and "lists no US house 113" in fa.status(repo, NOW)["houses"][M]["why"]
    assert not any("/market" in u for u, _ in net.calls)      # never the unified pool in its place


def test_deals_are_netted_with_this_houses_cut(monkeypatch):
    repo, net = _setup(monkeypatch)
    fa.sync(repo, now=NOW, client=client(net)[0])
    d = fa.deals(repo, M, "market", NOW, 0.05)
    assert len(d["rows"]) == 1                                   # the row without an item id is skipped
    r = d["rows"][0]
    assert r["net_unit"] == int(200 * 0.95) - 100 and r["net_total"] == r["net_unit"] * 4 and r["profit"] == 85
    v = fa.deals(repo, M, "vendor", NOW, 0.05)["rows"][0]
    assert v["net_unit"] == 150 - 100                            # no cut at a vendor
    assert fa.deals(repo, M, "market", NOW, 0.15)["rows"][0]["net_unit"] == int(200 * 0.85) - 100
    with pytest.raises(ValueError):
        fa.deals(repo, M, "x", NOW, 0.05)


def test_movers_leave_out_thin_items(monkeypatch):
    repo, net = _setup(monkeypatch)
    fa.sync(repo, now=NOW, client=client(net)[0])
    mv = fa.movers(repo, M, NOW)
    assert [r["item_id"] for r in mv["risers"]] == [2589]       # 7001 moved +300% on one unit: left out
    assert [r["item_id"] for r in mv["fallers"]] == [4306] and mv["credit"] == fa.CREDIT


def test_history_is_fetched_on_demand_cached_and_kept_apart(monkeypatch):
    repo, net = _setup(monkeypatch)
    cl, _ = client(net)
    out = fa.fetch_item_history(repo, M, 2589, NOW, client=cl)
    assert out["state"] == "ok" and out["points"] == 3          # the point without a timestamp is skipped
    rows = repo.query("SELECT day, low, last, quantity FROM external_daily WHERE source='foreverah' ORDER BY day")
    assert [(r["low"], r["last"]) for r in rows] == [(95, 115), (93, 113), (91, 111)]
    n = len(net.calls)
    assert fa.fetch_item_history(repo, M, 2589, NOW + 60_000, client=cl)["state"] == "cached"
    assert len(net.calls) == n
    # the price-history fill (your own missing days) never reads this source
    import inspect
    from goldintel.market import history, prefetch
    for mod in (history, prefetch):                             # no external_daily read takes this source
        for line in inspect.getsource(mod).splitlines():
            if "external_daily" in line:
                assert "foreverah" not in line, line


def test_compare_with_umbral():
    c = fa.compare({"minp": 100, "mkt": 110, "scanned_at": 1}, {"min_unit": 100, "p10_unit": 100, "snapshot_at": 2})
    assert c["low_gap_pct"] == 0.0 and c["mid_gap_pct"] == 10.0 and c["agree"] is True
    assert fa.compare({"minp": 200, "mkt": None}, {"min_unit": 100, "p10_unit": 100})["agree"] is False
    assert fa.compare({"minp": None, "mkt": None}, {"min_unit": 100})["agree"] is None     # unknown, not a match


def test_the_worker_runs_it_through_the_hook(monkeypatch):
    repo, net = _setup(monkeypatch)
    old = xs.EXTRA_SYNC
    try:
        fa.install()
        calls = []
        monkeypatch.setattr(fa, "sync", lambda *a: calls.append(a) or {"state": "ok"})
        out = xs.run_once(repo, HttpClient(net, retries=0, sleep=lambda s: None), NOW)
        assert out["foreverah"] == {"state": "ok"} and len(calls) == 1
    finally:
        xs.EXTRA_SYNC = old


def test_the_item_view_cross_checks_umbral(monkeypatch):
    repo, net = _setup(monkeypatch)
    fa.sync(repo, now=NOW, client=client(net)[0])
    repo.conn.execute("INSERT INTO umbral_item (market_id, item_id, minp, mkt, scanned_at, fetched_at) VALUES (?,?,?,?,?,?)",
                      (M, 2589, 150, 160, NOW, NOW))
    repo.commit()
    v = fa.item_view(repo, 2589, M, NOW)
    assert v["houses"][0]["vs_umbral"]["low_gap_pct"] == 50.0 and v["houses"][0]["vs_umbral"]["agree"] is False
    assert fa.item_view(repo, 4306, M, NOW)["houses"][0]["vs_umbral"] is None


def test_never_published():
    assert {"foreverah_item", "foreverah_deal"} <= set(xs.NEVER_PUBLISH)


def test_migration_24_adds_the_tables():
    from goldintel.db import repository as R
    assert R.LATEST_VERSION >= 24 and 24 in R.ADDITIVE_STEPS
    repo = R.SQLiteRepository()
    assert repo.one("SELECT COUNT(*) n FROM foreverah_item")["n"] == 0
    assert repo.one("SELECT COUNT(*) n FROM foreverah_deal")["n"] == 0
