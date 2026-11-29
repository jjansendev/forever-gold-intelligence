"""Render tricky values with the real writer and run the result in liblua (tools/luarun.py)."""
import sys, math
sys.path.insert(0, "/home/claude/bughunt/src/core"); sys.path.insert(0, "/home/claude/bughunt/src/tools")
from goldintel.companion.datafile import render
from luarun import Lua
L = Lua()
data = {"names": {1: 'a"b', 2: 'x\\"]] = os.exit() --', 3: "new\nline\x01\x7f", 4: "]]"}, "f": {"inf": math.inf, "nan": math.nan}}
src = render(data) + """
assert(GoldIntelData.names[1] == 'a"b'); assert(GoldIntelData.names[2] == 'x\\\\"]] = os.exit() --')
assert(GoldIntelData.names[3] == "new\\nline\\1\\127"); assert(GoldIntelData.names[4] == "]]")
assert(GoldIntelData.f.inf == nil, "inf should read as an undefined global"); assert(GoldIntelData.f.nan == nil)
"""
print(L.describe()); print("escapes + inf/nan:", L.run(src.encode(), "t") or "all asserts passed")
print("bool key:", L.run((render({True: 1}) ).encode(), "t2"))
