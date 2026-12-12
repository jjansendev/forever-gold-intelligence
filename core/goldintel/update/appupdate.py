"""Windows app updates: new installers are published as releases of the public data repo
(tag app-vX.Y.Z, asset GoldIntel-Setup-X.Y.Z.exe plus its .sha256) by the tagged Windows build.

The check is one unauthenticated GitHub API call (limit 60/hour per IP; we use at most a few a day).
Installing is done by the Windows launcher (GoldIntel.exe --update): download, verify the sha256,
run the installer silently; it stops the service, replaces the program and reopens Gold Intel.
On a Mac (git checkout) none of this applies: GOLDINTEL_APP_VERSION is only set by the Windows build.
"""
from __future__ import annotations

import logging
import os
import re
import threading
import time

from .. import atomicfile
from ..sources.hub import DEFAULT_REPO
from ..sources.http import HttpClient

log = logging.getLogger("goldintel.appupdate")
API = "https://api.github.com/repos/{repo}/releases/latest"
CHECK_EVERY_S = 3600              # hourly; GitHub allows 60 unauthenticated calls/hour per IP
STALE_AFTER_MS = 15 * 60_000       # opening the app re-checks when the last check is older than this


def parse_version(v: str | None) -> tuple[int, ...]:
    nums = re.findall(r"\d+", (v or "").split("+")[0])
    return tuple(int(n) for n in nums[:4]) if nums else ()


def is_newer(latest: str | None, current: str | None) -> bool:
    a, b = parse_version(latest), parse_version(current)
    return bool(a) and (not b or a > b)


def current_version() -> str | None:
    return os.environ.get("GOLDINTEL_APP_VERSION") or None


def check(current: str | None, repo: str = DEFAULT_REPO, http: HttpClient | None = None) -> dict:
    http = http or HttpClient(timeout=15, retries=1)
    rel = http.get_json(API.format(repo=repo), headers={"Accept": "application/vnd.github+json",
                                                         "X-GitHub-Api-Version": "2022-11-28"})
    tag = str(rel.get("tag_name") or "")
    latest = tag.removeprefix("app-").lstrip("v")
    assets = {a.get("name"): a.get("browser_download_url") for a in rel.get("assets") or []}
    exe = next((n for n in assets if n and n.lower().endswith(".exe") and n.startswith("GoldIntel-Setup")), None)
    return {"current": current, "latest": latest or None, "newer": bool(exe) and is_newer(latest, current),
            "installer_url": assets.get(exe), "installer_name": exe, "sha256_url": assets.get(f"{exe}.sha256") if exe else None,
            "notes": (rel.get("body") or "")[:2000], "published_at": rel.get("published_at"), "page": rel.get("html_url")}


class UpdateChecker:
    """Background check in the Windows service so a dashboard left open still learns about updates.
    One check at a time (GI-078): a second request waits for the running one and shares its result."""

    def __init__(self, repo_settings, every_s: float = CHECK_EVERY_S, check_fn=None, channel_fn=None) -> None:
        self.save, self.every_s = repo_settings, every_s
        self.check_fn, self.channel_fn = check_fn, channel_fn
        self._wake = threading.Event()
        self._busy = threading.Lock()
        self.last: dict | None = None

    def _check(self) -> dict:
        if self.check_fn is not None:
            return self.check_fn()
        return check(current_version()) if current_version() else git_check(channel=self.channel())

    def channel(self) -> str:
        return self.channel_fn() if self.channel_fn else "release"

    def run_once(self, trigger: str = "automatic") -> dict:
        """One check. `trigger`: "manual" (Check now) or "automatic" (hourly, opening the app); the
        header's wheel shows it either way (update/progress.py)."""
        from .progress import STATE
        if not self._busy.acquire(blocking=False):
            with self._busy:                          # a check is running: wait for it, share its answer
                pass
            return self.last or {}
        try:
            shown = STATE.check_started(trigger, "windows" if current_version() else "git")
            try:
                r = self._check()
            except Exception as e:  # noqa: BLE001 - offline, rate limited, no releases yet
                r = {"current": current_version(), "newer": False, "error": str(e)[:200],
                     **({} if current_version() else {"mode": "git"})}
            self.last = r
            if shown:
                STATE.check_finished(r, trigger)
            self.save(r)
            return r
        finally:
            self._busy.release()

    def busy(self) -> bool:
        return self._busy.locked()

    def trigger(self) -> None:
        self._wake.set()

    def check_soon(self) -> bool:
        """Re-check in the background now (the service keeps running when the window is closed, so
        reopening Gold Intel would otherwise show the last scheduled check). No-op while one runs."""
        if self._busy.locked():
            return False
        threading.Thread(target=self.run_once, name="goldintel-appupdate-now", daemon=True).start()
        return True

    def start(self) -> threading.Thread:
        import time as _time

        def loop() -> None:
            self._wake.wait(60)
            while True:
                self._wake.clear()
                self.run_once()
                # in wall-clock slices: a Mac that slept checks again soon after waking (2026-12-01)
                due = _time.time() + self.every_s
                while _time.time() < due:
                    if self._wake.wait(min(30.0, max(0.0, due - _time.time()))):
                        break
        t = threading.Thread(target=loop, name="goldintel-appupdate", daemon=True)
        t.start()
        return t


