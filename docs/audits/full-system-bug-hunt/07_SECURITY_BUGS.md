# 07 — Security defects (full-system bug hunt, snapshot f739b56)

Agent: security. Read-only audit of `/home/claude/bughunt/src`. Live tests ran only against my own server on port 8878, with a **fresh, empty database** in `work/security/` (no copy of a user DB was needed; all DB files were deleted at the end). Reproduction scripts and their outputs are in `/home/claude/bughunt/work/security/`. Nothing under `src/` was changed (`git status` clean after the run). The relevant existing tests pass: `test_csrf.py` plus the remote, secrets, privacy, logsetup, svparser and hub-validation tests, 77 passed.

## Summary

The defences built for GI-005, GI-006, GI-025, GI-084, GI-085 and GI-086 mostly hold. The tests I ran:

- **Static files:** no path traversal (`..`, `%2e%2e`, `//`, absolute-URI forms all return 404).
- **Localhost checks:** Host check stops DNS rebinding. `Origin: null` and foreign origins are refused. The server never sends CORS headers.
- **SQL:** every SQL f-string uses constants only.
- **Lua data file:** string escaping is correct (checked in liblua).
- **Dashboard:** no `innerHTML`. The CSP is `default-src 'self'`.
- **Downloads:** gzip output is capped and sha256 is checked.
- **Data repo:** restricted to raw.githubusercontent.
- **Secrets:** API keys are never returned by the API, and `settings.env` is written atomically at 0600.
- **Pickle:** used only in memory (BuildMemo); nothing is unpickled from disk.
- **Subprocesses:** every call uses an argv list, with no `shell=True`.

The practical problems are elsewhere:

- **SEC-001:** a percent-encoded path bypasses the GI-084 token rule for costly GETs and the remote view's blocked-route list.
- **SEC-002:** the local API has no authentication at all against other local OS users or processes.
- **SEC-003:** a single non-finite number in a SavedVariables file stalls every import.
- Several lower-impact leaks and permission gaps.

| ID | Sev | Class | Title | Precondition |
|---|---|---|---|---|
| SEC-001 | Medium | CONFIRMED (run) | Percent-encoded `/api/` path bypasses the sensitive-GET token check (GI-084) and the remote view's `BLOCKED_GET` | A page on another port of 127.0.0.1, or a browser without `Sec-Fetch-Site`; or a paired / cookie-sniffing LAN device |
| SEC-002 | Medium | CONFIRMED (run) | No authentication for local clients: any local process or OS user fetches the write token and controls the app | Another local user or process on the same computer |
| SEC-003 | Low | CONFIRMED (run) | One `inf`/`1e999` (or a table key, or a >4300-digit integer) in GoldIntel.lua aborts the whole import, every cycle (GI-087 STILL-OPEN, new impact) | Malicious or buggy other addon, corrupt or hand-edited SV file |
| SEC-004 | Low | CONFIRMED (evidence) | console.log gets unredacted tracebacks (home path / user name); pre-GI-079 server.log content (WoW account name) is kept | Anyone who reads or is sent the logs |
| SEC-005 | Low | CONFIRMED (run) | Backups (full DB copies) and backup dir are 0644/0755 while the DB is 0600 (GI-086 partial) | Other local user, where the parent folders allow it |
| SEC-006 | Low | CONFIRMED (run) | Remote-view listener never closes request DB connections; unauthenticated LAN requests pile up connections/fds | Any LAN device while remote view is on |
| SEC-007 | Low | CONFIRMED (code) | Remote pairing: the global 30/min limit lets a few LAN devices lock the owner out of pairing | LAN device(s) while remote view is on |
| SEC-008 | Low | CONFIRMED (code) | macOS notification: truncation after escaping can leave a trailing `\`, so the AppleScript never compiles; reported as sent anyway | Any deal title or detail ≥ ~199 chars ending in `"`/`\` |
| SEC-009 | Low | CONFIRMED (code) | `watch --remote` sends the bearer token over plain HTTP to any host starting with `localhost`/`127.0.0.1` | User enters such a URL |
| SEC-010 | Low | CONFIRMED (code) | "Forget player names" pseudonymises with a salt stored in the same DB; names stay in backups and free pages | Anyone with the DB or a backup |
| SEC-011 | Low | CONFIRMED (run) | Lua writer: `inf`/`nan` written as identifiers (nil in game); a bool key makes the whole data file fail to load (GI-087 STILL-OPEN, part) | Non-finite float or bool key reaching `to_lua` |
| SEC-012 | Info | POTENTIAL | Keychain save falls back to the argv form (`ps`-visible) whenever the read-back differs | macOS `security -w` output differing from the value |
| SEC-013 | Info | CONFIRMED (code) | Native Mac app opens any URL scheme from `target=_blank` links through NSWorkspace; non-http schemes load in-view | A future attacker-controlled link |
| SEC-014 | Info | CONFIRMED (code) | Discord webhook posts have no `allowed_mentions`: names containing `@everyone` ping the channel | Compromised data repo / item names |
| SEC-015 | Info | HIGH CONFIDENCE (not run; no Docker) | Hosted image build broken: `.dockerignore` excludes `addon/`, but the Dockerfile copies `addon/GoldIntel/GoldIntel.toc` | Hosted deployment |

