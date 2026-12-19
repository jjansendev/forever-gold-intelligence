"""Third-party auction sales (sources/external_sales.py; market/demand.py and market/expiry.py read-time layers;
docs/EXTERNAL_SALES.md). TSM rows are the real sample rows of the public file (2026-12-11); Umbral payloads are
SYNTHETIC in the documented shape. Item ids 98xxxxx and all demand rows are synthetic. No network: a fake transport."""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

from goldintel.db.repository import LATEST_VERSION, SQLiteRepository
from goldintel.market import demand as dm
from goldintel.market.demand import add_rows
from goldintel.market.expiry import MIN_OUTCOMES, DepositRisk
from goldintel.market.history import epoch_day
from goldintel.market.lifecycle import FIELDS
from goldintel.markets import canonical_market as cm
from goldintel.sources import external_sales as xs
from goldintel.sources import external_sales_view as xv
from goldintel.sources import shared_sales as ss
from goldintel.sources.http import HttpClient, Response

NOW = 1_795_000_000_000
H = 3_600_000
DAY = 86_400_000
TODAY = epoch_day(NOW)
HERE = cm("us", "pvp", "horde")
M = HERE.market_id
GOOD, POOR, NONE, REGION_ONLY = "9820001", "9820002", "9820003", "9820004"
ROOT = Path(__file__).resolve().parents[2]

TSM_CSV = (
    "itemId,name,marketValue,historical,avgSalePrice,saleRate,soldPerDay,updatedAt\n"
    "647,Destiny,4007845,3757450,3512121,0.327,2.126,2026-12-11T08:25:52Z\n"
    "711,Tattered Cloth Gloves,1874,1898,1691,0.249,0.498,2026-12-11T08:25:52Z\n"
    "727,Notched Shortsword,380,326,322,0.44,20.9,2026-12-11T08:25:52Z\n"
)
SCANNED_S = NOW // 1000 - 1800
FIELDS_DOC = ["id", "bkey", "sfx", "name", "q", "icon", "cls", "sub", "ilvl", "req", "minp", "mkt", "med", "qty", "n",
              "chg24", "inv", "sold_per_day", "sale_rate", "avg_sale"]


def houses_doc(scanned=SCANNED_S, empty=False):
    return {"sets": [
        {"set": "A", "label": "PvP", "ruleset": "pvp", "houses": {"alliance": 110, "horde": 113, "neutral": 116},
         "listings": 100, "n_items": 3, "empty": empty, "updated": scanned - 600, "scanned": scanned},
        {"set": "C", "label": "C", "ruleset": "normal", "houses": {"alliance": 130, "horde": 131, "neutral": 132},
         "listings": 0, "n_items": 0, "empty": True, "updated": scanned, "scanned": scanned}],
        "default_set": "A", "credit": "TSM", "home": "https://umbralmarket.com/forever",
        "attribution": "Data by Umbral Market", "terms": "see site"}


def item_row(fields, **v):
    base = {"id": None, "bkey": None, "sfx": None, "name": "x", "q": 1, "icon": "i", "cls": 0, "sub": 0, "ilvl": 1,
            "req": 1, "minp": 100, "mkt": 120, "med": 110, "qty": 5, "n": 2, "chg24": 0, "inv": 0,
            "sold_per_day": None, "sale_rate": None, "avg_sale": None}
    base.update(v)
    return [base[f] for f in fields]


def items_doc(rows=None, fields=None):
    f = fields or FIELDS_DOC
    rows = rows if rows is not None else [
        dict(id=int(GOOD), sold_per_day=6.0, sale_rate=0.3, avg_sale=900, mkt=1000),
        dict(id=int(POOR), sold_per_day=3.0, sale_rate=0.2, avg_sale=500, mkt=550),
        dict(id=int(NONE), sold_per_day=2.0, sale_rate=0.25, avg_sale=700, mkt=800, name="Hammer, of Tests")]
    return {"fields": f, "rows": [item_row(f, **r) for r in rows], "credit": "TSM",
            "item_url": "https://umbralmarket.com/forever/item/{id}", "attribution": "Data by Umbral Market"}


