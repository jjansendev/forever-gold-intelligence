"""DB repro: backup._schema_fingerprint hashes repr(MIGRATIONS), which contains function objects
('<function _m7_addon_diagnostic_unique at 0x...>'): the 'nothing changed' fingerprint differs in every process."""
import sys
sys.path.insert(0, "/home/claude/bughunt/src/core")
from goldintel.db import repository as R
from goldintel.db.repository import SQLiteRepository
from goldintel import backup as B
print("repr(MIGRATIONS)[0]:", repr(R.MIGRATIONS[0])[:90])
print("fingerprint:", B._schema_fingerprint(SQLiteRepository(":memory:")))
