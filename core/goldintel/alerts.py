"""Deal alerts: after new data arrives, find deals worth telling you about, announce each one once
(dashboard badge, a macOS notification, and optionally a Discord webhook to reach your phone).

Deals:
- BUY signals on the Flipping page (your strategy, never on thin/stale/volatile/falling items),
- your price alerts (watchlist thresholds) on live prices,
- AH listings priced below what a vendor pays (profit >= min_profit),
- vendor items that sell on the AH for more than they cost,
- your own auctions (addon) that someone undercut: once per auction per undercut event.
A deal is announced again only after it disappeared for a day and came back. Checks run as soon as
new data lands (hub sync, local Blizzard sync, addon import), with a 2-minute poll as a fallback.
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading

from .db.repository import SQLiteRepository, now_ms
from .money import format_copper

log = logging.getLogger("goldintel.alerts")
DAY_MS = 86_400_000
DEFAULTS = {"enabled": True, "mac": True, "discord": False, "min_profit": 10_000, "buy_signals": True,
            "vendor_flips": True, "price_alerts": True, "undercuts": True, "market": None}
MAX_AUCTION_MS = 48 * 3_600_000     # longest auction duration: an auction seen longer ago than this has ended


def auction_ends(seen_at: int | None, time_left_s: int | None) -> int:
    """When an auction of yours ends (GB-170): seen_at + its time left, capped at the longest duration; an
    unrecorded time left (0/None) counts as the longest."""
    left = time_left_s * 1000 if time_left_s else MAX_AUCTION_MS
    return (seen_at or 0) + min(max(0, left), MAX_AUCTION_MS)


def settings(repo) -> dict:
    return {**DEFAULTS, **(repo.get_setting("alerts") or {})}


def _add(repo, now, out, key, kind, market, item, title, detail, value) -> None:
    row = repo.one("SELECT created_at FROM deal_alert WHERE alert_key=?", (key,))
    last_seen = repo.get_setting(f"alerts.active.{key}")
    if row and last_seen and now - last_seen < DAY_MS:
        repo.set_setting(f"alerts.active.{key}", now)     # still the same deal: don't announce again
        return
    repo.conn.execute(
        """INSERT INTO deal_alert (alert_key, kind, market_id, item_key, title, detail, value, created_at)
           VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(alert_key) DO UPDATE SET title=excluded.title,
           detail=excluded.detail, value=excluded.value, created_at=excluded.created_at, seen_at=NULL, notified=NULL""",
        (key, kind, market, item, title, detail, value, now))
    repo.set_setting(f"alerts.active.{key}", now)
    out.append({"alert_key": key, "kind": kind, "title": title, "detail": detail, "value": value})


def find_deals(svc, now: int | None = None) -> list[dict]:
    from .flipping.engine import STRATEGIES, check_alerts
    repo = svc.repo
    now = now or svc.clock()
    cfg = settings(repo)
    market = cfg["market"] or svc.default_market()
    if not market:
        return []
    new: list[dict] = []
    if cfg["buy_signals"]:
        st = repo.get_setting("flip_strategy") or "balanced"      # set by the Flipping page (GB-122)
        if st not in STRATEGIES:
            st = "balanced"
        fl = svc.flips(market, st)
        opp_by_key = {o["item_key"]: o for o in fl.get("opportunities", [])}
        for sgl in fl.get("signals", []):
            if sgl.get("signal") == "BUY_NOW" and not sgl.get("demoted"):   # demoted: the Scorecard says it loses
                price = sgl.get("market_value") or 0
                key = f"buy:{market}:{sgl['item_key']}"
                _add(repo, now, new, key, "buy_signal", market, sgl["item_key"],
                     f"BUY {sgl.get('name') or sgl['item_key']} at {format_copper(price)}",
                     (sgl.get("explanation") or "below its usual price")[:300], price)
                if new and new[-1]["alert_key"] == key:      # announced now: keep its rule for the Scorecard
                    from .flipping.scorecard import record
                    record(repo, key, now, sgl.get("rule") or "", opp_by_key.get(sgl["item_key"]))
    if cfg["price_alerts"]:
        for a in check_alerts(repo, svc.h, now):
            nm = (repo.items([int(a["item_key"].split("|")[0])]).get(int(a["item_key"].split("|")[0])) or {}).get("name")
            nm = nm or a["item_key"]
            if a["direction"] == "pct_under_median":
                title = f"{nm} is {a['threshold']}%+ under its 30-day median"
                body = f"now {format_copper(a['value'])}, median {format_copper(a['median_30d'])} ({a['source']})"
            elif a["direction"] == "supply_below":
                title = f"{nm}: only {a['value']} listed (alert under {a['threshold']})"
                body = f"cheapest {format_copper(a['price'])} ({a['source']})"
            else:
                title = f"{nm} is {a['direction']} {format_copper(a['threshold'])}"
                body = f"now {format_copper(a['value'])} ({a['source']})"
            _add(repo, now, new, f"price:{a['alert_id']}:{now // DAY_MS}", "price_alert", a["market_id"], a["item_key"],
                 title, body, a["value"] if a["direction"] != "supply_below" else a.get("price"))
    if cfg["price_alerts"]:
        # margin alerts (alerts_margin.py): a cross-house flip or a craft clearing your floor, on fresh prices only
        from . import alerts_margin
        for a in alerts_margin.evaluate(svc, now):
            what = "cross-house flip" if a["kind"] == "cross" else "craft"
            title = f"{a.get('name') or a['target']}: {what} nets {format_copper(a['value'])}"
            body = (f"floor {format_copper(a['floor'])}; prices {a['age_s'] // 60} min old "
                    f"(estimate after the cut; not a guaranteed profit)")
            _add(repo, now, new, f"margin:{a['alert_id']}:{now // DAY_MS}", "margin_alert", a["market_id"],
                 a["target"] if a["kind"] == "cross" else f"recipe:{a['target']}", title, body, a["value"])
    if cfg.get("undercuts", True):
        undercut_alerts(svc, now, new)
    if cfg["vendor_flips"]:
        vf = svc.vendor_flips_both(market, 50)
        for v in vf["ah_to_vendor"]:
            if v["profit"] >= cfg["min_profit"]:
                _add(repo, now, new, f"tovendor:{market}:{v['item_id']}:{v['cheapest']}", "vendor_flip", market,
                     str(v["item_id"]), f"Vendor flip: {v['name'] or v['item_id']}",
                     f"buy {v['units']} on the AH up to {format_copper(v['max_unit'])}, a vendor pays "
                     f"{format_copper(v['vendor_sell'])} each: +{format_copper(v['profit'])}", v["profit"])
        for v in vf["vendor_to_ah"]:
            if v["profit_per_day"] * 3 >= cfg["min_profit"]:      # ~3 days of realistic sales
                _add(repo, now, new, f"fromvendor:{market}:{v['item_id']}", "vendor_flip", market, str(v["item_id"]),
                     f"Vendor → AH: {v['name'] or v['item_id']}",
                     f"vendor {format_copper(v['vendor_price'])}, AH {format_copper(v['ah_value'])} "
                     f"(+{format_copper(v['profit_per_unit'])} each after cut)", v["profit_per_unit"])
    repo.commit()
    return new


def _auction_key(a: dict) -> str:
    who = f"{a.get('character_id') or a['character']}:{a['house']}"
    return f"{who}:{a['auction_id']}" if a.get("auction_id") else f"{who}:{a['item_id']}:{a['quantity']}:{a['buyout']}"


def undercut_alerts(svc, now: int, out: list[dict]) -> None:
    """Your active auctions (from the addon) that someone now lists cheaper, on the latest data:
    announced once per auction per undercut event. The event ends when the auction is cheapest again
    or gone; being undercut again later is a new event. Undercuts by your own cheaper auctions don't
    count, and auctions that must have ended (seen > 48 h ago, or past their time left) are ignored."""
    repo = svc.repo
    state: dict = repo.get_setting("alerts.undercut_state") or {}
    auctions = [a for a in svc.my_auctions()["auctions"] if a["status"] == "active"]
    mine: dict[tuple, set] = {}
    for a in auctions:
        if a.get("unit"):
            mine.setdefault((a["market_id"], a["item_id"]), set()).add(a["unit"])
    current: dict = {}
    for a in auctions:
        # my_auctions dates the end itself (GB-170: seen_at + time left at the save, capped at 48 h)
        ends = a.get("ends_at") or (a["seen_at"] + (a["time_left_h"] * 3_600_000 if a.get("time_left_h") is not None
                                                      else MAX_AUCTION_MS))
        if not a["undercut"] or ends < now or now - a["seen_at"] > MAX_AUCTION_MS:
            continue
        if a["cheapest"] in mine.get((a["market_id"], a["item_id"]), set()):
            continue                          # the cheaper one is your own auction
        k = _auction_key(a)
        since = state.get(k) or now
        current[k] = since
        if k in state:
            continue                          # same undercut event: announced already
        nm = a.get("name") or f"item {a['item_id']}"
        left = f", ~{a['time_left_h']} h left" if a.get("time_left_h") is not None else ""
        ahead = f"; {a['units_ahead']} unit(s) listed below yours" if a.get("units_ahead") else ""
        _add(repo, now, out, f"undercut:{k}:{since}", "undercut", a["market_id"], str(a["item_id"]),
             f"Undercut: {nm} ({a['character']}, {a['house']})",
             f"yours {format_copper(a['unit'])} each × {a['quantity']}, cheapest now {format_copper(a['cheapest'])} "
             f"(−{format_copper(a['undercut_by'])}){ahead}{left}. Cancel and repost, or let it ride.",
             a["undercut_by"])
    repo.set_setting("alerts.undercut_state", current)


# Alerts timed to data arrival: the hub sync, the local Blizzard sync and addon imports call
# evaluate_soon() as soon as their data has landed, instead of waiting for the 2-minute poll.
# Turned on by DealWatcher.start() (i.e. only when the server runs alerts; GOLDINTEL_ALERTS=0 = off).
ARRIVAL_HOOKS = False
_EVAL_LOCK = threading.Lock()


def _fingerprint(repo) -> tuple:
    fp = repo.one("SELECT (SELECT IFNULL(MAX(batch_id),0) FROM ingest_batch WHERE source!='ahfyi') b, "
                  "(SELECT value FROM user_setting WHERE key='rollup_version') p, "
                  "(SELECT IFNULL(MAX(seen_at),0) FROM own_auction) o")
    return (fp["b"], fp["p"], fp["o"])


def evaluate_now(repo, reason: str, now: int | None = None) -> list[dict]:
    """Find and announce new deals and undercuts on the data that just arrived. Never raises."""
    from .services import Services
    with _EVAL_LOCK:
        try:
            if not settings(repo)["enabled"]:
                return []
            fp = _fingerprint(repo)
            svc = Services(repo, (lambda: now) if now else now_ms)
            deals = find_deals(svc, now)
            if deals:
                notify(repo, deals)
                log.info("alerts (%s): %d new", reason, len(deals))
            repo.set_setting("alerts.last_eval", {"at": now or now_ms(), "reason": reason, "new": len(deals),
                                                  "fp": list(fp)})
            repo.commit()
            return deals
        except Exception as e:  # noqa: BLE001 - alerts must never break an import or a sync
            log.error("alerts after %s failed: %s", reason, e)
            return []


def evaluate_soon(db_path: str, reason: str) -> threading.Thread | None:
    """evaluate_now in the background, on its own connection (callers return straight away)."""
    if not ARRIVAL_HOOKS or db_path == ":memory:":
        return None

    def run() -> None:
        try:
            repo = SQLiteRepository(db_path)
        except Exception as e:  # noqa: BLE001 - the poll (DealWatcher) catches up on the next cycle
            log.warning("alerts after %s skipped: %s", reason, e)
            return
        try:
            evaluate_now(repo, reason)
        finally:
            repo.close()
    t = threading.Thread(target=run, name="goldintel-alerts-now", daemon=True)
    t.start()
    return t


# Windows 10/11 toast via the built-in WinRT API; text comes in through environment variables so
# nothing in a deal title can break out of the script. Shown under PowerShell's app identity.
_WIN_TOAST = r"""
$ErrorActionPreference = 'Stop'
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$t = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
$n = $t.GetElementsByTagName('text')
$n.Item(0).AppendChild($t.CreateTextNode('Gold Intel: ' + $env:GI_TITLE)) | Out-Null
$n.Item(1).AppendChild($t.CreateTextNode($env:GI_BODY)) | Out-Null
$app = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show([Windows.UI.Notifications.ToastNotification]::new($t))
"""


_MAC_NOTIFY = ('on run argv\n'
               'display notification (item 1 of argv) with title "Gold Intel" subtitle (item 2 of argv)\n'
               'end run')


def _ok(result) -> bool:
    """A notification counts as sent only when its program exited 0 (stand-ins in tests return None)."""
    rc = getattr(result, "returncode", 0)
    return rc == 0 or rc is None


def _err(result) -> str:
    from .logsetup import redact
    e = getattr(result, "stderr", "") or ""
    return redact(e.decode("utf-8", "replace") if isinstance(e, bytes) else str(e)).strip()[:200]


def notify(repo, deals: list[dict], *, runner=subprocess.run, poster=None,
           failed: list[str] | None = None) -> list[str]:
    """Send `deals` on every enabled channel; returns the channels that sent. `failed`, if given, gets a
    plain reason for each enabled channel that didn't (the Settings "Send a test" says why, TAB-APPA-014)."""
    cfg = settings(repo)
    if not deals or not cfg["enabled"]:
        return []
    sent: list[str] = []
    failed = [] if failed is None else failed
    head = deals[0]["title"] if len(deals) == 1 else f"{len(deals)} new deals"
    body = deals[0]["detail"] if len(deals) == 1 else "; ".join(d["title"] for d in deals[:4])
    if cfg["mac"] and sys.platform == "darwin":
        # The text goes in as script arguments (argv), never into the script source: nothing to escape, so a
        # cut can't leave a dangling backslash that stops the script compiling (GB-107).
        try:
            r = runner(["/usr/bin/osascript", "-e", _MAC_NOTIFY, (body or "")[:200], (head or "")[:200]],
                       timeout=10, capture_output=True)
            if _ok(r):
                sent.append("mac")
            else:
                log.warning("mac notification failed: osascript exit %s: %s", r.returncode, _err(r))
                failed.append("Desktop notification failed (osascript; see the log)")
        except (OSError, subprocess.SubprocessError) as e:
            log.warning("mac notification failed: %s", e)
            failed.append("Desktop notification failed (osascript; see the log)")
    if cfg["mac"] and sys.platform not in ("darwin", "win32"):
        failed.append("Desktop notifications aren't supported on this system (macOS and Windows only)")
    if cfg["mac"] and sys.platform == "win32":
        try:
            r = runner(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command",
                        _WIN_TOAST], timeout=15, capture_output=True, creationflags=0x08000000,
                       env={**os.environ, "GI_TITLE": head[:120], "GI_BODY": body[:240]})
            if _ok(r):                                  # a failed toast is not recorded as sent (GB-101)
                sent.append("windows")
            else:
                log.warning("windows notification failed: PowerShell exit %s: %s", r.returncode, _err(r))
                failed.append("Desktop notification failed (PowerShell; see the log)")
        except (OSError, subprocess.SubprocessError) as e:
            log.warning("windows notification failed: %s", e)
            failed.append("Desktop notification failed (PowerShell; see the log)")
    hook = os.environ.get("DISCORD_WEBHOOK_URL")
    if cfg["discord"] and hook and hook.startswith("https://discord.com/api/webhooks/"):
        text = "\n".join(f"**{d['title']}** — {d['detail']}" for d in deals[:10])
        try:
            if poster:
                poster(hook, text)
            else:
                from .sources.http import HttpClient
                # allowed_mentions: an item name with @everyone/@here must not ping the channel (GB-153)
                HttpClient(timeout=10, retries=0).request("POST", hook, body=json.dumps(
                    {"content": text[:1900], "username": "Gold Intel", "allowed_mentions": {"parse": []}}).encode(),
                    headers={"content-type": "application/json"})
            sent.append("discord")
        except Exception as e:  # noqa: BLE001
            from .logsetup import redact
            log.warning("discord webhook failed: %s", redact(str(e)))   # never the URL's token (GI-085)
            failed.append("Discord webhook failed (see the log)")
    elif cfg["discord"]:
        failed.append("Discord is on but DISCORD_WEBHOOK_URL isn't set to a Discord webhook")
    for d in deals:
        repo.conn.execute("UPDATE deal_alert SET notified=? WHERE alert_key=?", (",".join(sent), d["alert_key"]))
    repo.commit()
    return sent


class DealWatcher:
    """Checks for deals whenever the data changes (polled every 2 minutes)."""
    def __init__(self, db_path: str, every_s: float = 120) -> None:
        self.db_path, self.every_s = db_path, every_s
        self._last = None

    def start(self) -> threading.Thread:
        global ARRIVAL_HOOKS
        ARRIVAL_HOOKS = True              # syncs and imports now evaluate as soon as their data lands

        from . import supervisor

        def once() -> None:
            repo = SQLiteRepository(self.db_path)       # a busy database fails this cycle, not the thread
            try:
                # fallback for data that arrives some other way (manual import, merges, rollups):
                # skip what an arrival hook already evaluated
                key = _fingerprint(repo)
                done = tuple((repo.get_setting("alerts.last_eval") or {}).get("fp") or ())
                if key != self._last and key != done and settings(repo)["enabled"]:
                    self._last = key
                    evaluate_now(repo, "new data (poll)")
                self._last = key
            finally:
                repo.close()

        def loop(w: "supervisor.Worker") -> None:
            import time
            time.sleep(90)
            while True:
                w.run(once)
                w.sleep(self.every_s)

        return supervisor.spawn("alerts", loop)
