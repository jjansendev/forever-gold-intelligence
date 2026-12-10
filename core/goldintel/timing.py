"""The time model: minutes of your own time a board row takes, measured from your own records (docs/TIME_MODEL.md).

Nothing here is a default. Each step of a trade (an AH buy, a post, a mail take, a craft cast, a disenchant, a
trip between houses) has a seconds-per-action figure only when your records measure it:

  1. your measurement: the gaps between consecutive actions of one kind in one sitting (below);
  2. client data where it is a fact: the client export (recipes.json.gz / recipe_catalog) has no cast times
     (only cooldown_ms, which is a cooldown, not a cast), so there is nothing to take from it today;
  3. otherwise unknown: None with the reason. Never a typical figure from elsewhere.

**Gap rule.** Per character, the times of one action kind in order. A gap between two consecutive actions of at
most `CAP_S[kind]` seconds is one sample of the seconds that action takes (searching for and pressing the next
one included); a longer gap is a break (idle, chat, travel, another activity) and is left out. Several actions
in the same second (the records keep whole seconds) are gaps of 0. A figure needs `MIN_SAMPLES` samples; it is
the median of them (robust to the odd long gap under the cap).

Sources, in order (the first with enough samples wins; the basis says which):
  buy, post, mail       the addon's action times (action_time, addon 0.22+: one entry per post / buy / mail
                        take, recorded from post-hooks), else the money ledger (gold_transaction from the
                        addon's money log: `auction_deposit` = a post, `auction_spend` = a buy, `mail_in` = a
                        mail with gold; a post without a deposit or a mail without gold is not in it)
  vendor_buy/_sell      the money ledger (`vendor_purchase`, `vendor_sale`)
  disenchant            your Disenchant Tracker records (de_event)
  craft                 the Craft Tracker's batches: a batch of n back-to-back casts (the addon joins casts at
                        most 20 s apart) from first to last cast gives n-1 casts of (last-first)/(n-1) s.
                        Per recipe first; else your casts of all recipes (an estimate: cast times differ)
  travel                AH closed at one kind of house (neutral / faction) to the AH opened at the other kind,
                        at most TRAVEL_CAP_S later (action_time ah_open_* / ah_close)
  farming               a recorded session's own start and end

**Presses per row** (`active_minutes`): a commodity is bought in one purchase and posted in one post whatever
the quantity (the Retail-style AH API the Forever client uses: StartCommoditiesPurchase/ConfirmCommoditiesPurchase
and PostCommodity take a quantity); a non-commodity auction holds one unit (gear does not stack), so it is one
press per unit. Whether an item is a commodity comes from market/owned.commodity_status (unknown: the row's time
is unknown). Mail: ONE take per auction bought and per auction posted is ASSUMED (one mail per won and per sold
auction; a commodity sold to several buyers sends more, unsold ones come back): the basis says so.

Pure where it can be: `active_minutes` takes the row, its evidence and a `TimeModel`; only `measure` reads the
database.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from statistics import median
from typing import Any, Iterable

CAP_S = {"buy": 120, "post": 120, "mail": 60, "vendor_buy": 60, "vendor_sell": 60, "disenchant": 60}
CRAFT_CAP_S = 20             # the addon's own batch rule (Collectors.lua onCast): casts at most 20 s apart
TRAVEL_CAP_S = 30 * 60       # a close-to-open at the other kind of house later than this is not one trip
MIN_SAMPLES = 5
MIN_TRAVEL = 3
LOOKBACK_MS = 180 * 86_400_000

LEDGER = {"post": "auction_deposit", "buy": "auction_spend", "mail": "mail_in", "vendor_buy": "vendor_purchase",
          "vendor_sell": "vendor_sale"}
NO_RECORDS = {
    "buy": "no AH buys of yours are timed yet (addon 0.22+ records them; older imports: the money log's AH spends)",
    "post": "no posts of yours are timed yet (addon 0.22+ records them; older imports: the money log's deposits)",
    "mail": "no mail takes of yours are timed yet (addon 0.22+ records them; older imports: gold taken from mail)",
    "vendor_buy": "no vendor purchases of yours are timed yet (the money log's vendor spends)",
    "vendor_sell": "no vendor sales of yours are timed yet (the money log's vendor income)",
    "disenchant": "no disenchants of yours are timed yet (Disenchant Tracker records)",
    "craft": "no craft batches of two or more casts are timed yet (Craft Tracker; addon 0.22+ exports the last cast)",
    "travel": "no trip between a neutral and a faction auction house is timed yet (addon 0.22+ records AH visits)",
}


@dataclass
class Measure:
    """Seconds one action takes, or None with the reason."""
    seconds: float | None
    n: int
    basis: str
    reason: str | None = None
    estimate: bool = False

    def as_dict(self) -> dict:
        return {"seconds": self.seconds, "n": self.n, "basis": self.basis, "reason": self.reason,
                "estimate": self.estimate}


@dataclass
class TimeModel:
    actions: dict[str, Measure] = field(default_factory=dict)        # buy, post, mail, vendor_*, disenchant, travel
    craft: dict[int, Measure] = field(default_factory=dict)           # recipe id -> its casts
    craft_any: Measure | None = None                                   # all your casts (an estimate for others)
    notes: list[str] = field(default_factory=list)

    def get(self, kind: str) -> Measure:
        m = self.actions.get(kind)
        return m if m is not None else Measure(None, 0, "none", NO_RECORDS.get(kind, f"no {kind} timed"))

    def cast(self, recipe_id) -> Measure:
        try:
            m = self.craft.get(int(recipe_id))
        except (TypeError, ValueError):
            m = None
        if m is not None and m.seconds is not None:
            return m
        if self.craft_any is not None and self.craft_any.seconds is not None:
            a = self.craft_any
            return Measure(a.seconds, a.n, "your casts of other recipes (an estimate: cast times differ by recipe)",
                           None, True)
        return Measure(None, 0, "none", NO_RECORDS["craft"])

    def summary(self) -> dict:
        return {"actions": {k: v.as_dict() for k, v in sorted(self.actions.items())},
                "craft_recipes": len([m for m in self.craft.values() if m.seconds is not None]),
                "craft_any": self.craft_any.as_dict() if self.craft_any else None, "notes": self.notes}


# ── pure measurement ────────────────────────────────────────────────────────
def gaps(times: Iterable[tuple[int, int]], cap_s: float) -> list[float]:
    """Samples of seconds per action from one character's (seconds, count) times of one kind: n actions in the
    same second are n-1 gaps of 0; a gap between consecutive seconds is a sample when <= cap_s (else a break)."""
    out: list[float] = []
    prev = None
    for t, n in sorted(times):
        n = max(1, int(n))
        if prev is not None:
            g = t - prev
            if 0 <= g <= cap_s:
                out.append(float(g))
        out.extend([0.0] * (n - 1))
        prev = t
    return out


def measure_gaps(by_char: dict[Any, list[tuple[int, int]]], cap_s: float, basis: str, *,
                 min_samples: int = MIN_SAMPLES) -> Measure:
    samples: list[float] = []
    for times in by_char.values():
        samples.extend(gaps(times, cap_s))
    if len(samples) < min_samples:
        return Measure(None, len(samples), basis, f"{len(samples)} timed gap(s) under {cap_s:g} s in {basis}; "
                                                  f"{min_samples} needed")
    return Measure(round(median(samples), 2), len(samples), basis)


def craft_casts(batches: Iterable[tuple[int, int, int]]) -> list[tuple[float, int]]:
    """(first s, last s, casts) batches -> (seconds per cast, weight = casts - 1). One-cast batches time nothing."""
    out = []
    for t, t2, n in batches:
        if n >= 2 and t2 >= t:
            per = (t2 - t) / (n - 1)
            if per <= CRAFT_CAP_S:
                out.append((per, n - 1))
    return out


def weighted_median(pairs: list[tuple[float, int]]) -> float | None:
    pairs = sorted(p for p in pairs if p[1] > 0)
    total = sum(w for _, w in pairs)
    if not total:
        return None
    half, run = total / 2.0, 0
    for v, w in pairs:
        run += w
        if run >= half:
            return v
    return pairs[-1][0]


def measure_casts(pairs: list[tuple[float, int]], basis: str) -> Measure:
    n = sum(w for _, w in pairs)
    if n < MIN_SAMPLES:
        return Measure(None, n, basis, f"{n} timed cast(s) in {basis}; {MIN_SAMPLES} needed")
    v = weighted_median(pairs)
    return Measure(None if v is None else round(v, 2), n, basis)


def travel_samples(events: Iterable[tuple[int, str]]) -> list[float]:
    """One character's AH visits in time order [(seconds, action)]: a close at one kind of house followed by an
    open at the OTHER kind within TRAVEL_CAP_S is one trip. An open of unknown kind, or a close not followed by
    an open, times nothing."""
    out = []
    kind, closed_at = None, None
    for t, a in sorted(events):
        if a in ("ah_open_neutral", "ah_open_faction", "ah_open"):
            k = {"ah_open_neutral": "neutral", "ah_open_faction": "faction"}.get(a)
            if closed_at is not None and kind is not None and k is not None and k != kind \
                    and 0 <= t - closed_at <= TRAVEL_CAP_S:
                out.append(float(t - closed_at))
            kind, closed_at = k, None
        elif a == "ah_close":
            closed_at = t
    return out


def from_records(acts: dict[str, dict[Any, list[tuple[int, int]]]], ledger: dict[str, dict[Any, list[tuple[int, int]]]],
                 de: dict[Any, list[tuple[int, int]]], crafts: dict[Any, list[tuple[int, int, int, int]]],
                 visits: dict[Any, list[tuple[int, str]]]) -> TimeModel:
    """The model from records already read (pure; times in seconds). acts / ledger: {kind: {character: [(s, n)]}};
    de: {character: [(s, 1)]}; crafts: {character: [(first s, last s, casts, recipe)]}; visits: {character: [(s,
    action)]}."""
    m = TimeModel()
    for kind in ("buy", "post", "mail"):
        a = measure_gaps(acts.get(kind) or {}, CAP_S[kind], "your timed actions (addon)")
        if a.seconds is None and ledger.get(kind):
            b = measure_gaps(ledger[kind], CAP_S[kind], f"your money log ({LEDGER[kind]})")
            a = b if b.seconds is not None or b.n > a.n else a
        if a.seconds is None and not a.n:
            a.reason = NO_RECORDS[kind]
        m.actions[kind] = a
    for kind in ("vendor_buy", "vendor_sell"):
        a = measure_gaps(ledger.get(kind) or {}, CAP_S[kind], f"your money log ({LEDGER[kind]})")
        if a.seconds is None and not a.n:
            a.reason = NO_RECORDS[kind]
        m.actions[kind] = a
    d = measure_gaps(de or {}, CAP_S["disenchant"], "your Disenchant Tracker records")
    if d.seconds is None and not d.n:
        d.reason = NO_RECORDS["disenchant"]
    m.actions["disenchant"] = d
    trips = [x for ev in (visits or {}).values() for x in travel_samples(ev)]
    if len(trips) >= MIN_TRAVEL:
        m.actions["travel"] = Measure(round(median(trips), 1), len(trips), "your AH visits (addon)")
    else:
        m.actions["travel"] = Measure(None, len(trips), "your AH visits (addon)",
                                      NO_RECORDS["travel"] if not trips else
                                      f"{len(trips)} timed trip(s) between houses; {MIN_TRAVEL} needed")
    per_recipe: dict[int, list[tuple[float, int]]] = {}
    for rows in (crafts or {}).values():
        for t, t2, n, rid in rows:
            for p in craft_casts([(t, t2, n)]):
                per_recipe.setdefault(int(rid), []).append(p)
    for rid, pairs in per_recipe.items():
        m.craft[rid] = measure_casts(pairs, "your casts of this recipe (Craft Tracker)")
    allp = [p for pairs in per_recipe.values() for p in pairs]
    m.craft_any = measure_casts(allp, "your casts of all recipes (Craft Tracker)") if allp else None
    return m


# ── reading the records ─────────────────────────────────────────────────────
def measure(repo, now: int | None = None) -> TimeModel:
    """Read your records (action_time, gold_transaction, de_event) of the last LOOKBACK_MS and measure. A table
    that is missing (an older database) contributes nothing; that is named in `notes`, never a default."""
    import time as _time
    now = int(now if now is not None else _time.time() * 1000)
    since = now - LOOKBACK_MS
    acts: dict[str, dict] = {}
    ledger: dict[str, dict] = {}
    de: dict = {}
    crafts: dict = {}
    visits: dict = {}
    notes: list[str] = []
    try:
        for r in repo.query("SELECT character_id c, action a, started_at s, ended_at e, n, ref FROM action_time "
                            "WHERE started_at>=? ORDER BY character_id, started_at", (since,)):
            s = int(r["s"]) // 1000
            if r["a"] in ("buy", "post", "mail"):
                acts.setdefault(r["a"], {}).setdefault(r["c"], []).append((s, int(r["n"])))
            elif r["a"] == "craft" and r["ref"] is not None:
                crafts.setdefault(r["c"], []).append((s, int(r["e"]) // 1000, int(r["n"]), int(r["ref"])))
            elif r["a"].startswith("ah_"):
                visits.setdefault(r["c"], []).append((s, r["a"]))
    except Exception as e:  # noqa: BLE001 - before migration 20 / a stub repository: nothing measured
        notes.append(f"action times not read ({str(e)[:60]})")
    try:
        cats = {v: k for k, v in LEDGER.items()}
        for r in repo.query(f"""SELECT character_id c, occurred_at t, category k FROM gold_transaction
                                WHERE source='addon' AND duplicate_of IS NULL AND occurred_at>=?
                                  AND category IN ({','.join('?' * len(cats))})""", (since, *cats)):
            if r["c"] is None:
                continue
            ledger.setdefault(cats[r["k"]], {}).setdefault(r["c"], []).append((int(r["t"]) // 1000, 1))
    except Exception as e:  # noqa: BLE001
        notes.append(f"money log not read ({str(e)[:60]})")
    try:
        for r in repo.query("SELECT character_id c, occurred_at t FROM de_event WHERE occurred_at>=?", (since,)):
            de.setdefault(r["c"], []).append((int(r["t"]) // 1000, 1))
    except Exception as e:  # noqa: BLE001
        notes.append(f"disenchant records not read ({str(e)[:60]})")
    model = from_records(acts, _merge_same_second(ledger), _merge_same_second({"de": de}).get("de", {}), crafts, visits)
    model.notes = notes
    return model


def _merge_same_second(d: dict[str, dict[Any, list[tuple[int, int]]]]) -> dict:
    out: dict = {}
    for k, by in d.items():
        for c, times in by.items():
            acc: dict[int, int] = {}
            for t, n in times:
                acc[t] = acc.get(t, 0) + n
            out.setdefault(k, {})[c] = sorted(acc.items())
    return out


# ── a row's minutes ─────────────────────────────────────────────────────────
def _presses(commodity: bool | None, units) -> int | None:
    """AH presses to buy or post `units` of one item: 1 for a commodity, one per unit otherwise (an auction of a
    non-commodity holds one unit). None when it is not known whether the item is a commodity."""
    if commodity is None:
        return None
    try:
        u = float(units)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(u) or u <= 0:
        return None
    return 1 if commodity else int(math.ceil(u))


def farming_minutes(started_at: int | None, ended_at: int | None) -> dict:
    """A recorded farming session's own length (its hours are the time it took)."""
    if started_at is None or ended_at is None or ended_at <= started_at:
        return {"minutes": None, "reason": "the session has no recorded end", "basis": None, "steps": []}
    m = (ended_at - started_at) / 60000.0
    return {"minutes": round(m, 1), "reason": None, "basis": "your recorded session (start to end)",
            "steps": [{"step": "farm", "count": 1, "seconds_each": round(m * 60, 1), "n": 1,
                       "basis": "your recorded session"}], "samples": {"farm": 1}, "estimate": False}


