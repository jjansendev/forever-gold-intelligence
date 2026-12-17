"""Command line: python -m goldintel.cli <command> [options]

  import-sv   <GoldIntel.lua>          import an addon SavedVariables export
  watch       <GoldIntel.lua> [--remote https://host]   re-import (or push) whenever WoW rewrites the file
  open-dashboard [--print]  open the local dashboard with a fresh one-time sign-in link
  import-obs  <file> --format csv|json|blizzard_api|ahfyi --market M [--observed-at MS]
  sync-blizzard [--region us] [--ruleset pvp]       needs BLIZZARD_CLIENT_ID/SECRET
  sync-hub [--repo owner/name]                       hourly Blizzard snapshots from the shared data repo, no keys
  sync-items  [--limit 500]            item names/quality for unnamed auctioned items (Blizzard)
  sync-ahfyi  --items 2589,2592 [--market forever.pvp.horde.us]
  sync-everloot                         drops, vendors and positions (CC BY-SA 4.0)
  rollup      [--days 2]               rebuild daily aggregates
  serve       [--host 127.0.0.1] [--port 8765]
  selftest                              check this code: imports, the database (read-only), a server on a spare port
  backup      [--reason manual]         write a database backup now (rotating; see goldintel/backup.py)
  archive-restore <raw-YYYY-MM.csv.gz> [--db DB]   put archived raw listings of your scans back (db/archive.py)
All commands take --db (default $GOLDINTEL_DB or goldintel.db).
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import sys
from pathlib import Path

from .db.repository import SQLiteRepository, now_ms
from .services import Services


def load_env_file(path: str | None) -> int:
    """Load KEY=VALUE lines (e.g. Blizzard credentials) from a private file without overriding
    variables already set. Used by the macOS background service. Returns the number loaded."""
    if not path or not os.path.isfile(path):
        return 0
    n = 0
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if k.replace("_", "").isalnum() and v and k not in os.environ:
            os.environ[k] = v
            n += 1
    return n


def archive_restore(db: str, file: str) -> int:
    """`archive-restore <file>`: the archived rows back into the database (db/archive.restore; idempotent)."""
    from .db import archive
    if not os.path.isfile(file):
        print(f"no such file: {file}", file=sys.stderr)
        return 2
    repo = SQLiteRepository(db)
    try:
        res = archive.restore(repo, file)
    except (ValueError, OSError) as e:
        print(f"archive-restore: {e}", file=sys.stderr)
        return 1
    finally:
        repo.close()
    from .maintenance import retention_days
    res["note"] = (f"Rows older than {retention_days()} days are deleted again at the next maintenance (not archived "
                   "twice); set GOLDINTEL_RAW_RETENTION_DAYS higher first to keep them.")
    print(json.dumps(res, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    load_env_file(os.environ.get("GOLDINTEL_ENV_FILE"))
    from .secrets_store import load_into_env
    load_into_env()                      # keys saved from the dashboard (macOS Keychain)
    ap = argparse.ArgumentParser(prog="goldintel", description="Forever Gold Intelligence")
    ap.add_argument("--db", default=os.environ.get("GOLDINTEL_DB", "goldintel.db"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("import-sv"); p.add_argument("file")
    p = sub.add_parser("watch"); p.add_argument("file"); p.add_argument("--interval", type=float, default=5)
    p.add_argument("--remote", help="hosted server URL (https://...); token from GOLDINTEL_API_TOKEN, or this "
                                    "computer's sign-in secret for http://127.0.0.1")
    p.add_argument("--allow-http-lan", action="store_true",
                   help="allow plain http:// to a private LAN address (the token is then sent unencrypted)")
    p = sub.add_parser("import-obs"); p.add_argument("file"); p.add_argument("--format", required=True,
                                                                              choices=["csv", "json", "blizzard_api", "ahfyi"])
    p.add_argument("--market", required=True); p.add_argument("--observed-at", type=int)
    p = sub.add_parser("sync-blizzard"); p.add_argument("--region", default="us"); p.add_argument("--ruleset", default="pvp")
    p = sub.add_parser("sync-items"); p.add_argument("--region", default="us"); p.add_argument("--limit", type=int, default=500)
    p = sub.add_parser("sync-ahfyi"); p.add_argument("--items", required=True)
    p.add_argument("--market", action="append", default=None)
    sub.add_parser("sync-everloot")
    p = sub.add_parser("sync-hub"); p.add_argument("--repo", help="owner/name of the shared data repo (default: Settings)")
    p = sub.add_parser("rollup"); p.add_argument("--days", type=float, default=2)
    sub.add_parser("rekey-variants", help="move stored listings to the canonical variant keys (ingest/variants.py)")
    p = sub.add_parser("serve")
    p.add_argument("--host", default=os.environ.get("GOLDINTEL_HOST", "127.0.0.1"))
    p.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8765")))   # PORT is set by Railway/Render
    p.add_argument("--watch", action="store_true", default=os.environ.get("GOLDINTEL_AUTOWATCH") == "1",
                   help="also watch GoldIntel.lua and import it automatically (auto-detects the WoW folder)")
    sub.add_parser("selftest")
    p = sub.add_parser("open-dashboard", help="open the dashboard with a fresh one-time sign-in link")
    p.add_argument("--port", type=int, default=int(os.environ.get("GOLDINTEL_PORT", "8765")))
    p.add_argument("--print", dest="print_only", action="store_true", help="print the link instead of opening it")
    p = sub.add_parser("backup"); p.add_argument("--reason", default="manual")
    p = sub.add_parser("market-source", help="where market prices come from: blizzard (own snapshots, the default) "
                                             "or umbral (Umbral Market's hourly summary; no listings are stored)")
    p.add_argument("source", nargs="?", choices=["blizzard", "umbral", "foreverah"])
    p = sub.add_parser("mcp", help="run Gold Intel as a read-only MCP server on stdin/stdout, for an AI assistant on "
                                   "this computer (Claude Desktop, an IDE): the AI Advisor's tools, no writes, no "
                                   "auction-house actions")
    p.add_argument("--market", default=None, help="market id the tools answer for (default: your default market)")
    p.add_argument("--character", type=int, default=None, help="character id for character-aware tools")
    p = sub.add_parser("fresh-db", help="start again with a small database: everything of yours is copied, raw "
                                        "listings are not; the old file is kept (shows the plan; --yes applies)")
    p.add_argument("--yes", action="store_true")
    p = sub.add_parser("catch-up-prune", help="remove raw listings past the retention window in one go, with Gold "
                                              "Intel closed (shows the plan; --yes applies)")
    p.add_argument("--yes", action="store_true", help="apply it (without: only show what would happen)")
    p = sub.add_parser("archive-restore", help="put archived raw listings of your own scans back (idempotent)")
    p.add_argument("file", help="an archive file, <db>-archive/raw-YYYY-MM.csv.gz")
    p.add_argument("--db", dest="sub_db", default=None, help="the database (same as the global --db)")
    sub.add_parser("houses", help="Blizzard houses: status, evidence per candidate market, what is still missing")
    p = sub.add_parser("houses-confirm", help="file a Blizzard house under one of your markets (shows the plan; --yes applies)")
    p.add_argument("house", help="us:house:113, forever.us.house-113 or 113")
    p.add_argument("market", help="your market, e.g. forever.us.pvp.horde")
    p.add_argument("--yes", action="store_true", help="apply it (without: only show what would happen)")
    p = sub.add_parser("houses-undo", help="take a Blizzard house out of your market again (shows the plan; --yes applies)")
    p.add_argument("house")
    p.add_argument("--yes", action="store_true", help="apply it (without: only show what would happen)")
    a = ap.parse_args(argv)
    if getattr(a, "sub_db", None):
        a.db = a.sub_db
    from .logsetup import configure as configure_logging
    configure_logging(logging.INFO)          # timestamps, rotation (GOLDINTEL_LOG_FILE), redaction (GI-079, GI-085)

    if a.cmd == "serve":
        return serve_safely(a.db, a.host, a.port, a.watch)
    if a.cmd == "selftest":
        return selftest(a.db)
    if a.cmd == "open-dashboard":
        return open_dashboard(a.db, a.port, a.print_only)
    if a.cmd == "backup":
        from .backup import create_backup
        r = create_backup(a.db, a.reason)
        print(json.dumps(r, indent=2))
        return 0 if r.get("state") == "ok" else 1
    if a.cmd == "mcp":
        return mcp_cmd(a.db, a.market, a.character)
    if a.cmd == "market-source":
        return market_source_cmd(a.db, a.source)
    if a.cmd == "fresh-db":
        return fresh_db_cmd(a.db, a.yes)
    if a.cmd == "catch-up-prune":
        return catch_up_prune_cmd(a.db, a.yes)
    if a.cmd == "archive-restore":
        return archive_restore(a.db, a.file)
    if a.cmd in ("houses", "houses-confirm", "houses-undo"):
        return houses_command(a)
    if a.cmd == "watch":
        from .companion.importer import watch
        token = os.environ.get("GOLDINTEL_API_TOKEN")
        if a.remote and not token:
            from .api import localauth
            from .companion.importer import loopback_url
            if loopback_url(a.remote):                # pushing to the app on this computer (GB-042)
                token = localauth.read_secret(a.db)
        watch(a.db, a.file, a.interval, remote=a.remote, token=token, allow_http_lan=a.allow_http_lan)
        return 0

    repo = SQLiteRepository(a.db)
    svc = Services(repo)
    try:
        if a.cmd == "import-sv":
            from .companion.importer import import_export, refresh_after_import
            rep = import_export(repo, Path(a.file).read_bytes())
            refresh_after_import(repo, rep, svc)
            print(json.dumps(rep.__dict__, indent=2))
        elif a.cmd == "import-obs":
            from .ingest.service import IngestService
            res = IngestService(repo).import_bytes(a.format, Path(a.file).read_bytes(), market_id=a.market,
                                                   observed_at=a.observed_at)
            svc.refresh_rollups(batch_ids=[res.batch_id] if res.batch_id else [])
            print(json.dumps({**res.__dict__, "rejections": [r.__dict__ for r in res.rejections[:50]]}, indent=2))
        elif a.cmd == "sync-blizzard":
            from .sources.blizzard import BlizzardClient, sync_auctions
            res = sync_auctions(repo, BlizzardClient(a.region), a.ruleset)
            svc.refresh_rollups(batch_ids=[r.batch_id for *_, r in res if r.batch_id])
            for m, scope, r in res:
                print(f"{m:28} {scope:12} accepted={r.accepted} rejected={r.rejected} dup={r.duplicate_batch}")
        elif a.cmd == "sync-items":
            from .sources.blizzard import BlizzardClient, sync_item_metadata
            ids = [r["item_id"] for r in repo.query(
                "SELECT DISTINCT o.item_id FROM auction_observation o LEFT JOIN item i USING (item_id) "
                "WHERE i.name IS NULL LIMIT ?", (a.limit,))]
            print(sync_item_metadata(repo, BlizzardClient(a.region), ids))
        elif a.cmd == "sync-ahfyi":
            from .sources.community import US_PVP_MARKETS, import_ahfyi_item
            from .sources.http import HttpClient
            http = HttpClient()
            for m in a.market or US_PVP_MARKETS:
                for i in a.items.split(","):
                    r = import_ahfyi_item(repo, http, m, int(i))
                    print(m, i, "no observation" if r is None else f"accepted={r.accepted} dup={r.duplicate_batch}")
            svc.refresh_rollups(now_ms() - 86_400_000)
        elif a.cmd == "sync-everloot":
            from .sources.community import Everloot, sync_everloot_drops, sync_everloot_world
            ev = Everloot()
            print("drops:", sync_everloot_drops(repo, ev))
            print("world:", sync_everloot_world(repo, ev))
        elif a.cmd == "sync-hub":
            from .sources.hub import hub_settings, sync_hub
            spec = a.repo or hub_settings(repo)["repo"]
            if not spec:
                print("No data repo set. Use --repo owner/name or Settings -> Shared data repo."); return 2
            r = sync_hub(repo, spec)
            svc.refresh_rollups(batch_ids=r.pop("batch_ids", []))      # none when skipped (another price source)
            print(json.dumps(r, indent=2))
        elif a.cmd == "rekey-variants":
            from .ingest.variants import rekey_history
            print(json.dumps(rekey_history(repo)))
        elif a.cmd == "rollup":
            print("rolled up", svc.refresh_rollups(now_ms() - int(a.days * 86_400_000)), "item-days")
    finally:
        repo.close()
    return 0


def houses_command(a) -> int:
    """`houses`, `houses-confirm <house> <market> [--yes]`, `houses-undo <house> [--yes]` (docs/HOUSE_MAPPING.md).
    Without --yes the two changing commands only print what would happen and exit 2."""
    from .sources import house_match as hm
    repo = SQLiteRepository(a.db)
    try:
        if a.cmd == "houses":
            rows = hm.houses(repo)
            if not rows:
                print("No Blizzard house imported yet (Settings -> Shared data, or sync-hub).")
            for h in rows:
                print(f"{h['house']:<14} {h['status']:<20} {h.get('market') or h.get('candidate') or '-':<28} {h['text']}")
                for p in h.get("pairs") or []:
                    last = p.get("last") or {}
                    print(f"    vs {p['market']}: {p['scans']} scan(s), {p['supports']} supporting on {p['support_days']} day(s), "
                          f"{p['contradictions']} contradicting, own-auction matches {p['own_auction_matches']}; last overlap "
                          f"{_pct(last.get('overlap'))}, runner-up {last.get('runner_up') or 'none'} "
                          f"{_pct(last.get('runner_up_overlap'))}")
                if h.get("last"):
                    print(f"    last scan since: overlap {_pct(h['last'].get('overlap'))} ({h['last'].get('verdict')})")
            print(f"rules v{hm.RULE_VERSION}: automatic when {hm.MIN_PAIRS} scans {hm.MIN_GAP_MS // 3_600_000}+ h apart on "
                  f"{hm.MIN_DAYS}+ days each put the house first with {hm.MIN_OVERLAP:.0%}+ shared listings and "
                  f"{hm.MIN_MARGIN:g}x the runner-up, or one of your own auctions is found in exactly that house plus one "
                  f"overlap confirmation; nothing contradicting in {hm.CONTRA_DAYS} days.")
            return 0
        try:
            r = hm.confirm(repo, a.house, a.market, yes=a.yes) if a.cmd == "houses-confirm" else hm.undo(repo, a.house, yes=a.yes)
        except ValueError as e:
            print(f"error: {e}")
            return 1
        pl = r["plan"]
        if pl.get("text"):
            print(pl["text"])
        for k in ("move", "both_have", "back"):
            if pl.get(k):
                print(f"  {k.replace('_', ' ')}: " + ", ".join(f"{t} {n}" for t, n in pl[k].items() if n))
        for w in r["warnings"]:
            print(f"warning: {w}")
        for msg in r["errors"]:
            print(f"error: {msg}")
        if r["errors"]:
            return 1
        if pl.get("state") in ("already", "not_applied"):
            print("nothing to do" if pl["state"] == "not_applied" else f"already filed under {r['market']}: nothing to do")
            return 0
        if not a.yes:
            print("Nothing was changed. Run again with --yes to apply.")
            return 2
        print(json.dumps({k: v for k, v in r["result"].items() if k != "house_market"}, indent=2))
        print("done; recorded in the audit trail (house_audit)")
        return 0
    finally:
        repo.close()


def _pct(v) -> str:
    return "n/a" if v is None else f"{v:.1%}"


def serve_safely(db: str, host: str, port: int, watch: bool = False) -> int:
    """`serve` with the safety steps around it (GI-020, GI-007): one server per database (an atomic
    lock on the pidfile, taken FIRST and held for the life of the process: GB-020/GB-022), the
    post-update guard, a restore asked for in Settings, leftovers of an interrupted backup, a check
    that the database opens and migrates (else the recovery page, not a crash and a restart loop),
    then the app. Every entry point (`cli serve`, `python -m goldintel.api.server`) comes here."""
    from . import instance
    from .priority import normal_priority
    normal_priority()                                 # macOS: not a throttled background job (0.26.x)
    before = instance.read_pid(db)                    # read before the lock rewrites the file
    other = instance.acquire(db)
    if other is None and before is not None and _alive_goldintel(before):
        other = before                                # an older version's server (its pidfile has no lock)
    if other is not None:
        instance.release(db)
        print(f"Gold Intel is already running for this database (process {other or '?'}); "
              f"not starting a second copy.")
        return 0
    try:
        return _serve_locked(db, host, port, watch)
    finally:
        instance.release(db)


def _serve_locked(db: str, host: str, port: int, watch: bool) -> int:
    from . import backup
    from .update import appupdate
    log = logging.getLogger("goldintel")
    try:                                              # the header's update wheel: "done" / "failed" after a restart
        appupdate.bind_progress(db)
    except Exception as e:  # noqa: BLE001 - display only: never stop the start for it
        log.warning("update state: %s", e)
    if appupdate.git_mode():
        appupdate.guard_on_start(db)                  # rolls back and restarts after repeated failed starts
    res = backup.apply_pending_restore(db)
    if res:
        log.warning("restore: %s", res)
    if backup.clean_partials(db):                     # an interrupted backup's copy (GB-009)
        log.info("removed the leftovers of an interrupted backup")
    while True:
        problem = backup.startup_check(db) or open_check(db)
        if not problem:
            break
        from . import recovery
        if not recovery.run(db, host, port, problem, os.environ.get("GOLDINTEL_API_TOKEN")):
            return 0
    if appupdate.git_mode():
        appupdate.watch_health(db, port)              # the update is confirmed once /healthz answers
    from .api.server import serve
    from . import shutdown
    srv = serve(db, host, port, watch=watch)
    shutdown.install(srv)                             # SIGTERM: finish work in progress, then stop (GI-106)
    backup.background_quick_check(db)
    print(f"Gold Intel dashboard: http://{host}:{port}/  (open it with: python -m goldintel.cli open-dashboard)")
    srv.serve_forever()
    res = shutdown.drain(srv)
    log.info("stopped: %s", res)
    srv.server_close()
    return 0


def open_dashboard(db: str, port: int, print_only: bool = False) -> int:
    """Open (or print) a fresh one-time sign-in link to the local dashboard (GB-042, decision 8): the link
    sets the browser's session cookie, so a bookmark of http://127.0.0.1:<port>/ works afterwards."""
    from .api import localauth
    if db == "goldintel.db" and not os.path.exists(db) and "GOLDINTEL_DB" not in os.environ:
        db = _installed_db() or db                    # the Mac/Windows app's database
    secret = localauth.read_secret(db)
    if not secret:
        print(f"No sign-in secret yet ({localauth.secret_path(db)}). Start Gold Intel first "
              "(python -m goldintel.cli serve), with the same --db.")
        return 1
    if print_only:
        print(localauth.login_url(secret, port))
        return 0
    import webbrowser
    # Not the link itself on a command line (other users of a Mac/Linux box can read those with ps):
    # a private page that forwards to it. Windows doesn't show other users' command lines.
    page = None if sys.platform == "win32" else localauth.write_launch_page(db, port)
    target = page.as_uri() if page else localauth.login_url(secret, port)
    if not webbrowser.open(target):
        print(localauth.login_url(secret, port))
    else:
        print(f"Opened the dashboard (one-time link, valid {localauth.TICKET_TTL_S} s).")
    return 0


