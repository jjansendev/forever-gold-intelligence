"""The time model (goldintel/timing.py, docs/TIME_MODEL.md): seconds per action from the gaps of YOUR OWN timed
records, idle gaps left out, unknown (None + reason) without records, never a default. Synthetic records only."""
from __future__ import annotations

import pytest

from goldintel import timing
from goldintel.companion.importer import import_export, parse_acts
from goldintel.db.repository import SQLiteRepository

T0 = 1_795_000_000          # seconds


# ── the gap rule ─────────────────────────────────────────────────────────────
def test_clean_gaps_give_the_median_seconds_per_action():
    times = [(T0 + 6 * i, 1) for i in range(8)]                      # one post every 6 s
    assert timing.gaps(times, 120) == [6.0] * 7
    m = timing.measure_gaps({1: times}, 120, "x")
    assert (m.seconds, m.n, m.reason) == (6.0, 7, None)


def test_idle_gaps_are_left_out_and_noise_does_not_move_the_median():
    # two sittings: 5 s, 7 s, 6 s, 30 s (a slow one), then a 2 h break, then 6 s, 5 s
    t = [T0, T0 + 5, T0 + 12, T0 + 18, T0 + 48, T0 + 48 + 7200, T0 + 48 + 7206, T0 + 48 + 7211]
    g = timing.gaps([(x, 1) for x in t], 120)
    assert 7200 not in g and len(g) == 6, "the break is not a sample"
    assert timing.measure_gaps({1: [(x, 1) for x in t]}, 120, "x").seconds == 6.0


def test_actions_in_the_same_second_are_zero_gaps_and_characters_are_not_mixed():
    assert sorted(timing.gaps([(T0, 3), (T0 + 4, 1)], 120)) == [0.0, 0.0, 4.0]
    # two characters acting at the same time: their gaps are measured apart (no 1 s gap across characters)
    a = [(T0 + 10 * i, 1) for i in range(4)]
    b = [(T0 + 10 * i + 1, 1) for i in range(4)]
    m = timing.measure_gaps({1: a, 2: b}, 120, "x")
    assert m.seconds == 10.0 and m.n == 6


def test_too_few_samples_or_no_records_is_unknown_with_the_reason():
    m = timing.measure_gaps({1: [(T0, 1), (T0 + 5, 1)]}, 120, "your timed actions (addon)")
    assert m.seconds is None and m.n == 1 and "5 needed" in m.reason
    model = timing.from_records({}, {}, {}, {}, {})
    for k in ("buy", "post", "mail", "vendor_buy", "vendor_sell", "disenchant", "travel"):
        assert model.get(k).seconds is None and model.get(k).reason, k
    assert model.cast(123).seconds is None and "Craft Tracker" in model.cast(123).reason


def test_the_money_log_is_the_fallback_for_buys_posts_and_mail():
    ledger = {"post": {1: [(T0 + 8 * i, 1) for i in range(6)]}}
    m = timing.from_records({}, ledger, {}, {}, {})
    assert m.get("post").seconds == 8.0 and "auction_deposit" in m.get("post").basis
    acts = {"post": {1: [(T0 + 4 * i, 1) for i in range(6)]}}
    m2 = timing.from_records(acts, ledger, {}, {}, {})
    assert m2.get("post").seconds == 4.0 and "addon" in m2.get("post").basis, "the addon's own times come first"


# ── crafts: measured casts; the client data has no cast time ──────────────────
def test_craft_casts_per_recipe_then_all_recipes_as_an_estimate():
    crafts = {1: [(T0, T0 + 27, 10, 3922),            # 10 casts in 27 s: 3 s each, 9 samples
                  (T0 + 600, T0 + 600, 1, 3925),      # one cast: times nothing
                  (T0 + 900, T0 + 900 + 500, 3, 3925)]}   # 250 s a cast: beyond the addon's 20 s batch rule
    m = timing.from_records({}, {}, {}, crafts, {})
    assert m.cast(3922).seconds == 3.0 and m.cast(3922).n == 9 and not m.cast(3922).estimate
    other = m.cast(3925)
    assert other.seconds == 3.0 and other.estimate and "other recipes" in other.basis


