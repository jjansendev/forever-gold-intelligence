"""AH deposits learned by the addon: import, best observation, scaling, and the caveat they
replace in flips. SYNTHETIC values."""
from goldintel.companion.importer import import_export
from goldintel.db.repository import SQLiteRepository
from goldintel.market.deposits import apply_to_opportunities, deposit_for, learned, note

M = "forever.us.pvp.horde"
SV = b'''GoldIntelDB = { ["schema"] = 1, ["deposits"] = {
  ["2589:20:2:horde"] = "120,quote,1795000000",
  ["2589:10:2:horde"] = "70,paid,1795000100",
  ["2589:20:1:horde"] = "60,quote,1795000000",
  ["6000:1:3:neutral"] = "180,post,1795000200",
  ["bad"] = "x", ["7:1:9:horde"] = "5,quote,1", ["8:1:2:moon"] = "5,quote,1" } }'''


def test_import_and_learn():
    repo = SQLiteRepository()
    rep = import_export(repo, SV)
    assert rep.deposits == 4                          # malformed key, unknown duration and house skipped
    h = learned(repo, M)
    # what you were charged beats the client's quote, even for a smaller stack
    assert h[2589][2]["source"] == "paid" and h[2589][2]["per_unit"] == 7
    assert deposit_for(h, 2589, 10) == 70 and deposit_for(h, 2589, 3) == 21
    assert deposit_for(h, 2589, 20, 1) == 60 and deposit_for(h, 2589, 20, 3) is None
    assert deposit_for(h, 9999, 1) is None
    assert learned(repo, "forever.us.pvp.neutral")[6000][3]["deposit"] == 180
    # re-import is idempotent; a newer observation replaces an older one
    import_export(repo, SV.replace(b'"70,paid,1795000100"', b'"80,paid,1795009999"'))
    assert learned(repo, M)[2589][2]["deposit"] == 80


def test_note_and_caveat_swap():
    repo = SQLiteRepository()
    import_export(repo, SV)
    h = learned(repo, M)
    line = note(h, 2589, 40)
    assert "deposit 280c for 40 at 8 h (assumed)" in line and "scaled from a stack of 10" in line and "charged in game" in line
    opps = [{"item_key": "2589", "units_available": 40, "assumptions": ["deposit excluded (formula unverified)", "x"]},
            {"item_key": "1234", "units_available": 5, "assumptions": ["deposit excluded (formula unverified)"]}]
    assert apply_to_opportunities(repo, opps, market_key=None, market_id=M, units_key="units_available") == 1
    assert opps[0]["deposit"] == 280 and opps[0]["assumptions"][0].startswith("deposit 280c")
    assert opps[1]["assumptions"] == ["deposit excluded (formula unverified)"] and "deposit" not in opps[1]


def test_no_table_yet_means_nothing_learned():
    assert learned(SQLiteRepository(), M) == {}
