"""Safe parser for WoW SavedVariables files.

SavedVariables are Lua source. This parser accepts ONLY the data subset WoW writes:
top-level `Name = <value>` assignments where values are nil/true/false, numbers, strings
and table constructors. It never evaluates code: function calls, operators, variables
and anything else are rejected. Size, depth and node limits guard against hostile files.
"""
from __future__ import annotations

import math
import re

MAX_BYTES = 256 * 1024 * 1024
MAX_DEPTH = 64
MAX_NODES = 20_000_000

_ESC = {"n": "\n", "t": "\t", "r": "\r", "a": "\a", "b": "\b", "f": "\f", "v": "\v",
        "\\": "\\", '"': '"', "'": "'", "\n": "\n"}
_NUM = re.compile(r"-?(?:0[xX][0-9a-fA-F]+|(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?|inf|nan)")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


class SVParseError(ValueError):
    pass


class _P:
    def __init__(self, src: str) -> None:
        self.s, self.i, self.n, self.nodes = src, 0, len(src), 0

    def err(self, msg: str) -> SVParseError:
        line = self.s.count("\n", 0, self.i) + 1
        return SVParseError(f"line {line}: {msg}")

    def ws(self) -> None:
        s, n = self.s, self.n
        while self.i < n:
            c = s[self.i]
            if c in " \t\r\n":
                self.i += 1
            elif s.startswith("--", self.i):
                m = re.match(r"--\[(=*)\[", s[self.i:self.i + 64])
                if m:
                    close = "]" + m.group(1) + "]"
                    j = s.find(close, self.i)
                    if j < 0:
                        raise self.err("unterminated comment")
                    self.i = j + len(close)
                else:
                    j = s.find("\n", self.i)
                    self.i = n if j < 0 else j + 1
            else:
                break

    def value(self, depth: int):
        self.nodes += 1
        if self.nodes > MAX_NODES:
            raise self.err("too many values")
        if depth > MAX_DEPTH:
            raise self.err("nesting too deep")
        self.ws()
        if self.i >= self.n:
            raise self.err("unexpected end of file")
        c = self.s[self.i]
        if c == "{":
            return self.table(depth + 1)
        if c in "\"'":
            return self.string(c)
        if c == "[" and re.match(r"\[=*\[", self.s[self.i:self.i + 64]):
            return self.long_string()
        m = _NAME.match(self.s, self.i)
        if m and m.group(0) in ("true", "false", "nil"):
            self.i = m.end()
            return {"true": True, "false": False, "nil": None}[m.group(0)]
        m = _NUM.match(self.s, self.i)
        if m:
            self.i = m.end()
            t = m.group(0)
            if t.lstrip("-").lower() in ("inf", "nan"):
                return -math.inf if t.startswith("-") and "inf" in t else (math.inf if "inf" in t else math.nan)
            if re.fullmatch(r"-?0[xX][0-9a-fA-F]+", t):
                return int(t, 16)
            if re.fullmatch(r"-?\d+", t):
                return int(t)
            return float(t)
        raise self.err(f"unexpected {self.s[self.i:self.i + 20]!r} (only data is allowed)")

    def string(self, q: str) -> str:
        s, i, out = self.s, self.i + 1, []
        while True:
            if i >= self.n:
                raise self.err("unterminated string")
            c = s[i]
            if c == q:
                self.i = i + 1
                return "".join(out)
            if c == "\n":
                raise self.err("newline in string")
            if c == "\\":
                i += 1
                if i >= self.n:
                    raise self.err("bad escape")
                e = s[i]
                if e.isdigit():
                    m = re.match(r"\d{1,3}", s[i:i + 3])
                    code = int(m.group(0))
                    if code > 255:
                        raise self.err("bad decimal escape")
                    out.append(chr(code))
                    i += len(m.group(0))
                    continue
                if e not in _ESC:
                    raise self.err(f"bad escape \\{e}")
                out.append(_ESC[e])
                i += 1
                continue
            out.append(c)
            i += 1

    def long_string(self) -> str:
        m = re.match(r"\[(=*)\[", self.s[self.i:self.i + 64])
        close = "]" + m.group(1) + "]"
        start = self.i + len(m.group(0))
        j = self.s.find(close, start)
        if j < 0:
            raise self.err("unterminated long string")
        self.i = j + len(close)
        body = self.s[start:j]
        return body[1:] if body.startswith("\n") else body

    def table(self, depth: int):
        self.i += 1  # {
        arr: list = []
        hsh: dict = {}
        while True:
            self.ws()
            if self.i >= self.n:
                raise self.err("unterminated table")
            c = self.s[self.i]
            if c == "}":
                self.i += 1
                break
            if c == "[" and not re.match(r"\[=*\[", self.s[self.i:self.i + 64]):
                self.i += 1
                key = self.value(depth)
                self.ws()
                if self.s[self.i:self.i + 1] != "]":
                    raise self.err("expected ]")
                self.i += 1
                self.expect("=")
                hsh[key] = self.value(depth)
            else:
                m = _NAME.match(self.s, self.i)
                save = self.i
                if m and m.group(0) not in ("true", "false", "nil"):
                    self.i = m.end()
                    self.ws()
                    if self.s[self.i:self.i + 1] == "=" and self.s[self.i:self.i + 2] != "==":
                        self.i += 1
                        hsh[m.group(0)] = self.value(depth)
                    else:
                        self.i = save
                        raise self.err(f"bare identifier {m.group(0)!r} is not data")
                else:
                    arr.append(self.value(depth))
            self.ws()
            if self.s[self.i:self.i + 1] in (",", ";"):
                self.i += 1
        if not hsh:
            return arr
        for k, v in enumerate(arr, start=1):
            hsh.setdefault(k, v)
        return hsh

    def expect(self, ch: str) -> None:
        self.ws()
        if self.s[self.i:self.i + 1] != ch:
            raise self.err(f"expected {ch!r}")
        self.i += 1


def parse_saved_variables(data: bytes | str) -> dict:
    """Return {global_name: value} for every top-level assignment."""
    if isinstance(data, bytes):
        if len(data) > MAX_BYTES:
            raise SVParseError("file too large")
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = data.decode("latin-1")
    else:
        text = data
    p = _P(text)
    out: dict = {}
    while True:
        p.ws()
        if p.i >= p.n:
            return out
        m = _NAME.match(p.s, p.i)
        if not m:
            raise p.err("expected a global assignment")
        name = m.group(0)
        p.i = m.end()
        p.expect("=")
        out[name] = p.value(0)
        p.ws()
        if p.s[p.i:p.i + 1] == ";":
            p.i += 1


def as_list(v) -> list:
    """Lua arrays may be serialised as {[1]=..,[2]=..}; normalise to a Python list."""
    if v is None:
        return []
    if isinstance(v, list):
        return v
    if isinstance(v, dict):
        ints = sorted(k for k in v if isinstance(k, int))
        return [v[k] for k in ints]
    raise TypeError("not a list")
