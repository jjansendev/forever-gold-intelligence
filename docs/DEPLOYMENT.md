# Deploying (Railway or Render)

The server is a long-running process with a SQLite database, so it needs a host with a **persistent disk**. Vercel's serverless functions don't keep files between requests, so they aren't a fit without a database rewrite.

Both hosts below build the repo's `Dockerfile`. The database lives at `/data/goldintel.db` on a mounted volume.

## Environment variables
| Variable | Required | Notes |
|---|---|---|
| `GOLDINTEL_API_TOKEN` | **yes** | 24+ random characters. The server refuses to start publicly without it. You enter it once in the dashboard's sign-in box. |
| `GOLDINTEL_SYNC_MINUTES` | no | e.g. `60`: pulls Blizzard auction data on a schedule (minimum 15). Needs the two Blizzard variables below. |
| `BLIZZARD_CLIENT_ID`, `BLIZZARD_CLIENT_SECRET` | for sync | from develop.battle.net |
| `GOLDINTEL_LLM_PROVIDER`, `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` | no | AI advisor model; without them the advisor runs rule-based |
| `EVERLOOT_API_KEY` | no | higher Everloot rate limit |

`PORT`, `GOLDINTEL_HOST=0.0.0.0` and `GOLDINTEL_DB=/data/goldintel.db` are already set by the Dockerfile (the host may override `PORT`).

Generate a token with `python3 -c "import secrets; print(secrets.token_urlsafe(32))"`.

## Render
1. New → **Blueprint** → choose this GitHub repo. Render reads `render.yaml`.
2. Fill in the prompted secrets. `GOLDINTEL_API_TOKEN` is generated for you; copy it from the service's Environment tab.
3. Check that the plan in `render.yaml` supports persistent disks, and change it if Render asks you to.
4. **Disk size:** `render.yaml` asks for 1 GB, which is too small for long use: databases measured 1.4–1.7 GB after a few weeks and grow with every hourly snapshot (about 4.5 GB at 16 M observations). Render bills per GB; 10 GB is a comfortable start. A disk can grow later but not shrink. When it is full, SQLite writes fail: imports and syncs stop, reading keeps working. Shorter raw retention keeps it smaller (`GOLDINTEL_RAW_RETENTION_DAYS`, default 21; `GOLDINTEL_BLIZZARD_RETENTION_DAYS`, default 4).

## Railway
1. New Project → **Deploy from GitHub repo** → choose this repo. Railway detects the `Dockerfile`.
2. Service → **Variables**: add the variables above.
3. Service → **Volumes**: add a volume mounted at **`/data`**.
4. Service → **Settings**: set the health check path to `/healthz` and generate a public domain.

## Getting your addon data online
The addon writes `GoldIntel.lua` on your PC. Send it to the hosted app in either of two ways:
- **Dashboard:** Settings → Import data → choose `GoldIntel.lua`.
- **Automatic:** run the watcher on your PC. It pushes the file each time WoW saves it:
  ```bash
  cd core
  GOLDINTEL_API_TOKEN=<your token> python3 -m goldintel.cli watch \
    ".../_forever_/WTF/Account/<ACCOUNT>/SavedVariables/GoldIntel.lua" --remote https://<your-app-domain>
  ```

## Security notes
- All `/api/*` routes require `Authorization: Bearer <token>`. Only `/healthz` is open, and it returns `{"ok": true}` and nothing else.
- Keep the token secret. Anyone with it can read your character, ledger and market data.
- Back up `/data/goldintel.db` occasionally; volume snapshots are host-specific.
- In hosted mode error responses carry no file names or line numbers; details go to the service log (stdout, timestamped, secrets masked).
- The container runs as root so a freshly mounted volume is writable without extra setup (GI-110, accepted for now: the image holds only this app). TLS is the host's (Render and Railway serve HTTPS).
