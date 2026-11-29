"""Logging for every entry point (GI-079): timestamps, rotation, and redaction of secrets and personal paths.

configure() is called once by the CLI (and so by the Mac service and the Windows launcher):
  * every line starts with the local time: ``2026-11-28 14:03:12,345 INFO goldintel.server: ...``;
  * with GOLDINTEL_LOG_FILE set (the Mac LaunchAgent sets it to ~/Library/Logs/GoldIntel/server.log) the
    log goes to that file through a RotatingFileHandler: GOLDINTEL_LOG_MAX_MB (default 2) per file,
    GOLDINTEL_LOG_KEEP (default 5) old files (server.log.1 ... .5), created with permissions 600;
  * an older Mac install whose LaunchAgent still points stdout/stderr at server.log is detected (stderr
    is that very file) and moved onto the same rotating handler, so it stops growing without a reinstall;
    stdout/stderr (tracebacks of crashes before logging starts, prints) then go to console.log beside it,
    which is cut short at start when it is over the same size limit;
  * when a handler is already installed (the Windows launcher's RotatingFileHandler) only the redacting
    formatter is put on it.

Redaction (GI-085, GI-086) happens on the formatted line, tracebacks included: the values of the API keys
and tokens in the environment, Discord webhook tokens, ``Bearer``/``token=``/``key=`` credentials, the user's
home folder (shown as ``~``) and WoW account folder names (``WTF/Account/***``).
"""
from __future__ import annotations

import logging
import os
import re
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
SECRET_ENV = ("BLIZZARD_CLIENT_SECRET", "EVERLOOT_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "YOUTUBE_API_KEY",
              "DISCORD_WEBHOOK_URL", "GOLDINTEL_API_TOKEN", "GH_TOKEN", "GITHUB_TOKEN", "DATA_REPO_TOKEN")
_PATTERNS = (
    (re.compile(r"(discord(?:app)?\.com/api/webhooks/)[^\s\"'<>]+", re.I), r"\1***"),
    (re.compile(r"(\bBearer\s+)[A-Za-z0-9._~+/=-]{6,}", re.I), r"\1***"),
    (re.compile(r"([?&](?:access_token|token|key|api_key|apikey|client_secret|secret|password)=)[^&\s\"'<>]+", re.I),
     r"\1***"),
    (re.compile(r"((?:x-api-key|authorization)[\"']?\s*[:=]\s*[\"']?)[^\s\"',}]{6,}", re.I), r"\1***"),
    (re.compile(r"(WTF[\\/]+Account[\\/]+)[^\\/\s\"']+", re.I), r"\1***"),
)


def _home_variants() -> list[str]:
    out = []
    for h in (os.environ.get("HOME"), os.environ.get("USERPROFILE"), str(Path.home())):
        if h and len(h) > 3 and h not in out:
            out.append(h)
    return sorted(out, key=len, reverse=True)


def redact(text: str) -> str:
    """Mask secrets and personal paths in one log line (or any text bound for a log)."""
    if not text:
        return text
    for name in SECRET_ENV:
        v = os.environ.get(name)
        if v and len(v) >= 6 and v in text:
            text = text.replace(v, "***")
    for pat, rep in _PATTERNS:
        text = pat.sub(rep, text)
    for h in _home_variants():
        text = text.replace(h, "~")
    return text


class RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


def _max_bytes() -> int:
    try:
        return max(64_000, int(float(os.environ.get("GOLDINTEL_LOG_MAX_MB", "2")) * 1_000_000))
    except ValueError:
        return 2_000_000


def _keep() -> int:
    try:
        return max(1, int(os.environ.get("GOLDINTEL_LOG_KEEP", "5")))
    except ValueError:
        return 5


class PrivateRotatingFileHandler(RotatingFileHandler):
    """RotatingFileHandler whose files are created with permissions 600 (logs can name items, characters
    and amounts)."""

    def _open(self):
        if not os.path.exists(self.baseFilename):
            os.close(os.open(self.baseFilename, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600))
        stream = super()._open()
        try:
            os.chmod(self.baseFilename, 0o600)
        except OSError:
            pass
        return stream


