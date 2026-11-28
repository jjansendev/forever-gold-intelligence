r"""Run Lua from Python through a system liblua with ctypes: syntax checks and the addon's offline
tests (tools/addon_test).

WoW runs Lua 5.1, so a Lua 5.1 (or LuaJIT, which is 5.1) library is used when there is one. Otherwise
the installed Lua 5.4 runs the tests with a Lua 5.1 emulation layer (tools/addon_test/compat51.lua):
the 5.2+ library functions WoW doesn't have are removed (table.unpack, table.move, math.type,
utf8, bit32, string.pack, load() of a string, ...), tostring() and string.format('%d') behave as in
5.1, and the arguments 5.1 silently ignores (string.rep's separator, math.log's base, xpcall's extra
arguments) are errors. lint51() also rejects 5.2+ syntax (integer division, bitwise operators, goto,
labels) and the string escapes 5.1 reads differently (\x, \z, \u{}).

  python3 tools/luarun.py                 syntax + 5.1 lint for every addon file, then the addon tests

Environment: GOLDINTEL_LUA_LIB=/path/liblua.so picks the library; GOLDINTEL_REQUIRE_LUA51=1 fails unless
it is a real Lua 5.1 / LuaJIT (CI); GOLDINTEL_LUA51_EMULATION=0 turns the emulation layer off.
"""
from __future__ import annotations

import ctypes
import ctypes.util
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ADDON = ROOT / "addon" / "GoldIntel"
TEST_DIR = ROOT / "tools" / "addon_test"
# WoW's own version first: Lua 5.1 or LuaJIT (5.1 semantics), then Lua 5.4
CANDIDATES_51 = ["/usr/lib/x86_64-linux-gnu/liblua5.1.so.0", "/usr/lib/aarch64-linux-gnu/liblua5.1.so.0",
                 "/usr/lib/x86_64-linux-gnu/libluajit-5.1.so.2", "/usr/lib/aarch64-linux-gnu/libluajit-5.1.so.2",
                 "/opt/homebrew/opt/lua@5.1/lib/liblua5.1.dylib", "/usr/local/opt/lua@5.1/lib/liblua5.1.dylib",
                 "/opt/homebrew/lib/libluajit-5.1.dylib", "/usr/local/lib/libluajit-5.1.dylib",
                 "/usr/lib64/liblua-5.1.so", "/usr/lib64/libluajit-5.1.so.2"]
CANDIDATES_54 = ["/usr/lib/x86_64-linux-gnu/liblua5.4.so.0", "/usr/lib/aarch64-linux-gnu/liblua5.4.so.0",
                 "/opt/homebrew/lib/liblua.dylib", "/usr/local/lib/liblua.dylib", "/usr/local/lib/liblua5.4.dylib"]
CANDIDATES = CANDIDATES_51 + CANDIDATES_54


def find_lib() -> str | None:
    env = os.environ.get("GOLDINTEL_LUA_LIB")
    if env:
        return env if Path(env).exists() else None
    for c in CANDIDATES_51:
        if Path(c).exists():
            return c
    for name in ("lua5.1", "luajit-5.1"):
        found = ctypes.util.find_library(name)
        if found:
            return found
    for c in CANDIDATES_54:
        if Path(c).exists():
            return c
    return ctypes.util.find_library("lua5.4") or ctypes.util.find_library("lua")


class Lua:
    def __init__(self, path: str | None = None) -> None:
        path = path or find_lib()
        if not path:
            raise OSError("no liblua found (install liblua5.1-0, or liblua5.4-0 for the 5.1 emulation)")
        L = self.lib = ctypes.CDLL(path)
        self.path = path
        # Lua 5.1 / LuaJIT export lua_pcall and luaL_loadbuffer; 5.2+ only lua_pcallk / luaL_loadbufferx
        self.is51 = not hasattr(L, "lua_pcallk")
        self.version = "LuaJIT" if hasattr(L, "luaJIT_setmode") else ("5.1" if self.is51 else "5.2+")
        L.luaL_newstate.restype = ctypes.c_void_p
        L.luaL_openlibs.argtypes = [ctypes.c_void_p]
        if hasattr(L, "luaL_loadbufferx"):
            L.luaL_loadbufferx.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_char_p, ctypes.c_char_p]
            self._load = lambda st, src, name: L.luaL_loadbufferx(st, src, len(src), name, b"t")
        else:
            L.luaL_loadbuffer.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_char_p]
            self._load = lambda st, src, name: L.luaL_loadbuffer(st, src, len(src), name)
        if self.is51:
            L.lua_pcall.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int]
            self._pcall = lambda st: L.lua_pcall(st, 0, 0, 0)
        else:
            L.lua_pcallk.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p]
            self._pcall = lambda st: L.lua_pcallk(st, 0, 0, 0, None, None)
        L.lua_tolstring.restype = ctypes.c_char_p
        L.lua_tolstring.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
        L.lua_settop.argtypes = [ctypes.c_void_p, ctypes.c_int]
        L.lua_close.argtypes = [ctypes.c_void_p]
        self.L = L.luaL_newstate()
        L.luaL_openlibs(self.L)

    @property
    def emulates51(self) -> bool:
        return not self.is51 and os.environ.get("GOLDINTEL_LUA51_EMULATION", "1") != "0"

    def describe(self) -> str:
        if self.is51:
            return f"Lua {self.version} ({self.path})"
        return f"Lua {self.version} ({self.path})" + (" with the Lua 5.1 emulation layer" if self.emulates51 else
                                                     ", NO 5.1 emulation")

    def _err(self) -> str:
        s = self.lib.lua_tolstring(self.L, -1, None)
        self.lib.lua_settop(self.L, -2)
        return (s or b"?").decode("utf-8", "replace")

    def compile(self, source: bytes, name: str) -> str | None:
        """None if it parses, else the error. Leaves nothing on the stack."""
        rc = self._load(self.L, source, ("@" + name).encode())
        if rc != 0:
            return self._err()
        self.lib.lua_settop(self.L, -2)
        return None

    def run(self, source: bytes, name: str) -> str | None:
        rc = self._load(self.L, source, ("@" + name).encode())
        if rc != 0:
            return self._err()
        if self._pcall(self.L) != 0:
            return self._err()
        return None

    def close(self) -> None:
        self.lib.lua_close(self.L)


