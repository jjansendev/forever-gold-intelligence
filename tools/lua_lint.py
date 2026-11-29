"""Structural Lua 5.1 lint (no interpreter available in CI): tokenizes strings/comments/long
brackets correctly, then checks block keywords (function/if/for/while/do/repeat ... end/until)
and bracket balance, plus a few WoW-addon footguns. Not a full parser; it catches the
structural errors that stop a file from loading.

Usage: python3 tools/lua_lint.py [files...]
Without files it lints the addon and its tests (DEFAULT_GLOBS). Exit 1 on a problem, an unreadable file,
or when there is nothing to lint (a silent "0 file(s)" pass is a failure).
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_GLOBS = ("addon/GoldIntel/*.lua", "tools/addon_test/*.lua", "tools/addon_test/tabs/*.lua")

KEYWORDS = {"and", "break", "do", "else", "elseif", "end", "false", "for", "function", "if", "in",
            "local", "nil", "not", "or", "repeat", "return", "then", "true", "until", "while"}


def tokenize(src: str):
    i, line, n = 0, 1, len(src)
    while i < n:
        c = src[i]
        if c == "\n":
            line += 1; i += 1; continue
        if c in " \t\r":
            i += 1; continue
        if src.startswith("--", i):
            m = re.match(r"--\[(=*)\[", src[i:])
            if m:
                close = "]" + m.group(1) + "]"
                j = src.find(close, i)
                if j < 0:
                    raise SyntaxError(f"line {line}: unterminated long comment")
                line += src.count("\n", i, j); i = j + len(close)
            else:
                j = src.find("\n", i); i = n if j < 0 else j
            continue
        m = re.match(r"\[(=*)\[", src[i:])
        if m:
            close = "]" + m.group(1) + "]"
            j = src.find(close, i)
            if j < 0:
                raise SyntaxError(f"line {line}: unterminated long string")
            line += src.count("\n", i, j); i = j + len(close)
            yield ("str", "", line); continue
        if c in "\"'":
            j = i + 1
            while j < n and src[j] != c:
                if src[j] == "\\":
                    j += 1
                elif src[j] == "\n":
                    raise SyntaxError(f"line {line}: newline in string")
                j += 1
            if j >= n:
                raise SyntaxError(f"line {line}: unterminated string")
            i = j + 1
            yield ("str", "", line); continue
        m = re.match(r"[A-Za-z_][A-Za-z0-9_]*", src[i:])
        if m:
            w = m.group(0); i += len(w)
            yield ("kw" if w in KEYWORDS else "name", w, line); continue
        m = re.match(r"0[xX][0-9a-fA-F]+|\d+\.?\d*(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?", src[i:])
        if m:
            i += len(m.group(0)); yield ("num", m.group(0), line); continue
        for op in ("...", "..", "==", "~=", "<=", ">=", "::"):
            if src.startswith(op, i):
                i += len(op); yield ("op", op, line); break
        else:
            if c in "+-*/%^#<>=(){}[];:,.":
                i += 1; yield ("op", c, line)
            else:
                raise SyntaxError(f"line {line}: unexpected character {c!r}")


def lint(src: str) -> list[str]:
    errs: list[str] = []
    try:
        toks = list(tokenize(src))
    except SyntaxError as e:
        return [str(e)]
    stack: list[tuple[str, int]] = []
    pairs = {")": "(", "]": "[", "}": "{"}
    prev = None
    for kind, val, line in toks:
        if kind == "kw":
            if val in ("function", "if", "repeat"):
                stack.append((val, line))
            elif val in ("for", "while"):
                stack.append((val, line))          # their 'do' is consumed below
            elif val == "do":
                if stack and stack[-1][0] in ("for", "while") and not stack[-1][0].endswith("+do"):
                    stack[-1] = (stack[-1][0] + "+do", stack[-1][1])
                else:
                    stack.append(("do", line))
            elif val == "then":
                if not stack or stack[-1][0] not in ("if",):
                    errs.append(f"line {line}: 'then' without 'if'")
            elif val == "elseif":
                if not stack or stack[-1][0] != "if":
                    errs.append(f"line {line}: 'elseif' outside if")
            elif val == "else":
                if not stack or stack[-1][0] != "if":
                    errs.append(f"line {line}: 'else' outside if")
            elif val == "end":
                if not stack or stack[-1][0] in ("(", "[", "{", "repeat"):
                    errs.append(f"line {line}: unexpected 'end'")
                else:
                    top = stack.pop()
                    if top[0] in ("for", "while"):
                        errs.append(f"line {top[1]}: '{top[0]}' missing 'do'")
            elif val == "until":
                if not stack or stack[-1][0] != "repeat":
                    errs.append(f"line {line}: unexpected 'until'")
                else:
                    stack.pop()
        elif kind == "op":
            if val in "([{":
                stack.append((val, line))
            elif val in ")]}":
                if not stack or stack[-1][0] != pairs[val]:
                    errs.append(f"line {line}: unbalanced '{val}'")
                else:
                    stack.pop()
            elif val == "=" and prev and prev[0] == "op" and prev[1] in ("=", "~", "<", ">"):
                errs.append(f"line {line}: suspicious operator")
        if kind == "op" and val == "!=":
            errs.append(f"line {line}: use ~= not !=")
        prev = (kind, val)
    for what, line in stack:
        errs.append(f"line {line}: unclosed '{what.replace('+do', '')}'")
    if re.search(r"(?<![~=<>])!=", src):
        errs.append("uses '!=' (Lua uses '~=')")
    if re.search(r"\bcontinue\b", src):
        errs.append("uses 'continue' (not in Lua 5.1)")
    if re.search(r"\+=|-=", src):
        errs.append("uses compound assignment (not in Lua)")
    return errs


def default_paths() -> list[str]:
    return [str(p) for g in DEFAULT_GLOBS for p in sorted(ROOT.glob(g))]


def main(paths: list[str]) -> int:
    paths = paths or default_paths()
    if not paths:
        print("no Lua files to lint")
        return 1
    bad = 0
    for p in paths:
        try:
            with open(p, encoding="utf-8") as f:
                errs = lint(f.read())
        except (OSError, UnicodeDecodeError) as e:
            errs = [f"cannot read: {e}"]
        for e in errs:
            print(f"{p}: {e}")
        bad += bool(errs)
    print(f"{len(paths)} file(s), {bad} with problems")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
