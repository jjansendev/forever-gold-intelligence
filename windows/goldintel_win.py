"""Gold Intel for Windows: one program, three jobs.

  GoldIntel.exe              open the dashboard (starts the background service if needed, offers to
                             install/update the in-game addon, then opens an app window)
  GoldIntel.exe --service    the background service: local web server + automatic import of
                             GoldIntel.lua whenever WoW saves it (started at sign-in by the installer)
  GoldIntel.exe --stop       stop the background service (used by the installer before upgrading)
  GoldIntel.exe --update     download the newest release, verify it and install it silently
                             (the installer reopens Gold Intel); also offered on start-up
  GoldIntel.exe --selftest F start the server on a spare port, check it end to end, write JSON to F

Everything the user owns lives in %LOCALAPPDATA%\\GoldIntel (database, settings.env with API keys,
logs, window profile) and survives upgrades and uninstalls. Program files are replaced by each
installer. Built with PyInstaller (onedir) by .github/workflows/windows-installer.yml.
"""
from __future__ import annotations

import json
import os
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
try:                                    # the code-signing certificate updates must carry (GI-026); "" = none yet
    from _version import SIGNER_THUMBPRINT  # type: ignore
except ImportError:
    SIGNER_THUMBPRINT = ""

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
        # Atomic (GI-063): copied beside it, then swapped in by rename; the prices file the app wrote
        # (GoldIntelData.lua) is carried over. A failure leaves the old addon as it was.
        _core()
        from goldintel.update.appupdate import swap_addon_dir
        dst.parent.mkdir(parents=True, exist_ok=True)
        swap_addon_dir(src, dst)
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
    os.environ["GOLDINTEL_APP_VERSION"] = VERSION         # turns on update checks in the service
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
    other = read_service()
    if other.get("pid") and is_our_service(other["pid"]):
        for _ in range(120):                             # another copy is still starting (double start): let it
            if healthy():
                return 0
            time.sleep(0.25)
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


def pid_image(pid: int, run=subprocess.run) -> str | None:
    """The program file name of a running process (e.g. GoldIntel.exe), None if it isn't running."""
    if sys.platform != "win32" and run is subprocess.run:
        return None
    try:
        out = run(["tasklist", "/FI", f"PID eq {int(pid)}", "/FO", "CSV", "/NH"], capture_output=True, text=True,
                  creationflags=NO_WINDOW if sys.platform == "win32" else 0, timeout=10).stdout
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    for line in out.splitlines():
        cols = [c.strip('"') for c in line.split('","')]
        if len(cols) > 1 and cols[1].strip('"') == str(pid):
            return cols[0]
    return None


def is_our_service(pid, run=subprocess.run) -> bool:
    """Pids are reused: only a process running our own program counts as the service (GI-088)."""
    if not pid or int(pid) == os.getpid():
        return False
    img = pid_image(int(pid), run)
    ours = __import__("ntpath").basename(sys.executable).lower() if getattr(sys, "frozen", False) else ("python.exe", "pythonw.exe")
    return bool(img) and (img.lower() == ours if isinstance(ours, str) else img.lower() in ours)


def stop_service(run=subprocess.run) -> None:
    pid = read_service().get("pid")
    if pid and (sys.platform == "win32" or run is not subprocess.run) and is_our_service(pid, run):
        run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, creationflags=NO_WINDOW if sys.platform == "win32" else 0)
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


# ── updates ────────────────────────────────────────────────────────────────
UPDATE_EVERY_S = 6 * 3600
ASK_AGAIN_S = 3 * 86400


def _core() -> None:
    sys.path.insert(0, str(resource("core")))


def expected_signers() -> set[str]:
    """Thumbprints (SHA-1 hex) of the certificates an update may be signed with: the ones built in
    (SIGNER_THUMBPRINT, set by the release build from the WINDOWS_SIGNER_THUMBPRINT variable; several, separated
    by commas, while a certificate is being replaced), or GOLDINTEL_UPDATE_SIGNER as a machine-wide override.
    Empty: no signature is required (checksum only)."""
    raw = os.environ.get("GOLDINTEL_UPDATE_SIGNER") or SIGNER_THUMBPRINT or ""
    out = {"".join(c for c in part.upper() if c in "0123456789ABCDEF") for part in raw.split(",")}
    return {t for t in out if t}


