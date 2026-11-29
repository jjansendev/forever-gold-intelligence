"""App updates (GI-057, P4-07: moved out of api/server.py and the package root).

  update/appupdate.py   checks (GitHub releases on Windows, git tags/branch on a Mac), the safe install
                        (backup -> fast-forward -> self-test -> health check -> rollback), the start-up
                        guard and the restart helpers (restart_in_place, restart_argv)
  update/runner.py      the app side: git_update_now (install + record + restart), the install thread,
                        and the update checker started with the server
  update/progress.py    the one record of what the updater does now (checking ... restarting -> done | failed,
                        "stalled" without progress), shown by the dashboard's header wheel and Settings

goldintel/appupdate.py is an alias of update/appupdate.py for callers outside the package.
"""