def _installed_db() -> str | None:
    """The database of the Mac or Windows app install, when there is one."""
    plat: str = sys.platform
    homes = {"darwin": Path.home() / "Library" / "Application Support" / "GoldIntel",
             "win32": Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "GoldIntel"}
    p = homes[plat] / "goldintel.db" if plat in homes else None
    return str(p) if p is not None and p.exists() else None


def open_check(db: str) -> dict | None:
    """Open (and so migrate) the database once before the app starts. A migration that can't run
    (no backup possible: GB-093; a table rebuild that fails: GB-024) is a recovery-page problem,
    not a crash on every start."""
    if db == ":memory:":
        return None
    import sqlite3
    from .db.repository import MigrationBlocked
    try:
        SQLiteRepository(db).close()
    except MigrationBlocked as e:
        return {"error": str(e), "kind": "migration_blocked", "can_continue": True}
    except (sqlite3.DatabaseError, RuntimeError) as e:
        if "locked" in str(e).lower() or "busy" in str(e).lower():
            return None                                # another process is writing: not a damaged database
        return {"error": f"the database could not be updated to this version: {e}", "kind": "migration_failed"}
    return None


def mcp_cmd(db: str, market: str | None, character: int | None) -> int:
    """Gold Intel as a read-only MCP server on stdin/stdout (mcp_server.py). Messages go to stderr: stdout is the
    protocol."""
    if db == "goldintel.db" and "GOLDINTEL_DB" not in os.environ:
        db = _installed_db() or db
    from . import mcp_server
    try:
        svc = mcp_server.open_read_only(os.path.abspath(db))
    except FileNotFoundError as e:
        print(str(e), file=sys.stderr)
        return 2
    print(f"Gold Intel MCP server (read-only) on {db}", file=sys.stderr)
    mcp_server.serve(svc, market, character)
    return 0


