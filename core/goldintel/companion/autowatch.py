"""In-process SavedVariables watcher used by the server (no separate terminal/process).

Finds GoldIntel.lua automatically (or uses GOLDINTEL_SV), imports it whenever WoW rewrites it,
refreshes daily aggregates, and records status in settings so the dashboard can show it.
"""
from __future__ import annotations

import glob
import logging
import os
import sqlite3
import threading
import time
from pathlib import Path

from ..db.repository import SQLiteRepository, now_ms

log = logging.getLogger("goldintel.autowatch")

# Default install locations of the Forever client on macOS and Windows.
WOW_ROOTS = (
    "/Applications/World of Warcraft/_forever_",
    "~/Applications/World of Warcraft/_forever_",
    "/Applications/Games/World of Warcraft/_forever_",
    "C:/Program Files (x86)/World of Warcraft/_forever_",
    "C:/Program Files/World of Warcraft/_forever_",
)


def find_saved_variables(wow_dir: str | None = None) -> str | None:
    """Newest WTF/Account/*/SavedVariables/GoldIntel.lua; if none exists yet, the expected path
    in the first account folder (WoW creates it on the next logout or /reload)."""
    roots = [wow_dir] if wow_dir else [os.path.expanduser(r) for r in WOW_ROOTS]
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        files = glob.glob(os.path.join(root, "WTF", "Account", "*", "SavedVariables", "GoldIntel.lua"))
        if files:
            return max(files, key=os.path.getmtime)
        for acct in sorted(glob.glob(os.path.join(root, "WTF", "Account", "*", "SavedVariables"))):
            return os.path.join(acct, "GoldIntel.lua")
    return None


def all_saved_variables(wow_dir: str | None = None) -> list[str]:
    """Every account's GoldIntel.lua (GI-067: a second account used to be imported only once its file
    became the newest), newest first."""
    roots = [wow_dir] if wow_dir else [os.path.expanduser(r) for r in WOW_ROOTS]
    out: list[str] = []
    for root in roots:
        if root and os.path.isdir(root):
            out += glob.glob(os.path.join(root, "WTF", "Account", "*", "SavedVariables", "GoldIntel.lua"))
    return sorted(set(out), key=os.path.getmtime, reverse=True)


