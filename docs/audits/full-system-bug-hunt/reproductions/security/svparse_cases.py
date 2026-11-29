"""Hostile/odd SavedVariables values against the real parser and importer (in-memory DB)."""
import sys, time
sys.path.insert(0, "/home/claude/bughunt/src/core")
from goldintel.companion.svparser import parse_saved_variables
from goldintel.companion.importer import import_export
from goldintel.db.repository import SQLiteRepository
def run(label, sv):
    t = time.time()
    try:
        repo = SQLiteRepository()
        r = import_export(repo, sv)
        print(f"{label:40s} OK deposits={r.deposits} sections={r.sections}")
    except Exception as e:
        print(f"{label:40s} {type(e).__name__}: {str(e)[:120]}  ({time.time()-t:.2f}s)")
base = b'GoldIntelDB = { ["schema"] = 1, ["savedAt"] = %s, ["deposits"] = { ["2589:20:2:horde"] = "120,quote,1795000000" } }'
run("savedAt = 1795000000", base % b"1795000000")
run("savedAt = inf (1e999)", base % b"1e999")
run("savedAt = nan", base % b"nan")
run("schema = inf", b'GoldIntelDB = { ["schema"] = 1e999 }')
run("unhashable table key", b'GoldIntelDB = { ["schema"] = 1, [{}] = 1 }')
run("huge hex int savedAt", base % (b"0x" + b"f" * 20000))
run("huge decimal int savedAt", base % (b"9" * 5000))
run("deep nesting 70", b'GoldIntelDB = { ["schema"] = 1, x = ' + b"{" * 70 + b"}" * 70 + b"}")
# items with an infinite quality value
run("items q=inf", b'GoldIntelDB = { ["schema"] = 1, ["items"] = { [2589] = { name = "Linen", q = 1e999 } } }')
run("characters level=inf", b'GoldIntelDB = { ["schema"] = 1, ["chars"] = { ["Realm-Me"] = { name="Me", realm="Realm", level = 1e999 } } }')
