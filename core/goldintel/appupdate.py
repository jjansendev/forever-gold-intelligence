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

from .sources.hub import DEFAULT_REPO
from .sources.http import HttpClient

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
    """Background check in the Windows service so a dashboard left open still learns about updates."""

    def __init__(self, repo_settings, every_s: float = CHECK_EVERY_S) -> None:
        self.save, self.every_s = repo_settings, every_s
        self._wake = threading.Event()

    def run_once(self) -> dict:
        try:
            r = check(current_version()) if current_version() else git_check()
        except Exception as e:  # noqa: BLE001 - offline, rate limited, no releases yet
            r = {"current": current_version(), "newer": False, "error": str(e)[:200],
                 **({} if current_version() else {"mode": "git"})}
        self.save(r)
        return r

    def trigger(self) -> None:
        self._wake.set()

    def check_soon(self) -> None:
        """Re-check in the background now (the service keeps running when the window is closed, so
        reopening Gold Intel would otherwise show the last scheduled check)."""
        threading.Thread(target=self.run_once, name="goldintel-appupdate-now", daemon=True).start()

    def start(self) -> threading.Thread:
        def loop() -> None:
            self._wake.wait(60)
            while True:
                self._wake.clear()
                self.run_once()
                self._wake.wait(self.every_s)
        t = threading.Thread(target=loop, name="goldintel-appupdate", daemon=True)
        t.start()
        return t


# ── Mac (and any git checkout): update from GitHub with one click ──────────
# The app checks the repo's upstream hourly (git fetch). "Update now" pulls the new code
# (fast-forward only, so local edits are never overwritten), copies the new addon into the WoW
# folder (keeping the app-written GoldIntelData.lua) and restarts the app in place.
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
ADDON = "GoldIntel"


def git_mode() -> bool:
    return not getattr(sys, "frozen", False) and (REPO_ROOT / ".git").exists() and shutil.which("git") is not None


def _git(*args: str, timeout: int = 60) -> str:
    r = subprocess.run(["git", "-C", str(REPO_ROOT), *args], capture_output=True, text=True, timeout=timeout,
                       env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout or "git failed").strip().splitlines()[-1][:200])
    return r.stdout.strip()


def toc_version(root: Path) -> str | None:
    try:
        m = re.search(r"^## Version:\s*(\S+)", (root / "addon" / ADDON / f"{ADDON}.toc").read_text(), re.M)
        return m.group(1) if m else None
    except OSError:
        return None


def toc_files(path: Path) -> list[str]:
    try:
        return [ln.strip() for ln in path.read_text().splitlines() if ln.strip() and not ln.startswith("#")]
    except OSError:
        return []


def git_check() -> dict:
    head = _git("rev-parse", "--short", "HEAD")
    _git("fetch", "--quiet", timeout=90)
    try:
        up = _git("rev-parse", "--short", "@{u}")
    except RuntimeError:
        return {"mode": "git", "current": head, "newer": False, "error": "this folder isn't tracking a GitHub branch"}
    behind = int(_git("rev-list", "--count", "HEAD..@{u}") or 0)
    notes = _git("log", "--format=%s", "-n", "25", "HEAD..@{u}").splitlines() if behind else []
    dirty = bool(_git("status", "--porcelain", "--untracked-files=no"))
    return {"mode": "git", "current": head, "latest": up, "newer": behind > 0, "behind": behind,
            "notes": "\n".join("• " + n for n in notes), "dirty": dirty, "addon_version": toc_version(REPO_ROOT)}


def wow_dir() -> Path | None:
    cand = os.environ.get("GOLDINTEL_WOW_DIR")
    if not cand:
        f = Path.home() / "Library" / "Application Support" / "GoldIntel" / "wow-dir"
        cand = f.read_text().strip() if f.exists() else ""
    p = Path(cand) if cand else None
    return p if p and (p / "Interface" / "AddOns").is_dir() else None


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
    keep = (dst / "GoldIntelData.lua").read_bytes() if (dst / "GoldIntelData.lua").exists() else None
    tmp = dst.with_name(ADDON + ".new")
    shutil.rmtree(tmp, ignore_errors=True)
    shutil.copytree(src, tmp, ignore=shutil.ignore_patterns("__pycache__"))
    if keep is not None:
        (tmp / "GoldIntelData.lua").write_bytes(keep)
    shutil.rmtree(dst, ignore_errors=True)
    tmp.rename(dst)
    new_files = toc_files(dst / f"{ADDON}.toc")
    restart = sorted(f for f in old_files if f.endswith(".lua")) != sorted(f for f in new_files if f.endswith(".lua"))
    return {"state": "ok", "version": toc_version(root), "restart_wow": restart or not old_files}


def git_install() -> dict:
    before = _git("rev-parse", "--short", "HEAD")
    _git("pull", "--ff-only", "--quiet", timeout=120)
    after = _git("rev-parse", "--short", "HEAD")
    try:
        addon = install_addon()
    except OSError as e:
        addon = {"state": "error", "error": str(e)[:200]}
    state = Path.home() / "Library" / "Application Support" / "GoldIntel"
    try:
        if state.is_dir():
            (state / "running-commit").write_text(_git("rev-parse", "HEAD") + "\n")
    except (OSError, RuntimeError):
        pass
    return {"from": before, "to": after, "addon": addon}


def restart_in_place(delay_s: float = 1.0) -> None:
    """Start this same command again with the new code (the browser reconnects by itself)."""
    def go() -> None:
        import time
        time.sleep(delay_s)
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