**Known items re-verified (not new):**

- **GI-026 STILL-OPEN.** Windows updates are checksum-only unless `WINDOWS_SIGNER_THUMBPRINT` is set. Releases still live in the data repo, whose snapshot workflow holds `contents: write` (`data-repo/.github/workflows/snapshot.yml:11-12`).
- **GI-101 STILL-OPEN.** `windows/requirements-build.txt` has no hashes, so the build installs from `.in` without hash checking. Other unpinned parts:
  - actions pinned by tag, not SHA (`ci.yml`, `windows-installer.yml`, `snapshot.yml`);
  - `choco install innosetup` is unpinned and runs in the same job as the signing secrets;
  - the Docker base image is pinned by tag.
- **GI-110 STILL-OPEN.** The container runs as root.
- **GI-027 PARTIAL.** Plain HTTP remains, by design.
- **GI-085:** in code it is effectively fixed (webhook redaction, Keychain via stdin, atomic 0600 `settings.env`), although ISSUE_STATUS still says OPEN.
- **GI-007 (signed updates):** signed git updates are opt-in (`GOLDINTEL_UPDATE_REQUIRE_SIGNED=1`, `appupdate.py:153`), so by default any tag pushed to the repo is installable. This is a residual of GI-007, which is marked DONE.

---

## SEC-001 · Medium · Percent-encoded path bypasses the costly-GET token check and the remote view's blocked list

- **Classification:** CONFIRMED (reproduction run). This is a bypass of the GI-084 fix ("token on costly GETs").
- **Location:**
  - `core/goldintel/api/server.py:2011-2012`: `sensitive_get(u.path, q)` and `content_type_ok(u.path, …)` run on the raw path.
  - `server.py:2034`: dispatch uses `urllib.parse.unquote(u.path)`.
  - `core/goldintel/api/httpguard.py:37-39`: exact string compares.
  - `core/goldintel/api/remote.py:40, 225-227`: `path.startswith(BLOCKED_GET)` on the raw path.
- **Preconditions:**
  - **(a) Main listener:** a page served from `http://127.0.0.1:<other port>` (`Sec-Fetch-Site: same-site` is allowed for GETs), or any web page in a browser that doesn't send `Sec-Fetch-Site`. These are blind GETs: `<img>` or no-cors fetch.
  - **(b) Remote LAN view:** a paired device, or anyone who sniffed its cookie (plain HTTP, GI-027).
- **Reproduction:**
  - `work/security/main_encoded_get.sh`, output in `main_encoded_get.out`, run against my server on 8878:

    ```
    /api/profile?path=/api/status     -> 403 csrf
    /api/%70rofile?path=/api/status   -> 200 {"path": "/api/status", ... profiler output}
    /api/app-update                   -> 403 csrf
    /api/%61pp-update                 -> 200 {...}
    /api/briefing?ai=1                -> 403 csrf
    /api/%62riefing?ai=1              -> 409 "no market data yet" (the handler ran; with data it calls the LLM)
    ```

  - `work/security/remote_bypass.py`, output in `remote_bypass.out`: the real Remote handler with a paired cookie.

    ```
    /api/secrets 403        /api/%73ecrets 200 (keys status)
    /api/advisor/status 403 /api/%61dvisor/status 200
    /api/advisor/history 403 /api/%61dvisor/history?conversation_id=x 200
    /api/alert-settings 403 /api/%61lert-settings 200
    /api/profile 403 csrf   /api/%70rofile?path=/api/status 200
    ```

