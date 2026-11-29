"""Every test with a wall-clock bound is marked `perf` (GB-185 / TEST-Q-004), so `-m "not perf"` really
leaves out every timing-dependent test on a loaded machine. A wall-clock bound is a comparison such as
`time.monotonic() - t0 < 2`, `took < 10` (took = a clock difference) or `0.45 <= elapsed`."""
from __future__ import annotations

import ast
from pathlib import Path

HERE = Path(__file__).resolve().parent
_CLOCKS = {"monotonic", "time", "perf_counter"}


def _clock_delta(n: ast.AST, timed: set[str]) -> bool:
    if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Sub):
        left = n.left
        return isinstance(left, ast.Call) and isinstance(left.func, ast.Attribute) and left.func.attr in _CLOCKS
    return isinstance(n, ast.Name) and n.id in timed


def unmarked_timing_tests(source: str) -> list[str]:
    out = []
    for fn in ast.walk(ast.parse(source)):
        if not isinstance(fn, ast.FunctionDef) or not fn.name.startswith("test_"):
            continue
        if any("perf" in ast.unparse(d) for d in fn.decorator_list):
            continue
        timed = {t.id for a in ast.walk(fn) if isinstance(a, ast.Assign) and _clock_delta(a.value, set())
                 for t in a.targets if isinstance(t, ast.Name)}
        for c in ast.walk(fn):
            if not isinstance(c, ast.Compare):
                continue
            sides = [c.left, *c.comparators]
            if any((isinstance(op, (ast.Lt, ast.LtE)) and _clock_delta(sides[i], timed)) or
                   (isinstance(op, (ast.Gt, ast.GtE)) and _clock_delta(sides[i + 1], timed))
                   for i, op in enumerate(c.ops)):
                out.append(fn.name)
                break
    return out


def test_the_scanner_finds_wall_clock_bounds():
    src = ("import time, pytest\n"
           "def test_a():\n    t0 = time.monotonic()\n    assert time.monotonic() - t0 < 2\n"
           "def test_b():\n    t0 = time.time()\n    took = time.time() - t0\n    assert 0.4 <= took < 1\n"
           "@pytest.mark.perf\ndef test_c():\n    t0 = time.monotonic()\n    assert time.monotonic() - t0 < 2\n"
           "def test_d():\n    t0 = time.monotonic()\n    assert time.monotonic() - t0 >= 0\n")
    assert unmarked_timing_tests(src) == ["test_a", "test_b"]


def test_every_wall_clock_bound_is_marked_perf():
    found = [f"{p.name}::{name}" for p in sorted(HERE.glob("test_*.py"))
             for name in unmarked_timing_tests(p.read_text(encoding="utf-8"))]
    assert found == [], "mark these @pytest.mark.perf (wall-clock bound): " + ", ".join(found)
