# Security

What protects the app on your computer, what changed for you, and what only you (the maintainer) can still do.
Privacy (what leaves the computer) is in `docs/PRIVACY.md`; hosting in `docs/DEPLOYMENT.md`.

## Signing in to the local dashboard (GB-042)
The app listens on `127.0.0.1:8765`. Every program and every other user account on the computer can reach that
address. Before this change, any of them could read your data and change settings (data repo, API keys, webhook).
Now the API answers only clients that hold this install's secret:

- **The secret** is `local-auth.key` next to the database. Only your user can read it (permissions 600).
  Mac: `~/Library/Application Support/GoldIntel/`. Windows: `%LOCALAPPDATA%\GoldIntel\`. From source: the folder of `--db`.
  It is created the first time the server starts.
- **Browsers** sign in with a one-time link (`/auth/login?t=…`). It is valid for 2 minutes and works once. It sets an
  HttpOnly, SameSite=Strict cookie, so the browser stays signed in for 30 days. After that, `http://127.0.0.1:8765/`
  (a bookmark) keeps working in that browser.
- **Scripts and the CLI** send `Authorization: Bearer <contents of local-auth.key>`.
  `watch --remote http://127.0.0.1:8765` reads the secret itself (same `--db`).
- **The page token (CSRF)** stays on top for browsers. A web page on another site still can't make your browser
  change anything.
- **Still open:** `/healthz` and the dashboard's static files (HTML, JS, CSS). They contain no data.
- **The recovery page** (shown when the database can't be opened) needs the same sign-in to restore or replace the
  database.

### How you open the dashboard now
| Where | What to do |
|---|---|
| Mac, Gold Intel app | Open the app as before. **After this update, run `macos/install.command` once more.** The app and its launcher are rebuilt there; the old ones open the dashboard without signing in and show "Open Gold Intel from its app to sign in". |
| Windows | Open Gold Intel from the Start menu or desktop as before (the launcher signs the window in). |
| Any OS, from source | `python3 -m goldintel.cli serve`, then `python3 -m goldintel.cli open-dashboard` in another window. `--print` prints the link instead. Use the same `--db` as the server (Mac/Windows installs are found by themselves). |
| `start-mac.command` | As before; it opens the signed-in dashboard. |
| Another browser, or "Open in Browser" in the Mac app's View menu | The Mac menu item opens a fresh link. Otherwise use `open-dashboard`. |

To sign every browser out: quit Gold Intel, delete `local-auth.key`, start it again. A new secret is made. Pseudonyms
of other players' names start fresh as well (`docs/PRIVACY.md`).

The launchers never put the one-time link on a command line, where another user of a Mac could read it with `ps` and use
it first. Instead they open a private page that forwards to the link (`open-dashboard.html` beside the secret, 600).
The Mac app makes the link itself.

### What this does not protect against
- **Programs running as your own user.** They can read the secret, like they can read the database.
- **Other programs on `127.0.0.1`.** Browsers send cookies to every port of a host. A program of another user that
  listens on another port of `127.0.0.1` would receive the session cookie if you open that program's page in the same
  browser. That cookie works only for this install. Deleting `local-auth.key` revokes it.

## Other hardening in this release
- **GB-041:** checks and routing use one decoded path. `/api/%70rofile` is now `/api/profile` for the page-token rule
  (GI-084) and for the remote view's blocked list. A path that decodes to control characters gets 400.
- **GB-103:** the server no longer prints raw tracebacks to `console.log`. They go to the log with secrets and home paths
  masked. Old lines in `server.log`, its rotations and `console.log` are masked at start.
- **GB-104:** the backup folder is 700, and backups and status files are 600. Backups made by older versions are fixed
  at start. A restored database stays 600.
- **GB-105:** the remote view closes its database connections. Unpaired devices are answered without touching the
  database.
- **GB-106:** a device that hasn't failed a PIN can still pair when others use up the shared limit. **New PIN** clears
  every limit.
- **Notifications:**
  - **GB-107, GB-101:** a Mac or Windows notification counts as sent only when it was shown. On the Mac the text goes
    in as arguments, never into the script.
  - **GB-153:** Discord alerts can't ping `@everyone`.
- **GB-108:** `watch --remote` sends its token only over https, to `127.0.0.1`/`localhost`, or with `--allow-http-lan`
  to a private LAN address. It never follows redirects.
- **GB-109:** names are pseudonymised with a key kept outside the database (`docs/PRIVACY.md`).
- **GB-151:** a Keychain save that can't be confirmed fails with a message. It never retries with the key on the command line.
- **GB-152:** the Mac app opens only http(s) links. `file:`, `data:` and other apps' URL schemes are refused.
- **GI-110:** the hosted container runs as an unprivileged user (`docs/DEPLOYMENT.md`, "Container user").
- **Workflows:** the data repo's snapshot workflow holds only `contents: write` on its one job (nothing at the workflow
  level). Checkouts keep no token on disk. The app's workflows are `contents: read`.

## Maintainer actions still open (decision 10)
These need something only you have. The app is ready for each.

| Item | What you need to do | Where |
|---|---|---|
| **GI-026** Windows code signing | Buy a code-signing certificate. Add the secrets and the `WINDOWS_SIGNER_THUMBPRINT` variable, then publish one signed release. Until then, Windows updates are checked by sha256 only. | `docs/WINDOWS.md` → Signing; `docs/RELEASE_CHECKLIST.md` R1 |
| **GI-101** pinned build dependencies | On a machine with network access, run `python tools/lock_build_deps.py` and commit `windows/requirements-build.txt` with its hashes. The build then installs with `--require-hashes`. (Optional, same spirit: pin the workflow actions to commit SHAs, and the Docker base image to a digest.) | `docs/WINDOWS.md` → pinned build tools; `docs/RELEASE_CHECKLIST.md` R2 |
| **GI-007** signed Mac updates | Decide whether Mac updates must be signed tags. If yes, sign release tags (`git tag -s`), and set `GOLDINTEL_UPDATE_REQUIRE_SIGNED=1` in `settings.env` on each Mac that should refuse unsigned ones. It is off by default, so any tag pushed to the repo can be installed. | `docs/INSTALLATION.md` → Updating |
