"""Run Lua from Python through the system liblua (5.4) with ctypes: syntax checks and the addon's
offline tests (tools/addon_test). WoW runs Lua 5.1, so lint51() also rejects 5.2+ syntax that 5.4
would accept (integer division, bitwise operators, goto).

  python3 tools/luarun.py                 syntax + 5.1 lint for every addon file, then the addon tests
"""
from __future__ import annotations

import ctypes
import ctypes.util
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ADDON = ROOT / "addon" / "GoldIntel"
CANDIDATES = ["/usr/lib/x86_64-linux-gnu/liblua5.4.so.0", "/usr/lib/aarch64-linux-gnu/liblua5.4.so.0",
              "/opt/homebrew/lib/liblua.dylib", "/usr/local/lib/liblua.dylib", "/usr/local/lib/liblua5.4.dylib"]


def find_lib() -> str | None:
    for c in CANDIDATES:
        if Path(c).exists():
            return c
    return ctypes.util.find_library("lua5.4") or ctypes.util.find_library("lua")


class Lua:
    def __init__(self) -> None:
        path = find_lib()
        if not path:
            raise OSError("liblua 5.4 not found")
        L = self.lib = ctypes.CDLL(path)
        L.luaL_newstate.restype = ctypes.c_void_p
        L.luaL_openlibs.argtypes = [ctypes.c_void_p]
        L.luaL_loadstring.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        L.luaL_loadbufferx.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_char_p, ctypes.c_char_p]
        L.lua_pcallk.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p]
        L.lua_tolstring.restype = ctypes.c_char_p
        L.lua_tolstring.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
        L.lua_settop.argtypes = [ctypes.c_void_p, ctypes.c_int]
        L.lua_close.argtypes = [ctypes.c_void_p]
        self.L = L.luaL_newstate()
        L.luaL_openlibs(self.L)

    def _err(self) -> str:
        s = self.lib.lua_tolstring(self.L, -1, None)
        self.lib.lua_settop(self.L, -2)
        return (s or b"?").decode("utf-8", "replace")

    def compile(self, source: bytes, name: str) -> str | None:
        """None if it parses, else the error. Leaves nothing on the stack."""
        rc = self.lib.luaL_loadbufferx(self.L, source, len(source), ("@" + name).encode(), b"t")
        if rc != 0:
            return self._err()
        self.lib.lua_settop(self.L, -2)
        return None

    def run(self, source: bytes, name: str) -> str | None:
        rc = self.lib.luaL_loadbufferx(self.L, source, len(source), ("@" + name).encode(), b"t")
        if rc != 0:
            return self._err()
        if self.lib.lua_pcallk(self.L, 0, 0, 0, None, None) != 0:
            return self._err()
        return None

    def close(self) -> None:
        self.lib.lua_close(self.L)


_STRIP = re.compile(r'--\[(=*)\[.*?\]\1\]|--[^\n]*|\[(=*)\[.*?\]\2\]|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'', re.S)


def lint51(text: str) -> list[str]:
    """Lua 5.2+ syntax that WoW's Lua 5.1 rejects (strings and comments removed first)."""
    code = _STRIP.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), text)
    problems = []
    for i, line in enumerate(code.splitlines(), 1):
        for pat, what in ((r"//", "integer division //"), (r"(?<![~=<>])&", "bitwise &"), (r"\|", "bitwise |"),
                          (r"~(?!=)", "bitwise ~"), (r"<<|>>", "bit shift"), (r"\bgoto\b", "goto"),
                          (r"::\w+::", "label")):
            if re.search(pat, line):
                problems.append(f"line {i}: {what}")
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
    driver = ROOT / "tools" / "addon_test" / "run.lua"
    src = (f"ADDON_DIR = {str(ADDON)!r}; TEST_DIR = {str(driver.parent)!r}\n"
           + (f"EXPORT_PATH = {export_path!r}\n" if export_path else "")).encode() + driver.read_bytes()
    err = lua.run(src, "run.lua")
    lua.close()
    return err


if __name__ == "__main__":
    errs = check_addon()
    for e in errs:
        print("SYNTAX", e)
    err = run_addon_tests()
    if err:
        print(err)
    sys.exit(1 if errs or err else 0)
