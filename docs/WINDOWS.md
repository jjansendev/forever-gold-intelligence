# Gold Intel on Windows

## For the person installing it
1. Run **GoldIntel-Setup-x.y.z.exe**. Windows may show "Windows protected your PC" while the installer isn't code-signed: click **More info → Run anyway**. No admin rights needed; it installs for your user only.
2. Keep **Run in the background when I sign in** ticked. That's what imports your scans while you play.
3. Gold Intel opens. It looks for World of Warcraft (registry, then the usual folders). If it can't find it, it asks you to pick the folder that contains `_forever_`.
4. It offers to install the **Gold Intel addon**. Click Yes, then start (or fully restart) WoW and enable the addon.
5. Auction data for every house arrives on its own from the shared data repo; no API keys needed.

**Day to day:** scan at the AH in game → click **Save now** in the popup → the dashboard updates within seconds. Open Gold Intel from the Start menu.

**Updating:** automatic. Gold Intel checks for a new version when it opens and every 6 hours; when there is one it asks (or shows **⬆ Update to x.y.z** in the top bar, and Settings → App updates). Click it and Gold Intel downloads the installer, checks it against its published checksum, installs silently and reopens in about a minute. Your data, keys and choices are kept. It then offers to update the addon when that changed; restart WoW afterwards. Saying "No" is remembered for 3 days per version.

**Where things live**
| What | Where |
|---|---|
| Program | `%LOCALAPPDATA%\Programs\Gold Intel` |
| Database, API keys (`settings.env`), settings | `%LOCALAPPDATA%\GoldIntel` |
| Logs | `%LOCALAPPDATA%\GoldIntel\logs\server.log` (timestamped, 2 MB × 3 kept, keys and your user folder masked) |
| Dashboard window profile | `%LOCALAPPDATA%\GoldIntel\window` |

API keys entered in Settings → API keys are saved to `settings.env` in your own profile folder (only your Windows account can read it). They aren't in the Windows Credential Manager.

The dashboard opens in an Edge app window (Chrome or Brave if Edge is missing, else your default browser). Desktop notifications for deals use Windows' own notifications (shown as coming from Windows PowerShell).

**Uninstall:** Settings → Apps → Gold Intel. Your data folder is kept; delete `%LOCALAPPDATA%\GoldIntel` to remove it.

## For the maintainer: shipping a version
One-time setup (lets the private build publish to the public repo):
1. GitHub → your avatar → **Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**.
   Repository access: **Only select repositories → Gold-Intel-Database**. Permissions → Repository permissions → **Contents: Read and write**. Pick an expiry (up to a year; GitHub emails before it lapses).
2. In **forever-gold-intelligence → Settings → Secrets and variables → Actions → New repository secret**: name `DATA_REPO_TOKEN`, value the token.

