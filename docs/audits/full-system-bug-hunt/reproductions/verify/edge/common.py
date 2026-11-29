import os, sys, json
sys.dont_write_bytecode = True
for k in ("GOLDINTEL_EVERLOOT", "GOLDINTEL_AHFYI_BACKFILL", "GOLDINTEL_GUIDES_FEED", "GOLDINTEL_HUB_WORKER",
          "GOLDINTEL_ALERTS", "GOLDINTEL_QUESTDB", "GOLDINTEL_WARM", "GOLDINTEL_GIT_UPDATES", "GOLDINTEL_WARM_PROCESS",
          "GOLDINTEL_HUB", "GOLDINTEL_AUTOWATCH", "GOLDINTEL_ADDON_DATA"):
    os.environ.setdefault(k, "0")
os.environ["GOLDINTEL_NO_KEYCHAIN"] = "1"
sys.path.insert(0, "/home/claude/bughunt/src/core"); sys.path.insert(0, "/home/claude/bughunt/src/tools")
W = "/home/claude/bughunt/work/verify/edge"
def fresh_db(name):
    p = f"{W}/tmp/{name}.db"
    os.makedirs(f"{W}/tmp", exist_ok=True)
    for suf in ("", "-wal", "-shm", ".pid"):
        try: os.remove(p + suf)
        except FileNotFoundError: pass
    import shutil; shutil.rmtree(f"{W}/tmp/{name}-backups", ignore_errors=True)
    return p
