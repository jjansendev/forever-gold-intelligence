#!/bin/bash
# EDGE: a second `cli serve` applies a pending restore BEFORE it checks for a running server (cli.serve_safely order)
cd /home/claude/bughunt/work/edge/tmp
DB=$PWD/rs.db; rm -rf rs.db* rs-backups
export PYTHONPATH=/home/claude/bughunt/src/core PYTHONDONTWRITEBYTECODE=1 GOLDINTEL_NO_KEYCHAIN=1
for k in EVERLOOT AHFYI_BACKFILL GUIDES_FEED HUB_WORKER ALERTS QUESTDB WARM GIT_UPDATES WARM_PROCESS ADDON_DATA MAINTENANCE BACKFILLS REKEY_VARIANTS UPDATE_CHECK SYNC; do export GOLDINTEL_$k=0; done
python3 -c "import sys; sys.path.insert(0,'/home/claude/bughunt/src/tools'); from make_sample_db import build; build('$DB')" >/dev/null 2>&1
python3 -m goldintel.cli --db "$DB" backup --reason manual | grep -o '"name": "[^"]*"'
python3 -m goldintel.cli --db "$DB" serve --port 8879 > a.out 2>&1 & A=$!
sleep 4
NAME=$(ls rs-backups | grep '\.db$' | head -1)
python3 -c "import sys; sys.path.insert(0,'/home/claude/bughunt/src/core'); from goldintel import backup; print(backup.request_restore('$DB', '$NAME'))"
TOK=$(curl -s http://127.0.0.1:8879/api/csrf | python3 -c "import sys,json; print(json.load(sys.stdin)['token'])")
echo "second start while A ($A) serves:"; python3 -m goldintel.cli --db "$DB" serve --port 8879 2>&1 | grep -v INFO | tail -2
echo "files now:"; ls -1 | grep '^rs\.db'
# A keeps running: a user save through A after the second start
curl -s -X POST -H "Content-Type: application/json" -H "X-GoldIntel-Token: $TOK" -d '{"items":[{"k":"after1","id":9000001,"q":3,"max":100,"from":"horde","to":"","group":"item"}]}' http://127.0.0.1:8879/api/cart | head -c 120; echo
curl -s http://127.0.0.1:8879/api/cart | head -c 160; echo
python3 - <<PY
import sqlite3, glob, json
for f in ["$DB"] + sorted(glob.glob("$DB.before-restore-*[0-9]")):
    c = sqlite3.connect(f"file:{f}?mode=ro", uri=True)
    v = c.execute("SELECT value FROM user_setting WHERE key='cart'").fetchone()
    print(f.split('/')[-1], "-> cart keys:", [x['k'] for x in json.loads(v[0])] if v else None)
PY
kill $A; sleep 2