class AutoWatcher:
    def __init__(self, db_path: str, sv_path: str | None = None, wow_dir: str | None = None,
                 interval_s: float = 3.0) -> None:
        self.db_path, self.fixed_path, self.wow_dir = db_path, sv_path, wow_dir
        self.interval_s = interval_s
        self.last_sig: tuple | None = None        # the file checked last (newest account)
        self.sigs: dict[str, tuple] = {}            # every other account's file: its last imported signature
        self.last_error: str | None = None        # database busy/unopenable: the loop backs off
        self.last_file_error: str | None = None   # the file couldn't be imported (not retried until it changes)
        self._stop = threading.Event()
        self.thread: threading.Thread | None = None
        # called with the import report after each successful import (the server: write the in-game
        # file's ack, receipt and request answers now, GB-147); never fails an import
        self.on_import = None
        self.allow_http_lan = False                   # --allow-http-lan for a LAN address (GB-108)
        self.remote: tuple[str, str] | None = None   # (url, token): push the file to a hosted server instead

    def path(self) -> str | None:
        return self.fixed_path or find_saved_variables(self.wow_dir)

    def others(self, main: str | None) -> list[str]:
        """The other accounts' files (none with a fixed path)."""
        if self.fixed_path:
            return []
        return [f for f in all_saved_variables(self.wow_dir) if f != main]

    def check_once(self) -> dict | None:
        """Import the newest file if it changed since the last check, then any other account's file that
        changed (GI-067). Returns the newest file's import report, if any."""
        p = self.path()
        if p and self.last_sig is not None and self.last_sig[0] == p:
            self.sigs[p] = self.last_sig                 # retry() / a caller reset last_sig: honoured
        elif p and self.last_sig is None:
            self.sigs.pop(p, None)
        rep = self._check_tracked(p)
        main_sig = self.last_sig
        for other in self.others(p):
            self._check_tracked(other)
        self.last_sig = main_sig
        return rep

    def _check_tracked(self, p: str | None) -> dict | None:
        """One file, with its own last imported signature (each account's file separately)."""
        self.last_sig = self.sigs.get(p) if p else None
        try:
            return self._check(p)
        finally:
            if p and self.last_sig is not None:
                self.sigs[p] = self.last_sig

    def _check(self, p: str | None) -> dict | None:
        if self.remote:
            return self._push(p)
        # GB-113: nothing changed -> no database connection at all (it was opened every 3 s)
        try:
            if p and os.path.isfile(p):
                st0 = os.stat(p)
                if (p, st0.st_mtime_ns, st0.st_size) == self.last_sig:
                    return None
            elif getattr(self, "_waiting_noted", None) == (p, int(time.monotonic() // 600)):
                return None                                   # "waiting" is refreshed every 10 minutes
        except OSError:
            pass
        repo = None
        sig = None
        try:
            # Opening runs migrations/PRAGMAs and can fail while another job holds the database:
            # inside the try, so the watcher records it and tries again (GI-012).
            repo = SQLiteRepository(self.db_path)
            if not p or not os.path.isfile(p):
                from ..writer import set_status
                set_status(repo, "autowatch", {"path": p, "state": "waiting", "checked_at": now_ms()})   # only on change
                self._waiting_noted = (p, int(time.monotonic() // 600))
                return None
            st = os.stat(p)
            sig = (p, st.st_mtime_ns, st.st_size)
            if sig == self.last_sig:
                return None
            time.sleep(0.5)                                   # let WoW finish writing
            st2 = os.stat(p)
            if (st2.st_mtime_ns, st2.st_size) != (st.st_mtime_ns, st.st_size):
                return None                                   # still being written; next tick
            from ..writer import JOB, after_commit, background
            from .importer import import_export
            data = Path(p).read_bytes()
            with background("addon import", JOB, conn=repo.conn):   # ahead of background jobs, behind your saves
                rep = import_export(repo, data)                    # one transaction; rolled back if it fails
            self.last_sig = sig                               # stored: don't import the same file again
            # rollups, house matching and alerts: after the commit, on the post-commit job thread when the
            # app runs one (coalesced: several saves in a row roll up once), else right here
            after_commit("after addon import", self._after_import(bool(rep.scans_imported)), repo, raise_inline=True)
            self.last_sig = sig
            self.last_error = None
            repo.set_setting("autowatch", {"path": p, "state": "imported", "checked_at": now_ms(),
                                           "imported_at": now_ms()})
            log.info("imported %s: %s scans, %s characters", p, rep.scans_imported, rep.characters)
            if self.on_import is not None:
                try:
                    self.on_import(rep)
                except Exception as exc:  # noqa: BLE001 - the import is stored; the file follows later
                    log.warning("autowatch: after-import hook failed: %s", exc)
            return rep.__dict__
        except sqlite3.OperationalError as e:
            # The database was busy (another job writing): not the file's fault. Try again next tick.
            log.warning("import of %s postponed: %s", p, e)
            self.last_error = str(e)
            try:
                if repo is not None:
                    repo.set_setting("autowatch", {"path": p, "state": "busy", "error": str(e), "checked_at": now_ms()})
            except Exception as exc:  # noqa: BLE001
                log.warning("autowatch: couldn't record the postponed import: %s", exc)
            return None
        except Exception as e:  # noqa: BLE001 - a bad file must not stop the watcher
            log.error("import of %s failed: %s", p, e)
            if repo is None:              # the database itself couldn't be opened: back off and retry
                self.last_error = str(e)
            else:                         # the file is bad: shown in the status, retried when it changes
                self.last_file_error = str(e)
            try:
                if repo is not None:
                    repo.set_setting("autowatch", {"path": p, "state": "error", "error": str(e), "checked_at": now_ms()})
            except Exception as exc:  # noqa: BLE001
                log.warning("autowatch: couldn't record the import error: %s", exc)
            # don't retry the same broken file: the one that was READ (GB-077). Stat-ing it again here took
            # the signature of the file WoW had finished writing meanwhile, so the complete save was
            # never imported until WoW wrote again; a file that changed since is now retried next tick.
            if sig is not None:
                self.last_sig = sig
            return None
        finally:
            if repo is not None:
                try:
                    repo.close()
                except Exception as exc:  # noqa: BLE001
                    log.warning("autowatch: closing the database failed: %s", exc)

    def _push(self, p: str | None) -> dict | None:
        """--remote: send a changed file to the hosted server (same stable-size check and retries)."""
        from .importer import push_export
        if not p or not os.path.isfile(p):
            return None
        try:
            st = os.stat(p)
            sig = (p, st.st_mtime_ns, st.st_size)
            if sig == self.last_sig:
                return None
            time.sleep(0.5)
            st2 = os.stat(p)
            if (st2.st_mtime_ns, st2.st_size) != (st.st_mtime_ns, st.st_size):
                return None
            url, token = self.remote or ("", "")
            res = push_export(url, token, Path(p).read_bytes(),
                              allow_http_lan=self.allow_http_lan)
            self.last_sig = sig
            self.last_error = None
            log.info("pushed %s to %s: %s", p, url, res)
            return res if isinstance(res, dict) else {"result": res}
        except Exception as e:  # noqa: BLE001 - network or server trouble: tried again next tick
            log.warning("push of %s failed: %s", p, e)
            self.last_error = str(e)
            return None

    def _after_import(self, scans: bool):
        db_path = self.db_path

        def job(repo) -> None:
            from .importer import refresh_after_import
            try:
                refresh_after_import(repo)                    # pending batches (+ any left over): heals itself
            except sqlite3.OperationalError as e:
                log.warning("rollups after import postponed: %s", e)
            if scans and repo.one("SELECT 1 FROM market WHERE provisional=1"):
                from ..sources.house_match import match_houses
                match_houses(repo)
            from ..alerts import evaluate_soon
            evaluate_soon(db_path, "addon import")            # deals and undercuts on what just arrived
        return job

    def retry(self) -> dict | None:
        """Import the current file now, even if it failed before."""
        self.last_sig = None
        self.sigs.clear()
        return self.check_once()

    def start(self) -> threading.Thread:
        from .. import supervisor

        def loop(w: "supervisor.Worker") -> None:
            while not self._stop.is_set():
                self.last_error = self.last_file_error = None
                # check_once catches a busy/unopenable database itself: count it as a failure (backs off)
                ok, _ = w.run(self.check_once, check=lambda _r: self.last_error)
                if ok and self.last_file_error:
                    w.soft_error("import failed: " + self.last_file_error)
                self._stop.wait(w.wait_s(self.interval_s))
        # a busy database backs off 3 s, 6 s, 12 s… up to 5 minutes, then keeps trying
        self.thread = supervisor.spawn("autowatch", loop, stop=self._stop, max_backoff_s=300.0)
        return self.thread

    def stop(self) -> None:
        self._stop.set()


def _wow_dir_of(sv_path: str) -> str | None:
    """<WoW>/WTF/Account/<acct>/SavedVariables/GoldIntel.lua -> <WoW>, else None."""
    parts = Path(sv_path).expanduser().resolve().parts
    if len(parts) >= 5 and parts[-2] == "SavedVariables" and parts[-4] == "Account" and parts[-5] == "WTF":
        return str(Path(*parts[:-5]))
    return None


def watch_forever(db_path: str, sv_path: str | None = None, *, interval_s: float = 5.0, once: bool = False,
                  remote: str | None = None, token: str | None = None, wow_dir: str | None = None,
                  allow_http_lan: bool = False) -> AutoWatcher:
    """The one watch loop for `goldintel.cli watch` / start-mac.command (decision 5): the same watcher the
    server runs. A save in the standard WTF layout watches every account's GoldIntel.lua of that WoW
    folder (GI-067), a half-written save is retried when WoW finishes it (GB-077), and a bad file or a
    busy database never stops the loop (EDGE-007). once=True: one check, then return."""
    if sv_path and not wow_dir:
        wow_dir = _wow_dir_of(sv_path)
    w = AutoWatcher(db_path, None if wow_dir else sv_path, wow_dir, interval_s=interval_s)
    if remote:
        w.remote = (remote, token or "")
        w.allow_http_lan = allow_http_lan
    warned = False
    while True:
        w.last_error = w.last_file_error = None
        try:
            w.check_once()
        except Exception as e:  # noqa: BLE001 - never stop watching
            log.error("watch: %s", e)
            w.last_error = str(e)
        p = w.path()
        if (not p or not os.path.isfile(p)) and not warned:
            log.warning("waiting for %s (written when you log out or /reload)", p or "GoldIntel.lua")
            warned = True
        if once:
            return w
        time.sleep(interval_s if not w.last_error else min(60.0, interval_s * 4))
