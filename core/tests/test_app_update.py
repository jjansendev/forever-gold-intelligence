"""Windows app updates: release check, checksum-verified download, start-up offer, API."""
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

from goldintel import appupdate
from goldintel.sources.http import HttpClient, Response

ROOT = Path(__file__).resolve().parents[2]


def launcher(monkeypatch, tmp_path, version="0.7.0"):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    spec = importlib.util.spec_from_file_location("gw", ROOT / "windows" / "goldintel_win.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    m.VERSION = version
    return m


def release(tag="app-v0.8.0", with_exe=True):
    assets = []
    if with_exe:
        v = tag.removeprefix("app-v")
        assets = [{"name": f"GoldIntel-Setup-{v}.exe", "browser_download_url": f"https://dl/GoldIntel-Setup-{v}.exe"},
                  {"name": f"GoldIntel-Setup-{v}.exe.sha256", "browser_download_url": f"https://dl/GoldIntel-Setup-{v}.exe.sha256"}]
    return {"tag_name": tag, "assets": assets, "body": "notes", "html_url": "https://page", "published_at": "x"}


def http_for(doc):
    return HttpClient(lambda *a: Response(200, json.dumps(doc).encode()), sleep=lambda s: None)


def test_version_compare():
    assert appupdate.is_newer("0.8.0", "0.7.0") and appupdate.is_newer("0.10.0", "0.9.5")
    assert not appupdate.is_newer("0.7.0", "0.7.0") and not appupdate.is_newer("0.6.9", "0.7.0")
    assert appupdate.is_newer("0.7.0", "0.6.0.12")          # a release beats an older test build
    assert not appupdate.is_newer(None, "0.7.0")


def test_check_reads_latest_release():
    r = appupdate.check("0.7.0", http=http_for(release()))
    assert r["newer"] and r["latest"] == "0.8.0" and r["installer_url"].endswith(".exe")
    assert r["sha256_url"].endswith(".exe.sha256")
    assert not appupdate.check("0.8.0", http=http_for(release()))["newer"]
    assert not appupdate.check("0.7.0", http=http_for(release(with_exe=False)))["newer"]   # nothing to install


def test_download_is_verified(monkeypatch, tmp_path):
    m = launcher(monkeypatch, tmp_path)
    blob = b"MZ installer bytes"
    good = hashlib.sha256(blob).hexdigest()
    info = appupdate.check("0.7.0", http=http_for(release()))
    files = {info["installer_url"]: blob, info["sha256_url"]: f"{good}  GoldIntel-Setup-0.8.0.exe".encode()}
    out = m.download_verified(info, tmp_path / "u", fetch=files.__getitem__)
    assert out.read_bytes() == blob and out.name == "GoldIntel-Setup-0.8.0.exe"
    files[info["sha256_url"]] = b"0" * 64
    with pytest.raises(RuntimeError, match="checksum mismatch"):
        m.download_verified(info, tmp_path / "u2", fetch=files.__getitem__)


def test_run_update_launches_silent_installer(monkeypatch, tmp_path):
    m = launcher(monkeypatch, tmp_path)
    blob = b"MZ"
    info = appupdate.check("0.7.0", http=http_for(release()))
    files = {info["installer_url"]: blob, info["sha256_url"]: hashlib.sha256(blob).hexdigest().encode()}
    launched = []
    assert m.run_update(info, fetch=files.__getitem__, launch=launched.append)
    assert launched[0][0].endswith("GoldIntel-Setup-0.8.0.exe") and "/VERYSILENT" in launched[0]


def test_startup_offer_throttles_and_remembers_no(monkeypatch, tmp_path):
    m = launcher(monkeypatch, tmp_path)
    info = appupdate.check("0.7.0", http=http_for(release()))
    asks = []
    t = [1_000_000.0]
    say_no = lambda q, yes_no=False: asks.append(q) and False  # noqa: E731
    assert m.maybe_offer_update(ask=say_no, checker=lambda v: info, now=lambda: t[0]) == "declined"
    assert "0.8.0 is available" in asks[0]
    assert m.maybe_offer_update(ask=say_no, checker=lambda v: info, now=lambda: t[0] + 60) == "recent"
    t[0] += 7 * 3600                                                    # next check: still declined (3 days)
    assert m.maybe_offer_update(ask=say_no, checker=lambda v: info, now=lambda: t[0]) == "declined" and len(asks) == 1
    t[0] += 4 * 86400                                                   # after 3 days it asks again
    assert m.maybe_offer_update(ask=say_no, checker=lambda v: info, now=lambda: t[0]) == "declined" and len(asks) == 2
    m.VERSION = "dev"
    assert m.maybe_offer_update(checker=lambda v: info) == "off"        # running from source: never


def test_api_reports_disabled_on_mac(tmp_path, monkeypatch):
    from goldintel.api.server import App
    from goldintel.db.repository import SQLiteRepository
    monkeypatch.delenv("GOLDINTEL_APP_VERSION", raising=False)
    import goldintel.appupdate as au
    monkeypatch.setattr(au, "git_mode", lambda: False)          # not a git checkout either
    db = str(tmp_path / "a.db")
    SQLiteRepository(db).close()
    app = App(db)
    r = app.dispatch("GET", "/api/app-update", {}, b"")
    assert r["enabled"] is False and r["current"] is None
    monkeypatch.setenv("GOLDINTEL_APP_VERSION", "0.7.0")
    s = app.services()
    s.repo.set_setting("app_update", {"current": "0.7.0", "latest": "0.8.0", "newer": True})
    assert app.dispatch("GET", "/api/app-update", {}, b"")["newer"] is True


def test_opening_the_app_rechecks_a_stale_result(tmp_path, monkeypatch):
    """The Windows service keeps running when the window closes, so reopening Gold Intel must not
    just show the last scheduled check (a release published since then would go unnoticed)."""
    from goldintel.api.server import App
    from goldintel.db.repository import SQLiteRepository, now_ms
    db = str(tmp_path / "a.db")
    SQLiteRepository(db).close()
    monkeypatch.setenv("GOLDINTEL_APP_VERSION", "0.7.0")
    app = App(db)
    calls = []

    class Checker:
        def check_soon(self):
            calls.append(1)
    monkeypatch.setattr(App, "update_checker", Checker())
    s = app.services()
    s.repo.set_setting("app_update", {"latest": "0.7.0", "newer": False, "checked_at": now_ms() - 2 * 3600_000})
    s.repo.commit()
    app.dispatch("GET", "/api/app-update", {}, b"")
    assert calls == [1]
    s.repo.set_setting("app_update", {"latest": "0.8.0", "newer": True, "checked_at": now_ms()})
    s.repo.commit()
    assert app.dispatch("GET", "/api/app-update", {}, b"")["newer"] is True and calls == [1]


def test_mac_git_update_pulls_installs_the_addon_and_says_what_wow_needs(tmp_path, monkeypatch):
    import subprocess
    import goldintel.appupdate as au

    def git(cwd, *a):
        subprocess.run(["git", "-C", str(cwd), *a], check=True, capture_output=True,
                       env={**__import__("os").environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})
    origin, work, mine = tmp_path / "origin.git", tmp_path / "work", tmp_path / "mine"
    git(tmp_path, "init", "-q", "--bare", str(origin))
    git(tmp_path, "clone", "-q", str(origin), str(work))
    addon = work / "addon" / "GoldIntel"
    addon.mkdir(parents=True)
    (addon / "GoldIntel.toc").write_text("## Version: 1.0.0\nCore.lua\n")
    (addon / "Core.lua").write_text("-- v1\n")
    git(work, "add", "-A"); git(work, "commit", "-qm", "first"); git(work, "push", "-q", "origin", "HEAD")
    git(tmp_path, "clone", "-q", str(origin), str(mine))
    wow = tmp_path / "wow"
    (wow / "Interface" / "AddOns").mkdir(parents=True)
    monkeypatch.setattr(au, "REPO_ROOT", mine)
    monkeypatch.setenv("GOLDINTEL_WOW_DIR", str(wow))
    assert au.git_check()["newer"] is False
    assert au.install_addon()["restart_wow"] is True                         # first install: start WoW
    (wow / "Interface" / "AddOns" / "GoldIntel" / "GoldIntelData.lua").write_text("GoldIntelData = {}")
    # a code-only change: /reload is enough
    (addon / "Core.lua").write_text("-- v2\n")
    (addon / "GoldIntel.toc").write_text("## Version: 1.0.1\nCore.lua\n")
    git(work, "commit", "-qam", "Better things"); git(work, "push", "-q", "origin", "HEAD")
    c = au.git_check()
    assert c["newer"] and c["behind"] == 1 and "Better things" in c["notes"] and c["addon_version"] == "1.0.0"
    r = au.git_install()
    assert r["addon"]["state"] == "ok" and r["addon"]["version"] == "1.0.1" and r["addon"]["restart_wow"] is False
    dst = wow / "Interface" / "AddOns" / "GoldIntel"
    assert (dst / "Core.lua").read_text() == "-- v2\n" and (dst / "GoldIntelData.lua").read_text() == "GoldIntelData = {}"
    # a new file: restart WoW
    (addon / "Shell.lua").write_text("-- new\n")
    (addon / "GoldIntel.toc").write_text("## Version: 1.1.0\nCore.lua\nShell.lua\n")
    git(work, "add", "-A"); git(work, "commit", "-qm", "New window"); git(work, "push", "-q", "origin", "HEAD")
    assert au.git_install()["addon"]["restart_wow"] is True
    # hand-edited files: the pull refuses rather than overwriting them
    (addon / "Core.lua").write_text("-- v3\n")
    git(work, "commit", "-qam", "v3"); git(work, "push", "-q", "origin", "HEAD")
    (mine / "addon" / "GoldIntel" / "Core.lua").write_text("-- my edit\n")
    try:
        au.git_install()
        raise AssertionError("should refuse")
    except RuntimeError:
        pass