def market_source_cmd(db: str, source: str | None) -> int:
    """Show or set market.source (sources/umbral_market.py). Takes effect at the next hourly cycle or restart."""
    if db == "goldintel.db" and "GOLDINTEL_DB" not in os.environ:
        db = _installed_db() or db
    if db == ":memory:" or not os.path.exists(db):
        print(f"No Gold Intel database at {db}. Pass it with --db.")
        return 2
    from .db.repository import SQLiteRepository
    from .sources import umbral_market
    repo = SQLiteRepository(db)
    try:
        if source is None:
            print(f"market.source = {repo.get_setting(umbral_market.SETTING, 'blizzard')}")
            return 0
        repo.set_setting(umbral_market.SETTING, source)
        # when the mode started: Umbral gets FALLBACK_AFTER_MS to deliver before Blizzard snapshots resume
        repo.set_setting(umbral_market.SETTING + ".since", int(__import__("time").time() * 1000))
        repo.commit()
    finally:
        repo.close()
    if source == "foreverah":
        print("Market prices now come from Forever AH only: every house you follow, once an hour (its market list), "
              "plus 62 days of hourly history for your watchlist, cart, crafting items and top opportunities. No "
              "Blizzard snapshots or shared data are imported, and nothing stands in if Forever AH stops: prices "
              "then show their age and Data health says why.")
        print("Sales speed keeps TradeSkillMaster's recorded sales relayed by Umbral Market.")
        print("Check that GOLDINTEL_EXTERNAL_SALES is not set to 0 in settings.env, then restart Gold Intel.")
    elif source == "umbral":
        print("Market prices now come from Umbral Market: one summary per house an hour; no Blizzard snapshots are "
              "downloaded or stored. Sell speed uses TradeSkillMaster's figures relayed by Umbral.")
        print("Not available in this mode: sales inferred from disappearing auctions, supply flow, hour-of-day "
              "patterns and missed-deal replay. Prices built from Umbral's data stay out of the game file.")
        print("Check that GOLDINTEL_EXTERNAL_SALES is not set to 0 in settings.env, then restart Gold Intel.")
    else:
        print("Market prices come from Gold Intel's own Blizzard snapshots again. Restart Gold Intel.")
    return 0


