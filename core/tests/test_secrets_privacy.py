"""Secrets handling (GI-085) and file privacy (GI-086)."""
from __future__ import annotations

import os
import stat
import subprocess

import pytest

from goldintel import secrets_store

posix = pytest.mark.skipif(os.name != "posix", reason="POSIX permissions")


@posix
def test_settings_env_is_written_atomically_and_private(tmp_path, monkeypatch):
    f = tmp_path / "settings.env"
    f.write_text("# my notes\nGOLDINTEL_SYNC_MINUTES=60\nANTHROPIC_API_KEY=old\n")
    os.chmod(f, 0o644)
    monkeypatch.setenv("GOLDINTEL_ENV_FILE", str(f))
    monkeypatch.setenv("GOLDINTEL_NO_KEYCHAIN", "1")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    ino = f.stat().st_ino
    secrets_store.save("ANTHROPIC_API_KEY", "sk-new-value")
    if os.name == "posix":           # Windows has no Unix modes; %LOCALAPPDATA% is private to the user by ACL
        assert stat.S_IMODE(f.stat().st_mode) == 0o600
    assert f.stat().st_ino != ino                                   # replaced by rename, not rewritten in place
    assert f.read_text() == "# my notes\nGOLDINTEL_SYNC_MINUTES=60\nANTHROPIC_API_KEY=sk-new-value\n"
    assert [p.name for p in tmp_path.iterdir()] == ["settings.env"]   # no temp file left behind
    secrets_store.save("ANTHROPIC_API_KEY", None)
    assert "ANTHROPIC_API_KEY" not in f.read_text() and "my notes" in f.read_text()


def test_a_failed_write_keeps_the_old_file(tmp_path, monkeypatch):
    f = tmp_path / "settings.env"
    f.write_text("A=1\n")

    def boom(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        secrets_store.write_private(f, "A=2\n")
    assert f.read_text() == "A=1\n" and [p.name for p in tmp_path.iterdir()] == ["settings.env"]


def test_keychain_value_goes_on_stdin_not_the_command_line():
    calls = []
    store = {}

    def run(*args, input_=None):
        calls.append((args, input_))
        if args == ("-i",):
            hexv = input_.split(" -X ")[1].split()[0]
            store["OPENAI_API_KEY"] = bytes.fromhex(hexv).decode()
        return subprocess.CompletedProcess(args, 0, "", "")
    secrets_store.keychain_set("OPENAI_API_KEY", 'sk-"we ird\\ value', run=run, get=store.get)
    assert len(calls) == 1 and calls[0][0] == ("-i",)
    assert all('sk-"we ird' not in a for a in calls[0][0])           # never in argv
    assert 'sk-"we ird' not in calls[0][1] and store["OPENAI_API_KEY"] == 'sk-"we ird\\ value'


def test_keychain_save_that_cannot_be_confirmed_fails_never_falls_back_to_argv():
    """GB-151: this test used to assert the fallback to `add-generic-password ... -w <value>` (the value on
    the command line, visible to every local user in `ps`). That fallback was the defect: now it fails."""
    calls = []

    def run(*args, input_=None):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, "", "")
    with pytest.raises(RuntimeError):
        secrets_store.keychain_set("OPENAI_API_KEY", "sk-x", run=run, get=lambda n: None)
    assert calls == [("-i",)]                                          # no second, argv-form call
    assert not any("sk-x" in a for c in calls for a in c)


def test_keychain_non_ascii_value_read_back_as_hex_counts_as_saved():
    """GB-151: `security -w` prints a value with non-ASCII bytes as hex; that is a successful save."""
    calls = []
    value = "pässwörd-ключ"

    def run(*args, input_=None):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, "", "")
    secrets_store.keychain_set("OPENAI_API_KEY", value, run=run, get=lambda n: value.encode("utf-8").hex())
    assert calls == [("-i",)]


@posix
def test_new_database_is_private(tmp_path):
    from goldintel.db.repository import SQLiteRepository
    p = tmp_path / "new.db"
    r = SQLiteRepository(p)
    r.conn.close()
    assert stat.S_IMODE(p.stat().st_mode) == 0o600


