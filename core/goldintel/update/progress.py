"""The one record of what the updater is doing now, for the dashboard's header wheel and the Settings card.

Every phase of a check or an install writes it, for a click ("manual") and for the background checker or
an automatic install ("automatic"):

    idle -> checking -> up_to_date | available                                  (a check)
    checking -> backing_up -> downloading -> installing -> restarting -> done   (an install)
    any of them -> failed (with a short error for the user)

`snapshot()` reports an active phase without progress for STALL_MS as "stalled" (with the phase it stopped
in), so the page never spins forever. Once bound to the database (`bind`, at start-up) the record is kept in
the backup folder's update-state.json, so the restarted app can say "done" (or "failed" after a rollback)
instead of forgetting the update. The Windows launcher writes the same file while it downloads and runs
the installer (`external`: the record is read back from the file).
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path

log = logging.getLogger("goldintel.appupdate")

ACTIVE = ("checking", "backing_up", "downloading", "installing", "restarting")
INSTALL_ACTIVE = ("backing_up", "downloading", "installing", "restarting")
TERMINAL = ("idle", "up_to_date", "available", "done", "failed")
PHASES = ACTIVE + TERMINAL
STALL_MS = 10 * 60_000          # no progress for this long: "stalled" (the self-test times out at 4 min, git at 2)
FILE_NAME = "update-state.json"
ENV_FILE = "GOLDINTEL_UPDATE_STATE_FILE"     # where the Windows launcher reports its download and install


def _now() -> int:
    return int(time.time() * 1000)


def short(msg: object, n: int = 240) -> str:
    """One line a person can read: the last line of a long error, at most n characters."""
    s = " ".join(str(msg or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


class UpdateState:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._rec: dict = {"phase": "idle", "updated_at": _now()}
        self.file: Path | None = None

    # ── persistence ──────────────────────────────────────────────────────
    def bind(self, db_path: str | None, *, current_version=None, pending=None, last_result=None, is_newer=None) -> dict:
        """Start-up: keep the record next to the database and settle what the last process left:
        "restarting" becomes "done" (or "failed" after a rollback) once the new version runs; an install
        cut off half-way says so. `pending()`: an update still waits for its health check (watch_health
        finishes it); `last_result()`: the outcome the start-up guard wrote; `is_newer(a, b)`: the version compare (Windows)."""
        if not db_path or db_path == ":memory:":
            return self.snapshot()
        from ..backup import backup_dir
        with self._lock:
            self.file = backup_dir(db_path) / FILE_NAME
            rec = self._read() or {"phase": "idle", "updated_at": _now()}
            self._rec = rec
            ph = rec.get("phase")
            if ph not in PHASES:
                self._rec = {"phase": "idle", "updated_at": _now()}
            elif ph == "checking" and rec.get("kind") != "install":
                self._rec = {**rec, "phase": "idle", "updated_at": _now()}          # a check cut off: nothing to report
            elif ph in ACTIVE:
                self._settle_after_start(rec, current_version, pending, last_result, is_newer)
            self._write()
            return self.snapshot()

    def _settle_after_start(self, rec, current_version, pending, last_result, is_newer=None) -> None:
        ph = rec["phase"]
        if rec.get("mode") == "windows":
            cur = current_version() if current_version else None
            newer = is_newer or (lambda a, b: a != b)
            if cur and rec.get("version") and not newer(rec["version"], cur):
                self._set("done", to=cur, external=False, percent=None, step=None)
            else:
                self._fail(f"the installer didn't finish; Gold Intel is still on {cur or 'the version you had'}",
                           stage=ph, external=False)
            return
        if ph == "restarting":
            if pending and pending():
                self._set("restarting", step="starting the new version")     # watch_health finishes it
                return
            res = (last_result() if last_result else None) or {}
            if res.get("state") in ("rolled_back", "rollback_failed") and int(res.get("at") or 0) >= int(rec.get("started_at") or 0):
                self._fail("the new version didn't start, so Gold Intel went back to the version you had"
                           + (f" ({short(res.get('reason'), 160)})" if res.get("reason") else ""), stage="restarting")
            else:
                self._set("done", step=None)
            return
        # backing up / downloading / installing when the app stopped: the install never finished
        self._fail("the update was interrupted (Gold Intel stopped while it was "
                   + {"checking": "preparing", "backing_up": "backing up", "downloading": "downloading",
                      "installing": "installing"}.get(ph, ph) + "); you're on the version you had", stage=ph)

    def _read(self) -> dict | None:
        if self.file is None:
            return None
        try:
            d = json.loads(self.file.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else None
        except (OSError, ValueError):
            return None

    def _write(self) -> None:
        if self.file is None:
            return
        try:
            self.file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.file.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._rec), encoding="utf-8")
            os.replace(tmp, self.file)
        except OSError as e:                     # the state is for display: never stop an update for it
            log.debug("update state not saved: %s", e)

    # ── transitions ──────────────────────────────────────────────────────
    def _set(self, phase: str, **kv) -> None:
        now = _now()
        rec = self._rec
        if phase != rec.get("phase"):
            for k in ("percent", "bytes", "total"):
                rec.pop(k, None)
            rec["phase_started_at"] = now
        rec.update(kv)
        for k in [k for k, v in rec.items() if v is None]:
            rec.pop(k)
        rec["phase"], rec["updated_at"] = phase, now
        self._write()

    def _fail(self, error: str, stage: str | None = None, **kv) -> None:
        self._set("failed", error=short(error), failed_phase=stage or self._rec.get("phase"), seen=False,
                  percent=None, step=None, **kv)

    def blocks_check(self, trigger: str) -> bool:
        """A check never replaces an install in progress, and a background check never hides a failed
        install you haven't dismissed (the red header stays until you click it away or retry)."""
        r = self._rec
        if r.get("phase") in INSTALL_ACTIVE or (r.get("kind") == "install" and r.get("phase") == "checking"):
            return True
        return (trigger == "automatic" and r.get("kind") == "install" and r.get("phase") == "failed"
                and not r.get("seen"))

    def check_started(self, trigger: str, mode: str | None = None) -> bool:
        with self._lock:
            if self.blocks_check(trigger):
                return False
            now = _now()
            self._rec = {"kind": "check", "trigger": trigger, "mode": mode, "started_at": now, "phase": "checking"}
            self._set("checking")
            return True

    def check_finished(self, r: dict, trigger: str) -> None:
        with self._lock:
            if self._rec.get("kind") != "check" or self._rec.get("phase") != "checking":
                return
            if r.get("error") and not r.get("newer"):
                self._fail("couldn't check for updates: " + str(r["error"]), stage="checking", trigger=trigger)
            elif r.get("newer"):
                self._set("available", version=r.get("latest") or r.get("target"), behind=r.get("behind"))
            else:
                self._set("up_to_date", version=r.get("latest") or r.get("current"))

    def install_started(self, trigger: str, mode: str, version: str | None = None, *, phase: str = "checking",
                        external: bool = False, **kv) -> None:
        with self._lock:
            now = _now()
            self._rec = {"kind": "install", "trigger": trigger, "mode": mode, "started_at": now,
                         "version": version, "external": external or None, **kv}
            self._set(phase)

    def phase(self, phase: str, **kv) -> None:
        """The next step of the running install (backing_up, downloading, installing, restarting)."""
        with self._lock:
            if phase == "failed":
                self._fail(kv.pop("error", "the update stopped"), **kv)
            elif phase == "done":
                self._set("done", percent=None, step=None, **kv)
            else:
                self._set(phase, **kv)

    def progress(self, percent: float | None = None, bytes_done: int | None = None, total: int | None = None,
                 step: str | None = None) -> None:
        """Download progress (git fetch's "Receiving objects", the installer's bytes): it also counts as a
        sign of life for the stall check. Written to disk only on phase changes."""
        with self._lock:
            r = self._rec
            if percent is not None:
                r["percent"] = max(0, min(100, int(percent)))
            if bytes_done is not None:
                r["bytes"] = int(bytes_done)
            if total:
                r["total"] = int(total)
                if bytes_done is not None and percent is None:
                    r["percent"] = max(0, min(100, int(bytes_done * 100 / total)))
            if step:
                r["step"] = step
            r["updated_at"] = _now()

    def touch(self, step: str | None = None) -> None:
        with self._lock:
            if step:
                self._rec["step"] = step
            self._rec["updated_at"] = _now()

    def mark_seen(self) -> None:
        with self._lock:
            if self._rec.get("phase") in ("failed", "done"):
                self._rec["seen"] = True
                self._write()

    def reset(self) -> None:
        with self._lock:
            self._rec = {"phase": "idle", "updated_at": _now()}
            self.file = None

    # ── what the dashboard reads ─────────────────────────────────────────
    def snapshot(self, now: int | None = None) -> dict:
        with self._lock:
            if self._rec.get("external"):
                disk = self._read()
                if disk and int(disk.get("updated_at") or 0) >= int(self._rec.get("updated_at") or 0):
                    self._rec = disk
            out = dict(self._rec)
        now = now if now is not None else _now()
        out["server_now"] = now
        out.pop("external", None)
        if out.get("phase") in ACTIVE and now - int(out.get("updated_at") or now) > STALL_MS:
            out["stalled_phase"], out["phase"] = out["phase"], "stalled"
            out["stalled_for_s"] = (now - int(out["updated_at"])) // 1000
        out["active"] = out.get("phase") in ACTIVE
        return out


STATE = UpdateState()