def fresh_db_cmd(db: str, yes: bool) -> int:
    """freshdb from the command line, only while no Gold Intel server uses the database."""
    if db == "goldintel.db" and "GOLDINTEL_DB" not in os.environ:
        db = _installed_db() or db
    if db == ":memory:" or not os.path.exists(db):
        print(f"No Gold Intel database at {db}. Pass the one to renew with --db.")
        return 2
    pid = other_server(db)
    if pid is not None:
        print(f"Gold Intel is running (pid {pid or 'unknown'}): quit it first, then run this again.")
        return 2
    from . import freshdb
    pl = freshdb.plan(db)
    gb = lambda n: "size unknown" if n is None else f"{n / 1e9:,.2f} GB"      # noqa: E731
    print(f"Database: {pl['db']} ({gb(pl['bytes'])})")
    print(f"Copied to the new database: {pl['copied_tables']} tables (ledger, sales, auctions of yours, characters, "
          "settings, daily price and demand history, import log).")
    print("Not copied: " + "; ".join(f"{t} ({gb(v['bytes'])})" for t, v in pl["skipped"].items())
          + ". These are raw scan listings and caches.")
    print("The old file is kept beside the new one, renamed; nothing is deleted.")
    if not yes:
        print("Nothing changed. Run again with --yes to apply.")
        return 0
    free = shutil.disk_usage(os.path.dirname(os.path.abspath(db))).free
    if free < 2 * 1024 ** 3:
        print(f"Only {free / 1e9:.1f} GB free on this disk: not enough room to build the new database safely.")
        return 2
    print("Working: copying your data into a new database. Don't start Gold Intel until it says done.")
    new = db + ".fresh-new"
    out = freshdb.build(db, new)
    kept = freshdb.swap(db, new)
    print(f"Done in {out['seconds']:,.0f} s: the new database is {gb(out['bytes'])} with {out['rows']:,} rows in "
          f"{len(out['tables'])} tables.")
    print(f"Your previous database is kept as: {kept}")
    if out["not_in_this_version"]:
        print("Tables this version does not use were left in the old file: " + ", ".join(out["not_in_this_version"]))
    return 0


