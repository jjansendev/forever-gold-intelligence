"""Round trips with the addon's own SavedVariables (export_sv.lua, written by the addon under the mock by
src/tools/addon_test/test_zz_export.lua) and synthetic variants, through the real importer, into DBs in
this directory. Usage: python3 -I roundtrip.py"""
import os, sys, re, json, sqlite3, tempfile, shutil
sys.path.insert(0, "/home/claude/bughunt/src/core")
from goldintel.companion.importer import import_export
from goldintel.db.repository import SQLiteRepository
W = "/home/claude/bughunt/work/integration"
SV = open(f"{W}/export_sv.lua").read()
TABLES = ["character", "gold_snapshot", "inventory_snapshot", "auction_mail", "ledger_transaction", "farming_session",
          "ingest_batch", "auction_observation", "own_auction", "craft_log", "world_position", "character_gear"]

def counts(repo):
    out = {}
    for t in TABLES:
        try:
            out[t] = repo.one(f"SELECT COUNT(*) n FROM {t}")["n"]
        except sqlite3.Error as e:
            out[t] = f"err {e}"
    return out

def fresh(name):
    p = f"{W}/{name}.db"
    for s in ("", "-wal", "-shm"):
        if os.path.exists(p + s): os.remove(p + s)
    return p

print("== 1. same file twice, then again after an 'app restart' (new connection) ==")
p = fresh("rt1")
r = SQLiteRepository(p); a = import_export(r, SV.encode()); c1 = counts(r)
b = import_export(r, SV.encode()); c2 = counts(r); r.close()
r = SQLiteRepository(p); c3 = (import_export(r, SV.encode()), counts(r))[1]; r.close()
print("  first :", c1); print("  second:", c2 == c1, " after restart:", c3 == c1)
print("  scans imported 1st/2nd:", a.scans_imported, b.scans_imported, " ack:", a.ack, b.ack)