# ── Mac (and any git checkout): safe updates from GitHub (GI-007) ─────────
# The app checks the repo hourly (git fetch) and shows "update available". Installing:
#   1. only when you click Update now, or (if you turned it on) by itself while the app is idle
#   2. only a release tag vX.Y.Z (default) or, if you chose it, the tracked branch: never a commit
#      that is merely pushed somewhere else; with GOLDINTEL_UPDATE_REQUIRE_SIGNED=1 the tag (or commit)
#      must pass `git verify-tag` / `git verify-commit`
#   3. backup of the database, then a fast-forward to the target (never over files you changed)
#   4. self-test of the new code in a child process (imports, the database read-only, a server on
#      a spare port answering /healthz); on failure `git reset --keep` back, nothing restarts
#   5. the addon copied into WoW atomically (keeping GoldIntelData.lua), then a restart in place
#   6. the new process must answer /healthz within 60 s (longer while a backup or migration runs)
#      and must not crash repeatedly at start; otherwise it rolls back to the old commit and restarts
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
ADDON = "GoldIntel"
CHANNELS = ("release", "branch")
HEALTH_DEADLINE_S = 60
HEALTH_DEADLINE_MAX_S = 30 * 60          # a long migration may extend the deadline, never past this
MAX_BOOTS = 3                            # starts of the new code without a healthy server: then roll back
IDLE_S = 15 * 60                         # automatic installs only when the dashboard hasn't been used for this long
INSTALL_LOCK = threading.Lock()
PROGRESS: dict = {}                      # the running install, for Settings ({"state", "step", "at", "error"})


def git_mode() -> bool:
    return not getattr(sys, "frozen", False) and (REPO_ROOT / ".git").exists() and shutil.which("git") is not None


def git_disabled() -> bool:
    """GOLDINTEL_GIT_UPDATES=0: no checks and no installs on this computer (reported as such)."""
    return os.environ.get("GOLDINTEL_GIT_UPDATES", "1") == "0"


def require_signed() -> bool:
    return os.environ.get("GOLDINTEL_UPDATE_REQUIRE_SIGNED") == "1"


def _git(*args: str, timeout: int = 60) -> str:
    r = subprocess.run(["git", "-C", str(REPO_ROOT), *args], capture_output=True, text=True, timeout=timeout,
                       env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout or "git failed").strip().splitlines()[-1][:200]
                           if (r.stderr or r.stdout).strip() else "git failed")
    return r.stdout.strip()


