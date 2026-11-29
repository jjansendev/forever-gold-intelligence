"""Compatibility name: the updater moved to goldintel/update/appupdate.py (GI-057, P4-07).

`goldintel.appupdate` stays importable for code that names it from outside the package: a process
still running the previous version imports it lazily after `git pull` replaced the files (before it
restarts), and older Windows launchers. This module IS goldintel.update.appupdate (same module object),
so settings and test patches apply to the one updater."""
import sys

from .update import appupdate as _appupdate

sys.modules[__name__] = _appupdate
