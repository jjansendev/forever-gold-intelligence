"""GB-016 (EDGE-004 + SEC-003): one malformed field or record in any SavedVariables section must not
abort the whole import. Ported from the bug hunt's e03_sv_fuzz.py (73 mutations of the test fixture;
26 aborted the whole import, with no ack, every cycle). Now: every mutation imports, the bad record or
field is skipped and reported, and the ack is written. Synthetic data (tests/fixtures)."""
import copy
import math
from pathlib import Path

import pytest

from goldintel.companion.importer import import_export
from goldintel.companion.svparser import parse_saved_variables
from goldintel.db.repository import SQLiteRepository

FIX = Path(__file__).parent / "fixtures" / "GoldIntel_sample.lua"
G = "Player-0-0A1B2C3D"


def _k(k):
    if isinstance(k, bool):
        return f"[{'true' if k else 'false'}]"
    if isinstance(k, int):
        return f"[{k}]"
    if isinstance(k, float):
        return f"[{k!r}]"
    return '["' + str(k).replace("\\", "\\\\").replace('"', '\\"') + '"]'


def _v(v, ind=1):
    if v is None:
        return "nil"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if math.isinf(v):
            return "1e999" if v > 0 else "-1e999"
        if math.isnan(v):
            return "nan"
        return repr(v)
    if isinstance(v, str):
        return '"' + v.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'
    if isinstance(v, list):
        return "{\n" + "".join("\t" * ind + _v(x, ind + 1) + ",\n" for x in v) + "\t" * (ind - 1) + "}"
    if isinstance(v, dict):
        return "{\n" + "".join("\t" * ind + _k(k) + " = " + _v(x, ind + 1) + ",\n" for k, x in v.items()) + "\t" * (ind - 1) + "}"
    raise TypeError(type(v))


def dump(db):
    return ("\nGoldIntelDB = " + _v(db) + "\n").encode()


_BASE = None


def base():
    global _BASE
    if _BASE is None:
        _BASE = parse_saved_variables(FIX.read_bytes())["GoldIntelDB"]
    db = copy.deepcopy(_BASE)
    db["schema"] = 2
    db["accountKey"] = "6b0735b2-1a2b"
    db["savedAt"] = 1795010000
    return db


def ch(db):
    return db["characters"][G]


MUT = {  # noqa: E501 - one line per mutation, as in e03_sv_fuzz.py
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

NO_ACK = {"savedAt 'x'", "accountKey is a number"}      # nothing to acknowledge against (by design)


@pytest.fixture(scope="module")
def template(tmp_path_factory):
    """One migrated empty database, copied per case (migrating 73 fresh ones is slow)."""
    p = tmp_path_factory.mktemp("fuzz") / "t.db"
    SQLiteRepository(str(p)).close()
    return p


@pytest.mark.parametrize("name", list(MUT))
def test_one_bad_field_or_record_never_aborts_the_import(name, template, tmp_path):
    import shutil
    db = base()
    MUT[name](db)
    p = tmp_path / "f.db"
    shutil.copy(template, p)
    repo = SQLiteRepository(str(p))
    try:
        rep = import_export(repo, dump(db))         # must not raise: the rest of the file imports
        assert all(v == "ok" for v in rep.sections.values()), rep.sections
        if name not in NO_ACK and not name.startswith("savedAt"):
            assert rep.ack is not None, f"{name}: no ack ({rep.warnings})"
        assert rep.characters >= 1
    finally:
        repo.close()


def test_bad_records_and_values_are_counted_and_reported(template, tmp_path):
    import shutil
    db = base()
    ch(db)["sales"] = [{"t": 1795000500, "rt": 1795000600, "id": 9000001, "name": "Test Ore", "qty": 5, "gross": 500, "k": 1},
                       {"t": 1795000501, "rt": 1795000601, "id": 9000001, "name": "Test Ore", "qty": 5, "gross": 2**70, "k": 1}]
    db["items"][9000001]["name"] = {"a": 1}
    db["vendors"] = {9600001: {"name": "V", "t": 1795000000, "items": {9000001: [2**70, 1], 9000002: [5, 1]}}}
    p = tmp_path / "f.db"
    shutil.copy(template, p)
    repo = SQLiteRepository(str(p))
    try:
        rep = import_export(repo, dump(db))
        assert rep.dropped_values.get("numbers", 0) >= 2
        assert any(w.startswith("bad values:") for w in rep.warnings)
        assert rep.mail >= 1 and rep.ack is not None
        # the item is kept, its unreadable name left out; the good vendor price is stored
        assert repo.one("SELECT item_id FROM item WHERE item_id=9000001") is not None
        assert repo.one("SELECT COUNT(*) n FROM vendor_price WHERE item_id=9000002")["n"] >= 1
        rc = (repo.get_setting("sv_receipt") or {})["6b0735b2-1a2b"]
        assert rc["ok"] == 1
    finally:
        repo.close()


def test_a_record_that_still_cannot_be_stored_is_skipped_alone(template, tmp_path, monkeypatch):
    """The safety net: a section that raises a data error is run again record by record; only the bad
    record is skipped (counted in bad_records), the others and the ack are kept."""
    import shutil
    from goldintel.companion import importer as I
    real = I.ledger.record
    calls = {"n": 0}

    def flaky(repo, tx):
        calls["n"] += 1
        if tx.amount == 777:
            raise ValueError("synthetic poison record")
        return real(repo, tx)
    monkeypatch.setattr(I.ledger, "record", flaky)
    db = base()
    log = ch(db)["moneyLog"]
    log.append(dict(log[0], delta=777, seq=99001, t=1795000777))
    p = tmp_path / "f.db"
    shutil.copy(template, p)
    repo = SQLiteRepository(str(p))
    try:
        rep = import_export(repo, dump(db))
        assert rep.bad_records == {"money": 1}
        total = sum(len(c.get("moneyLog") or []) for c in db["characters"].values())
        assert rep.transactions["inserted"] == total - 1        # counted once, not twice (report restored)
        assert repo.one("SELECT COUNT(*) n FROM gold_transaction WHERE amount=777")["n"] == 0
        assert rep.ack is not None and any(w.startswith("bad records:") for w in rep.warnings)
        assert "skipped" in repo.get_setting("sv_receipt")["6b0735b2-1a2b"]["msg"]
    finally:
        repo.close()
