"""Deal alerts: after new data arrives, find deals worth telling you about, announce each one once
(dashboard badge, a macOS notification, and optionally a Discord webhook to reach your phone).

Deals:
- BUY signals on the Flipping page (your strategy, never on thin/stale/volatile/falling items),
- your price alerts (watchlist thresholds) on live prices,
- AH listings priced below what a vendor pays (profit >= min_profit),
- vendor items that sell on the AH for more than they cost.
A deal is announced again only after it disappeared for a day and came back.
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
            "vendor_flips": True, "price_alerts": True, "market": None}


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
    from .flipping.engine import check_alerts
    repo = svc.repo
    now = now or svc.clock()
    cfg = settings(repo)
    market = cfg["market"] or svc.default_market()
    if not market:
        return []
    new: list[dict] = []
    if cfg["buy_signals"]:
        st = repo.get_setting("flip_strategy") or "balanced"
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


def notify(repo, deals: list[dict], *, runner=subprocess.run, poster=None) -> list[str]:
    cfg = settings(repo)
    if not deals or not cfg["enabled"]:
        return []
    sent = []
    head = deals[0]["title"] if len(deals) == 1 else f"{len(deals)} new deals"
    body = deals[0]["detail"] if len(deals) == 1 else "; ".join(d["title"] for d in deals[:4])
    if cfg["mac"] and sys.platform == "darwin":
        esc = lambda t: (t or "").replace("\\", "\\\\").replace('"', '\\"')[:200]  # noqa: E731
        try:
            runner(["/usr/bin/osascript", "-e", f'display notification "{esc(body)}" with title "Gold Intel" '
                                              f'subtitle "{esc(head)}"'], timeout=10, capture_output=True)
            sent.append("mac")
        except (OSError, subprocess.SubprocessError) as e:
            log.warning("mac notification failed: %s", e)
    if cfg["mac"] and sys.platform == "win32":
        try:
            runner(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command",
                    _WIN_TOAST], timeout=15, capture_output=True, creationflags=0x08000000,
                   env={**os.environ, "GI_TITLE": head[:120], "GI_BODY": body[:240]})
            sent.append("windows")
        except (OSError, subprocess.SubprocessError) as e:
            log.warning("windows notification failed: %s", e)
    hook = os.environ.get("DISCORD_WEBHOOK_URL")
    if cfg["discord"] and hook and hook.startswith("https://discord.com/api/webhooks/"):
        text = "\n".join(f"**{d['title']}** — {d['detail']}" for d in deals[:10])
        try:
            if poster:
                poster(hook, text)
            else:
                from .sources.http import HttpClient
                HttpClient(timeout=10, retries=0).request("POST", hook, body=json.dumps(
                    {"content": text[:1900], "username": "Gold Intel"}).encode(),
                    headers={"content-type": "application/json"})
            sent.append("discord")
        except Exception as e:  # noqa: BLE001
            log.warning("discord webhook failed: %s", e)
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
        def loop() -> None:
            import time
            from .services import Services
            time.sleep(90)
            while True:
                repo = SQLiteRepository(self.db_path)
                try:
                    fp = repo.one("SELECT (SELECT IFNULL(MAX(batch_id),0) FROM ingest_batch WHERE source!='ahfyi') b, "
                                  "(SELECT value FROM user_setting WHERE key='rollup_version') p")
                    key = (fp["b"], fp["p"])
                    if key != self._last and settings(repo)["enabled"]:
                        self._last = key
                        deals = find_deals(Services(repo))
                        if deals:
                            notify(repo, deals)
                            log.info("alerts: %d new deal(s)", len(deals))
                except Exception as e:  # noqa: BLE001
                    log.error("deal watcher failed: %s", e)
                finally:
                    repo.close()
                time.sleep(self.every_s)

        t = threading.Thread(target=loop, name="goldintel-alerts", daemon=True)
        t.start()
        return t
