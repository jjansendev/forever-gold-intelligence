"""Shared data repo: the GitHub Action fetcher (data-repo/fetch.py) and Gold Intel's importer.
No network: Blizzard and raw.githubusercontent.com are faked; the importer reads exactly what the
fetcher wrote."""
import gzip
import importlib.util
import io
import json
import urllib.error
from email.utils import format_datetime
from datetime import datetime, timezone
from pathlib import Path

import pytest

from goldintel.db.repository import SQLiteRepository
from goldintel.sources import hub
from goldintel.sources.http import HttpClient, Response

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("datarepo_fetch", ROOT / "data-repo" / "fetch.py")
fetch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fetch)

H = 3_600_000
T0 = 1_764_000_000_000


def auctions(house, n=3, base=1000):
    return {"auctions": [{"id": house * 100_000 + base + i, "item": {"id": 2770 + i}, "quantity": 5 + i,
                          "unit_price": base + 10 * i, "time_left": "LONG"} for i in range(n)]}


class FakeBlizzard:
    """urlopen stand-in. lm[house] is the Last-Modified ms each house reports."""

    def __init__(self, lm, items=None):
        self.lm, self.items, self.calls = lm, items or {}, []

    def __call__(self, req, timeout):
        url = req.full_url
        self.calls.append(url)
        if "oauth.battle.net" in url:
            return self._resp({"access_token": "tok", "expires_in": 3600})
        path = url.split("api.blizzard.com", 1)[1].split("?")[0]
        if path.endswith("/auctions/"):
            return self._resp({"auctions": [{"id": h, "name": f"House {h}"} for h in self.lm]})
        if path.startswith("/data/wow/item/"):
            iid = int(path.rsplit("/", 1)[1])
            if iid in self.items and ("static-forever" in url):
                return self._resp(self.items[iid])
            raise urllib.error.HTTPError(url, 404, "nf", {}, None)
        parts = path.split("/")
        house = int(parts[6])
        lm = datetime.fromtimestamp(self.lm[house] / 1000, tz=timezone.utc)
        doc = auctions(house, base=2000 if path.endswith("commodities") else 1000)
        return self._resp(doc, {"Last-Modified": format_datetime(lm, usegmt=True)})

    @staticmethod
    def _resp(obj, headers=None):
        class R(io.BytesIO):
            def __enter__(self): return self
            def __exit__(self, *a): self.close()
        r = R(json.dumps(obj).encode())
        r.headers = headers or {}
        return r


def run_fetch(out, lm, now, items=None, keep_hours=24):
    api = fetch.Api("us", "id", "secret", opener=FakeBlizzard(lm, items))
    return fetch.run(api, out, 1, keep_hours, 400, now=lambda: now)


def test_fetcher_writes_manifest_and_skips_unchanged(tmp_path):
    out = tmp_path / "data"
    s1 = run_fetch(out, {101: T0, 102: T0}, T0 + 60_000,
                   items={2770: {"name": "Copper Ore", "quality": {"type": "COMMON"}, "sell_price": 5}})
    assert s1["houses"] == 2 and s1["new_snapshots"] == 4 and s1["errors"] == 0
    m = json.loads((out / "manifest.json").read_text())
    assert m["format"] == 1 and len(m["snapshots"]) == 4 and "Blizzard" in m["attribution"]
    snap = m["snapshots"][0]
    raw = gzip.decompress((out / snap["path"]).read_bytes())
    assert json.loads(raw)["auctions"]
    items = json.loads(gzip.decompress((out / "items.json.gz").read_bytes()))
    assert items["2770"]["name"] == "Copper Ore" and items["2770"]["quality"] == 1
    assert items["2771"] == {"missing": True, "fetched_at": T0 + 60_000}
    # Same Last-Modified -> nothing new; house 102 refreshed -> 2 new files.
    assert run_fetch(out, {101: T0, 102: T0}, T0 + 2 * 60_000)["new_snapshots"] == 0
    s3 = run_fetch(out, {101: T0, 102: T0 + H}, T0 + H + 60_000)
    assert s3["new_snapshots"] == 2 and s3["kept"] == 6


def test_fetcher_expires_old_snapshots(tmp_path):
    out = tmp_path / "data"
    run_fetch(out, {101: T0}, T0)
    s = run_fetch(out, {101: T0 + 25 * H}, T0 + 25 * H, keep_hours=24)
    assert s["kept"] == 2
    files = sorted(p.name for p in (out / "snapshots").rglob("*.gz"))
    assert files == [f"commodities-{T0 + 25 * H}.json.gz", f"items-{T0 + 25 * H}.json.gz"]