class FakeNet:
    """Answers by URL; records (url, headers). `fail` makes any request an error (proves no network)."""

    def __init__(self, fail=False):
        self.calls: list[tuple[str, dict]] = []
        self.fail = fail
        self.houses = houses_doc()
        self.items = items_doc()
        self.csv = TSM_CSV
        self.status: dict[str, tuple[int, dict]] = {}

    def __call__(self, method, url, headers, body, timeout):
        assert not self.fail, f"no request expected, got {url}"
        self.calls.append((url, dict(headers)))
        for frag, (code, hdr) in self.status.items():
            if frag in url:
                return Response(code, b"", hdr)
        if "/houses" in url:
            return Response(200, json.dumps(self.houses).encode())
        if "/items?" in url:
            return Response(200, json.dumps(self.items).encode())
        if url.endswith("items.csv"):
            if headers.get("If-None-Match") == '"v1"':
                return Response(304, b"", {})
            return Response(200, self.csv.encode(), {"etag": '"v1"'})
        return Response(404, b"")


def http(net):
    return HttpClient(net, retries=0, sleep=lambda s: None, max_wait_s=30)


def _repo(monkeypatch=None):
    repo = SQLiteRepository()
    repo.upsert_market(HERE)
    repo.add_market_alias("blizzard", "us:house:113", M, verified=True)
    repo.commit()
    if monkeypatch is not None:
        monkeypatch.setattr("goldintel.sources.own_sync.own_markets", lambda r, ruleset=None: [M])
    return repo


def _on(repo, umbral=True, tsm=False, demand=None):
    repo.set_setting(xs.UMBRAL, umbral)
    repo.set_setting(xs.TSM, tsm)
    if demand is not None:
        repo.set_setting(xs.DEMAND, demand)


