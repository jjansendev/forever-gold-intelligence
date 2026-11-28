#!/usr/bin/env python3
"""mypy as a ratchet (GI-113): CI fails only on type errors that are not in the baseline.

  python3 tools/mypy_ratchet.py            run mypy on core/goldintel, compare with core/mypy-baseline.txt
  python3 tools/mypy_ratchet.py --update   rewrite the baseline (after fixing errors, so it only shrinks)

Errors are compared without line numbers ("file: [code] message" with a count), so moving code does not
trip the check; a new error of the same kind in the same file does. Fixed errors are reported so the
baseline can be tightened with --update. mypy settings are in core/pyproject.toml ([tool.mypy]).
"""
from __future__ import annotations

import collections
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "core"
BASELINE = CORE / "mypy-baseline.txt"
LINE = re.compile(r"^(?P<file>[^:]+\.py):\d+(?::\d+)?: error: (?P<msg>.*?)\s+\[(?P<code>[a-z0-9-]+)\]$")


def run_mypy() -> list[str]:
    r = subprocess.run([sys.executable, "-m", "mypy", "goldintel", "--no-error-summary", "--no-pretty",
                        "--show-error-codes", "--no-color-output"], cwd=CORE, capture_output=True, text=True)
    if r.returncode not in (0, 1) or ("error:" not in r.stdout and r.returncode == 1):
        sys.stderr.write(r.stdout + r.stderr)
        raise SystemExit(f"mypy did not run (exit {r.returncode}); install it with: python -m pip install mypy")
    return r.stdout.splitlines()


def normalise(lines: list[str]) -> collections.Counter:
    out: collections.Counter = collections.Counter()
    for ln in lines:
        m = LINE.match(ln.strip())
        if m:
            msg = re.sub(r"\s+", " ", m["msg"]).strip()
            out[f"{m['file'].replace(chr(92), '/')}: [{m['code']}] {msg}"] += 1
    return out


def read_baseline(path: Path = BASELINE) -> collections.Counter:
    out: collections.Counter = collections.Counter()
    if path.is_file():
        for ln in path.read_text(encoding="utf-8").splitlines():
            if ln and not ln.startswith("#"):
                n, _, key = ln.partition(" ")
                out[key] = int(n)
    return out


def write_baseline(c: collections.Counter, path: Path = BASELINE) -> None:
    body = "".join(f"{n} {k}\n" for k, n in sorted(c.items()))
    path.write_text("# mypy ratchet baseline (tools/mypy_ratchet.py --update); count, file, code, message\n" + body,
                    encoding="utf-8")


def compare(now: collections.Counter, base: collections.Counter) -> tuple[list[str], list[str]]:
    new = [f"{k} (x{n - base.get(k, 0)})" for k, n in sorted(now.items()) if n > base.get(k, 0)]
    fixed = [k for k, n in sorted(base.items()) if now.get(k, 0) < n]
    return new, fixed


def main(argv: list[str]) -> int:
    now = normalise(run_mypy())
    if "--update" in argv:
        write_baseline(now)
        print(f"baseline written: {sum(now.values())} errors")
        return 0
    new, fixed = compare(now, read_baseline())
    print(f"mypy: {sum(now.values())} errors (baseline {sum(read_baseline().values())})")
    if fixed:
        print(f"{len(fixed)} baseline entries fixed; tighten with: python3 tools/mypy_ratchet.py --update")
    if new:
        print("NEW type errors (not in core/mypy-baseline.txt):")
        for n in new:
            print("  " + n)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
