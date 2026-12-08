"""Shared sales (sources/shared_sales.py): what is sent (only with Share on, only sale totals), the token
(beside the database, never in it), the download into community_sales and the Item page's card data."""
from __future__ import annotations

import json
import os
import stat

import pytest

from goldintel.db.repository import SQLiteRepository
from goldintel.sources import shared_sales as ss
from goldintel.sources.http import HttpClient, Response

DAY = 86_400_000
T = 20_430
NOW = T * DAY + 3_600_000
URL = "https://collector.example.workers.dev"
NEU, HORDE = "forever.us.pvp.neutral", "forever.us.pvp.horde"
TOKEN = "11111111-2222-3333-4444-555555555555." + "a" * 64


class FakeCollector:
    def __init__(self):
        self.calls: list[tuple[str, str, dict, dict | None]] = []
        self.published: dict[str, list] = {}
        self.reject_token_once = False

    def __call__(self, method, url, headers, body, timeout):
        doc = json.loads(body) if body else None
        self.calls.append((method, url, dict(headers), doc))
        if url.endswith("/v1/register"):
            return Response(200, json.dumps({"install": TOKEN[:36], "token": TOKEN}).encode())
        if url.endswith("/v1/sales") and method == "POST":
            if self.reject_token_once:
                self.reject_token_once = False
                return Response(401, b'{"error":"bad token"}')
            return Response(200, json.dumps({"accepted": len(doc["rows"]), "rejected": 0, "reasons": {}}).encode())
        if "/v1/sales/" in url:
            mk = url.split("/v1/sales/")[1].split("?")[0]
            return Response(200, json.dumps({"market": mk, "days": 14, "rows": self.published.get(mk, [])}).encode())
        return Response(404, b"{}")


