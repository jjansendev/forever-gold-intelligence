"""Windows launcher (windows/goldintel_win.py): addon install/update and WoW folder logic.
The Windows-only parts (message boxes, registry, Edge) are exercised by the CI self-test."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("goldintel_win", ROOT / "windows" / "goldintel_win.py")
win = importlib.util.module_from_spec(spec)
spec.loader.exec_module(win)


def test_forever_dir_accepts_root_or_forever_folder(tmp_path):
    (tmp_path / "World of Warcraft" / "_forever_").mkdir(parents=True)
    assert win.forever_dir(tmp_path / "World of Warcraft").name == "_forever_"
    assert win.forever_dir(tmp_path / "World of Warcraft" / "_forever_").name == "_forever_"
    assert win.forever_dir(tmp_path) is None


def test_addon_install_update_and_current(tmp_path):
    wow = tmp_path / "_forever_"
    wow.mkdir()
    asked = []
    ask = lambda q, yes_no=False: asked.append(q) or True  # noqa: E731
    assert win.sync_addon(wow, ask) == "installed"
    dst = wow / "Interface" / "AddOns" / "GoldIntel"
    assert win.addon_version(dst) == win.addon_version(ROOT / "addon" / "GoldIntel")
    assert win.sync_addon(wow, ask) == "current" and len(asked) == 1
    toc = dst / "GoldIntel.toc"
    toc.write_text(toc.read_text().replace("## Version:", "## Version: 0.0.1\n## Old:"))
    (dst / "stale.lua").write_text("-- removed on update")
    assert win.sync_addon(wow, ask) == "updated" and not (dst / "stale.lua").exists()
    assert "Update the Gold Intel addon from 0.0.1" in asked[-1]


def test_addon_declined_leaves_files(tmp_path):
    wow = tmp_path / "_forever_"
    wow.mkdir()
    assert win.sync_addon(wow, lambda q, yes_no=False: False) == "declined"
    assert not (wow / "Interface").exists()


def test_selftest_passes_from_source(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    import os
    saved = dict(os.environ)
    out = tmp_path / "st.json"
    try:
        assert win.selftest(str(out)) == 0
    finally:
        os.environ.clear()
        os.environ.update(saved)
    import json
    assert json.loads(out.read_text())["checks"]["addon"]
