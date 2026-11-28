"""Property tests of the shared trust model's confidence (market/quote.py), on a seeded random sweep
(stdlib only): bounded, monotone non-increasing in age, a median or last-seen price never above the
same item's fresh live price, every factor pulls the right way, and the age factor is continuous."""
import random

from goldintel.market.quote import age_factor, combine, score, PriceQuote

H = 3_600_000
SOURCES = ("blizzard_api", "addon", "ahfyi", "csv", "manual", None)
LABELS = ("good", "rough", "poor", "unknown", None)


def _random_inputs(rng):
    return dict(source=rng.choice(SOURCES), snapshots_24h=rng.randint(0, 30), thin=rng.random() < 0.3,
                age_ms=rng.randint(0, 20 * 24 * H), window_ms=rng.choice((2 * H, 6 * H, 12 * H, 24 * H)),
                days=rng.randint(0, 60), demand_label=rng.choice(LABELS),
                volatility=rng.choice((None, rng.random() * 0.8)))


def test_bounded_and_monotone_in_age():
    rng = random.Random(20261128)
    for _ in range(2000):
        x = _random_inputs(rng)
        for basis in ("live", "median", "last_seen"):
            ages = sorted(rng.randint(0, 30 * 24 * H) for _ in range(6))
            scores = [score(**{**x, "age_ms": a}, basis=basis)[0] for a in ages]
            assert all(0.0 <= s <= 1.0 for s in scores)
            assert all(a >= b - 1e-9 for a, b in zip(scores, scores[1:])), (x, basis, ages, scores)


def test_not_current_never_scores_above_fresh_live():
    rng = random.Random(7)
    for _ in range(2000):
        x = _random_inputs(rng)
        # the same item's sources (a median with no raw observation at all has no live price to compare)
        x["source"] = rng.choice(SOURCES[:-1])
        fresh = score(**{**x, "age_ms": rng.randint(0, x["window_ms"])}, basis="live")[0]
        for basis in ("median", "last_seen"):
            assert score(**x, basis=basis)[0] <= fresh, (x, basis)
        # ... nor with its stale/diverging flags
        assert score(**x, basis="last_seen", flags=("stale", "diverging"))[0] <= fresh


def test_each_factor_pulls_the_right_way():
    rng = random.Random(11)
    for _ in range(500):
        x = _random_inputs(rng)
        s = score(**x)[0]
        assert score(**{**x, "snapshots_24h": x["snapshots_24h"] + 3})[0] >= s
        assert score(**{**x, "days": x["days"] + 5})[0] >= s
        assert score(**{**x, "thin": True})[0] <= s
        assert score(**x, flags=("diverging",))[0] <= s
        if x["volatility"] is not None:
            assert score(**{**x, "volatility": x["volatility"] + 0.1})[0] <= s


def test_age_factor_continuous_and_floored():
    w = 6 * H
    assert age_factor(0, w) == 1.0 and abs(age_factor(w, w) - 0.75) < 1e-12
    assert abs(age_factor(w + 1, w) - age_factor(w, w)) < 1e-6           # no jump at the window's end
    assert age_factor(10**12, w) == 0.05 and age_factor(None, w) == 0.3
    # worked example: 14 h old addon data (6 h window): 0.75 x 6 / 14
    assert abs(age_factor(14 * H, w) - 0.75 * 6 / 14) < 1e-12


def test_worked_example_ideal_market():
    """0.95 (Blizzard) x 1.0 (8 snapshots) x 1.0 (deep) x (1 - 0.25 x 10/120) x 1.0 (30 days) x 0.92 (rough)
    x (1 - 0.02) x 1.0 (live)."""
    s, parts = score(source="blizzard_api", snapshots_24h=8, thin=False, age_ms=600_000, window_ms=2 * H, days=30,
                     demand_label="rough", volatility=0.02)
    want = 0.95 * 1.0 * 1.0 * (1 - 0.25 * 10 / 120) * 1.0 * 0.92 * 0.98 * 1.0
    assert abs(s - round(want, 3)) < 1e-9 and parts["age"] == round(1 - 0.25 * 10 / 120, 3)


def test_combine_takes_the_weakest_leg():
    a = PriceQuote(100, "live", "buy", 1000, 60, 0.8, ("thin",))
    b = PriceQuote(300, "median", "sell", 500, 3600, 0.5, ("stale",))
    t = combine([a, None, b])
    assert t["conf"] == 0.5 and t["age"] == 3600 and t["basis"] == "median" and t["flags"] == ["thin", "stale"]
    assert combine([])["flags"] == ["no_price"]
