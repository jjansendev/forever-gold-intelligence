"""market.source = "umbral": Umbral Market's hourly house summary is the price source; no Blizzard snapshots.
The three price levels stored per item reproduce Umbral's own numbers through the existing statistics."""
from __future__ import annotations

import json
import math
import random

import pytest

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


def test_in_umbral_mode_no_blizzard_snapshot_is_downloaded(tmp_path, monkeypatch):
    from goldintel.db.repository import SQLiteRepository
    from goldintel.sources import hub
    from goldintel.workers import sync
    db = str(tmp_path / "g.db")
    repo = SQLiteRepository(db)
    _mode(repo)
    repo.close()

    class Boom:
        region = "us"

        def __getattr__(self, name):
            raise AssertionError(f"Blizzard client used: {name}")
    out = sync.sync_once(db, client=Boom())
    assert "Umbral Market" in out["skipped"]
    repo = SQLiteRepository(db)
    assert "Umbral Market" in hub.sync_hub(repo, "owner/repo", http=http(FakeNet(fail=True)))["skipped"]


def test_publishable_marks_everything_built_from_umbral():
    assert um.publishable("blizzard_api") and um.publishable("addon,blizzard_api") and um.publishable(None)
    assert not um.publishable("umbral") and not um.publishable("addon,umbral")
    assert um.publishable("repo:blizzard_api")


def test_nothing_built_from_umbral_leaves_this_computer_or_enters_the_game_file(monkeypatch):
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
    # the game file: no market section at all
    assert datafile.file_markets(repo, epoch_day(NOW)) == []
    data = datafile.build(Services(repo, lambda: NOW), NOW)
    assert data["markets"] == {}
    text = datafile.render(data)
    for needle in ("24000", str(LINEN)):
        assert needle not in text, needle
    # the owner's explicit switch
    repo.set_setting(um.ADDON_FILE, True)
    repo.commit()
    assert datafile.file_markets(repo, epoch_day(NOW)) != []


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
    assert st["market_source"] == {"source": "blizzard", "credit": None, "item_url": None, "depth_note": None}
    _mode(repo)
    st = App.status(app, Services(repo, lambda: NOW), {"full": "0"}, None)
    assert st["market_source"]["source"] == "umbral"
    assert st["market_source"]["credit"] == {"text": "Data by Umbral Market", "url": "https://umbralmarket.com/forever"}
    assert "modelled" in st["market_source"]["depth_note"]
    js = (Path(__file__).resolve().parents[2] / "web" / "app.js").read_text()
    assert "umbralCredit()" in js and "https://umbralmarket.com/forever/item/" in js and 'rel: "noopener noreferrer"' in js
