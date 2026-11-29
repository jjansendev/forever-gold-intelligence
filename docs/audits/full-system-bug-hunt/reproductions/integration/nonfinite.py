"""INT: datafile.to_lua writes non-finite floats as inf / -inf / nan; the game's Lua reads them as an
undefined global (nil) or fails the whole file. python3 -I nonfinite.py"""
import sys
sys.path.insert(0, "/home/claude/bughunt/src/core"); sys.path.insert(0, "/home/claude/bughunt/src/tools")
from goldintel.companion.datafile import render
import luarun
for label, v in (("nan", float("nan")), ("inf", float("inf")), ("-inf", float("-inf"))):
    text = render({"v": 2, "t": 1, "markets": {}, "ext": {"v": 1, "deals": {"v": 1, "roi": v}}})
    lua = luarun.Lua()
    err = lua.run((text + "\nprint('  GoldIntelData is', type(GoldIntelData), GoldIntelData and GoldIntelData.ext.deals.roi)\n").encode(), "GoldIntelData.lua")
    lua.close()
    print(f"{label:>5}: written as {text.split('roi=')[1].split('}')[0]!r}; Lua load error: {err}")
