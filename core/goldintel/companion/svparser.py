"""Safe parser for WoW SavedVariables files.

SavedVariables are Lua source. This parser accepts ONLY the data subset WoW writes:
top-level `Name = <value>` assignments where values are nil/true/false, numbers, strings
and table constructors. It never evaluates code: function calls, operators, variables
and anything else are rejected. Size, depth and node limits guard against hostile files.
"""
from __future__ import annotations

import hashlib
import math
import re

MAX_BYTES = 256 * 1024 * 1024
MAX_DEPTH = 64
MAX_NODES = 20_000_000

_ESC = {"n": "\n", "t": "\t", "r": "\r", "a": "\a", "b": "\b", "f": "\f", "v": "\v",
        "\\": "\\", '"': '"', "'": "'", "\n": "\n"}
# non-finite numbers as C runtimes print them (inf, nan, -nan(ind), 1.#INF, 1.#QNAN): read, then left out
_NUM = re.compile(r"-?(?:0[xX][0-9a-fA-F]+|1\.#(?:INF|QNAN|SNAN|IND)0*|(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?"
                  r"|inf(?:inity)?|nan(?:\([A-Za-z0-9_]*\))?)")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


class SVParseError(ValueError):
    pass


INT_MIN, INT_MAX = -(2 ** 63), 2 ** 63 - 1     # what SQLite (and so every table here) can store


class _P:
    def __init__(self, src: str) -> None:
        self.s, self.i, self.n, self.nodes = src, 0, len(src), 0
        # values that can't be stored as read (GB-016): a number that isn't finite or doesn't fit in 64 bits
        # becomes nil (the field is skipped, the record kept); a table entry whose key can't be a key is
        # left out. Counted, never an error that costs the whole file.
        self.dropped = {"numbers": 0, "keys": 0}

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
            if "#" in t or t.lstrip("-").lower().startswith(("inf", "nan")):
                v = -math.inf if t.startswith("-") and "inf" in t else (math.inf if "inf" in t else math.nan)
            elif re.fullmatch(r"-?0[xX][0-9a-fA-F]+", t):
                v = int(t, 16)
            elif re.fullmatch(r"-?\d+", t):
                v = int(t) if len(t) <= 40 else INT_MAX + 1     # (a 4,000-digit literal is not parsed at all)
            else:
                try:
                    v = float(t)
                except (OverflowError, ValueError):
                    v = math.inf
            if isinstance(v, float) and not math.isfinite(v) or isinstance(v, int) and not INT_MIN <= v <= INT_MAX:
                self.dropped["numbers"] += 1
                return None
            return v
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
                val = self.value(depth)
                try:
                    if key is None or isinstance(key, float) and key != key:
                        raise TypeError("nil key")
                    hsh[key] = val
                except TypeError:                    # a table as a key (unhashable), nil: left out
                    self.dropped["keys"] += 1
            else:
                m = _NAME.match(self.s, self.i)
                save = self.i
                if m and m.group(0) not in ("true", "false", "nil"):
                    self.i = m.end()
                    self.ws()
                    if self.s[self.i:self.i + 1] == "=" and self.s[self.i:self.i + 2] != "==":
                        self.i += 1
                        hsh[m.group(0)] = self.value(depth)
                    elif m.group(0).lower() in ("inf", "infinity", "nan"):
                        self.i = save                    # a non-finite number in a list (left out by value())
                        arr.append(self.value(depth))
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


def decode_text(data: bytes | str) -> str:
    """The file's text (UTF-8, else Latin-1, as WoW may write either); too large a file is refused."""
    if isinstance(data, bytes):
        if len(data) > MAX_BYTES:
            raise SVParseError("file too large")
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            return data.decode("latin-1")
    return data


def parse_saved_variables(data: bytes | str, report: dict | None = None) -> dict:
    """Return {global_name: value} for every top-level assignment. report (optional) gets the counts of
    values left out because they can't be stored ({"numbers": n, "keys": n})."""
    text = decode_text(data)
    p = _P(text)
    out: dict = {}
    while True:
        p.ws()
        if p.i >= p.n:
            if report is not None:
                report.update(p.dropped)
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


# ── section split (the importer's unchanged-section skip) ─────────────────────────────────────────
# split_sections() cuts the file's text into its top-level assignments and, inside the table assigned
# to `table` (GoldIntelDB), its depth-1 entries `["key"] = value` / `key = value`, WITHOUT parsing the
# values: only the strings (to tell a brace in a string from a table's) and the braces are tracked, with
# regular expressions (a fraction of the parse's time). It is deliberately strict: it handles the data
# WoW writes (double-quoted strings, no comments) and anything else - a comment, a single-quoted or long
# string, an unterminated string, unbalanced braces, a positional or non-string key at depth 1, a key
# written twice, text between entries that isn't a separator - gives None, and the caller parses the
# whole file as before.
_STR = re.compile(r'"(?:[^"\\\n]|\\[\s\S])*"')
_ODD = re.compile(r"'|--|\[=*\[")
_BRACE = re.compile(r"[{}]")
_WS = re.compile(r"\s*")
_GLOBAL = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\s*=(?!=)\s*")
_KEY = re.compile(r'(?:\["([A-Za-z0-9_ .:\-]*)"\]|([A-Za-z_][A-Za-z0-9_]*))\s*=(?!=)\s*')
_SCALAR = re.compile(r'"(?:[^"\\\n]|\\[\s\S])*"|[^\s,;{}"=]+')
_SEP = re.compile(r"\s*[,;]?\s*")


