"""Your disenchant rates (disenchanting/rates.py) and the one disenchant outcome (disenchanting/outcome.py):
blending by hand, the outcome's values by hand, and that the item tooltip / Item page, the Disenchant finder,
the levelling planner's made-item credit, the in-game data file and the API all use them, labelled.
All ids and prices SYNTHETIC except the Classic material ids (market/disenchant.py)."""
import json

import pytest

from goldintel.crafting.madecredit import de_value
from goldintel.db.repository import SQLiteRepository
from goldintel.disenchanting import rates as R
from goldintel.disenchanting import records
from goldintel.disenchanting.outcome import de_outcome
from goldintel.market.disenchant import ClassicDisenchantTable
from goldintel.market.quote import PriceQuote
from goldintel.markets import canonical_market
from goldintel.services import Services

D, H = 86_400_000, 3_600_000
NOW = 1_795_000_000_000
HO = "forever.us.pvp.horde"
DUST, LESSER, GREATER, SHARD = 10940, 10938, 10939, 10978      # Strange Dust, Lesser / Greater Magic Essence, Small Glimmering Shard
CLOAK, WAND = 9_500_001, 9_500_002
T = ClassicDisenchantTable()
ARMOUR_12 = {"class_id": 4, "subclass_id": 1, "quality": 2, "item_level": 12}    # band classic-4-2-5
ARMOUR_18 = {"class_id": 4, "subclass_id": 1, "quality": 2, "item_level": 18}    # band classic-4-2-16


@pytest.fixture(autouse=True)
def _fresh():
    R.forget()
    yield
    R.forget()


# ── blending, by hand ──────────────────────────────────────────────────────────
def obs(n, units, hits, lo, hi):
    return {"n": n, "units": units, "hits": hits, "lo": lo, "hi": hi}


def by_id(r):
    return {m["item_id"]: m for m in r["mats"]}


def test_typical_rates_carry_chance_and_quantity_range():
    typ = {m["item_id"]: m for m in T.typical("classic-4-2-5")}
    # Classic uncommon armour 5-15: dust 75% x 1-2 (1.5 avg) = 1.125 a disenchant; lesser essence 20% x 1-2 = 0.3
    assert typ[DUST] == {"item_id": DUST, "per": 1.125, "chance": 0.75, "lo": 1, "hi": 2}
    assert typ[LESSER]["per"] == pytest.approx(0.3) and typ[LESSER]["chance"] == 0.2
    typ = {m["item_id"]: m for m in T.typical("classic-4-2-21")}
    assert (typ[DUST]["lo"], typ[DUST]["hi"]) == (4, 6)         # 21-25: 4-6 dust (5 avg)


def test_blend_below_min_n_uses_the_credibility_weight():
    o = obs(5, {DUST: 10, LESSER: 2, SHARD: 1}, {DUST: 4, LESSER: 1, SHARD: 1}, {DUST: 2, LESSER: 2, SHARD: 1},
            {DUST: 3, LESSER: 2, SHARD: 1})
    r = R.blend(T.typical("classic-4-2-5"), o, min_n=20, k=20)
    assert (r["source"], r["label"], r["n"], r["weight"]) == ("blended", "blended", 5, 0.2)   # w = 5 / (5 + 20)
    m = by_id(r)
    # dust: 0.2 x 10/5 + 0.8 x 1.125 = 1.3; chance 0.2 x 4/5 + 0.8 x 0.75 = 0.76; range 1-3 (typical 1-2, yours 2-3)
    assert m[DUST]["per"] == pytest.approx(1.3) and m[DUST]["chance"] == pytest.approx(0.76)
    assert (m[DUST]["lo"], m[DUST]["hi"]) == (1, 3)
    # lesser essence: 0.2 x 0.4 + 0.8 x 0.3 = 0.32; chance 0.2 x 0.2 + 0.8 x 0.2 = 0.2
    assert m[LESSER]["per"] == pytest.approx(0.32) and m[LESSER]["chance"] == pytest.approx(0.2)
    # a shard the table doesn't have for this band: 0.2 x 1/5 = 0.04, chance 0.04
    assert m[SHARD]["per"] == pytest.approx(0.04) and m[SHARD]["chance"] == pytest.approx(0.04)
    assert [x["item_id"] for x in r["mats"]] == [DUST, LESSER, SHARD]          # largest first


