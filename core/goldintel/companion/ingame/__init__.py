"""In-game sections of GoldIntelData.lua: one module per in-game tab, written under GoldIntelData.ext.

The contract (data shapes, budgets, trust fields, actions, tests) is docs/INGAME_TABS.md. In short,
a module companion/ingame/<file>.py (files starting with "_" are skipped) defines

    NAME = "intel"        key under GoldIntelData.ext (default: the file name): [a-z][a-z0-9_]{0,23}
    VERSION = 1           schema version of this section; the tab's Lua file lists the versions it reads
    BUDGET = 48 * 1024    optional: rendered bytes before a warning (DEFAULT_BUDGET); refused at HARD_FACTOR x
    def build(ctx) -> dict | None      the section's payload (None: no section this time)

and the app writes `GoldIntelData.ext[NAME] = {v = VERSION, t = <built, unix s>, ...payload}`. A module
never writes anywhere else: it gets a read-only view of the file built so far (`ctx.data`), so the
core keys (`items`, `markets`, ...) can't be overwritten (GI-098). One failing module costs only its
own section, which then carries `err` so the tab can say so; a duplicate NAME, a bad NAME or the old
market_section/global_section hooks are refused with an error.

Discovery is pkgutil over this package plus KNOWN (PyInstaller fallback: a frozen build may not list
the package's modules; KNOWN names that don't exist are skipped quietly).
"""
from __future__ import annotations

import importlib
import importlib.util
import logging
import pkgutil
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from types import ModuleType

log = logging.getLogger("goldintel.ingame")

# The four planned tabs (P5-02..05); a module with another name is still found by pkgutil when not frozen.
KNOWN = ("auctions", "crafting", "deals", "demand", "intel")
DEFAULT_BUDGET = 48 * 1024          # rendered Lua bytes per section before a warning (the game parses the file at /reload)
HARD_FACTOR = 2                     # over BUDGET x this: the section is refused (err = "too large")
TOTAL_BUDGET = 256 * 1024           # all sections together: warning only
FRAMEWORK_KEYS = frozenset({"v", "t", "err", "warn", "bytes"})     # written by the framework, never by a module
_NAME = re.compile(r"^[a-z][a-z0-9_]{0,23}$")


class ExtensionError(Exception):
    """A section module broke the contract (strict mode raises this; the app logs it and goes on)."""


class ReadOnly(Mapping):
    """A read-only view of a nested dict/list structure (lazy: nothing is copied)."""
    __slots__ = ("_d",)

    def __init__(self, d) -> None:
        self._d = d

    def __getitem__(self, k):
        return _ro(self._d[k])

    def __iter__(self):
        return iter(self._d)

    def __len__(self) -> int:
        return len(self._d)


class ReadOnlyList(Sequence):
    __slots__ = ("_l",)

    def __init__(self, lst) -> None:
        self._l = lst

    def __getitem__(self, i):
        if isinstance(i, slice):
            return [_ro(x) for x in self._l[i]]
        return _ro(self._l[i])

    def __len__(self) -> int:
        return len(self._l)


def _ro(v):
    if isinstance(v, dict):
        return ReadOnly(v)
    if isinstance(v, list):
        return ReadOnlyList(v)
    return v


@dataclass
class Context:
    """What a section's build(ctx) gets."""
    svc: object                      # services.Services: call the same methods the dashboard routes use
    now: int                         # build time, ms
    houses: dict                     # kind ("horde" | "alliance" | "neutral") -> market_id, houses in the file
    data: Mapping                    # the file built so far, read-only
    name: str = ""

    @staticmethod
    def trust(row: dict) -> dict:
        """The compact trust fields (cf, fl, ag[, vd]) of a row carrying conf/age/basis/flags, as on the
        core lists (companion/trustexport.row_fields); the addon's trust badge reads them."""
        from ..trustexport import row_fields
        return row_fields(row)

    @staticmethod
    def cap(rows: list, limit: int) -> dict:
        """{"rows": the first `limit`, "total": how many there were} (the tab shows "N of total")."""
        rows = list(rows or [])
        out: dict = {"rows": rows[:limit]}
        if len(rows) > limit:
            out["total"] = len(rows)
        return out


@dataclass
class Report:
    sections: dict = field(default_factory=dict)      # name -> {"bytes", "ok", "warn"|"err"}
    errors: list = field(default_factory=list)        # contract violations (duplicate/bad name, legacy hooks)


