# Runs a reproduction Lua script against the snapshot addon with the mock client (read-only use of src).
# usage: python3 run.py script.lua [--evidence]   (--evidence: GoldIntelData.lua from evidence/ instead of the stub)
import sys, os
sys.path.insert(0, "/home/claude/bughunt/src/tools")
import luarun
SRC = "/home/claude/bughunt/src"
script = sys.argv[1]
ev = "--evidence" in sys.argv
lua = luarun.Lua()
pre = (f"ADDON_DIR = {SRC + '/addon/GoldIntel'!r}; TEST_DIR = {SRC + '/tools/addon_test'!r}; "
       f"DATA_FILE = {('/home/claude/bughunt/evidence/GoldIntelData.lua' if ev else SRC + '/addon/GoldIntel/GoldIntelData.lua')!r}\n"
       + ("LUA51_EMULATE = true\n" if lua.emulates51 else ""))
src = pre + open("/home/claude/bughunt/work/addoncore/harness.lua").read() + "\n" + open(script).read()
err = lua.run(src.encode(), os.path.basename(script))
lua.close()
if err:
    print("LUA ERROR:", err); sys.exit(1)