@pytest.fixture
def repo(tmp_path):
    r = SQLiteRepository(str(tmp_path / "g.db"))
    cid = r.upsert_character("Seller", "us", faction="horde")
    rows = [
        ("sale", NEU, 2589, 20, 2000, (T - 1) * DAY + 5000),
        ("sale", NEU, 2589, 5, 600, (T - 1) * DAY + 9000),     # same house/item/day: summed
        ("sale", HORDE, 2772, 3, 900, (T - 2) * DAY),
        ("purchase", NEU, 2589, 10, 900, (T - 1) * DAY),        # not a sale: never sent
        ("sale", NEU, 2589, 1, 100, (T - 40) * DAY),            # outside the 14 days
        ("sale", "horde-ah", 2589, 1, 100, (T - 1) * DAY),      # not a house id the collector knows
    ]
    for i, (kind, mk, item, q, gross, at) in enumerate(rows):
        r.conn.execute("""INSERT INTO auction_mail (character_id, kind, occurred_at, market_id, item_id, item_name, quantity,
                          gross, counterparty, fingerprint) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                       (cid, kind, at, mk, item, "x", q, gross, "Buyer" + str(i), f"fp{i}"))
    r.commit()
    yield r
    r.close()


def test_only_sale_totals_per_house_item_day_are_sent(repo):
    rows = ss.upload_rows(repo, NOW)
    assert rows == [[HORDE, 2772, T - 2, 3, 900], [NEU, 2589, T - 1, 25, 2600]]
    assert "Buyer" not in json.dumps(rows) and "Seller" not in json.dumps(rows)


def test_nothing_is_sent_until_share_is_ticked_and_a_collector_set(repo):
    fake = FakeCollector()
    http = HttpClient(fake, retries=0)
    repo.set_setting(ss.URL, "")                                  # turned off
    assert ss.run_once(repo, http, NOW)["upload"]["state"] == "not set up"
    assert not fake.calls
    repo.set_setting(ss.URL, URL)
    out = ss.run_once(repo, http, NOW)
    assert out["upload"]["state"] == "off"
    assert not [c for c in fake.calls if c[0] == "POST"], "no upload, no registration"
    assert all(c[0] == "GET" for c in fake.calls), "downloads only"


def test_share_registers_once_keeps_the_token_beside_the_database_and_uploads(repo, tmp_path):
    fake = FakeCollector()
    http = HttpClient(fake, retries=0)
    repo.set_setting(ss.URL, URL)
    repo.set_setting(ss.SHARE, True)
    out = ss.run_once(repo, http, NOW)
    assert out["upload"] == {"state": "ok", "sent": 2, "accepted": 2, "rejected": 0, "reasons": {}}
    p = tmp_path / ss.TOKEN_FILE
    assert p.read_text().strip() == TOKEN
    if os.name == "posix":
        assert stat.S_IMODE(p.stat().st_mode) == 0o600
    repo.commit()
    dump = (tmp_path / "g.db").read_bytes()
    assert TOKEN.encode() not in dump and TOKEN[37:].encode() not in dump, "the token is never in the database"
    post = [c for c in fake.calls if c[1].endswith("/v1/sales")][0]
    assert post[2]["Authorization"] == "Bearer " + TOKEN and post[3] == {"v": 1, "rows": ss.upload_rows(repo, NOW)}
    ss.run_once(repo, http, NOW)
    assert sum(1 for c in fake.calls if c[1].endswith("/v1/register")) == 1, "registered once"


def test_a_refused_token_registers_again_once(repo):
    fake = FakeCollector()
    http = HttpClient(fake, retries=0)
    repo.set_setting(ss.URL, URL)
    repo.set_setting(ss.SHARE, True)
    ss.run_once(repo, http, NOW)
    fake.reject_token_once = True
    out = ss.run_once(repo, http, NOW)
    assert out["upload"]["state"] == "ok"
    assert sum(1 for c in fake.calls if c[1].endswith("/v1/register")) == 2


def test_download_fills_community_sales_and_the_item_page_reads_it(repo):
    fake = FakeCollector()
    fake.published[NEU] = [["2589", T - 1, 3, 26, 120, 100, 400], ["2589", T - 2, 4, 10, 140, 90, 200],
                           ["2589", T - 3, 3, -5, 120, 1, 1]]          # out of range: dropped
    http = HttpClient(fake, retries=0)
    repo.set_setting(ss.URL, URL)
    out = ss.run_once(repo, http, NOW)
    assert out["download"]["rows"][NEU] == 2
    s = ss.item_sales(repo, NEU, "2589", NOW)
    assert s["units"] == 36 and s["days_with_sales"] == 2 and s["max_contributors"] == 4 and s["median_unit"] == 130
    assert ss.item_sales(repo, HORDE, "2589", NOW) is None
    # the next download replaces the window (a day the collector no longer publishes goes)
    fake.published[NEU] = [["2589", T - 1, 3, 26, 120, 100, 400]]
    ss.run_once(repo, http, NOW)
    assert ss.item_sales(repo, NEU, "2589", NOW)["days_with_sales"] == 1


def test_use_off_downloads_nothing(repo):
    fake = FakeCollector()
    repo.set_setting(ss.URL, URL)
    repo.set_setting(ss.USE, False)
    assert ss.run_once(repo, HttpClient(fake, retries=0), NOW)["download"]["state"] == "off"
    assert not fake.calls


def test_the_projects_collector_is_the_default_and_sharing_stays_off(repo):
    assert ss.collector_url(repo) == ss.DEFAULT_URL == "https://goldintel-shared.jjansendev.workers.dev"
    assert ss.sharing(repo) is False and ss.using(repo) is True


def test_collector_address_must_be_https(repo, monkeypatch):
    assert ss.valid_url("") and ss.valid_url(URL) and not ss.valid_url("http://x.example") and not ss.valid_url("file:///etc")
    repo.set_setting(ss.URL, "http://plain.example")
    assert ss.collector_url(repo) == ""
    monkeypatch.setenv("GOLDINTEL_SHARED_SALES_URL", URL + "/")
    assert ss.collector_url(repo) == URL


def test_a_collector_error_is_recorded_not_raised(repo):
    repo.set_setting(ss.URL, URL)
    repo.set_setting(ss.SHARE, True)
    out = ss.run_once(repo, HttpClient(lambda *a: Response(503, b""), retries=0, sleep=lambda s: None), NOW)
    assert out["upload"]["state"] == "error" and out["download"]["state"] == "error"
    assert repo.get_setting(ss.STATE)["upload"]["state"] == "error"


# ---- gap scans (#10) ----
from goldintel.markets import Market  # noqa: E402
from goldintel.models import ObservationIn  # noqa: E402

MIN = 60_000


class ScanCollector(FakeCollector):
    def __init__(self):
        super().__init__()
        self.scans: dict[str, list] = {}
        self.not_in_gap = False

    def __call__(self, method, url, headers, body, timeout):
        if url.endswith("/v1/scans") and method == "POST":
            doc = json.loads(body)
            self.calls.append((method, url, dict(headers), doc))
            if self.not_in_gap:
                return Response(409, b'{"error":"not in a gap"}')
            return Response(200, json.dumps({"accepted": len(doc["rows"]), "rejected": 0, "reasons": {}}).encode())
        if "/v1/scans/" in url:
            mk = url.split("/v1/scans/")[1].split("?")[0]
            self.calls.append((method, url, dict(headers), None))
            return Response(200, json.dumps({"market": mk, "blizzard_at": NOW - 60 * MIN, "rows": self.scans.get(mk, [])}).encode())
        return super().__call__(method, url, headers, body, timeout)


def _house(repo, mk=NEU):
    _, region, kind, side = mk.split(".")
    repo.upsert_market(Market(mk, region, kind, side, "neutral" if side == "neutral" else "faction", False))


def _batch(repo, sha, source, at, obs, mk=NEU, complete=True):
    repo.write_batch(source=source, content_sha256=sha, market_id=mk, observed_at=at, complete=complete,
                     observations=[ObservationIn(item_id=i, quantity=q, unit_buyout=u, auction_ref=f"{sha}{n}")
                                   for n, (i, q, u) in enumerate(obs)], rejections=[])


def test_only_complete_addon_scans_in_a_gap_are_offered_and_each_once(repo):
    _house(repo)
    _batch(repo, "bz", "blizzard_api", NOW - 60 * MIN, [(2589, 5, 100)])
    _batch(repo, "early", "addon", NOW - 50 * MIN, [(2589, 5, 90)])          # 10 min after Blizzard: no gap
    _batch(repo, "part", "addon", NOW - 30 * MIN, [(2589, 5, 90)], complete=False)
    _batch(repo, "gap", "addon", NOW - 20 * MIN, [(2589, 5, 95), (2589, 3, 80), (2772, 1, 400)])
    todo = ss.scans_to_send(repo, NOW)
    assert [(t["market"], t["observed_at"], t["blizzard_at"]) for t in todo] == [(NEU, NOW - 20 * MIN, NOW - 60 * MIN)]
    assert ss.scan_rows(repo, todo[0]["batch_id"]) == [[2589, 80, 8, 2], [2772, 400, 1, 1]]
    fake = ScanCollector()
    http = HttpClient(fake, retries=0)
    repo.set_setting(ss.URL, URL)
    assert ss.upload_scans(repo, http, NOW)["state"] == "off", "a separate opt-in"
    repo.set_setting(ss.SHARE_SCANS, True)
    out = ss.upload_scans(repo, http, NOW)
    assert out == {"state": "ok", "sent": 1, "accepted": 2}
    post = [c for c in fake.calls if c[1].endswith("/v1/scans")][0][3]
    assert post == {"v": 1, "market": NEU, "observed_at": NOW - 20 * MIN, "blizzard_at": NOW - 60 * MIN,
                    "rows": [[2589, 80, 8, 2], [2772, 400, 1, 1]]}
    assert ss.scans_to_send(repo, NOW) == [], "sent once"
    _batch(repo, "bz2", "blizzard_api", NOW - 5 * MIN, [(2589, 5, 100)])
    _batch(repo, "late", "addon", NOW, [(2589, 5, 90)])                      # 5 min after the new update
    assert ss.scans_to_send(repo, NOW) == []


def test_a_scan_the_collector_says_is_no_gap_is_not_offered_again(repo):
    _house(repo)
    _batch(repo, "gap", "addon", NOW - 20 * MIN, [(2589, 5, 95)])
    fake = ScanCollector()
    fake.not_in_gap = True
    http = HttpClient(fake, retries=0)
    repo.set_setting(ss.URL, URL)
    repo.set_setting(ss.SHARE_SCANS, True)
    out = ss.upload_scans(repo, http, NOW)
    assert out["sent"] == 0 and out["refused"] == {NEU: "not in a gap"}
    assert ss.scans_to_send(repo, NOW) == []


def test_pooled_scans_download_and_show_only_when_newer_than_your_data(repo):
    _house(repo)
    fake = ScanCollector()
    fake.scans[NEU] = [["2589", NOW - 10 * MIN, 2, 120, 110, 130, 40],
                       ["2772", NOW - 4 * 3_600_000, 1, 50, 50, 50, 1],          # too old: dropped
                       ["3000", NOW - 10 * MIN, 1, 50, 60, 40, 1]]               # low > median: dropped
    http = HttpClient(fake, retries=0)
    repo.set_setting(ss.URL, URL)
    out = ss.run_once(repo, http, NOW, sales=False)
    assert out["scans"]["download"]["rows"][NEU] == 1
    p = ss.item_scan(repo, NEU, "2589", NOW - 60 * MIN, NOW)
    assert p["median_unit"] == 120 and p["contributors"] == 2 and p["age_min"] == 10 and p["blizzard_at"] == NOW - 60 * MIN
    assert ss.item_scan(repo, NEU, "2589", NOW - 5 * MIN, NOW) is None, "your own data is newer"
    assert not [c for c in fake.calls if "/v1/sales" in c[1]], "a scan-only cycle leaves sales alone"
    repo.set_setting(ss.USE, False)
    assert ss.download_scans(repo, http, NOW) == {"state": "off"}


def test_board_rows_are_marked_when_a_pooled_scan_is_above_the_buy_limit(repo):
    from goldintel.services.opportunities import annotate_pooled
    _house(repo)
    _batch(repo, "bz", "blizzard_api", NOW - 60 * MIN, [(2589, 5, 100)])
    repo.conn.execute("INSERT INTO community_scan VALUES (?,?,?,?,?,?,?,?,?,?)",
                      (NEU, "2589", NOW - 10 * MIN, 1, 150, 150, 150, 3, NOW - 60 * MIN, NOW))
    repo.commit()
    board = {"rows": [{"item_key": "2589", "cart": {"from": NEU, "max": 120}},
                      {"item_key": "2772", "cart": {"from": NEU, "max": 120}},
                      {"item_key": "2589", "cart": {"from": "vendor", "max": 1}}]}
    annotate_pooled(repo, board, NOW)
    assert board["rows"][0]["pooled"] == {"unit": 150, "at": NOW - 10 * MIN, "players": 1, "above_limit": True}
    assert "pooled" not in board["rows"][1] and "pooled" not in board["rows"][2]


def test_sales_run_hourly_while_scans_run_every_cycle(repo):
    assert ss.sales_due(repo, NOW)
    repo.set_setting(ss.STATE, {"at": NOW})
    assert not ss.sales_due(repo, NOW + 10 * MIN)
    assert ss.sales_due(repo, NOW + 60 * MIN)
    assert ss.sales_due(repo, NOW - 60 * MIN), "a run recorded in the future (clock corrected) is due"


def test_the_shared_sales_page_lists_each_item_with_your_sales_and_its_price(repo):
    _house(repo)
    day = NOW // 86_400_000
    rows = [(NEU, "2589", day - 1, 2, 30, 100, 90, 120, NOW), (NEU, "2589", day - 2, 3, 10, 140, 130, 150, NOW),
            (NEU, "2772", day - 3, 2, 4, 900, 900, 900, NOW), (NEU, "2772", day - 20, 2, 99, 1, 1, 1, NOW)]
    repo.conn.executemany("INSERT INTO community_sales VALUES (?,?,?,?,?,?,?,?,?)", rows)
    repo.conn.execute("INSERT INTO item (item_id, name, quality, source, updated_at) VALUES (2589, 'Linen Cloth', 1, 'test', 0)")
    cid = repo.upsert_character("Me", "us", faction="neutral")
    repo.conn.execute("INSERT INTO auction_mail (character_id, kind, occurred_at, market_id, item_id, quantity, gross, cut, "
                      "deposit, net, fingerprint) VALUES (?, 'sale', ?, ?, 2589, 5, 500, 25, 0, 475, 'f1')", (cid, NOW - 3_600_000, NEU))
    repo.commit()
    mine = repo.one("SELECT SUM(quantity) u FROM auction_mail WHERE kind='sale' AND item_id=2589 AND market_id=? "
                    "AND occurred_at>=?", (NEU, (day - 14) * 86_400_000))["u"]
    assert mine >= 5, "the fixture's sales and this one"
    v = ss.items_view(repo, NEU, 14, NOW)
    assert [r["item_key"] for r in v["rows"]] == ["2589", "2772"], "by gold traded"
    lin = v["rows"][0]
    assert (lin["name"], lin["units"], lin["median_unit"], lin["low"], lin["high"], lin["sellers"], lin["days_with_sales"],
            lin["mine"]) == ("Linen Cloth", 40, 120, 90, 150, 3, 2, mine)
    assert lin["units_per_day"] == round(40 / 14, 2) and lin["gross"] == 40 * 120
    assert v["rows"][1]["units"] == 4, "the day 20 days ago is outside the window"
    assert (v["items"], v["units"]) == (2, 44)
    assert [r["item_key"] for r in ss.items_view(repo, NEU, 1, NOW)["rows"]] == ["2589"]
