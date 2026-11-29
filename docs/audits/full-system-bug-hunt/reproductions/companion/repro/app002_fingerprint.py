"""APP-002: backup._schema_fingerprint() differs between two processes on the same code -> a full
pre-migrate backup at every start (unless one is < 10 min old). Run twice; compare the outputs."""
import sys, tempfile, os
sys.path.insert(0, "/home/claude/bughunt/src/core")
from goldintel import backup
from goldintel.db import repository as r
class Fake:            # _schema_fingerprint only reads module attributes and type(repo).migrate
    migrate = r.SQLiteRepository.migrate
print("fingerprint", backup._schema_fingerprint(Fake()), " MIGRATIONS repr:", repr(r.MIGRATIONS[0])[:90])
