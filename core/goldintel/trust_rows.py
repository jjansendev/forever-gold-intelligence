"""Trust fields for recommendation rows that aren't priced by one `PriceQuote` (P3-03, GI-041).

Every recommendation the dashboard and the advisor show carries the same per-row fields as the shared
trust model (market/quote.py `PriceQuote.fields()`): `conf` (0..1), `age` (seconds since the newest
observation behind it), `basis` (a short code the UI turns into words) and `flags` (stale, thin, provisional,
estimate...). Rows priced from a quote take them from the quote. The rows here are estimates built from
something else (your recorded farming sessions, AH snapshot statistics): this module gives them the same
shape, with a confidence that says how much evidence stands behind them, so no row is shown without one.
"""
from __future__ import annotations

FARM_FULL_SESSIONS = 3          # same threshold as farming/engine.py's "observed (few sessions)"


def _age_s(observed_at: int | None, now: int) -> int | None:
    return None if not observed_at else max(0, (now - int(observed_at)) // 1000)


def farm_trust(sessions: int | None, data_as_of: int | None, now: int) -> dict:
    """A farming ranking or session: an ESTIMATE (loot valued at today's prices) from your own sessions.
    Confidence = n / (n + 2), capped at 0.85: 1 session 0.33, 3 sessions 0.6, 8 sessions 0.8. The
    loot's prices are today's, so the age is that of the newest price behind the valuation."""
    n = max(0, int(sessions or 0))
    conf = round(min(0.85, n / (n + 2)), 3) if n else 0.0
    flags = ["estimate"]
    if n < FARM_FULL_SESSIONS:
        flags.append("provisional")
    return {"conf": conf, "age": _age_s(data_as_of, now), "basis": "sessions", "flags": flags}


def snapshot_trust(confidence: float | None, observed_at: int | None, now: int, *, basis: str = "snapshots",
                   rough: bool = False, provisional: bool = False, estimate: bool = True,
                   stale_after_s: int | None = None) -> dict:
    """A signal or statistic computed from AH snapshots (shortage, flow, dips, hours, demand): its own
    confidence where the signal has one, the age of the newest snapshot behind it, and the flags."""
    age = _age_s(observed_at, now)
    flags = []
    if estimate:
        flags.append("estimate")
    if rough:
        flags.append("rough")
    if provisional:
        flags.append("provisional")
    if stale_after_s is not None and age is not None and age > stale_after_s:
        flags.append("stale")
    c = None if confidence is None else round(max(0.0, min(1.0, float(confidence))), 3)
    return {"conf": c, "age": age, "basis": basis, "flags": flags}