def catch_up_prune_cmd(db: str, yes: bool) -> int:
    """maintenance.catch_up_prune from the command line, only while no Gold Intel server uses the database."""
    if db == "goldintel.db" and "GOLDINTEL_DB" not in os.environ:
        db = _installed_db() or db                    # the Mac/Windows app's database, not one in this folder
    if db == ":memory:" or not os.path.exists(db):
        print(f"No Gold Intel database at {db}. Pass the one to clean with --db.")
        return 2
    print(f"Database: {os.path.abspath(db)} ({os.path.getsize(db) / 1e9:,.1f} GB)")
    pid = other_server(db)
    if pid is not None:
        print(f"Gold Intel is running (pid {pid or 'unknown'}): quit it first, then run this again.")
        return 2
    from . import maintenance
    from .db.repository import SQLiteRepository
    repo = SQLiteRepository(db)
    plan = maintenance.catch_up_plan(repo)
    if plan["remove_scans"] + plan["keep_scans"] == 0:
        print("This database holds no raw listings: nothing to clean. Is it the right one? (--db)")
        return 2
    mrows = lambda n: f"{n / 1e6:,.1f} M"       # noqa: E731
    print(f"Raw listings past the window (your scans {plan['retention_days']} days, Blizzard snapshots "
          f"{plan['blizzard_retention_days']} days): about {mrows(plan['remove_rows_about'])} rows in "
          f"{plan['remove_scans']:,} scans to remove; about {mrows(plan['keep_rows_about'])} rows in "
          f"{plan['keep_scans']:,} scans kept.")
    print("Daily price history, sales, your ledger and backups are not touched. Your own scans are archived first.")
    if not yes:
        print("Nothing changed. Run again with --yes to apply.")
        return 0
    print("Working: this copies the rows to keep into a fresh table and can take a while. Don't start Gold Intel "
          "until it says done; if it stops part-way, the database is left exactly as it was.")
    out = maintenance.catch_up_prune(repo)
    print(f"Done in {out['seconds']:,.0f} s: removed {mrows(out['removed_rows'])} rows, kept "
          f"{mrows(out['kept_rows'] or 0)}." + (f" {out['unarchived_kept']} of your scans couldn't be archived and "
                                               "were kept." if out["unarchived_kept"] else ""))
    return 0


