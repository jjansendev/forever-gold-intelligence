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


# ── safe Mac updates (GI-007, GI-078; roadmap P1-02) ─────────────────────
import os
import shutil
import subprocess
import threading
import time

GIT_ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_GLOBAL": os.devnull}


def _git(cwd, *a):
    return subprocess.run(["git", "-C", str(cwd), *a], check=True, capture_output=True, text=True, env=GIT_ENV).stdout.strip()


@pytest.fixture
def fake_checkout(tmp_path, monkeypatch):
    """A git checkout of the real app (core/goldintel, web, addon) with an origin to update from."""
    origin, work, mine = tmp_path / "origin.git", tmp_path / "work", tmp_path / "mine"
    _git(tmp_path, "init", "-q", "--bare", str(origin))
    _git(tmp_path, "clone", "-q", str(origin), str(work))
    ign = shutil.ignore_patterns("__pycache__", "*.pyc")
    shutil.copytree(ROOT / "core" / "goldintel", work / "core" / "goldintel", ignore=ign)
    shutil.copytree(ROOT / "web", work / "web", ignore=ign)
    shutil.copytree(ROOT / "addon" / "GoldIntel", work / "addon" / "GoldIntel", ignore=ign)
    _git(work, "add", "-A"); _git(work, "commit", "-qm", "app"); _git(work, "tag", "v1.0.0")
    _git(work, "push", "-q", "--tags", "origin", "HEAD")
    _git(tmp_path, "clone", "-q", str(origin), str(mine))
    wow = tmp_path / "wow"
    (wow / "Interface" / "AddOns").mkdir(parents=True)
    monkeypatch.setattr(appupdate, "REPO_ROOT", mine)
    monkeypatch.setenv("GOLDINTEL_WOW_DIR", str(wow))
    monkeypatch.delenv("GOLDINTEL_UPDATE_REQUIRE_SIGNED", raising=False)
    appupdate._LOCAL.clear()
    db = tmp_path / "data" / "gi.db"
    db.parent.mkdir()
    from goldintel.db.repository import SQLiteRepository
    r = SQLiteRepository(str(db))
    r.set_setting("mine", {"keep": 1})
    r.commit()
    r.close()
    return {"work": work, "mine": mine, "db": str(db), "wow": wow}


def _release(work, tag, path="core/goldintel/_marker.py", text="X = 1\n", msg=None):
    (work / path).write_text(text)
    _git(work, "add", "-A"); _git(work, "commit", "-qm", msg or f"release {tag}")
    if tag:
        _git(work, "tag", tag)
    _git(work, "push", "-q", "--tags", "origin", "HEAD")


def test_release_channel_offers_tags_only_not_pushed_commits(fake_checkout):
    w = fake_checkout["work"]
    _release(w, None, msg="work in progress")                      # pushed to main, not released
    assert appupdate.git_check("release")["newer"] is False
    assert appupdate.git_check("branch")["newer"] is True         # the branch channel would take it
    _release(w, "v1.1.0", text="X = 2\n")
    c = appupdate.git_check("release")
    assert c["newer"] and c["target"] == "v1.1.0" and c["behind"] == 2 and c["channel"] == "release"


def test_good_update_backs_up_self_tests_and_is_confirmed_by_healthz(fake_checkout):
    from goldintel import backup
    f = fake_checkout
    _release(f["work"], "v1.1.0")
    old = _git(f["mine"], "rev-parse", "HEAD")
    r = appupdate.safe_update(f["db"], "v1.1.0")                   # the real self-test, in a child process
    new = _git(f["mine"], "rev-parse", "HEAD")
    assert new != old and new == _git(f["work"], "rev-parse", "HEAD")
    assert r["backup"]["state"] == "ok" and [b["reason"] for b in backup.list_backups(f["db"])] == ["pre-update"]
    assert r["addon"]["state"] == "ok" and (f["wow"] / "Interface" / "AddOns" / "GoldIntel" / "GoldIntel.toc").is_file()
    assert appupdate._pending_file(f["db"]).exists()
    # after the restart: /healthz answers -> confirmed
    t = appupdate.watch_health(f["db"], 0, probe=lambda: True, sleep=lambda s: None)
    t.join(5)
    assert not appupdate._pending_file(f["db"]).exists()
    assert appupdate.last_result(f["db"])["state"] == "ok"


