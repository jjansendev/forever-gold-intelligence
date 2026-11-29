"""API keys and credentials, entered once in the dashboard and kept out of the repo and the database.

On macOS they go in the login Keychain (service "GoldIntel", one item per key) using Apple's
`security` tool, so they survive updates, reinstalls and moving the repo. Elsewhere they are
written to the private settings file (GOLDINTEL_ENV_FILE, permissions 600).

Values are never returned by the API: only whether a key is set, where it lives, and (for the
non-secret client id) the last 4 characters.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from . import atomicfile

SERVICE = "GoldIntel"
SECURITY = "/usr/bin/security"

# key -> (label, is_secret)
KEYS: dict[str, tuple[str, bool]] = {
    "BLIZZARD_CLIENT_ID": ("Blizzard API client ID", False),
    "BLIZZARD_CLIENT_SECRET": ("Blizzard API client secret", True),
    "EVERLOOT_API_KEY": ("Everloot API key", True),
    "ANTHROPIC_API_KEY": ("Anthropic (Claude) API key", True),
    "OPENAI_API_KEY": ("OpenAI-compatible API key", True),
    "YOUTUBE_API_KEY": ("YouTube Data API key (guide search)", True),
    "DISCORD_WEBHOOK_URL": ("Discord webhook URL (deal alerts to your phone)", True),
}


def _keychain() -> bool:
    return sys.platform == "darwin" and os.path.exists(SECURITY) and os.environ.get("GOLDINTEL_NO_KEYCHAIN") != "1"


def _run(*args: str, input_: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([SECURITY, *args], capture_output=True, text=True, timeout=10, input=input_)


def keychain_get(name: str) -> str | None:
    if not _keychain():
        return None
    r = _run("find-generic-password", "-s", SERVICE, "-a", name, "-w")
    return r.stdout.rstrip("\n") if r.returncode == 0 and r.stdout.strip() else None


def keychain_set(name: str, value: str, run=None, get=None) -> None:
    """Save one key in the login Keychain without putting the value on a command line, where any local
    user could read it with `ps` (GI-085): `security -i` reads the command from stdin, and the value goes
    as hex (-X), so no quoting can break it. The value is read back to confirm. `security -w` prints a value
    with non-ASCII bytes as hex, so that form counts as a match too (GB-151). There is no fallback to the
    argument form any more: a save that can't be confirmed fails with a message instead."""
    run, get = run or _run, get or keychain_get
    label = f"Gold Intel: {KEYS[name][0]}".replace('"', "'")
    hexv = value.encode("utf-8").hex()
    cmd = f'add-generic-password -U -s {SERVICE} -a {name} -l "{label}" -X {hexv}\n'
    r = run("-i", input_=cmd)
    got = get(name) if r.returncode == 0 else None
    if got is not None and (got == value or got.strip().lower() == hexv):
        return
    import logging
    logging.getLogger("goldintel.secrets").warning("Keychain: %s could not be saved and confirmed", name)
    raise RuntimeError("the Keychain did not confirm the save"
                       + (f": {(r.stderr or '').strip()[:200]}" if r.returncode != 0 else
                          " (it may have asked for permission: try again, or put the key in settings.env)"))


def _env_file() -> Path | None:
    p = os.environ.get("GOLDINTEL_ENV_FILE")
    return Path(p) if p else None


def _env_file_value(name: str) -> str | None:
    f = _env_file()
    if not f or not f.is_file():
        return None
    for line in f.read_text(encoding="utf-8").splitlines():
        k, sep, v = line.strip().partition("=")
        if sep and k.strip() == name and not line.lstrip().startswith("#"):
            return v.strip().strip('"').strip("'") or None
    return None


def _write_env_file(name: str, value: str | None) -> None:
    f = _env_file()
    if not f:
        raise RuntimeError("no private settings file configured (GOLDINTEL_ENV_FILE)")
    lines = f.read_text(encoding="utf-8").splitlines() if f.is_file() else []
    out, done = [], False
    for line in lines:
        k = line.strip().lstrip("#").partition("=")[0].strip()
        if k == name:
            if value and not done:
                out.append(f"{name}={value}")
                done = True
            continue                     # drop old (and commented) copies
        out.append(line)
    if value and not done:
        out.append(f"{name}={value}")
    f.parent.mkdir(parents=True, exist_ok=True)
    write_private(f, "\n".join(out) + "\n")


def write_private(path: Path, text: str) -> None:
    """Replace `path` atomically with a file that is private (600) from its first byte (GI-085): a temp
    file in the same folder, created 600, flushed to disk, then renamed over the old one. A crash leaves
    either the old file or the new one, never half of it, and the keys are never world-readable."""
    import tempfile
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        if hasattr(os, "fchmod"):
            os.fchmod(fd, 0o600)               # mkstemp already makes it 600; be explicit
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        atomicfile.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def load_into_env() -> int:
    """At startup: fill missing environment variables from the Keychain."""
    n = 0
    for name in KEYS:
        if not os.environ.get(name):
            v = keychain_get(name)
            if v:
                os.environ[name] = v
                n += 1
    return n


def status() -> dict:
    out = {}
    for name, (label, secret) in KEYS.items():
        v = os.environ.get(name)
        if keychain_get(name):
            src = "Keychain"
        elif _env_file_value(name):
            src = "settings.env"
        else:
            src = "environment" if v else None
        out[name] = {"label": label, "set": bool(v), "source": src,
                     "hint": (v[-4:] if v and not secret and len(v) > 8 else None)}
    return {"keys": out, "store": "macOS Keychain" if _keychain() else "settings.env"}


def save(name: str, value: str | None) -> dict:
    if name not in KEYS:
        raise ValueError(f"unknown key {name}")
    value = (value or "").strip() or None
    if value is not None and (len(value) > 512 or any(c in value for c in "\r\n\0")):
        raise ValueError("value looks invalid")
    if _keychain():
        if value:
            keychain_set(name, value)
        else:
            _run("delete-generic-password", "-s", SERVICE, "-a", name)
        if _env_file_value(name) is not None:
            _write_env_file(name, None)  # one place only: the Keychain
    else:
        _write_env_file(name, value)
    if value:
        os.environ[name] = value
    else:
        os.environ.pop(name, None)
    return status()["keys"][name]