# ── one server per database (P6-06) ───────────────────────────────────────
def _pidfile(db: str) -> Path:
    from .instance import pidfile
    return pidfile(db)


def _alive_goldintel(pid: int) -> bool:
    """A live process with this pid that is a Gold Intel server (pids get reused)."""
    if pid <= 0 or pid == os.getpid():
        return False
    if sys.platform == "win32":
        return False                       # the Windows launcher checks the image itself (goldintel_win.py)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    import subprocess
    try:
        cmd = subprocess.run(["ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return "goldintel" in cmd and "serve" in cmd


def other_server(db: str) -> int | None:
    if db == ":memory:":
        return None
    from . import instance
    if instance.locked_by_other(db):
        return instance.read_pid(db) or 0
    pid = instance.read_pid(db)
    if pid is None:
        return None
    return pid if _alive_goldintel(pid) else None


def claim_pidfile(db: str) -> None:
    """Kept for callers of the old API: takes the instance lock (instance.acquire)."""
    from . import instance
    instance.acquire(db)


# ── selftest (run by an update on the new code, in a child process) ───────
def selftest(db: str) -> int:
    """Import every module, open the database read-only, start the server on a spare port with a
    throwaway database, ask /healthz, / and /api/status. Prints JSON; exit 0 when all pass."""
    import importlib
    import pkgutil
    import sqlite3
    import tempfile
    import threading
    import urllib.request
    import goldintel
    out: dict = {"imports": [], "checks": {}}
    for m in pkgutil.walk_packages(goldintel.__path__, "goldintel."):
        try:
            importlib.import_module(m.name)
        except Exception as e:  # noqa: BLE001
            out["imports"].append(f"{m.name}: {type(e).__name__}: {e}"[:300])
    ok = not out["imports"]
    if db != ":memory:" and os.path.isfile(db):
        try:
            c = sqlite3.connect(f"file:{os.path.abspath(db)}?mode=ro", uri=True, timeout=30)
            try:
                c.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
                out["checks"]["database"] = True
            finally:
                c.close()
        except sqlite3.Error as e:
            out["checks"]["database"] = f"{e}"
            ok = False
    for k in ("GOLDINTEL_EVERLOOT", "GOLDINTEL_AHFYI_BACKFILL", "GOLDINTEL_GUIDES_FEED", "GOLDINTEL_HUB_WORKER",
              "GOLDINTEL_ALERTS", "GOLDINTEL_QUESTDB", "GOLDINTEL_WARM", "GOLDINTEL_GIT_UPDATES",
              "GOLDINTEL_ADDON_DATA", "GOLDINTEL_MAINTENANCE", "GOLDINTEL_REKEY_VARIANTS",
              "GOLDINTEL_UPDATE_CHECK", "GOLDINTEL_AUTOWATCH"):   # nothing may touch the real WoW folder (GB-140)
        os.environ[k] = "0"
    for k in ("BLIZZARD_CLIENT_ID", "BLIZZARD_CLIENT_SECRET", "GOLDINTEL_APP_VERSION"):
        os.environ.pop(k, None)
    tmp = tempfile.mkdtemp(prefix="goldintel-selftest-")
    try:
        from .api import localauth
        from .api.server import serve
        srv = serve(os.path.join(tmp, "t.db"), "127.0.0.1", 0)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        signed_in = localauth.bearer_header(localauth.read_secret(os.path.join(tmp, "t.db")) or "")
        for path, must in (("/healthz", b'"ok"'), ("/", b"<"), ("/api/status", b"{")):
            try:
                req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=signed_in)
                with urllib.request.urlopen(req, timeout=30) as r:
                    good = r.status == 200 and must in r.read()
            except OSError as e:
                good = f"{e}"
            out["checks"][path] = good
            ok = ok and good is True
        srv.shutdown()
    except Exception as e:  # noqa: BLE001
        out["error"] = f"{type(e).__name__}: {e}"[:500]
        ok = False
    out["ok"] = ok
    print(json.dumps(out, indent=1))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
