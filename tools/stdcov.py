"""Line coverage of core/goldintel with the standard library only (no coverage/pytest-cov install).

As a pytest plugin (Python 3.12+, sys.monitoring):
    PYTHONPATH=tools STDCOV_OUT=/tmp/cov.json python3 -m pytest -q -p stdcov core/tests
Report (any Python 3.11+):
    python3 tools/stdcov.py /tmp/cov.json [api/server.py ...]   per-file %, total, and for the
                                                               files named the functions never run

Executable lines are the line numbers of every code object (as the audit measured: GI-059), so
the numbers compare with the audit's 87.0 % total / 67 % api/server.py.
"""
from __future__ import annotations

import ast
import atexit
import json
import os
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "core" / "goldintel"


def _install() -> None:
    mon = sys.monitoring
    tool = 3
    target = str(ROOT) + os.sep
    hits: dict[str, set[int]] = {}

    def _line(code, line):
        fn = code.co_filename
        if fn.startswith(target):
            hits.setdefault(fn, set()).add(line)
        return mon.DISABLE

    mon.use_tool_id(tool, "stdcov")
    mon.register_callback(tool, mon.events.LINE, _line)
    mon.set_events(tool, mon.events.LINE)

    def _dump():
        out = os.environ.get("STDCOV_OUT", "stdcov.json")
        with open(out, "w") as f:
            json.dump({k: sorted(v) for k, v in hits.items()}, f)
    atexit.register(_dump)


if __name__ != "__main__" and hasattr(sys, "monitoring"):
    _install()                     # imported as a pytest plugin (-p stdcov)


def _lines(code) -> set[int]:
    s = {ln for _, _, ln in code.co_lines() if ln is not None}
    for c in code.co_consts:
        if isinstance(c, types.CodeType):
            s |= _lines(c)
    return s


def report(cov_path: str, detail: list[str]) -> None:
    hits = json.load(open(cov_path))
    tot_e = tot_h = 0
    rows = []
    for p in sorted(ROOT.rglob("*.py")):
        ex = _lines(compile(p.read_text(), str(p), "exec"))
        h = set(hits.get(str(p), [])) & ex
        tot_e += len(ex)
        tot_h += len(h)
        if ex:
            rows.append((len(h) / len(ex) * 100, len(ex), len(h), str(p.relative_to(ROOT))))
    for pct, e, h, n in sorted(rows):
        print(f"{pct:5.1f}% {h:5d}/{e:5d} {n}")
    print(f"TOTAL {tot_h}/{tot_e} = {tot_h / tot_e * 100:.1f}%")
    for rel in detail:
        p = ROOT / rel
        h = set(hits.get(str(p), []))
        miss = []
        for n in ast.walk(ast.parse(p.read_text())):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                body = n.body
                first = body[1] if (len(body) > 1 and isinstance(body[0], ast.Expr)
                                    and isinstance(body[0].value, ast.Constant)) else body[0]
                if first.lineno not in h:
                    miss.append(f"{n.lineno}:{n.name}")
        print(f"{rel}: {len(miss)} functions never executed")
        print("   " + ", ".join(miss))


if __name__ == "__main__":
    report(sys.argv[1], sys.argv[2:])
