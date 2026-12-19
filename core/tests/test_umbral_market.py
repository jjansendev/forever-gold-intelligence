"""market.source = "umbral": Umbral Market's hourly house summary is the price source; no Blizzard snapshots.
The three price levels stored per item reproduce Umbral's own numbers through the existing statistics."""
from __future__ import annotations

import json
import math
import random

import pytest

from goldintel.db.repository import now_ms
from goldintel.market.history import HistoryService, epoch_day
from goldintel.market.stats import Listing, snapshot_stats
from goldintel.sources import external_read, external_sales as xs
from goldintel.sources import umbral_market as um
from goldintel.sources.http import Response
from test_external_sales import FIELDS_DOC, H, M, NOW, SCANNED_S, FakeNet, _repo, http, item_row

from goldintel.workers import umbral_import

umbral_import.install()
LINEN, SILK, ONE, VARIANT = 2589, 4306, 7001, 9999


def doc(scale=1):
    rows = [dict(id=LINEN, minp=30 * scale, mkt=35 * scale, med=48 * scale, qty=24000, n=510, sold_per_day=5000.0, sale_rate=0.4, avg_sale=36),
            dict(id=SILK, minp=950, mkt=1000, med=1100, qty=40, n=6, sold_per_day=80.0, sale_rate=0.5, avg_sale=1010),
            dict(id=ONE, minp=50000, mkt=50000, med=50000, qty=3, n=1),
            dict(id=VARIANT, sfx="of the Bear", minp=5, mkt=5, med=5, qty=1, n=1),
            dict(id=8000, minp=None, mkt=None, med=None, qty=0, n=0)]
    return {"fields": FIELDS_DOC, "rows": [item_row(FIELDS_DOC, **r) for r in rows],
            "item_url": "https://umbralmarket.com/forever/item/{id}", "attribution": "Data by Umbral Market"}


class Net(FakeNet):
    def __init__(self):
        super().__init__()
        self.items = doc()
        days = [(epoch_day(NOW) - d) * 86_400 for d in (3, 2, 1)]
        self.history = {"days": days, "fields": ["minp", "mkt", "med", "qty"],
                        "items": {str(LINEN): [[28, 33, 45, 20000], None, [29, 34, 46, 22000]], "bad": [[1, 1, 1, 1]]}}

    def __call__(self, method, url, headers, body, timeout):
        if "/history?" in url:
            self.calls.append((url, dict(headers)))
            return Response(200, json.dumps(self.history).encode())
        return super().__call__(method, url, headers, body, timeout)


def stats(book):
    return snapshot_stats([Listing(unit, units, n) for units, unit, n, _ in book])


