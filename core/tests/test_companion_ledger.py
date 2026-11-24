"""M7/M8 tests: SavedVariables parsing (incl. hostile input), addon import, ledger dedup/analytics."""
import random
from pathlib import Path

import pytest

from goldintel.companion.importer import import_export, parse_scan_row
from goldintel.companion.svparser import SVParseError, as_list, parse_saved_variables
from goldintel.db.repository import SQLiteRepository
from goldintel.ledger import ledger
from goldintel.ledger.ledger import TxIn, record, summary

FIX = Path(__file__).parent / "fixtures" / "GoldIntel_sample.lua"


# ── parser ─────────────────────────────────────────────────────────────────
def test_parse_wow_format():
    sv = parse_saved_variables(FIX.read_bytes())
    db = sv["GoldIntelDB"]
    assert db["schema"] == 1 and sv["GoldIntelCharDB"] is None
    assert db["items"][9000002]["name"] == 'Test Bar "Refined"'
    assert as_list(db["scans"])[0]["entries"][3].startswith("9000004,")
    assert db["characters"]["Player-0-0A1B2C3D"]["recipes"][9100001]["reagents"] == [[9000001, 2]]


@pytest.mark.parametrize("src", [
    'X = os.execute("rm -rf /")',
    'X = { a = loadstring("return 1")() }',
    'X = 1 + 2',
    'X = { [1] = y }',
    'X = function() end',
    'X = { "unterminated }',
    'X = ' + "{" * 100 + "}" * 100,
    'X = "\\999"',
])
def test_parser_rejects_code_and_hostile_input(src):
    with pytest.raises(SVParseError):
        parse_saved_variables(src)


def test_parser_accepts_lua_value_forms():
    sv = parse_saved_variables("A = { 1, 2.5, -3, 0x10, 1e3, [[long\nstr]], 'q\\'s', true, nil; k = { } } B = \"\\65\\n\"")
    a = as_list(sv["A"])                      # mixed table -> dict; array part via as_list
    assert a[:5] == [1, 2.5, -3, 16, 1000.0] and a[5] == "long\nstr" and a[6] == "q's"
    assert sv["A"]["k"] == []
    assert sv["B"] == "A\n"


def test_parser_fuzz_never_crashes_unexpectedly():
    rnd = random.Random(7)
    alphabet = '{}[]=,;"\'\\-abcXYZ0123456789 \n.()+'
    for _ in range(3000):
        s = "X = " + "".join(rnd.choice(alphabet) for _ in range(rnd.randint(0, 40)))
        try:
            parse_saved_variables(s)
        except SVParseError:
            pass  # only this error type is acceptable


# ── importer ───────────────────────────────────────────────────────────────
def test_scan_row_variants():
    assert parse_scan_row("1,2,300,0,1,1,")["variant"] is None
    assert parse_scan_row("9,1,5,0,2,30,item:9:0:0:0:0:0:1203:0")["variant"] == "sfx:1203"
    with pytest.raises(ValueError):
        parse_scan_row("x")


@pytest.fixture
def imported():
    repo = SQLiteRepository()
    rep = import_export(repo, FIX.read_bytes())
    return repo, rep


def test_import_counts_and_markets(imported):
    repo, rep = imported
    assert rep.characters == 2 and rep.recipes == 1 and rep.vendors == 1 and rep.sessions == 1
    assert rep.scans_imported == 1 and rep.scans_skipped == 1          # failed scan not imported
    assert rep.scan_rows == 4 and rep.scan_rows_rejected == 1
    assert repo.get_market("forever.us.pvp.horde") is not None       # default ruleset = user's PvP
    obs = repo.observations("forever.us.pvp.horde", "9000001", 0, 2**62)
    assert sorted(o["unit_buyout"] for o in obs) == [100, 110]       # stack buyout / count
    assert repo.observations("forever.us.pvp.horde", "9000004|sfx:1203", 0, 2**62)


def test_import_recipe_is_confirmed_from_client(imported):
    repo, _ = imported
    (r,) = repo.recipes()
    assert r.reagents[0].quantity == 2 and r.outputs[0].item_id == 9000002
    assert r.verification == "confirmed" and r.source == "addon:GetRecipeSchematic"
    assert repo.items([9000001])[9000001]["vendor_sell"] == 5


def test_import_professions_incl_first_aid(imported):
    repo, _ = imported
    profs = {p["name"]: p["skill"] for p in repo.character_professions(1)}
    assert profs == {"Mining": 150, "First Aid": 80}