def test_broken_update_fails_the_self_test_and_rolls_back(fake_checkout):
    f = fake_checkout
    _release(f["work"], "v1.1.0", path="core/goldintel/cli.py", text="def main(:\n")     # a syntax error
    old = _git(f["mine"], "rev-parse", "HEAD")
    with pytest.raises(RuntimeError, match="self-test"):
        appupdate.safe_update(f["db"], "v1.1.0")
    assert _git(f["mine"], "rev-parse", "HEAD") == old                 # the old code is back
    assert not appupdate._pending_file(f["db"]).exists()
    res = appupdate.last_result(f["db"])
    assert res["state"] == "rolled_back" and "self-test" in res["reason"]
    assert appupdate.PROGRESS["state"] == "failed"


def test_update_refuses_a_dirty_tree_and_concurrent_installs(fake_checkout):
    f = fake_checkout
    _release(f["work"], "v1.1.0")
    (f["mine"] / "core" / "goldintel" / "fees.py").write_text("# my edit\n")
    old = _git(f["mine"], "rev-parse", "HEAD")
    with pytest.raises(RuntimeError, match="changed by hand"):
        appupdate.safe_update(f["db"], "v1.1.0", selftest=lambda db: (True, ""))
    assert _git(f["mine"], "rev-parse", "HEAD") == old
    _git(f["mine"], "checkout", "--", ".")
    assert appupdate.INSTALL_LOCK.acquire(blocking=False)
    try:
        with pytest.raises(RuntimeError, match="already being installed"):
            appupdate.safe_update(f["db"], "v1.1.0", selftest=lambda db: (True, ""))
    finally:
        appupdate.INSTALL_LOCK.release()


def test_automatic_update_needs_a_backup(fake_checkout):
    f = fake_checkout
    _release(f["work"], "v1.1.0")
    old = _git(f["mine"], "rev-parse", "HEAD")
    with pytest.raises(RuntimeError, match="no database backup"):
        appupdate.safe_update(f["db"], "v1.1.0", auto=True, selftest=lambda db: (True, ""),
                              make_backup=lambda db, reason: {"state": "skipped", "reason": "low_disk"})
    assert _git(f["mine"], "rev-parse", "HEAD") == old


def test_no_healthz_after_restart_rolls_back(fake_checkout):
    f = fake_checkout
    _release(f["work"], "v1.1.0")
    old = _git(f["mine"], "rev-parse", "HEAD")
    appupdate.safe_update(f["db"], "v1.1.0", selftest=lambda db: (True, ""))
    restarted = []
    busy = iter([True] * 5 + [False] * 100)               # a migration first: the clock doesn't run meanwhile
    t = appupdate.watch_health(f["db"], 0, deadline_s=3, probe=lambda: False, busy=lambda: next(busy),
                               restart=lambda: restarted.append(1), sleep=lambda s: None)
    t.join(10)
    assert _git(f["mine"], "rev-parse", "HEAD") == old and restarted == [1]
    assert appupdate.last_result(f["db"])["state"] == "rolled_back"


def test_repeated_crashes_at_start_roll_back(fake_checkout):
    f = fake_checkout
    _release(f["work"], "v1.1.0")
    old = _git(f["mine"], "rev-parse", "HEAD")
    appupdate.safe_update(f["db"], "v1.1.0", selftest=lambda db: (True, ""))
    restarted = []
    for _ in range(appupdate.MAX_BOOTS):                 # launchd restarts it; each start counts
        assert appupdate.guard_on_start(f["db"], restart=lambda: restarted.append(1))["state"] == "watching"
    assert appupdate.guard_on_start(f["db"], restart=lambda: restarted.append(1))["state"] == "rolled_back"
    assert _git(f["mine"], "rev-parse", "HEAD") == old and restarted == [1]
    assert appupdate.guard_on_start(f["db"]) is None      # nothing pending any more


def test_one_check_at_a_time():
    calls, gate = [], threading.Event()

    def slow():
        calls.append(1)
        gate.wait(5)
        return {"mode": "git", "newer": False}
    saved = []
    c = appupdate.UpdateChecker(saved.append, check_fn=slow)
    assert c.check_soon() is True
    for _ in range(100):
        if c.busy():
            break
        time.sleep(0.01)
    assert c.check_soon() is False                       # no second thread while one runs
    out = []
    t = threading.Thread(target=lambda: out.append(c.run_once()))
    t.start()
    time.sleep(0.05)
    gate.set()
    t.join(5)
    assert calls == [1] and out == [{"mode": "git", "newer": False}] and len(saved) == 1