- **Expected behaviour:** the token rule (GI-084) and the remote blocklist apply to the route actually dispatched.
- **Actual behaviour:** encoding one letter skips both checks.
- **Impact:**
  - **AI briefing:** `GET /api/%62riefing?ai=1` triggers a paid cloud LLM call (the briefing facts are sent to the provider). So does `/api/%70rofile?path=/api/briefing&ai=1`, which runs the briefing uncached under the profiler.
  - **Profiler:** `/api/%70rofile?path=<any GET page>` rebuilds any page uncached. On the real 4.5 GB DB, pages take 30-40 s each (evidence server.log: "pre-built 4 page(s) in 39.2s"). That makes a cheap CPU and lock DoS.
  - **Update check:** `/api/%61pp-update` starts a background git fetch.
  - **Remote view:** paired devices can read what GI-027 meant to hide: secrets status, alert settings and advisor status. They can read advisor history if they know a conversation id.
- **Suggested fix:** unquote the path once, at the top of `_handle`, and use that one string for every check, for the remote blocklist and for routing. Or answer 400 to any `%` in an `/api/` path.

## SEC-002 · Medium · No authentication for local clients: any local process or OS user can control the app

- **Classification:** CONFIRMED (reproduction run).
- **Location:**
  - `core/goldintel/api/server.py:2005-2007`: `GET /api/csrf` hands out the write token to any client that passes the Host/Origin checks. Non-browser clients send no Origin.
  - `server.py:2011`: with no `GOLDINTEL_API_TOKEN`, the CSRF token is the only credential.
  - `server.py:2073-2078`: a bind to 127.0.0.1 never requires a token.
- **Precondition:** another OS user account on the same Mac or PC, or a low-privilege or sandboxed local process. Loopback is reachable by every local user. A same-user attacker is out of scope.
- **Reproduction:** `work/security/local_user_writes.sh`, output in `local_user_writes.out`. With curl and no browser:
  1. Fetch the token: `token: 43 chars`.
  2. `POST /api/hub {"repo":"someone/else","confirm":true}` switches the data repo.
  3. `POST /api/secrets {"name":"DISCORD_WEBHOOK_URL",...}` saves a webhook into `settings.env`.
- **Expected behaviour:** state-changing and private routes need a secret that only the owning user can read (for example a 0600 file in the state folder).
- **Actual behaviour:** any local client has full access.
- **Impact:** another local user can do all of the following:
  - **Fake prices:** point the data repo at their own GitHub repo, which feeds fake prices and money-losing recommendations.
  - **Leak alerts:** set their own Discord webhook to receive the deal alerts.
  - **Change keys and data:** overwrite or delete API keys, restore old backups, start update installs, and purge or alter data.
  - **Read data:** read everything: ledger, characters, gold, cart, settings, advisor answers and `/api/status` paths that include the WoW account folder name.
- **Suggested fix:**
  - Generate a per-install secret into a 0600 file.
  - Have the launcher or the native app pass it to the page, for example as an HttpOnly cookie set by a one-time URL.
  - Require it on `/api/*`, and keep the CSRF token on top of it.

## SEC-003 · Low · One non-finite or huge number in GoldIntel.lua aborts the whole import, every cycle (GI-087 STILL-OPEN, new impact)

- **Classification:** CONFIRMED (reproduction run).
- **Location:**
  - `core/goldintel/companion/svparser.py:19, 75-85`: `inf`, `nan` and `1e999` are accepted as floats. Huge hex integers are accepted. Table keys are used in `hsh[key]` without a hashability check (line 143).
  - `core/goldintel/companion/importer.py:78-82`: `_int()` catches only `TypeError`/`ValueError`, while `int(inf)` raises `OverflowError`.
  - `importer.py:270, 278`: `schema` and `savedAt` are read through `_int`.
