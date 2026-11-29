"""GI-061: one AH-cut table (fees.py) on each side; GI-015: one duration table (market/durations.py),
deposits keyed by duration code + hours, the expiry model on the posted duration. SYNTHETIC values."""
import math
import re
from pathlib import Path

import pytest

from goldintel import fees
from goldintel.companion import datafile
from goldintel.companion.importer import import_export
from goldintel.db.repository import SQLiteRepository
from goldintel.market import deposits, durations
from goldintel.market.expiry import DepositRisk

ROOT = Path(__file__).resolve().parents[2]
PKG = ROOT / "core" / "goldintel"
ADDON = ROOT / "addon" / "GoldIntel"
M = "forever.us.pvp.horde"


# ── the cut: one table ─────────────────────────────────────────────────────
def test_cut_rate_values_and_conservative_default():
    assert fees.cut_rate("faction") == 0.05 and fees.cut_rate("neutral") == 0.15
    assert fees.cut_rate("horde") == 0.05 and fees.cut_rate("alliance") == 0.05      # kinds map to types
    for unknown in ("unknown", "", None, "moon"):
        assert fees.cut_rate(unknown) == fees.DEFAULT_CUT == 0.15                    # never understate the cut
    m = fees.FeeModel(cut_rate={"faction": 0.04, "neutral": 0.2})
    assert fees.cut_rate("faction", m) == 0.04 and fees.cut_rate("x", m) == 0.2
    assert fees.for_addon() == {"cut": {"alliance": 0.05, "horde": 0.05, "neutral": 0.15}, "default": 0.15}


def test_ah_cut_rounding_and_edges():
    fm = fees.FeeModel()
    assert fees.ah_cut(0, "faction", fm)[0] == 0
    assert fees.ah_cut(1, "faction", fm)[0] == 1                      # 0.05c rounds up (conservative)
    assert fees.ah_cut(20, "faction", fm)[0] == 1
    assert fees.ah_cut(21, "faction", fm)[0] == 2
    assert fees.ah_cut(10**15, "neutral", fm)[0] == 15 * 10**13       # huge values stay exact
    c, notes = fees.ah_cut(100, "unknown", fm)
    assert c == 15 and any("unknown" in n for n in notes)


def test_posting_cost_floor_default_cut_is_conservative():
    from goldintel import posting
    rule = dict(posting.DEFAULT)
    p = posting.price(rule, 1000, None, cost_basis=850)              # house unknown: 15 %
    assert p["price"] >= math.ceil(850 / 0.85) == 1000
    assert posting.cost_floor(850, 0.15) == 1000
    assert posting.cost_floor(0, 0.15) is None and posting.cost_floor(None, 0.15) is None
    with pytest.raises(ValueError):
        posting.cost_floor(100, 1.0)                                  # no division by zero


def test_cart_estimates_use_the_one_table():
    from goldintel import cartcheck
    assert cartcheck.CUT == fees.kind_cuts()


_CUT_NUM = re.compile(r"(?<![\d.])0?\.(?:05|15|85|95)(?!\d)")
_CUT_CTX = re.compile(r"cut|neutral|faction|alliance|horde|fee|NET\b", re.I)


def _offenders(paths, allowed):
    bad = []
    for p in paths:
        if p.name in allowed:
            continue
        for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            code = line.split("--")[0] if p.suffix == ".lua" else line.split("#")[0]
            if _CUT_NUM.search(code) and _CUT_CTX.search(code):
                bad.append(f"{p.relative_to(ROOT)}:{i}: {line.strip()}")
    return bad


def test_grep_no_other_cut_constant_in_python():
    bad = _offenders(PKG.rglob("*.py"), {"fees.py"})
    # one unrelated hit: the order-book side classifier (0.85/1.15 ratios, not a cut)
    bad = [b for b in bad if "buy-side" not in b]
    assert bad == [], "AH cut constants outside fees.py:\n" + "\n".join(bad)


