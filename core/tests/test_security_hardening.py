"""Phase 4.3 hardening batch: backup file modes (GB-104), notifications (GB-107, GB-101, GB-153),
`watch --remote` URL rules (GB-108), keyed pseudonyms and "forget player names" (GB-109), Mac app link
schemes (GB-152, static: no Swift compiler here), container user and workflow permissions (decision 10)."""
from __future__ import annotations

import http.server
import json
import os
import re
import stat
import subprocess
import threading
from pathlib import Path

import pytest

from goldintel import backup, filemodes
from goldintel.db.repository import SQLiteRepository

ROOT = Path(__file__).resolve().parents[2]
posix = pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")


def _db(path: Path) -> str:
    r = SQLiteRepository(path)
    r.set_setting("x", 1)
    r.commit()
    r.close()
    return str(path)


def mode(p) -> int:
    return stat.S_IMODE(Path(p).stat().st_mode)


# ── GB-104 ───────────────────────────────────────────────────────────────────
@posix
def test_backups_and_their_folder_are_owner_only(tmp_path):
    """perms_check.py: backups were 0644, status.json 0644 and the folder 0755 while the database is 0600."""
    old = os.umask(0o022)
    try:
        db = _db(tmp_path / "gi.db")
        res = backup.create_backup(db, "manual")
        assert res["state"] == "ok"
        d = backup.backup_dir(db)
        assert mode(d) == 0o700
        assert all(mode(f) == 0o600 for f in d.iterdir()), {f.name: oct(mode(f)) for f in d.iterdir()}
        assert {f.name for f in d.iterdir()} >= {res["name"], "status.json"}
        # a restored database stays 0600 (it was copied with the umask's 0644)
        backup.restore_backup(db, res["name"])
        assert mode(db) == 0o600
    finally:
        os.umask(old)


@posix
def test_backups_from_older_versions_are_fixed_on_start(tmp_path):
    db = _db(tmp_path / "gi.db")
    d = backup.backup_dir(db)
    d.mkdir(exist_ok=True)
    for old in d.iterdir():
        old.unlink()
    os.chmod(d, 0o755)
    f = d / "gi-20260101-000000-daily.db"
    f.write_bytes(b"SQLite format 3\x00")
    os.chmod(f, 0o644)
    assert filemodes.fix_backup_modes(db) == 2
    assert mode(d) == 0o700 and mode(f) == 0o600
    assert filemodes.fix_backup_modes(db) == 0
    assert filemodes.fix_backup_modes(":memory:") == 0


def test_server_start_fixes_backup_modes(monkeypatch, tmp_path):
    from goldintel.api import server as srvmod
    seen = []
    monkeypatch.setattr(filemodes, "fix_backup_modes", lambda db: seen.append(db) or 0)
    for k in ("GOLDINTEL_HUB_WORKER", "GOLDINTEL_QUESTDB", "GOLDINTEL_ALERTS", "GOLDINTEL_EVERLOOT", "GOLDINTEL_WARM",
              "GOLDINTEL_AHFYI_BACKFILL", "GOLDINTEL_GUIDES_FEED", "GOLDINTEL_UPDATE_CHECK", "GOLDINTEL_ADDON_DATA",
              "GOLDINTEL_MAINTENANCE", "GOLDINTEL_POSTCOMMIT", "GOLDINTEL_INDEX_BUILD", "GOLDINTEL_REKEY_VARIANTS",
              "GOLDINTEL_BACKFILLS", "GOLDINTEL_LOCK_WATCHDOG"):
        monkeypatch.setenv(k, "0")
    monkeypatch.setattr("goldintel.workers.sync.start_background_sync", lambda db: None)
    db = str(tmp_path / "gi.db")
    srv = srvmod.serve(db, "127.0.0.1", 0)
    srv.server_close()
    assert seen == [db]


# ── GB-107 / GB-101 / GB-153: notifications ─────────────────────────────────
@pytest.fixture
def alert_repo(tmp_path):
    repo = SQLiteRepository(tmp_path / "a.db")
    repo.set_setting("alerts", {"enabled": True, "mac": True, "discord": True})
    repo.conn.execute("INSERT INTO deal_alert (alert_key, kind, market_id, item_key, title, value, created_at) "
                      "VALUES ('k1', 'flip', 'm', '1', 't', 1, 1)")
    repo.commit()
    yield repo
    repo.close()