- **Precondition:** a malicious or buggy addon (any addon can write the `GoldIntelDB` global in game), a corrupt file, or a hand-edited import.
- **Reproduction:** `work/security/svparse_cases.py`, output in `svparse_cases.out`:

  ```
  savedAt = inf (1e999)     OverflowError: cannot convert float infinity to integer
  schema = inf              OverflowError
  unhashable table key      TypeError: unhashable type: 'list'
  huge decimal int savedAt  ValueError: Exceeds the limit (4300 digits)
  items q=inf               ImportSectionError: items: OverflowError
  ```

- **Expected behaviour:** a bad value is rejected or skipped as one bad record, with a clear SVParseError where applicable.
- **Actual behaviour:** the entire import is rolled back. The file is retried on every watch cycle and fails every time. No scans, mail or sales arrive until the value disappears from the file. The addon keeps its unacknowledged scans, which compounds GI-008.
- **Impact:** data-import denial of service.
- **Suggested fix:**
  - In the parser: reject non-finite numbers, unhashable keys and over-long numerals with SVParseError.
  - In `_int`: catch `OverflowError`.
- Add in-client check C-23 (already listed in GI-087): how WoW Forever serialises `math.huge`.

## SEC-004 · Low · Unredacted tracebacks in console.log; old server.log content keeps the account folder name

- **Classification:** CONFIRMED (from the real evidence, and from code).
- **Location:**
  - `core/goldintel/api/server.py:1995`: `/healthz` answers before the `try`, so a BrokenPipe escapes.
  - `server.py:1930-1947`: `AppServer` doesn't override `handle_error`, so `socketserver` prints raw tracebacks to stderr. The LaunchAgent sends stderr to `console.log` (`macos/install.command:110-111`).
  - `core/goldintel/logsetup.py`: only redacts logging records, and never rewrites old content.
