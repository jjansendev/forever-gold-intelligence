"""Your own houses, fetched straight from Blizzard when the shared data repo falls behind.

The data repo's GitHub Action is meant to run hourly but often arrives hours late, and demand needs
snapshots about an hour apart (market/lifecycle.py). So, with Blizzard API keys saved (Settings ->
API keys; the existing secrets store, nothing new is stored) and this setting on (default), the
hourly local sync looks at your houses only: your characters' faction houses and the neutral house
of the same realm type. For each one whose newest Blizzard snapshot (from the repo or from here) is
older than STALE_MS, it downloads that house (items + commodities) and imports it exactly like
every other Blizzard snapshot, so it's paired for demand (market/demand.record_pair) at import.

A house can only be fetched once Gold Intel knows which Blizzard house number it is (matched from
your in-game scans: sources/house_match.py). Until then it's listed as "not matched yet".
"""
from __future__ import annotations

import os

from ..db.repository import SQLiteRepository
from ..markets import canonical_market

STALE_MS = 75 * 60_000           # older than this -> fetch it yourself
SETTING = "own_sync.enabled"


def enabled(repo: SQLiteRepository) -> bool:
    return bool(repo.get_setting(SETTING, True))


def has_keys() -> bool:
    return bool(os.environ.get("BLIZZARD_CLIENT_ID") and os.environ.get("BLIZZARD_CLIENT_SECRET"))


def own_markets(repo: SQLiteRepository, ruleset: str | None = None) -> list[str]:
    """Your characters' faction houses plus the neutral house of each realm they're on."""
    ruleset = ruleset or repo.get_setting("ruleset", "pvp")
    out: list[str] = []
    for r in repo.query("SELECT DISTINCT region, faction, home_market_id FROM character"):
        mk = r["home_market_id"]
        if not mk and (r["faction"] or "").lower() in ("alliance", "horde"):
            try:
                mk = canonical_market(r["region"], ruleset, r["faction"]).market_id
            except ValueError:
                mk = None
        if mk and mk not in out:
            out.append(mk)
        m = repo.get_market(mk) if mk else None
        try:
            neu = canonical_market(r["region"], (m.ruleset if m and m.ruleset else ruleset), "neutral").market_id
        except ValueError:
            neu = None
        if neu and neu not in out:
            out.append(neu)
    return out


def house_refs(repo: SQLiteRepository, market_id: str) -> list[tuple[str, int]]:
    """(region, Blizzard house number) of every verified alias of this market ('eu:house:N')."""
    out = []
    for r in repo.query("SELECT external_id FROM market_alias WHERE source='blizzard' AND market_id=? AND verified=1",
                        (market_id,)):
        ext = str(r["external_id"])
        try:
            out.append((ext.split(":", 1)[0].lower() if ":" in ext else "", int(ext.rsplit(":", 1)[-1])))
        except ValueError:
            continue
    return sorted(set(out))


def house_ids(repo: SQLiteRepository, market_id: str) -> list[int]:
    """Blizzard house numbers matched (verified) to this market."""
    return sorted({hid for _, hid in house_refs(repo, market_id)})


def sync_region() -> str:
    """The region the scheduled Blizzard client fetches (workers/sync.py)."""
    return os.environ.get("GOLDINTEL_REGION", "us").lower()


def latest_snapshot(repo: SQLiteRepository, market_id: str) -> int | None:
    r = repo.one("SELECT MAX(observed_at) t FROM ingest_batch WHERE market_id=? AND source='blizzard_api' AND status='ok'",
                 (market_id,))
    return r["t"] if r else None


def decide(repo: SQLiteRepository, now: int, keys: bool | None = None, region: str | None = None) -> dict:
    """What the next hourly run would do, per house (no network). A house matched in another region than
    the one the client fetches is skipped with the reason (GB-179: its number was fetched from this
    region's API, into a new provisional market, and again every hour)."""
    keys = has_keys() if keys is None else keys
    region = (region or sync_region()).lower()
    on = enabled(repo)
    houses = []
    for mk in own_markets(repo):
        refs = house_refs(repo, mk)
        ids = sorted({hid for r, hid in refs if not r or r == region})
        other = sorted({r for r, _ in refs if r and r != region})
        t = latest_snapshot(repo, mk)
        age = (now - t) if t else None
        if not ids and other:
            action, why = "skip", (f"matched to a Blizzard house in region {', '.join(other)}; the sync fetches "
                                   f"{region} (set GOLDINTEL_REGION)")
        elif not ids:
            action, why = "skip", "not matched to a Blizzard house yet (scan that auction house in game once)"
        elif age is not None and age <= STALE_MS:
            action, why = "fresh", f"newest snapshot {age // 60_000} min old"
        else:
            action = "fetch"
            why = "no Blizzard snapshot yet" if age is None else f"newest snapshot {age // 60_000} min old"
        houses.append({"market_id": mk, "house_ids": ids, "latest_at": t,
                       "age_min": round(age / 60_000) if age is not None else None, "action": action, "why": why})
    due = [h for h in houses if h["action"] == "fetch"]
    if not on:
        state = "off"
    elif not keys:
        state = "no_keys"
    elif not houses:
        state = "no_characters"
    elif due:
        state = "due"
    else:
        state = "idle"
    return {"enabled": on, "has_keys": keys, "state": state, "houses": houses, "due": [h["market_id"] for h in due],
            "stale_after_min": STALE_MS // 60_000}


def sync_own_houses(repo: SQLiteRepository, client, now: int, ruleset: str | None = None) -> dict:
    """Fetch the stale houses from `decide` (items + commodities each) and import them.
    Returns {"fetched": [...], "batch_ids": [...], "errors": [...]}."""
    from ..ingest.service import IngestService
    from .blizzard import RULESETS, house_market
    plan = decide(repo, now, keys=True, region=getattr(client, "region", None))
    rid = RULESETS.get(ruleset or repo.get_setting("ruleset", "pvp"), 1)
    ing = IngestService(repo)
    fetched, batch_ids, errors, accepted = [], [], [], 0
    for h in plan["houses"]:
        if h["action"] != "fetch":
            continue
        for hid in h["house_ids"]:
            target = house_market(repo, client.region, hid, "")
            for commodities in (False, True):
                try:
                    raw, ts = client.house_raw(rid, hid, commodities)
                    res = ing.import_bytes("blizzard_api", raw, market_id=target, observed_at=ts,
                                           scope="commodities" if commodities else "items",
                                           note=f"own-house sync: ruleset {rid} house {hid}")
                    accepted += res.accepted
                    if res.batch_id and not res.duplicate_batch:
                        batch_ids.append(res.batch_id)
                except Exception as e:  # noqa: BLE001 - one house failing must not stop the others
                    errors.append(f"house {hid}: {e}")
            fetched.append({"market_id": h["market_id"], "house_id": hid})
    return {"fetched": fetched, "batch_ids": batch_ids, "accepted": accepted, "errors": errors[:10],
            "plan": plan}
