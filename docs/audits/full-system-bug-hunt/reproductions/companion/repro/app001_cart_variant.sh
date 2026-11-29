#!/bin/bash
# APP-001: "+ Cart" on a variant item page sends id NaN -> null; the server drops the line silently.
B=http://127.0.0.1:8874
KEY='9974|bz:12760;'
node -e "const key=process.argv[1]; const id=+String(key).split(':')[0]; console.log('client id =', id, ' JSON =', JSON.stringify({id}))" "$KEY"
TOK=$(curl -s $B/api/csrf | python3 -c 'import json,sys;print(json.load(sys.stdin)["token"])')
H=(-H "Content-Type: application/json" -H "X-GoldIntel-Token: $TOK" -H "Origin: $B")
echo "before:"; curl -s $B/api/cart | python3 -c 'import json,sys;print(len(json.load(sys.stdin)["items"]),"items")'
curl -s "${H[@]}" -X POST $B/api/cart -d '{"items":[{"k":"ctest1","group":"item","id":null,"name":"x","q":10,"max":100,"from":"alliance","to":"","sell":0}],"send":false,"market":"forever.us.house-114"}' | python3 -c 'import json,sys;d=json.load(sys.stdin);print("POST /api/cart ->", "saved", d.get("saved"), "items", len(d["items"]))'
