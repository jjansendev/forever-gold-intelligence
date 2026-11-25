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
            r = check(current_version())
        except Exception as e:  # noqa: BLE001 - offline, rate limited, no releases yet
            r = {"current": current_version(), "newer": False, "error": str(e)[:200]}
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