def test_the_client_recipe_export_has_no_cast_time_to_fall_back_on():
    import gzip
    import json
    from pathlib import Path
    p = Path(timing.__file__).parent / "data" / "recipes.json.gz"
    if not p.exists():
        pytest.skip("no client recipe export in this checkout")
    items = json.loads(gzip.open(p).read())["items"]
    keys = {k for r in items for k in r}
    assert not any("cast" in k for k in keys), "if the export gains cast times, timing.py should use them"


# ── travel between houses ───────────────────────────────────────────────────
def test_travel_is_timed_only_from_a_close_at_one_kind_to_an_open_at_the_other():
    ev = []
    for i, gap in enumerate((240, 260, 250)):
        base = T0 + i * 4000
        ev += [(base, "ah_open_neutral"), (base + 60, "ah_close"), (base + 60 + gap, "ah_open_faction"),
               (base + 400, "ah_close")]
    ev += [(T0 + 20000, "ah_open_faction"), (T0 + 20010, "ah_close"), (T0 + 20100, "ah_open_faction")]  # same kind
    ev += [(T0 + 30000, "ah_open_neutral"), (T0 + 30010, "ah_close"), (T0 + 40000, "ah_open_faction")]  # too late
    assert timing.travel_samples(ev) == [240.0, 260.0, 250.0]
    m = timing.from_records({}, {}, {}, {}, {1: ev})
    assert m.get("travel").seconds == 250.0 and m.get("travel").n == 3


# ── a row's minutes ─────────────────────────────────────────────────────────
def _model(buy=6.0, post=10.0, mail=2.0, travel=None, de=None, cast=None):
    m = timing.TimeModel()
    for k, v in (("buy", buy), ("post", post), ("mail", mail), ("travel", travel), ("disenchant", de)):
        m.actions[k] = timing.Measure(v, 9 if v is not None else 0, "test", None if v is not None else f"no {k}")
    if cast is not None:
        m.craft[7] = timing.Measure(cast, 12, "your casts of this recipe (Craft Tracker)")
    return m


def test_flip_minutes_commodity_vs_one_press_per_unit():
    row = {"kind": "flip", "qty": 20}
    com = timing.active_minutes(row, _model(), {"commodity": True})
    assert com["minutes"] == round((6 + 10 + 2 * 2) / 60, 2) and com["samples"] == {"buy": 9, "post": 9, "mail": 9}
    assert any("assumed" in a for a in com["assumptions"])
    gear = timing.active_minutes(row, _model(), {"commodity": False})
    assert gear["minutes"] == round((20 * 6 + 20 * 10 + 40 * 2) / 60, 2)
    unk = timing.active_minutes(row, _model(), {"commodity": None})
    assert unk["minutes"] is None and "commodity" in unk["reason"]


def test_a_missing_measurement_is_named_before_a_missing_count():
    r = timing.active_minutes({"kind": "flip", "qty": 3}, _model(buy=None), {"commodity": None})
    assert r["minutes"] is None and r["reason"].startswith("no time model for this row: buy")


def test_cross_needs_a_measured_trip():
    row = {"kind": "cross", "qty": 5}
    r = timing.active_minutes(row, _model(), {"commodity": True})
    assert r["minutes"] is None and "travel" in r["reason"]
    r = timing.active_minutes(row, _model(travel=240.0), {"commodity": True})
    assert r["minutes"] == round((6 + 10 + 4 + 240) / 60, 2)


def test_craft_with_a_measured_cast_and_unknown_without():
    row = {"kind": "craft", "qty": 4, "recipe_id": 7}
    ev = {"reagents": [{"item_id": 1, "quantity": 8}, {"item_id": 2, "quantity": 4}],
          "reagent_commodity": [True, True], "out_commodity": True, "units_out": 4}
    r = timing.active_minutes(row, _model(cast=3.0), ev)
    assert r["minutes"] == round((4 * 3 + 2 * 6 + 1 * 10 + 3 * 2) / 60, 2)
    assert [s["step"] for s in r["steps"]] == ["craft", "buy", "post", "mail"] and not r["estimate"]
    r = timing.active_minutes(row, _model(), ev)
    assert r["minutes"] is None and r["reason"].startswith("no time model for this row: craft")