def _mac_launchd_log() -> Path | None:
    """The server.log an older LaunchAgent sends stderr to, when stderr is exactly that file."""
    p = Path.home() / "Library" / "Logs" / "GoldIntel" / "server.log"
    try:
        return p if p.is_file() and os.path.samestat(os.fstat(2), p.stat()) else None
    except (OSError, ValueError):
        return None


def _trim(path: Path, limit: int) -> None:
    try:
        if path.is_file() and path.stat().st_size > limit:
            os.replace(path, path.with_name(path.name + ".1"))
    except OSError:
        pass


def _redirect_std(console: Path) -> None:
    """Point fds 1 and 2 at console.log so the rotating handler is the only writer of the log file."""
    _trim(console, _max_bytes())
    fd = os.open(console, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    for std in (1, 2):
        os.dup2(fd, std)
    os.close(fd)


def scrub_old_logs(folder: Path) -> int:
    """At start (GB-103): rewrite log lines written before redaction existed (server.log and its rotations,
    console.log) with the same redaction, so old lines stop naming the WoW account folder or the home
    folder. Files already clean are left alone. Returns the files rewritten."""
    n = 0
    try:
        files = [f for f in folder.iterdir() if f.is_file() and f.name.startswith(("server.log", "console.log"))]
    except OSError:
        return 0
    for f in files:
        try:
            old = f.read_text(encoding="utf-8", errors="replace")
            new = "".join(redact(line) for line in old.splitlines(keepends=True))
            if new != old:
                # in place, not by rename: launchd and our own stdout/stderr keep console.log open
                with open(f, "r+", encoding="utf-8", errors="replace") as out:
                    out.write(new)
                    out.truncate()
                n += 1
        except OSError:
            continue
    return n


def _redacting_hooks() -> None:
    """Uncaught exceptions (main thread or any thread) print to stderr, which the Mac service sends to
    console.log: print them redacted (GB-103)."""
    import threading
    import traceback

    def _print(et, ev, tb) -> None:
        try:
            sys.stderr.write(redact("".join(traceback.format_exception(et, ev, tb))))
        except (OSError, ValueError, AttributeError):    # stderr closed or gone: nothing to report to
            pass

    sys.excepthook = _print

    def _thread_hook(args) -> None:
        if args.exc_type is SystemExit:
            return
        name = getattr(args.thread, "name", "?")
        try:
            sys.stderr.write(f"Exception in thread {name}:\n")
        except (OSError, ValueError, AttributeError):
            pass
        _print(args.exc_type, args.exc_value, args.exc_traceback)

    threading.excepthook = _thread_hook


def configure(level: int = logging.INFO, log_file: str | None = None) -> logging.Handler | None:
    """Set up logging once. Returns the handler it added, None when one was already there."""
    _redacting_hooks()
    root = logging.getLogger()
    ours = [h for h in root.handlers if not type(h).__module__.startswith("_pytest")]   # not pytest's capture
    if ours:                                            # set up by the Windows launcher
        for h in ours:
            fmt = h.formatter._fmt if h.formatter is not None and h.formatter._fmt else FORMAT
            h.setFormatter(RedactingFormatter(fmt))
        if root.level == logging.WARNING:
            root.setLevel(level)
        return None
    path = log_file or os.environ.get("GOLDINTEL_LOG_FILE") or None
    std_is_log = False
    if not path and sys.platform == "darwin":
        legacy = _mac_launchd_log()
        if legacy is not None:
            path, std_is_log = str(legacy), True
    handler: logging.Handler
    if path:
        p = Path(path).expanduser()
        p.parent.mkdir(parents=True, exist_ok=True)
        try:
            std_is_log = std_is_log or os.path.samestat(os.fstat(2), p.stat())
        except (OSError, ValueError):
            pass
        if std_is_log:
            _redirect_std(p.with_name("console.log"))
        scrub_old_logs(p.parent)
        handler = PrivateRotatingFileHandler(p, maxBytes=_max_bytes(), backupCount=_keep(), encoding="utf-8")
    else:
        handler = logging.StreamHandler()
    handler.setFormatter(RedactingFormatter(FORMAT))
    root.addHandler(handler)
    root.setLevel(level)
    return handler
