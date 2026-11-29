"""The bundled recipe snapshot: passes hub_validate and imports into a fresh DB (catalog_fetch.import_bundled)."""
import sys, gzip, json, time, os
sys.path.insert(0, "/home/claude/bughunt/src/core")
from goldintel.sources import hub_validate, catalog_fetch
from goldintel.db.repository import SQLiteRepository
raw = gzip.decompress(open("/home/claude/bughunt/src/core/goldintel/data/recipes.json.gz", "rb").read())
d = json.loads(raw)
hub_validate.check_recipes(d); print("check_recipes: ok")
p = "g09.db"
for f in (p, p + "-wal", p + "-shm"):
    if os.path.exists(f): os.remove(f)
r = SQLiteRepository(p)
t = time.perf_counter(); err = catalog_fetch.import_bundled(r); dt = time.perf_counter() - t
print("import_bundled ->", err, f"{dt:.2f}s", "recipes:", r.one("SELECT COUNT(*) n FROM recipe_catalog")["n"],
      "catalog items:", r.one("SELECT COUNT(*) n FROM catalog_item")["n"],
      "with stats:", r.one("SELECT COUNT(*) n FROM catalog_item WHERE stats IS NOT NULL")["n"],
      "with dmg:", r.one("SELECT COUNT(*) n FROM catalog_item WHERE dmg_max IS NOT NULL")["n"],
      "with armor:", r.one("SELECT COUNT(*) n FROM catalog_item WHERE armor IS NOT NULL")["n"])
print("setting:", r.get_setting("recipes.bundled"))
r.close()
for f in (p, p + "-wal", p + "-shm"):
    if os.path.exists(f): os.remove(f)
