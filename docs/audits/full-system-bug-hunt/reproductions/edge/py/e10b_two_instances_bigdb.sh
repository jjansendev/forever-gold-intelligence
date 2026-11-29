#!/bin/bash
# EDGE: two `cli serve` on one database started at the same moment (e.g. LaunchAgent + start-mac.command / a double click)
cd /home/claude/bughunt/work/edge/tmp
DB=$PWD/two.db; rm -rf two.db* two-backups
export PYTHONPATH=/home/claude/bughunt/src/core PYTHONDONTWRITEBYTECODE=1 GOLDINTEL_NO_KEYCHAIN=1
for k in EVERLOOT AHFYI_BACKFILL GUIDES_FEED HUB_WORKER ALERTS QUESTDB WARM GIT_UPDATES WARM_PROCESS ADDON_DATA MAINTENANCE BACKFILLS REKEY_VARIANTS UPDATE_CHECK SYNC; do export GOLDINTEL_$k=0; done
python3 -c "import sys; sys.path.insert(0,'/home/claude/bughunt/src/tools'); from make_sample_db import build; build('$DB')" >/dev/null 2>&1
python3 -c "
import sqlite3,os; c=sqlite3.connect('$DB'); c.execute('CREATE TABLE IF NOT EXISTS pad(x BLOB)')
c.executemany('INSERT INTO pad VALUES (?)', ((os.urandom(4000),) for _ in range(150000))); c.commit()"
ls -la $DB | awk '{print "db bytes", $5}'

python3 -m goldintel.cli --db "$DB" serve --port 8879 > a.out 2>&1 & A=$!
python3 -m goldintel.cli --db "$DB" serve --port 8879 > b.out 2>&1 & B=$!
sleep 6
echo "A pid $A alive: $(kill -0 $A 2>/dev/null && echo yes || echo no)   B pid $B alive: $(kill -0 $B 2>/dev/null && echo yes || echo no)"
echo "pidfile says: $(cat two.db.pid)"
echo "--- B output (tail)"; tail -3 b.out; echo "--- A output (tail)"; tail -3 a.out
echo "--- third start while the server runs:"
timeout 20 python3 -m goldintel.cli --db "$DB" serve --port 8879 2>&1 | tail -2
echo "exit code: $?"
kill $A $B 2>/dev/null; sleep 3
echo "after stop, pidfile: $(cat two.db.pid 2>/dev/null || echo '(gone)')"