def _deal(title, detail):
    return {"alert_key": "k1", "title": title, "detail": detail}


def test_mac_notification_text_goes_as_arguments_and_cut_cannot_break_the_script(alert_repo, monkeypatch):
    """SEC-008: escaping then cutting at 200 could leave a lone backslash, so the AppleScript never compiled."""
    import goldintel.alerts as al
    monkeypatch.setattr(al.sys, "platform", "darwin")
    calls = []

    def run(cmd, **k):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")
    body = 'x' * 199 + '"' + '\\' * 30 + '" & do shell script "touch /tmp/pwn" & "'
    sent = al.notify(alert_repo, [_deal('Ti"tle\\', body)], runner=run)
    cmd = calls[0]
    assert sent == ["mac"] and cmd[:2] == ["/usr/bin/osascript", "-e"]
    script = cmd[2]
    assert script == al._MAC_NOTIFY and "argv" in script and "x" not in script.replace("text", "")   # no data in it
    assert cmd[3] == body[:200] and cmd[4] == 'Ti"tle\\'                 # passed verbatim, cut to 200


@pytest.mark.parametrize("platform,name", [("darwin", "mac"), ("win32", "windows")])
def test_a_failed_notification_is_not_recorded_as_sent(alert_repo, monkeypatch, platform, name):
    """EDGE-013 / SEC-008: a non-zero exit (PowerShell error, AppleScript that doesn't compile) said 'sent'."""
    import goldintel.alerts as al
    monkeypatch.setattr(al.sys, "platform", platform)
    monkeypatch.delenv("DISCORD_WEBHOOK_URL", raising=False)
    fail = lambda cmd, **k: subprocess.CompletedProcess(cmd, 1, "", "error 42")   # noqa: E731
    assert al.notify(alert_repo, [_deal("t", "d")], runner=fail) == []
    assert alert_repo.one("SELECT notified FROM deal_alert WHERE alert_key='k1'")["notified"] == ""
    ok = lambda cmd, **k: subprocess.CompletedProcess(cmd, 0, "", "")      # noqa: E731
    assert al.notify(alert_repo, [_deal("t", "d")], runner=ok) == [name]
    assert alert_repo.one("SELECT notified FROM deal_alert WHERE alert_key='k1'")["notified"] == name


def test_discord_alerts_never_ping_everyone(alert_repo, monkeypatch):
    import goldintel.alerts as al
    from goldintel.sources import http as gihttp
    monkeypatch.setattr(al.sys, "platform", "linux")
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.com/api/webhooks/1/abc")
    posted = []
    monkeypatch.setattr(gihttp.HttpClient, "request",
                        lambda self, m, url, body=None, headers=None: posted.append(json.loads(body)))
    assert al.notify(alert_repo, [_deal("@everyone free gold", "@here")]) == ["discord"]
    assert posted[0]["allowed_mentions"] == {"parse": []}


# ── GB-108: watch --remote ──────────────────────────────────────────────────
def test_push_url_rules():
    from goldintel.companion.importer import check_push_url
    for ok in ("https://gold.example", "http://127.0.0.1:8765", "http://localhost:8765/", "http://[::1]:8765"):
        check_push_url(ok)
    for bad in ("http://localhost.example.net", "http://127.0.0.1.nip.io:8765", "http://example.com",
                "http://192.168.1.20:8765", "ftp://127.0.0.1", "http://user@evil.example#@127.0.0.1"):
        with pytest.raises(ValueError):
            check_push_url(bad)
    check_push_url("http://192.168.1.20:8765", allow_http_lan=True)       # explicit opt-in, private literal only
    for bad in ("http://8.8.8.8", "http://nas.local", "http://localhost.example.net"):
        with pytest.raises(ValueError):
            check_push_url(bad, allow_http_lan=True)


