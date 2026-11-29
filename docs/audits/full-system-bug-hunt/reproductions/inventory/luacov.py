"""Line + function coverage of addon/GoldIntel/*.lua under the existing offline tests (tools/addon_test),
using tools/luarun.py's Lua class and a debug.sethook line/call hook installed before run.lua.
Nothing under src/ is written. Executable lines are approximated: lines with code that is not only
`end`, `else`, `}`, `)`, `do`, `then` or a `local function`/`function` header (a header counts as run
when the function is called). Output: work/inventory/luacov.json and a table."""
import json, re, sys, os
from pathlib import Path
SRC = Path("/home/claude/bughunt/src")
sys.path.insert(0, str(SRC / "tools")); sys.dont_write_bytecode = True
import luarun
OUT = "/home/claude/bughunt/work/inventory/luacov_raw.txt"
lua = luarun.Lua()
ADDON = str(luarun.ADDON)
prelude = f'''
local addon = {ADDON!r}
local hits, calls = {{}}, {{}}
local getinfo, sub = debug.getinfo, string.sub
debug.sethook(function(ev, line)
  local info = getinfo(2, "S")
  local s = info.source
  if sub(s, 2, #addon + 1) == addon then
    if ev == "line" then
      local h = hits[s]; if not h then h = {{}}; hits[s] = h end
      h[line] = true
    else
      local c = calls[s]; if not c then c = {{}}; calls[s] = c end
      c[info.linedefined] = true
    end
  end
end, "lc")
COV_DUMP = function()
  local f = io.open({OUT!r}, "w")
  for s, h in pairs(hits) do for l in pairs(h) do f:write("L ", s, " ", l, "\\n") end end
  for s, c in pairs(calls) do for l in pairs(c) do f:write("C ", s, " ", l, "\\n") end end
  f:close()
end
'''
driver = luarun.TEST_DIR / "run.lua"
body = driver.read_bytes().decode()
# dump even when a test fails: wrap the final error
body = body.replace('print(string.format("addon tests:', 'COV_DUMP(); print(string.format("addon tests:', 1)
src = (f"ADDON_DIR = {ADDON!r}; TEST_DIR = {str(driver.parent)!r}\n" + ("LUA51_EMULATE = true\n" if lua.emulates51 else "") + prelude + body).encode()
err = lua.run(src, "run.lua"); lua.close()
print("run:", err or "ok")
hits, calls = {}, {}
for line in open(OUT):
    k, s, l = line.split(); s = Path(s[1:]).name
    (hits if k == "L" else calls).setdefault(s, set()).add(int(l))
SKIP = re.compile(r"^\s*(end[),;]*|else|\}[),;]*|\)[,;]*|do|then|repeat|)\s*$")
res = {}
for f in sorted(Path(ADDON).glob("*.lua")):
    text = f.read_text().splitlines()
    code = re.sub(r"--\[(=*)\[.*?\]\1\]", lambda m: "\n" * m.group(0).count("\n"), f.read_text(), flags=re.S)
    lines = [re.sub(r"--.*$", "", l) for l in code.splitlines()]
    execl = [i for i, l in enumerate(lines, 1) if l.strip() and not SKIP.match(l)]
    h = hits.get(f.name, set()); c = calls.get(f.name, set())
    covered = [i for i in execl if i in h or i in c]
    fdefs = [i for i, l in enumerate(lines, 1) if re.search(r"\bfunction\b", l)]
    never = []
    for i in fdefs:
        if i not in c:
            m = re.search(r"function\s*([\w.:]*)\s*\(", lines[i - 1])
            never.append(f"{i}:{(m.group(1) if m and m.group(1) else '<anon>')}")
    res[f.name] = {"exec": len(execl), "covered": len(covered), "funcs": len(fdefs), "funcs_run": len(fdefs) - len(never), "never": never}
tot_e = sum(v["exec"] for v in res.values()); tot_c = sum(v["covered"] for v in res.values())
for k, v in sorted(res.items(), key=lambda kv: kv[1]["covered"] / max(1, kv[1]["exec"])):
    print(f'{100*v["covered"]/max(1,v["exec"]):5.1f}% {v["covered"]:5}/{v["exec"]:<5} funcs {v["funcs_run"]:3}/{v["funcs"]:<3} {k}')
print(f"TOTAL {tot_c}/{tot_e} = {100*tot_c/tot_e:.1f}%")
json.dump(res, open("/home/claude/bughunt/work/inventory/luacov.json", "w"), indent=1)
