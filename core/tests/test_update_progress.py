"""The app-update state the header's wheel shows (update/progress.py): every phase of a check and of an
install, for a click (manual) and the background checker / automatic install (automatic), success,
failure, a stall, the restart (persisted, settled by the new process) and the status fields."""
import json
import threading

import pytest
from test_app_update import _git, _git_app, _release, fake_checkout, launcher  # noqa: F401 - fixture

from goldintel import appupdate
from goldintel.update import progress
from goldintel.update.progress import STATE


@pytest.fixture
def phases(monkeypatch):
    """Every phase the record goes through, in order (with its step)."""
    seen = []
    real = STATE._set

    def rec(phase, **kv):
        real(phase, **kv)
        r = STATE._rec
        if not seen or seen[-1] != (phase, r.get("step")):
            seen.append((phase, r.get("step")))
    monkeypatch.setattr(STATE, "_set", rec)
    return seen


# ── checks ────────────────────────────────────────────────────────────────
def test_manual_check_checking_then_up_to_date():
    STATE.reset()
    during = []

    def check():
        during.append(STATE.snapshot())
        return {"mode": "git", "newer": False, "latest": "v1.0.0"}
    c = appupdate.UpdateChecker(lambda r: None, check_fn=check)
    c.run_once(trigger="manual")
    assert during[0]["phase"] == "checking" and during[0]["trigger"] == "manual" and during[0]["active"] is True
    s = STATE.snapshot()
    assert s["phase"] == "up_to_date" and s["kind"] == "check" and s["trigger"] == "manual" and s["active"] is False
    assert s["started_at"] <= s["updated_at"] <= s["server_now"]


def test_automatic_check_finds_an_update_and_a_failed_check_says_why():
    STATE.reset()
    c = appupdate.UpdateChecker(lambda r: None, check_fn=lambda: {"mode": "git", "newer": True, "latest": "v1.1.0", "behind": 3})
    c.run_once()                                                      # the hourly loop / opening the app
    s = STATE.snapshot()
    assert s["phase"] == "available" and s["trigger"] == "automatic" and s["version"] == "v1.1.0" and s["behind"] == 3

    def offline():
        raise OSError("Could not resolve host: github.com")
    appupdate.UpdateChecker(lambda r: None, check_fn=offline).run_once(trigger="manual")
    s = STATE.snapshot()
    assert s["phase"] == "failed" and s["failed_phase"] == "checking" and "github.com" in s["error"]
    assert s["error"].startswith("couldn't check for updates")


def test_a_check_never_replaces_an_install_or_an_undismissed_failed_install():
    STATE.reset()
    STATE.install_started("manual", "git", "v1.1.0")
    STATE.phase("downloading")
    appupdate.UpdateChecker(lambda r: None, check_fn=lambda: {"newer": False}).run_once()
    assert STATE.snapshot()["phase"] == "downloading"
    STATE.phase("failed", error="network down")
    appupdate.UpdateChecker(lambda r: None, check_fn=lambda: {"newer": False}).run_once()      # automatic: keeps the red
    assert STATE.snapshot()["phase"] == "failed"
    STATE.mark_seen()
    appupdate.UpdateChecker(lambda r: None, check_fn=lambda: {"newer": False}).run_once()
    assert STATE.snapshot()["phase"] == "up_to_date"
    STATE.install_started("manual", "git", "v1.1.0")
    STATE.phase("failed", error="x")
    appupdate.UpdateChecker(lambda r: None, check_fn=lambda: {"newer": False}).run_once(trigger="manual")   # a click: yes
    assert STATE.snapshot()["phase"] == "up_to_date"


def test_a_phase_without_progress_is_reported_stalled():
    STATE.reset()
    STATE.install_started("automatic", "git", "v1.1.0")
    STATE.phase("downloading")
    t = STATE.snapshot()["updated_at"]
    assert STATE.snapshot(now=t + progress.STALL_MS)["phase"] == "downloading"
    s = STATE.snapshot(now=t + progress.STALL_MS + 61_000)
    assert s["phase"] == "stalled" and s["stalled_phase"] == "downloading" and s["stalled_for_s"] >= 600 and s["active"] is False
    STATE.progress(percent=40)                                       # progress again: not stalled
    s = STATE.snapshot()
    assert s["phase"] == "downloading" and s["percent"] == 40
    STATE.phase("done")
    assert STATE.snapshot(now=t + 10 * progress.STALL_MS)["phase"] == "done"     # finished phases never stall