def test_reimport_is_idempotent(imported):
    repo, _ = imported
    before = repo.one("SELECT COUNT(*) n FROM gold_transaction")["n"]
    rep2 = import_export(repo, FIX.read_bytes())
    assert rep2.scans_imported == 0 and rep2.sessions == 0
    assert rep2.transactions["inserted"] == 0 and rep2.transactions["duplicate"] == 4
    assert repo.one("SELECT COUNT(*) n FROM gold_transaction")["n"] == before


def test_alt_mail_is_transfer_not_income(imported):
    repo, _ = imported
    cats = {r["amount"]: r["category"] for r in repo.query("SELECT amount, category FROM gold_transaction")}
    assert cats[-50000] == "transfer" and cats[50000] == "transfer"
    s = summary(repo, since=0, until=2**62)
    assert s["income"] == 2500 and s["expense"] == 500 and s["net"] == 2000


def test_rejects_wrong_schema():
    with pytest.raises(ValueError, match="schema"):
        import_export(SQLiteRepository(), b'GoldIntelDB = { ["schema"] = 99 }')


# ── ledger ─────────────────────────────────────────────────────────────────
def test_cross_source_dedup_prefers_higher_priority():
    repo = SQLiteRepository()
    cid = repo.upsert_character("A", "us")
    assert record(repo, TxIn(cid, 1_000_000, 9000, "mail_in", "addon", "a1", 0.6)) == "inserted"
    # same sale imported from a manual CSV 20 s later with a better category
    assert record(repo, TxIn(cid, 1_020_000, 9000, "auction_sale", "csv", "c1", 0.9)) == "linked"
    rows = repo.query("SELECT source, category, duplicate_of FROM gold_transaction ORDER BY tx_id")
    assert rows[0]["duplicate_of"] == 2 and rows[1]["duplicate_of"] is None
    s = summary(repo, since=0, until=2**62)
    assert s["income"] == 9000 and s["duplicates_excluded"] == 1
    assert "Auction House (in)" in s["by_group"]


def test_same_amount_far_apart_is_not_deduped():
    repo = SQLiteRepository()
    cid = repo.upsert_character("A", "us")
    record(repo, TxIn(cid, 0, 100, "loot", "addon", "x", 0.8))
    assert record(repo, TxIn(cid, 10 * 60_000, 100, "loot", "csv", "y", 0.8)) == "inserted"


def test_invalid_transactions():
    repo = SQLiteRepository()
    with pytest.raises(ValueError):
        record(repo, TxIn(None, 0, 5, "bogus", "manual", "z", 1))
    with pytest.raises(ValueError):
        record(repo, TxIn(None, 0, 0, "loot", "manual", "z", 1))


def test_addon_category_mapping():
    assert ledger.addon_category("vendor", 10)[0] == "vendor_sale"
    assert ledger.addon_category("auction", -10)[0] == "auction_spend"
    assert ledger.addon_category("weird", -1) == ("unknown_out", 0.5)


def test_optional_fallbacks_and_parent_profession():
    src = b'''GoldIntelDB = { ["schema"] = 1,
      ["characters"] = { ["P1"] = { ["info"] = { ["name"] = "Alt", ["faction"] = "horde", ["region"] = "us" },
        ["professions"] = {
          ["First Aid"] = { ["skill"] = 120, ["max"] = 150, ["skillLine"] = 129, ["via"] = "GetProfessionInfoBySkillLineID" },
          ["Classic Tailoring"] = { ["skill"] = 50, ["max"] = 75, ["skillLine"] = 2540, ["parent"] = "Tailoring" } } } },
      ["diagnostics"] = { ["t"] = 1, ["results"] = {
          ["skillLines"] = { ["ok"] = false, ["missing"] = "GetNumSkillLines", ["optional"] = true },
          ["professionLines"] = { ["ok"] = true, ["missing"] = "" } } } }'''
    repo = SQLiteRepository()
    rep = import_export(repo, src)
    profs = {p["name"]: p["skill"] for p in repo.character_professions(1)}
    assert profs == {"First Aid": 120, "Tailoring": 50} and not rep.warnings
    diag = {d["check_name"]: d for d in repo.query("SELECT * FROM addon_diagnostic")}
    assert diag["skillLines"]["detail"].startswith("optional fallback") and diag["professionLines"]["ok"] == 1