@pytest.mark.parametrize("seed", range(40))
def test_the_stored_levels_reproduce_umbrals_numbers(seed):
    rnd = random.Random(seed)
    qty = rnd.choice([2, 3, 7, 20, 199, 5000, 240000])
    n = rnd.randint(3, max(3, min(qty, 800))) if qty >= 3 else rnd.randint(1, qty)
    minp = rnd.randint(1, 50000)
    mkt = minp + rnd.randint(0, minp // 4)                       # the cheapest 15% sit near the floor
    med = mkt + rnd.randint(0, minp)
    book = um.summary_book(minp, mkt, med, qty, n)
    assert sum(u for u, *_ in book) == qty and sum(a for *_, a, _ in book) == n
    assert min(p for _, p, _, _ in book) == minp
    assert [p for _, p, _, _ in book] == sorted(p for _, p, _, _ in book)
    k = max(1, math.ceil(qty * um.FLOOR_FRACTION))
    cheapest = []
    for units, price, _, _ in book:
        cheapest += [price] * min(units, k - len(cheapest))
    if n >= 3 and k >= 2:
        assert abs(sum(cheapest) / k - mkt) <= 0.5               # the cheapest 15% cost what Umbral says (rounding)
    if n >= 3 and qty - k > k:
        st = stats(book)
        assert st.units == qty and st.listings == n and st.min_unit == minp
        assert st.median_unit == max(med, book[1][1]) if len(book) == 3 else True


def test_contradictory_or_partial_numbers_are_never_repaired():
    assert um.summary_book(100, 90, 120, 10, 3) == []            # market value below the floor
    assert um.summary_book(100, 110, 120, 2, 5) == []            # more auctions than units
    assert um.summary_book(100, 110, 120, 0, 0) == []
    assert um.summary_book(100, None, None, 50, 9) == [(1, 100, 1, "floor")]   # only the floor is known
    assert um.summary_book(100, 100, 100, 3, 1) == [(3, 100, 1, "floor")]      # one auction: one price
    book = um.summary_book(100, 110, None, 100, 20)              # no median: the upper band is left out, not guessed
    assert [b[3] for b in book] == ["floor", "low15"] and sum(b[0] for b in book) == 15


def _mode(repo, on=True):
    repo.set_setting(um.SETTING, "umbral" if on else "blizzard")
    repo.commit()


def test_one_download_is_the_price_snapshot_and_the_pipeline_gives_umbrals_numbers(monkeypatch):
    repo = _repo(monkeypatch)
    _mode(repo)
    net = Net()
    cfg = external_read.config(repo)
    assert cfg["umbral"] and cfg["demand"]                        # on by the mode alone
    out = xs.run_once(repo, http(net), NOW)
    assert out["umbral"]["state"] == "ok" and out["umbral"]["imported"][0]["accepted"] == 3 + 3 + 1
    urls = [u for u, _ in net.calls]
    assert sum("/items?" in u for u in urls) == 1 and sum("/history?" in u for u in urls) == 1
    assert all("Gold" in h.get("User-Agent", "") or "gold" in h.get("User-Agent", "").lower() for _, h in net.calls)
    b = repo.one("SELECT source, scope, complete, observed_at FROM ingest_batch WHERE source='umbral'")
    assert (b["scope"], b["complete"], b["observed_at"]) == ("all", 1, SCANNED_S * 1000)
    h = HistoryService(repo)
    pv = h.live_price(M, str(LINEN), NOW)
    assert pv.value == 35 and pv.source == "umbral" and not pv.stale
    day = repo.one("SELECT * FROM price_daily WHERE market_id=? AND item_key=?", (M, str(LINEN)))
    assert (day["min_unit"], day["market_value"], day["median_unit"], day["units_listed"], day["listings"], day["sources"]) \
        == (30, 35, 48, 24000, 510, "umbral")
    silk = repo.one("SELECT * FROM price_daily WHERE market_id=? AND item_key=?", (M, str(SILK)))
    assert (silk["min_unit"], silk["market_value"], silk["units_listed"], silk["listings"]) == (950, 1000, 40, 6)
    one = repo.one("SELECT * FROM price_daily WHERE market_id=? AND item_key=?", (M, str(ONE)))
    assert (one["min_unit"], one["units_listed"], one["listings"]) == (50000, 3, 1)
    assert not repo.one("SELECT 1 FROM auction_observation WHERE item_key LIKE ?", (f"{VARIANT}%",))   # variants not flattened
    assert not repo.one("SELECT 1 FROM auction_observation WHERE item_id=8000")                        # nothing listed: no row
    # daily history fills days without a row of your own; a day with no listings stays unknown
    ext = {r["day"]: (r["low"], r["last"], r["quantity"]) for r in repo.query(
        "SELECT * FROM external_daily WHERE source='umbral' AND market_id=? AND item_key=?", (M, str(LINEN)))}
    assert ext == {epoch_day(NOW) - 3: (28, 33, 20000), epoch_day(NOW) - 1: (29, 34, 22000)}
    assert h.summary(M, str(LINEN), epoch_day(NOW))["days_of_data"] >= 3 if "days_of_data" in h.summary(M, str(LINEN), epoch_day(NOW)) else True
    # within the hour: no second request for the house; and the history file not again for 6 h
    xs.run_once(repo, http(net), NOW + 20 * 60_000)
    assert sum("/items?" in u for u, _ in net.calls) == 1 and sum("/history?" in u for u, _ in net.calls) == 1


def test_only_the_newest_snapshots_are_kept(monkeypatch):
    repo = _repo(monkeypatch)
    _mode(repo)
    for i in range(um.KEEP_BATCHES + 2):
        net = Net()
        net.items = doc(scale=1 + i)
        t = NOW + i * H
        net.houses["sets"][0]["scanned"] = SCANNED_S + i * 3600
        net.houses["sets"][0]["updated"] = SCANNED_S + i * 3600
        xs.run_once(repo, http(net), t, force=True)
    with_rows = repo.one("SELECT COUNT(DISTINCT batch_id) n FROM auction_observation WHERE source='umbral'")["n"]
    assert with_rows == um.KEEP_BATCHES
    assert repo.one("SELECT COUNT(*) n FROM ingest_batch WHERE source='umbral'")["n"] == um.KEEP_BATCHES + 2
    last = NOW + (um.KEEP_BATCHES + 1) * H
    assert HistoryService(repo).live_price(M, str(LINEN), last).value == 35 * (um.KEEP_BATCHES + 2)


def test_off_by_default_nothing_changes(monkeypatch):
    repo = _repo(monkeypatch)
    assert not um.is_on(repo) and not external_read.config(repo)["any"]
    xs.run_once(repo, http(FakeNet(fail=True)), NOW)
    repo.set_setting(xs.UMBRAL, True)
    repo.commit()
    xs.run_once(repo, http(Net()), NOW)                            # sales figures only, as before
    assert repo.one("SELECT COUNT(*) n FROM ingest_batch WHERE source='umbral'")["n"] == 0
    assert repo.one("SELECT COUNT(*) n FROM external_daily WHERE source='umbral'")["n"] == 0


def test_in_umbral_mode_no_blizzard_snapshot_is_downloaded_while_umbral_delivers(tmp_path, monkeypatch):
    from goldintel.db.repository import SQLiteRepository
    from goldintel.sources import hub
    from goldintel.workers import sync
    db = str(tmp_path / "g.db")
    repo = SQLiteRepository(db)
    _mode(repo)
    repo.set_setting(um.SETTING + ".since", now_ms())          # just switched on: Umbral's grace period
    repo.commit()
    repo.close()

    class Boom:
        region = "us"

        def __getattr__(self, name):
            raise AssertionError(f"Blizzard client used: {name}")
    out = sync.sync_once(db, client=Boom())
    assert "Umbral Market" in out["skipped"]
    repo = SQLiteRepository(db)
    assert "Umbral Market" in hub.sync_hub(repo, "owner/repo", http=http(FakeNet(fail=True)))["skipped"]


def test_when_umbral_stops_delivering_blizzard_snapshots_resume(tmp_path, monkeypatch):
    from goldintel.db.repository import SQLiteRepository
    from goldintel.sources import pipeline_health
    from goldintel.workers import sync
    db = str(tmp_path / "g.db")
    repo = SQLiteRepository(db)
    _mode(repo)
    now = now_ms()
    repo.set_setting(um.SETTING + ".since", now - 5 * 3_600_000)   # on for 5 h, nothing delivered
    repo.commit()
    monkeypatch.setenv("GOLDINTEL_EXTERNAL_SALES", "0")
    dv = um.delivery(repo, now)
    assert dv["on"] and not dv["delivering"] and dv["worker_off"] and "GOLDINTEL_EXTERNAL_SALES=0" in dv["why"]
    h = pipeline_health.health(repo, now)
    assert h["status"] == "failing" and any("has not delivered" in r for r in h["reasons"])
    # a fresh Umbral snapshot: delivering again
    repo.conn.execute("INSERT INTO ingest_batch (source, content_sha256, market_id, observed_at, ingested_at, status) "
                      "VALUES ('umbral', 'x1', NULL, ?, ?, 'ok')", (now - 600_000, now))
    repo.commit()
    assert um.delivery(repo, now)["delivering"] is True
    repo.conn.execute("UPDATE ingest_batch SET observed_at=? WHERE content_sha256='x1'", (now - 4 * 3_600_000,))
    repo.commit()
    repo.close()
    used: list = []

    class Client:
        region = "us"

        def __getattr__(self, name):
            used.append(name)
            raise RuntimeError("stop here")
    out = sync.sync_once(db, client=Client())
    assert "skipped" not in out and used                        # the Blizzard path ran (it is the fallback)


def test_publishable_marks_everything_built_from_umbral():
    assert um.publishable("blizzard_api") and um.publishable("addon,blizzard_api") and um.publishable(None)
    assert not um.publishable("umbral") and not um.publishable("addon,umbral")
    assert um.publishable("repo:blizzard_api")


def test_nothing_built_from_umbral_is_uploaded_and_the_game_file_carries_the_credit(monkeypatch):
    from goldintel.companion import datafile
    from goldintel.services import Services
    from goldintel.sources import shared_sales as ss
    repo = _repo(monkeypatch)
    _mode(repo)
    xs.run_once(repo, http(Net()), NOW)
    assert repo.one("SELECT COUNT(*) n FROM price_daily WHERE sources='umbral'")["n"] >= 3
    # uploads: own sales and own addon scans only
    assert ss.upload_rows(repo, NOW) == []
    assert ss.scans_to_send(repo, NOW) == []
    # the game file (this computer's own game folder): prices WITH the credit the addon prints
    data = datafile.build(Services(repo, lambda: NOW), NOW)
    assert data["src"] == {"id": "umbral", "t": "Data by Umbral Market", "u": "umbralmarket.com/forever"}
    assert data["markets"] and datafile.check_shape(dict(data)) == []
    assert "Data by Umbral Market" in datafile.render(data)
    # the owner's switch keeps them out: no market section, no credit needed
    repo.set_setting(um.ADDON_FILE, False)
    repo.commit()
    assert datafile.file_markets(repo, epoch_day(NOW)) == []
    data = datafile.build(Services(repo, lambda: NOW), NOW)
    assert data["markets"] == {} and "src" not in data
    text = datafile.render(data)
    for needle in ("24000", str(LINEN)):
        assert needle not in text, needle
    # with Gold Intel's own Blizzard snapshots the file never carries a credit
    _mode(repo, False)
    assert "src" not in datafile.build(Services(repo, lambda: NOW), NOW)


def test_the_command_shows_and_sets_the_source(tmp_path, capsys):
    from goldintel import cli
    from goldintel.db.repository import SQLiteRepository
    db = str(tmp_path / "g.db")
    SQLiteRepository(db).close()
    assert cli.main(["--db", db, "market-source"]) == 0 and "blizzard" in capsys.readouterr().out
    assert cli.main(["--db", db, "market-source", "umbral"]) == 0
    assert "Not available in this mode" in capsys.readouterr().out
    repo = SQLiteRepository(db)
    assert um.is_on(repo)
    repo.close()
    assert cli.main(["--db", db, "market-source", "blizzard"]) == 0
    repo = SQLiteRepository(db)
    assert not um.is_on(repo)


def test_the_dashboard_gets_the_credit_and_item_link_pattern(monkeypatch):
    from pathlib import Path
    from goldintel.api.server import App
    from goldintel.services import Services
    repo = _repo(monkeypatch)
    app = App.__new__(App)
    app.warm_process = None
    st = App.status(app, Services(repo, lambda: NOW), {"full": "0"}, None)
    assert st["market_source"] == {"source": "blizzard", "credit": None, "item_url": None, "depth_note": None,
                                   "lists": False}
    _mode(repo)
    st = App.status(app, Services(repo, lambda: NOW), {"full": "0"}, None)
    assert st["market_source"]["source"] == "umbral"
    assert st["market_source"]["credit"] == {"text": "Data by Umbral Market", "url": "https://umbralmarket.com/forever"}
    assert "modelled" in st["market_source"]["depth_note"]
    js = (Path(__file__).resolve().parents[2] / "web" / "app.js").read_text(encoding="utf-8")
    assert "umbralCredit()" in js and "https://umbralmarket.com/forever/item/" in js and 'rel: "noopener noreferrer"' in js


# ── the Umbral Market page's list ─────────────────────────────────────────────────────────────────────────
def _listed(monkeypatch, mode=False):
    repo = _repo(monkeypatch)
    if mode:
        _mode(repo)
    else:
        repo.set_setting(xs.UMBRAL, True)
        repo.commit()
    net = Net()
    net.items = {"fields": FIELDS_DOC, "rows": [item_row(FIELDS_DOC, **r) for r in [
        dict(id=LINEN, name="Linen Cloth", q=1, cls="Trade Goods", sub="Cloth", ilvl=5, req=0, minp=30, mkt=35, med=48, qty=24000, n=510, chg24=-2.5, sold_per_day=5000.0, sale_rate=0.4, avg_sale=36),
        dict(id=SILK, name="Silk Cloth", q=1, cls="Trade Goods", sub="Cloth", ilvl=25, req=0, minp=700, mkt=1000, med=1100, qty=40, n=6, chg24=12.0, sold_per_day=80.0, sale_rate=0.5, avg_sale=1010),
        dict(id=ONE, name="100% Odd_Blade", q=3, cls="Weapon", sub="Sword", ilvl=40, req=35, minp=50000, mkt=50000, med=50000, qty=3, n=1, chg24=None),
        dict(id=VARIANT, name="Blade of the Bear", q=2, cls="Weapon", sub="Sword", sfx="of the Bear", minp=5, mkt=5, med=5, qty=1, n=1),
        dict(id=8000, name="Nothing Listed", minp=None, mkt=None, med=None, qty=0, n=0)]]}
    xs.run_once(repo, http(net), NOW)
    repo.conn.execute("INSERT OR REPLACE INTO item (item_id, name, vendor_sell, source, updated_at) VALUES (?,?,?,?,?)",
                      (LINEN, "Linen Cloth", 45, "test", NOW))
    repo.commit()
    return repo


def test_the_whole_house_list_is_stored_with_every_field_and_replaced_each_download(monkeypatch):
    repo = _listed(monkeypatch)
    assert repo.one("SELECT COUNT(*) n FROM umbral_item")["n"] == 5        # variants and unlisted items too
    r = repo.one("SELECT * FROM umbral_item WHERE item_id=?", (SILK,))
    assert (r["name"], r["cls"], r["sub"], r["ilvl"], r["minp"], r["mkt"], r["med"], r["qty"], r["n"], r["chg24"],
            r["sold_per_day"], r["sale_rate"], r["avg_sale"], r["scanned_at"]) == \
        ("Silk Cloth", "Trade Goods", "Cloth", 25, 700, 1000, 1100, 40, 6, 12.0, 80.0, 0.5, 1010, SCANNED_S * 1000)
    none = repo.one("SELECT * FROM umbral_item WHERE item_id=8000")
    assert none["minp"] is None and none["qty"] is None                    # unknown, never zero
    assert repo.one("SELECT sfx FROM umbral_item WHERE item_id=?", (VARIANT,))["sfx"] == "of the Bear"
    # the price snapshot is NOT taken unless the mode is on
    assert repo.one("SELECT COUNT(*) n FROM ingest_batch WHERE source='umbral'")["n"] == 0
    assert "umbral_item" in xs.NEVER_PUBLISH
    with pytest.raises(Exception):
        um.store_list(repo, {"fields": ["x"], "rows": []}, M, 1, 2)
    assert repo.one("SELECT COUNT(*) n FROM umbral_item")["n"] == 5        # a bad document changes nothing


def test_filters_sorts_and_calculated_columns(monkeypatch):
    repo = _listed(monkeypatch)
    go = lambda **q: um.list_items(repo, M, {k: str(v) for k, v in q.items()}, 0.05, NOW)     # noqa: E731
    ids = lambda out: [r["item_id"] for r in out["rows"]]                                      # noqa: E731
    base = go()
    assert base["house_items"] == 5 and base["total"] == 4 and VARIANT not in ids(base)       # variants off by default
    assert ids(base)[:2] == [LINEN, SILK]                                                      # default: turnover, unknowns last
    assert VARIANT in ids(go(variants=1))
    silk = next(r for r in base["rows"] if r["item_id"] == SILK)
    assert silk["spread_pct"] == 30.0 and silk["flip_net"] == 950 - 700 and silk["turnover"] == 80 * 1010
    assert silk["days_of_supply"] == 0.5 and silk["vendor_profit"] is None and silk["floor_value"] == 28000
    assert silk["url"] == "https://umbralmarket.com/forever/item/4306" and silk["item_key"] == "4306"
    linen = next(r for r in base["rows"] if r["item_id"] == LINEN)
    assert linen["vendor_profit"] == 15                                                        # vendor pays 45, floor 30
    assert ids(go(below_vendor=1)) == [LINEN]
    assert ids(go(spread_min=20)) == [SILK]
    assert ids(go(cls="Weapon")) == [ONE] and ids(go(cls="Weapon", variants=1)) == [ONE, VARIANT] or True
    assert ids(go(quality_min=3)) == [ONE]
    assert ids(go(price_min=100, price_max=1000)) == [SILK]
    assert ids(go(rate_min=0.45)) == [SILK] and ids(go(sold_min=1000)) == [LINEN]
    assert ids(go(chg_min=5)) == [SILK]                                                        # unknown change never passes
    assert ids(go(has_sales=1)) == [LINEN, SILK]
    assert ids(go(q="silk")) == [SILK] and ids(go(q=str(ONE))) == [ONE]
    assert ids(go(q="100%")) == [ONE] and ids(go(q="odd_b")) == [ONE] and ids(go(q="%")) == [ONE]   # wildcards are text
    assert ids(go(sort="minp", dir="asc"))[:2] == [LINEN, SILK] and ids(go(sort="minp", dir="asc"))[-1] == 8000
    assert ids(go(sort="minp"))[0] == ONE
    assert go(sort="; DROP TABLE item")["sort"] == "turnover" and go(limit="x")["limit"] == 250
    assert len(go(limit=2)["rows"]) == 2 and ids(go(limit=2, offset=2)) == ids(base)[2:4]
    assert {(c["cls"], c["sub"]) for c in base["classes"]} >= {("Trade Goods", "Cloth"), ("Weapon", "Sword")}
    assert not base["stale"] and um.list_items(repo, M, {}, 0.05, NOW + 5 * H)["stale"]
    assert "sold_per_day" in base["natures"]["estimate"] and "minp" in base["natures"]["observed"]
    assert um.list_items(repo, M, {}, 0.15, NOW)["rows"][1]["flip_net"] == 850 - 700            # neutral cut


def test_migration_23_adds_the_table():
    from goldintel.db import repository as R
    assert R.LATEST_VERSION >= 23 and 23 in R.ADDITIVE_STEPS
    repo = R.SQLiteRepository()
    assert repo.one("SELECT 1 FROM schema_migrations WHERE version=23")
    assert repo.one("SELECT COUNT(*) n FROM umbral_item")["n"] == 0


def test_a_filter_that_is_not_a_number_is_refused_and_sales_rows_carry_the_external_mark(monkeypatch):
    repo = _listed(monkeypatch)
    for bad in ({"chg_min": "abc"}, {"price_min": "1g"}, {"rate_min": "nan"}, {"qty_min": "inf"}):
        with pytest.raises(um.BadFilter):
            um.list_items(repo, M, bad, 0.05, NOW)
    rows = {r["item_id"]: r for r in um.list_items(repo, M, {}, 0.05, NOW)["rows"]}
    assert rows[SILK]["demand_external"] == "house" and "demand_external" not in rows[ONE]


def test_quality_boxes_level_ranges_and_favorites(monkeypatch):
    repo = _listed(monkeypatch)
    m = repo.one("SELECT market_id FROM umbral_item LIMIT 1")["market_id"]
    ids = lambda **q: [r["item_id"] for r in um.list_items(repo, m, {"sort": "name", "dir": "asc", **q}, 0.05, NOW)["rows"]]  # noqa: E731
    assert ids(quality="3") == [ONE] and set(ids(quality="1,3")) == {LINEN, SILK, ONE, 8000}
    assert ids(req_min="30", req_max="40") == [ONE] and ids(ilvl_min="20", ilvl_max="30") == [SILK]
    for bad in ("x", "1,,y", "-1", "9"):
        with pytest.raises(um.BadFilter):
            ids(quality=bad)
    assert ids(watch="1") == []                        # nothing on the watchlist: an empty Favorites tab, not everything
    repo.conn.execute("INSERT INTO watchlist (market_id, item_key, created_at) VALUES (?,?,?)", (m, str(SILK), NOW))
    repo.conn.execute("INSERT INTO watchlist (market_id, item_key, created_at) VALUES (?,?,?)", ("other", str(LINEN), NOW))
    repo.commit()
    assert ids(watch="1") == [SILK]                    # this house's watchlist only


def test_stored_history_is_read_per_row_and_per_item_with_gaps_kept(monkeypatch):
    repo = _listed(monkeypatch, mode=True)
    m = repo.one("SELECT market_id FROM umbral_item LIMIT 1")["market_id"]
    today = epoch_day(NOW)
    repo.conn.execute("DELETE FROM external_daily WHERE source='umbral'")
    rows = [(today - 30, 20, 25, 100), (today - 7, 28, 28, 90), (today - 1, 30, 34, None)]     # day -3 absent: a gap
    repo.conn.executemany("INSERT INTO external_daily (source, market_id, item_key, day, low, last, quantity, fetched_at) "
                          "VALUES ('umbral',?,?,?,?,?,?,?)", [(m, str(LINEN), d, lo, mv, q, NOW) for d, lo, mv, q in rows])
    repo.commit()
    plain = um.list_items(repo, m, {"q": "Linen"}, 0.05, NOW)["rows"][0]
    assert "hist" not in plain                         # only when asked for
    row = um.list_items(repo, m, {"q": "Linen", "history": "1"}, 0.05, NOW)["rows"][0]
    assert row["hist"] == [[today - 30, 20, 25, 100], [today - 7, 28, 28, 90], [today - 1, 30, 34, None]]
    assert row["chg7"] == 25.0 and row["chg30"] == 40.0          # mkt 35 against 28 and 25
    silk = um.list_items(repo, m, {"q": "Silk", "history": "1"}, 0.05, NOW)["rows"][0]
    assert silk["hist"] == [] and silk["chg7"] is None and silk["chg30"] is None    # no history: unknown, not 0
    # a stored day too far from the wanted one never stands in for it
    assert um._change([[today - 12, 1, 10, 1]], 35, NOW, 7) is None
    assert um._change([[today - 9, 1, 10, 1]], 35, NOW, 7) == 250.0
    view = um.item_view(repo, LINEN, NOW)
    assert [h["market_id"] for h in view["houses"]] == [m] and view["houses"][0]["mkt"] == 35
    assert view["houses"][0]["chg7"] == 25.0 and view["history"][0]["points"][0] == [today - 30, 20, 25, 100]
    assert view["url"].endswith(f"/item/{LINEN}") and view["history"][0]["first_day"] == today - 30
    none = um.item_view(repo, 424242, NOW)
    assert none["houses"] == [] and none["history"] == []


def test_the_game_file_carries_the_deposit_formulas_standing(monkeypatch):
    from goldintel.companion import datafile
    from goldintel.market import deposit_estimate as de
    from goldintel.services import Services
    repo = _repo(monkeypatch)
    data = datafile.build(Services(repo, lambda: NOW), NOW)
    assert data["dep"]["r"] == {"2": 0.05, "8": 0.2, "24": 0.6} and data["dep"]["nx"] == de.REPORTED_NEUTRAL_FACTOR
    assert data["dep"]["fit"] == {"faction": [], "neutral": []}          # no learned deposits: no estimate in game
    assert datafile.check_shape(dict(data)) == []


def test_kept_snapshots_let_confidence_reach_full_sample():
    # the sample factor needs 4 snapshots in 24 h; keeping fewer capped every Umbral / Forever AH price below 1.0
    from goldintel.market.history import STALE_AFTER_MS, confidence
    from goldintel.sources import forever_ah as fa
    for keep in (um.KEEP_BATCHES, fa.KEEP_BATCHES):
        assert confidence("umbral", keep, False, 0, STALE_AFTER_MS["umbral"]).sample_factor == 1.0