def test_mail_counterparty_is_a_salted_hash_never_the_name():
    from test_import_identity import FIX, with_save
    from goldintel.companion.importer import import_export
    from goldintel.db.repository import SQLiteRepository
    sale = ('{ ["t"] = 1795002000, ["id"] = 9000001, ["name"] = "Test Ore", ["qty"] = 20, ["gross"] = 1000, '
            '["cut"] = 50, ["net"] = 950, ["buyer"] = "Somebuyer", ["house"] = "Horde Auction House" }, ')
    txt = FIX.replace('["moneyLog"]', f'["sales"] = {{ {sale} }},\n\t\t\t["moneyLog"]', 1)
    repo = SQLiteRepository()
    assert import_export(repo, with_save(txt).encode()).mail == 1
    cp = repo.one("SELECT counterparty FROM auction_mail")["counterparty"]
    assert cp.startswith("k:") and len(cp) == 18 and "Somebuyer" not in cp    # keyed hash since GB-109 (was h:)
    from goldintel.privacy import counterparty_token, purge_counterparty_names
    assert counterparty_token(repo, "somebuyer") == cp                 # the same player, the same token
    other = SQLiteRepository()
    assert counterparty_token(other, "Somebuyer") != cp                # salted per database
    repo.conn.execute("UPDATE auction_mail SET counterparty='Oldname'")   # as stored by an older version
    repo.commit()
    assert purge_counterparty_names(repo) == 1
    assert repo.one("SELECT counterparty FROM auction_mail")["counterparty"] == counterparty_token(repo, "Oldname")
    assert purge_counterparty_names(repo) == 0


def test_cloud_llm_can_be_turned_off(tmp_path, monkeypatch):
    from goldintel.advisor.providers import provider_from_settings, provider_status
    from goldintel.api.server import App
    from goldintel.privacy import is_cloud
    monkeypatch.delenv("GOLDINTEL_NO_CLOUD_LLM", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-key")
    app = App(str(tmp_path / "p.db"))
    app.dispatch("POST", "/api/settings", {}, b'{"llm": {"provider": "anthropic"}}')
    repo = app.services().repo
    assert provider_from_settings(repo) is not None
    st = provider_status(repo)
    assert st["cloud"] and st["cloud_allowed"] and "sent to that company" in st["disclosure"]
    app.dispatch("POST", "/api/settings", {}, b'{"privacy.cloud_llm": false}')
    assert provider_from_settings(repo) is None                         # rule-based instead
    assert provider_status(repo)["note"].startswith("Cloud AI providers are turned off")
    p = app.dispatch("GET", "/api/privacy", {}, b"")
    assert p["cloud_llm_allowed"] is False and p["stored_player_names"] == 0
    app.dispatch("POST", "/api/settings", {}, b'{"privacy.cloud_llm": true}')
    monkeypatch.setenv("GOLDINTEL_NO_CLOUD_LLM", "1")                  # the machine-wide switch wins
    assert provider_from_settings(repo) is None
    assert is_cloud("openai", "http://localhost:1234/v1") is False and is_cloud("openai", "https://api.x.ai/v1")
    assert is_cloud("ollama") is False


def test_data_file_writers_never_share_a_temp_file(tmp_path):
    """GI-064: concurrent writers each use their own temp file; the result is always one whole file."""
    import threading
    from goldintel.companion import datafile
    out = tmp_path / "GoldIntelData.lua"
    payloads = [{"v": i, "pad": "x" * 200_000} for i in range(6)]
    errors = []

    def go(d):
        try:
            for _ in range(5):
                datafile.write(out, d)
        except Exception as e:  # noqa: BLE001
            errors.append(e)
    ts = [threading.Thread(target=go, args=(d,)) for d in payloads]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert errors == []
    assert out.read_text() in {datafile.render(d) for d in payloads}
    assert [p.name for p in tmp_path.iterdir()] == ["GoldIntelData.lua"]
