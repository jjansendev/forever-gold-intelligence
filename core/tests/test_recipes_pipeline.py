"""The recipe database pipeline (P6-03, GI-060, TST-003): data-repo/recipes.py builds recipes.json.gz
from the client's DB2 tables (CSV exports), and Gold Intel imports it (sources/hub.py
import_recipe_catalog) for crafting, leveling, shuffles and the shopping list.

The fixture is a handful of CSV rows per table, written like wago.tools exports them, each row chosen
for one rule of build_recipes: a trainer recipe, one taught by a recipe item (directly and through a
LEARN_SPELL effect, the cheaper item winning), an automatically learned one, an enchant (makes nothing),
a cooldown, conflicting ability rows, a spell that is not a recipe, no skill-up range, an unresolved
reagent, a deprecated recipe item, a skill line that is not a profession, and the orange-threshold
sources (client / recipe item / unknown). run() reads them from its cache folder, so the whole pipeline
(fetch -> build -> gzip + manifest) runs offline."""
from __future__ import annotations

import csv
import gzip
import hashlib
import importlib.util
import io
import json
from pathlib import Path

import pytest

from goldintel.db.repository import SQLiteRepository

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def rec():
    spec = importlib.util.spec_from_file_location("datarepo_recipes_pipeline", ROOT / "data-repo" / "recipes.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


ALCH, TAIL, ENCH, COOK = 171, 197, 333, 185
CREATE, LEARN, ENCHANT, AURA = 24, 36, 53, 6

T = {
    "SkillLine": [{"ID": ALCH, "DisplayName_lang": "Alchemy"}, {"ID": TAIL, "DisplayName_lang": "Tailoring"},
                  {"ID": 999, "DisplayName_lang": "Not a profession"}],
    "SpellName": [{"ID": s, "Name_lang": n} for s, n in (
        (1001, "Minor Healing Potion"), (1002, "Bolt of Linen"), (1003, "Elixir of Taught"), (1004, "Enchant Bracer"),
        (1005, "Transmute: Daily"), (1006, "Conflicting"), (1007, "Not A Recipe"), (1008, "No Range"),
        (1009, "Bad Reagent"), (1010, "Deprecated Teach"), (1011, "Other Skill"), (2003, "Learn Elixir"),
        (1012, "Auto Bread"))],
    "SkillLineAbility": [
        # SkillLine, Spell, MinSkillLineRank, TrivialLow (yellow), TrivialHigh (grey), AcquireMethod
        dict(SkillLine=ALCH, Spell=1001, MinSkillLineRank=1, TrivialSkillLineRankLow=30, TrivialSkillLineRankHigh=60, AcquireMethod=0),
        dict(SkillLine=TAIL, Spell=1002, MinSkillLineRank=1, TrivialSkillLineRankLow=25, TrivialSkillLineRankHigh=50, AcquireMethod=1),
        dict(SkillLine=ALCH, Spell=1003, MinSkillLineRank=0, TrivialSkillLineRankLow=150, TrivialSkillLineRankHigh=190, AcquireMethod=0),
        dict(SkillLine=ENCH, Spell=1004, MinSkillLineRank=70, TrivialSkillLineRankLow=90, TrivialSkillLineRankHigh=130, AcquireMethod=0),
        dict(SkillLine=ALCH, Spell=1005, MinSkillLineRank=0, TrivialSkillLineRankLow=275, TrivialSkillLineRankHigh=300, AcquireMethod=0),
        dict(SkillLine=ALCH, Spell=1006, MinSkillLineRank=1, TrivialSkillLineRankLow=10, TrivialSkillLineRankHigh=20, AcquireMethod=0),
        dict(SkillLine=ALCH, Spell=1006, MinSkillLineRank=5, TrivialSkillLineRankLow=10, TrivialSkillLineRankHigh=20, AcquireMethod=0),
        dict(SkillLine=ALCH, Spell=1007, MinSkillLineRank=1, TrivialSkillLineRankLow=10, TrivialSkillLineRankHigh=20, AcquireMethod=0),
        dict(SkillLine=ALCH, Spell=1008, MinSkillLineRank=1, TrivialSkillLineRankLow=0, TrivialSkillLineRankHigh=0, AcquireMethod=0),
        dict(SkillLine=ALCH, Spell=1009, MinSkillLineRank=1, TrivialSkillLineRankLow=10, TrivialSkillLineRankHigh=20, AcquireMethod=0),
        dict(SkillLine=ALCH, Spell=1010, MinSkillLineRank=0, TrivialSkillLineRankLow=100, TrivialSkillLineRankHigh=140, AcquireMethod=0),
        dict(SkillLine=999, Spell=1011, MinSkillLineRank=1, TrivialSkillLineRankLow=10, TrivialSkillLineRankHigh=20, AcquireMethod=0),
        dict(SkillLine=COOK, Spell=1012, MinSkillLineRank=1, TrivialSkillLineRankLow=40, TrivialSkillLineRankHigh=80, AcquireMethod=1),
    ],
    "SpellEffect": [
        dict(SpellID=1001, DifficultyID=0, Effect=CREATE, EffectItemType=118, EffectBasePointsF=1, EffectTriggerSpell=0),
        dict(SpellID=1001, DifficultyID=1, Effect=CREATE, EffectItemType=9999, EffectBasePointsF=9, EffectTriggerSpell=0),  # heroic: ignored
        dict(SpellID=1002, DifficultyID=0, Effect=CREATE, EffectItemType=2996, EffectBasePointsF=1, EffectTriggerSpell=0),
        dict(SpellID=1003, DifficultyID=0, Effect=CREATE, EffectItemType=3390, EffectBasePointsF=2.5, EffectTriggerSpell=0),
        dict(SpellID=1004, DifficultyID=0, Effect=ENCHANT, EffectItemType=0, EffectBasePointsF=0, EffectTriggerSpell=0),
        dict(SpellID=1005, DifficultyID=0, Effect=CREATE, EffectItemType=12360, EffectBasePointsF=1, EffectTriggerSpell=0),
        dict(SpellID=1006, DifficultyID=0, Effect=CREATE, EffectItemType=118, EffectBasePointsF=1, EffectTriggerSpell=0),
        dict(SpellID=1007, DifficultyID=0, Effect=AURA, EffectItemType=0, EffectBasePointsF=0, EffectTriggerSpell=0),
        dict(SpellID=1008, DifficultyID=0, Effect=CREATE, EffectItemType=118, EffectBasePointsF=1, EffectTriggerSpell=0),
        dict(SpellID=1009, DifficultyID=0, Effect=CREATE, EffectItemType=118, EffectBasePointsF=1, EffectTriggerSpell=0),
        dict(SpellID=1010, DifficultyID=0, Effect=CREATE, EffectItemType=118, EffectBasePointsF=1, EffectTriggerSpell=0),
        dict(SpellID=1011, DifficultyID=0, Effect=CREATE, EffectItemType=118, EffectBasePointsF=1, EffectTriggerSpell=0),
        dict(SpellID=1012, DifficultyID=0, Effect=CREATE, EffectItemType=4540, EffectBasePointsF=0, EffectTriggerSpell=0),
        # the recipe item's use spell 2003 teaches 1003 through LEARN_SPELL
        dict(SpellID=2003, DifficultyID=0, Effect=LEARN, EffectItemType=0, EffectBasePointsF=0, EffectTriggerSpell=1003),
    ],
    "SpellReagents": [
        dict(SpellID=1001, Reagent_0=2447, ReagentCount_0=1, Reagent_1=765, ReagentCount_1=1, Reagent_2=3371, ReagentCount_2=1),
        dict(SpellID=1002, Reagent_0=2589, ReagentCount_0=2),
        dict(SpellID=1003, Reagent_0=2450, ReagentCount_0=1, Reagent_1=2450, ReagentCount_1=2, Reagent_2=0, ReagentCount_2=5),
        dict(SpellID=1004, Reagent_0=10940, ReagentCount_0=3),
        dict(SpellID=1005, Reagent_0=12359, ReagentCount_0=1),
        dict(SpellID=1006, Reagent_0=2447, ReagentCount_0=1),
        dict(SpellID=1008, Reagent_0=2447, ReagentCount_0=1),
        dict(SpellID=1009, Reagent_0=-1, ReagentCount_0=1),
        dict(SpellID=1010, Reagent_0=2447, ReagentCount_0=1),
        dict(SpellID=1012, Reagent_0=2678, ReagentCount_0=1),
    ],
    "SpellCooldowns": [dict(SpellID=1005, DifficultyID=0, RecoveryTime=0, CategoryRecoveryTime=86_400_000),
                       dict(SpellID=1001, DifficultyID=1, RecoveryTime=5000, CategoryRecoveryTime=0)],
    "Item": [dict(ID=118, ClassID=0, SubclassID=1), dict(ID=2589, ClassID=7, SubclassID=5),
             dict(ID=5555, ClassID=9, SubclassID=6), dict(ID=5556, ClassID=9, SubclassID=6)],
    "ItemSparse": [
        dict(ID=118, Display_lang="Minor Healing Potion", BuyPrice=100, SellPrice=5, OverallQualityID=1, ItemLevel=5, RequiredLevel=1,
             Flags_0=0, RequiredSkill=0, RequiredSkillRank=0),
        dict(ID=2589, Display_lang="Linen Cloth", BuyPrice=0, SellPrice=13, OverallQualityID=1, ItemLevel=5, RequiredLevel=0,
             Flags_0=0, RequiredSkill=0, RequiredSkillRank=0),
        # two recipe items teach 1003: rank 140 directly-by-learn-spell, rank 125 -> the lower wins
        dict(ID=5555, Display_lang="Recipe: Elixir of Taught", BuyPrice=2000, SellPrice=500, OverallQualityID=2, ItemLevel=30,
             RequiredLevel=0, Flags_0=0, RequiredSkill=ALCH, RequiredSkillRank=140),
        dict(ID=5556, Display_lang="Recipe: Elixir of Taught (cheap)", BuyPrice=1000, SellPrice=250, OverallQualityID=2,
             ItemLevel=30, RequiredLevel=0, Flags_0=0, RequiredSkill=ALCH, RequiredSkillRank=125),
        # deprecated (flag 0x10): never counted as a teacher
        dict(ID=5557, Display_lang="Recipe: Deprecated", BuyPrice=0, SellPrice=0, OverallQualityID=1, ItemLevel=1,
             RequiredLevel=0, Flags_0=0x10, RequiredSkill=ALCH, RequiredSkillRank=90),
        # an item with no name and in no recipe: left out of the items table
        dict(ID=7777, Display_lang="", BuyPrice=0, SellPrice=0, OverallQualityID=0, ItemLevel=0, RequiredLevel=0,
             Flags_0=0, RequiredSkill=0, RequiredSkillRank=0),
    ],
    "ItemEffect": [dict(ID=1, SpellID=2003, TriggerType=0, ParentItemID=0), dict(ID=2, SpellID=1003, TriggerType=0, ParentItemID=0),
                   dict(ID=3, SpellID=1010, TriggerType=0, ParentItemID=0)],
    "ItemXItemEffect": [dict(ItemID=5555, ItemEffectID=1), dict(ItemID=5556, ItemEffectID=2), dict(ItemID=5557, ItemEffectID=3)],
}


def as_csv(rows: list[dict]) -> str:
    """Rows as a wago.tools CSV export (header = the union of the keys, in order of appearance)."""
    cols: list[str] = []
    for r in rows:
        cols += [k for k in r if k not in cols]
    buf = io.StringIO()
    w = csv.DictWriter(buf, cols, lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow({k: r.get(k, "") for k in cols})
    return buf.getvalue()


def tables_from_csv(rec) -> dict:
    return {k: list(csv.DictReader(io.StringIO(as_csv(v)))) for k, v in T.items()}


def by_id(payload):
    return {r["id"]: r for r in payload["recipes"]}


def test_build_recipes_from_client_tables(rec):
    p = rec.build_recipes(tables_from_csv(rec))
    r = by_id(p)
    assert sorted(r) == [1001, 1002, 1003, 1004, 1005, 1010, 1012]
    assert p["skipped"] == {"conflicting ability rows": 1, "not a recipe": 1, "no skill-up range": 1,
                            "unresolved reagents": 1}
    # 1010 (deprecated teacher) has a range and reagents but its yellow 100 / grey 140 pass: it IS a recipe,
    # just not item-taught; 1011 is on a skill line that isn't a profession (never considered)
    assert 1011 not in r
    assert r[1010]["learn"] == "trainer" and r[1010]["teach_item"] is None and r[1010]["orange"] is None
    hp = r[1001]
    assert hp == {"id": 1001, "name": "Minor Healing Potion", "skill": ALCH, "profession": "Alchemy",
                  "reagents": [[765, 1], [2447, 1], [3371, 1]], "makes": [118, 1.0], "orange": 1,
                  "orange_source": "client", "yellow": 30, "green": 45, "grey": 60, "learn": "trainer",
                  "teach_item": None, "teach_skill": None, "cooldown_ms": None}    # heroic cooldown ignored
    assert r[1002]["learn"] == "auto" and r[1002]["green"] == 37                  # (25 + 50) // 2
    taught = r[1003]
    assert taught["reagents"] == [[2450, 3]]                                      # same reagent summed, count 0 dropped
    assert taught["makes"] == [3390, 2.5] and taught["learn"] == "item"
    assert (taught["teach_item"], taught["teach_skill"]) == (5556, 125)           # the lower rank wins
    assert (taught["orange"], taught["orange_source"]) == (125, "recipe item")
    assert r[1004]["makes"] is None and r[1004]["orange"] == 70                    # an enchant makes nothing
    tm = r[1005]
    assert tm["cooldown_ms"] == 86_400_000 and tm["orange"] is None and tm["orange_source"] is None
    assert r[1012]["makes"] == [4540, 1.0] and r[1012]["profession"] == "Cooking"   # base points 0 -> 1
    assert p["counts"] == {"Alchemy": 4, "Tailoring": 1, "Enchanting": 1, "Cooking": 1}


def test_build_recipes_items_table(rec):
    p = rec.build_recipes(tables_from_csv(rec))
    items = p["items"]
    assert items["118"] == {"name": "Minor Healing Potion", "buy": 100, "sell": 5, "q": 1, "ilvl": 5, "req": 1, "cls": 0, "sub": 1}
    assert items["2589"] == {"name": "Linen Cloth", "sell": 13, "q": 1, "ilvl": 5, "cls": 7, "sub": 5}   # 0 = unknown: left out
    assert "7777" not in items and p["items_scope"] == "all"
    assert p["format"] == 1 and p["build"] == rec.BUILD and p["professions"][str(ALCH)] == "Alchemy"


def test_conflicting_rows_identical_duplicates_are_one_row(rec):
    t = tables_from_csv(rec)
    t["SkillLineAbility"].append(dict(t["SkillLineAbility"][0]))                  # an exact duplicate row
    assert 1001 in by_id(rec.build_recipes(t))


def test_run_writes_the_file_and_manifest_from_cached_csvs(rec, tmp_path):
    cache, out = tmp_path / "cache", tmp_path / "data"
    cache.mkdir()
    out.mkdir()

    def write_cache():
        for name, rows in T.items():
            (cache / f"{name}-{rec.BUILD}.csv").write_text(as_csv(rows), encoding="utf-8")
        for name in rec.OPTIONAL_TABLES:                # present but empty: "not available", skipped
            (cache / f"{name}-{rec.BUILD}.csv").write_text("ID\n", encoding="utf-8")
    write_cache()
    entry = rec.run(out, cache, force=True, now=1_800_000_000_000)
    raw = gzip.decompress((out / "recipes.json.gz").read_bytes())
    assert entry["sha256"] == hashlib.sha256(raw).hexdigest() and entry["count"] == 7
    assert json.loads((out / "manifest.json").read_text())["recipes"] == entry
    payload = json.loads(raw)
    assert by_id(payload)[1003]["teach_item"] == 5556
    # up to date: a second run within a week changes nothing and reads nothing
    for f in cache.iterdir():
        f.unlink()
    assert rec.run(out, cache, now=1_800_000_000_000 + 3_600_000) == entry
    # the output is deterministic (gzip mtime 0, sorted keys): same tables, same bytes
    first = (out / "recipes.json.gz").read_bytes()
    write_cache()
    rec.run(out, cache, force=True, now=1_800_000_000_000)
    assert (out / "recipes.json.gz").read_bytes() == first


def test_fetch_refuses_html_and_empty_tables(rec, tmp_path):
    (tmp_path / f"Empty-{rec.BUILD}.csv").write_text("ID,Name\n", encoding="utf-8")
    with pytest.raises(ValueError, match="no rows"):
        rec.fetch("Empty", rec.BUILD, tmp_path)
    (tmp_path / f"Bom-{rec.BUILD}.csv").write_text("﻿ID,Name_lang\n5,x\n", encoding="utf-8")
    assert rec.fetch("Bom", rec.BUILD, tmp_path) == [{"ID": "5", "Name_lang": "x"}]   # BOM stripped


def test_gold_intel_imports_the_built_catalog(rec, tmp_path):
    """The other half: the app's importer accepts exactly what the pipeline writes."""
    from goldintel.sources.hub import import_recipe_catalog
    payload = rec.build_recipes(tables_from_csv(rec))
    repo = SQLiteRepository(str(tmp_path / "gi.db"))
    n = import_recipe_catalog(repo, json.loads(json.dumps(payload)))
    assert n == 7
    row = repo.one("SELECT * FROM recipe_catalog WHERE recipe_id=1003")
    assert (row["name"], row["profession"], row["skill_line"], json.loads(row["reagents"])) == \
        ("Elixir of Taught", "Alchemy", ALCH, [[2450, 3]])
    assert (row["orange"], row["orange_source"], row["yellow"], row["green"], row["grey"]) == (125, "recipe item", 150, 170, 190)
    assert (row["makes_item"], row["makes_qty"], row["learn"], row["teach_item"], row["teach_skill"]) == (3390, 2.5, "item", 5556, 125)
    assert repo.one("SELECT cooldown_ms FROM recipe_catalog WHERE recipe_id=1005")["cooldown_ms"] == 86_400_000
    linen = repo.one("SELECT * FROM catalog_item WHERE item_id=2589")
    assert (linen["name"], linen["sell"], linen["class_id"], linen["buy"]) == ("Linen Cloth", 13, 7, None)
    repo.close()


def test_equip_aura_amounts_from_effectbasepointsf(rec, capsys):
    """GB-197 (LAST-005): this build's SpellEffect names the amount EffectBasePointsF (as the CREATE_ITEM
    quantity read does); equip auras (ItemEffect TriggerType=1) were read from EffectBasePoints and
    came out empty. The legacy column (+1 with die sides) stays the fallback; the log names the columns."""
    def sparse(i):
        r = {"ID": str(i), "Display_lang": "x", "OverallQualityID": "2", "ItemLevel": "30", "InventoryType": "5",
             "Resistances_0": "0"}
        for k in range(10):
            r[f"StatModifier_bonusStat_{k}"], r[f"StatModifier_bonusAmount_{k}"] = "-1", "0"
        return r
    rows = [sparse(1), sparse(2)]
    effects = [{"ID": "10", "SpellID": "500", "TriggerType": "1"}, {"ID": "11", "SpellID": "501", "TriggerType": "1"},
               {"ID": "12", "SpellID": "502", "TriggerType": "0"}]                    # a use spell: not a stat
    links = [{"ItemID": "1", "ItemEffectID": "10"}, {"ItemID": "1", "ItemEffectID": "11"}, {"ItemID": "2", "ItemEffectID": "12"}]
    aura = {"DifficultyID": "0", "Effect": str(AURA), "EffectMiscValue_0": "0"}
    t = {"ItemSparse": rows, "ItemEffect": effects, "ItemXItemEffect": links,
         "SpellEffect": [{**aura, "SpellID": "500", "EffectAura": "54", "EffectBasePointsF": "1.0"},     # +1 % hit
                         {**aura, "SpellID": "501", "EffectAura": "99", "EffectBasePointsF": "24"},      # +24 AP
                         {**aura, "SpellID": "502", "EffectAura": "99", "EffectBasePointsF": "50"}]}
    # CSV round trip, as wago.tools exports them (every value a string, header = union of keys)
    t = {k: list(csv.DictReader(io.StringIO(as_csv(v)))) for k, v in t.items()}
    cls = {1: (4, 3), 2: (4, 3)}
    g, _ = rec.build_gear(t, {int(r["ID"]): r for r in t["ItemSparse"]}, cls)
    assert g[1]["fx"] == {"hit": 1, "ap": 24}
    assert "fx" not in g[2]
    out = capsys.readouterr().out
    assert "SpellEffect columns:" in out and "EffectBasePointsF" in out and "amount from: EffectBasePointsF" in out
    # an older export: EffectBasePoints, +1 when there are die sides
    legacy = {"ItemSparse": t["ItemSparse"], "ItemEffect": t["ItemEffect"], "ItemXItemEffect": t["ItemXItemEffect"],
              "SpellEffect": [{**aura, "SpellID": "500", "EffectAura": "54", "EffectBasePoints": "0", "EffectDieSides": "1"},
                              {**aura, "SpellID": "501", "EffectAura": "99", "EffectBasePoints": "24", "EffectDieSides": "0"}]}
    g2, _ = rec.build_gear(legacy, {int(r["ID"]): r for r in t["ItemSparse"]}, cls)
    assert g2[1]["fx"] == {"hit": 1, "ap": 24}
