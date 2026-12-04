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
