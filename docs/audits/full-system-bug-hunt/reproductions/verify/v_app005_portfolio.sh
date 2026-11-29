#!/bin/bash
# APP-005: Portfolio "Unrealized" KPI = open_value_live - open_cost; a position without a live price adds its cost but 0 value.
B=http://127.0.0.1:8873
TOK=$(curl -s $B/api/csrf | python3 -c 'import json,sys;print(json.load(sys.stdin)["token"])')
curl -s -X POST -H "Content-Type: application/json" -H "X-GoldIntel-Token: $TOK" -H "Origin: $B" $B/api/portfolio \
  -d '{"market_id":"forever.us.pvp.horde","item_key":"999999","quantity":10,"unit_cost":"1g"}'; echo
curl -s $B/api/portfolio | python3 -c '
import json,sys; d=json.load(sys.stdin)
for p in d["positions"]:
    if p["status"]=="open": print("pos", p["item_key"], "cost", p["cost"], "current_value", p["current_value"], "unrealized", p["unrealized"], "live", p["price_live"])
print("open_cost", d["open_cost"], "open_value_live", d["open_value_live"], "-> page KPI Unrealized =", d["open_value_live"]-d["open_cost"], "(sub-label: stale positions excluded)")'