def test_grep_one_cut_table_in_the_addon_and_none_in_the_dashboard():
    bad = _offenders(ADDON.glob("*.lua"), {"Data.lua"})
    assert bad == [], "AH cut constants outside Data.lua:\n" + "\n".join(bad)
    data = (ADDON / "Data.lua").read_text(encoding="utf-8")
    assert data.count("local CUT = {") == 1 and "GoldIntelData.fees" in data
    js = _offenders([ROOT / "web" / "app.js"], set())
    assert js == [], "\n".join(js)


def test_datafile_exports_fees_and_durations():
    from goldintel.services import Services
    repo = SQLiteRepository()
    out = datafile.user_state(Services(repo), 1_795_000_000_000)
    assert out["fees"] == fees.for_addon()
    assert out["durations"] == {"h": {1: 2, 2: 8, 3: 24}, "src": "assumed"}
    lua = datafile.to_lua(out["fees"])
    assert "neutral=0.15" in lua and "default=0.15" in lua
    assert "fees" in datafile.USER_KEYS and "durations" in datafile.USER_KEYS     # refreshed on quick writes


# ── durations: one table ───────────────────────────────────────────────────
def test_duration_table_assumed_by_default_and_labelled():
    t = durations.table(SQLiteRepository())
    assert t["hours"] == {1: 2, 2: 8, 3: 24} and t["source"] == "assumed" and not t["verified"]
    assert "assumed" in t["label"]
    assert durations.hours() == 8 and durations.hours(3) == 24
    assert durations.describe(2) == "8 h (assumed)"
    with pytest.raises(ValueError):
        durations.hours(4)
    assert durations.code_for_hours(24, t) == 3 and durations.code_for_hours(48, t) is None


def test_duration_table_configured_and_validated():
    repo = SQLiteRepository()
    repo.set_setting(durations.SETTING, {"1": 12, "2": 24, "3": 48})
    t = durations.table(repo)
    assert t["source"] == "configured" and t["hours"] == {1: 12, 2: 24, 3: 48}
    for bad in ({"1": 0, "2": 8, "3": 24}, {"1": 24, "2": 8, "3": 2}, {"1": 2, "2": 8}, {"1": "x", "2": 8, "3": 24},
                {"1": 2, "2": 8, "3": 1000}, "nonsense", None):
        repo.set_setting(durations.SETTING, bad)
        assert durations.table(repo)["source"] == "assumed", bad


def test_durations_learned_from_the_addon():
    repo = SQLiteRepository()
    sv = b'''GoldIntelDB = { ["schema"] = 1, ["durations"] = {
      [1] = { ["label"] = 12, ["t"] = 1795000000 }, [2] = { ["label"] = 24, ["owned"] = 24 },
      [3] = { ["label"] = 48 } } }'''
    rep = import_export(repo, sv)
    assert rep.durations == 3
    t = durations.table(repo)
    assert t["source"] == "client" and t["verified"] and t["hours"] == {1: 12, 2: 24, 3: 48}
    # the owned auction beats a contradicting label only once a second sample agrees (GB-034: one reading may have
    # measured an older auction of the item); the same save imported again is not a second sample
    repo2 = SQLiteRepository()
    durations.import_saved(repo2, {1: {"label": 2}, 2: {"label": 9, "owned": 8, "t": 100}, 3: {"label": 24}})
    assert durations.table(repo2)["hours"] == {1: 2, 2: 9, 3: 24}
    durations.import_saved(repo2, {2: {"label": 9, "owned": 8, "t": 100}})
    assert durations.table(repo2)["hours"] == {1: 2, 2: 9, 3: 24}
    durations.import_saved(repo2, {2: {"label": 9, "owned": 8, "t": 200}})
    assert durations.table(repo2)["hours"] == {1: 2, 2: 8, 3: 24}
    # an owned reading that agrees with the label needs no second sample
    repo2b = SQLiteRepository()
    durations.import_saved(repo2b, {1: {"label": 2}, 2: {"label": 8, "owned": 8}, 3: {"label": 24}})
    assert durations.table(repo2b)["hours"] == {1: 2, 2: 8, 3: 24}
    # one code seen on an owned auction singles out the 12/24/48 table
    repo3 = SQLiteRepository()
    durations.import_saved(repo3, {2: {"owned": 24}})
    t3 = durations.table(repo3)
    assert t3["hours"] == {1: 12, 2: 24, 3: 48} and t3["source"] == "client" and "code 2" in t3["label"]
    # nonsense is ignored, nothing is invented
    repo4 = SQLiteRepository()
    assert durations.import_saved(repo4, {1: {"owned": -5}, 2: {"label": float("inf")}, 7: {"owned": 3},
                                          3: {"owned": True}}) == 0
    assert durations.table(repo4)["source"] == "assumed"
    assert durations.import_saved(repo4, "x") == 0 and durations.import_saved(repo4, [{"owned": 2}]) == 1