def test_download_progress_bytes_and_percent():
    STATE.reset()
    STATE.install_started("manual", "windows", "0.8.0", phase="downloading")
    STATE.progress(bytes_done=5 << 20, total=20 << 20)
    s = STATE.snapshot()
    assert s["percent"] == 25 and s["bytes"] == 5 << 20 and s["total"] == 20 << 20
    STATE.phase("installing")
    assert "percent" not in STATE.snapshot()                        # a new phase starts without the old numbers


def test_git_progress_lines_are_parsed():
    assert appupdate.parse_git_progress("Receiving objects:  45% (9/20), 1.20 MiB | 3.00 MiB/s") == (45, int(1.2 * 1024 ** 2))
    assert appupdate.parse_git_progress("Receiving objects: 100% (20/20), 512 bytes | 1 KiB/s, done.") == (100, 512)
    assert appupdate.parse_git_progress("Receiving objects:   3% (1/20)") == (3, None)
    assert appupdate.parse_git_progress("Resolving deltas: 50% (1/2)") is None
    import io
    stream = io.BufferedReader(io.BytesIO(b"remote: x\rReceiving objects:  10% (1/10)\rReceiving objects: 100% (10/10), done.\n"))
    assert list(appupdate.read_progress_lines(stream))[1:] == ["Receiving objects:  10% (1/10)", "Receiving objects: 100% (10/10), done."]


# ── installs (a real git checkout) ────────────────────────────────────────
def test_manual_install_goes_through_every_phase_then_restart_then_done(fake_checkout, phases):  # noqa: F811
    f = fake_checkout
    STATE.bind(f["db"])
    _release(f["work"], "v1.1.0")
    r = appupdate.safe_update(f["db"], "v1.1.0", selftest=lambda db: (True, ""))
    names = [p for i, (p, _) in enumerate(phases) if i == 0 or phases[i - 1][0] != p]
    assert names == ["checking", "backing_up", "downloading", "installing", "restarting"], phases
    assert ("installing", "copying the addon into WoW") in phases and ("installing", "testing the new version") in phases
    s = STATE.snapshot()
    assert s["phase"] == "restarting" and s["trigger"] == "manual" and s["kind"] == "install" and s["version"] == "v1.1.0"
    assert s["to"] == r["to"]
    # the restart: a new process reads the record from disk; the update still waits for its health check
    on_disk = json.loads((progress.STATE.file).read_text())
    assert on_disk["phase"] == "restarting"
    STATE.reset()
    assert appupdate.bind_progress(f["db"])["phase"] == "restarting"
    t = appupdate.watch_health(f["db"], 0, probe=lambda: True, sleep=lambda s: None)
    t.join(5)
    s = STATE.snapshot()
    assert s["phase"] == "done" and s["to"] == r["to"] and s["version"] == "v1.1.0" and s["trigger"] == "manual"
    STATE.reset()
    assert appupdate.bind_progress(f["db"])["phase"] == "done"      # and it stays done across another start


def test_automatic_install_is_marked_automatic(fake_checkout):  # noqa: F811
    f = fake_checkout
    _release(f["work"], "v1.1.0")
    appupdate.safe_update(f["db"], "v1.1.0", auto=True, selftest=lambda db: (True, ""))
    assert STATE.snapshot()["trigger"] == "automatic"


def test_failed_self_test_is_failed_with_the_phase_and_a_short_error(fake_checkout, phases):  # noqa: F811
    f = fake_checkout
    _release(f["work"], "v1.1.0")
    with pytest.raises(RuntimeError):
        appupdate.safe_update(f["db"], "v1.1.0", selftest=lambda db: (False, "Traceback ...\n" * 200))
    s = STATE.snapshot()
    assert s["phase"] == "failed" and s["failed_phase"] == "installing" and s["seen"] is False
    assert len(s["error"]) <= 240 and "self-test" in s["error"]
    assert "restarting" not in [p for p, _ in phases]


def test_dirty_tree_fails_while_preparing(fake_checkout):  # noqa: F811
    f = fake_checkout
    _release(f["work"], "v1.1.0")
    (f["mine"] / "core" / "goldintel" / "fees.py").write_text("# my edit\n")
    with pytest.raises(RuntimeError):
        appupdate.safe_update(f["db"], "v1.1.0", selftest=lambda db: (True, ""))
    s = STATE.snapshot()
    assert s["phase"] == "failed" and s["failed_phase"] == "checking" and "changed by hand" in s["error"]


