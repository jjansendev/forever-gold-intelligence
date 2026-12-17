"""The data repo while another price source is in charge: the sync's "skipped" answer carries no batches, and was
logged and shown as "data repo sync failed: 'batch_ids'" every 15 minutes although nothing had failed."""
from __future__ import annotations

import logging

import pytest

from goldintel import cli
from goldintel.db.repository import SQLiteRepository, now_ms
from goldintel.services.data_health import data_health
from goldintel.sources import forever_ah as fa, hub, pipeline_health, umbral_market as um

HOUR = 3_600_000


class NoNet:
    def get(self, *a, **k):
        raise AssertionError("nothing may be downloaded while the data repo is skipped")


def _repo(tmp_path, *, since_h: float, delivered_h: float | None = None, foreverah: bool = False):
    """A price source switched on `since_h` hours ago, its last delivery `delivered_h` hours ago."""
    db, now = str(tmp_path / "g.db"), now_ms()
    repo = SQLiteRepository(db)
    repo.set_setting("hub.repo", "owner/repo")
    if foreverah:
        repo.set_setting(fa.MODE_SETTING, fa.MODE)
        repo.set_setting(fa.MODE_SINCE, int(now - since_h * HOUR))
    else:
        repo.set_setting(um.SETTING, "umbral")
        repo.set_setting(um.SETTING + ".since", int(now - since_h * HOUR))
    if delivered_h is not None:
        repo.conn.execute("INSERT INTO ingest_batch (source, content_sha256, market_id, observed_at, ingested_at, status) "
                          "VALUES ('umbral', 'x1', NULL, ?, ?, 'ok')", (int(now - delivered_h * HOUR), now))
    # what an earlier turn as the fallback left behind
    repo.set_setting("hub.failures", [{"path": "items.json.gz", "kind": "items", "cls": "checksum", "reason": "mismatch",
                                       "count": 1, "state": "open", "first_at": now, "last_at": now, "sha": "a"}])
    repo.commit()
    return db, repo, now


@pytest.mark.parametrize("foreverah", [False, True])
def test_a_skipped_sync_is_not_a_failure(tmp_path, caplog, foreverah):
    db, repo, _ = _repo(tmp_path, since_h=1, delivered_h=None if foreverah else 0.2, foreverah=foreverah)
    with caplog.at_level(logging.WARNING, logger="goldintel.hub"):
        r = hub.hub_sync_once(db, http=NoNet())
    assert r["state"] == "skipped" and "market prices come from" in r["skipped"] and not caplog.records
    last = repo.get_setting("hub.last")
    assert last["state"] == "skipped" and "error" not in last and last["at"]
    assert hub.hub_is_fresh(repo, now_ms()) is False            # it delivered nothing: never counted as fresh
    assert hub.next_check_s(r, now_ms(), 900) == 900            # still looked at every 15 minutes


def test_health_says_not_in_use_while_umbral_delivers(tmp_path):
    db, repo, now = _repo(tmp_path, since_h=10, delivered_h=0.2)
    hub.hub_sync_once(db, http=NoNet())
    h = pipeline_health.health(repo, now)
    assert h["status"] == "off" and h["enabled"] is True
    assert "not in use" in h["reasons"][0] and "Umbral Market" in h["reasons"][0]
    d = data_health(repo, now)
    assert "not in use" in d["import_failures"]["how"] and d["import_failures"]["affects_recommendations"] is False


def test_the_data_repo_takes_over_again_when_umbral_stops(tmp_path):
    db, repo, now = _repo(tmp_path, since_h=10, delivered_h=6)

    class Net:
        calls = 0

        def get(self, *a, **k):
            Net.calls += 1
            raise OSError("stop here")
    r = hub.hub_sync_once(db, http=Net())
    assert Net.calls and r["state"] == "error"                   # the fallback ran; a real failure is still an error
    h = pipeline_health.health(repo, now)
    assert h["status"] == "failing" and any("stop here" in x for x in h["reasons"])


def test_forever_ah_mode_still_fails_loudly_when_it_stops(tmp_path):
    _, repo, now = _repo(tmp_path, since_h=10, foreverah=True)
    h = pipeline_health.health(repo, now)
    assert h["status"] == "failing" and "has not delivered" in h["reasons"][0]
    assert any("not in use" in x for x in h["reasons"])


def test_the_sync_hub_command_prints_the_reason(tmp_path, capsys):
    db, repo, _ = _repo(tmp_path, since_h=10, delivered_h=0.2)
    repo.close()
    assert cli.main(["--db", db, "sync-hub"]) == 0
    assert "Umbral Market" in capsys.readouterr().out