SV_DEP = b'''GoldIntelDB = { ["schema"] = 1, ["deposits"] = {
  ["2589:20:2:horde"] = "120,quote,1795000000", ["2589:20:3:horde"] = "360,quote,1795000000" } }'''


def test_deposits_keyed_by_code_with_the_hours_believed():
    repo = SQLiteRepository()
    import_export(repo, SV_DEP)
    rows = {r["duration_code"]: r["duration_h"] for r in repo.query("SELECT * FROM auction_deposit")}
    assert rows == {2: 8, 3: 24}
    h = deposits.learned(repo, M)
    assert set(h[2589]) == {2, 3} and deposits.deposit_for(h, 2589, 20) == 120     # default code 2
    # the table later confirmed as 12/24/48: the code still finds the same deposit; the label follows
    repo.set_setting(durations.SETTING, {"1": 12, "2": 24, "3": 48})
    assert "at 24 h" in deposits.note(h, 2589, 20, 2, tab=durations.table(repo))


def test_old_hours_keyed_deposits_migrate_to_codes_and_are_kept():
    repo = SQLiteRepository()
    repo.conn.execute("DROP TABLE auction_deposit")      # schema.sql creates the new layout now (GB-094): an old DB had this
    repo.conn.execute("""CREATE TABLE auction_deposit (market_id TEXT NOT NULL, item_id INTEGER NOT NULL,
        quantity INTEGER NOT NULL, duration_h INTEGER NOT NULL, deposit INTEGER NOT NULL, source TEXT NOT NULL,
        observed_at INTEGER NOT NULL, PRIMARY KEY (market_id, item_id, quantity, duration_h, source))""")
    for h, d in ((12, 60), (24, 120), (48, 240), (7, 1)):
        repo.conn.execute("INSERT INTO auction_deposit VALUES (?,?,?,?,?,?,?)", (M, 2589, 20, h, d, "quote", 1))
    # before migration, reading still works (old layout mapped read-only)
    assert deposits.learned(repo, M)[2589][2]["deposit"] == 120
    deposits.ensure(repo)
    new = {r["duration_code"]: (r["duration_h"], r["deposit"]) for r in repo.query("SELECT * FROM auction_deposit")}
    assert new == {1: (12, 60), 2: (24, 120), 3: (48, 240)}
    assert repo.one("SELECT COUNT(*) n FROM auction_deposit_v1")["n"] == 4           # backup: nothing discarded
    deposits.ensure(repo)                                                             # idempotent
    assert repo.one("SELECT COUNT(*) n FROM auction_deposit")["n"] == 3
    import_export(repo, SV_DEP)                                                       # new imports land by code
    assert deposits.learned(repo, M)[2589][2]["deposit"] == 120