def test_a_second_install_doesnt_touch_the_running_ones_state(fake_checkout):  # noqa: F811
    f = fake_checkout
    STATE.install_started("manual", "git", "v1.1.0")
    STATE.phase("downloading")
    assert appupdate.INSTALL_LOCK.acquire(blocking=False)
    try:
        with pytest.raises(RuntimeError, match="already"):
            appupdate.safe_update(f["db"], "v1.1.0", selftest=lambda db: (True, ""))
    finally:
        appupdate.INSTALL_LOCK.release()
    assert STATE.snapshot()["phase"] == "downloading"


def test_no_healthz_after_restart_is_failed_not_restarting_forever(fake_checkout):  # noqa: F811
    f = fake_checkout
    STATE.bind(f["db"])
    _release(f["work"], "v1.1.0")
    appupdate.safe_update(f["db"], "v1.1.0", selftest=lambda db: (True, ""))
    STATE.reset()
    appupdate.bind_progress(f["db"])
    t = appupdate.watch_health(f["db"], 0, deadline_s=2, probe=lambda: False, busy=lambda: False,
                               restart=lambda: None, sleep=lambda s: None)
    t.join(10)
    s = STATE.snapshot()
    assert s["phase"] == "failed" and s["failed_phase"] == "restarting" and "went back" in s["error"]
    STATE.reset()
    assert appupdate.bind_progress(f["db"])["phase"] == "failed"     # the rolled-back app still says so


def test_crash_loop_rollback_is_failed(fake_checkout):  # noqa: F811
    f = fake_checkout
    STATE.bind(f["db"])
    _release(f["work"], "v1.1.0")
    appupdate.safe_update(f["db"], "v1.1.0", selftest=lambda db: (True, ""))
    for _ in range(appupdate.MAX_BOOTS + 1):
        appupdate.guard_on_start(f["db"], restart=lambda: None)
    assert STATE.snapshot()["phase"] == "failed"


# ── settling after a restart, without the health check ───────────────────
def _bound(tmp_path, rec):
    db = tmp_path / "gi.db"
    db.write_bytes(b"")
    from goldintel.backup import backup_dir
    d = backup_dir(str(db))
    d.mkdir(parents=True, exist_ok=True)
    (d / progress.FILE_NAME).write_text(json.dumps(rec))
    return str(db)


def test_restart_settles_to_done_or_failed(tmp_path):
    db = _bound(tmp_path, {"phase": "restarting", "kind": "install", "trigger": "manual", "mode": "git",
                           "started_at": 1000, "updated_at": 2000, "version": "v1.1.0"})
    assert STATE.bind(db, pending=lambda: False, last_result=lambda: {"state": "ok", "at": 3000})["phase"] == "done"
    STATE.reset()
    db = _bound(tmp_path, {"phase": "restarting", "kind": "install", "mode": "git", "started_at": 1000, "updated_at": 2000})
    s = STATE.bind(db, pending=lambda: False, last_result=lambda: {"state": "rolled_back", "at": 3000, "reason": "boom"})
    assert s["phase"] == "failed" and "boom" in s["error"]


def test_an_install_cut_off_half_way_is_failed_after_the_start(tmp_path):
    db = _bound(tmp_path, {"phase": "downloading", "kind": "install", "mode": "git", "started_at": 1, "updated_at": 2})
    s = STATE.bind(db)
    assert s["phase"] == "failed" and "interrupted" in s["error"] and s["failed_phase"] == "downloading"
    STATE.reset()
    db = _bound(tmp_path, {"phase": "checking", "kind": "check", "started_at": 1, "updated_at": 2})
    assert STATE.bind(db)["phase"] == "idle"                          # a check cut off: nothing to say


def test_windows_install_done_when_the_new_version_runs(tmp_path):
    rec = {"phase": "installing", "kind": "install", "mode": "windows", "version": "0.8.0", "external": True,
           "started_at": 1, "updated_at": 2}
    db = _bound(tmp_path, rec)
    s = STATE.bind(db, current_version=lambda: "0.8.0", is_newer=appupdate.is_newer)
    assert s["phase"] == "done" and s["to"] == "0.8.0"
    STATE.reset()
    db = _bound(tmp_path, rec)
    s = STATE.bind(db, current_version=lambda: "0.7.0", is_newer=appupdate.is_newer)
    assert s["phase"] == "failed" and "0.7.0" in s["error"]


