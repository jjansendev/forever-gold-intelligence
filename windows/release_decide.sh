#!/usr/bin/env bash
# Decides what the Windows build should do (run by the "decide" job of windows-installer.yml).
#   tag vX.Y.Z or "Publish as version" X.Y.Z -> build + publish exactly that version
#   "Publish as version" = test             -> build only (artifact), nothing published
#   manual run with an empty input           -> publish the next version, but only if something that
#                                               ships in the Windows app changed since the last release
#   nightly schedule                         -> the same check, but a test build only: never publishes
#                                               (releases come only from a tag or a person's manual run, GI-028)
# Next version: the addon's TOC version (the one version source, GI-083) when it's ahead of the last
# release, else last + 1 patch (a Windows-only fix without an addon version change).
set -euo pipefail
REPO=jjansendev/Gold-Intel-Database
SHIPS=(core/goldintel web addon/GoldIntel windows)          # what goes into the installer
out() { echo "$1=$2" >> "$GITHUB_OUTPUT"; echo "$1=$2"; }

input="$(echo "${RELEASE_INPUT:-}" | tr -d '[:space:]' | sed 's/^v//')"
if [[ "${GITHUB_REF:-}" == refs/tags/v* ]]; then input="${GITHUB_REF_NAME#v}"; fi

if [[ "$input" == "test" ]]; then
  toc=$(sed -n 's/^## Version: *//p' addon/GoldIntel/GoldIntel.toc | tr -d '\r')
  out build true; out publish false; out version "$toc.$GITHUB_RUN_NUMBER"; out notes ""
  exit 0
fi
if [[ -n "$input" ]]; then
  [[ "$input" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "::error::Version must look like 1.2.3 (got '$input')"; exit 1; }
  out build true; out publish true; out version "$input"; out notes ""
  exit 0
fi

# Automatic: compare with the latest published release.
rel=$(gh api "repos/$REPO/releases/latest" 2>/dev/null || echo '{}')
tag=$(echo "$rel" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("tag_name") or "")')
body=$(echo "$rel" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("body") or "")')
last_sha=$(echo "$body" | grep -oE 'Built from [0-9a-f]{40}' | tail -1 | awk '{print $3}' || true)
last="${tag#app-v}"

if [[ -n "$last_sha" ]] && git cat-file -e "$last_sha^{commit}" 2>/dev/null; then
  changed=$(git diff --name-only "$last_sha" HEAD -- "${SHIPS[@]}" | grep -v '^core/tests/' || true)
  if [[ -z "$changed" ]]; then
    echo "Nothing that ships in the Windows app changed since $last ($last_sha); no build."
    out build false; out publish false; out version ""; out notes ""
    exit 0
  fi
  notes=$(git log --no-merges --pretty='- %s' "$last_sha"..HEAD -- "${SHIPS[@]}" | head -25)
else
  notes=$(git log --no-merges --pretty='- %s' -15 -- "${SHIPS[@]}")
fi

toc=$(sed -n 's/^## Version: *//p' addon/GoldIntel/GoldIntel.toc | tr -d '\r')
next=$(python3 - "$last" "$toc" <<'PY'
import sys
def t(v):
    try: return tuple(int(x) for x in v.split(".")[:3]) + (0,) * (3 - len(v.split(".")[:3]))
    except ValueError: return None
last, toc = t(sys.argv[1]) if sys.argv[1] else None, t(sys.argv[2]) or (0, 1, 0)
if last is None: print("%d.%d.%d" % toc)
elif toc > last: print("%d.%d.%d" % toc)          # the addon (TOC) version is the app version (GI-083)
else: print("%d.%d.%d" % (last[0], last[1], last[2] + 1))
PY
)
if [[ "${GITHUB_EVENT_NAME:-}" == "schedule" ]]; then
  out build true; out publish false; out version "$next"
  { echo "notes<<GI_EOF"; echo "$notes"; echo "GI_EOF"; } >> "$GITHUB_OUTPUT"
  echo "Nightly: test build of $next (not published; push a tag v$next or run the workflow by hand to release)"
  exit 0
fi
out build true; out publish true; out version "$next"
{ echo "notes<<GI_EOF"; echo "$notes"; echo "GI_EOF"; } >> "$GITHUB_OUTPUT"
echo "Publishing $next (last release: ${last:-none})"
