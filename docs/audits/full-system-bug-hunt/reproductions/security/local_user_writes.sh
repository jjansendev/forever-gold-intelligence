#!/bin/bash
# Any local process (e.g. another OS user on the same Mac/PC) needs no credential: GET /api/csrf hands out
# the write token to non-browser clients, then every POST works.
B=http://127.0.0.1:8878
T=$(curl -s $B/api/csrf | python3 -c 'import json,sys;print(json.load(sys.stdin)["token"])'); echo "token: ${#T} chars"
curl -s -X POST -H "Content-Type: application/json" -H "X-GoldIntel-Token: $T" -d '{"repo":"someone/else","confirm":true}' $B/api/hub | cut -c1-90; echo
curl -s -X POST -H "Content-Type: application/json" -H "X-GoldIntel-Token: $T" -d '{"name":"DISCORD_WEBHOOK_URL","value":"https://discord.com/api/webhooks/1/x"}' $B/api/secrets | cut -c1-120; echo
