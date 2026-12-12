"""The cache warmer (moved from api/server.py, GI-057)."""
from __future__ import annotations

import logging
import threading
import time
from typing import TYPE_CHECKING

from .. import supervisor

if TYPE_CHECKING:
    from ..api.server import App

log = logging.getLogger("goldintel.api")


class CacheWarmer:
    """Keeps the heavy pages ready: whenever the data changes (new snapshot, scan, rollup) or a
    cached page is about to expire, recompute the pages the dashboard asked for recently, so
    opening them is instant. Starts with Overview and Flipping for the default market.

    It stays out of your way (GI-052): pokes are debounced (a burst of saves or imports -> one run,
    DEBOUNCE_S after the last one, at most MAX_DELAY_S later), it starts a page only once the
    dashboard has been quiet for QUIET_S, and while a request is running its database queries pause
    (a progress handler on its own connection sleeps, which hands the CPU and the GIL to the request).
    The pages themselves are built in a separate low-priority process when possible (api/warmproc.py):
    a build on a thread here slowed every request through the interpreter lock."""

    DEBOUNCE_S = 3.0
    MAX_DELAY_S = 30.0
    QUIET_S = 0.2
    MAX_YIELD_S = 60.0                  # a page waits at most this long for a busy dashboard
    MAX_PAGES = 6                       # the most recent pages only (GB-049: up to 12 were rebuilt per batch), but
    #                                     every page seeded on a fresh start (seed)
    RECENT_S = 30 * 60                  # ... that the dashboard asked for in the last half hour
    # New price data must have SETTLED before pages are rebuilt for it (GB-049: every batch of a catch-up
    # started a rebuild of every recent page, ~half a core after a restart): no new batch or rollup for
    # SETTLE_S, or MAX_SETTLE_S after the first unsettled change at the latest. A save of yours changes no
    # data, so it is rebuilt as soon as the dashboard is quiet.
    SETTLE_S = 60.0
    BACKLOG_DEFER = 2                  # writers queued at once: a catch-up is running, so the pre-build waits...
    BACKLOG_MAX_DEFER_S = 2 * 3600.0   # ...but never longer than this since its last run
    MAX_SETTLE_S = 600.0

    def __init__(self, app: "App", every_s: float = 10.0) -> None:
        self.app, self.every_s = app, every_s
        self._wake = threading.Event()
        self._poked_at = 0.0
        self._first_poke = 0.0
        self.yielded_s = 0.0            # time spent waiting for the dashboard (shown in /api/perf)

    def _data_key(self, s):
        r = s.repo.one("SELECT (SELECT IFNULL(MAX(batch_id),0) FROM ingest_batch WHERE source!='ahfyi') b, "
                       "(SELECT value FROM user_setting WHERE key='rollup_version') v")
        return (r["b"], r["v"]) if r else None

    def settled(self, s, now: float | None = None) -> bool:
        """Whether the price data has been still for SETTLE_S (or has been changing for MAX_SETTLE_S)."""
        now = time.monotonic() if now is None else now
        key = self._data_key(s)
        last = getattr(self, "_data_seen", None)
        if last is None:                                 # first look (a fresh start): build at once
            self._data_seen, self._data_changed, self._unsettled_since = key, now - self.SETTLE_S, None
            return True
        if key != last:
            self._data_seen, self._data_changed = key, now
            if self._unsettled_since is None:
                self._unsettled_since = now
        if now - self._data_changed >= self.SETTLE_S or (
                self._unsettled_since is not None and now - self._unsettled_since >= self.MAX_SETTLE_S):
            self._unsettled_since = None
            return True
        return False

    def poke(self) -> None:
        now = time.monotonic()
        if not self._wake.is_set():
            self._first_poke = now
        self._poked_at = now
        self._wake.set()

    def _debounce(self) -> None:
        """After a poke: wait until DEBOUNCE_S have passed without another one (MAX_DELAY_S at most)."""
        while True:
            now = time.monotonic()
            quiet = now - self._poked_at
            if quiet >= self.DEBOUNCE_S or now - self._first_poke >= self.MAX_DELAY_S:
                return
            time.sleep(min(self.DEBOUNCE_S - quiet, 0.5) + 0.01)

    def _wait_quiet(self) -> None:
        t0 = time.monotonic()
        while self.app.quiet_for() < self.QUIET_S and time.monotonic() - t0 < self.MAX_YIELD_S:
            time.sleep(0.05)
        self.yielded_s += time.monotonic() - t0

    def _yield_handler(self):
        """sqlite progress handler for the warmer's connection: while a dashboard request runs, sleep in
        short steps (the request gets the CPU and the GIL), for at most MAX_YIELD_S per page."""
        state: dict = {"t0": time.monotonic()}

        def handler() -> int:
            c = state.get("conn")
            if c is not None and c.in_transaction:
                return 0                 # never sleep holding SQLite's write lock (a save of yours may wait for it)
            if self.app.busy() and time.monotonic() - state["t0"] < self.MAX_YIELD_S:
                t = time.monotonic()
                while self.app.busy() and time.monotonic() - t < 1.0:
                    time.sleep(0.005)
                self.yielded_s += time.monotonic() - t
            return 0
        return state, handler

    def seed(self, s) -> int:
        """On a fresh start (no page asked for yet): queue the default pages of the default market. Returns how many
        were queued (run_once builds at least that many in that run, even past MAX_PAGES)."""
        m = s.default_market()
        if not m or self.app._recent:
            return 0
        # inserted oldest first; the newest is built first, so the Best actions panel comes last and reuses the
        # memoised Flipping, Crafting and Neutral/Faction results the pages before it built (P-3)
        pages = [
            # Opportunities' Best actions panel with the default preferences, as the dashboard asks for it
            # (web/app.js bestActionsPanel: market and n=5; a blank capital is not sent): 9-15 s cold on a real house
            ("/api/opportunities/best", {"market": m, "n": "5"}),
            ("/api/opportunities", {"market": m}),
            ("/api/overview", {"market": m}), ("/api/flips", {"market": m, "strategy": "balanced"}),
            ("/api/briefing", {"market": m}), ("/api/cross-ah", {"market": m, "min_roi": "0.15"}),
            # Intel's shortage watch: ~11 s cold on a big house (TAB-APPA-016)
            ("/api/signals/shortage", {"market": m})]
        with self.app._lock:
            for path, q in pages:
                self.app._recent[(path, tuple(sorted(q.items())))] = (path, q)
        return len(pages)

    def prebuild(self, s, state: dict | None = None) -> dict | None:
        """The background pre-build after new data (workers/prebuild.py): the board build that Opportunities and
        Best actions share, and the kept Flipping / movers / Crafting / Neutral ⇄ Faction results Overview and
        Flipping read on a cold visit. In its own low-priority process when the app runs a warm process, else here
        (yielding to requests). A result only past its hour (no new data) is rebuilt only when the dashboard was used
        in the last RECENT_S (or on the first run after a start). Never raises: a failure leaves the pages building
        as before, and shows in the warmer's status."""
        from ..services import fusion_shadow
        from . import cache_changed, prebuild
        try:
            # Not while imports are queued for the database (a catch-up after the app was off): the pre-build reads
            # every item of a house and competed with them (0.26.0: one run took 99 min and slowed every import).
            # The Desk answers meanwhile from its time budget; once the queue drains, the next pass builds.
            from ..writer import WRITER
            backlog = len(WRITER.waiting_threads())
            last = getattr(self, "_prebuild_at", 0.0)
            if backlog >= self.BACKLOG_DEFER and time.monotonic() - last < self.BACKLOG_MAX_DEFER_S:
                log.info("pre-build deferred: %d writers queued for the database", backlog)
                return None
            self._prebuild_at = time.monotonic()
            recent = not getattr(self, "_prebuilt_once", False) or self.app.quiet_for() < self.RECENT_S
            houses = prebuild.due(s, refresh_expired=recent)
            # the sales-rate fusion SHADOW runs the Scorecard asked for (or every pre-built house with the
            # demand.fusion_shadow setting on): services/fusion_shadow.py; they change no live number
            fusion = fusion_shadow.due(s, int(s.clock()), markets=prebuild.markets)
            if not houses and not fusion:
                return None
            self._prebuilt_once = True
            path = getattr(self.app, "db_path", None)
            if self.app.warm_process is not None and path and path != ":memory:":
                out = prebuild.run_child(path, houses, refresh_expired=recent, fusion=fusion)
            else:
                self._wait_quiet()
                if state is not None:
                    state["t0"] = time.monotonic()
                out = prebuild.run(s, houses, refresh_expired=recent, fusion=fusion)
            if fusion_shadow.after_build((out or {}).get("fusion")) and fusion_shadow.enabled(s.repo):
                cache_changed()        # the item pages' attached `fused` (setting on) is rebuilt from the new run
            log.info("pre-built %s", out)
            return out
        except Exception as e:  # noqa: BLE001 - the pages still build on a visit
            self.failures = getattr(self, "failures", 0) + 1
            log.warning("pre-build failed: %s", e)
            w = supervisor.get("warmer")
            if w is not None:
                w.soft_error(f"pre-building after new data failed ({self.failures} so far): {e}")
            return None

    def run_once(self) -> int:
        s = self.app.services()
        seeded = self.seed(s)
        n = 0
        wp = self.app.warm_process
        state, handler = self._yield_handler()
        conn = getattr(s.repo, "conn", None)
        state["conn"] = conn
        if conn is not None and wp is None:
            conn.set_progress_handler(handler, 20_000)
        try:
            self.prebuild(s, state)                      # first: the pages below then read what it kept
            fp = self.app._fingerprint(s)
            with self.app._lock:
                t_now = time.monotonic()                 # pages asked for recently (seeded ones count as now)
                todo = [(k, v) for k, v in self.app._recent.items()
                        if t_now - self.app._recent_at.get(k, t_now) <= self.RECENT_S]
            # the most recent; on a fresh start every seeded page (7, one more than MAX_PAGES)
            for key, (path, q) in list(reversed(todo))[:max(self.MAX_PAGES, seeded)]:
                if self.app.is_warm(key, fp):
                    continue
                try:
                    if wp is not None:       # in the child process: nothing here competes with requests
                        self.app._cached(s, path, dict(q), lambda p=path, qq=dict(q): wp.build(p, qq), True)
                    else:
                        self._wait_quiet()
                        state["t0"] = time.monotonic()
                        self.app.dispatch("GET", path, q, b"", warming=True)
                    n += 1
                except Exception as e:  # noqa: BLE001 - a page that errors is just not pre-built
                    # shown, not hidden at DEBUG (GI-099): the log and the warmer's status (/api/status workers)
                    self.failures = getattr(self, "failures", 0) + 1
                    log.warning("warm %s failed: %s", path, e)
                    w = supervisor.get("warmer")
                    if w is not None:
                        w.soft_error(f"pre-building {path} failed ({self.failures} so far): {e}")
        finally:
            if conn is not None and wp is None:
                conn.set_progress_handler(None, 0)
        return n

    def start(self) -> threading.Thread:
        def once() -> None:
            t = time.monotonic()
            y0 = self.yielded_s
            if not self.settled(self.app.services()):
                return                                   # new data is still arriving: wait (GB-049)
            n = self.run_once()
            if n:
                log.info("pre-built %s page(s) in %.1fs (%.1fs of it waiting for the dashboard)", n,
                         time.monotonic() - t, self.yielded_s - y0)

        def loop(w) -> None:
            self.app.local.keep_conn = True          # one long-lived connection for this thread
            time.sleep(3)
            while True:
                w.run(once)
                woke = w.sleep(self.every_s, self._wake)
                if woke:
                    self._debounce()
                self._wake.clear()
                if self.app.warm_process is not None:
                    self.app.warm_process.close_if_idle()      # its memory back after 10 idle minutes

        return supervisor.spawn("warmer", loop)
