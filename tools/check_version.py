#!/usr/bin/env python3
"""Check (or with --write, sync) every copy of the version against the one source: the addon TOC (GI-083).

  python3 tools/check_version.py           exit 1 and list the copies that differ
  python3 tools/check_version.py --write   rewrite them to the TOC version

Copies kept in files: addon/GoldIntel/Core.lua (ns.VERSION) and core/pyproject.toml (version). The server,
the HTTP User-Agent, the Mac app bundle and the Windows release numbers read the TOC at run or build time.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOC = ROOT / "addon" / "GoldIntel" / "GoldIntel.toc"
COPIES = (
    (ROOT / "addon" / "GoldIntel" / "Core.lua", re.compile(r'^(ns\.VERSION\s*=\s*")([^"]*)(")', re.M)),
    (ROOT / "core" / "pyproject.toml", re.compile(r'^(version\s*=\s*")([^"]*)(")', re.M)),
)


def toc_version() -> str:
    m = re.search(r"^## Version:\s*(\S+)", TOC.read_text(encoding="utf-8"), re.M)
    if not m:
        raise SystemExit(f"no '## Version:' line in {TOC}")
    return m.group(1)


def check(write: bool = False) -> list[str]:
    want = toc_version()
    if not re.fullmatch(r"\d+\.\d+\.\d+", want):
        return [f"{TOC.relative_to(ROOT)}: version {want!r} is not X.Y.Z"]
    bad = []
    for path, rx in COPIES:
        text = path.read_text(encoding="utf-8")
        m = rx.search(text)
        if not m:
            bad.append(f"{path.relative_to(ROOT)}: no version line found")
        elif m.group(2) != want:
            if write:
                path.write_text(rx.sub(lambda x: x.group(1) + want + x.group(3), text, count=1), encoding="utf-8")
                print(f"{path.relative_to(ROOT)}: {m.group(2)} -> {want}")
            else:
                bad.append(f"{path.relative_to(ROOT)}: {m.group(2)} (the TOC says {want})")
    return bad


def main(argv: list[str]) -> int:
    bad = check(write="--write" in argv)
    for b in bad:
        print(b)
    if not bad:
        print(f"version {toc_version()} everywhere")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
