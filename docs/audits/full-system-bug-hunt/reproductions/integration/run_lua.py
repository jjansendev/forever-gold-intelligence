"""Run one integration Lua test file through the addon's own runtime (src/tools/luarun.py) and mock."""
import sys
sys.path.insert(0, "/home/claude/bughunt/src/tools")
import luarun
test = sys.argv[1]
extra = "".join(f"{a}\n" for a in sys.argv[2:])
lua = luarun.Lua()
src = (f"ADDON_DIR = {str(luarun.ADDON)!r}; TEST_DIR = {str(luarun.TEST_DIR)!r}; MY_TEST = {test!r}\n"
       + ("LUA51_EMULATE = true\n" if lua.emulates51 else "") + extra).encode() + open("/home/claude/bughunt/work/integration/drive.lua", "rb").read()
err = lua.run(src, "drive.lua")
print("ERR" if err else "OK", err or "")