def authenticode(path: Path, run=subprocess.run) -> dict:
    """Windows' own signature check of a file: {"status": "Valid"|..., "thumbprint": "ABC..."}."""
    ps = ("$s = Get-AuthenticodeSignature -LiteralPath $env:GI_FILE; "
          "[pscustomobject]@{status = [string]$s.Status; thumbprint = [string]$s.SignerCertificate.Thumbprint} "
          "| ConvertTo-Json -Compress")
    r = run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", ps],
            capture_output=True, text=True, timeout=60, env={**os.environ, "GI_FILE": str(path)},
            creationflags=NO_WINDOW if sys.platform == "win32" else 0)
    try:
        d = json.loads((r.stdout or "").strip() or "{}")
    except ValueError:
        d = {}
    return {"status": str(d.get("status") or "Unknown"), "thumbprint": str(d.get("thumbprint") or "").upper()}


def verify_signature(path: Path, expected: set[str] | None = None, check=None) -> str:
    """Fail closed when a signer is configured: the installer must be validly signed by one of those
    certificates. Returns "signed" or "unsigned-allowed" (no signer configured yet: checksum only)."""
    expected = expected_signers() if expected is None else expected
    if not expected:
        return "unsigned-allowed"
    sig = (check or authenticode)(path)
    if sig.get("status") != "Valid":
        raise RuntimeError(f"the installer's signature is not valid ({sig.get('status')}); not installing")
    if sig.get("thumbprint", "").upper() not in expected:
        raise RuntimeError("the installer is signed by a different certificate than Gold Intel's; not installing")
    return "signed"


def report_state(**kv) -> None:
    """Started by the service's Update now: tell its header wheel what we do (the update state file it
    passes in GOLDINTEL_UPDATE_STATE_FILE; see core/goldintel/update/progress.py). Display only: never fails."""
    f = os.environ.get("GOLDINTEL_UPDATE_STATE_FILE")
    if not f:
        return
    try:
        p = Path(f)
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        now = int(time.time() * 1000)
        if kv.get("phase") and kv["phase"] != d.get("phase"):
            for k in ("percent", "bytes", "total"):
                d.pop(k, None)
            d["phase_started_at"] = now
        d.update({k: v for k, v in kv.items() if v is not None})
        d.update({"external": True, "updated_at": now})
        tmp = p.with_name(p.name + ".launcher")
        tmp.write_text(json.dumps(d), encoding="utf-8")
        os.replace(tmp, p)
    except OSError:
        pass


def fetch_with_progress(url: str, progress=None, chunk: int = 256 * 1024) -> bytes:
    """Download `url`, calling progress(bytes so far, total or None) about every megabyte."""
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "GoldIntel-Updater"}), timeout=120) as r:
        total = int(r.headers.get("Content-Length") or 0) or None
        buf, last = bytearray(), 0
        while True:
            part = r.read(chunk)
            if not part:
                break
            buf += part
            if progress and len(buf) - last >= 1 << 20:
                last = len(buf)
                progress(len(buf), total)
        if progress:
            progress(len(buf), total)
        return bytes(buf)


def download_verified(info: dict, dest_dir: Path, fetch=None, check_signature=None, progress=None) -> Path:
    """Download the installer and check it against the published sha256, then (when a signing certificate
    is configured) its Authenticode signature. Raises on any mismatch; nothing is kept then.
    progress(bytes, total): the installer's download (only with the built-in fetch)."""
    import hashlib
    fetch_big = fetch or (lambda url: fetch_with_progress(url, progress))
    fetch = fetch or (lambda url: urllib.request.urlopen(urllib.request.Request(
        url, headers={"User-Agent": "GoldIntel-Updater"}), timeout=120).read())
    if not info.get("installer_url") or not info.get("sha256_url"):
        raise RuntimeError("the release has no installer or checksum")
    want = fetch(info["sha256_url"]).decode("ascii", "replace").split()[0].strip().lower()
    data = fetch_big(info["installer_url"])
    got = hashlib.sha256(data).hexdigest()
    if len(want) != 64 or got != want:
        raise RuntimeError(f"checksum mismatch (expected {want[:12]}…, got {got[:12]}…); not installing")
    dest_dir.mkdir(parents=True, exist_ok=True)
    out = dest_dir / (info.get("installer_name") or "GoldIntel-Setup.exe")
    out.write_bytes(data)
    try:
        verify_signature(out, check=check_signature)
    except Exception:
        out.unlink(missing_ok=True)
        raise
    return out


