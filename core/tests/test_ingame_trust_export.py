"""In-game trust export (GI-004, GI-040; audit P3-04 / §7 Prompt 13): GoldIntelData.lua carries the app's
sell quote (resale), buy verdict, confidence, age, basis, flags, the true N of the N-day median and the
demand lo80 + trust, per item and per deal / flip / shopping / cart row, and the addon acts on them.

Scenarios from test_trust_scenarios (SYNTHETIC): a falling market (history 15s, market now 5s), a stale
house (last scan 14 h ago), a thin spike (2 listings at 30s vs a 5s median) and the baseline."""
import sys
from pathlib import Path

import pytest

from goldintel.companion import datafile, trustexport as TX
from goldintel.market.quote import TrustModel

sys.path.insert(0, str(Path(__file__).parent))
from test_trust_scenarios import MAT, NOW, H, M, build  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import luarun  # noqa: E402

FIELDS = ("mv", "min", "dpd", "med", "sig", "code", "lo", "cf", "days", "ag", "rs")


def decode(row: str, tr: dict) -> dict:
    """The addon's reading of a row (Data.lua D.item), in Python."""
    f = row.split(",")
    f += [""] * (len(FIELDS) - len(f))
    d = dict(zip(FIELDS, f))
    code = d["code"] or tr.get("c", "")
    return {"mv": int(d["mv"]) if d["mv"] else None, "med": int(d["med"]) if d["med"] else None,
            "code": code, "basis": {v: k for k, v in TX.BASIS.items() if v}.get(code[:1], "live"),
            "flags": {k for k, v in TX.FLAG.items() if v in code.rstrip("?!").lstrip("SMXVUCL")},
            "vd": code[-1:] if code[-1:] and code[-1:] in "?!" else "", "cf": int(d["cf"] or tr.get("cf", 0)),
            "days": int(d["days"] or tr.get("days", 0)), "ag": int(d["ag"]) if d["ag"] else None,
            "rs": int(d["rs"]) if d["rs"] else (int(d["mv"]) if d["mv"] else None), "lo": d["lo"]}


@pytest.fixture(scope="module")
def files():
    out = {}
    for name, kw in (("baseline", {}), ("stale", {}), ("thin_spike", {}), ("crash", {"hist_price": 1500})):
        svc, _ = build(name if name != "crash" else "crash", **kw)
        svc.repo.set_setting("cart", [{"k": "c1", "id": MAT, "q": 5, "max": 400, "from": "horde", "to": "neutral",
                                       "sell": 1500, "group": "cross"}])
        out[name] = (svc, datafile.build(svc, NOW))
    return out


def mat(files, name):
    h = files[name][1]["markets"]["horde"]
    return decode(h["items"][MAT], h["tr"]), h


def test_format_is_a_compatible_minor_bump(files):
    d = files["baseline"][1]
    assert d["v"] == datafile.FORMAT == 2 and d["vm"] == TX.FORMAT_MINOR == 1
    for _, f in files.values():
        for mk in f["markets"].values():
            # an older addon reads the first five fields with a fixed pattern: always at least five
            assert all(v.count(",") >= 4 for v in mk["items"].values())
            assert set(mk["tr"]) <= {"c", "cf", "days", "dt"}


def test_falling_market_resale_is_the_market_and_the_verdict_says_no(files):
    e, h = mat(files, "crash")
    assert e["mv"] == 500 and e["med"] == 1500                 # history 15s, the market now 5s
    assert e["rs"] == 500 and "falling" in e["flags"] and e["vd"] == "!"
    assert e["days"] == 11 and e["basis"] == "live"            # 10 days of history + today: "11-day median"


def test_stale_house_keeps_its_scan_time_and_flags_rows(files):
    e, h = mat(files, "stale")
    assert h["t"] == (NOW - 14 * H) // 1000 and h["cur"] == 0      # TRU-014: the newest scan, however old
    assert e["mv"] is None and e["basis"] == "median" and "stale" in e["flags"] and e["vd"] == "!"
    assert e["ag"] == 14 * 60                                        # dated by its newest raw observation
    assert e["rs"] == 500                                            # sell side: min(median 5s, last seen 15s)


def test_thin_spike_is_guarded_and_counted(files):
    e, h = mat(files, "thin_spike")
    assert e["mv"] == 500, "2 listings at 30s (6x the median) are not the market value (TRU-007)"
    assert {"thin", "lone_high"} <= e["flags"] and "t2" in e["code"] and e["vd"] in ("?", "!")


def test_baseline_is_a_plain_live_row(files):
    e, h = mat(files, "baseline")
    assert e["mv"] == 500 and e["basis"] == "live" and e["vd"] in ("", "?") and not ({"falling", "stale"} & e["flags"])


@pytest.mark.parametrize("name", ["baseline", "stale", "crash", "thin_spike"])
def test_resale_matches_the_apps_own_sell_quote(files, name):
    """One rule: the bulk export prices like TrustModel.sell_price on the full per-item analysis."""
    svc, d = files[name]
    e, _ = mat(files, name)
    q = TrustModel(svc.repo, svc.h, M, NOW).sell_price(str(MAT))
    assert e["rs"] == q.value and e["basis"] == q.basis
    assert ({"falling", "stale", "lone_high", "diverging"} & set(q.flags)) == ({"falling", "stale", "lone_high", "diverging"} & e["flags"])