def discover() -> list[tuple[str, ModuleType]]:
    """(module file name, module) for every section module, sorted by name."""
    names = {i.name for i in pkgutil.iter_modules(__path__)}
    for k in KNOWN:
        if k not in names and importlib.util.find_spec(f"{__name__}.{k}") is not None:
            names.add(k)
    out = []
    for n in sorted(names):
        if n.startswith("_"):
            continue
        out.append((n, importlib.import_module(f"{__name__}.{n}")))
    return out


def _fail(report: Report, strict: bool, msg: str) -> None:
    report.errors.append(msg)
    log.error("in-game section: %s", msg)
    if strict:
        raise ExtensionError(msg)


def _size(v) -> int:
    from ..datafile import to_lua
    return len(to_lua(v, 1).encode("utf-8"))


def build_sections(svc, now: int, houses: dict, data: dict, modules=None, *, strict: bool = False,
                   ext_version: int = 1) -> tuple[dict, Report]:
    """GoldIntelData.ext: {v = ext_version, [name] = section, ...} and a report. modules: a list of
    (file name, module) to use instead of discover() (the test harness)."""
    ext: dict = {"v": ext_version}
    report = Report()
    try:
        mods = discover() if modules is None else list(modules)
    except Exception as e:  # noqa: BLE001 - a broken module must not cost the whole file
        _fail(report, strict, f"discovery failed: {e!r}")
        return ext, report
    view = ReadOnly(data)
    total = 0
    for fname, mod in mods:
        name = getattr(mod, "NAME", fname)
        if not isinstance(name, str) or not _NAME.match(name):
            _fail(report, strict, f"{fname}: NAME {name!r} must match {_NAME.pattern}")
            continue
        if name in ext:
            _fail(report, strict, f"{fname}: duplicate section name {name!r} (already written by another module)")
            continue
        build = getattr(mod, "build", None)
        if not callable(build):
            legacy = [h for h in ("market_section", "global_section") if hasattr(mod, h)]
            _fail(report, strict, f"{fname}: no build(ctx)" + (f"; {', '.join(legacy)} no longer supported "
                                                               "(they could overwrite core keys)" if legacy else ""))
            continue
        version = getattr(mod, "VERSION", None)
        if not isinstance(version, int) or isinstance(version, bool) or version < 1:
            _fail(report, strict, f"{fname}: VERSION must be a positive int, not {version!r}")
            continue
        budget = int(getattr(mod, "BUDGET", DEFAULT_BUDGET))
        head = {"v": version, "t": now // 1000}
        try:
            payload = build(Context(svc=svc, now=now, houses=dict(houses), data=view, name=name))
            if payload is None:
                continue
            if not isinstance(payload, dict):
                raise ExtensionError(f"build() returned {type(payload).__name__}, not a dict")
            clash = FRAMEWORK_KEYS & set(payload)
            if clash:
                raise ExtensionError(f"payload uses framework keys {sorted(clash)}")
            sec = {**head, **payload}
            size = _size(sec)
        except Exception as e:  # noqa: BLE001 - one failing section costs only itself
            if strict:
                raise
            log.warning("in-game section %s failed: %r", name, e, exc_info=True)
            ext[name] = {**head, "err": "build failed"}
            report.sections[name] = {"ok": False, "err": repr(e), "bytes": 0}
            continue
        if size > budget * HARD_FACTOR:
            msg = f"{name}: {size} bytes is over {HARD_FACTOR}x its budget of {budget}: refused"
            log.error("in-game section %s", msg)
            if strict:
                raise ExtensionError(msg)
            ext[name] = {**head, "err": "too large"}
            report.sections[name] = {"ok": False, "err": msg, "bytes": size}
            continue
        if size > budget:
            log.warning("in-game section %s: %d bytes is over its budget of %d", name, size, budget)
            sec["warn"] = "over budget"
            report.sections[name] = {"ok": True, "warn": f"{size} > {budget}", "bytes": size}
        else:
            report.sections[name] = {"ok": True, "bytes": size}
        ext[name] = sec
        total += size
    if total > TOTAL_BUDGET:
        log.warning("in-game sections: %d bytes in all, over the total budget of %d", total, TOTAL_BUDGET)
    return ext, report
