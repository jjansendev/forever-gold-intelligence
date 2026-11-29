"""The hosted image's build context (GB-053): every file the Dockerfile COPYs survives .dockerignore. The
server reads its version from the addon TOC (GI-083), which `addon` in .dockerignore used to exclude, so
`docker build` failed. CI also builds the image (the `docker` job); this test needs no Docker."""
from __future__ import annotations

import fnmatch
import shlex
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _patterns() -> list[tuple[bool, str]]:
    out = []
    for line in (ROOT / ".dockerignore").read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        neg = line.startswith("!")
        out.append((neg, line[1:].strip("/") if neg else line.strip("/")))
    return out


def excluded(rel: str, patterns=None) -> bool:
    """Docker's rule: the last pattern matching the path, or one of its parent directories, decides."""
    parts = rel.split("/")
    prefixes = ["/".join(parts[:i]) for i in range(1, len(parts) + 1)]
    out = False
    for neg, pat in patterns if patterns is not None else _patterns():
        if any(fnmatch.fnmatchcase(p, pat) for p in prefixes):
            out = not neg
    return out


def _copy_sources() -> list[str]:
    srcs = []
    for line in (ROOT / "Dockerfile").read_text(encoding="utf-8").splitlines():
        if line.strip().upper().startswith("COPY "):
            args = [a for a in shlex.split(line.strip()[5:]) if not a.startswith("--")]
            srcs += args[:-1]
    return srcs


def test_matcher_follows_docker_rules():
    pats = [(False, "addon"), (True, "addon/GoldIntel/GoldIntel.toc"), (False, "*.db")]
    assert excluded("addon/GoldIntel/Core.lua", pats)
    assert not excluded("addon/GoldIntel/GoldIntel.toc", pats)
    assert excluded("x.db", pats) and not excluded("core/goldintel/db/schema.sql", pats)


def test_every_copied_file_is_in_the_build_context():
    srcs = _copy_sources()
    assert "addon/GoldIntel/GoldIntel.toc" in srcs and "core/goldintel" in srcs
    for src in srcs:
        p = ROOT / src
        assert p.exists(), src
        files = [f for f in p.rglob("*") if f.is_file() and "__pycache__" not in f.parts] if p.is_dir() else [p]
        assert files, src
        kept = [f for f in files if not excluded(f.relative_to(ROOT).as_posix())]
        assert kept, f"{src}: .dockerignore excludes everything the Dockerfile copies"
        if p.is_dir():                       # source files are never dropped from a copied directory
            lost = [f for f in files if f.suffix in (".py", ".sql", ".js", ".html", ".css") and f not in kept]
            assert not lost, lost[:5]