def test_enough_disenchants_use_yours_alone_and_none_or_off_use_typical():
    o = obs(25, {DUST: 50, LESSER: 5}, {DUST: 20, LESSER: 5}, {DUST: 2, LESSER: 1}, {DUST: 3, LESSER: 1})
    r = R.blend(T.typical("classic-4-2-5"), o, min_n=20)
    assert (r["source"], r["label"], r["weight"]) == ("yours", "your rates (25)", 1.0)
    m = by_id(r)
    assert m[DUST]["per"] == 2.0 and m[DUST]["chance"] == 0.8 and (m[DUST]["lo"], m[DUST]["hi"]) == (2, 3)
    assert m[LESSER]["per"] == 0.2 and m[LESSER]["chance"] == 0.2
    assert R.blend(T.typical("classic-4-2-5"), o, use_mine=False)["source"] == "typical"
    t = R.blend(T.typical("classic-4-2-5"), None)
    assert (t["source"], t["label"], t["n"]) == ("typical", "typical", 0)
    assert by_id(t)[DUST]["per"] == 1.125
    # the minimum is configurable: 25 disenchants are not enough at 30 -> blended, w = 25 / 45
    b = R.blend(T.typical("classic-4-2-5"), o, min_n=30)
    assert b["source"] == "blended" and b["weight"] == pytest.approx(25 / 45, abs=1e-4)


def test_blend_with_an_unknown_typical_chance_keeps_it_unknown():
    typ = [{"item_id": DUST, "per": 1.0, "chance": None, "lo": None, "hi": None}]
    r = R.blend(typ, obs(4, {DUST: 8}, {DUST: 4}, {DUST: 2}, {DUST: 2}), min_n=20, k=20)
    m = by_id(r)[DUST]
    assert m["chance"] is None and m["per"] == pytest.approx(4 / 24 * 2 + 20 / 24 * 1.0, abs=1e-4)
    assert (m["lo"], m["hi"]) == (2, 2)


# ── the one outcome, by hand ───────────────────────────────────────────────────
def test_outcome_values_each_material_and_the_total_by_hand():
    price = {DUST: 200, LESSER: 1000}.get
    o = de_outcome(ARMOUR_12, T, price, cut=0.05)
    # 1.125 x 200 + 0.3 x 1000 = 225 + 300 = 525 before the cut; 498.75 -> 499 after the 5% cut
    assert (o["value"], o["net"], o["priced_share"], o["unpriced"]) == (525, 499, 1.0, [])
    m = {x["item_id"]: x for x in o["materials"]}
    assert (m[DUST]["chance"], m[DUST]["lo"], m[DUST]["hi"], m[DUST]["per"]) == (0.75, 1, 2, 1.125)
    assert m[DUST]["when"] == 1.5                               # 1.125 / 0.75: units when it comes
    assert (m[DUST]["unit"], m[DUST]["net_unit"], m[DUST]["value"], m[DUST]["net_value"]) == (200, 190, 225, 214)
    assert o["rates"] == {"source": "typical", "label": "typical", "n": 0, "weight": 0.0} and o["estimate"]
    # a material without a price counts 0 and is listed
    o = de_outcome(ARMOUR_12, T, {DUST: 200}.get, cut=0.05)
    assert o["value"] == 225 and o["unpriced"] == [LESSER] and o["priced_share"] == pytest.approx(1.125 / 1.425, abs=1e-3)


def test_outcome_with_your_rates_and_the_quote_trust():
    rt = R.RatedTable(T, {"classic-4-2-5": obs(20, {DUST: 40}, {DUST: 20}, {DUST: 2}, {DUST: 2})}, min_n=20)
    q = PriceQuote(200, "live", "sell", NOW - H, 3600, 0.9, ())
    o = de_outcome(ARMOUR_12, rt, lambda m: q, cut=0.05)
    # your rates: 2 dust every time (lesser essence never came: left out); 2 x 200 = 400, 380 after the cut
    assert o["rates"]["label"] == "your rates (20)" and [m["item_id"] for m in o["materials"]] == [DUST]
    assert (o["value"], o["net"]) == (400, 380) and o["materials"][0]["chance"] == 1.0
    assert o["materials"][0]["conf"] == 0.9 and o["trust"]["basis"] == "live"


