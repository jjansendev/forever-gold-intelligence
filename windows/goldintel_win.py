"""Gold Intel for Windows: one program, three jobs.

  GoldIntel.exe              open the dashboard (starts the background service if needed, offers to
                             install/update the in-game addon, then opens an app window)
  GoldIntel.exe --service    the background service: local web server + automatic import of
                             GoldIntel.lua whenever WoW saves it (started at sign-in by the installer)
  GoldIntel.exe --stop       stop the background service (used by the installer before upgrading)
  GoldIntel.exe --selftest F start the server on a spare port, check it end to end, write JSON to F

Everything the user owns lives in %LOCALAPPDATA%\\GoldIntel (database, settings.env with API keys,
logs, window profile) and survives upgrades and uninstalls. Program files are replaced by each
installer. Built with PyInstaller (onedir) by .github/workflows/windows-installer.yml.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

PORT = 8765
URL = f"http://127.0.0.1:{PORT}/"
APP = "Gold Intel"

try:                                    # written by the build; "dev" when run from source
    from _version import VERSION        # type: ignore
except ImportError:
    VERSION = "dev"

BUNDLE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
STATE = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "GoldIntel"
CONFIG = STATE / "config.json"
SERVICE_FILE = STATE / "service.json"
LOG_DIR = STATE / "logs"

WOW_GUESSES = [
    r"C:\Program Files (x86)\World of Warcraft",
    r"C:\Program Files\World of Warcraft",
    r"D:\World of Warcraft", r"D:\Games\World of Warcraft", r"C:\Games\World of Warcraft",
    r"E:\World of Warcraft", r"D:\Program Files (x86)\World of Warcraft",
]
NO_WINDOW = 0x08000000                 # CREATE_NO_WINDOW
DETACHED = 0x00000008                  # DETACHED_PROCESS


# ── small helpers ──────────────────────────────────────────────────────────
def resource(*parts: str) -> Path:
    """Bundled file (web/, addon/) in a build; repo file when run from source."""
    p = BUNDLE.joinpath(*parts)
    if p.exists():
        return p
    return Path(__file__).resolve().parents[1].joinpath(*parts)


def load_config() -> dict:
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_config(cfg: dict) -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    CONFIG.write_text(json.dumps(cfg, indent=1), encoding="utf-8")


def message(text: str, *, yes_no: bool = False, warn: bool = False) -> bool:
    """Native Windows message box. Returns True for Yes/OK."""
    if sys.platform != "win32":
        print(f"[{APP}] {text}")
        return True
    import ctypes
    flags = (0x04 if yes_no else 0x00) | (0x30 if warn else 0x40) | 0x00010000   # MB_SETFOREGROUND
    return ctypes.windll.user32.MessageBoxW(None, text, APP, flags) in (1, 6)


def healthy(port: int = PORT, timeout: float = 1.5) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=timeout) as r:
            return b'"ok"' in r.read()
    except OSError:
        return False


def read_service() -> dict:
    try:
        return json.loads(SERVICE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


# ── WoW folder and addon ───────────────────────────────────────────────────
def _registry_wow() -> list[str]:
    if sys.platform != "win32":
        return []
    import winreg
    out = []
    for hive, key in ((winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Blizzard Entertainment\World of Warcraft"),
                      (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Blizzard Entertainment\World of Warcraft")):
        try:
            with winreg.OpenKey(hive, key) as k:
                path = winreg.QueryValueEx(k, "InstallPath")[0]
            # InstallPath points at a flavour folder (e.g. ...\_retail_\); the root is its parent.
            p = Path(path.rstrip("\\/"))
            out.append(str(p.parent if p.name.startswith("_") else p))
        except OSError:
            continue
    return out


def forever_dir(root: str | Path) -> Path | None:
    """The _forever_ folder inside a WoW install (or the folder itself if it is one)."""
    p = Path(root)
    if p.name.lower() == "_forever_" and p.is_dir():
        return p
    q = p / "_forever_"
    return q if q.is_dir() else None


def find_wow() -> Path | None:
    cfg = load_config()
    if cfg.get("wow_dir") and forever_dir(cfg["wow_dir"]):
        return forever_dir(cfg["wow_dir"])
    for root in _registry_wow() + WOW_GUESSES:
        f = forever_dir(root)
        if f:
            cfg["wow_dir"] = str(f)
            save_config(cfg)
            return f
    return None


def ask_for_wow() -> Path | None:
    if sys.platform != "win32":
        return None
    try:
        import tkinter
        from tkinter import filedialog
        root = tkinter.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        chosen = filedialog.askdirectory(title="Select your World of Warcraft folder (the one containing _forever_)")
        root.destroy()
    except Exception:  # noqa: BLE001 - no dialog available
        return None
    f = forever_dir(chosen) if chosen else None
    if chosen and not f:
        message(f"No _forever_ folder found in:\n{chosen}\n\nPick the World of Warcraft folder that contains _forever_.", warn=True)
    if f:
        cfg = load_config()
        cfg["wow_dir"] = str(f)
        save_config(cfg)
    return f


def addon_version(folder: Path) -> str | None:
    try:
        for line in (folder / "GoldIntel.toc").read_text(encoding="utf-8", errors="replace").splitlines():
            if line.lower().startswith("## version:"):
                return line.split(":", 1)[1].strip()
    except OSError:
        return None
    return None


def sync_addon(wow: Path, ask=message) -> str:
    """Install or update Interface/AddOns/GoldIntel from the bundled copy. Returns what happened."""
    src = resource("addon", "GoldIntel")
    dst = wow / "Interface" / "AddOns" / "GoldIntel"
    new, old = addon_version(src), addon_version(dst) if dst.exists() else None
    if not new or new == old:
        return "current"
    q = (f"Install the Gold Intel addon ({new}) into World of Warcraft?\n\n{dst}" if old is None else
         f"Update the Gold Intel addon from {old} to {new}?\nRestart WoW afterwards (a /reload isn't enough).")
    if not ask(q, yes_no=True):
        return "declined"
    try:
        if dst.exists():
            shutil.rmtree(dst)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src, dst)
    except OSError as e:
        message(f"Couldn't copy the addon:\n{e}\n\nCopy this folder by hand:\n{src}\ninto\n{dst.parent}", warn=True)
        return "failed"
    return "installed" if old is None else "updated"


# ── the service ────────────────────────────────────────────────────────────
def service_env() -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("GOLDINTEL_DB", str(STATE / "goldintel.db"))
    os.environ.setdefault("GOLDINTEL_ENV_FILE", str(STATE / "settings.env"))
    os.environ.setdefault("GOLDINTEL_WEB_DIR", str(resource("web")))
    os.environ.setdefault("PYTHONUNBUFFERED", "1")
    wow = load_config().get("wow_dir")
    if wow:
        os.environ.setdefault("GOLDINTEL_WOW_DIR", wow)
    env_file = STATE / "settings.env"
    if not env_file.exists():
        env_file.write_text("# Gold Intel settings. API keys are easier to enter in the dashboard: Settings -> API keys.\n"
                            "#GOLDINTEL_SYNC_MINUTES=60\n", encoding="utf-8")


def run_service() -> int:
    service_env()
    if healthy():
        return 0                                         # already running
    import logging
    from logging.handlers import RotatingFileHandler
    handler = RotatingFileHandler(LOG_DIR / "server.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, handlers=[handler],
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if getattr(sys, "frozen", False):                    # windowed build: no console, keep output
        sys.stdout = sys.stderr = open(LOG_DIR / "console.log", "a", encoding="utf-8", buffering=1)
    SERVICE_FILE.write_text(json.dumps({"pid": os.getpid(), "version": VERSION, "started": time.time()}), encoding="utf-8")
    sys.path.insert(0, str(resource("core")))
    from goldintel.cli import main as cli_main
    return cli_main(["--db", os.environ["GOLDINTEL_DB"], "serve", "--watch", "--host", "127.0.0.1", "--port", str(PORT)])


def stop_service() -> None:
    pid = read_service().get("pid")
    if pid and sys.platform == "win32":
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, creationflags=NO_WINDOW)
    for _ in range(20):
        if not healthy(timeout=0.5):
            break
        time.sleep(0.25)
    SERVICE_FILE.unlink(missing_ok=True)


def start_service() -> None:
    cmd = [sys.executable, "--service"] if getattr(sys, "frozen", False) else [sys.executable, __file__, "--service"]
    subprocess.Popen(cmd, creationflags=(DETACHED | NO_WINDOW) if sys.platform == "win32" else 0,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     close_fds=True, cwd=str(STATE))


def ensure_service() -> bool:
    if healthy() and read_service().get("version") != VERSION:
        stop_service()                                   # an older version is still running
    if not healthy():
        start_service()
        for _ in range(120):
            if healthy():
                return True
            time.sleep(0.25)
        return False
    return True


# ── the window ─────────────────────────────────────────────────────────────
def browsers() -> list[str]:
    pf = [os.environ.get(k) for k in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA")]
    rel = [r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe",
           r"BraveSoftware\Brave-Browser\Application\brave.exe"]
    return [str(Path(b) / r) for r in rel for b in pf if b and (Path(b) / r).is_file()]


def open_window() -> None:
    for exe in browsers():
        try:
            # Own profile folder = own app window with its own taskbar entry, size and zoom remembered.
            subprocess.Popen([exe, f"--app={URL}", f"--user-data-dir={STATE / 'window'}", "--window-size=1440,960",
                              "--no-first-run", "--no-default-browser-check"],
                             creationflags=NO_WINDOW if sys.platform == "win32" else 0)
            return
        except OSError:
            continue
    import webbrowser
    webbrowser.open(URL)


def open_app() -> int:
    STATE.mkdir(parents=True, exist_ok=True)
    cfg = load_config()
    wow = find_wow()
    if wow is None and not cfg.get("wow_asked"):
        cfg["wow_asked"] = True
        save_config(cfg)
        if message("Gold Intel couldn't find World of Warcraft: Forever.\n\nSelect your World of Warcraft folder now?"
                   " (Choose No to skip; the dashboard still works and you can import GoldIntel.lua by hand.)", yes_no=True):
            wow = ask_for_wow()
            if wow:
                stop_service()                          # restart so it watches the new folder
    if wow:
        sync_addon(wow)
    if not ensure_service():
        message(f"Gold Intel's background service didn't start.\n\nDetails: {LOG_DIR / 'server.log'}", warn=True)
        os.startfile(str(LOG_DIR)) if sys.platform == "win32" else None  # noqa: B018
        return 1
    open_window()
    return 0


# ── build check ────────────────────────────────────────────────────────────
def selftest(out_file: str) -> int:
    """Run inside the built program on the build machine: start the real server on a spare port with a
    throwaway database, request the dashboard and a few API routes, check bundled files."""
    import tempfile
    tmp = Path(tempfile.mkdtemp(prefix="goldintel-selftest-"))
    os.environ.update({"GOLDINTEL_DB": str(tmp / "t.db"), "GOLDINTEL_WEB_DIR": str(resource("web")),
                       "GOLDINTEL_EVERLOOT": "0", "GOLDINTEL_AHFYI_BACKFILL": "0", "GOLDINTEL_GUIDES_FEED": "0",
                       "GOLDINTEL_HUB_WORKER": "0", "GOLDINTEL_ALERTS": "0"})
    result: dict = {"version": VERSION, "checks": {}}
    ok = True
    try:
        sys.path.insert(0, str(resource("core")))
        from goldintel.api.server import serve
        srv = serve(os.environ["GOLDINTEL_DB"], "127.0.0.1", 0)       # any free port
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        for path, must in (("/healthz", b'"ok"'), ("/", b"<html"), ("/app.js", b"route("),
                           ("/api/status", b"{"), ("/api/markets", b"[")):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=10) as r:
                    body = r.read()
                good = r.status == 200 and must in body
            except OSError as e:
                good, body = False, str(e).encode()
            result["checks"][path] = good if good else body[:200].decode("utf-8", "replace")
            ok &= good
        srv.shutdown()
        toc = addon_version(resource("addon", "GoldIntel"))
        result["checks"]["addon"] = toc or "missing"
        ok &= bool(toc)
    except Exception as e:  # noqa: BLE001
        result["error"] = repr(e)
        ok = False
    result["ok"] = ok
    Path(out_file).write_text(json.dumps(result, indent=1), encoding="utf-8")
    return 0 if ok else 1


def main(argv: list[str]) -> int:
    if sys.stdout is None:                               # windowed build: give prints somewhere to go
        sys.stdout = sys.stderr = open(os.devnull, "w", encoding="utf-8")
    if argv[:1] == ["--service"]:
        return run_service()
    if argv[:1] == ["--stop"]:
        stop_service()
        return 0
    if argv[:1] == ["--selftest"]:
        return selftest(argv[1] if len(argv) > 1 else "selftest.json")
    try:
        return open_app()
    except Exception as e:  # noqa: BLE001 - a windowed app must say something instead of vanishing
        message(f"Gold Intel hit an error:\n{e!r}", warn=True)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