Releasing is a deliberate step (GI-028): a release is published only when you push a tag `vX.Y.Z` or run the workflow by hand (below). Every push and pull request runs the **Tests** workflow (`.github/workflows/ci.yml`: the Python tests and the addon's Lua tests, on Lua 5.1 (required) and on Lua 5.4 with the 5.1 emulation layer); the Windows build runs the same tests first and its own Windows pytest is blocking too, so a failing test stops the build and the release. Make "Tests" a required status check for `main` (Settings → Branches → Branch protection) so a red run also blocks merging. The nightly run (~3:17 AM Toronto) only makes a test build when something that goes into the Windows app (`core/goldintel`, `web`, `addon/GoldIntel`, `windows`) changed; it never publishes. Installed copies pick up a published release within 6 hours. The same tags are what Mac installs follow by default (Settings → App updates → releases only).

Version numbers: the addon's version (the `## Version:` line in `GoldIntel.toc`) is the project's one version (`python3 tools/check_version.py`). When it is ahead of the last release, the next release is exactly that version; otherwise (a Windows-only fix) the patch number goes up from the last release (0.12.1, 0.12.2, ...).

Doing it by hand: **Actions → Build Windows installer → Run workflow**. Leave the box empty to release now if the app changed, type a version (e.g. `0.9.0`) to publish exactly that, or `test` for a build that isn't published. Pushing a tag `v0.9.0` also publishes that version.

Copies installed before 0.7.0 have no updater: send that one installer by hand (Releases page of Gold-Intel-Database).

## For the maintainer: building the installer
GitHub Actions builds it on a Windows machine: **Actions → Build Windows installer → Run workflow**. When it finishes, download **GoldIntel-Setup-…** from the run's Artifacts (kept 30 days) and send the .exe. Leave the version empty for a test build: it's kept as a run artifact and not published.

The workflow runs the tests, builds `GoldIntel.exe` with PyInstaller (`windows/goldintel_win.py`: launcher, background service, addon installer), **self-tests the built program** (starts its server, loads the dashboard and API, checks the bundled addon), then packages it with Inno Setup (`windows/installer.iss`). Tagged builds use the tag as the version (`v0.7.1` → `0.7.1`); test builds use the addon version plus the run number (`0.6.0.3`), which never counts as newer than a release.

## For the maintainer: pinned build tools (GI-101)
The build installs PyInstaller and pytest from `windows/requirements-build.txt` with `pip install --require-hashes`, so only
the exact files that were locked can be installed. That file is generated from `windows/requirements-build.in` (exact
versions) by `python tools/lock_build_deps.py` on any computer with internet access; commit the result. Until it holds
hashes the build installs the exact versions from the `.in` file and prints a warning. To move to a newer PyInstaller:
change the `.in` file, re-run the script, commit both.

## For the maintainer: signing updates (GI-026)
Today an update is trusted when its sha256 matches the `.sha256` file published next to it in the same release, so anyone
who can publish a release (the `DATA_REPO_TOKEN`) could ship code. Code signing closes that: installed copies then accept
only installers signed with **your** certificate. The app side is built in and fails closed; it turns on in two steps, and
unsigned builds keep working until you do them.

1. **Get a code-signing certificate** (an OV or EV "code signing" certificate from a public CA such as DigiCert, Sectigo or
   SSL.com, or Azure Trusted Signing). Export it with its private key as a `.pfx` file with a password.
2. **Add it to the build** (forever-gold-intelligence → Settings → Secrets and variables → Actions):
   - secret `WINDOWS_SIGN_PFX_BASE64`: the `.pfx` as base64 (PowerShell:
     `[Convert]::ToBase64String([IO.File]::ReadAllBytes("cert.pfx")) | Set-Clipboard`);
   - secret `WINDOWS_SIGN_PFX_PASSWORD`: its password.
   The next build signs the installer with `signtool` (SHA-256, timestamped). Publish one release like this: copies
   installed before still update to it (they check the checksum only).
3. **Pin the certificate**: find its thumbprint (PowerShell: `(Get-PfxCertificate cert.pfx).Thumbprint`, 40 hex
   characters) and add it as a repository **variable** (not a secret) `WINDOWS_SIGNER_THUMBPRINT`. From the next release on,
   the built app contains the thumbprint and refuses any update that is not validly signed by exactly that certificate
   (`goldintel_win.py` `verify_signature`, using Windows' own `Get-AuthenticodeSignature`); the build itself fails if the
   installer it made isn't signed by it, so you can't publish a release your users would refuse.
4. **Replacing the certificate** (renewal usually gives a new thumbprint): set the variable to both thumbprints, old
   first, separated by a comma (`OLD,NEW`), and publish one release still signed with the **old** certificate; installed
   copies accept it and learn both. Then switch the secrets to the new `.pfx`, set the variable to the new thumbprint only,
   and release as usual. Skipping the first step means copies on older versions refuse the update and need the installer
   by hand.

`GOLDINTEL_UPDATE_SIGNER` (thumbprints, comma-separated) on a PC overrides the built-in value, for testing.
Still to do on the release side: publish app releases from a separate repo or token, and pin the workflow's actions by
commit SHA.