def test_disenchant_vendor_shuffle_and_farming():
    de = timing.active_minutes({"kind": "disenchant", "qty": 3}, _model(de=4.0), {"mat_types": 2})
    assert de["minutes"] == round((3 * 6 + 3 * 4 + 2 * 10 + 5 * 2) / 60, 2)
    assert timing.active_minutes({"kind": "disenchant", "qty": 3}, _model(de=4.0), {})["minutes"] is None
    for k in ("vendor_ah", "ah_vendor", "shuffle"):
        r = timing.active_minutes({"kind": k, "qty": 3}, _model(), {})
        assert r["minutes"] is None and r["reason"].startswith("no time model"), k
    f = timing.active_minutes({"kind": "farm", "started_at": 0, "ended_at": 90 * 60_000}, None)
    assert f["minutes"] == 90.0 and "session" in f["basis"]
    assert timing.active_minutes({"kind": "farm", "started_at": 0, "ended_at": None}, None)["minutes"] is None
    assert timing.active_minutes({"kind": "flip", "qty": 1}, None)["minutes"] is None


# ── the addon's records through the importer, and measure() on the database ──
def _sv(acts: list[str], crafts: str = "") -> bytes:
    a = ", ".join(f'"{x}"' for x in acts)
    return (b'GoldIntelDB = { ["schema"] = 3, ["characters"] = { ["Me-Forever"] = { ["info"] = { ["name"] = "Me", '
            b'["realm"] = "Forever", ["region"] = "us", ["faction"] = "Horde" }, ["acts"] = { ' + a.encode() + b' }'
            + crafts.encode() + b' } } }')


def test_parse_acts_counts_same_second_entries_and_skips_bad_ones():
    got = parse_acts([f"{T0},p", f"{T0},p", f"{T0 + 3},b", "junk", f"{T0},zz", 5, "-4,p", f"{T0},on"])
    assert got == {("post", T0): 2, ("buy", T0 + 3): 1, ("ah_open_neutral", T0): 1}


def test_import_is_idempotent_and_measure_reads_it(tmp_path):
    repo = SQLiteRepository(str(tmp_path / "t.db"))
    posts = [f"{T0 + 7 * i},p" for i in range(8)] + [f"{T0 + 7 * 7},p"]          # the last second twice
    crafts = (', ["crafts"] = { { ["r"] = 3922, ["t"] = ' + str(T0) + ', ["t2"] = ' + str(T0 + 30)
              + ', ["n"] = 11 } }')
    import_export(repo, _sv(posts, crafts))
    import_export(repo, _sv(posts, crafts))                                       # the same file again
    rows = repo.query("SELECT action, n FROM action_time WHERE action='post' ORDER BY started_at")
    assert len(rows) == 8 and rows[-1]["n"] == 2
    c = repo.one("SELECT started_at, ended_at, n, ref FROM action_time WHERE action='craft'")
    assert (c["started_at"], c["ended_at"], c["n"], c["ref"]) == (T0 * 1000, (T0 + 30) * 1000, 11, 3922)
    m = timing.measure(repo, (T0 + 100) * 1000)
    assert m.get("post").seconds == 7.0 and m.get("post").n == 8                  # 7 gaps of 7 s + one of 0
    assert m.cast(3922).seconds == 3.0 and m.get("buy").seconds is None and m.get("buy").reason
    repo.close()


def test_an_old_database_without_the_table_measures_nothing(tmp_path):
    class Stub:
        def query(self, *a, **k):
            raise RuntimeError("no such table")
    m = timing.measure(Stub(), T0 * 1000)
    assert m.get("buy").seconds is None and len(m.notes) == 3


# ── migration 20 (additive, STRICT) ─────────────────────────────────────────
def test_migration_20_adds_a_strict_action_time_table_to_an_old_database(tmp_path):
    import sqlite3

    from goldintel.db import repository as R
    assert 20 in R.ADDITIVE_STEPS and R.LATEST_VERSION >= 20
    db = tmp_path / "old.db"
    R._MIGRATED.clear()
    SQLiteRepository(str(db)).close()
    c = sqlite3.connect(db)
    c.executescript("DROP TABLE action_time; DELETE FROM schema_migrations WHERE version >= 20; PRAGMA user_version = 0;")
    c.close()
    R._MIGRATED.clear()
    repo = SQLiteRepository(str(db))
    assert repo.one("SELECT version FROM schema_migrations WHERE version=20")
    if R.supports_strict():
        assert repo.one("SELECT strict FROM pragma_table_list WHERE name='action_time'")["strict"] == 1
        with pytest.raises(sqlite3.IntegrityError):
            repo.conn.execute("INSERT INTO action_time VALUES (1, 'post', 'soon', 1, 1, NULL)")
    repo.close()