def test_windows_launcher_reports_download_and_install(monkeypatch, tmp_path):
    import hashlib
    m = launcher(monkeypatch, tmp_path)
    db = _bound(tmp_path, {"phase": "idle"})
    STATE.bind(db)
    STATE.install_started("manual", "windows", "0.8.0", phase="downloading", external=True)
    monkeypatch.setenv(progress.ENV_FILE, str(STATE.file))
    m.report_state(phase="downloading", bytes=10, total=40, percent=25)
    s = STATE.snapshot()                                              # read back from the launcher's writes
    assert s["phase"] == "downloading" and s["percent"] == 25 and s["trigger"] == "manual"
    blob = b"MZ"
    info = {"newer": True, "latest": "0.8.0", "installer_url": "u", "sha256_url": "h", "installer_name": "GoldIntel-Setup-0.8.0.exe"}
    files = {"u": blob, "h": hashlib.sha256(blob).hexdigest().encode()}
    assert m.run_update(info, fetch=files.__getitem__, launch=lambda cmd: None)
    s = STATE.snapshot()
    assert s["phase"] == "installing" and "installer" in s["step"]
    files["h"] = b"0" * 64
    monkeypatch.setattr(m, "message", lambda *a, **k: True)
    assert not m.run_update(info, fetch=files.__getitem__, launch=lambda cmd: None)
    s = STATE.snapshot()
    assert s["phase"] == "failed" and "checksum" in s["error"] and s["failed_phase"] == "downloading"


def test_launcher_download_reports_bytes(monkeypatch, tmp_path):
    m = launcher(monkeypatch, tmp_path)

    class Resp:
        headers = {"Content-Length": str(3 << 20)}

        def __init__(self):
            self.left = 3 << 20

        def read(self, n):
            n = min(n, self.left)
            self.left -= n
            return b"x" * n

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    monkeypatch.setattr(m.urllib.request, "urlopen", lambda *a, **k: Resp())
    seen = []
    assert len(m.fetch_with_progress("https://x", lambda d, t: seen.append((d, t)))) == 3 << 20
    assert seen[-1] == (3 << 20, 3 << 20) and len(seen) >= 3


# ── the status fields ─────────────────────────────────────────────────────
def test_status_routes_carry_the_state(tmp_path, monkeypatch):
    from goldintel.api.server import App
    app = _git_app(tmp_path, monkeypatch)
    monkeypatch.delenv("GOLDINTEL_GIT_UPDATES", raising=False)
    calls = []

    class Checker:
        def run_once(self, trigger="automatic"):
            calls.append(trigger)
            STATE.check_started(trigger)
            STATE.check_finished({"newer": False, "latest": "v1.0.0"}, trigger)
            return {}

        def busy(self):
            return False

        def check_soon(self):
            return False
    monkeypatch.setattr(App, "update_checker", Checker())
    v = app.dispatch("GET", "/api/version", {}, b"")
    assert v["app_update_state"]["phase"] == "idle" and v["app_update_state"]["active"] is False
    r = app.dispatch("POST", "/api/app-update/check", {}, b"{}")
    assert calls == ["manual"] and r["state"]["phase"] == "up_to_date" and r["state"]["trigger"] == "manual"
    STATE.install_started("manual", "git", "v1.1.0")
    STATE.phase("downloading")
    STATE.progress(percent=45)
    v = app.dispatch("GET", "/api/version", {}, b"")["app_update_state"]
    assert v["phase"] == "downloading" and v["percent"] == 45 and v["active"] is True and "server_now" in v
    STATE.phase("failed", error="network down")
    app.dispatch("POST", "/api/app-update/seen", {}, b'{"state": true}')
    assert app.dispatch("GET", "/api/version", {}, b"")["app_update_state"]["seen"] is True


def test_state_is_thread_safe_under_concurrent_progress():
    STATE.reset()
    STATE.install_started("manual", "git", "v1")
    STATE.phase("downloading")
    ts = [threading.Thread(target=lambda: [STATE.progress(percent=i % 100) for i in range(500)]) for _ in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert STATE.snapshot()["phase"] == "downloading"
