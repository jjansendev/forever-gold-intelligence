# Gold Intel on Windows

## For the person installing it
1. Run **GoldIntel-Setup-x.y.z.exe**. Windows may show "Windows protected your PC" because the installer isn't code-signed: click **More info → Run anyway**. No admin rights needed; it installs for your user only.
2. Keep **Run in the background when I sign in** ticked. That's what imports your scans while you play.
3. Gold Intel opens. It looks for World of Warcraft (registry, then the usual folders). If it can't find it, it asks you to pick the folder that contains `_forever_`.
4. It offers to install the **Gold Intel addon**. Click Yes, then start (or fully restart) WoW and enable the addon.
5. Auction data for every house arrives on its own from the shared data repo; no API keys needed.

**Day to day:** scan at the AH in game → click **Save now** in the popup → the dashboard updates within seconds. Open Gold Intel from the Start menu.

**Updating:** run the newer installer over the old one. Your data and keys stay. It offers to update the addon when it changed; restart WoW afterwards.

**Where things live**
| What | Where |
|---|---|
| Program | `%LOCALAPPDATA%\Programs\Gold Intel` |
| Database, API keys (`settings.env`), settings | `%LOCALAPPDATA%\GoldIntel` |
| Logs | `%LOCALAPPDATA%\GoldIntel\logs\server.log` |
| Dashboard window profile | `%LOCALAPPDATA%\GoldIntel\window` |

API keys entered in Settings → API keys are saved to `settings.env` in your own profile folder (only your Windows account can read it). They aren't in the Windows Credential Manager.

The dashboard opens in an Edge app window (Chrome or Brave if Edge is missing, else your default browser). Desktop notifications for deals use Windows' own notifications (shown as coming from Windows PowerShell).

**Uninstall:** Settings → Apps → Gold Intel. Your data folder is kept; delete `%LOCALAPPDATA%\GoldIntel` to remove it.

## For the maintainer: building the installer
GitHub Actions builds it on a Windows machine: **Actions → Build Windows installer → Run workflow**. When it finishes, download **GoldIntel-Setup-…** from the run's Artifacts (kept 30 days) and send the .exe. Pushing a tag such as `v0.6.1` also creates a GitHub release with the installer attached.

The workflow runs the tests, builds `GoldIntel.exe` with PyInstaller (`windows/goldintel_win.py`: launcher, background service, addon installer), **self-tests the built program** (starts its server, loads the dashboard and API, checks the bundled addon), then packages it with Inno Setup (`windows/installer.iss`). The version is the addon version plus the run number, e.g. `0.6.0.3`.
