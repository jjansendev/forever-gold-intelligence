"""Fault injection for the shared data repo importer (sources/hub.py, hub_validate.py).

Every case checks the same three things: (1) nothing of the bad file reaches the market database
(the import is one transaction per file), (2) the file is not marked imported and the failure is
recorded with its class, so it can never look healthy, (3) the good files next to it still import
and the bad one recovers once the repo serves a good copy.

Contract tests for the manifest / snapshot / history formats use tiny synthetic documents with the
shape of the real data branch (format 1; additive keys of format 1.1)."""
from __future__ import annotations

import gzip
import hashlib
import json

import pytest

from goldintel.db.repository import SQLiteRepository
from goldintel.market import lifecycle
from goldintel.sources import hub, hub_validate as hv
from goldintel.sources.http import HttpClient, Response

H = 3_600_000
DAYMS = 86_400_000
DAY = 20_430                                 # a UTC epoch day
NOW = (DAY + 1) * DAYMS + 12 * H             # noon of the next day
BASE = "https://raw.githubusercontent.com/a/b/data/"
ATTRIBUTION = ("Auction data from the Blizzard Battle.net API (World of Warcraft: Forever). "
               "Not affiliated with or endorsed by Blizzard Entertainment. Free to use; never sold.")


def auctions(house: int, n: int = 3, base: int = 1000) -> dict:
    """The shape of a real payload: _links, auctions with id/item/quantity/time_left and either
    unit_price (commodities) or buyout (+bid)."""
    return {"_links": {"self": {"href": "https://us.api.blizzard.com/x"}}, "id": house, "name": f"House {house}",
            "auctions": [{"id": house * 100_000 + i, "item": {"id": 2770 + i}, "quantity": 5 + i,
                          "unit_price": base + 10 * i, "time_left": "LONG"} for i in range(n)]}


def row(price: int = 1000, snaps: int = 24) -> list:
    #       min    p10    median mean   max    mv     units listings snaps outl thin
    return [price, price, price, price, price, price, 10, 2, snaps, 0, 0]


def demand_row(est: float = 2.0) -> list:
    r = [0] * len(lifecycle.FIELDS)
    r[lifecycle.FIELDS.index("sales_est")] = est
    r[lifecycle.FIELDS.index("sales_hi")] = 3
    r[lifecycle.FIELDS.index("span_ms")] = 20 * H
    r[lifecycle.FIELDS.index("pairs")] = 20
    return r


