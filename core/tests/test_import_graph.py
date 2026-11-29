"""The import graph of core/goldintel as a ratchet (GI-057, TD-04, P4-07).

Built from the source with ast (stdlib): every `import` / `from ... import` of a goldintel module, at the
top of a module or inside a function (lazy imports count: they are how the cycles were hidden), except
under `if TYPE_CHECKING:` (never run). It checks:

* import time (top-level imports only) has no cycle at all;
* the DB layer (goldintel/db/) imports only infrastructure (the writer queue, backups, file modes, the
  plain data of models.py / markets.py) and the upward edges still listed in KNOWN_DB_UPWARD;
* the cycles (strongly connected components of the full graph) do not grow: their number, the modules
  in them and the largest one stay at or under the recorded ceilings. Lower them when a change breaks a
  cycle (the test says so).
* api/server.py runs no table SQL itself (the handlers call Services methods).

Before P4-07 (commit a4e9f4b, same counting): 6 cycles, 47 modules in them, the largest 27; the DB layer
imported events, world_maps (seeds) and crafting.profit.
"""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

PKG = Path(__file__).resolve().parents[1] / "goldintel"

MAX_CYCLES = 6
MAX_MODULES_IN_CYCLES = 43
MAX_LARGEST_CYCLE = 25

DB_ALLOWED = {"goldintel.writer", "goldintel.backup", "goldintel.filemodes", "goldintel.models", "goldintel.markets"}
# Upward edges of the DB layer still to remove (a test failure asks to drop an entry once it is gone):
#   the legacy auction_deposit conversion inside migrate() uses market/deposits.ensure (its layout and
#   the legacy duration table); the repository's bulk-read helpers consult market/prefetch (a leaf module
#   with no imports of its own)
KNOWN_DB_UPWARD = {("goldintel.db.repository", "goldintel.market.deposits"),
                   ("goldintel.db.repository", "goldintel.market.prefetch")}


def _modules() -> dict[str, Path]:
    out = {}
    for p in PKG.rglob("*.py"):
        parts = list(p.relative_to(PKG.parent).with_suffix("").parts)
        if parts[-1] == "__init__":
            parts = parts[:-1]
        out[".".join(parts)] = p
    return out


def _resolve(mod: str, is_pkg: bool, level: int, name: str | None) -> str:
    if not level:
        return name or ""
    base = mod.split(".") if is_pkg else mod.split(".")[:-1]
    base = base[:len(base) - (level - 1)]
    return ".".join(base + (name.split(".") if name else []))


def build_graph() -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """-> (all edges, top-level edges) between goldintel modules."""
    mods = _modules()
    edges: dict[str, set[str]] = {m: set() for m in mods}
    top: dict[str, set[str]] = {m: set() for m in mods}
    for m, p in mods.items():
        tree = ast.parse(p.read_text(encoding="utf-8"))
        is_pkg = p.name == "__init__.py"
        toplevel = {id(n) for n in tree.body}
        skip: set[int] = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.If) and "TYPE_CHECKING" in ast.unparse(n.test):
                skip.update(id(x) for b in n.body for x in ast.walk(b))
        for node in ast.walk(tree):
            if id(node) in skip:
                continue
            targets: list[str] = []
            if isinstance(node, ast.Import):
                targets = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                base = _resolve(m, is_pkg, node.level, node.module)
                targets = [f"{base}.{a.name}" if f"{base}.{a.name}" in mods else base for a in node.names]
            for t in targets:
                while t and t not in mods:
                    t = t.rpartition(".")[0]
                if t and t != m and t.startswith("goldintel"):
                    edges[m].add(t)
                    if id(node) in toplevel:
                        top[m].add(t)
    return edges, top


def cycles(g: dict[str, set[str]]) -> list[list[str]]:
    """Strongly connected components with more than one module (Tarjan)."""
    sys.setrecursionlimit(max(sys.getrecursionlimit(), 10_000))
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on: set[str] = set()
    out: list[list[str]] = []

    def visit(v: str) -> None:
        index[v] = low[v] = len(index)
        stack.append(v)
        on.add(v)
        for w in sorted(g[v]):
            if w not in index:
                visit(w)
                low[v] = min(low[v], low[w])
            elif w in on:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp = []
            while True:
                w = stack.pop()
                on.discard(w)
                comp.append(w)
                if w == v:
                    break
            if len(comp) > 1:
                out.append(sorted(comp))
    for v in sorted(g):
        if v not in index:
            visit(v)
    return out


def test_no_import_time_cycle():
    _, top = build_graph()
    assert cycles(top) == []


def test_the_db_layer_imports_no_domain_modules():
    edges, _ = build_graph()
    up = {(m, t) for m, ts in edges.items() if m == "goldintel.db" or m.startswith("goldintel.db.")
          for t in ts if not (t == "goldintel.db" or t.startswith("goldintel.db.")) and t not in DB_ALLOWED}
    new = sorted(up - KNOWN_DB_UPWARD)
    assert not new, f"the DB layer imports domain modules: {new}"
    gone = sorted(KNOWN_DB_UPWARD - up)
    assert not gone, f"these upward edges are gone: remove them from KNOWN_DB_UPWARD: {gone}"


def test_import_cycles_do_not_grow():
    edges, _ = build_graph()
    cs = cycles(edges)
    n, size, largest = len(cs), sum(len(c) for c in cs), max((len(c) for c in cs), default=0)
    detail = "\n".join(f"  {len(c)}: {', '.join(c)}" for c in cs)
    assert n <= MAX_CYCLES and size <= MAX_MODULES_IN_CYCLES and largest <= MAX_LARGEST_CYCLE, \
        f"import cycles grew: {n} cycles, {size} modules, largest {largest}\n{detail}"
    assert (n, size, largest) == (MAX_CYCLES, MAX_MODULES_IN_CYCLES, MAX_LARGEST_CYCLE), \
        f"fewer import cycles now ({n}, {size} modules, largest {largest}): lower the ceilings in this test\n{detail}"


def test_the_graph_sees_lazy_imports():
    """The counting itself: a function-level import is an edge; a TYPE_CHECKING one is not."""
    edges, top = build_graph()
    assert "goldintel.services" in edges["goldintel.alerts"] and "goldintel.services" not in top["goldintel.alerts"]
    assert "goldintel.api.server" not in edges["goldintel.workers.warmer"]          # TYPE_CHECKING only


SQL = re.compile(r"\b(SELECT\b.*\bFROM|INSERT\s+(OR\s+\w+\s+)?INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM)\b", re.I | re.S)


def test_api_server_runs_no_table_sql():
    """Handler SQL lives in Services (GI-057); the HTTP layer keeps only connection PRAGMAs."""
    tree = ast.parse((PKG / "api" / "server.py").read_text(encoding="utf-8"))
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and SQL.search(node.value):
            found.append((node.lineno, node.value[:80]))
        elif isinstance(node, ast.JoinedStr):
            text = "".join(v.value for v in node.values if isinstance(v, ast.Constant) and isinstance(v.value, str))
            if SQL.search(text):
                found.append((node.lineno, text[:80]))
    assert not found, found
