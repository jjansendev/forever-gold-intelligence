"""GI-006 / GI-024 / GI-025: the shared data repo is restricted to GitHub, every imported value is
validated (a bad file is rejected whole), gzip output is capped, and a failed recipe import never
empties the catalog. The hostile cases are the audit's scratch/security/hub_poison.py PoC."""
import gzip
import hashlib
import json
import os
from pathlib import Path

import pytest

from goldintel.api.server import ApiError, App
from goldintel.db.repository import SQLiteRepository
from goldintel.sources import hub, hub_validate as hv
from goldintel.sources.http import HttpClient, Response, gunzip_limited

DAY = 20_400
BASE = "https://raw.githubusercontent.com/a/b/data/"


@pytest.fixture
def repo(tmp_path):
    r = SQLiteRepository(str(tmp_path / "gi.db"))
    r.set_setting("hub.all_houses", True)
    yield r
    r.close()


def seed_catalog(repo, n_recipes=50, n_items=500):
    hub.import_recipe_catalog(repo, {"format": 1, "recipes": [
        {"id": i, "name": f"r{i}", "profession": "Tailoring", "skill": 197, "reagents": [[2589, 1]],
         "yellow": 1, "green": 2, "grey": 3} for i in range(1, n_recipes + 1)],
        "items": {str(i): {"name": f"item{i}", "sell": 5} for i in range(1, n_items + 1)}})


def counts(repo):
    return (repo.one("SELECT COUNT(*) n FROM recipe_catalog")["n"], repo.one("SELECT COUNT(*) n FROM catalog_item")["n"])


class Feed:
    """A fake data repo on raw.githubusercontent.com."""

    def __init__(self):
        self.files, self.manifest = {}, {"format": 1, "region": "us", "generated_at": 1, "snapshots": [], "history": []}

    def put(self, path, obj, raw=None):
        raw = raw if raw is not None else json.dumps(obj).encode()
        self.files[path] = gzip.compress(raw)
        return hashlib.sha256(raw).hexdigest()

    def history(self, items, day=DAY, house=1, **extra):
        doc = {"day": day, "fields": hub.HISTORY_FIELDS, "items": items, **extra}
        path = f"history/{house}/{day}.json.gz"
        self.manifest["history"].append({"house_id": house, "house_name": "H", "day": day, "path": path,
                                         "sha256": self.put(path, doc)})

    def client(self):
        def transport(method, url, headers, body, timeout):
            rel = url.split(BASE, 1)[1].split("?")[0]
            if rel == "manifest.json":
                return Response(200, json.dumps(self.manifest).encode())
            return Response(200, self.files[rel]) if rel in self.files else Response(404, b"nf")
        return HttpClient(transport, retries=0, sleep=lambda s: None)


def row(price=1000, snaps=3):
    #       min    p10    median mean   max    mv     units listings snaps outl thin
    return [price, price, price, price, price, price, 10, 2, snaps, 0, 0]


# ── URL restriction ──────────────────────────────────────────────────────────
@pytest.mark.parametrize("spec", ["https://attacker.example/feed", "http://raw.githubusercontent.com/a/b/data",
                                  "https://raw.githubusercontent.com.evil.example/a/b/data",
                                  "https://raw.githubusercontent.com/a/../b/data", "a/..", "../x", "a/b/c",
                                  "https://raw.githubusercontent.com/a/b", "file:///etc/passwd", "a b/c"])
def test_hub_url_must_be_github(spec):
    with pytest.raises(ValueError):
        hub.base_url(spec)


def test_hub_url_forms_accepted():
    assert hub.base_url("jjansendev/Gold-Intel-Database") == "https://raw.githubusercontent.com/jjansendev/Gold-Intel-Database/data/"
    assert hub.base_url("https://raw.githubusercontent.com/me/fork/main") == "https://raw.githubusercontent.com/me/fork/main/"
    assert hub.canonical_spec("https://raw.githubusercontent.com/me/fork/data/") == "me/fork"
    assert hub.canonical_spec(" me/fork ") == "me/fork"


def test_hub_settings_change_needs_confirmation(tmp_path, monkeypatch):
    monkeypatch.delenv("GOLDINTEL_HUB", raising=False)
    from goldintel.db.repository import SQLiteRepository as R
    R(str(tmp_path / "a.db")).close()
    app = App(str(tmp_path / "a.db"))
    post = lambda b: app.dispatch("POST", "/api/hub", {}, json.dumps(b).encode())  # noqa: E731
    with pytest.raises(ApiError) as e:
        post({"repo": "https://attacker.example/feed", "enabled": True, "confirm": True})
    assert e.value.status == 400
    with pytest.raises(ApiError) as e:
        post({"repo": "someone/else", "enabled": True})
    assert e.value.status == 409 and "Confirm" in str(e.value)
    assert app.services().repo.get_setting("hub.repo") is None             # unchanged
    assert post({"repo": "someone/else", "enabled": True, "confirm": True})["repo"] == "someone/else"
    assert post({"repo": "someone/else", "enabled": True})["repo"] == "someone/else"   # same repo again: fine
    assert post({"repo": hub.DEFAULT_REPO, "enabled": True})["repo"] == hub.DEFAULT_REPO   # back to default: fine
    st = app.dispatch("GET", "/api/hub", {}, b"")
    assert st["default_repo"] == hub.DEFAULT_REPO


