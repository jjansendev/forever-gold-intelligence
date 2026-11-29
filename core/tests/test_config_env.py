"""config.py lists every GOLDINTEL_* environment variable the app reads (GI-057, P4-07): a new one is
added there with its default and meaning, and none is left there after the code stops reading it."""
from __future__ import annotations

import ast
import re
from pathlib import Path

from goldintel import config

PKG = Path(config.__file__).resolve().parent
NAME = re.compile(r"\bGOLDINTEL_[A-Z0-9_]*[A-Z0-9]\b")


def names_in_code() -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for p in PKG.rglob("*.py"):
        if p.name == "config.py":
            continue
        for node in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                for n in NAME.findall(node.value):
                    found.setdefault(n, set()).add(str(p.relative_to(PKG)))
    return found


def test_every_environment_variable_is_listed_in_config():
    found = names_in_code()
    assert len(found) > 40
    missing = {n: sorted(f) for n, f in found.items() if n not in config.ENV}
    assert not missing, f"GOLDINTEL_* names read but not listed in config.ENV: {missing}"


def test_config_lists_no_variable_the_code_no_longer_reads():
    stale = sorted(set(config.ENV) - set(names_in_code()))
    assert not stale, f"config.ENV lists names nothing reads: {stale}"


def test_worker_switches_are_on_unless_set_to_zero(monkeypatch):
    for name in config.WORKER_SWITCHES:
        assert config.ENV[name][0] == "1"
        monkeypatch.delenv(name, raising=False)
        assert config.worker_enabled(name)
        monkeypatch.setenv(name, "0")
        assert not config.worker_enabled(name)
        monkeypatch.setenv(name, "")
        assert config.worker_enabled(name)        # only "0" turns a worker off (as before)


def test_fees_and_switches_keep_their_old_names():
    from goldintel import services, workers
    assert services.FEES is config.FEES
    assert workers.WORKER_SWITCHES is config.WORKER_SWITCHES and workers.worker_enabled is config.worker_enabled