def test_expiry_uses_the_posted_duration():
    repo = SQLiteRepository()
    demand = {"units_per_day": 3.0, "lo80": 3.0, "sizing_per_day": 3.0, "trust": "good"}
    from goldintel.market.demand import share, sizing
    v, sh = sizing(demand), share(demand)
    risk = DepositRisk(repo, 0)
    p8 = risk.p_sell(M, 2589, 1, demand)
    assert p8["p"] == pytest.approx(round(1 - math.exp(-sh * v * 8 / 24), 4))         # default code 2 = 8 h
    p24 = risk.p_sell(M, 2589, 1, demand, duration=3)
    assert p24["p"] == pytest.approx(round(1 - math.exp(-sh * v * 1.0), 4))
    # an item rule posting at code 3 changes the listing length the model uses
    from goldintel import posting
    rules = posting.load(repo)
    rules["items"]["2589"] = {"dur": 3}
    repo.set_setting(posting.SETTING, rules)
    r2 = DepositRisk(repo, 0)
    assert r2.duration_code(2589) == 3 and r2.p_sell(M, 2589, 1, demand)["p"] == p24["p"]
    est = r2.assess(M, 2589, 1, demand)
    assert est["duration"]["code"] == 3 and est["duration"]["hours"] == 24 and est["duration"]["source"] == "assumed"


def test_grep_one_duration_table():
    """GI-015: codes <-> hours live only in market/durations.py (Python) and come from the app file or the
    client in the addon; no module hard-codes a listing length for a code any more."""
    pat = re.compile(r"\{\s*1\s*:\s*(?:2|12)\s*,\s*2\s*:\s*(?:8|24)\s*,\s*3\s*:\s*(?:24|48)\s*\}|duration_h\s*(?::\s*int\s*)?=\s*24\b"
                     r"|DURATION_H\s*=")
    bad = []
    for p in PKG.rglob("*.py"):
        if p.name == "durations.py":
            continue
        for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if pat.search(line.split("#")[0]):
                bad.append(f"{p.relative_to(ROOT)}:{i}: {line.strip()}")
    js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    if '"12 h"], ["2", "24 h"]' in js:
        bad.append("web/app.js: hard-coded duration labels")
    for p in ADDON.glob("*.lua"):
        for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            code = line.split("--")[0]
            if re.search(r"12\s*/\s*24\s*/\s*48|\[1\]\s*=\s*12\b", code):
                bad.append(f"{p.relative_to(ROOT)}:{i}: {line.strip()}")
    assert bad == [], "\n".join(bad)


def test_gb034_old_wrong_reading_is_superseded_by_two_newer_agreeing_readings():
    """GB-034 remainder: an old wrong owned-auction reading already in the app's DB (here 4 h for code 2,
    counted 3 times by an older addon) is marked superseded once 2 newer readings agree on another value;
    an older save imported afterwards (another account, a restored WTF) does not bring it back."""
    repo = SQLiteRepository()
    repo.set_setting(durations.CLIENT_SETTING, {"codes": {"2": {"owned": 4, "owned_n": 3, "t": 100}}})
    durations.import_saved(repo, {2: {"owned": 8, "t": 200}})
    rec = repo.get_setting(durations.CLIENT_SETTING)["codes"]["2"]
    assert rec["owned"] == 8 and rec["owned_n"] == 1 and "superseded" not in rec     # one reading: not yet
    durations.import_saved(repo, {2: {"owned": 8, "t": 300}})
    rec = repo.get_setting(durations.CLIENT_SETTING)["codes"]["2"]
    assert rec["owned"] == 8 and rec["owned_n"] == 2 and rec["superseded"] == [4]
    assert [x[1] for x in rec["samples"] if x[3]] == [4]                               # kept, marked
    durations.import_saved(repo, {2: {"owned": 4, "t": 100}})                          # the old save again
    durations.import_saved(repo, {2: {"owned": 4, "t": 150}})                          # an older account's
    rec = repo.get_setting(durations.CLIENT_SETTING)["codes"]["2"]
    assert rec["owned"] == 8 and rec["owned_n"] == 2
    assert durations.table(repo)["hours"] == {1: 2, 2: 8, 3: 24}