def _git_app(tmp_path, monkeypatch):
    from goldintel.api.server import App
    from goldintel.db.repository import SQLiteRepository
    monkeypatch.delenv("GOLDINTEL_APP_VERSION", raising=False)
    monkeypatch.setattr(appupdate, "git_mode", lambda: True)
    monkeypatch.setattr(appupdate, "local_version", lambda: {"current": "abc1234", "addon_version": "0.10.10"})
    db = str(tmp_path / "a.db")
    SQLiteRepository(db).close()
    return App(db)


def test_disabled_by_setting_is_reported(tmp_path, monkeypatch):
    from goldintel.api.server import ApiError, App
    app = _git_app(tmp_path, monkeypatch)
    monkeypatch.setenv("GOLDINTEL_GIT_UPDATES", "0")
    monkeypatch.setattr(App, "update_checker", None)
    r = app.dispatch("GET", "/api/app-update", {}, b"")
    assert r["enabled"] is False and r["disabled_reason"] == "setting" and "GOLDINTEL_GIT_UPDATES=0" in r["disabled"]
    assert r["current"] == "abc1234"                    # the version is read locally, no "?"
    with pytest.raises(ApiError, match="turned off"):
        app.dispatch("POST", "/api/app-update/check", {}, b"{}")


def test_automatic_installs_are_off_unless_chosen_again(tmp_path, monkeypatch):
    from goldintel.api.server import App
    app = _git_app(tmp_path, monkeypatch)
    monkeypatch.delenv("GOLDINTEL_GIT_UPDATES", raising=False)
    monkeypatch.setattr(App, "update_checker", None)
    r = app.dispatch("GET", "/api/app-update", {}, b"")
    assert r["enabled"] and r["auto"] is False and r["channel"] == "release" and r["current"] == "abc1234"
    assert r["auto_notice"] is True                      # it was on by default before: Settings says it's now off
    s = app.services()
    s.repo.set_setting("app_update_auto", True)          # an existing install that had it on
    s.repo.commit()
    assert app.dispatch("GET", "/api/app-update", {}, b"")["auto"] is False
    r = app.dispatch("POST", "/api/app-update/auto", {}, b'{"on": true}')
    assert r["auto"] is True and r["auto_notice"] is False
    r = app.dispatch("POST", "/api/app-update/auto", {}, b'{"on": false}')
    assert r["auto"] is False and r["auto_notice"] is False
    assert app.dispatch("POST", "/api/app-update/channel", {}, b'{"channel": "branch"}')["channel"] == "branch"


def test_idle_rule():
    now = 10_000_000.0
    assert appupdate.idle(0, now) and appupdate.idle(now - appupdate.IDLE_S, now)
    assert not appupdate.idle(now - 60, now)


def test_addon_swap_is_atomic(tmp_path, monkeypatch):
    src, dst = tmp_path / "src" / "GoldIntel", tmp_path / "AddOns" / "GoldIntel"
    src.mkdir(parents=True); dst.mkdir(parents=True)
    (src / "Core.lua").write_text("-- new\n")
    (dst / "Core.lua").write_text("-- old\n")
    (dst / "GoldIntelData.lua").write_text("data")
    real = os.replace
    n = {"i": 0}

    def flaky(a, b):
        n["i"] += 1
        if n["i"] == 2:                                   # moving the new folder in fails
            raise OSError("disk full")
        return real(a, b)
    monkeypatch.setattr(appupdate.os, "replace", flaky)
    with pytest.raises(OSError):
        appupdate.swap_addon_dir(src, dst)
    monkeypatch.setattr(appupdate.os, "replace", real)
    assert (dst / "Core.lua").read_text() == "-- old\n" and (dst / "GoldIntelData.lua").read_text() == "data"
    assert not (tmp_path / "AddOns" / "GoldIntel.new").exists()
    appupdate.swap_addon_dir(src, dst)
    assert (dst / "Core.lua").read_text() == "-- new\n" and (dst / "GoldIntelData.lua").read_text() == "data"
    assert sorted(p.name for p in (tmp_path / "AddOns").iterdir()) == ["GoldIntel"]