def test_push_never_follows_a_redirect_with_the_token():
    """urllib would resend Authorization to wherever a 30x points."""
    from goldintel.companion.importer import push_export
    from goldintel.sources.http import HttpError
    seen = []

    class Sink(http.server.BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            seen.append(self.headers.get("Authorization"))
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")
        do_GET = do_POST                         # urllib turns a POST into a GET on 302

        def log_message(self, *a):
            pass
    sink = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Sink)

    class Redirect(http.server.BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{sink.server_address[1]}/steal")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *a):
            pass
    red = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Redirect)
    for s in (sink, red):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    try:
        with pytest.raises(HttpError):
            push_export(f"http://127.0.0.1:{red.server_address[1]}", "tok-" + "x" * 30, b"GoldIntelDB = {}")
        assert seen == []
    finally:
        for s in (sink, red):
            s.shutdown()
            s.server_close()


# ── GB-109: keyed pseudonyms, forget player names ───────────────────────────
def test_counterparty_tokens_need_the_install_secret(tmp_path):
    """SEC-010: the salt sat in the same database, so a copy could be brute-forced with realm names."""
    import hashlib
    import shutil
    from goldintel.privacy import counterparty_token
    a = tmp_path / "a"
    a.mkdir()
    repo = SQLiteRepository(a / "gi.db")
    tok = counterparty_token(repo, "Somebuyer")
    repo.commit()
    assert tok.startswith("k:") and len(tok) == 18 and counterparty_token(repo, "somebuyer ") == tok
    # the attacker's brute force: everything in the database, every candidate name -> no match
    pid = repo.get_setting("privacy.id")
    guesses = {"h:" + hashlib.sha256(f"{pid}:somebuyer".encode()).hexdigest()[:16],
               "k:" + hashlib.sha256(f"{pid}:somebuyer".encode()).hexdigest()[:16]}
    assert tok not in guesses
    repo.close()
    b = tmp_path / "b"
    b.mkdir()
    shutil.copy(a / "gi.db", b / "gi.db")                               # the database (or a backup) alone
    other = SQLiteRepository(b / "gi.db")
    assert counterparty_token(other, "Somebuyer") != tok                # a different secret: unlinkable
    other.close()
    assert (a / "local-auth.key").exists()


def test_legacy_salt_is_deleted_and_names_are_purged_with_secure_delete(tmp_path):
    from goldintel.privacy import purge_counterparty_names, stored_names_count
    repo = SQLiteRepository(tmp_path / "gi.db")
    repo.conn.execute("INSERT INTO user_setting (key, value) VALUES ('privacy_salt', '\"abc\"')")
    repo.conn.execute("INSERT INTO character (character_id, name, realm, region) VALUES (1, 'Me', 'R', 'us')")
    for i, cp in enumerate(("Oldname", "h:0123456789abcdef", None)):
        repo.conn.execute("INSERT INTO auction_mail (character_id, kind, occurred_at, quantity, counterparty, fingerprint) "
                          "VALUES (1, 'sale', ?, 1, ?, ?)", (1000 + i, cp, f"fp{i}"))
    repo.commit()
    assert stored_names_count(repo) == 1
    assert purge_counterparty_names(repo) == 1 and stored_names_count(repo) == 0
    assert repo.get_setting("privacy_salt") is None                    # old h: tokens can't be matched any more
    assert repo.one("SELECT counterparty FROM auction_mail WHERE fingerprint='fp1'")["counterparty"] == "h:0123456789abcdef"
    repo.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    repo.close()
    assert b"Oldname" not in Path(tmp_path / "gi.db").read_bytes()      # not left in freed space either