class _Doubt(Exception):
    pass


def _skip(s: str, i: int, rx: re.Pattern = _WS) -> int:
    m = rx.match(s, i)
    return m.end() if m else i


def split_sections(text: str, table: str = "GoldIntelDB") -> dict | None:
    """-> {"globals": [(name, raw assignment text)] in file order (`table`'s own as (table, None)),
    "entries": [(key, raw entry text)] of `table`'s depth-1 entries in file order}, or None when the
    text can't be split with certainty (the caller then parses it all)."""
    try:
        return _split(text, table)
    except _Doubt:
        return None


def _mask(s: str) -> str:
    """s with the braces inside strings hidden (same length, so positions stay); _Doubt for anything
    but WoW's plain data: a comment, a long or single-quoted string, an unterminated string."""
    bare = _STR.sub('""', s)
    if _ODD.search(bare) or '"' in bare.replace('""', ""):
        raise _Doubt("not plain data")
    if bare.count("{") == s.count("{") and bare.count("}") == s.count("}"):
        return s                                   # no brace inside a string (the usual case)

    def hide(m: re.Match) -> str:
        t = m.group(0)
        return t if "{" not in t and "}" not in t else '"' + "_" * (len(t) - 2) + '"'
    return _STR.sub(hide, s)


def _split(s: str, table: str) -> dict | None:
    m_s = _mask(s)
    ends: dict[int, int] = {}                      # "{" of a top-level or depth-1 table -> its "}"
    stack: list[int] = []
    for m in _BRACE.finditer(m_s):
        if m.group(0) == "{":
            stack.append(m.start())
        else:
            if not stack:
                raise _Doubt("unbalanced braces")
            o = stack.pop()
            if len(stack) <= 1:
                ends[o] = m.start()
    if stack:
        raise _Doubt("unbalanced braces")

    def value_end(i: int) -> int:
        if m_s.startswith("{", i):
            if i not in ends:
                raise _Doubt("table")
            return ends[i] + 1
        v = _SCALAR.match(m_s, i)
        if not v:
            raise _Doubt("no value")
        return v.end()

    n = len(s)
    glob: list = []
    entries: list | None = None
    names: set = set()
    i = _skip(m_s, 0)
    while i < n:
        g = _GLOBAL.match(m_s, i)
        if not g or g.group(1) in names:
            raise _Doubt("expected a new global assignment")
        names.add(g.group(1))
        if g.group(1) == table:
            o = g.end()
            if not m_s.startswith("{", o) or o not in ends:
                raise _Doubt("the table is not a table constructor")
            entries = _entries(s, m_s, o + 1, ends[o], value_end)
            glob.append((table, None))
            i = ends[o] + 1
        else:
            end = value_end(g.end())
            glob.append((g.group(1), s[i:end]))
            i = end
        i = _skip(m_s, i)
        if m_s.startswith(";", i):
            i = _skip(m_s, i + 1)
    if entries is None:
        return None
    return {"globals": glob, "entries": entries}


def _entries(s: str, m_s: str, i: int, close: int, value_end) -> list:
    out: list = []
    seen: set = set()
    i = _skip(m_s, i)
    while i < close:
        m = _KEY.match(s, i)
        key = (m.group(1) if m.group(1) is not None else m.group(2)) if m else None
        if m is None or key is None or key in seen or key in ("true", "false", "nil"):
            raise _Doubt("a depth-1 entry without a plain string key")
        seen.add(key)
        end = value_end(m.end())
        if end > close:
            raise _Doubt("an entry past the table's end")
        out.append((key, s[i:end]))
        i = _skip(m_s, end, _SEP)
        if i < close and not any(c in m_s[end:i] for c in ",;"):
            raise _Doubt("two entries without a separator")
        if i > close:
            raise _Doubt("past the table's end")
    return out


def section_hash(raw: str) -> str:
    return hashlib.blake2b(raw.encode("utf-8", "surrogatepass"), digest_size=16).hexdigest()


def assemble(split: dict, keep, table: str = "GoldIntelDB") -> str:
    """The file's text with only the depth-1 entries of `table` whose key is in keep (the rest of the
    file as it was): parsing it gives the full parse minus the entries left out."""
    parts = []
    for name, raw in split["globals"]:
        if raw is None:
            body = ",\n".join(t for k, t in split["entries"] if k in keep)
            parts.append(f"{table} = {{\n{body}\n}}")
        else:
            parts.append(raw)
    return "\n".join(parts) + "\n"
