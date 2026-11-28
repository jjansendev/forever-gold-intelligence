"""Item-level ages in GoldIntelData.lua after a quick write (follow-up to the `ob` fix of the core lists).

Every `ag` under markets (item rows field 10, recipe rows field 6, deals/cross rows) counts minutes back
from the file's `t` (Data.lua D.rowAge: ag * 60 + the file's age). The quick write (Send to game) keeps
those rows from the last full build but moves `t` on, so an item priced 3 h before a build looked
3 h old however long after the build you sent the cart. Now the quick write re-bases them: the
observation time implied by the file (t - ag * 60) is the same as in the full build, within the
minute the format rounds to.

Data: tools/make_sample_db.py (SYNTHETIC).
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
from make_sample_db import build as sample_db

from goldintel.companion import datafile
from goldintel.companion.svparser import parse_saved_variables
from goldintel.db.repository import SQLiteRepository, now_ms
from goldintel.services import Services


def _implied_obs(data: dict) -> dict:
    """{(kind, list, key): unix s observed} for every item and recipe row with an age, as the addon dates
    it (t - ag * 60)."""
    out = {}
    for kind, mk in data["markets"].items():
        for lst, i in (("items", 9), ("recipes", 5)):
            for k, row in (mk.get(lst) or {}).items():
                f = row.split(",")
                if len(f) > i and f[i]:
                    out[(kind, lst, int(k))] = data["t"] - int(f[i]) * 60
        for lst in ("deals", "cross"):
            for r in mk.get(lst) or []:
                if r.get("ag") is not None:
                    out[(kind, lst, r["id"])] = data["t"] - r["ag"] * 60
    return out


def test_quick_write_keeps_item_observation_times(tmp_path):
    db = sample_db(str(tmp_path / "s.db"))
    now = now_ms()
    repo = SQLiteRepository(db)
    svc = Services(repo, clock=lambda: now)
    built = datafile.build(svc, now)
    repo.close()
    # an item priced 3 h before the build (the sample's items are all from the newest scan, ag blank)
    horde = built["markets"]["horde"]
    k = next(iter(horde["items"]))
    f = (horde["items"][k].split(",") + [""] * 11)[:11]
    f[9] = "180"
    horde["items"][k] = ",".join(f)
    datafile.save_cache(db, built)
    before = _implied_obs(built)
    assert any(x[1] == "items" for x in before) and any(x[1] == "recipes" for x in before)
    out = tmp_path / "GoldIntelData.lua"
    for later in (now + 2 * 3600_000, now + 5 * 3600_000 + 59_000):      # twice: no drift from the cache
        assert datafile.quick_write(db, out, now=later)
        data = parse_saved_variables(out.read_bytes())["GoldIntelData"]
        assert data["t"] == later // 1000
        after = _implied_obs(data)
        assert after.keys() == before.keys()
        for key, ob in before.items():
            assert abs(after[key] - ob) < 60, (key, ob, after[key])           # was: (later - build) younger
        assert data["markets"]["horde"]["items"][k].split(",")[9] == str((180 * 60 + (later - now) // 1000) // 60)
    # the cache keeps the build's own ages
    cached = datafile.load_cache(datafile.cache_path(db).read_text())
    assert cached["t"] == built["t"] and _implied_obs(cached) == before


def test_rebase_ages_every_row_kind():
    data = {"t": 1000, "markets": {"horde": {
        "items": {1: "10,9,0,8,,Mt2,1.5,40,7,30,12", 2: "10,9,0,8,", 3: "10,9,0,8,,,,,,,11"},
        "recipes": {5: "100,20,7,40,M,90", 6: "100,20,7"},
        "deals": [{"id": 1, "ag": 30, "ob": 1}], "cross": [{"id": 2, "ag": 0}],
        "shopping": [{"id": 3, "ag": 5}]}}}
    datafile.rebase_ages(data, 7230)                    # 2 h 30 s
    mk = data["markets"]["horde"]
    assert mk["items"] == {1: "10,9,0,8,,Mt2,1.5,40,7,150,12", 2: "10,9,0,8,", 3: "10,9,0,8,,,,,,,11"}
    assert mk["recipes"] == {5: "100,20,7,40,M,210", 6: "100,20,7"}
    assert mk["deals"][0] == {"id": 1, "ag": 150, "ob": 1} and mk["cross"][0]["ag"] == 120
    assert mk["shopping"][0]["ag"] == 5                 # rebuilt at the quick write: untouched
    datafile.rebase_ages(data, 0)
    assert mk["items"][1].split(",")[9] == "150"


def test_cache_round_trip_restores_exactly_the_int_keys(tmp_path):
    """GI-105 (INT-021): the cache used to turn EVERY all-digit string key into an int ("007" -> 7),
    and left negative int keys (a variant's suffix id) strings. Now the maps keyed by number are
    recorded at save time and only their keys come back as ints."""
    data = {"t": 5, "markets": {"horde": {"items": {2589: "1,2", 7: "3"}, "vars": {2589: {-12: "a", 30: "b"}},
                                          "names": {"007": "agent", "12": "a string key"}}},
            "ack": {"6b0735b2-0": {"t": 1}}, "ext": {"v": 1, "s": {"houses": {"horde": {"rows": [{"m": {3: 1}}]}}}},
            "vendor": {}}
    db = str(tmp_path / "x.db")
    datafile.save_cache(db, data)
    back = datafile.load_cache(datafile.cache_path(db).read_text())
    assert back == data
    assert datafile.render(back) == datafile.render(data)
    # an old cache (no int-key list) still loads the old way
    import json
    legacy = datafile.load_cache(json.dumps({"markets": {"horde": {"items": {"2589": "1"}}}}))
    assert legacy == {"markets": {"horde": {"items": {2589: "1"}}}}