def test_rows_carry_confidence_age_basis_flags(files):
    svc, d = files["crash"]
    cart = d["cart"][0]
    assert {"cf", "ag", "fl"} <= set(cart) and "f" in cart["fl"] and cart["vd"] == "!"
    assert "o" in cart["fl"], "the cheapest now (5s) is over the cart's max (4s)"
    svc2, d2 = files["baseline"]
    svc2.repo.set_setting("shopping.list", [{"rid": 1, "n": 2}])
    shop = datafile.shopping_for(svc2, M)
    ah = [x for x in shop if x["src"] == "AH"]
    assert ah and all({"cf", "fl"} <= set(x) for x in ah)
    rec = d2["markets"]["horde"]["recipes"][1].split(",")
    assert len(rec) >= 5 and rec[3].isdigit()                 # cost,profit,output,conf %,code[,age]


def test_row_fields_and_verdict_rules():
    assert TX.row_fields({"conf": 0.62, "age": 1800, "basis": "live", "flags": []}) == {"cf": 62, "ag": 30, "fl": ""}
    f = TX.row_fields({"conf": 0.3, "age": 50_000, "basis": "median", "flags": ["stale"], "provisional": True})
    assert f == {"cf": 30, "ag": 833, "fl": "Msp", "vd": "!"}
    assert TX.verdict(500, ["thin"], 0.8) == "?" and TX.verdict(500, [], 0.8) == ""
    assert TX.verdict(500, [], 0.1) == "!" and TX.verdict(None, [], 0.9) == "!"
    assert TX.code("live", ["thin", "provisional"], 2) == "t2p"


def test_two_listings_ten_times_apart_without_a_median_use_the_cheaper():
    from types import SimpleNamespace
    # floor-weighted stats already pick the cheap one for 1+1 units; a stack priced high can still win
    st = SimpleNamespace(market_value=57_750_000, min_unit=500, listings=2, units=21, thin=True)
    tm = TrustModel(None, None, M, NOW)
    t = TX.item_trust(tm, "1", st=st, observed_at=NOW - H, source="addon", hv_days=[], units_usual=None, snapshots=1,
                      demand=None, now=NOW)
    assert t["mv"] == 500 and t["rs"] == 500 and "lone_high" in t["flags"] and t["vd"] in ("?", "!")


def test_house_defaults_keep_rows_short():
    t = {"mv": 500, "rs": 500, "conf": 0.32, "observed_at": 1, "basis": "live", "flags": ["provisional"], "listings": 9,
         "days": 2, "med": None, "vd": "?", "lo": "4.5p"}
    tr = TX.house_defaults([t, dict(t), dict(t, conf=0.5)])
    assert tr == {"c": "p?", "cf": 32, "days": 2, "dt": "p"}
    assert TX.item_row(["500", "480", "6", "", ""], t, 1, 10, datafile._n, tr) == "500,480,6,,,,4.5"
    odd = dict(t, conf=0.5, flags=["falling"], vd="!", rs=450, observed_at=None, lo="")
    assert TX.item_row(["500", "480", "0", "", ""], odd, 1, 10, datafile._n, tr) == "500,480,0,,,f!,,50,,,450"


@pytest.mark.skipif(luarun.find_lib() is None, reason="liblua 5.4 not installed")
@pytest.mark.parametrize("name,expect_snipe", [("crash", False), ("stale", False), ("baseline", None)])
def test_addon_acts_on_the_exported_file(files, name, expect_snipe):
    """End to end: the real addon under the mock, reading the file the app wrote (no resale snipe on a
    falling or stale market; the label says the real N of the median; the scan time is always shown)."""
    svc, d = files[name]
    mock = ROOT / "tools" / "addon_test" / "mock_wow.lua"
    addon = ROOT / "addon" / "GoldIntel"
    lua = f"""
ADDON_DIR = {str(addon)!r}
dofile({str(mock)!r})
MOCK.time = {NOW // 1000}
{datafile.render(d)}
local ns = {{}}
for line in io.lines(ADDON_DIR .. "/GoldIntel.toc") do
  line = line:gsub("\\r", "")
  if line ~= "" and not line:match("^#") then
    local chunk, err = loadfile(ADDON_DIR .. "/" .. line); if not chunk then error(err) end
    chunk("GoldIntel", ns)
  end
end
fire("ADDON_LOADED", "GoldIntel"); fire("PLAYER_LOGIN"); advance(10)
GoldIntelDB.items[{MAT}] = {{ name = "MAT", sell = 1, stack = 20 }}
GoldIntelDB.settings.sniperMinProfit = 1
local e = ns.data.item({MAT}, "horde")
assert(e and e.trust, "trust fields read")
local all = {{}}
for _, l in ipairs(ns.tooltipLines({MAT})) do all[#all + 1] = l[1] .. "=" .. tostring(l[2]) end
local s = table.concat(all, "\\n"):gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", "")
assert(not s:find("30-day", 1, true), s)
assert(s:find("Horde AH, ", 1, true), "scan time shown: " .. s)
assert(s:find("Confidence=", 1, true), "confidence shown: " .. s)
local snipe = ns.snipeValue({MAT}, 100, 20)
SNIPE = snipe and snipe.kind or "none"
TEXT = s
"""
    L = luarun.Lua()
    err = L.run((lua + ({False: 'assert(SNIPE == "none" or SNIPE == "vendor", "no resale snipe: " .. SNIPE .. "\\n" .. TEXT)',
                         None: ""}[expect_snipe])).encode(), name)
    L.close()
    assert err is None, err
    if name == "stale":
        L = luarun.Lua()
        assert L.run((lua + 'assert(TEXT:find("(no current scan)", 1, true), TEXT)\n'
                            'assert(TEXT:find("11-day median", 1, true), TEXT)').encode(), "stale2") is None
        L.close()
