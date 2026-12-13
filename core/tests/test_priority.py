"""0.26.x: on macOS the server leaves launchd's Background state (throttled disk I/O) at start."""
from pathlib import Path

from goldintel import priority


class FakeLibc:
    def __init__(self):
        self.calls = []

    def setpriority(self, *a):
        self.calls.append(("setpriority", a))
        return 0

    def setiopolicy_np(self, *a):
        self.calls.append(("setiopolicy_np", a))
        return 0


def test_does_nothing_off_macos():
    lib = FakeLibc()
    assert priority.normal_priority("linux", lib) is None and lib.calls == []


def test_on_macos_clears_background_state_and_disk_throttling():
    lib = FakeLibc()
    out = priority.normal_priority("darwin", lib)
    assert out == {"background_cleared": True, "io_normal": True}
    assert ("setpriority", (4, 0, 0)) in lib.calls and ("setiopolicy_np", (0, 0, 1)) in lib.calls


def test_a_failure_never_stops_the_start():
    class Broken:
        def setpriority(self, *a):
            raise OSError("nope")

        def setiopolicy_np(self, *a):
            return -1
    out = priority.normal_priority("darwin", Broken())
    assert out["io_normal"] is False and str(out["background_cleared"]).startswith("error")


def test_the_installer_no_longer_asks_for_background():
    src = (Path(__file__).resolve().parents[2] / "macos" / "install.command").read_text()
    assert '"ProcessType": "Interactive"' in src and '"ProcessType": "Background"' not in src
