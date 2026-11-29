"""What the in-game data file writer emits for odd values (names with quotes/newlines/]] and control
chars, non-finite floats, bool keys, lone surrogates). Output is checked by eye and, where lupa/luarun is
not used, by the tokens it produces."""
import sys, math
sys.path.insert(0, "/home/claude/bughunt/src/core")
from goldintel.companion.datafile import to_lua, render
for v in ['a"b', 'back\\slash', 'new\nline', ']]--', 'ctl\x01\x7f', 'é漢', "\\0'", 'x\\"]] = os.exit() --']:
    print(repr(v), "->", to_lua(v))
print("inf ->", to_lua(math.inf), "| nan ->", to_lua(math.nan), "| 1e300*10 ->", to_lua(1e308*10))
print("bool key ->", to_lua({True: 1, "a b": 2, 3: "x"}, 1))
try:
    render({"n": "bad\udc80"}).encode("utf-8"); print("surrogate: encoded")
except UnicodeEncodeError as e:
    print("surrogate ->", type(e).__name__)