# ── value validation ─────────────────────────────────────────────────────────
def test_poisoned_history_rejected_whole(repo):
    f = Feed()
    f.history({"9000001": ["-5", -1, "DROP TABLE", 1e308, None, -999999999, "x", 1, 999, 0, 0],
               "2589": row()})                               # one good row in a bad file
    r = hub.sync_hub(repo, "a/b", f.client())
    assert r["history_days"] == 0 and any("rejected" in e for e in r["errors"])
    assert repo.one("SELECT COUNT(*) n FROM price_daily")["n"] == 0
    assert repo.get_setting("hub.history_done") == []         # not marked done: retried, and visible


@pytest.mark.parametrize("bad", [
    {"2589": [-1] + row()[1:]},                              # negative price
    {"2589": [10 ** 13] + row()[1:]},                        # absurd price
    {"2589": [1.5] + row()[1:]},                             # fractional copper
    {"2589": [True] + row()[1:]},                            # bool is not a number here
    {"2589": row()[:-1]},                                    # wrong length
    {"2589": row()[:8] + [None] + row()[9:]},                # snapshots unknown
    {"2589": row()[:10] + [2]},                              # thin must be 0/1
    {"not-a-key": row()},
    {"2589|<script>": row()},
])
def test_history_value_checks(repo, bad):
    f = Feed()
    f.history(bad)
    r = hub.sync_hub(repo, "a/b", f.client())
    assert r["history_days"] == 0 and r["errors"]


def test_legitimate_edge_values_imported_and_labelled(repo):
    f = Feed()
    edge = [0, 0, None, 0, 99_999_999_999, 0, 0, 0, 1, 0, 1]   # zero and unknown stats, the AH's max price
    f.history({"2589": edge, "15485|bz:12744;": row(), "273141|bz:;28=5237": row()},
              demand2_fields=hub.DEMAND_FIELDS, demand2={"2589": [0.5] + [0] * (len(hub.DEMAND_FIELDS) - 1)})
    r = hub.sync_hub(repo, "a/b", f.client())
    assert r["errors"] == [] and r["history_rows"] == 3
    rows = {x["item_key"]: dict(x) for x in repo.query("SELECT * FROM price_daily")}
    assert rows["2589"]["max_unit"] == 99_999_999_999 and rows["2589"]["median_unit"] is None
    assert {x["sources"] for x in rows.values()} == {hub.REPO_SOURCE}       # told apart from own data