def active_minutes(row: dict, model: TimeModel | None, ev: dict | None = None) -> dict:
    """Minutes of your own time the board row takes: {minutes, basis, steps [{step, count, seconds_each, n,
    basis}], samples {step: n}, estimate, assumptions} or {minutes: None, reason}. `ev`: the row's evidence
    (commodity status of its items: `commodity`, `out_commodity`, `reagent_commodity` [bool|None per reagent],
    `reagents`, `units_out`, `mat_types`), `model`: measure(). A step without a measurement is reported before
    a press count that is not known."""
    ev = ev or {}
    kind = row.get("kind")
    if kind == "farm":
        return farming_minutes(row.get("started_at"), row.get("ended_at"))
    if model is None:
        return _none("no time model: your records were not read")
    plan: list[tuple[str, int | None, Measure]] = []       # (step, presses or None, measure)
    count_reason = None
    assumptions: list[str] = []
    q = row.get("qty")
    mail_note = ("one mail take per auction bought and per auction posted (assumed: one mail per won and per sold "
                 "auction; a commodity sold to several buyers sends more)")
    not_commodity = ("whether the item is a commodity (one purchase / one post) or not (one press per unit) is not "
                     "known")

    def add_mail(*counts) -> None:
        plan.append(("mail", None if any(c is None for c in counts) else sum(counts), model.get("mail")))

    if kind in ("flip", "swing", "cross"):
        c = ev.get("commodity")
        b = p = _presses(c, q)
        if b is None:
            count_reason = not_commodity
        plan.extend([("buy", b, model.get("buy")), ("post", p, model.get("post"))])
        add_mail(b, p)
        if kind == "cross":
            plan.append(("travel", 1, model.get("travel")))
        assumptions.append(mail_note)
    elif kind == "craft":
        oc, rc = ev.get("out_commodity"), ev.get("reagent_commodity")
        reagents = ev.get("reagents") or []
        buys: int | None = 0
        if not isinstance(rc, list) or len(rc) != len(reagents) or not reagents:
            buys, count_reason = None, "whether its reagents are commodities is not known"
        else:
            for r, com in zip(reagents, rc):
                pr = _presses(com, r.get("quantity") if isinstance(r, dict) else None)
                if pr is None:
                    buys, count_reason = None, "whether its reagents are commodities (or their quantities) is not known"
                    break
                buys = (buys or 0) + pr
        posts = _presses(oc, ev.get("units_out") or q)
        if posts is None and count_reason is None:
            count_reason = "whether its product is a commodity is not known"
        casts = _num_int(q) or None
        plan.extend([("craft", casts, model.cast(row.get("recipe_id"))), ("buy", buys, model.get("buy")),
                     ("post", posts, model.get("post"))])
        add_mail(buys, posts)
        assumptions.append("every reagent bought on the AH (reagents you hold take less)")
        assumptions.append(mail_note)
    elif kind == "disenchant":
        mats = ev.get("mat_types")
        units = _num_int(q) or None
        if not mats:
            count_reason = "the materials it gives are not listed on the row"
        plan.extend([("buy", units, model.get("buy")), ("disenchant", units, model.get("disenchant")),
                     ("post", int(mats) if mats else None, model.get("post"))])
        add_mail(units, int(mats) if mats else None)
        assumptions.append("one auction per item bought (gear does not stack); one post per material (a commodity)")
        assumptions.append(mail_note)
    elif kind == "vendor_ah":
        return _none("no time model for this row: how many units one vendor purchase buys is not recorded")
    elif kind == "ah_vendor":
        return _none("no time model for this row: how many vendor sales (bag slots) the units make is not recorded")
    elif kind == "shuffle":
        return _none("no time model for this row: the steps of a run (crafts, disenchants, posts) are not itemised "
                     "on the row")
    else:
        return _none(f"no time model for {kind!r} rows")
    for step, _count, ms in plan:
        if ms.seconds is None:
            return _none(f"no time model for this row: {step}: {ms.reason or 'not measured'}")
    if count_reason is not None or any(c is None for _, c, _ in plan):
        return _none(f"no time model for this row: {count_reason or 'a step count is not known'}")
    total, steps, samples, estimate = 0.0, [], {}, False
    for step, count, ms in plan:
        n = int(count or 0)
        secs = float(ms.seconds or 0.0)
        total += n * secs
        estimate = estimate or ms.estimate
        steps.append({"step": step, "count": n, "seconds_each": secs, "n": ms.n, "basis": ms.basis})
        samples[step] = ms.n
    return {"minutes": round(total / 60.0, 2), "reason": None, "steps": steps, "samples": samples,
            "estimate": estimate, "assumptions": assumptions,
            "basis": "; ".join(f"{s['count']} {s['step']} x {s['seconds_each']:g} s ({s['basis']}, {s['n']} samples)"
                               for s in steps)}


def _num_int(v) -> int:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return 0
    return int(math.ceil(f)) if math.isfinite(f) and f > 0 else 0


def _none(reason: str) -> dict:
    return {"minutes": None, "reason": reason, "basis": None, "steps": [], "samples": {}, "estimate": False}
