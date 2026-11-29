"""GB-013 / GB-021 round trip: the real addon (Mail.lua in the mock client) reads the mailbox over several
visits and writes GoldIntelDB the way WoW does; the real importer stores each real sale exactly once.
Synthetic mail (tools/addon_test/mock_wow.lua)."""
import sys
from pathlib import Path

import pytest

from goldintel.companion.importer import import_export
from goldintel.db.repository import SQLiteRepository

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import luarun  # noqa: E402

LUA = r'''
dofile(TEST_DIR .. "/mock_wow.lua")
if LUA51_EMULATE then dofile(TEST_DIR .. "/compat51.lua") end
local ns = {}
for line in io.lines(ADDON_DIR .. "/GoldIntel.toc") do
  line = line:gsub("\r", "")
  if line ~= "" and not line:match("^#") and line ~= "GoldIntelData.lua" then
    assert(loadfile(ADDON_DIR .. "/" .. line))("GoldIntel", ns)
  end
end
fire("ADDON_LOADED", "GoldIntel"); fire("PLAYER_LOGIN"); advance(10)
local function sale(daysLeft)
  return { sender = "Horde Auction House", subject = "Auction successful: Iron Ore", money = 1900, daysLeft = daysLeft,
           invoice = { type = "seller", itemName = "Iron Ore", buyer = "Bob", bid = 2000, buyout = 2000, deposit = 30, cut = 100, count = 20 } }
end
MOCK.time = 1795600000 - (1795600000 % 600) + 590
local t0 = MOCK.time
MOCK.inbox = { sale(30) }                -- sale 1
ns.scanMailbox()
MOCK.inbox = {}                          -- its gold taken
ns.scanMailbox()
advance(240)
MOCK.inbox = { sale(30) }                -- sale 2: identical, same 10 minutes
ns.scanMailbox()
for i = 1, 6 do                          -- sale 2 stays in the box; its estimate wobbles across a boundary
  advance(1200)
  MOCK.inbox = { sale(30 - (MOCK.time - (t0 + 240) + ((i % 2 == 0) and 3 or -3)) / 86400) }
  ns.scanMailbox()
end
fire("PLAYER_LOGOUT")
local f = assert(io.open(OUT, "w"))
f:write(serializeSV("GoldIntelDB", GoldIntelDB))
f:close()
'''


@pytest.mark.skipif(luarun.find_lib() is None, reason="no liblua")
def test_two_identical_sales_over_many_visits_are_two_sales_in_the_app(tmp_path):
    out = tmp_path / "GoldIntel.lua"
    head = (f"ADDON_DIR = {str(ROOT / 'addon' / 'GoldIntel')!r}; TEST_DIR = {str(ROOT / 'tools' / 'addon_test')!r}; "
            f"OUT = {str(out)!r}\n")
    L = luarun.Lua()
    if L.emulates51:
        head += "LUA51_EMULATE = true\n"
    try:
        err = L.run((head + LUA).encode(), "mailrt.lua")
    finally:
        L.close()
    assert err is None, err
    sv = out.read_bytes()
    repo = SQLiteRepository(str(tmp_path / "a.db"))
    try:
        rep = import_export(repo, sv)
        assert rep.mail == 2
        rows = repo.query("SELECT gross, fingerprint FROM auction_mail WHERE kind='sale'")
        assert len(rows) == 2 and all(r["gross"] == 2000 for r in rows)
        assert all("|u" in r["fingerprint"] for r in rows)
        import_export(repo, sv)                    # the same save again: nothing twice
        assert repo.one("SELECT COUNT(*) n FROM auction_mail")["n"] == 2
    finally:
        repo.close()


def test_record_imported_by_an_older_app_is_not_counted_again_with_u(tmp_path):
    """Decision 4 (app side): the same record, first imported without u (old fingerprint), then with u."""
    base = ('GoldIntelDB = { ["schema"] = 2, ["accountKey"] = "a", ["savedAt"] = 1795600900, ["characters"] = { '
            '["Player-1-AA"] = { ["info"] = { ["name"] = "Tester", ["faction"] = "Horde", ["region"] = "us" }, '
            '["sales"] = { { ["t"] = 1795600100, ["rt"] = 1795600200, ["name"] = "Iron Ore", ["qty"] = 20, '
            '["gross"] = 2000, ["k"] = 1%s } } } } }')
    repo = SQLiteRepository(str(tmp_path / "b.db"))
    try:
        import_export(repo, (base % "").encode())
        import_export(repo, (base % ', ["u"] = 1795600100').encode())
        assert repo.one("SELECT COUNT(*) n FROM auction_mail")["n"] == 1
    finally:
        repo.close()