def test_own_data_wins_over_repo_rows(repo):
    f = Feed()
    f.history({"2589": row(price=5000, snaps=24)})
    m = hub.house_market(repo, "us", 1, "H")
    repo.conn.execute("INSERT INTO price_daily (market_id, item_key, day, median_unit, units_listed, listings, snapshots, "
                      "outliers_removed, sources, confidence, computed_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                      (m, "2589", DAY, 777, 5, 1, 2, 0, "addon", 0.5, 1))
    repo.commit()
    hub.sync_hub(repo, "a/b", f.client())
    assert repo.one("SELECT median_unit, sources FROM price_daily WHERE item_key='2589'")["sources"] == "addon"


def test_bad_manifest_rejected(repo):
    f = Feed()
    f.manifest["history"].append({"house_id": 1, "day": DAY, "path": "../../other/repo/x.json.gz", "sha256": "0" * 64})
    with pytest.raises(ValueError, match="rejected"):
        hub.sync_hub(repo, "a/b", f.client())
    f.manifest["history"] = []
    f.manifest["snapshots"] = [{"house_id": -1, "path": "s/x.json.gz", "sha256": "0" * 64, "scope": "items", "last_modified": 1}]
    with pytest.raises(ValueError, match="rejected"):
        hub.sync_hub(repo, "a/b", f.client())


def test_bad_items_file_changes_nothing(repo):
    f = Feed()
    repo.upsert_item(2589, name="Linen Cloth", source="addon", updated_at=1)
    repo.commit()
    f.manifest["items"] = {"path": "items.json.gz", "sha256": f.put("items.json.gz", {
        "2589": {"name": "Linen", "source": "blizzard_static_forever", "sell_price": 13},
        "2590": {"name": "X", "source": "blizzard_static_forever", "sell_price": -50}})}
    r = hub.sync_hub(repo, "a/b", f.client())
    assert any(e.startswith("items:") for e in r["errors"])
    assert repo.get_setting("hub.items_sha") is None
    assert repo.one("SELECT 1 FROM item WHERE item_id=2590") is None


# ── recipe catalog: never wiped ─────────────────────────────────────────────
def test_bad_recipe_file_leaves_the_catalog_intact(repo):
    seed_catalog(repo)
    assert counts(repo) == (50, 500)
    f = Feed()
    bad = {"format": 1, "recipes": [{"id": 1, "name": "x", "profession": 1, "skill": 1, "reagents": [], "yellow": 1,
                                     "green": 2, "grey": 3}], "items": {"1": {"name": "ok"}, "not-an-int": {"name": "boom"}}}
    sha = f.put("recipes.json.gz", bad)
    f.manifest["recipes"] = {"path": "recipes.json.gz", "sha256": sha}
    r = hub.sync_hub(repo, "a/b", f.client())
    assert any(e.startswith("recipes:") for e in r["errors"])
    repo.close()
    again = SQLiteRepository(repo.path)
    assert counts(again) == (50, 500) and again.get_setting("hub.recipes_sha") is None
    again.close()


@pytest.mark.parametrize("bad", [
    {"recipes": [{"id": 1, "name": "x", "profession": "T", "skill": 1, "reagents": [[1, -2]], "yellow": 1, "green": 2, "grey": 3}]},
    {"recipes": [{"id": "1", "name": "x", "profession": "T", "skill": 1, "reagents": [], "yellow": 1, "green": 2, "grey": 3}]},
    {"recipes": [{"id": 1, "name": "x", "profession": "T", "skill": 1, "reagents": [], "green": 2, "grey": 3}]},
    {"recipes": [], "items": {"5": {"name": "x", "sell": -1}}},
    {"recipes": [], "items": {"5": {"name": "x", "st": {"str": "DROP"}}}},
    {"recipes": []},                                        # an empty file over a full catalog
])
def test_recipe_value_checks(repo, bad):
    seed_catalog(repo)
    with pytest.raises(ValueError):
        hub.import_recipe_catalog(repo, {"format": 1, **bad})
    assert counts(repo) == (50, 500)


def test_failure_during_the_swap_rolls_back(repo, monkeypatch):
    seed_catalog(repo)
    real = hub._replace_catalog

    def broken(*a):
        real(*a)
        raise RuntimeError("disk full")
    monkeypatch.setattr(hub, "_replace_catalog", broken)
    with pytest.raises(RuntimeError):
        seed_catalog(repo, 3, 3)
    assert counts(repo) == (50, 500)
    monkeypatch.setattr(hub, "_replace_catalog", real)
    seed_catalog(repo, 3, 4)                                   # a good file still replaces it
    assert counts(repo) == (3, 4)


# ── gzip bomb ────────────────────────────────────────────────────────────────
def test_gzip_bomb_stops_at_the_limit(repo, monkeypatch):
    bomb = gzip.compress(b"\0" * 100_000_000)              # 97 KB -> 100 MB (the audit's 1029:1 case)
    assert len(bomb) < 200_000
    with pytest.raises(ValueError, match="limit"):
        gunzip_limited(bomb, 10 * 1024 * 1024)
    monkeypatch.setattr(hub, "LIMIT_HISTORY", 10 * 1024 * 1024)
    f = Feed()
    f.files["history/1/b.json.gz"] = bomb
    f.manifest["history"].append({"house_id": 1, "day": DAY, "path": "history/1/b.json.gz", "sha256": "0" * 64})
    r = hub.sync_hub(repo, "a/b", f.client())
    assert r["history_days"] == 0 and any("limit" in e for e in r["errors"])
    assert gunzip_limited(gzip.compress(b"abc") + gzip.compress(b"def"), 10) == b"abcdef"


def test_limits_above_the_largest_real_files():
    # sizes of the real data repo (Nov 2026): history 31 MB, snapshot 20 MB, recipes 3.2 MB, items 1.4 MB
    assert hub.LIMIT_HISTORY > 31_013_224 * 4 and hub.LIMIT_SNAPSHOT > 19_701_475 * 4
    assert hub.LIMIT_CATALOG > 3_187_530 * 4 and hub.LIMIT_MANIFEST > 138_867 * 4


REAL = Path(os.environ.get("GOLDINTEL_TEST_DATAREPO", "/tmp/gidata"))


@pytest.mark.skipif(not (REAL / "manifest.json").exists(), reason="no local copy of the data repo")
def test_real_data_repo_passes_validation():
    """No false rejections on the real published files (a local checkout of the data branch)."""
    def load(p, limit):
        return json.loads(hub._gunzip(p.read_bytes(), limit))
    m = load(REAL / "manifest.json", hub.LIMIT_MANIFEST)
    hv.check_manifest(m)
    for h in m["history"]:
        p = REAL / h["path"]
        if p.exists():
            hv.check_history(load(p, hub.LIMIT_HISTORY), hub.HISTORY_FIELDS, hub.DEMAND_FIELDS)
    hv.check_items(load(REAL / "items.json.gz", hub.LIMIT_CATALOG))
    rec = load(REAL / "recipes.json.gz", hub.LIMIT_CATALOG)
    hv.check_recipes(rec)
