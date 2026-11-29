"""Per-house bulk reads (market/prefetch.py, GB-048 / GB-050) change how many statements a page or the in-game data
file costs, never what they say: every page's JSON, the rendered data file and each item analysis are identical
with and without them. SYNTHETIC data: tools/make_sample_db.py, plus future rows, a variant and an item with
no listings to reach the fallbacks."""
from __future__ import annotations

import dataclasses
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

from make_sample_db import build  # noqa: E402

from goldintel import services as S  # noqa: E402
from goldintel.api.server import App  # noqa: E402
from goldintel.companion import datafile  # noqa: E402
from goldintel.db.repository import SQLiteRepository, now_ms  # noqa: E402
from goldintel.market import analysis, prefetch  # noqa: E402

HORDE = "forever.us.pvp.horde"
NOW = [0]
PAGES = [
    ("/api/overview", {}), ("/api/briefing", {}), ("/api/items", {"q": ""}), ("/api/flips", {}),
    ("/api/flips", {"short": "1"}), ("/api/cross-ah", {}), ("/api/cross-ah", {"capital": "5000000"}),
    ("/api/crafting", {}), ("/api/crafting", {"budget": "500000"}), ("/api/signals/shortage", {}),
    ("/api/signals/dips", {}), ("/api/leveling", {}), ("/api/shuffles", {}), ("/api/vendor-flips", {}),
]


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    p = build(str(tmp_path_factory.mktemp("pf") / "sample.db"))
    NOW[0] = now_ms()
    repo = SQLiteRepository(p)
    # an observation slightly in the future (allowed by the import skew) and one item never listed
    b = repo.one("SELECT batch_id, source FROM ingest_batch WHERE market_id=? ORDER BY observed_at DESC LIMIT 1", (HORDE,))
    repo.conn.execute("INSERT INTO auction_observation (batch_id, source, market_id, item_key, item_id, auction_ref, "
                      "quantity, unit_buyout, listing_count, observed_at, confidence) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                      (b["batch_id"], b["source"], HORDE, "9000006", 9000006, "future-1", 3, 1500, 1, NOW[0] + 120_000, 0.9))
    repo.commit()
    from goldintel.sources import catalog_fetch
    S.Services(repo, clock=lambda: NOW[0]).crafting(HORDE, catalog=True)
    catalog_fetch.wait(p, 30)
    repo.close()
    return p


def _both(fn):
    """fn() with the bulk reads off, then on (each from cold memos)."""
    out = []
    for on in (False, True):
        prefetch.ENABLED[0] = on
        S.bump_settings_epoch()
        analysis.invalidate()
        try:
            out.append(fn())
        finally:
            prefetch.ENABLED[0] = True
    return out


def test_pages_are_identical_with_and_without_bulk_reads(sample):
    app = App(sample, clock=lambda: NOW[0])
    for path, q in PAGES:
        app.dispatch("GET", path, {"market": HORDE, **q}, b"")      # side effects settle first (alerts)

    def pages():
        out = {}
        for path, q in PAGES:
            app._cache.clear()
            out[(path, tuple(q.items()))] = json.dumps(app.dispatch("GET", path, {"market": HORDE, **q}, b""),
                                                       sort_keys=True, default=str)
        return out
    off, on = _both(pages)
    assert off.keys() == on.keys()
    for k in off:
        assert off[k] == on[k], k


def test_the_data_file_is_identical_and_costs_far_fewer_statements(sample):
    repo = SQLiteRepository(sample)
    n = [0]
    repo.conn.set_trace_callback(lambda q: n.__setitem__(0, n[0] + 1))

    def one():
        n[0] = 0
        text = datafile.render(datafile.build(S.Services(repo, clock=lambda: NOW[0]), NOW[0]))
        return text, n[0]
    (off, n_off), (on, n_on) = _both(one)
    assert off == on
    assert n_on < 0.6 * n_off, (n_off, n_on)


def test_every_item_analysis_is_identical(sample):
    repo = SQLiteRepository(sample)
    keys = [r["item_key"] for r in repo.query("SELECT DISTINCT item_key FROM price_daily WHERE market_id=?", (HORDE,))]
    keys += ["9999999", "9000006"]                           # never seen; has a row in the future
    svc = S.Services(repo, clock=lambda: NOW[0])

    def analyses():
        return [dataclasses.asdict(analysis._analyse_item(repo, svc.h, HORDE, k, NOW[0])) for k in keys]
    off = analyses()
    with prefetch.scope(repo, HORDE, keys, NOW[0]):
        on = analyses()
        later = [dataclasses.asdict(analysis._analyse_item(repo, svc.h, HORDE, k, NOW[0] + 5)) for k in keys]
    assert on == off
    assert later == [dataclasses.asdict(analysis._analyse_item(repo, svc.h, HORDE, k, NOW[0] + 5)) for k in keys]
    assert "_prefetch" not in repo.__dict__ or not repo.__dict__["_prefetch"]