def run_update(info: dict | None = None, *, quiet: bool = False, fetch=None, launch=None) -> bool:
    """Download + verify + start the silent installer. Returns True when the installer was started."""
    _core()
    from goldintel.update.appupdate import check
    def progress(done: int, total: int | None) -> None:
        report_state(phase="downloading", bytes=done, total=total,
                     percent=int(done * 100 / total) if total else None)
    try:
        report_state(phase="downloading", step="downloading the installer")
        info = info or check(VERSION)
        if not info.get("newer"):
            report_state(phase="up_to_date", step=None)
            if not quiet:
                message(f"You have the latest version ({VERSION}).")
            return False
        exe = download_verified(info, STATE / "updates", fetch, progress=progress)
    except Exception as e:  # noqa: BLE001
        report_state(phase="failed", error=" ".join(str(e).split())[:240], failed_phase="downloading", seen=False)
        if not quiet:
            message(f"Couldn't update Gold Intel:\n{e}\n\nYou can download the installer from:\n"
                    f"{(info or {}).get('page') or 'github.com/jjansendev/Gold-Intel-Database/releases'}", warn=True)
        return False
    launch = launch or (lambda cmd: subprocess.Popen(cmd, creationflags=DETACHED if sys.platform == "win32" else 0,
                                                     close_fds=True, cwd=str(STATE)))
    # Silent: no wizard; the installer stops the service, keeps the user's choices, then reopens the app.
    report_state(phase="installing", step="running the installer (Gold Intel closes and reopens)")
    launch([str(exe), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-"])
    return True


def maybe_offer_update(ask=None, checker=None, now=time.time) -> str:
    """On start-up, at most every 6 hours: if a newer release exists, offer it (a 'No' is remembered
    for 3 days per version). Returns what happened, for tests and logs."""
    cfg = load_config()
    if cfg.get("updates") == "off" or VERSION == "dev":
        return "off"
    if now() - cfg.get("update_checked", 0) < UPDATE_EVERY_S:
        return "recent"
    _core()
    from goldintel.update.appupdate import check
    try:
        info = (checker or check)(VERSION)
    except Exception:  # noqa: BLE001 - offline etc.: try again next start
        return "unreachable"
    cfg["update_checked"] = now()
    save_config(cfg)
    if not info.get("newer"):
        return "current"
    declined = cfg.get("update_declined") or {}
    if declined.get("version") == info["latest"] and now() - declined.get("at", 0) < ASK_AGAIN_S:
        return "declined"
    ask = ask or message
    if not ask(f"Gold Intel {info['latest']} is available (you have {VERSION}).\n\nUpdate now? It takes about a "
               "minute; your data and keys are kept and Gold Intel reopens when it's done.", yes_no=True):
        cfg["update_declined"] = {"version": info["latest"], "at": now()}
        save_config(cfg)
        return "declined"
    return "installing" if run_update(info) else "failed"


# ── the window ─────────────────────────────────────────────────────────────
def browsers() -> list[str]:
    pf = [os.environ.get(k) for k in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA")]
    rel = [r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe",
           r"BraveSoftware\Brave-Browser\Application\brave.exe"]
    return [str(Path(b) / r) for r in rel for b in pf if b and (Path(b) / r).is_file()]


def login_url() -> str:
    """A fresh one-time sign-in link (GB-042): the service answers /api/* only to a browser that opened one
    (it sets a session cookie) or to clients holding the install's secret (local-auth.key in STATE)."""
    _core()
    from goldintel.api import localauth
    secret = localauth.read_secret(os.environ.get("GOLDINTEL_DB") or str(STATE / "goldintel.db"))
    return localauth.login_url(secret, PORT) if secret else URL


def open_window() -> None:
    url = login_url()
    for exe in browsers():
        try:
            # Own profile folder = own app window with its own taskbar entry, size and zoom remembered.
            subprocess.Popen([exe, f"--app={url}", f"--user-data-dir={STATE / 'window'}", "--window-size=1440,960",
                              "--no-first-run", "--no-default-browser-check"],
                             creationflags=NO_WINDOW if sys.platform == "win32" else 0)
            return
        except OSError:
            continue
    import webbrowser
    webbrowser.open(url)


def open_app() -> int:
    STATE.mkdir(parents=True, exist_ok=True)
    if maybe_offer_update() == "installing":
        return 0                                         # the installer reopens Gold Intel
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
        from goldintel.api import localauth
        srv = serve(os.environ["GOLDINTEL_DB"], "127.0.0.1", 0)       # any free port
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        signed_in = localauth.bearer_header(localauth.read_secret(os.environ["GOLDINTEL_DB"]) or "")
        for path, must in (("/healthz", b'"ok"'), ("/", b"<html"), ("/app.js", b"route("),
                           ("/api/status", b"{"), ("/api/markets", b"[")):
            try:
                req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=signed_in)
                with urllib.request.urlopen(req, timeout=10) as r:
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
    if argv[:1] == ["--update"]:
        return 0 if run_update() else 1
    if argv[:1] == ["--selftest"]:
        return selftest(argv[1] if len(argv) > 1 else "selftest.json")
    try:
        return open_app()
    except Exception as e:  # noqa: BLE001 - a windowed app must say something instead of vanishing
        message(f"Gold Intel hit an error:\n{e!r}", warn=True)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
