#!/bin/bash
# Sensitive GETs (profile, app-update, briefing?ai=1) need the CSRF token; the check runs on the raw
# path, routing on the unquoted path. Sec-Fetch-Site: same-site = a page on another port of 127.0.0.1.
B=http://127.0.0.1:8878
for p in /api/profile?path=/api/status /api/%70rofile?path=/api/status /api/app-update /api/%61pp-update "/api/briefing?ai=1" "/api/%62riefing?ai=1"; do
  printf '%-40s ' "$p"; curl -s -H "Sec-Fetch-Site: same-site" -w ' -> HTTP %{http_code}\n' "$B$p" | cut -c1-110 | tr '\n' ' '; echo
done
