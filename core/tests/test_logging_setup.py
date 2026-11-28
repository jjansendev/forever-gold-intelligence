"""Logging (GI-079, GI-085, GI-086): timestamps, rotation, keep N, private files, secrets and paths masked."""
from __future__ import annotations

import logging
import os
import re
import stat
import sys

import pytest

from goldintel import logsetup


@pytest.fixture
def bare_root():
    root = logging.getLogger()
    saved, level = root.handlers[:], root.level
    root.handlers = []
    try:
        yield root
    finally:
        for h in root.handlers:
            h.close()
        root.handlers = saved
        root.setLevel(level)


def test_log_file_has_timestamps_rotates_and_keeps_n(tmp_path, monkeypatch, bare_root):
    log = tmp_path / "logs" / "server.log"
    monkeypatch.setenv("GOLDINTEL_LOG_MAX_MB", "0.064")       # 64 kB, the floor
    monkeypatch.setenv("GOLDINTEL_LOG_KEEP", "3")
    h = logsetup.configure(logging.INFO, str(log))
    assert h is not None
    lg = logging.getLogger("goldintel.test")
    for i in range(2000):
        lg.info("line %05d %s", i, "x" * 80)
    h.flush()
    first = log.read_text().splitlines()[0]
    assert re.match(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3} INFO goldintel\.test: line \d{5}", first)
    files = sorted(p.name for p in log.parent.iterdir())
    assert files == ["server.log", "server.log.1", "server.log.2", "server.log.3"]   # keep N, never more
    assert all(p.stat().st_size <= 64_000 + 200 for p in log.parent.iterdir())
    if os.name == "posix":
        assert stat.S_IMODE(log.stat().st_mode) == 0o600


def test_secrets_and_home_are_masked(tmp_path, monkeypatch, bare_root):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-verysecretvalue123")
    monkeypatch.setenv("HOME", "/Users/alice")
    log = tmp_path / "server.log"
    h = logsetup.configure(logging.INFO, str(log))
    lg = logging.getLogger("goldintel.test")
    lg.warning("discord webhook failed: HTTP 404 for https://discord.com/api/webhooks/123/abcDEF_secret")
    lg.info("key in text sk-ant-verysecretvalue123 and header Authorization: Bearer abcdefghijkl")
    lg.info("watching /Users/alice/Games/WoW/WTF/Account/MYACCOUNT/SavedVariables/GoldIntel.lua")
    lg.info("GET https://x.example/api?token=s3cr3t&region=us")
    try:
        raise RuntimeError("boom in /Users/alice/repo/core")
    except RuntimeError:
        lg.exception("failed")
    h.flush()
    text = log.read_text()
    for leaked in ("abcDEF_secret", "sk-ant-verysecretvalue123", "abcdefghijkl", "MYACCOUNT", "/Users/alice", "s3cr3t"):
        assert leaked not in text, leaked
    assert "discord.com/api/webhooks/***" in text and "~/Games/WoW/WTF/Account/***/SavedVariables" in text
    assert "region=us" in text and "~/repo/core" in text


def test_existing_handler_gets_the_redacting_formatter(bare_root):
    import io
    buf = io.StringIO()
    h = logging.StreamHandler(buf)
    h.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    bare_root.addHandler(h)                          # what the Windows launcher sets up before cli.main
    assert logsetup.configure() is None
    logging.getLogger("x").warning("https://discord.com/api/webhooks/1/tok")
    assert "webhooks/***" in buf.getvalue() and "tok" not in buf.getvalue().split("webhooks/")[1]


@pytest.mark.skipif(os.name != "posix", reason="fd redirection is POSIX")
def test_old_launchagent_stderr_is_moved_off_the_log(tmp_path):
    """stderr == server.log (an install made before this fix): the handler takes over server.log and
    stdout/stderr go to console.log, so the rotating handler is the only writer."""
    import subprocess
    log = tmp_path / "server.log"
    code = ("import logging,sys,os;sys.path.insert(0,%r);from goldintel import logsetup;"
            "logsetup.configure(logging.INFO, %r);logging.getLogger('t').info('hello');"
            "print('printed');sys.stdout.flush();os.write(2,b'raw\\n')") % (os.path.join(os.path.dirname(__file__), ".."), str(log))
    with open(log, "ab") as f:
        subprocess.run([sys.executable, "-c", code], stdout=f, stderr=f, check=True, timeout=30)
    assert "INFO t: hello" in log.read_text() and "printed" not in log.read_text()
    console = (tmp_path / "console.log").read_text()
    assert "printed" in console and "raw" in console


def test_http_error_never_carries_the_webhook_token():
    from goldintel.sources.http import HttpError, redact
    e = HttpError(404, "https://discord.com/api/webhooks/123/abcDEF_secret")
    assert "abcDEF_secret" not in str(e) and "discord.com" in str(e)
    assert redact("https://h/x?client_secret=a&b=1") == "https://h/x?client_secret=%2A%2A%2A&b=1"