def _git_fetch(*args: str, on_progress=None, timeout: int = 120) -> None:
    """`git fetch --progress ...`, reporting "Receiving objects: 45% (…), 1.20 MiB" as it comes
    (on_progress(percent, bytes)). Raises RuntimeError like _git."""
    if on_progress is None:
        _git("fetch", "--quiet", *args, timeout=timeout)
        return
    p = subprocess.Popen(["git", "-C", str(REPO_ROOT), "fetch", "--progress", *args], stdout=subprocess.DEVNULL,
                         stderr=subprocess.PIPE, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    timer = threading.Timer(timeout, p.kill)
    timer.start()
    lines: list[str] = []
    try:
        for line in read_progress_lines(p.stderr):
            lines.append(line)
            got = parse_git_progress(line)
            if got:
                on_progress(*got)
        rc = p.wait()
    finally:
        timer.cancel()
    if rc != 0:
        tail = [ln for ln in lines if ln.strip() and not parse_git_progress(ln)]
        raise RuntimeError((tail[-1] if tail else f"git fetch failed ({'timed out' if rc < 0 else rc})")[:200])


def read_progress_lines(stream):
    """git rewrites its progress line with carriage returns: split on those and on newlines."""
    buf = b""
    while True:
        chunk = stream.read1(4096) if hasattr(stream, "read1") else stream.read(4096)
        if not chunk:
            break
        buf += chunk
        *done, buf = re.split(rb"[\r\n]", buf)
        for d in done:
            if d.strip():
                yield d.decode("utf-8", "replace")
    if buf.strip():
        yield buf.decode("utf-8", "replace")


_UNITS = {"bytes": 1, "byte": 1, "KiB": 1024, "MiB": 1024 ** 2, "GiB": 1024 ** 3}


def parse_git_progress(line: str) -> tuple[int, int | None] | None:
    """(percent, bytes so far or None) from git's "Receiving objects:  45% (9/20), 1.20 MiB | 3 MiB/s"."""
    m = re.search(r"Receiving objects:\s+(\d{1,3})%(?:[^,]*,\s*([\d.]+)\s*(bytes?|KiB|MiB|GiB))?", line)
    if not m:
        return None
    b = int(float(m.group(2)) * _UNITS[m.group(3)]) if m.group(2) else None
    return int(m.group(1)), b


def _git_ok(*args: str, timeout: int = 60) -> bool:
    r = subprocess.run(["git", "-C", str(REPO_ROOT), *args], capture_output=True, text=True, timeout=timeout,
                       env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    return r.returncode == 0


def toc_version(root: Path) -> str | None:
    """The addon version in `root`'s TOC: the project's one version source (goldintel/version.py)."""
    from ..version import read_toc_version
    return read_toc_version(root)


def toc_files(path: Path) -> list[str]:
    try:
        return [ln.strip() for ln in path.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip() and not ln.startswith("#")]
    except OSError:
        return []


_LOCAL: dict = {}


def local_version() -> dict:
    """The running commit and addon version, read locally (no network), so Settings never shows
    "Version ?" before the first check (GI-078)."""
    if "current" not in _LOCAL:
        try:
            _LOCAL["current"] = _git("rev-parse", "--short", "HEAD")
        except (RuntimeError, OSError, subprocess.SubprocessError):
            _LOCAL["current"] = None
        _LOCAL["addon_version"] = toc_version(REPO_ROOT)
    return dict(_LOCAL)


def _vtags() -> list[str]:
    tags = [t for t in _git("tag", "-l", "v[0-9]*").splitlines() if parse_version(t)]
    return sorted(tags, key=parse_version)


def git_check(channel: str = "branch") -> dict:
    """What an update would install. channel "release": the newest vX.Y.Z tag ahead of HEAD;
    "branch": the tracked upstream branch."""
    head = _git("rev-parse", "--short", "HEAD")
    dirty = bool(_git("status", "--porcelain", "--untracked-files=no"))
    base = {"mode": "git", "channel": channel, "current": head, "dirty": dirty, "addon_version": toc_version(REPO_ROOT)}
    if channel == "release":
        _git("fetch", "--quiet", "--tags", timeout=90)
        tags = _vtags()
        ahead = [t for t in tags if _git_ok("merge-base", "--is-ancestor", "HEAD", t + "^{commit}", timeout=30)]
        if not tags:
            # No release tags published yet: follow the tracked branch so updates still arrive (installs
            # stay manual unless you turned automatic ones on, with backup, self-test and rollback).
            out = git_check(channel="branch")
            return {**out, "channel": "release", "following": "branch",
                    "info": "no release tags yet: following the main branch until releases are tagged"}
        target = ahead[-1] if ahead else None
        if not target:
            return {**base, "newer": False, "latest": tags[-1], "info": f"you're on or past the newest release ({tags[-1]})"}
        behind = int(_git("rev-list", "--count", f"HEAD..{target}^{{commit}}") or 0)
        if not behind:
            return {**base, "newer": False, "latest": target}
        rng = f"HEAD..{target}^{{commit}}"
    else:
        _git("fetch", "--quiet", timeout=90)
        try:
            up = _git("rev-parse", "--short", "@{u}")
            branch = _git("rev-parse", "--abbrev-ref", "@{u}")
        except RuntimeError:
            return {**base, "newer": False, "error": "this folder isn't tracking a GitHub branch"}
        behind = int(_git("rev-list", "--count", "HEAD..@{u}") or 0)
        target, rng = up, "HEAD..@{u}"
        base["branch"] = branch
    notes = _git("log", "--format=%s", "-n", "25", rng).splitlines() if behind else []
    out = {**base, "latest": target, "target": target, "newer": behind > 0, "behind": behind,
           "notes": "\n".join("• " + n for n in notes)}
    if behind and require_signed():
        try:
            _git("verify-tag" if channel == "release" else "verify-commit", target)
            out["signed"] = True
        except RuntimeError as e:
            out.update({"newer": False, "signed": False,
                        "error": f"the update isn't signed by a trusted key, not offering it ({e})"})
    return out


def wow_dir() -> Path | None:
    cand = os.environ.get("GOLDINTEL_WOW_DIR")
    if not cand:
        f = Path.home() / "Library" / "Application Support" / "GoldIntel" / "wow-dir"
        cand = f.read_text().strip() if f.exists() else ""
    p = Path(cand) if cand else None
    return p if p and (p / "Interface" / "AddOns").is_dir() else None


def swap_addon_dir(src: Path, dst: Path, keep_name: str = "GoldIntelData.lua") -> None:
    """Install the folder src as dst atomically (GI-063): copy into a temporary folder beside dst,
    rename the old one aside, rename the new one in, delete the old one. A failure at any step leaves
    the old addon in place. The app-written data file is carried over at the last moment."""
    tmp = dst.with_name(dst.name + ".new")
    old = dst.with_name(dst.name + ".old")
    shutil.rmtree(tmp, ignore_errors=True)
    shutil.copytree(src, tmp, ignore=shutil.ignore_patterns("__pycache__"))      # incl. the placeholder data file
    shutil.rmtree(old, ignore_errors=True)
    data = dst / keep_name
    if data.is_file():
        shutil.copy2(data, tmp / keep_name)
    had_old = dst.exists()
    if had_old:
        os.replace(dst, old)
    try:
        os.replace(tmp, dst)
    except OSError:
        if had_old:
            os.replace(old, dst)                 # put the old one back
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    late, cur = old / keep_name, dst / keep_name
    if late.is_file() and (not cur.exists() or late.stat().st_mtime > cur.stat().st_mtime):
        shutil.copy2(late, cur)                  # written while we copied: keep the newest
    shutil.rmtree(old, ignore_errors=True)


def install_addon(root: Path | None = None, wow: Path | None = None) -> dict:
    """Copy the repo's addon into WoW, keeping GoldIntelData.lua. Says whether WoW needs a full
    restart (the file list changed: WoW reads it only at launch) or a /reload is enough."""
    root = root or REPO_ROOT
    wow = wow or wow_dir()
    if not wow:
        return {"state": "no_wow"}
    dst = wow / "Interface" / "AddOns" / ADDON
    src = root / "addon" / ADDON
    old_files = toc_files(dst / f"{ADDON}.toc")
    swap_addon_dir(src, dst)
    new_files = toc_files(dst / f"{ADDON}.toc")
    restart = sorted(f for f in old_files if f.endswith(".lua")) != sorted(f for f in new_files if f.endswith(".lua"))
    return {"state": "ok", "version": toc_version(root), "restart_wow": restart or not old_files}


def _note_running_commit() -> None:
    state = Path.home() / "Library" / "Application Support" / "GoldIntel"
    try:
        if state.is_dir():
            (state / "running-commit").write_text(_git("rev-parse", "HEAD") + "\n")
    except (OSError, RuntimeError):
        pass


def git_install(target: str | None = None, on_phase=None) -> dict:
    """Fast-forward to `target` (a tag or commit; None = pull the tracked branch) and copy the addon.
    Low-level: safe_update() adds the backup, self-test and rollback around it. on_phase(phase, **kv):
    download progress, then "installing" for the addon copy (update/progress.py)."""
    def progress(pct, nbytes):
        if on_phase:
            on_phase("progress", percent=pct, bytes_done=nbytes)
    before = _git("rev-parse", "--short", "HEAD")
    if target:
        _git_fetch("--tags", on_progress=progress if on_phase else None, timeout=120)
        _git("merge", "--ff-only", "--quiet", target + "^{commit}", timeout=120)
    else:
        if on_phase:
            _git_fetch(on_progress=progress, timeout=120)
        _git("pull", "--ff-only", "--quiet", timeout=120)
    after = _git("rev-parse", "--short", "HEAD")
    if on_phase:
        on_phase("installing", step="copying the addon into WoW")
    try:
        addon = install_addon()
    except OSError as e:
        addon = {"state": "error", "error": str(e)[:200]}
    _note_running_commit()
    _LOCAL.clear()
    return {"from": before, "to": after, "addon": addon}


# ── the pending-update record and the start-up guard ─────────────────────
def _state_dir(db_path) -> Path:
    from ..backup import backup_dir
    return backup_dir(db_path)


def _pending_file(db_path) -> Path:
    return _state_dir(db_path) / "update-pending.json"


def _result_file(db_path) -> Path:
    return _state_dir(db_path) / "update-result.json"


def _write_json(f: Path, d: dict) -> None:
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(d), encoding="utf-8")
    atomicfile.replace(tmp, f)


def _read_json(f: Path) -> dict | None:
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def last_result(db_path) -> dict | None:
    """The outcome of the last update as seen after its restart: ok, or rolled back and why."""
    return _read_json(_result_file(db_path))


def run_selftest(db_path: str, timeout: int = 240) -> tuple[bool, str]:
    """`python -m goldintel.cli selftest` from the (new) checkout, in a child process."""
    env = {**os.environ, "PYTHONPATH": str(REPO_ROOT / "core"), "GOLDINTEL_ENV_FILE": "", "GOLDINTEL_NO_KEYCHAIN": "1"}
    try:
        r = subprocess.run([sys.executable, "-m", "goldintel.cli", "--db", str(db_path), "selftest"],
                           cwd=str(REPO_ROOT / "core"), capture_output=True, text=True, timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return False, f"the self-test didn't finish in {timeout} s"
    out = (r.stdout or "") + (r.stderr or "")
    return r.returncode == 0, out.strip()[-1500:]


def rollback(old: str, reason: str, db_path=None) -> dict:
    """Back to the commit that ran before the update (`git reset --keep`: never discards your own
    changes; it refuses if they touch the same files) and put its addon back in WoW."""
    res = {"state": "rolled_back", "to": old[:12], "reason": reason[:500], "at": int(time.time() * 1000)}
    try:
        _git("reset", "--keep", old, timeout=120)
        try:
            res["addon"] = install_addon()
        except OSError as e:
            res["addon"] = {"state": "error", "error": str(e)[:200]}
        _note_running_commit()
    except RuntimeError as e:
        res.update({"state": "rollback_failed", "error": str(e)[:300]})
    _LOCAL.clear()
    log.error("update rolled back to %s: %s (%s)", old[:12], reason, res["state"])
    if db_path:
        _write_json(_result_file(db_path), res)
        _pending_file(db_path).unlink(missing_ok=True)
    return res


_PHASE_OF_STEP = {"checking": ("checking", "preparing"), "backing_up": ("backing_up", "backing up your database"),
                  "downloading": ("downloading", None), "testing": ("installing", "testing the new version"),
                  "restarting": ("restarting", None), "failed": ("failed", None)}


def _step(state: str, **kv) -> None:
    PROGRESS.clear()
    PROGRESS.update({"state": state, "at": int(time.time() * 1000), **kv})
    from .progress import STATE
    phase, step = _PHASE_OF_STEP.get(state, (state, None))
    if phase == "failed":
        STATE.phase("failed", error=kv.get("error") or "the update stopped")
    else:
        STATE.phase(phase, step=step)


def _on_install_phase(phase: str, **kv) -> None:
    from .progress import STATE
    if phase == "progress":
        STATE.progress(kv.get("percent"), kv.get("bytes_done"))
    else:
        STATE.phase(phase, **kv)


PRE_UPDATE_REUSE_S = 12 * 3600      # a big database: a backup this recent stands for the pre-update one


def _pre_update_backup(db_path: str, reason: str = "pre-update") -> dict:
    """The pre-update backup. For a database of backup.BIG_DB_BYTES or more, a complete backup from the last
    PRE_UPDATE_REUSE_S is reused instead of copying the whole database again (0.26.0: at 8.4 GB every update read
    and wrote 8.4 GB while the app ran, and the backups folder reached 22 GB). An update that brings a schema
    change still gets its own fresh backup before the migration (backup.PRE_MIGRATE_SKIP_S, 10 min)."""
    from .. import backup
    size = backup._db_bytes(db_path) or 0
    if size >= backup.BIG_DB_BYTES:
        recent = backup.recent_backup(db_path, PRE_UPDATE_REUSE_S)
        if recent:
            log.info("pre-update backup: reusing %s (%.1f h old; database %.1f GB)", recent["name"],
                     (time.time() * 1000 - recent["created_at"]) / 3_600_000, size / 1024 ** 3)
            return {"state": "ok", "reused": True, "name": recent["name"]}
    return backup.create_backup(db_path, reason)


def safe_update(db_path: str, target: str | None, *, auto: bool = False, selftest=run_selftest,
                make_backup=None) -> dict:
    """Steps 3-5 above. Returns {"from", "to", "addon", "backup"}; the caller restarts. Raises
    RuntimeError with a message for the user when it stops (the old version keeps running)."""
    if not INSTALL_LOCK.acquire(blocking=False):
        raise RuntimeError("an update is already being installed")
    try:
        from .progress import STATE
        STATE.install_started("automatic" if auto else "manual", "git", target)
        _step("checking")
        old = _git("rev-parse", "HEAD")
        if _git("status", "--porcelain", "--untracked-files=no"):
            raise RuntimeError("files in your Gold Intel folder were changed by hand; undo those changes (or ask for help), then update again")
        _step("backing_up")
        from .. import backup
        b = (make_backup or _pre_update_backup)(db_path, "pre-update")
        if b.get("state") != "ok":
            why = b.get("detail") or b.get("reason") or b.get("state")
            if auto:
                raise RuntimeError(f"automatic update postponed: no database backup ({why})")
            log.warning("update without a fresh backup: %s", why)
        _step("downloading")
        try:
            r = git_install(target, on_phase=_on_install_phase)
        except RuntimeError as e:
            msg = str(e)
            if "local changes" in msg or "would be overwritten" in msg or "Not possible to fast-forward" in msg:
                msg = "files in your Gold Intel folder were changed by hand; undo those changes (or ask for help), then update again"
            raise RuntimeError(msg) from None
        new = _git("rev-parse", "HEAD")
        _step("testing")
        ok, detail = selftest(db_path)
        if not ok:
            rb = rollback(old, "the new version failed its self-test: " + detail[-300:], db_path)
            _step("failed", error="self-test failed; kept the current version")
            raise RuntimeError("The new version failed its self-test, so Gold Intel stayed on the current version"
                               + ("" if rb["state"] == "rolled_back" else f" (rollback problem: {rb.get('error')})")
                               + ". Details are in the server log.")
        _write_json(_pending_file(db_path), {"old": old, "new": new, "at": time.time(), "boots": 0})
        _result_file(db_path).unlink(missing_ok=True)
        _step("restarting")
        STATE.phase("restarting", **{"from": r.get("from"), "to": r.get("to")})
        return {**r, "backup": {k: b.get(k) for k in ("state", "name", "reason", "detail")}}
    except RuntimeError as e:
        if PROGRESS.get("state") != "failed":
            _step("failed", error=str(e)[:300])
        raise
    finally:
        INSTALL_LOCK.release()


def guard_on_start(db_path: str, restart=None) -> dict | None:
    """First thing at start-up. After an update, count the starts of the new code; the third one
    without a healthy server rolls back (a crash at start would otherwise repeat every 10 s)."""
    p = _read_json(_pending_file(db_path))
    if not p:
        return None
    try:
        head = _git("rev-parse", "HEAD")
    except (RuntimeError, OSError):
        return None
    if head != p.get("new"):
        _pending_file(db_path).unlink(missing_ok=True)        # moved by hand since: not ours to judge
        return None
    p["boots"] = int(p.get("boots") or 0) + 1
    if p["boots"] > MAX_BOOTS:
        res = rollback(p["old"], f"the new version didn't start ({p['boots'] - 1} tries)", db_path)
        _progress_rolled_back(res)
        if res["state"] == "rolled_back":
            (restart or _reexec)()
        return res
    _write_json(_pending_file(db_path), p)
    return {"state": "watching", **p}


def _progress_rolled_back(res: dict) -> None:
    from .progress import STATE
    if res.get("state") == "rolled_back":
        STATE.phase("failed", error="the new version didn't start, so Gold Intel went back to the version you had",
                    stage="restarting")
    else:
        STATE.phase("failed", error="the new version didn't start and going back failed: "
                    + str(res.get("error") or "see the server log"), stage="restarting")


def bind_progress(db_path: str) -> dict:
    """Start-up (cli): keep the update state beside the database and settle what the last run left."""
    from .progress import STATE
    return STATE.bind(db_path, current_version=current_version,
                      pending=lambda: _pending_file(db_path).exists(), last_result=lambda: last_result(db_path),
                      is_newer=is_newer)


def _reexec() -> None:
    os.execv(sys.executable, [sys.executable, *restart_argv()])


def watch_health(db_path: str, port: int, *, deadline_s: float = HEALTH_DEADLINE_S, busy=None,
                 probe=None, restart=None, sleep=time.sleep) -> threading.Thread | None:
    """After an update: /healthz must answer within the deadline (paused while a backup or migration
    runs, at most HEALTH_DEADLINE_MAX_S); then the update is confirmed. Otherwise roll back and restart."""
    if not _pending_file(db_path).exists():
        return None

    def default_busy() -> bool:
        from .. import backup
        from ..db import repository
        return backup.busy() or repository._MIGRATE_LOCK.locked()     # noqa: SLF001

    def default_probe() -> bool:
        import urllib.request
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=3) as r:
                return r.status == 200
        except OSError:
            return False

    def run() -> None:
        t0 = time.monotonic()
        used = 0.0
        while True:
            p = _read_json(_pending_file(db_path))
            if not p:
                return
            if (probe or default_probe)():
                _pending_file(db_path).unlink(missing_ok=True)
                _write_json(_result_file(db_path), {"state": "ok", "from": p["old"][:12], "to": p["new"][:12],
                                                    "at": int(time.time() * 1000)})
                log.info("update confirmed: %s -> %s answers /healthz", p["old"][:7], p["new"][:7])
                from .progress import STATE
                STATE.phase("done", to=p["new"][:7])
                return
            if not (busy or default_busy)():
                used += 1.0
            if used >= deadline_s or time.monotonic() - t0 > HEALTH_DEADLINE_MAX_S:
                res = rollback(p["old"], f"the new version didn't answer within {int(deadline_s)} s", db_path)
                _progress_rolled_back(res)
                if res["state"] == "rolled_back":
                    (restart or _reexec)()
                return
            sleep(1.0)
    t = threading.Thread(target=run, name="goldintel-update-guard", daemon=True)
    t.start()
    return t


def restart_in_place(delay_s: float = 1.0) -> None:
    """Start this same command again with the new code (the browser reconnects by itself)."""
    def go() -> None:
        time.sleep(delay_s)
        try:                                    # GB-009: never exec over a backup half-written
            from .. import backup
            backup.wait_or_abort(20.0)
        except Exception as e:  # noqa: BLE001
            log.warning("restart: backup check: %s", e)
        os.execv(sys.executable, [sys.executable, *restart_argv()])
    threading.Thread(target=go, name="goldintel-restart", daemon=True).start()


def restart_argv() -> list[str]:
    """The command line that started us. Started as `python -m goldintel.cli`, sys.argv[0] is the
    file's path, and running that path directly breaks the package's relative imports: use -m again."""
    main = sys.modules.get("__main__")
    spec = getattr(main, "__spec__", None)
    if spec is not None and getattr(spec, "name", None) and not getattr(sys, "frozen", False):
        name = spec.name[:-len(".__main__")] if spec.name.endswith(".__main__") else spec.name
        return ["-m", name, *sys.argv[1:]]
    return list(sys.argv)


# ── settings: automatic installs and the channel ─────────────────────────
def auto_setting(repo) -> dict:
    """Automatic installs are OFF unless turned on after this change (GI-007): the old key
    `app_update_auto` (on by default before) is ignored. `notice`: it used to be on, say so."""
    v2 = repo.get_setting("app_update_auto_v2")
    if isinstance(v2, dict):
        return {"on": bool(v2.get("on")), "explicit": True, "notice": False}
    return {"on": False, "explicit": False, "notice": repo.get_setting("app_update_auto", True) is not False}


def set_auto(repo, on: bool) -> None:
    repo.set_setting("app_update_auto_v2", {"on": bool(on), "at": int(time.time() * 1000)})


def channel_setting(repo) -> str:
    v = os.environ.get("GOLDINTEL_UPDATE_CHANNEL") or repo.get_setting("app_update_channel") or "release"
    return v if v in CHANNELS else "release"


def idle(last_request_at: float, now: float | None = None) -> bool:
    return (now if now is not None else time.time()) - (last_request_at or 0) >= IDLE_S