def test_wands_and_grey_items_have_no_outcome():
    assert de_outcome({"class_id": 2, "subclass_id": 19, "quality": 2, "item_level": 20}, T, lambda m: 100, cut=0.05) is None
    assert de_outcome({**ARMOUR_12, "quality": 0}, T, lambda m: 100, cut=0.05) is None
    rt = R.RatedTable(T, {})
    assert de_outcome({"class_id": 2, "subclass_id": 19, "quality": 2, "item_level": 20}, rt, lambda m: 100, cut=0.05) is None


# ── from the database: the disenchants you did ────────────────────────────────
def quotes(svc, prices):
    def q(market, item, now=None):
        v = prices.get(int(item))
        return PriceQuote(v, "live" if v else "none", "sell", NOW - H if v else None, 3600 if v else None,
                          0.9 if v else 0.0, () if v else ("no_price",))
    svc.sell_quote = q
    return svc


def world(tmp_path, n=0, mats=None):
    repo = SQLiteRepository(str(tmp_path / "r.db"))
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    cid = repo.upsert_character("Me", "us", faction="horde")
    repo.upsert_item(CLOAK, source="test", updated_at=NOW, name="Cloth Cloak", quality=2, item_level=18, class_id=4, subclass_id=1)
    repo.upsert_item(WAND, source="test", updated_at=NOW, name="Twig Wand", quality=2, item_level=18, class_id=2, subclass_id=19)
    for iid, name in ((DUST, "Strange Dust"), (LESSER, "Lesser Magic Essence"), (GREATER, "Greater Magic Essence"),
                      (SHARD, "Small Glimmering Shard")):
        repo.upsert_item(iid, source="test", updated_at=NOW, name=name)
    for i in range(n):
        rec = records.parse({"k": f"r.{i}", "t": (NOW - D - i * H) // 1000, "id": CLOAK, "q": 2, "il": 18,
                             "m": mats(i) if mats else {DUST: 3}, "src": "loot"}, lambda v: int(v) * 1000 if v else None)
        records.store(repo, cid, rec, NOW)
    repo.commit()
    return repo, quotes(Services(repo, lambda: NOW), {DUST: 1000, GREATER: 3000, SHARD: 5000})


def test_observed_rates_per_band_from_your_disenchants(tmp_path):
    repo, svc = world(tmp_path, 4, lambda i: {DUST: 2 + (i % 2), **({GREATER: 1} if i == 0 else {})})
    rt = R.rated_table_for(repo, NOW)
    o = rt.obs["classic-4-2-16"]
    assert o["n"] == 4 and o["units"][DUST] == 10 and o["hits"][GREATER] == 1 and (o["lo"][DUST], o["hi"][DUST]) == (2, 3)
    r = rt.rates("classic-4-2-16")
    assert r["source"] == "blended" and r["weight"] == pytest.approx(4 / 24, abs=1e-4)
    # dust: 4/24 x 2.5 + 20/24 x 1.875 (Classic 16-20 armour: 75% x 2-3)
    assert by_id(r)[DUST]["per"] == pytest.approx(4 / 24 * 2.5 + 20 / 24 * 1.875, abs=1e-4)


def test_setting_off_and_min_n(tmp_path):
    repo, svc = world(tmp_path, 20)
    assert R.rated_table_for(repo, NOW).rates("classic-4-2-16")["label"] == "your rates (20)"
    repo.set_setting("de.min_n", 30)
    assert R.rated_table_for(repo, NOW).rates("classic-4-2-16")["source"] == "blended"
    repo.set_setting("de.my_rates", False)
    t = R.rated_table_for(repo, NOW)
    assert t.rates("classic-4-2-16")["source"] == "typical" and t.obs["classic-4-2-16"]["n"] == 20   # still shown


