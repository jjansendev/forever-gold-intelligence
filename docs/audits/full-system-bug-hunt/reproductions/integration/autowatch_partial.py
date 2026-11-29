"""INT: a save read while WoW is still writing it fails to parse; the watcher then records the signature
of the file AS IT IS AFTER the failure (by then complete) as 'broken', so the complete save is never
imported until WoW writes the file again. python3 -I autowatch_partial.py"""
import os, sys, time
sys.path.insert(0, "/home/claude/bughunt/src/core")
from goldintel.companion import autowatch, importer
from goldintel.companion.svparser import SVParseError
W = "/home/claude/bughunt/work/integration/aw"
os.makedirs(f"{W}/WTF/Account/A/SavedVariables", exist_ok=True)
sv = f"{W}/WTF/Account/A/SavedVariables/GoldIntel.lua"
full = open("/home/claude/bughunt/work/integration/export_sv.lua", "rb").read()
open(sv, "wb").write(full[: len(full) // 2])                 # WoW is half-way through writing
db = f"{W}/aw.db"
for s in ("", "-wal", "-shm"):
    if os.path.exists(db + s): os.remove(db + s)
real = importer.import_export
calls = []
def racing(repo, data):
    calls.append(len(data))
    if len(calls) == 1:                                        # parsing the half file takes a moment; WoW finishes
        time.sleep(0.01); open(sv, "wb").write(full); os.utime(sv, None)
        return real(repo, data)                               # -> SVParseError on the half file
    return real(repo, data)
importer.import_export = racing
w = autowatch.AutoWatcher(db, sv_path=sv)
print("tick 1:", w.check_once(), "| last_file_error:", (w.last_file_error or "")[:60])
st = os.stat(sv)
print("complete file on disk: size", st.st_size, "| watcher's 'don't retry' signature size:", w.last_sig[2])
r2 = w.check_once()
print("tick 2 (file unchanged since WoW finished):", "imported" if r2 else "NOT imported", "| import calls:", calls)
