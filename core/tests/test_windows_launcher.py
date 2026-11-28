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


def _fake_tasklist(image, pid):
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)

        class R:
            stdout = f'"{image}","{pid}","Console","1","45,000 K"\n' if cmd[0] == "tasklist" else ""
        return R()
    return run, calls


def test_stop_service_kills_only_our_own_program(tmp_path, monkeypatch):
    """GI-088: a stored pid reused by another program must not be killed."""
    import json
    import sys
    monkeypatch.setattr(win, "SERVICE_FILE", tmp_path / "service.json")
    monkeypatch.setattr(win, "healthy", lambda *a, **k: False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\Program Files\Gold Intel\GoldIntel.exe")
    (tmp_path / "service.json").write_text(json.dumps({"pid": 4321}))
    run, calls = _fake_tasklist("chrome.exe", 4321)
    win.stop_service(run)
    assert not any(c[0] == "taskkill" for c in calls)
    (tmp_path / "service.json").write_text(json.dumps({"pid": 4321}))
    run, calls = _fake_tasklist("GoldIntel.exe", 4321)
    win.stop_service(run)
    assert ["taskkill", "/PID", "4321", "/F"] in calls


def test_addon_update_keeps_the_data_file_and_leaves_no_temp_folders(tmp_path):
    wow = tmp_path / "_forever_"
    wow.mkdir()
    ok = lambda q, yes_no=False: True  # noqa: E731
    assert win.sync_addon(wow, ok) == "installed"
    dst = wow / "Interface" / "AddOns" / "GoldIntel"
    (dst / "GoldIntelData.lua").write_text("GoldIntelData = {prices}")
    toc = dst / "GoldIntel.toc"
    toc.write_text(toc.read_text().replace("## Version:", "## Version: 0.0.1\n## Old:"))
    assert win.sync_addon(wow, ok) == "updated"
    assert (dst / "GoldIntelData.lua").read_text() == "GoldIntelData = {prices}"
    assert sorted(p.name for p in dst.parent.iterdir()) == ["GoldIntel"]