def test_item_page_finder_planner_and_tracker_use_your_rates(tmp_path):
    repo, svc = world(tmp_path, 20)                 # 20 disenchants of the cloak: 3 dust each
    d = svc.disenchant_value(HO, CLOAK)
    assert d["rates"]["label"] == "your rates (20)" and d["value"] == 3000 and d["net"] == 2850   # 3 x 1000, 5% cut
    assert d["materials"][0]["name"] == "Strange Dust" and (d["materials"][0]["lo"], d["materials"][0]["hi"]) == (3, 3)
    assert svc.disenchant_value(HO, WAND) is None
    # the planner's made-item credit (crafting/madecredit.de_value) on the same table
    from goldintel.crafting.valuation import PricePoint
    rt = R.rated_table_for(repo, NOW)
    v = de_value({"class_id": 4, "subclass_id": 1, "quality": 2, "item_level": 18}, 2, rt,
                 lambda m: PricePoint(1000, "current_market", "t", NOW, 1.0) if m == DUST else None, cut=0.05)
    assert v["rates"]["label"] == "your rates (20)" and v["each"] == 2850 and v["value"] == 5700
    assert v["materials"][0]["chance"] == 1.0
    # the tracker's "My disenchant rates" panel
    from goldintel.disenchanting.tracker import track
    mr = track(svc, 60)["my_rates"]
    assert mr["use_mine"] and mr["min_n"] == 20 and mr["bands"][0]["used_label"] == "your rates (20)"
    b = mr["bands"][0]
    assert b["n"] == 20 and "fair" in b["confidence"]
    dust = next(m for m in b["mats"] if m["item_id"] == DUST)
    assert (dust["yours_per"], dust["typical_per"], dust["typical_chance"], dust["name"]) == (3.0, 1.875, 0.75, "Strange Dust")


def test_finder_rows_carry_the_rates_label(tmp_path):
    repo, svc = world(tmp_path, 20)
    bid = repo.conn.execute("INSERT INTO ingest_batch (source, content_sha256, market_id, observed_at, ingested_at, complete, "
                            "scope, status) VALUES ('addon','x',?,?,?,1,'all','ok')", (HO, NOW - H, NOW - H)).lastrowid
    repo.conn.execute("INSERT INTO auction_observation (batch_id, source, market_id, item_key, item_id, auction_ref, quantity, "
                      "unit_buyout, observed_at, confidence) VALUES (?,?,?,?,?,?,?,?,?,?)",
                      (bid, "addon", HO, str(CLOAK), CLOAK, "a1", 1, 1000, NOW - H, 1.0))
    repo.commit()
    svc.unit_price = lambda m, i, c=None: {DUST: 1000}.get(int(i))
    d = svc.disenchant_finder(HO, min_roi=0.1)
    row = next(r for r in d["rows"] if r["item_id"] == CLOAK)
    assert row["rates"] == "your rates (20)" and row["de_value"] == 3000 and d["rates_used"]["yours"] == 1


def test_data_file_carries_per_band_rates_within_budget(tmp_path):
    repo, svc = world(tmp_path, 20)
    from goldintel.companion.datafile import build
    out = build(svc, NOW)
    bands = out["de"]["bands"]
    by = {(b[0], b[1], b[2]): b for b in bands}
    b = by[(4, 2, 16)]
    assert b[4] == f"{DUST}:3" and b[5] == f"{DUST}:100:3:3" and b[6] == "y20"   # your rates: 3 dust, every time
    t = by[(4, 2, 5)]
    assert t[6] == "t" and f"{DUST}:75:1:2" in t[5]
    assert by[(4, 3, 56)][5].endswith("20725:0.5:1:1")          # Nexus Crystal 0.5%: one decimal below 10%
    assert len(json.dumps(bands)) < 6000                          # all bands, compact (never per item)
    assert len(bands) == len({(b[0], b[1], b[2], b[3]) for b in bands})


def test_api_settings_item_tip_and_tracker(tmp_path):
    from goldintel.api.server import App, ApiError
    repo, svc = world(tmp_path, 20)
    app = App(str(tmp_path / "r.db"))
    s = app.services()
    out = app.set_settings(s, {}, json.dumps({"de.my_rates": False, "de.min_n": 25}).encode())
    assert out["de.my_rates"] is False and out["de.min_n"] == 25
    for bad in ({"de.min_n": 2}, {"de.min_n": "x"}, {"de.my_rates": "yes"}):
        with pytest.raises(ApiError):
            app.set_settings(s, {}, json.dumps(bad).encode())
    app.set_settings(s, {}, json.dumps({"de.my_rates": None, "de.min_n": None}).encode())
    from goldintel.services.itemtip import item_tip
    quotes(s, {DUST: 1000})
    s.clock = lambda: NOW
    tip = item_tip(s, HO, str(CLOAK))
    de = tip["disenchant"]
    assert de["can"] and de["rates"]["label"] == "your rates (20)" and de["materials"][0]["item_id"] == DUST
    assert de["materials"][0]["chance"] == 1.0 and de["net"] == 2850
    wand = item_tip(s, HO, str(WAND))
    assert wand["disenchant"] == {"can": False, "why": "wands can't be disenchanted"}