- **Evidence:**
  - `evidence/console.log`: 20+ traceback frames with the full `/Users/<name>/Projects/...` path. Their line numbers (`server.py` 1968, 1988, 1995, 2059) match this snapshot, so they come from current code (BrokenPipe on `/healthz` from the launcher's `curl -m 2`).
  - `evidence/server.log`: 404 lines with the real WoW account folder name (`WTF/Account/<ACCOUNT>/…`) and 592 with the home path. All were written before redaction started at 16:28. Lines after 16:28 show `WTF/Account/***`, so redaction now works, but the old content stays in the file and in its rotations.
- **Impact:** personal identifiers leak in logs that users are asked to send for support.
- **Suggested fix:**
  - Override `handle_error` to log through the redacting logger and to ignore BrokenPipe/ConnectionReset.
  - Move the `/healthz` send inside the try.
  - On first start with redaction, scrub or rotate away older logs.

## SEC-005 · Low · Backups and the backup folder are world-readable while the DB is 0600 (GI-086 partial)

- **Classification:** CONFIRMED (reproduction run).
- **Location:**
  - `core/goldintel/backup.py:147, 171-192`: `mkdir` and `VACUUM INTO` with the default umask; no `_make_private`.
  - Compare `core/goldintel/db/repository.py:133-138, 208`.
- **Reproduction:** `work/security/perms_check.py`, output in `perms_check.out`: backup `.db` files are `0o644`, `status.json` is `0o644` and the backup dir is `0o755`. The DB, the addon-data cache and the data file are `0o600`.
- **Precondition:** another local user, where the parent folders allow traversal. That covers Linux, hosted volumes and custom `GOLDINTEL_DB` paths. The default Mac (`~/Library` is 0700) and Windows (`%LOCALAPPDATA%`) locations mitigate it.
- **Impact:** full copies of the DB (ledger, characters, gold, hashed counterparties) are readable by others.
- **Suggested fix:** create the backup dir as 0700 and chmod each backup, `.partial` file and status file to 0600.

## SEC-006 · Low · Remote-view requests leave their SQLite connections open (unauthenticated LAN clients too)

- **Classification:** CONFIRMED (reproduction run).
- **Location:**
  - `core/goldintel/api/remote.py:180`: a plain `ThreadingHTTPServer`, not `AppServer`, so `App.release_thread()` is never called (compare `server.py:1938-1947`).
  - `remote.py:195-196, 222`: every GET opens the thread's Services/connection to check the cookie, before authentication.
- **Reproduction:** `work/security/remote_fdleak.py`, output in `remote_fdleak.out`. 1000 unauthenticated GETs took open fds from 8 to 131, and still 91 after `gc.collect()`. Each connection also gets up to 16 MB of page cache (`REQUEST_CACHE_KB`).
- **Precondition:** any device on the LAN while the remote view is on.
- **Impact:** memory and fd pressure on the main app process. The Mac LaunchAgent default soft fd limit is 256. A burst of requests is enough. No pairing is needed.
- **Suggested fix:** run the remote listener on `AppServer` (or call `release_thread` in `process_request_thread`), and check the cookie before opening a connection (cache the remote config).

## SEC-007 · Low · Remote pairing: global rate limit allows a LAN lockout of the owner

- **Classification:** CONFIRMED (code analysis).
- **Location:** `core/goldintel/api/remote.py:44, 102-117`. The limits are 30 attempts a minute for everyone together and 5 a minute per IP.
- **Precondition:** 6 or more LAN addresses (several devices, or IP aliases) while the remote view is on.
- **Impact:** the owner's phone gets "Too many attempts" for as long as the attack lasts. Brute force stays infeasible (300 guesses per 10-minute PIN against 10^8 combinations).
- **Suggested fix:** don't let clients that are already limited count toward the global budget, or give the global limiter a small reserve for new IPs. A cheaper alternative is a "pair this device" confirm button in Settings.

## SEC-008 · Low · macOS notification: escaping before truncation breaks the AppleScript; reported as sent anyway

- **Classification:** CONFIRMED (code analysis; osascript not available here).
- **Location:** `core/goldintel/alerts.py:227-232`: `esc = …replace('\\','\\\\').replace('"','\\"')[:200]`. The `runner()` result (return code) is ignored.
- **Mechanism:** when the 200-character cut lands between `\` and the escaped character, the string ends in a lone `\`. That backslash escapes the closing quote and leaves an odd number of string delimiters. The script then never compiles.
- **Not exploitable:** quote parity is always odd, so text can't escape into code. This is not an injection.
- **Impact:** the deal notification is lost silently, while `deal_alert.notified` says `mac` (false success).
- **Suggested fix:** truncate first, then escape. Pass the text through `osascript -e 'on run argv' … argv` arguments instead of string interpolation. Check the return code.

## SEC-009 · Low · `watch --remote` sends the bearer token over plain HTTP to look-alike hosts

- **Classification:** CONFIRMED (code analysis).
- **Location:** `core/goldintel/companion/importer.py:1181`: `url.startswith("http://127.0.0.1")` / `startswith("http://localhost")`.
- **Impact:**
  - A URL like `http://localhost.example.net` or `http://127.0.0.1.nip.io` passes the check, and the `GOLDINTEL_API_TOKEN` is sent in clear text.
  - urllib also follows redirects and forwards the `Authorization` header to the redirect target. This was not run.
- **Suggested fix:** parse the URL and allow `http` only when the hostname is exactly `localhost`, `127.0.0.1` or `::1`. Don't follow redirects for authenticated pushes.

## SEC-010 · Low · "Forget player names" is reversible and leaves copies

- **Classification:** CONFIRMED (code analysis).
- **Location:**
  - `core/goldintel/privacy.py:55-75`: salted SHA-256 truncated to 64 bits, with the salt stored in the same DB (`privacy_salt`).
  - `privacy.py:77-85`: the purge updates rows only.
  - `web/app.js:4166-4168`: the "Forget them" button.
- **Impact:**
  - **Reversible:** anyone holding the DB can recover names by hashing candidate character names from the realm, a small namespace.
  - **Copies remain:** pre-migrate, pre-update and manual backups still hold the plain names, and so do freed SQLite pages (no `secure_delete`, no VACUUM after the purge).
  - **Misleading UI:** the button suggests the names are gone.
- **Suggested fix:** use a keyed HMAC with the key outside the DB (for example in the 0600 state folder), or store nothing. After a purge, VACUUM and offer to prune older backups. Word the UI accordingly.

## SEC-011 · Low · Lua writer: `inf`/`nan` become nil identifiers; a bool key breaks the whole data file (GI-087 STILL-OPEN, part)

- **Classification:** CONFIRMED (reproduction in liblua; the bool-key producer is POTENTIAL, none found).
- **Location:** `core/goldintel/companion/datafile.py:717-742` (`to_lua`: `repr(round(v,4))`, and `f"[{k}]"` for any int including bool).
- **Reproduction:** `work/security/lua_roundtrip.py`, output in `lua_roundtrip.out`.
  - Quotes, backslashes, newlines, `]]` and control characters all round-trip correctly ("all asserts passed"). There is no Lua injection through names, notes or cart reasons.
  - `inf` and `nan` read as nil.
  - `{True: 1}` gives `table index is nil`: the whole GoldIntelData fails to load.
- **Impact:** a value silently disappears in game. In the worst case, one bad key empties the addon's data.
- **Suggested fix:** write non-finite floats as `nil` (or drop them), and reject bool and non-finite keys.
- Separately, a lone surrogate in a name makes `write()` raise `UnicodeEncodeError` (`lua_render_cases.py`), which fails the file write. Encode with `errors="replace"`.

## SEC-012 · Info · Keychain save can fall back to the ps-visible argv form

- **Classification:** POTENTIAL (UNVERIFIED on macOS).
- **Location:** `core/goldintel/secrets_store.py:46-62`.
- **Mechanism:** the stdin form is verified by reading the value back with `security … -w`. On any mismatch the code re-runs `add-generic-password … -w <value>`, which puts the secret on the command line. A mismatch can come from a value that `-w` prints differently (non-ASCII is printed as hex), or from a read-back denied by the item's ACL.
- **Suggested fix:** on a mismatch, fail with a message instead of falling back. Or compare the hex form.

## SEC-013 · Info · Native Mac app opens any URL scheme from new-window links

- **Classification:** CONFIRMED (code analysis).
- **Location:**
  - `macos/GoldIntelApp.swift:113-117`: `createWebViewWith` calls `NSWorkspace.shared.open(url)` for any scheme.
  - `GoldIntelApp.swift:91-100`: non-http(s) schemes such as `file:` and `data:` are allowed in-view.
- **Current exposure:** none attacker-controlled. Guide links are https-only (`services.py:1417`) or built from YouTube ids.
- **Impact:** defence in depth only.
- **Suggested fix:** allow only `http`/`https` in both delegates.

## SEC-014 · Info · Discord alerts can ping @everyone

- **Classification:** CONFIRMED (code analysis).
- **Location:** `core/goldintel/alerts.py:244-254`: the payload has no `allowed_mentions`.
- **Impact:** item names come from Blizzard data or the data repo (GI-006 trust model). An item name containing `@everyone`/`@here` would ping everyone on the user's Discord server.
- **Suggested fix:** add `"allowed_mentions": {"parse": []}`.

## SEC-015 · Info · Hosted image can't be built

- **Classification:** HIGH CONFIDENCE (not run; Docker is not available).
- **Location:** `.dockerignore:9` (`addon`) and `Dockerfile:14` (`COPY addon/GoldIntel/GoldIntel.toc …`).
- **Impact:** the build context excludes `addon/`, so the COPY fails and Render/Railway deploys break. This is a deployment defect, recorded here because the hosted mode is the token-auth path.
- **Suggested fix:** add `!addon/GoldIntel/GoldIntel.toc` to `.dockerignore`.

---

## Verified safe (tested or traced; no finding)

- **Static files** (`server.py:2051-2057`):
  - `..`, `%2e%2e`, `..%2f`, `//etc/passwd`, `/app.js/../../core/...` and absolute-URI request lines all return 404.
  - A request with no Host header is refused 403 on `/api/`.
- **DNS rebinding:** `host_ok` allows only 127.0.0.1, localhost and ::1. **CSRF on POST:** JSON Content-Type plus the per-boot token are required. `Origin: null` and foreign Origin/Referer are refused. The server sends no CORS headers. **Bearer compare** is constant-time.
- **SQL:** every f-string or format SQL uses only constants. I checked `maintenance.py`, `ledger.py`, `services.py:326/1499`, `hub.py:272`, `house_match.py`, `importer.py:173/765`, `route_value.py`, the `repository.py` migrations and `flow.py`/`demand.py` column lists. User values are always bound parameters.
- **Dashboard XSS:** `web/app.js` has no `innerHTML` (the 2 matches are comments). Every value goes through `h()` as a text node or attribute, and the Markdown renderer builds text nodes. The CSP `default-src 'self'` blocks `javascript:` hrefs and inline script. LLM output, item and character names and remote data are rendered as text.
- **Lua injection:** strings are escaped correctly (see SEC-011).
- **Data repo:**
  - raw.githubusercontent only, and a different repo needs `confirm` (`hub.py:58-80`, `server.py:1782-1806`);
  - manifest paths are validated (`hub_validate.py:60`);
  - sha256 is checked per file;
  - gunzip is capped per type;
  - HTTP responses are capped at 64 MB.
  - The manifest itself is unsigned (GI-006, accepted).
- **Deserialisation:** BuildMemo pickles in memory only (`datafile.py:324-342`), never from disk. The addon-data cache is JSON with validated int-key paths. The warm process talks JSON over pipes.
- **Commands:**
  - no `shell=True` anywhere;
  - git arguments come from `v[0-9]*` tags or `@{u}`;
  - `restart_argv` re-execs the same interpreter;
  - Windows toast text and the Authenticode file path go through environment variables;
  - the Keychain stdin form uses a hex value and constant names.
- **Privacy switch:** both provider paths (`provider_from_settings`, `provider_from_env`) honour `privacy.cloud_llm` and `GOLDINTEL_NO_CLOUD_LLM`. The Ollama URL must be localhost (`server.py:1153-1155`). API keys are refused in the `llm` setting.
- **Secrets:** API responses show only booleans and the last 4 characters of the client id. `settings.env` is written via mkstemp at 0600 with `os.replace`. Redaction covers env secrets, Bearer tokens, webhook paths, `key=` values, home paths and WTF/Account folders (current lines in the evidence logs are masked).
- **CI:**
  - no `pull_request_target`;
  - inputs (`RELEASE_INPUT`, `CHANGES`, `SIGNER`) pass through env, not `${{ }}` in scripts;
  - the version is regex-validated;
  - the `GI_EOF` heredoc can't be terminated by a commit subject (each line is prefixed with `- `);
  - CI has `contents: read`;
  - the PFX is written to RUNNER_TEMP and deleted.
- **Windows:** the installer is per-user (`PrivilegesRequired=lowest`, `{localappdata}`). Authenticode is checked when a thumbprint is set. Installer asset names must match `GoldIntel-Setup*.exe`.
- **Handler robustness:** a `Content-Length` with letters or a huge value gives 400/413. Chunked bodies get 411. Sockets time out after 30 s. At most 64 connection slots. Deep JSON nesting gives a generic 500.

## Appendix A — Reproductions (all under `/home/claude/bughunt/work/security/`)

| Script | Output | Finding |
|---|---|---|
| `main_encoded_get.sh` | `main_encoded_get.out` | SEC-001 (main listener) |
| `remote_bypass.py` | `remote_bypass.out` | SEC-001 (remote view); cookie flags `HttpOnly; SameSite=Strict`, 1-year Max-Age |
| `local_user_writes.sh` | `local_user_writes.out` | SEC-002 |
| `svparse_cases.py` | `svparse_cases.out` | SEC-003 |
| `perms_check.py` | `perms_check.out` | SEC-005 |
| `remote_fdleak.py` | `remote_fdleak.out` | SEC-006 |
| `lua_roundtrip.py`, `lua_render_cases.py` | `lua_roundtrip.out` | SEC-011, Lua escaping verified |
| `env.sh` | — | isolated env: workers off, HOME redirected, Keychain off, port 8878 |

The server ran on 8878 with a fresh DB, which was deleted afterwards. The static-traversal and header tests were curl/nc one-liners (results in "Verified safe").

## Appendix B — Per-file inspection register (security scope)

| File | Status | Findings |
|---|---|---|
| core/goldintel/api/server.py | inspected (routing, `_handle`, static, CSRF wiring, every POST handler, the GET handlers with side effects, serve/bind) | SEC-001, SEC-002, SEC-004 |
| core/goldintel/api/httpguard.py | inspected | SEC-001 |
| core/goldintel/api/remote.py | inspected | SEC-001, SEC-006, SEC-007 |
| core/goldintel/api/warmproc.py | partially (spawn, protocol) | — |
| core/goldintel/appupdate.py | inspected | GI-007 residual (signing opt-in) |
| core/goldintel/secrets_store.py | inspected | SEC-012 |
| core/goldintel/logsetup.py | inspected | SEC-004 |
| core/goldintel/privacy.py | inspected | SEC-010 |
| core/goldintel/alerts.py | partially (notify, watcher) | SEC-008, SEC-014 |
| core/goldintel/backup.py | partially (create, resolve, restore request/apply, status) | SEC-005 |
| core/goldintel/cli.py | partially (env loader, args) | — |
| core/goldintel/companion/svparser.py | inspected | SEC-003 |
| core/goldintel/companion/importer.py | partially (import_export, `_int`, push_export, watch, numeric reads) | SEC-003, SEC-009 |
| core/goldintel/companion/datafile.py | partially (Lua render, atomic write, cache, memo/pickle, child build) | SEC-011 |
| core/goldintel/companion/autowatch.py | partially (status/path fields) | (path in /api/status: part of SEC-002 impact) |
| core/goldintel/sources/hub.py | inspected (sync, history, URL rules) | — |
| core/goldintel/sources/hub_validate.py | partially (path/manifest checks) | — |
| core/goldintel/sources/http.py | inspected | SEC-009 (redirect note) |
| core/goldintel/advisor/providers.py | inspected | — |
| core/goldintel/advisor/advisor.py | partially (tools read-only, writes) | — |
| core/goldintel/guides/service.py, services.py add_guide_link | partially (URL validation) | — |
| core/goldintel/services.py, ledger, maintenance, farming, market/*, flipping/*, gear/*, crafting/*, house_match, repository.py, app_repo.py, writer.py, worth.py, safeguards.py, questdb.py, itemstats.py | grep-audited for f-string SQL, subprocess, eval, pickle and file paths; business logic belongs to other agents | — |
| core/goldintel/db/repository.py | partially (`_make_private`, migrations' dynamic SQL) | SEC-005 (comparison) |
| web/app.js | grep-audited (innerHTML, href, eval, open, location) plus `h()` and Markdown helpers | — |
| web/index.html | inspected | — |
| web/app.css | excluded (no code) | — |
| macos/GoldIntelApp.swift | partially (navigation delegates, prelaunch) | SEC-013 |
| macos/app-launcher.sh, install.command, uninstall.command, start-mac.command | inspected (install, uninstall partially) | — (PATH prepends Homebrew dirs; same-user only, Info) |
| windows/goldintel_win.py | inspected | GI-026 STILL-OPEN |
| windows/installer.iss | partially | — |
| windows/release_decide.sh | inspected | — |
| windows/requirements-build.in / .txt | inspected | GI-101 STILL-OPEN |
| .github/workflows/ci.yml, windows-installer.yml | inspected | GI-101 STILL-OPEN |
| data-repo/.github/workflows/snapshot.yml | inspected | GI-026 (contents: write) |
| data-repo/fetch.py, recipes.py, lifecycle.py | grep-audited (token handling, network) | — |
| Dockerfile, .dockerignore, render.yaml, .env.example, .gitignore | inspected | SEC-015, GI-110 |
| evidence/server.log, evidence/console.log | scanned for keys, tokens, paths and names | SEC-004 (no API keys or tokens found) |
| evidence/GoldIntelData.lua | scanned (paths, tokens) | — (only the 127.0.0.1:8765 back-link) |
| addon/GoldIntel/*.lua | excluded: no network or file access in the WoW sandbox. Security relevance is via SV content, covered from the parser side (SEC-003) | — |
| core/tests/*, tools/* | excluded except running `test_csrf` + remote/secrets/privacy/logsetup/svparser/hub-validation tests (77 passed) and using `tools/luarun.py` | — |

## Appendix C — In-client / platform checks to add

- **C-23 (GI-087):** how WoW Forever 1.60.1 writes `math.huge` and NaN into SavedVariables (`inf`, `1.#INF`, `nan`?). This decides whether SEC-003 can occur without a foreign addon.
- **macOS:** the open-file limit of the LaunchAgent (`launchctl limit maxfiles`), for SEC-006.
- **macOS:** whether `security find-generic-password -w` prints non-ASCII values as hex (SEC-012).