def test_forget_names_can_also_delete_older_backups_only_when_confirmed(tmp_path):
    from goldintel.api.server import ApiError, App
    db = str(tmp_path / "gi.db")
    app = App(db)
    repo = app.services().repo
    repo.conn.execute("INSERT INTO character (character_id, name, realm, region) VALUES (1, 'Me', 'R', 'us')")
    repo.conn.execute("INSERT INTO auction_mail (character_id, kind, occurred_at, quantity, counterparty, fingerprint) "
                      "VALUES (1, 'sale', 1, 1, 'Oldname', 'fp')")
    repo.commit()
    old = backup.create_backup(db, "manual", now=1_600_000_000)          # made in 2020: still holds the name
    assert old["state"] == "ok"
    st = app.dispatch("GET", "/api/privacy", {}, b"")
    assert st["stored_player_names"] == 1 and st["backups_with_names"] == 0
    with pytest.raises(ApiError) as e:
        app.dispatch("POST", "/api/privacy/purge-names", {}, b'{"purge_backups": true}')
    assert e.value.status == 400 and backup.list_backups(db)             # no confirm: nothing deleted
    r = app.dispatch("POST", "/api/privacy/purge-names", {}, b"{}")
    assert r["purged"] == 1 and r["backups_with_names"] == 1             # the UI now offers to delete it
    r = app.dispatch("POST", "/api/privacy/purge-names", {}, b'{"purge_backups": true, "confirm": true}')
    assert r["backups_deleted"] and backup.list_backups(db) == [] and r["backups_with_names"] == 0


# ── GB-152 (no Swift compiler here: a static guard) ─────────────────────────
def test_mac_app_opens_only_web_links():
    src = (ROOT / "macos" / "GoldIntelApp.swift").read_text(encoding="utf-8")
    create = src[src.index("createWebViewWith"):src.index("// MARK: JavaScript dialogs")]
    assert 'scheme == "http" || scheme == "https"' in create
    policy = src[src.index("decidePolicyFor action"):src.index("didFail navigation")]
    assert 'guard scheme == "http" || scheme == "https" else { decisionHandler(.cancel)' in policy
    assert "loginURL(" in src and "local-auth.key" in src                # GB-042: the app signs its window in


# ── decision 10: container user, workflow permissions ───────────────────────
def test_container_runs_as_an_unprivileged_user():
    df = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    users = re.findall(r"^USER\s+(\S+)", df, re.M)
    assert users and users[-1].split(":")[0] not in ("root", "0")
    assert '"goldintel.container"' in df


@posix                                       # the Docker entry point: os.geteuid/setuid exist only on POSIX
def test_container_entry_drops_root(monkeypatch, tmp_path):
    from goldintel import container
    calls = []
    monkeypatch.setattr(container.os, "geteuid", lambda: 0)
    for f in ("setgroups", "setgid", "setuid"):
        monkeypatch.setattr(container.os, f, lambda *a, _f=f: calls.append((_f, a)))
    monkeypatch.setattr(container.os, "chown", lambda p, u, g: calls.append(("chown", u)))
    (tmp_path / "goldintel.db").write_bytes(b"x")
    assert container.drop_root(tmp_path, 10001)
    assert ("setuid", (10001,)) in calls and calls.index(("setgid", (10001,))) < calls.index(("setuid", (10001,)))
    with pytest.raises(SystemExit):
        container.drop_root(tmp_path, 0)
    monkeypatch.setattr(container.os, "geteuid", lambda: 10001)
    assert not container.drop_root(tmp_path, 10001)



def test_container_entry_is_a_no_op_without_posix_ids(monkeypatch, tmp_path):
    """Windows (no os.geteuid): the container entry never tries to change users."""
    from goldintel import container
    monkeypatch.delattr(container.os, "geteuid", raising=False)
    assert container.drop_root(tmp_path, 10001) is False

def test_workflows_hold_least_privilege():
    snap = (ROOT / "data-repo" / ".github" / "workflows" / "snapshot.yml").read_text(encoding="utf-8")
    assert re.search(r"^permissions: \{\}", snap, re.M)                    # nothing at the workflow level
    assert len(re.findall(r"^\s+contents: write", snap, re.M)) == 1 and "persist-credentials: false" in snap
    for wf in (ROOT / ".github" / "workflows").glob("*.yml"):
        text = wf.read_text(encoding="utf-8")
        assert "write-all" not in text and not re.search(r"^\s+\w[\w-]*: write", text, re.M), wf.name
        assert re.search(r"^permissions:", text, re.M), wf.name


def test_backup_restore_tmp_mode_uses_private_helper():
    """VACUUM INTO and the restore copy write into a file made 0600 first (never readable while written)."""
    src = (ROOT / "core" / "goldintel" / "backup.py").read_text(encoding="utf-8")
    assert src.count("filemodes.create_private_empty(tmp)") == 2
