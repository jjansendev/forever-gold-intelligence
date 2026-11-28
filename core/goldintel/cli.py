"""Command line: python -m goldintel.cli <command> [options]

  import-sv   <GoldIntel.lua>          import an addon SavedVariables export
  watch       <GoldIntel.lua> [--remote https://host]   re-import (or push) whenever WoW rewrites the file
  import-obs  <file> --format csv|json|blizzard_api|ahfyi --market M [--observed-at MS]
  sync-blizzard [--region us] [--ruleset pvp]       needs BLIZZARD_CLIENT_ID/SECRET
  sync-hub [--repo owner/name]                       hourly Blizzard snapshots from the shared data repo, no keys
  sync-items  [--limit 500]            item names/quality for unnamed auctioned items (Blizzard)
  sync-ahfyi  --items 2589,2592 [--market forever.pvp.horde.us]
  sync-everloot                         drops, vendors and positions (CC BY-SA 4.0)
  rollup      [--days 2]               rebuild daily aggregates
  serve       [--host 127.0.0.1] [--port 8765]
All commands take --db (default $GOLDINTEL_DB or goldintel.db).
"""
from __future__ import annotations

import argparse
import json
import logging
import os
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


def main(argv: list[str] | None = None) -> int:
    load_env_file(os.environ.get("GOLDINTEL_ENV_FILE"))
    from .secrets_store import load_into_env
    load_into_env()                      # keys saved from the dashboard (macOS Keychain)
    ap = argparse.ArgumentParser(prog="goldintel", description="Forever Gold Intelligence")
    ap.add_argument("--db", default=os.environ.get("GOLDINTEL_DB", "goldintel.db"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("import-sv"); p.add_argument("file")
    p = sub.add_parser("watch"); p.add_argument("file"); p.add_argument("--interval", type=float, default=5)
    p.add_argument("--remote", help="hosted server URL (https://...); token from GOLDINTEL_API_TOKEN")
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
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    if a.cmd == "serve":
        from .api.server import serve
        srv = serve(a.db, a.host, a.port, watch=a.watch)
        print(f"Gold Intel dashboard: http://{a.host}:{a.port}/")
        srv.serve_forever()
        return 0
    if a.cmd == "watch":
        from .companion.importer import watch
        watch(a.db, a.file, a.interval, remote=a.remote, token=os.environ.get("GOLDINTEL_API_TOKEN"))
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
            svc.refresh_rollups(batch_ids=r.pop("batch_ids"))
            print(json.dumps(r, indent=2))
        elif a.cmd == "rekey-variants":
            from .ingest.variants import rekey_history
            print(json.dumps(rekey_history(repo)))
        elif a.cmd == "rollup":
            print("rolled up", svc.refresh_rollups(now_ms() - int(a.days * 86_400_000)), "item-days")
    finally:
        repo.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
