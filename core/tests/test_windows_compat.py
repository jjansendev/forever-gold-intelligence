"""Windows-only semantics, exercised on every platform with fakes (the Windows installer build runs the
real thing): os.replace refused while the target is open (atomicfile), and the instance lock's byte
range (Windows locks are mandatory: the pid must stay readable)."""
import os
import sys
import types

import pytest

from goldintel import atomicfile, instance


def test_replace_retries_a_briefly_held_target_on_windows(tmp_path, monkeypatch):
    src, dst = tmp_path / "a.tmp", tmp_path / "a"
    src.write_text("new", encoding="utf-8")
    dst.write_text("old", encoding="utf-8")
    real, fails, slept = os.replace, [2], []

    def held(a, b):
        if fails[0]:
            fails[0] -= 1
            raise PermissionError(13, "The process cannot access the file")
        real(a, b)
    monkeypatch.setattr(os, "replace", held)
    atomicfile.replace(src, dst, windows=True, sleep=slept.append)
    assert dst.read_text(encoding="utf-8") == "new" and not src.exists()
    assert slept == [0.005, 0.01]


def test_replace_gives_up_with_the_error_and_never_retries_elsewhere(tmp_path, monkeypatch):
    calls, slept = [], []

    def refused(a, b):
        calls.append(1)
        raise PermissionError(13, "denied")
    monkeypatch.setattr(os, "replace", refused)
    with pytest.raises(PermissionError):
        atomicfile.replace(tmp_path / "x", tmp_path / "y", windows=True, sleep=slept.append)
    assert len(calls) == atomicfile.WIN_TRIES and sum(slept) < 3          # bounded: about 2 s
    calls.clear()
    with pytest.raises(PermissionError):
        atomicfile.replace(tmp_path / "x", tmp_path / "y", windows=False, sleep=slept.append)
    assert calls == [1]                                                     # macOS/Linux: plain os.replace


class FakeMsvcrt(types.ModuleType):
    """msvcrt.locking with Windows' rules: a byte range locked through one handle is refused to others."""
    LK_UNLCK, LK_NBLCK = 0, 2

    def __init__(self):
        super().__init__("msvcrt")
        self.held: dict[int, int] = {}          # byte offset -> fd holding it

    def locking(self, fd, mode, n):
        at = os.lseek(fd, 0, os.SEEK_CUR)
        assert n == 1
        if mode == self.LK_NBLCK:
            if self.held.get(at, fd) != fd:
                raise PermissionError(13, "locked")
            self.held[at] = fd
        else:
            self.held.pop(at, None)


@pytest.fixture
def win_locks(monkeypatch):
    fake = FakeMsvcrt()
    monkeypatch.setitem(sys.modules, "msvcrt", fake)
    monkeypatch.setattr(instance.sys, "platform", "win32")
    yield fake
    for k in list(instance._HELD):
        os.close(instance._HELD.pop(k))


def test_windows_lock_leaves_the_pid_readable(tmp_path, win_locks):
    db = str(tmp_path / "gi.db")
    assert instance.acquire(db) is None
    assert 0 not in win_locks.held and list(win_locks.held) == [instance._WIN_LOCK_AT]   # never on the pid
    assert instance.pidfile(db).stat().st_size < instance._WIN_LOCK_AT
    assert instance.read_pid(db) == os.getpid()
    other = os.open(str(instance.pidfile(db)), os.O_RDWR)                  # a second start
    try:
        assert not instance._lock_fd(other)
    finally:
        os.close(other)
    instance.release(db)
    win_locks.held.clear()                                                  # closing the handle frees it
    assert instance.acquire(db) is None and instance.holds(db)
    instance.release(db)


def test_windows_lock_still_sees_a_server_from_before_the_change(tmp_path, win_locks):
    db = str(tmp_path / "gi.db")
    old = os.open(str(instance.pidfile(db)), os.O_RDWR | os.O_CREAT)
    try:
        win_locks.held[0] = old                                             # the old build locked byte 0
        assert instance.acquire(db) == 0 and not instance.holds(db)
        assert instance._WIN_LOCK_AT not in win_locks.held                  # backed out cleanly
        assert instance.locked_by_other(db)
    finally:
        os.close(old)
