"""DB repro: ANALYZE (hourly maintenance / Compact) or the background CREATE INDEX changes PRAGMA schema_version,
which invalidates the migrate stamp: the next process that opens the database runs the whole migrate()
(write lock, seeds) and before_migrate() decides again whether to copy the whole database."""
import os
import sys

sys.path.insert(0, "/home/claude/bughunt/src/core")
p = os.path.abspath(sys.argv[1])
step = sys.argv[2]
from goldintel.db import repository as R  # noqa: E402
from goldintel import backup as B  # noqa: E402

calls = []
orig = B.create_backup
B.create_backup = lambda path, reason="manual", **kw: (calls.append("create_backup:" + reason), orig(path, reason, **kw))[1]
om = R.SQLiteRepository.migrate


def mig(self):
    calls.append("migrate()")
    return om(self)


R.SQLiteRepository.migrate = mig
r = R.SQLiteRepository(p)
if step == "seed":
    from goldintel.markets import Market
    r.upsert_market(Market("forever.us.pvp.horde", "us", "pvp", "horde", "faction"))
elif step == "analyze":
    from goldintel.maintenance import analyze
    analyze(r)
elif step == "index":
    r.conn.execute("DROP INDEX IF EXISTS ix_obs_item_time")
    r.conn.execute("CREATE INDEX ix_obs_item_time ON auction_observation (market_id, item_key, observed_at)")
    r.conn.commit()
print(f"{step:8s}: schema_version={r.conn.execute('PRAGMA schema_version').fetchone()[0]} "
      f"current_after={r.schema_is_current()} calls_during_open={calls}")