def _demand_day(repo, key, day, sold, *, hours=24, gap_h=1, partial=0):
    row = dict.fromkeys(FIELDS, 0)
    pairs = max(1, hours // gap_h)
    row.update(sales_est=float(sold), sales_lo=partial, sales_hi=sold, partial=partial, early=sold - partial,
               ambiguous=0, events=max(1, sold - partial) + (1 if partial else 0), span_ms=hours * H, pairs=pairs,
               rough_pairs=pairs if gap_h > 2 else 0, max_gap_ms=gap_h * H, sold_value=sold * 1000)
    add_rows(repo, M, day, "own", {key: [row[f] for f in FIELDS]}, replace=True)


def _fixture(repo):
    for d in range(6, -1, -1):
        _demand_day(repo, GOOD, TODAY - d, 20)            # hourly, a week: good
    _demand_day(repo, POOR, TODAY - 1, 1, hours=2, gap_h=2)   # 2 h of snapshots: poor
    _demand_day(repo, REGION_ONLY, TODAY - 1, 40)
    for d in range(6, -1, -1):
        _demand_day(repo, REGION_ONLY, TODAY - d, 40)
    repo.commit()


def _put(repo, source, scope, area, rows: dict, updated=NOW - H):
    xs.store(repo, source, scope, area, {k: v for k, v in rows.items()}, updated, NOW)


def _numbers(d):
    return None if d is None else {k: d.get(k) for k in ("units_per_day", "lo80", "hi80", "sizing_per_day", "label",
                                                         "mean_per_day", "prior_only", "method")}


# ── parsing and validation ─────────────────────────────────────────────────────────────────────────────────
def test_tsm_csv_by_header_names_with_commas_in_names():
    rows, rep, upd = xs.parse_tsm_csv(TSM_CSV)
    assert rows["647"] == (2.126, 0.327, 3512121, 4007845, 3757450)
    assert rows["711"] == (0.498, 0.249, 1691, 1874, 1898)
    assert rows["727"] == (20.9, 0.44, 322, 380, 326)
    assert upd == int(datetime(2026, 12, 11, 8, 25, 52, tzinfo=timezone.utc).timestamp() * 1000)
    assert rep["bad"] == 0 and rep["stored"] == 3
    # columns in another order and a name with commas (quoted): parsed by NAME, not by position
    shuffled = ('updatedAt,soldPerDay,itemId,saleRate,name,historical,avgSalePrice,marketValue\n'
                '2026-12-11T08:25:52Z,2.126,647,0.327,"Destiny, the Blade, of Tests",3757450,3512121,4007845\n')
    rows2, rep2, _ = xs.parse_tsm_csv(shuffled)
    assert rows2["647"] == rows["647"] and rep2["bad"] == 0


def test_umbral_items_by_field_names_variants_never_flattened():
    shuffled = list(reversed(FIELDS_DOC))
    doc = items_doc([dict(id=647, sold_per_day=2.5, sale_rate=0.3, avg_sale=111, mkt=222),
                     dict(id=648, sfx=1234, sold_per_day=9.0),                      # a suffix variant: skipped
                     dict(id=649, bkey="649", sold_per_day=1.0),                    # two suffix-less rows: the plain
                     dict(id=649, bkey="649:bonus", sold_per_day=5.0),              # key is the base item
                     dict(id=650, bkey="650:a", sold_per_day=1.0), dict(id=650, bkey="650:b", sold_per_day=2.0),
                     dict(id=651)], shuffled)                                       # no sales figure: not kept
    rows, rep = xs.parse_umbral_items(doc)
    assert rows["647"] == (2.5, 0.3, 111, 222, None)
    assert rows["649"][0] == 1.0 and "648" not in rows and "650" not in rows and "651" not in rows
    assert rep["variants_skipped"] == 1 and rep["ambiguous_skipped"] == 2 and rep["empty"] == 1


@pytest.mark.parametrize("doc,why", [
    ({"rows": []}, "fields"),
    ({"fields": [f for f in FIELDS_DOC if f != "sold_per_day"], "rows": []}, "sold_per_day"),
    ([1, 2], "object"),
    ({"fields": FIELDS_DOC, "rows": [["short"]] * 3 + [item_row(FIELDS_DOC, id=1, sold_per_day=1)] * 7}, "invalid"),
    ({"fields": FIELDS_DOC, "rows": [item_row(FIELDS_DOC, id=i, sold_per_day=-1) for i in range(1, 5)]}, "invalid"),
])
def test_malformed_umbral_documents_are_refused_whole(doc, why):
    with pytest.raises(xs.Refused, match=why):
        xs.parse_umbral_items(doc)


def test_a_few_bad_rows_are_counted_not_fatal():
    rows = [dict(id=9800000 + i, sold_per_day=1.0) for i in range(1, 31)] + [dict(id=9800100, sale_rate=1.7)]
    out, rep = xs.parse_umbral_items(items_doc(rows))
    assert len(out) == 30 and rep["bad"] == 1 and rep["bad_examples"]


@pytest.mark.parametrize("text,why", [
    ("", "empty"),
    ("itemId,name,marketValue\n1,a,2\n", "missing"),
    ("itemId,name,marketValue,historical,avgSalePrice,saleRate,soldPerDay,updatedAt\n"
     "1,a,1,1,1,0.1,1,not-a-time\n", "invalid"),
    ("itemId,name,marketValue,historical,avgSalePrice,saleRate,soldPerDay,updatedAt\n"
     + "x,a,1,1,1,0.1,1,2026-12-11T08:25:52Z\n" * 5, "invalid"),
])
def test_malformed_tsm_files_are_refused_whole(text, why):
    with pytest.raises(xs.Refused, match=why):
        xs.parse_tsm_csv(text)


def test_houses_index_is_validated():
    hs = xs.parse_houses(houses_doc(), "us")
    assert hs[113]["set"] == "A" and hs[113]["faction"] == "horde" and hs[113]["scanned_ms"] == SCANNED_S * 1000
    with pytest.raises(xs.Refused):
        xs.parse_houses({"sets": [{"set": "Z", "houses": {}}]}, "us")
    with pytest.raises(xs.Refused):
        xs.parse_houses({"sets": [{"set": "A", "houses": {"horde": "abc"}}]}, "us")


# ── opt-in: off means no request and no number changes ─────────────────────────────────────────────────────
def test_default_off_makes_no_request_and_changes_no_number(monkeypatch):
    repo = _repo(monkeypatch)
    _fixture(repo)
    before = {k: _numbers(dm.estimate(repo, M, k, NOW)) for k in (GOOD, POOR, NONE)}
    # figures stored by an earlier session: still nothing changes while the sources are off
    _put(repo, "umbral", "house", "us:house:113", {GOOD: (6.0, 0.3, 900, 1000, None), POOR: (3.0, .2, 1, 1, None),
                                                   NONE: (2.0, .2, 1, 1, None)})
    net = FakeNet(fail=True)
    out = xs.run_once(repo, http(net), NOW)
    assert out == {"umbral": {"state": "off"}, "tsm": {"state": "off"}, "foreverah": {"state": "off"}} and net.calls == []
    after = {k: dm.estimate(repo, M, k, NOW) for k in (GOOD, POOR, NONE)}
    assert {k: _numbers(v) for k, v in after.items()} == before
    assert all("external" not in (v or {}) for v in after.values())
    assert dm.estimate_market(repo, M, NOW) == dm.estimate_market(repo, M, NOW, external=False)
    assert xs.config(repo)["demand"] is False
    assert DepositRisk(repo, NOW).p_sell(M, int(NONE), 1, None)["p"] is None


# ── sync ───────────────────────────────────────────────────────────────────────────────────────────────────
def test_umbral_sync_per_house_hourly_with_user_agent(monkeypatch):
    repo = _repo(monkeypatch)
    _on(repo)
    net = FakeNet()
    r = xs.run_once(repo, http(net), NOW)
    assert r["umbral"]["state"] == "ok" and r["umbral"]["fetched"][0]["stored"] == 3
    urls = [u for u, _ in net.calls]
    assert urls[0].startswith(xs.UMBRAL_BASE + "/houses?region=us")
    assert "set=A" in urls[1] and "faction=horde" in urls[1] and "region=us" in urls[1]
    ua = net.calls[1][1]["User-Agent"]
    assert re.match(r"^GoldIntel/\S+ \(\+https://github\.com/jjansendev/forever-gold-intelligence\)$", ua)
    row = repo.one("SELECT * FROM external_sales WHERE item_key=?", (NONE,))
    assert row["area"] == "us:house:113" and row["scope"] == "house" and row["sold_per_day"] == 2.0
    assert row["source_updated_at"] == SCANNED_S * 1000 and row["day"] == SCANNED_S * 1000 // DAY
    assert repo.get_setting(xs.ATTR["umbral"])["item_url"].endswith("{id}")
    assert xs.item_link(repo, 647) == "https://umbralmarket.com/forever/item/647"
    # within the hour: never asked again, even forced (terms: one request per house an hour)
    net.calls.clear()
    xs.run_once(repo, http(net), NOW + 10 * 60_000, force=True)
    assert not [u for u, _ in net.calls if "/items?" in u]
    # an hour later with no new data at Umbral: the index is read, the house is not
    net.calls.clear()
    xs.run_once(repo, http(net), NOW + 2 * H)
    assert [u for u, _ in net.calls if "/houses" in u] and not [u for u, _ in net.calls if "/items?" in u]
    net.houses = houses_doc(scanned=SCANNED_S + 3600)
    net.calls.clear()
    xs.run_once(repo, http(net), NOW + 3 * H)
    assert [u for u, _ in net.calls if "/items?" in u]


def test_umbral_new_scan_picked_up_within_minutes_but_never_twice_an_hour(monkeypatch):
    # Umbral rescans often; the index (one small request per region) is read every 5 minutes, so a new scan is
    # downloaded at the first tick after the house's hourly limit has passed, not up to half an hour later
    assert xs.UMBRAL_INDEX_EVERY_MS == 5 * 60_000 and xs.WORKER_EVERY_S == 300
    repo = _repo(monkeypatch)
    _on(repo)
    net = FakeNet()
    xs.run_once(repo, http(net), NOW)
    items = lambda: [u for u, _ in net.calls if "/items?" in u]       # noqa: E731
    index = lambda: [u for u, _ in net.calls if "/houses" in u]       # noqa: E731
    # 4 minutes on: the index is still fresh, nothing is asked
    net.calls.clear()
    xs.run_once(repo, http(net), NOW + 4 * 60_000)
    assert net.calls == []
    # a new scan at Umbral 20 minutes on: the index is read, but the house waits for its hour (terms)
    net.houses = houses_doc(scanned=SCANNED_S + 1200)
    net.calls.clear()
    xs.run_once(repo, http(net), NOW + 20 * 60_000)
    assert index() and not items()
    # the first 5-minute tick after the hour downloads it
    net.calls.clear()
    xs.run_once(repo, http(net), NOW + H + 5 * 60_000)
    assert len(items()) == 1
    assert xs.status(repo, NOW + H + 5 * 60_000)["sources"]["umbral"]["cadence"].startswith("index checked every 5 minutes")


def test_umbral_rate_limit_stops_requests_and_shows_in_data_health(monkeypatch):
    from goldintel.sources.pipeline_health import health
    repo = _repo(monkeypatch)
    _on(repo)
    net = FakeNet()
    net.status["/houses"] = (429, {"retry-after": "900"})
    r = xs.run_once(repo, http(net), NOW)
    assert r["umbral"]["state"] == "rate_limited" and len(net.calls) == 1
    net.calls.clear()
    assert xs.run_once(repo, http(net), NOW + 60_000)["umbral"]["state"] == "rate_limited" and net.calls == []
    h = health(repo, NOW + 60_000)["external_sales"]
    assert h["status"] == "degraded" and h["failures"][-1]["cls"] == "rate_limited"
    assert any("rate limited" in x for x in h["reasons"])


def test_refused_document_stores_nothing_and_is_reported(monkeypatch):
    repo = _repo(monkeypatch)
    _on(repo)
    net = FakeNet()
    net.items = {"fields": ["id", "name"], "rows": [[1, "a"]]}
    r = xs.run_once(repo, http(net), NOW)
    assert r["umbral"]["state"] == "failed" and repo.one("SELECT COUNT(*) n FROM external_sales")["n"] == 0
    st = xs.status(repo, NOW)["sources"]["umbral"]
    assert st["state"] == "failing" and st["failing"] == ["us:house:113"]
    assert repo.get_setting(xs.FAILURES)[-1]["cls"] == "refused"


def test_tsm_sync_daily_conditional_and_no_realm_guessing(monkeypatch):
    repo = _repo(monkeypatch)
    _on(repo, umbral=False, tsm=True)
    net = FakeNet()
    assert xs.run_once(repo, http(net), NOW)["tsm"]["state"] == "ok"
    assert [u for u, _ in net.calls] == [xs.TSM_BASE + "/us/region/items.csv"]       # region only: no realm guess
    assert repo.one("SELECT sold_per_day FROM external_sales WHERE source='tsm' AND area='us' AND item_key='727'")["sold_per_day"] == 20.9
    net.calls.clear()
    xs.run_once(repo, http(net), NOW + 6 * H, force=True)
    assert net.calls == []                                                           # at most once a day
    xs.run_once(repo, http(net), NOW + 25 * H)
    assert net.calls[0][1].get("If-None-Match") == '"v1"'                           # conditional, answered 304
    assert xs.status(repo, NOW + 25 * H)["sources"]["tsm"]["state"] == "ok"
    repo.set_setting(xs.REALM_SLUG, "some-realm")
    net.calls.clear()
    xs.run_once(repo, http(net), NOW + 50 * H)
    assert xs.TSM_BASE + "/us/realm/some-realm/items.csv" in [u for u, _ in net.calls]


# ── demand layering ────────────────────────────────────────────────────────────────────────────────────────
def _layer_repo(monkeypatch, **on):
    repo = _repo(monkeypatch)
    _fixture(repo)
    _put(repo, "umbral", "house", "us:house:113", {GOOD: (6.0, 0.3, 900, 1000, None), POOR: (3.0, 0.2, 500, 550, None),
                                                   NONE: (2.0, 0.25, 700, 800, None)})
    _put(repo, "tsm", "region", "us", {REGION_ONLY: (4.0, 0.5, 100, 100, 100), GOOD: (19.0, 0.3, 1, 1, 1)})
    return repo


def test_good_own_estimate_takes_the_house_figure_only_as_a_weak_prior(monkeypatch):
    repo = _layer_repo(monkeypatch)
    own = dm.estimate(repo, M, GOOD, NOW, external=False)
    _on(repo, tsm=True)
    d = dm.estimate(repo, M, GOOD, NOW)
    assert own["label"] == "good" and d["label"] == "good" and d["method"] == "lifecycle_v2"
    assert d["external_use"]["mode"] == "prior" and d["external_use"]["prior_days"] == dm.EXTERNAL_PRIOR_DAYS
    assert d["before_external"]["units_per_day"] == own["units_per_day"]
    # pulled toward 6/day, but by little: a week of hourly snapshots outweighs 6 h of prior
    assert 6.0 < d["units_per_day"] < own["units_per_day"]
    assert (own["units_per_day"] - d["units_per_day"]) / (own["units_per_day"] - 6.0) < 0.1
    assert d["external_use"]["weight"] < 0.1
    assert {c["code"] for c in d["caveats"]} >= {"external_prior", "includes_cancels"}
    assert d["external"]["credits"] == [xs.CREDITS["umbral"], xs.CREDITS["tsm"]]
    assert "weak prior" in dm.explain(d)
    assert "_post" not in d


def test_poor_or_missing_own_estimate_uses_the_house_figure(monkeypatch):
    repo = _layer_repo(monkeypatch)
    own = dm.estimate(repo, M, POOR, NOW, external=False)
    assert own["label"] == "poor" and dm.estimate(repo, M, NONE, NOW, external=False) is None
    _on(repo)
    d = dm.estimate(repo, M, POOR, NOW)
    assert d["method"] == "external_house" and d["label"] == "poor" and d["units_per_day"] == 3.0
    assert (d["lo80"], d["hi80"], d["sizing_per_day"]) == (1.5, 6.0, 1.5)
    assert d["before_external"]["units_per_day"] == own["units_per_day"]
    assert d["external_use"]["basis"] == "external: TSM via Umbral (house)"
    assert d["caveats"][0]["code"] == "external_house" and "assumed" in d["caveats"][0]["text"].lower()
    n = dm.estimate(repo, M, NONE, NOW)
    assert n["method"] == "external_house" and n["units_per_day"] == 2.0 and n["prior_only"] is False
    assert "TSM" in dm.explain(n) and "missing" in dm.explain(n)
    assert dm.level(n) == "low"
    est = dm.estimate_market(repo, M, NOW, keys={GOOD, POOR, NONE})
    assert est[NONE]["method"] == "external_house" and est[POOR]["method"] == "external_house"
    assert dm.estimate_market(repo, M, NOW, keys={NONE}, external=False) == {}


def test_region_figures_never_set_a_house_rate_they_only_flag(monkeypatch):
    repo = _layer_repo(monkeypatch)
    own = _numbers(dm.estimate(repo, M, REGION_ONLY, NOW, external=False))
    _on(repo, umbral=False, tsm=True)
    d = dm.estimate(repo, M, REGION_ONLY, NOW)
    assert _numbers(d) == own                                                  # no number moved
    assert d["external_check"]["flag"] is True and d["external_check"]["ratio"] >= dm.EXTERNAL_DISAGREE
    assert "external_disagrees" in {c["code"] for c in d["caveats"]}
    # a region figure for an item without an own estimate creates nothing
    assert dm.estimate(repo, M, "9820099", NOW) is None
    g = dm.estimate(repo, M, GOOD, NOW)
    assert g["external_check"]["flag"] is False and "external_use" not in g


def test_own_measured_sales_stay_authoritative(monkeypatch):
    repo = _layer_repo(monkeypatch)
    # players who share their sales sold 10 a day of the item: the floor is applied after the external figure
    repo.conn.executemany("INSERT INTO community_sales VALUES (?,?,?,?,?,?,?,?,?)",
                          [(M, NONE, TODAY - d, 2, 10 * 1, 100, 90, 110, NOW) for d in range(14)])
    repo.commit()
    _on(repo)
    d = dm.estimate(repo, M, NONE, NOW)
    floor = d["shared_floor"]["per_day"]
    assert floor > 2.0 and d["units_per_day"] == floor and d["lo80"] == floor and d["sizing_per_day"] >= floor


def test_demand_external_off_attaches_but_changes_nothing(monkeypatch):
    repo = _layer_repo(monkeypatch)
    own = {k: _numbers(dm.estimate(repo, M, k, NOW, external=False)) for k in (GOOD, POOR, NONE, REGION_ONLY)}
    _on(repo, tsm=True, demand=False)
    got = {k: dm.estimate(repo, M, k, NOW) for k in (GOOD, POOR, NONE, REGION_ONLY)}
    assert {k: _numbers(v) for k, v in got.items()} == own
    assert got[GOOD]["external"]["figures"][0]["sold_per_day"] == 6.0
    assert all("external_use" not in (v or {}) and "external_check" not in (v or {}) for v in got.values())


# ── expiry: the region sale rate ───────────────────────────────────────────────────────────────────────────
def test_sale_rate_evidence_only_where_own_auctions_say_nothing(monkeypatch):
    repo = _layer_repo(monkeypatch)
    _on(repo, tsm=True)
    dr = DepositRisk(repo, NOW)
    p = dr.p_sell(M, int(REGION_ONLY), 2, None)
    assert p["p"] == 0.5 and p["source"] == "external_region" and "region" in p["basis"]
    st = dr.sell_through(M, int(REGION_ONLY), 2, None)
    assert st["source"] == "external_region" and st["fraction"] == round(1 - 0.5 ** 3, 4)
    f = dr.p_sell(M, int(GOOD), 2, dm.estimate(repo, M, GOOD, NOW))
    assert f["source"] == "formula" and f["p_external"]["sale_rate"] == 0.3        # attached, formula unchanged
    # your own auctions measure it: never replaced
    for i in range(MIN_OUTCOMES):
        repo.conn.execute("INSERT INTO own_auction_track (auction_id, character_id, house, market_id, item_id, quantity, "
                          "buyout, first_seen, last_seen, outcome, outcome_at, snap_class, updated_at) "
                          "VALUES (?,1,'f',?,?,1,100,?,?,?,?,'near',0)",
                          (500 + i, M, int(REGION_ONLY), NOW - H, NOW - H, "sold" if i < 2 else "expired", NOW - H))
    repo.commit()
    m = DepositRisk(repo, NOW).p_sell(M, int(REGION_ONLY), 2, None)
    assert m["source"] == "your auctions" and m["p"] == 0.2
    repo.set_setting(xs.DEMAND, False)
    assert DepositRisk(repo, NOW).p_sell(M, int(NONE), 2, None)["p"] is None


# ── the diagnostic ─────────────────────────────────────────────────────────────────────────────────────────
def test_check_compares_own_with_house_figures(monkeypatch):
    repo = _repo(monkeypatch)
    rows = {}
    for i in range(40):
        k = str(9830000 + i)
        for d in range(6, -1, -1):
            _demand_day(repo, k, TODAY - d, 5 + i)
        rows[k] = ((5 + i) / 2.0, 0.3, 100, 100, None)        # TSM records half of what Gold Intel reads
    repo.commit()
    _put(repo, "umbral", "house", "us:house:113", rows)
    assert xv.check(repo, M, NOW)["state"] == "off"
    _on(repo)
    c = xv.check(repo, M, NOW)
    a = c["stats"]["all"]
    assert c["state"] == "ok" and a["n"] == 40 and 1.8 < a["median_ratio"] < 2.2 and a["spearman"] == 1.0
    assert c["verdict"].startswith("Gold Intel reads MORE") and c["credits"]


# ── never published ────────────────────────────────────────────────────────────────────────────────────────
# The in-game data file is guarded by behaviour, not by grep (0.26.0 review H4): test_external_sales_review.py builds
# it with figures stored and both sources on and compares it with the build with them off.
OUTBOUND = ["core/goldintel/sources/shared_sales.py", "core/goldintel/sources/hub.py",
            "core/goldintel/sources/hub_validate.py", "core/goldintel/companion/trustexport.py", "data-repo/fetch.py",
            "data-repo/publish.sh", "data-repo/recipes.py", "collector/src", "collector/schema.sql"]


def test_external_sales_never_reach_anything_published(monkeypatch):
    # 1. no outbound code path reads the table (the shared-sales upload, the data repo, the trust export)
    for rel in OUTBOUND:
        p = ROOT / rel
        files = [p] if p.is_file() else sorted(x for x in p.rglob("*") if x.is_file())
        assert files, rel
        for f in files:
            txt = f.read_text(encoding="utf-8", errors="replace")
            for t in xs.NEVER_PUBLISH:
                use = re.compile(rf"\b(from|join|into|update|table)\s+{t}\b|{t}\s+import|import\s+[\w., ]*\b{t}\b", re.I)
                assert not use.search(txt), f"{f} reads or imports {t}"
    # 2. with figures stored and both sources on, the shared-sales upload is exactly what it was
    repo = _layer_repo(monkeypatch)
    before = ss.upload_rows(repo, NOW), ss.preview(repo, NOW)["rows"]
    _on(repo, tsm=True)
    assert (ss.upload_rows(repo, NOW), ss.preview(repo, NOW)["rows"]) == before
    # 3. Gold Intel's own estimates (what the addon data file is built from: datafile.build runs in own_only(); the
    #    behaviour test is test_external_sales_review.test_the_data_file_is_the_same_with_external_figures_on)
    own = dm.estimate_market(repo, M, NOW, keys={GOOD, POOR, NONE}, external=False)
    assert NONE not in own and all("external" not in d and "external_use" not in d for d in own.values())


# ── storage ────────────────────────────────────────────────────────────────────────────────────────────────
def test_migration_22_from_21_and_retention(tmp_path):
    p = tmp_path / "m.db"
    SQLiteRepository(str(p)).close()
    c = sqlite3.connect(p)
    c.execute("DROP TABLE external_sales")
    c.execute("DELETE FROM schema_migrations WHERE version=22")
    c.execute("PRAGMA user_version = 0")
    c.commit()
    c.close()
    repo = SQLiteRepository(str(p))
    assert LATEST_VERSION >= 22 and repo.one("SELECT 1 FROM schema_migrations WHERE version=22")
    with pytest.raises(sqlite3.IntegrityError):         # STRICT + CHECK: a bad source is refused
        repo.conn.execute("INSERT INTO external_sales (source, scope, area, item_key, day, source_updated_at, "
                          "fetched_at) VALUES ('x','house','a','1',1,1,1)")
    repo.conn.rollback()
    _put(repo, "tsm", "region", "us", {"1": (1.0, None, None, None, None)}, updated=(TODAY - 40) * DAY)
    _put(repo, "tsm", "region", "us", {"1": (2.0, None, None, None, None)}, updated=TODAY * DAY)
    xs.prune(repo, TODAY)
    repo.commit()
    assert [r["day"] for r in repo.query("SELECT day FROM external_sales")] == [TODAY]
    repo.close()


def test_an_import_refreshes_results_memoised_in_this_process(tmp_path):
    """0.26.0 review: a stored import bumps the settings epoch, so memoised pages are rebuilt on the new figures."""
    from goldintel import services
    from goldintel.db.repository import SQLiteRepository
    from goldintel.sources import external_sales as xs
    repo = SQLiteRepository(str(tmp_path / "x.db"))
    before = services.SETTINGS_EPOCH[0]
    xs.store(repo, "tsm", "region", "us", {"2589": (2.0, 0.4, 100, 120, 110)}, 1_765_000_000_000, 1_765_000_000_000)
    assert services.SETTINGS_EPOCH[0] == before + 1


def test_umbral_house_times_in_seconds_milliseconds_or_iso_text():
    """0.26.0 first live run: /houses was refused ("not unix seconds"). Seconds, milliseconds and ISO text are all
    times; text that isn't one, or a time outside 2020-2100, is still refused."""
    from goldintel.sources.external_sales import _when
    assert _when(1797100000) == (True, 1797100000)
    assert _when(1797100000123) == (True, 1797100000.123)
    assert _when("2026-12-12T18:00:00Z")[1] == 1797098400
    assert _when("2026-12-12T13:00:00-05:00")[1] == 1797098400
    assert _when("1797100000") == (True, 1797100000)
    assert _when(None) == (True, None)
    assert _when("soon")[0] is False and _when(12)[0] is False and _when(True)[0] is False


def test_umbral_house_times_per_faction():
    """The live /houses gave `scanned` per faction ({'alliance': ..., 'horde': ...}): each house takes its own."""
    from goldintel.sources.external_sales import parse_houses
    doc = {"sets": [{"set": "A", "label": "PvP", "ruleset": "pvp", "houses": {"alliance": 113, "horde": 116},
                     "updated": "1797102000", "scanned": {"alliance": 1797102100, "horde": 1797102200}}]}
    out = parse_houses(doc, "us")
    assert out[113]["scanned_ms"] == 1797102100000 and out[116]["scanned_ms"] == 1797102200000
    assert out[113]["updated_ms"] == 1797102000000


def test_a_single_item_estimate_reads_external_figures_for_that_item_only(monkeypatch):
    """0.26.x: with external sales on, estimate() of one item asked for every item's figures and estimated each
    (missing=None), then ran the share and own-sales reads over all of them: per item. The Desk build on a big
    house never finished. Now only the item itself; its numbers are unchanged."""
    repo = _layer_repo(monkeypatch)
    _on(repo, tsm=True)
    from goldintel.sources import external_read as xr
    asked = []
    real = xr.figures

    def spy(repo_, market_id, keys, now, *a, **kw):
        asked.append(None if keys is None else list(keys))
        return real(repo_, market_id, keys, now, *a, **kw)
    monkeypatch.setattr(xr, "figures", spy)
    got = {k: dm.estimate(repo, M, k, NOW) for k in (GOOD, POOR, NONE, REGION_ONLY)}
    assert asked and None not in asked and all(len(a) == 1 for a in asked)
    monkeypatch.setattr(xr, "figures", real)
    whole = dm.estimate_market(repo, M, NOW, keys={GOOD, POOR, NONE, REGION_ONLY})
    for k, d in got.items():
        assert _numbers(d) == _numbers(whole.get(k)), k