def test_fetcher_never_prints_secrets(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("BLIZZARD_CLIENT_ID", raising=False)
    monkeypatch.setattr("sys.argv", ["fetch.py", "--out", str(tmp_path)])
    assert fetch.main() == 2
    assert "secret" not in capsys.readouterr().out.lower()


def raw_server(out: Path, tamper=None):
    """HttpClient whose transport serves the fetcher's output like raw.githubusercontent.com."""
    calls = []

    def transport(method, url, headers, body, timeout):
        calls.append(url)
        rel = url.split("/data/", 1)[1].split("?")[0]
        f = out / rel
        if not f.exists():
            return Response(404, b"404: Not Found")
        data = f.read_bytes()
        if tamper and rel == tamper:
            data = gzip.compress(b'{"auctions": []}')
        return Response(200, data)
    return HttpClient(transport, sleep=lambda s: None), calls


@pytest.fixture
def repo(tmp_path):
    r = SQLiteRepository(str(tmp_path / "gi.db"))
    yield r
    r.close()


def test_import_from_data_repo_once(tmp_path, repo):
    out = tmp_path / "data"
    run_fetch(out, {101: T0, 102: T0}, T0 + 60_000,
              items={2770: {"name": "Copper Ore", "quality": {"type": "COMMON"}, "sell_price": 5}})
    http, calls = raw_server(out)
    r = hub.sync_hub(repo, "someone/Gold-Intel-Database", http, now=lambda: T0 + 120_000)
    assert r["new_files"] == 4 and r["accepted"] == 12 and not r["errors"] and r["items_updated"] == 1
    markets = {m["market_id"] for m in repo.query("SELECT market_id FROM market")}
    assert any("house-101" in m for m in markets) and any("house-102" in m for m in markets)
    b = repo.one("SELECT observed_at, source FROM ingest_batch ORDER BY batch_id LIMIT 1")
    assert b["observed_at"] == T0 and b["source"] == "blizzard_api"
    assert repo.one("SELECT name FROM item WHERE item_id=2770")["name"] == "Copper Ore"
    # Second check: only the manifest is downloaded.
    n = len(calls)
    r2 = hub.sync_hub(repo, "someone/Gold-Intel-Database", http, now=lambda: T0 + 180_000)
    assert r2["new_files"] == 0 and len(calls) == n + 1


def test_checksum_mismatch_is_rejected(tmp_path, repo):
    out = tmp_path / "data"
    run_fetch(out, {101: T0}, T0)
    bad = json.loads((out / "manifest.json").read_text())["snapshots"][0]["path"]
    http, _ = raw_server(out, tamper=bad)
    r = hub.sync_hub(repo, "a/b", http, now=lambda: T0)
    assert r["new_files"] == 1 and any("checksum" in e for e in r["errors"])


def test_items_do_not_overwrite_addon_names(tmp_path, repo):
    repo.upsert_item(2770, name="Copper Ore (in game)", source="addon", updated_at=T0)
    repo.commit()
    out = tmp_path / "data"
    run_fetch(out, {101: T0}, T0, items={2770: {"name": "Retail Name", "quality": {"type": "COMMON"}}})
    http, _ = raw_server(out)
    hub.sync_hub(repo, "a/b", http, now=lambda: T0)
    assert repo.one("SELECT name FROM item WHERE item_id=2770")["name"] == "Copper Ore (in game)"


def test_base_url_validation():
    assert hub.base_url("jjansendev/Gold-Intel-Database") == "https://raw.githubusercontent.com/jjansendev/Gold-Intel-Database/data/"
    with pytest.raises(ValueError):
        hub.base_url("not a repo")


def test_missing_repo_reports_plainly(tmp_path, monkeypatch):
    db = str(tmp_path / "gi.db")
    SQLiteRepository(db).close()
    monkeypatch.setenv("GOLDINTEL_HUB", "a/b")
    http = HttpClient(lambda *a: Response(404, b"404: Not Found"), sleep=lambda s: None, retries=0)
    r = hub.hub_sync_once(db, http, now=lambda: T0)
    assert r["state"] == "error" and "not found" in r["error"]


def test_local_blizzard_sync_skipped_while_repo_is_fresh(tmp_path, monkeypatch):
    from goldintel.workers.sync import sync_once
    db = str(tmp_path / "gi.db")
    r = SQLiteRepository(db)
    r.set_setting("hub.last", {"state": "ok", "manifest_at": T0})
    r.commit(); r.close()
    out = sync_once(db, now=lambda: T0 + H)
    assert "skipped" in out
    out2 = sync_once(db, now=lambda: T0 + 3 * H)          # repo stale -> local sync tries (no keys here)
    assert "skipped" not in out2


def test_quality_issue_is_recorded_once_per_item_day(tmp_path):
    db = tmp_path / "q.db"
    r = SQLiteRepository(str(db))
    for i in range(5):
        r.add_quality_issue("source_disagreement", f"a={i}", "m", "1", 20000)
    r.add_quality_issue("source_disagreement", "x", "m", "1", 20001)
    rows = r.quality_issues("source_disagreement")
    assert len(rows) == 2 and rows[0]["detail"] in ("a=4", "x")
    r.close()


def test_next_check_follows_the_publish_schedule():
    now = T0 + 30 * 60_000
    assert hub.next_check_s({"state": "ok", "manifest_at": T0}, now, 900) == 900          # 36 min away: cap 15
    assert hub.next_check_s({"state": "ok", "manifest_at": T0}, T0 + 60 * 60_000, 900) == 360   # 6 min to go
    assert hub.next_check_s({"state": "ok", "manifest_at": T0}, T0 + 70 * 60_000, 900) == 360   # late: every 10 min
    assert hub.next_check_s({"state": "ok", "manifest_at": T0, "remaining": 40}, now, 900) == 60
    assert hub.next_check_s({"state": "error"}, now, 900) == 900


def test_sparse_backfill_waits_a_day():
    from goldintel.sources.backfill import next_wait
    assert next_wait({"done": 300, "days": 120}, 3600) == 86_400        # 0.4 days per item: not worth hourly
    assert next_wait({"done": 300, "days": 2000}, 3600) == 3600
    assert next_wait({"done": 5, "days": 0}, 3600) == 3600
