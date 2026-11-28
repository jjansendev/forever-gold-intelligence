"""Docs match the software (GI-058): docs/API.md lists every route; the docs' fixed claims are not stale."""
from __future__ import annotations

import importlib.util
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _tool(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_api_md_lists_every_route_and_no_other():
    gen = _tool("gen_api_docs")
    rows = gen.routes()
    text = (ROOT / "docs" / "API.md").read_text(encoding="utf-8")
    assert gen.render(text, rows) == text, "docs/API.md is out of date: run python3 tools/gen_api_docs.py"
    assert f"{len(rows)} routes" in text                               # the route count
    assert gen.check_mentions(text, rows) == []
    assert len(rows) >= 100


def test_display_of_route_patterns():
    gen = _tool("gen_api_docs")
    assert gen.display(r"/api/items/(?P<key>[0-9]+(?:\|[\w:.;=,-]+)?)/signals") == "/api/items/{key}/signals"
    assert gen.display(r"/api/events/(?P<eid>\d+)/delete") == "/api/events/{eid}/delete"
    assert gen.display(r"/api/x/(\d+)") == "/api/x/{id}"


def test_docs_have_no_known_stale_claims():
    """The claims the audit found false (GI-058, GI-083) stay out of README and docs/."""
    stale = [r"\b107 (automated )?tests\b", r"not yet (been )?run in the game client", r"\bv0\.2(\.0)?\b",
             r"\b7-tab\b", r"schema v2\b", r"25 endpoints?"]
    files = [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))]
    hits = [f"{f.name}: {m.group(0)}" for f in files for pat in stale
            for m in re.finditer(pat, f.read_text(encoding="utf-8"), re.I)]
    assert hits == []


def test_ratchet_compares_without_line_numbers():
    mr = _tool("mypy_ratchet")
    base = mr.normalise(["goldintel/a.py:10: error: Bad thing  [arg-type]"])
    moved = mr.normalise(["goldintel/a.py:99: error: Bad thing  [arg-type]"])
    assert mr.compare(moved, base) == ([], [])
    more = mr.normalise(["goldintel/a.py:10: error: Bad thing  [arg-type]", "goldintel/a.py:11: error: Bad thing  [arg-type]"])
    new, fixed = mr.compare(more, base)
    assert new == ["goldintel/a.py: [arg-type] Bad thing (x1)"] and fixed == []
    assert mr.compare(mr.normalise([]), base) == ([], ["goldintel/a.py: [arg-type] Bad thing"])
