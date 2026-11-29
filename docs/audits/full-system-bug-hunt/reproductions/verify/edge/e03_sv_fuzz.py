"""EDGE: unexpected types / values in each SavedVariables section: does one bad record poison the whole import?"""
import copy, json, traceback
from common import *
from svgen import base, dump
from goldintel.db.repository import SQLiteRepository
from goldintel.companion.importer import import_export
G = "Player-0-0A1B2C3D"
def ch(db): return db["characters"][G]
MUT = {
  "baseline": lambda db: None,
  "items: name is a table": lambda db: db["items"][9000001].__setitem__("name", {"a": 1}),
  "items: q is 'x'": lambda db: db["items"][9000001].__setitem__("q", "x"),
  "items: key 'abc'": lambda db: db["items"].__setitem__("abc", {"name": "x"}),
  "items: key 2^70": lambda db: db["items"].__setitem__(2**70, {"name": "x"}),
  "char info.name is a number": lambda db: ch(db)["info"].__setitem__("name", 5),
  "char info.region is a number": lambda db: ch(db)["info"].__setitem__("region", 1),
  "char info.faction is true": lambda db: ch(db)["info"].__setitem__("faction", True),
  "char info.class is a table": lambda db: ch(db)["info"].__setitem__("class", {"x": 1}),
  "char info.level 'sixty'": lambda db: ch(db)["info"].__setitem__("level", "sixty"),
  "char nameSuffix is a table": lambda db: ch(db)["info"].__setitem__("nameSuffix", {"x": 1}),
  "money.copper true": lambda db: ch(db)["money"].__setitem__("copper", True),
  "money.copper 2^70": lambda db: ch(db)["money"].__setitem__("copper", 2**70),
  "moneyLog delta 'abc'": lambda db: ch(db)["moneyLog"][0].__setitem__("delta", "abc"),
  "moneyLog delta 2^70": lambda db: ch(db)["moneyLog"][0].__setitem__("delta", 2**70),
  "moneyLog t 0": lambda db: ch(db)["moneyLog"][0].__setitem__("t", 0),
  "moneyLog t in ms": lambda db: ch(db)["moneyLog"][0].__setitem__("t", 1795000100000),
  "moneyLog bal 'x'": lambda db: ch(db)["moneyLog"][0].__setitem__("bal", "x"),
  "professions is a string": lambda db: ch(db).__setitem__("professions", "x"),
  "profession skill 'x'": lambda db: ch(db)["professions"]["Mining"].__setitem__("skill", "x"),
  "recipe name is a table": lambda db: list(ch(db)["recipes"].values())[0].__setitem__("name", {"x": 1}),
  "recipe reagents 'x'": lambda db: list(ch(db)["recipes"].values())[0].__setitem__("reagents", "x"),
  "recipe reagent id 2^70": lambda db: list(ch(db)["recipes"].values())[0].__setitem__("reagents", [[2**70, 2]]),
  "recipe prof is a number": lambda db: list(ch(db)["recipes"].values())[0].__setitem__("prof", 7),
  "inventory bags items qty 'x'": lambda db: ch(db)["inventory"]["bags"].__setitem__("items", {9000001: "x"}),
  "inventory bags item id 2^70": lambda db: ch(db)["inventory"]["bags"].__setitem__("items", {2**70: 1}),
  "crafts entry t 'x'": lambda db: ch(db).__setitem__("crafts", [{"r": 9100001, "t": "x", "n": 1}]),
  "crafts r 2^70": lambda db: ch(db).__setitem__("crafts", [{"r": 2**70, "t": 1795000000, "n": 1}]),
  "sales gross 'abc'": lambda db: ch(db).__setitem__("sales", [{"t": 1795000500, "rt": 1795000600, "id": 9000001, "name": "Test Ore", "qty": 5, "gross": "abc", "k": 1}]),
  "sales name is a table": lambda db: ch(db).__setitem__("sales", [{"t": 1795000500, "rt": 1795000600, "id": 9000001, "name": {"x": 1}, "qty": 5, "gross": 500, "k": 1}]),
  "sales buyer is a number": lambda db: ch(db).__setitem__("sales", [{"t": 1795000500, "rt": 1795000600, "id": 9000001, "name": "Test Ore", "qty": 5, "gross": 500, "k": 1, "buyer": 12}]),
  "sales house is a number": lambda db: ch(db).__setitem__("sales", [{"t": 1795000500, "rt": 1795000600, "id": 9000001, "name": "Test Ore", "qty": 5, "gross": 500, "house": 3}]),
  "owned list line garbage": lambda db: ch(db).__setitem__("owned", {"f": {"t": 1795000500, "list": ["a,b,c", "9000001,5,500,0,3600,77,100"]}}),
  "owned item id 2^70": lambda db: ch(db).__setitem__("owned", {"f": {"t": 1795000500, "list": [f"{2**70},5,500,0,3600,77,100"]}}),
  "gear item stats nested": lambda db: ch(db).__setitem__("gear", {"t": 1795000500, "items": [{"s": 1, "id": 9000009, "stats": {"a": {"b": 1}}, "link": 5}]}),
  "talents name table": lambda db: ch(db).__setitem__("talents", {"t": 1795000500, "tabs": [{"i": 1, "name": {"x": 1}, "points": "x"}]}),
  "vendors price 'x'": lambda db: db.__setitem__("vendors", {9600001: {"name": "V", "t": 1795000000, "items": {9000001: ["x", 1]}}}),
  "vendors name is a table": lambda db: db.__setitem__("vendors", {9600001: {"name": {"x": 1}, "t": 1795000000, "items": {9000001: [5, 1]}}}),
  "vendors price 2^70": lambda db: db.__setitem__("vendors", {9600001: {"name": "V", "t": 1795000000, "items": {9000001: [2**70, 1]}}}),
  "positions x 'a'": lambda db: list(db["positions"].values())[0].__setitem__("x", "a"),
  "positions name is a table": lambda db: list(db["positions"].values())[0].__setitem__("name", {"x": 1}),
  "positions id 2^70": lambda db: list(db["positions"].values())[0].__setitem__("id", 2**70),
  "maps name ok key 'x'": lambda db: db["maps"].__setitem__("x", "Somewhere"),
  "cartAdd id 'abc'": lambda db: db.__setitem__("cartAdd", [{"k": "g1", "id": "abc", "q": 5, "max": 100, "at": "horde"}]),
  "cartAdd max 2^70": lambda db: db.__setitem__("cartAdd", [{"k": "g1", "id": 9000001, "q": 5, "max": 2**70, "at": "horde"}]),
  "cartAdd k is a table": lambda db: db.__setitem__("cartAdd", [{"k": {"x": 1}, "id": 9000001, "q": 5, "max": 100, "at": "horde"}]),
  "cartBought 'x'": lambda db: db.__setitem__("cartBought", {"g1": "x"}),
  "tabReq garbage": lambda db: db.__setitem__("tabReq", [{"k": 1, "op": "nuke", "id": "x"}, "str", 5]),
  "tabReq watch id 2^70": lambda db: db.__setitem__("tabReq", [{"k": "r1", "op": "watch", "id": 2**70, "m": "horde", "at": 1795000000}]),
  "npcLevels lo 'x'": lambda db: db.__setitem__("npcLevels", {9700001: {"n": "Boar", "lo": "x", "hi": 5, "t": 1795000000}}),
  "npcLevels name table": lambda db: db.__setitem__("npcLevels", {9700001: {"n": {"x": 1}, "lo": 3, "hi": 5, "t": 1795000000}}),
  "trainers cost 'x'": lambda db: db.__setitem__("trainers", {"Mining": {"Smelt": {"s": 1, "c": "x", "l": 5, "t": 1795000000}}}),
  "trainers c 2^70": lambda db: db.__setitem__("trainers", {"Mining": {"Smelt": {"s": 1, "c": 2**70, "l": 5, "t": 1795000000}}}),
  "drops items d 'x'": lambda db: db["drops"]["npc:9700001"].__setitem__("items", {9000007: {"d": "x", "q": 1}}),
  "drops w 2^70": lambda db: db["drops"]["npc:9700001"].__setitem__("w", 2**70),
  "sessions startT 'x'": lambda db: db.__setitem__("sessions", [{"id": "s1", "startT": "x", "endT": 1795000900}]),
  "sessions item qty 2^70": lambda db: db.__setitem__("sessions", [{"id": "s1", "startT": 1795000000, "endT": 1795000900, "items": {9000001: 2**70}}]),
  "sessions zone table": lambda db: db.__setitem__("sessions", [{"id": "s1", "startT": 1795000000, "endT": 1795000900, "zone": {"x": 1}}]),
  "diagnostics results odd": lambda db: db.__setitem__("diagnostics", {"t": "x", "results": {"a": {"ok": "yes", "missing": {"x": 1}}}}),
  "deposits garbage": lambda db: db.__setitem__("deposits", {"x": 5, "9000001:20:2:horde": "abc"}),
  "durations garbage": lambda db: db.__setitem__("durations", {"x": {"label": 5, "owned": "x"}}),
  "itemStats garbage": lambda db: db.__setitem__("itemStats", {"x": "y", "9000001": {"a": {"b": 1}}}),
  "scans: row item 0 / -5 / 2^70": lambda db: db["scans"][0]["entries"].extend(["0,1,100,0,1,1,", "-5,1,100,0,1,1,", f"{2**70},1,100,0,1,1,"]),
  "scans: row buyout 2^70": lambda db: db["scans"][0]["entries"].append(f"9000001,1,{2**70},0,1,1,"),
  "scans: n=0 / n=10^9": lambda db: db["scans"][0]["entries"].extend(["9000001,1,100,0,1,1,item:1,0", "9000001,1,100,0,1,1,item:1,1000000"]),
  "scans: t in ms": lambda db: db["scans"][0].__setitem__("t", 1795001000000),
  "scans: id is a table": lambda db: db["scans"][0].__setitem__("id", {"x": 1}),
  "scans: entries is a string": lambda db: db["scans"][0].__setitem__("entries", "9000001,1,100,0,1,1,"),
  "savedAt in ms": lambda db: db.__setitem__("savedAt", 1795010000000),
  "savedAt 'x'": lambda db: db.__setitem__("savedAt", "x"),
  "accountKey is a number": lambda db: db.__setitem__("accountKey", 12),
  "schema '2' (string)": lambda db: db.__setitem__("schema", "2"),
  "errors is a string": lambda db: db.__setitem__("errors", "x"),
}
import sqlite3
rows = []
for i, (name, mut) in enumerate(MUT.items()):
    db = base()
    mut(db)
    data = dump(db)
    p = fresh_db(f"fuzz{i}")
    repo = SQLiteRepository(p)
    try:
        rep = import_export(repo, data)
        failed = [k for k, v in rep.sections.items() if v != "ok"]
        res = f"OK   ack={'yes' if rep.ack else 'NO '} scans={rep.scans_imported}/{rep.scans_skipped}skip rows={rep.scan_rows}/{rep.scan_rows_rejected}rej warn={len(rep.warnings)}"
        if rep.skipped_scans: res += f" skipped={rep.skipped_scans}"
        extra = [w for w in rep.warnings if "not imported" in w or "older" in w][:2]
        if extra: res += f" {extra}"
    except Exception as e:
        rc = (repo.get_setting("sv_receipt") or {})
        res = f"FAIL whole import rolled back, no ack: {type(e).__name__}: {str(e)[:150]}"
    finally:
        repo.close()
        for suf in ("", "-wal", "-shm"):
            try: os.remove(p + suf)
            except FileNotFoundError: pass
    print(f"{name:34} {res}")
