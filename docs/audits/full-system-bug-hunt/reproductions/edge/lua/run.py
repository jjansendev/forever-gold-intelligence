# Run an edge Lua script against the snapshot addon with the snapshot mock (read-only).
import sys
sys.dont_write_bytecode = True
sys.path.insert(0, "/home/claude/bughunt/src/tools")
import luarun
from pathlib import Path
script = Path(sys.argv[1]).resolve()
lua = luarun.Lua()
src = (f"ADDON_DIR = {str(luarun.ADDON)!r}; TEST_DIR = {str(luarun.TEST_DIR)!r}; LUA51_EMULATE = {'true' if lua.emulates51 else 'false'}\n"
       + Path("/home/claude/bughunt/work/edge/lua/harness.lua").read_text() + "\n" + script.read_text())
err = lua.run(src.encode(), script.name)
print("LUA:", lua.describe())
if err: print("ERROR:", err); sys.exit(1)