class Feed:
    """A fake data repo on raw.githubusercontent.com (format 1; `minor=1` adds the 1.1 keys)."""

    def __init__(self, houses=(101, 102), now: int = NOW, minor: int = 1):
        self.now, self.files, self.calls = now, {}, []
        self.manifest: dict = {"format": 1, "generated_at": now - 20 * 60_000, "region": "us", "ruleset": 1,
                               "keep_hours": 24.0, "attribution": ATTRIBUTION,
                               "houses": [{"id": h, "name": f"House {h}"} for h in houses],
                               "snapshots": [], "history_days": 30, "history": [],
                               "items": {"path": "items.json.gz", "count": 0, "sha256": None, "pending": 0},
                               "errors": []}
        if minor:
            from goldintel.sources.pipeline_health import lifecycle_sha256
            self.manifest.update({
                "format_minor": minor, "history_partial": [],
                "health": {"checked_at": now - 20 * 60_000, "status": "ok", "index": "ok", "history": "ok", "ok": 0,
                           "failed": 0, "last_success_at": now - 20 * 60_000, "consecutive_failed_runs": 0, "scopes": []},
                "pipeline": {"fetcher": 2, "history_format": 1, "demand_version": lifecycle.VERSION,
                             "lifecycle_sha256": lifecycle_sha256()}})
            self.manifest["items"]["missing"] = 0
        self.put_items({})

    # ── files ────────────────────────────────────────────────────────────────
    def put(self, path: str, obj=None, raw: bytes | None = None) -> str:
        raw = raw if raw is not None else json.dumps(obj, separators=(",", ":")).encode()
        self.files[path] = gzip.compress(raw, mtime=0)
        return hashlib.sha256(raw).hexdigest()

    def put_items(self, items: dict) -> None:
        self.manifest["items"].update(sha256=self.put("items.json.gz", items), count=len(items))

    def snapshot(self, house: int, scope: str, lm: int, doc=None, raw: bytes | None = None) -> dict:
        path = f"snapshots/{house}/{scope}-{lm}.json.gz"
        if doc is None and raw is None:
            # like the real thing: other auction ids per scope, and prices that move from hour to hour
            # (a byte-identical payload is the same ingest batch and would not be stored twice)
            doc = auctions(house, base=(2000 if scope == "commodities" else 1000) + (lm // H) % 500)
            if scope == "commodities":
                for a in doc["auctions"]:
                    a["id"] += 50_000
        sha = self.put(path, doc, raw)
        e = {"path": path, "house_id": house, "house_name": f"House {house}", "scope": scope, "last_modified": lm,
             "fetched_at": lm + 5 * 60_000, "sha256": sha, "bytes": len(self.files[path])}
        self.manifest["snapshots"] = [s for s in self.manifest["snapshots"] if s["path"] != path] + [e]
        self._health(house, scope, lm)
        return e

    def _health(self, house: int, scope: str, lm: int) -> None:
        h = self.manifest.get("health")
        if h is None:
            return
        e = next((x for x in h["scopes"] if (x["house_id"], x["scope"]) == (house, scope)), None)
        if e is None:
            e = {"house_id": house, "scope": scope, "status": "ok", "last_ok": None, "last_new": None,
                 "last_modified": None, "consecutive_failures": 0, "last_error": None, "last_error_at": None}
            h["scopes"].append(e)
            h["ok"] += 1
        e.update(last_ok=h["checked_at"], last_new=max(e["last_new"] or 0, lm + 5 * 60_000),
                 last_modified=max(e["last_modified"] or 0, lm))

    def hourly(self, hours: int = 24, houses=None, skip=()) -> "Feed":
        """One snapshot per house, scope and hour for the last `hours` hours (newest 30 min ago)."""
        for h in houses or [x["id"] for x in self.manifest["houses"]]:
            for scope in ("items", "commodities"):
                for k in range(hours):
                    if k not in skip:
                        self.snapshot(h, scope, self.now - 30 * 60_000 - k * H)
        return self

    def history(self, house: int, day: int, items: dict | None = None, snaps: int = 48, demand2: dict | None = None,
                **extra) -> dict:
        doc = {"format": 1, "house_id": house, "house_name": f"House {house}", "day": day, "snapshots": snaps,
               "fields": hub.HISTORY_FIELDS, "items": items if items is not None else {"2770": row()},
               "demand2_fields": lifecycle.FIELDS, "demand_version": lifecycle.VERSION, "demand2": demand2 or {}, **extra}
        path = f"history/{house}/{day}.json.gz"
        sha = self.put(path, doc)
        e = {"path": path, "house_id": house, "house_name": f"House {house}", "day": day, "snapshots": snaps,
             "items": len(doc["items"]), "sha256": sha, "bytes": len(self.files[path])}
        self.manifest["history"] = [h for h in self.manifest["history"] if h["path"] != path] + [e]
        return e

    def days(self, first: int, last: int, houses=None) -> "Feed":
        for h in houses or [x["id"] for x in self.manifest["houses"]]:
            for d in range(first, last + 1):
                self.history(h, d)
        return self

    def as_format_1_0(self) -> "Feed":
        """The manifest as fetchers before format 1.1 wrote it (the real data branch of Dec 2026)."""
        for k in ("format_minor", "health", "pipeline", "history_partial"):
            self.manifest.pop(k, None)
        self.manifest["items"].pop("missing", None)
        return self

    # ── transport ────────────────────────────────────────────────────────────
    def client(self) -> HttpClient:
        def transport(method, url, headers, body, timeout):
            rel = url.split(BASE, 1)[1].split("?")[0]
            self.calls.append(rel)
            if rel == "manifest.json":
                m = self.manifest
                return Response(200, m if isinstance(m, bytes) else json.dumps(m).encode())
            return Response(200, self.files[rel]) if rel in self.files else Response(404, b"404: Not Found")
        return HttpClient(transport, retries=0, sleep=lambda s: None)


@pytest.fixture
def repo(tmp_path):
    r = SQLiteRepository(str(tmp_path / "gi.db"))
    r.set_setting("hub.all_houses", True)
    yield r
    r.close()


def sync(repo, feed: Feed, now: int | None = None) -> dict:
    return hub.sync_hub(repo, "a/b", feed.client(), now=lambda: now if now is not None else feed.now)


def db_counts(repo) -> dict:
    return {t: repo.one(f"SELECT COUNT(*) n FROM {t}")["n"]
            for t in ("ingest_batch", "auction_observation", "price_daily", "demand2_daily", "market")}


def failures(repo) -> dict:
    return {x["path"]: x for x in repo.get_setting(hub.FAILURES_KEY, [])}


# ── snapshot faults ──────────────────────────────────────────────────────────
def _truncate(f: Feed, e: dict) -> None:
    f.files[e["path"]] = f.files[e["path"]][: len(f.files[e["path"]]) // 2]


def _wrong_sha(f: Feed, e: dict) -> None:
    f.files[e["path"]] = gzip.compress(json.dumps(auctions(101, n=5)).encode())


def _garbage_gzip(f: Feed, e: dict) -> None:
    data = bytearray(f.files[e["path"]])
    for i in range(12, len(data)):
        data[i] ^= 0xFF
    f.files[e["path"]] = bytes(data)


def _missing(f: Feed, e: dict) -> None:
    del f.files[e["path"]]


def _doc(mutate):
    """A fault inside the payload: the file arrives intact and its sha256 matches the manifest."""
    def apply(f: Feed, e: dict) -> None:
        doc = auctions(101)
        raw = mutate(doc)
        e2 = f.snapshot(101, "items", e["last_modified"], doc=doc if raw is None else None, raw=raw)
        e.update(e2)
    return apply


def _set(path, value):
    def m(doc):
        d = doc
        for k in path[:-1]:
            d = d[k]
        d[path[-1]] = value
    return m


def _dup_conflict(doc):
    doc["auctions"].append({**doc["auctions"][0], "unit_price": 1})


SNAPSHOT_FAULTS = [
    ("truncated gzip", _truncate, "truncated"),
    ("wrong sha256", _wrong_sha, "checksum"),
    ("gzip stream garbage", _garbage_gzip, ("corrupt_gzip", "checksum", "truncated")),
    ("file missing (404)", _missing, "http"),
    ("invalid JSON", _doc(lambda d: b'{"auctions": [{"id": 1, '), "invalid_json"),
    ("not UTF-8", _doc(lambda d: b"\xff\xfe\x00{"), "invalid_json"),
    ("a JSON list", _doc(lambda d: b"[1, 2, 3]"), "invalid_value"),
    ("an error document", _doc(lambda d: b'{"code": 403, "detail": "Forbidden"}'), "invalid_value"),
    ("bare {}", _doc(lambda d: b"{}"), "invalid_value"),
    ("auctions is an object", _doc(_set(["auctions"], {"0": {}})), "invalid_value"),
    ("an auction is a string", _doc(_set(["auctions", 1], "x")), "invalid_value"),
    ("quantity is text", _doc(_set(["auctions", 1, "quantity"], "5")), "invalid_value"),
    ("quantity is a float", _doc(_set(["auctions", 1, "quantity"], 5.0)), "invalid_value"),
    ("quantity is zero", _doc(_set(["auctions", 1, "quantity"], 0)), "invalid_value"),
    ("id is a bool", _doc(_set(["auctions", 1, "id"], True)), "invalid_value"),
    ("item is missing", _doc(_set(["auctions", 1, "item"], None)), "invalid_value"),
    ("item id is text", _doc(_set(["auctions", 1, "item"], {"id": "2771"})), "invalid_value"),
    ("negative price", _doc(_set(["auctions", 1, "unit_price"], -5)), "invalid_value"),
    ("absurd price", _doc(_set(["auctions", 1, "unit_price"], 10 ** 13)), "invalid_value"),
    ("absurd buyout", _doc(_set(["auctions", 1, "buyout"], 2 ** 63)), "invalid_value"),
    ("negative bid", _doc(_set(["auctions", 1, "bid"], -1)), "invalid_value"),
    ("fractional price", _doc(_set(["auctions", 1, "unit_price"], 10.5)), "invalid_value"),
    ("absurd quantity", _doc(_set(["auctions", 1, "quantity"], 10 ** 10)), "invalid_value"),
    ("duplicate auction id, different contents", _doc(lambda d: _dup_conflict(d)), "invalid_value"),
]


@pytest.mark.parametrize("name,fault,cls", SNAPSHOT_FAULTS, ids=[x[0] for x in SNAPSHOT_FAULTS])
def test_bad_snapshot_changes_nothing_and_is_never_healthy(repo, name, fault, cls):
    from goldintel.sources.pipeline_health import health
    f = Feed()
    lm = NOW - 30 * 60_000
    bad = f.snapshot(101, "items", lm)
    good = f.snapshot(102, "items", lm)
    fault(f, bad)
    r = sync(repo, f)
    # (1) nothing of the bad file is stored; the good file next to it is
    assert r["new_files"] == 1 and r["accepted"] == 3, r["errors"]
    batches = repo.query("SELECT market_id, rows_accepted FROM ingest_batch")
    assert len(batches) == 1 and "house-102" in batches[0]["market_id"]
    assert repo.one("SELECT COUNT(*) n FROM auction_observation WHERE market_id LIKE '%house-101%'")["n"] == 0
    assert not repo.conn.in_transaction
    # (2) not marked imported, recorded with its class, reported
    assert repo.get_setting("hub.imported") == [good["sha256"]]
    assert any(bad["path"] in e for e in r["errors"]) and r["failed_files"] == 1
    rec = failures(repo)[bad["path"]]
    assert rec["state"] == "open" and rec["kind"] == "snapshot" and rec["count"] == 1
    assert rec["cls"] in ((cls,) if isinstance(cls, str) else cls)
    repo.set_setting("hub.last", {"state": "ok", "at": NOW, "manifest_at": f.manifest["generated_at"]})
    rep = health(repo, NOW)
    assert rep["status"] not in ("healthy", "off")
    assert rep["import"]["state"] == "partial" and rep["import"]["failed"][0]["path"] == bad["path"]
    assert rep["houses"][0]["scopes"]["items"]["not_imported"] == 1
    listed = rep["integrity"]["open"] + rep["integrity"]["open_transport"]
    assert [x["path"] for x in listed] == [bad["path"]]
    assert rep["recovery"]["state"] == "recovering"
    # (3) the repo serves a good copy: imported on the next sync, and the failure is closed
    fixed = f.snapshot(101, "items", lm)
    r2 = sync(repo, f, NOW + 60_000)
    assert r2["new_files"] == 1 and r2["errors"] == [] and r2["failed_files"] == 0
    assert sorted(repo.get_setting("hub.imported")) == sorted([good["sha256"], fixed["sha256"]])
    assert failures(repo)[bad["path"]]["state"] == "recovered"
    assert health(repo, NOW + 60_000)["recovery"]["state"] == "recovered"


def test_identical_duplicate_rows_are_accepted_as_blizzard_sends_them(repo):
    # 3 of 16,991,336 real auctions (Dec 2026) appear twice, each time as the very same row
    f = Feed()
    doc = auctions(101)
    doc["auctions"].append(dict(doc["auctions"][0]))
    f.snapshot(101, "items", NOW - H, doc=doc)
    r = sync(repo, f)
    assert r["new_files"] == 1 and r["errors"] == [] and r["accepted"] == 3
    assert hv.check_snapshot(doc) == {"rows": 4, "duplicates": 1}


def test_empty_house_is_data_not_a_fault(repo):
    f = Feed()
    f.snapshot(101, "commodities", NOW - H, doc={"_links": {"self": {"href": "x"}}})    # Blizzard's empty house
    f.snapshot(101, "items", NOW - H, doc={"_links": {}, "id": 101, "name": "x", "auctions": []})
    r = sync(repo, f)
    assert r["new_files"] == 2 and r["errors"] == [] and r["accepted"] == 0


def test_gzip_bomb_beyond_the_snapshot_limit(repo, monkeypatch):
    monkeypatch.setattr(hub, "LIMIT_SNAPSHOT", 1024 * 1024)
    f = Feed()
    good = f.snapshot(102, "items", NOW - H)
    bomb = b'{"auctions": [' + b" " * 30_000_000 + b"]}"
    bad = f.snapshot(101, "items", NOW - H, raw=bomb)
    assert bad["bytes"] < 100_000                              # 30 MB behind a few KB
    r = sync(repo, f)
    assert r["new_files"] == 1 and any("limit" in e for e in r["errors"])
    assert failures(repo)[bad["path"]]["cls"] == "too_large"
    assert repo.get_setting("hub.imported") == [good["sha256"]]
    assert db_counts(repo)["ingest_batch"] == 1


def test_failure_in_the_middle_of_the_write_leaves_nothing(repo, monkeypatch):
    f = Feed()
    e = f.snapshot(101, "items", NOW - H)
    real = repo._insert_ignore
    state = {"armed": True}

    def half(rows):
        real(rows)                                             # the listings are inserted...
        if state["armed"]:
            raise RuntimeError("disk full")                    # ...and the write dies before it commits
    monkeypatch.setattr(repo, "_insert_ignore", half)
    r = sync(repo, f)
    assert r["new_files"] == 0 and any("disk full" in x for x in r["errors"])
    c = db_counts(repo)
    assert (c["ingest_batch"], c["auction_observation"]) == (0, 0)       # rolled back whole
    assert repo.get_setting("hub.imported") == [] and not repo.conn.in_transaction
    assert failures(repo)[e["path"]]["cls"] == "other"
    state["armed"] = False
    r = sync(repo, f, NOW + 60_000)
    assert r["new_files"] == 1 and db_counts(repo)["auction_observation"] == 3


def test_a_file_that_keeps_failing_backs_off_and_a_new_copy_is_tried_at_once(repo):
    f = Feed()
    bad = f.snapshot(101, "items", NOW - H)
    _wrong_sha(f, bad)
    for i in range(hub.RETRY_FREE):
        sync(repo, f, NOW + i * 15 * 60_000)
    assert failures(repo)[bad["path"]]["count"] == hub.RETRY_FREE
    n = f.calls.count(bad["path"])
    r = sync(repo, f, NOW + 60 * 60_000)
    assert f.calls.count(bad["path"]) == n and r["waiting_retry"] == 1      # not downloaded again...
    assert repo.get_setting("hub.import_state")["snapshots"]["waiting_retry"] == 1
    assert failures(repo)[bad["path"]]["state"] == "open"                   # ...and still not healthy
    r = sync(repo, f, NOW + 60 * 60_000 + hub.RETRY_FAILED_AFTER_MS)
    assert f.calls.count(bad["path"]) == n + 1                              # one more try after 6 h
    fixed = f.snapshot(101, "items", NOW - H, doc=auctions(101, n=4))       # the repo publishes it again (new sha)
    r = sync(repo, f, NOW + 60 * 60_000 + hub.RETRY_FAILED_AFTER_MS + 1)
    assert r["new_files"] == 1 and repo.get_setting("hub.imported") == [fixed["sha256"]]


def test_transport_failures_are_retried_every_sync(repo):
    f = Feed()
    e = f.snapshot(101, "items", NOW - H)
    data = f.files.pop(e["path"])
    for i in range(hub.RETRY_FREE + 2):
        sync(repo, f, NOW + i * 15 * 60_000)
    assert f.calls.count(e["path"]) == hub.RETRY_FREE + 2                   # a missing file is not the file's fault
    f.files[e["path"]] = data
    assert sync(repo, f, NOW + 3 * H)["new_files"] == 1


def test_a_failed_file_that_leaves_the_repo_is_recorded_as_never_imported(repo):
    f = Feed()
    bad = f.snapshot(101, "items", NOW - H)
    _truncate(f, bad)
    sync(repo, f)
    f.manifest["snapshots"] = []                                # it expired (keep_hours) before a good copy came
    sync(repo, f, NOW + 60_000)
    assert failures(repo)[bad["path"]]["state"] == "expired"
    from goldintel.sources.pipeline_health import health
    rep = health(repo, NOW + 60_000)
    assert rep["recovery"]["state"] == "unrecovered" and rep["recovery"]["lost"] == 1


def test_failure_record_is_bounded(repo):
    f = Feed()
    for k in range(hub.FAILURES_MAX + 30):
        _truncate(f, f.snapshot(101, "items", NOW - k * 60_000))
    r = sync(repo, f)
    assert r["failed_files"] == hub.FAILURES_MAX + 30
    assert len(repo.get_setting(hub.FAILURES_KEY)) == hub.FAILURES_MAX
    assert len(r["errors"]) <= 20 and len(repo.get_setting("hub.import_state")["failed"]) <= 20


# ── manifest faults and versions ────────────────────────────────────────────
def test_snapshot_and_history_for_an_undeclared_house_are_refused(repo):
    f = Feed(houses=(101,))
    f.snapshot(101, "items", NOW - H)
    s = f.snapshot(999, "items", NOW - H)
    h = f.history(999, DAY)
    f.manifest["health"]["scopes"] = [x for x in f.manifest["health"]["scopes"] if x["house_id"] != 999]
    r = sync(repo, f)
    assert r["new_files"] == 1 and r["history_days"] == 0 and r["failed_files"] == 2
    assert s["path"] not in f.calls and h["path"] not in f.calls            # not even downloaded
    assert not repo.query("SELECT 1 FROM market WHERE market_id LIKE '%999%'")     # no market created for it
    assert db_counts(repo)["price_daily"] == 0
    assert {failures(repo)[p]["cls"] for p in (s["path"], h["path"])} == {"unknown_house"}
    assert repo.get_setting("hub.history_done") == []


def test_missing_houses_and_scopes_are_reported(repo):
    from goldintel.sources.pipeline_health import health
    f = Feed(houses=(101, 102, 103))
    f.hourly(houses=[101])
    for k in range(24):
        f.snapshot(102, "items", NOW - 30 * 60_000 - k * H)     # 102: commodities never published; 103: nothing
    sync(repo, f)
    repo.set_setting("hub.last", {"state": "ok", "at": NOW})
    rep = health(repo, NOW)
    assert rep["missing"]["houses"] == [103]
    assert {(m["house_id"], m["scope"]) for m in rep["missing"]["scopes"]} == {(102, "commodities"), (103, "items"),
                                                                              (103, "commodities")}
    assert rep["status"] == "degraded"
    assert any("house 103 items: no snapshot" in x for x in rep["reasons"])
    sc = rep["houses"][2]["scopes"]["items"]
    assert sc["published"] == 0 and sc["coverage"] == "none"
    assert sc["last_fetch_ok_at"] is None and sc["largest_gap_ms"] is None    # unknown, not 0


@pytest.mark.parametrize("mutate,reason", [
    (lambda m: m.update(format=2), "format 2"),
    (lambda m: m.update(format="1"), "format '1'"),
    (lambda m: m.pop("format"), "format None"),
    (lambda m: m["snapshots"].append(dict(m["snapshots"][0])), "listed twice"),
    (lambda m: m["snapshots"].append({**m["snapshots"][0], "path": "snapshots/101/other.json.gz", "sha256": "a" * 64}),
     "listed twice"),
    (lambda m: m["history"].append({**m["history"][0], "path": "history/101/x.json.gz"}), "listed twice"),
    (lambda m: m["snapshots"][0].update(path="../../etc/passwd"), "bad file path"),
    (lambda m: m["snapshots"][0].update(sha256="xyz"), "bad sha256"),
    (lambda m: m["snapshots"][0].update(scope="everything"), "bad text"),
    (lambda m: m["snapshots"][0].update(last_modified="yesterday"), "whole number"),
    (lambda m: m["snapshots"][0].update(house_id=-1), "whole number"),
    (lambda m: m["snapshots"][0].update(bytes=-5), "whole number"),
    (lambda m: m.update(houses={"101": "x"}), "manifest.houses"),
    (lambda m: m.update(houses=[{"id": "101"}]), "manifest.houses[0].id"),
    (lambda m: m.update(keep_hours="a day"), "keep_hours"),
    (lambda m: m.update(snapshots={"a": 1}), "expected a list"),
])
def test_bad_manifest_is_refused_whole_and_recorded(repo, mutate, reason):
    from goldintel.sources.pipeline_health import health
    f = Feed()
    f.snapshot(101, "items", NOW - H)
    f.history(101, DAY)
    mutate(f.manifest)
    with pytest.raises(ValueError, match=reason.replace("[", r"\[").replace("]", r"\]")):
        sync(repo, f)
    assert f.calls == ["manifest.json"]                         # nothing else was downloaded
    assert db_counts(repo) == {"ingest_batch": 0, "auction_observation": 0, "price_daily": 0, "demand2_daily": 0, "market": 0}
    chk = repo.get_setting("hub.manifest_check")
    assert chk["ok"] is False and reason.split("[")[0] in chk["reason"]
    assert failures(repo)["manifest.json"]["state"] == "open"
    repo.set_setting("hub.last", {"state": "error", "error": chk["reason"], "at": NOW})
    rep = health(repo, NOW)
    assert rep["status"] == "failing" and rep["manifest"]["validation"] in ("rejected", "unsupported_format")


def test_manifest_that_is_not_json_or_truncated(repo):
    f = Feed()
    good = json.dumps(f.manifest).encode()
    for body in (good[: len(good) // 2], b"<html>404</html>", b"[]", gzip.compress(good)[:40]):
        f.manifest = body
        with pytest.raises(Exception):
            sync(repo, f)
        assert repo.get_setting("hub.manifest_check")["ok"] is False
        assert db_counts(repo)["market"] == 0


def test_unreachable_repo_is_not_a_validation_verdict(repo):
    from goldintel.sources.pipeline_health import health
    f = Feed().hourly()
    sync(repo, f)
    http = HttpClient(lambda *a: Response(503, b"down"), retries=0, sleep=lambda s: None)
    with pytest.raises(Exception):
        hub.sync_hub(repo, "a/b", http, now=lambda: NOW + H)
    chk = repo.get_setting("hub.manifest_check")
    assert chk["ok"] is False and chk["kind"] == "download"
    assert "manifest.json" not in failures(repo)
    repo.set_setting("hub.last", {"state": "error", "error": "HTTP 503", "at": NOW + H})
    rep = health(repo, NOW + H)
    assert rep["manifest"]["validation"] == "not_downloaded" and rep["status"] == "failing"
    assert rep["manifest"]["generated_at"] == f.manifest["generated_at"]       # the last good one is still described


def test_format_1_0_manifest_still_imports(repo):
    """A manifest as the data repo publishes it today (no format_minor / health / pipeline /
    history_partial, items without `missing`) imports exactly as before."""
    f = Feed(minor=0)
    f.hourly(hours=3)
    f.history(101, DAY, demand2={"2770": demand_row()})
    assert set(f.manifest) == {"format", "generated_at", "region", "ruleset", "keep_hours", "attribution", "houses",
                               "snapshots", "history_days", "history", "items", "errors"}
    r = sync(repo, f)
    assert r["errors"] == [] and r["new_files"] == 12 and r["history_days"] == 1 and r["accepted"] == 36
    st = repo.get_setting("hub.manifest_state")
    assert (st["format"], st["format_minor"], st["health"], st["pipeline"], st["history_partial"]) == (1, 0, None, None, None)
    assert repo.get_setting("hub.manifest_check") == {"at": NOW, "ok": True, "kind": None, "reason": None,
                                                      "format": 1, "format_minor": 0}


def test_oldest_manifest_shape_without_optional_keys_still_imports(repo):
    f = Feed(minor=0)
    e = f.snapshot(101, "items", NOW - H)
    f.manifest = {"format": 1, "snapshots": [{k: e[k] for k in ("path", "house_id", "scope", "last_modified", "sha256")}]}
    r = sync(repo, f)
    assert r["new_files"] == 1 and r["errors"] == []


def test_unknown_additive_keys_and_a_newer_minor_are_ignored(repo):
    f = Feed(minor=7)
    f.hourly(hours=2)
    f.manifest["something_new"] = {"nested": [1, 2, 3]}
    f.manifest["snapshots"][0]["extra"] = "ignored"
    f.manifest["health"]["future_field"] = True
    r = sync(repo, f)
    assert r["errors"] == [] and r["new_files"] == 8
    assert repo.get_setting("hub.manifest_check")["format_minor"] == 7


@pytest.mark.parametrize("health_section", ["broken", {"scopes": "x"}, {"scopes": [{"house_id": "101", "scope": "items"}]},
                                            {"scopes": [{"house_id": 101, "scope": "<script>"}]}])
def test_malformed_health_section_never_blocks_prices_and_is_not_trusted(repo, health_section):
    from goldintel.sources.pipeline_health import health
    f = Feed().hourly()
    f.manifest["health"] = health_section
    r = sync(repo, f)
    assert r["errors"] == [] and r["new_files"] == 96
    st = repo.get_setting("hub.manifest_state")
    assert st["health"] is None and st["health_problem"] == "health section unreadable"
    repo.set_setting("hub.last", {"state": "ok", "at": NOW})
    rep = health(repo, NOW)
    assert rep["status"] == "degraded" and any("health section could not be read" in x for x in rep["reasons"])
    assert "<script>" not in json.dumps(rep)


def test_health_values_are_sanitised():
    m = {"health": {"status": "<b>ok</b>", "checked_at": "now", "consecutive_failed_runs": -3, "scopes": [
        {"house_id": 101, "scope": "items", "status": "failing", "last_ok": 10 ** 20, "consecutive_failures": 2.5,
         "last_error": "HTTP503; DROP TABLE", "last_error_at": 5}]}}
    h, problem = hv.read_health(m)
    assert problem is None and h["status"] == "unknown" and h["checked_at"] is None and h["consecutive_failed_runs"] is None
    assert h["scopes"][0] == {"house_id": 101, "scope": "items", "status": "failing", "last_ok": None, "last_new": None,
                              "last_modified": None, "consecutive_failures": None, "last_error": None, "last_error_at": 5}
    assert hv.read_health({}) == (None, None)
    assert hv.read_pipeline({"pipeline": {"lifecycle_sha256": "nope", "demand_version": 2}}) == {
        "fetcher": None, "history_format": None, "demand_version": 2, "lifecycle_sha256": None}
    assert hv.read_partial({"history_partial": [{"house_id": 1, "day": 5, "snapshots": 3}, "x", {"house_id": 1}]}) == [
        {"house_id": 1, "day": 5, "snapshots": 3}]
    assert hv.read_partial({}) is None


# ── history faults ───────────────────────────────────────────────────────────
def _hist_doc(mutate):
    def apply(f: Feed, e: dict) -> None:
        doc = json.loads(gzip.decompress(f.files[e["path"]]))
        mutate(doc)
        sha = f.put(e["path"], doc)
        e["sha256"] = sha
        next(h for h in f.manifest["history"] if h["path"] == e["path"])["sha256"] = sha
    return apply


HISTORY_FAULTS = [
    ("truncated gzip", _truncate, "truncated"),
    ("wrong sha256", lambda f, e: f.files.__setitem__(e["path"], gzip.compress(b'{"day": 1}')), "checksum"),
    ("negative price", _hist_doc(lambda d: d["items"].update({"2771": [-1] + row()[1:]})), "invalid_value"),
    ("absurd price", _hist_doc(lambda d: d["items"].update({"2771": [10 ** 13] + row()[1:]})), "invalid_value"),
    ("text in a number", _hist_doc(lambda d: d["items"].update({"2771": ["12"] + row()[1:]})), "invalid_value"),
    ("bad item key", _hist_doc(lambda d: d["items"].update({"2771|<script>": row()})), "invalid_value"),
    ("unknown layout", _hist_doc(lambda d: d.update(fields=["min_unit"])), "invalid_value"),
    ("another day than listed", _hist_doc(lambda d: d.update(day=DAY - 9)), "mismatch"),
    ("another house than listed", _hist_doc(lambda d: d.update(house_id=102)), "mismatch"),
    ("negative demand", _hist_doc(lambda d: d.update(demand2={"2770": [-1] + demand_row()[1:]})), "invalid_value"),
]


@pytest.mark.parametrize("name,fault,cls", HISTORY_FAULTS, ids=[x[0] for x in HISTORY_FAULTS])
def test_bad_history_file_changes_nothing_and_recovers(repo, name, fault, cls):
    f = Feed()
    bad = f.history(101, DAY, items={"2770": row(1000), "2771": row(2000)}, demand2={"2770": demand_row()})
    good = f.history(102, DAY, items={"2770": row(3000)})
    fault(f, bad)
    r = sync(repo, f)
    assert r["history_days"] == 1 and r["failed_files"] == 1, r["errors"]
    rows = repo.query("SELECT market_id, item_key FROM price_daily")
    assert len(rows) == 1 and "house-102" in rows[0]["market_id"]          # one good row in a bad file is not kept either
    assert db_counts(repo)["demand2_daily"] == 0
    assert repo.get_setting("hub.history_done") == [good["sha256"]]
    assert failures(repo)[bad["path"]]["cls"] == cls and failures(repo)[bad["path"]]["kind"] == "history"
    assert not repo.conn.in_transaction
    fixed = f.history(101, DAY, items={"2770": row(1000), "2771": row(2000)}, demand2={"2770": demand_row()})
    r = sync(repo, f, NOW + 60_000)
    assert r["history_days"] == 1 and r["errors"] == []
    assert sorted(repo.get_setting("hub.history_done")) == sorted([good["sha256"], fixed["sha256"]])
    assert db_counts(repo)["price_daily"] == 3 and db_counts(repo)["demand2_daily"] == 1
    assert failures(repo)[bad["path"]]["state"] == "recovered"


def test_history_gzip_bomb_beyond_the_limit(repo, monkeypatch):
    monkeypatch.setattr(hub, "LIMIT_HISTORY", 1024 * 1024)
    f = Feed()
    e = f.history(101, DAY)
    f.files[e["path"]] = gzip.compress(b" " * 40_000_000)
    r = sync(repo, f)
    assert r["history_days"] == 0 and failures(repo)[e["path"]]["cls"] == "too_large"
    assert db_counts(repo)["price_daily"] == 0 and repo.get_setting("hub.history_done") == []


def test_history_write_failure_rolls_the_whole_day_back(repo, monkeypatch):
    f = Feed()
    f.history(101, DAY, items={"2770": row(), "2771": row()}, demand2={"2770": demand_row()})
    monkeypatch.setattr(hub, "add_demand_rows", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    r = sync(repo, f)                                           # the price rows were written before this failed
    assert r["history_days"] == 0 and any("boom" in x for x in r["errors"])
    assert db_counts(repo)["price_daily"] == 0 and repo.get_setting("hub.history_done") == []


# ── partial day -> finished day: replaced, never counted twice ──────────────
def _own_rollup(repo, market, day, price, snaps, source="blizzard_api"):
    repo.conn.execute("INSERT INTO price_daily (market_id, item_key, day, min_unit, median_unit, market_value, units_listed, "
                      "listings, snapshots, outliers_removed, sources, confidence, computed_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (market, "2770", day, price, price, price, 10, 2, snaps, 0, source, 0.5, 1))
    repo.commit()


def _daily(repo):
    return [dict(r) for r in repo.query("SELECT day, median_unit, snapshots, sources FROM price_daily WHERE item_key='2770' ORDER BY day")]


def test_partial_day_is_replaced_by_the_finished_day_not_added(repo):
    f = Feed(houses=(101,))
    market = hub.house_market(repo, "us", 101, "House 101")
    # the day in progress: this app rolled up the 6 hourly snapshots it had imported so far
    _own_rollup(repo, market, DAY, price=900, snaps=6)
    # the data repo does not list a day in progress, so nothing is imported for it yet
    f.manifest["history_partial"] = [{"house_id": 101, "day": DAY, "snapshots": 12}]
    r = sync(repo, f)
    assert r["history_days"] == 0 and _daily(repo) == [{"day": DAY, "median_unit": 900, "snapshots": 6, "sources": "blizzard_api"}]
    # the day ends and the repo publishes it from all 24 snapshots: it replaces the partial rollup
    f.manifest["history_partial"] = []
    f.history(101, DAY, items={"2770": row(1000, snaps=24)}, demand2={"2770": demand_row(2.0)})
    r = sync(repo, f, NOW + H)
    assert r["history_days"] == 1
    assert _daily(repo) == [{"day": DAY, "median_unit": 1000, "snapshots": 24, "sources": hub.REPO_SOURCE}]   # one row
    d = repo.query("SELECT source, sales_est FROM demand2_daily WHERE item_key='2770' AND day=?", (DAY,))
    assert [(x["source"], x["sales_est"]) for x in d] == [("repo", 2.0)]
    # the same manifest again: already imported, nothing changes
    r = sync(repo, f, NOW + 2 * H)
    assert r["history_days"] == 0 and len(_daily(repo)) == 1


def test_a_day_published_again_replaces_the_earlier_one(repo):
    f = Feed(houses=(101,))
    f.history(101, DAY, items={"2770": row(1000, snaps=24)}, demand2={"2770": demand_row(2.0)})
    sync(repo, f)
    # published again with corrected numbers (same snapshots): the repo row is replaced, demand is not summed
    f.history(101, DAY, items={"2770": row(1100, snaps=24)}, demand2={"2770": demand_row(5.0)})
    r = sync(repo, f, NOW + H)
    assert r["history_days"] == 1 and r["history_rows"] == 1
    assert _daily(repo) == [{"day": DAY, "median_unit": 1100, "snapshots": 24, "sources": hub.REPO_SOURCE}]
    d = repo.query("SELECT sales_est FROM demand2_daily WHERE item_key='2770' AND day=?", (DAY,))
    assert [x["sales_est"] for x in d] == [5.0]
    # a later copy built from fewer snapshots never replaces the fuller one
    f.history(101, DAY, items={"2770": row(700, snaps=5)})
    sync(repo, f, NOW + 2 * H)
    assert _daily(repo)[0]["median_unit"] == 1100


def test_own_rollup_with_as_many_snapshots_is_kept(repo):
    f = Feed(houses=(101,))
    market = hub.house_market(repo, "us", 101, "House 101")
    _own_rollup(repo, market, DAY, price=900, snaps=24)                    # this app saw every snapshot itself
    _own_rollup(repo, market, DAY - 1, price=800, snaps=3, source="addon")    # and scanned in game the day before
    f.history(101, DAY, items={"2770": row(1000, snaps=24)})
    f.history(101, DAY - 1, items={"2770": row(1000, snaps=24)})
    sync(repo, f)
    assert [(x["median_unit"], x["sources"]) for x in _daily(repo)] == [(800, "addon"), (900, "blizzard_api")]


# ── contract: the documents this importer reads ─────────────────────────────
def test_contract_manifest_snapshot_history_documents(repo):
    f = Feed()
    f.hourly(hours=2)
    f.days(DAY - 2, DAY)
    m = json.loads(json.dumps(f.manifest))
    hv.check_manifest(m)
    assert m["format"] in hv.SUPPORTED_FORMATS and hv.manifest_houses(m) == {101, 102}
    h, problem = hv.read_health(m)
    assert problem is None and {(e["house_id"], e["scope"]) for e in h["scopes"]} == {
        (101, "items"), (101, "commodities"), (102, "items"), (102, "commodities")}
    for s in m["snapshots"]:
        raw = gzip.decompress(f.files[s["path"]])
        assert hashlib.sha256(raw).hexdigest() == s["sha256"]              # sha256 is of the decompressed bytes
        assert hv.check_snapshot(json.loads(raw))["rows"] == 3
    for e in m["history"]:
        doc = json.loads(gzip.decompress(f.files[e["path"]]))
        assert doc["fields"] == hub.HISTORY_FIELDS and doc["demand2_fields"] == lifecycle.FIELDS
        assert (doc["house_id"], doc["day"]) == (e["house_id"], e["day"])
        hv.check_history(doc, hub.HISTORY_FIELDS, hub.DEMAND_FIELDS)
    r = sync(repo, f)
    assert r["errors"] == [] and r["new_files"] == 8 and r["history_days"] == 6
    assert r["attribution"] == ATTRIBUTION


def test_classify_names():
    from goldintel.sources.http import HttpError
    assert hub.classify(ValueError("checksum mismatch")) == "checksum"
    assert hub.classify(ValueError("truncated gzip data")) == "truncated"
    assert hub.classify(ValueError("decompressed size over the 192 MB limit")) == "too_large"
    assert hub.classify(hv.Invalid("rejected: x: y")) == "invalid_value"
    assert hub.classify(HttpError(404, "https://x/y")) == "http"
    assert hub.classify(TimeoutError()) == "network"
    assert hub.classify(KeyError("x")) == "other"
    assert set(hub.INTEGRITY) >= {"checksum", "truncated", "too_large", "invalid_json", "invalid_value"}