_STRIP = re.compile(r'--\[(=*)\[.*?\]\1\]|--[^\n]*|\[(=*)\[.*?\]\2\]|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'', re.S)


_ESCAPE_52 = {"x": "\\x hex escape", "z": "\\z escape", "u": "\\u{} escape"}


def lint51(text: str) -> list[str]:
    """Lua 5.2+ syntax that WoW's Lua 5.1 rejects (strings and comments removed first), and string
    escapes 5.1 reads differently: it keeps an unknown escape's character, so "\\x41" is "x41" in WoW."""
    code = _STRIP.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), text)
    problems = []
    for i, line in enumerate(code.splitlines(), 1):
        for pat, what in ((r"//", "integer division //"), (r"(?<![~=<>])&", "bitwise &"), (r"\|", "bitwise |"),
                          (r"~(?!=)", "bitwise ~"), (r"<<|>>", "bit shift"), (r"\bgoto\b", "goto"),
                          (r"::\w+::", "label")):
            if re.search(pat, line):
                problems.append(f"line {i}: {what}")
    for m in _STRIP.finditer(text):
        lit = m.group(0)
        if lit[0] not in "\"'":
            continue                                   # comments and long strings have no escapes
        for e in re.finditer(r"\\(.)", lit[1:-1]):
            what = _ESCAPE_52.get(e.group(1))
            if what and (e.group(1) != "u" or lit[1:-1][e.end():e.end() + 1] == "{"):
                problems.append(f"line {text.count(chr(10), 0, m.start()) + 1}: {what} (Lua 5.2+)")
    return problems


def check_addon() -> list[str]:
    lua = Lua()
    errors = []
    for f in sorted(ADDON.glob("*.lua")):
        text = f.read_text(encoding="utf-8")
        e = lua.compile(text.encode(), f.name)
        if e:
            errors.append(e)
        errors += [f"{f.name} {p}" for p in lint51(text)]
    lua.close()
    return errors


def run_addon_tests(export_path: str | None = None) -> str | None:
    lua = Lua()
    driver = TEST_DIR / "run.lua"
    src = (f"ADDON_DIR = {str(ADDON)!r}; TEST_DIR = {str(driver.parent)!r}\n"
           + ("LUA51_EMULATE = true\n" if lua.emulates51 else "")
           + (f"EXPORT_PATH = {export_path!r}\n" if export_path else "")).encode() + driver.read_bytes()
    err = lua.run(src, "run.lua")
    lua.close()
    return err


def require_ok() -> str | None:
    """None when this machine can run the addon tests as configured, else why not."""
    path = find_lib()
    if not path:
        return "no liblua found (install liblua5.1-0; liblua5.4-0 runs with the 5.1 emulation layer)"
    if os.environ.get("GOLDINTEL_REQUIRE_LUA51") == "1":
        lua = Lua(path)
        ok = lua.is51
        lua.close()
        if not ok:
            return f"GOLDINTEL_REQUIRE_LUA51=1 but {path} is not Lua 5.1 / LuaJIT"
    return None


if __name__ == "__main__":
    why = require_ok()
    if why:
        print("LUA", why)
        sys.exit(1)                                     # never a silent pass without a runtime
    probe = Lua()
    print("Lua runtime:", probe.describe())
    probe.close()
    errs = check_addon()
    for e in errs:
        print("SYNTAX", e)
    err = run_addon_tests()
    if err:
        print(err)
    sys.exit(1 if errs or err else 0)
