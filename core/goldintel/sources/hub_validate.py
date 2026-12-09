"""Value checks for everything imported from the shared data repo (GI-006).

The repo's sha256 values come from its own manifest, so they prove a file arrived intact, not that
its contents are sane. Every field is type- and range-checked here before anything is written, and
a file with any bad value is rejected whole (the caller reports it; nothing of it is stored).
Bounds are wide (well above anything WoW: Forever produces) so real data never trips them.

Manifest versions (docs/DATA_PIPELINE.md): `format` is the breaking version and the app reads exactly
the formats in SUPPORTED_FORMATS; within a format the data repo only ever ADDS optional keys
(`format_minor` counts those). The keys of format 1.0 are checked strictly (check_manifest: any bad
entry rejects the manifest). The additive, informational sections (`health`, `pipeline`,
`history_partial`) are read leniently (read_health, read_pipeline, read_partial): a malformed one is
reported as unreadable and treated as unknown, it never blocks the price data and nothing from it is
shown unchecked.
"""
from __future__ import annotations

import math
import re

PRICE_MAX = 10 ** 12              # copper; the AH's own cap is 9,999,999g 99s 99c = 99,999,999,999
COUNT_MAX = 10 ** 9
VALUE_MAX = 10 ** 15              # sums of copper (sold value of a day)
ID_MAX = 2 ** 31 - 1
TS_MAX = 10 ** 14                 # ms; year 5138
DAY_MAX = 10 ** 6                 # days since 1970
NAME_MAX = 200
_SHA_RE = re.compile(r"^[0-9a-f]{64}$")
_PATH_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]{0,255}$")
_KEY_RE = re.compile(r"^[0-9]{1,10}(\|[A-Za-z0-9:;=,._-]{0,200})?$")    # item key: id or id|variant
_REGION_RE = re.compile(r"^[a-z]{2,4}$")
_WORD_RE = re.compile(r"^[A-Za-z0-9_ .:-]{0,64}$")
_SCOPE_RE = re.compile(r"^(items|commodities)$")
_CLASS_RE = re.compile(r"^[A-Za-z0-9_]{1,40}$")
SUPPORTED_FORMATS = (1,)
AUCTION_ID_MAX = 2 ** 53          # auction ids are already past 4e8 (Dec 2026) and only grow
SIZE_MAX = 2 ** 40
SCOPES = ("items", "commodities")


class Invalid(ValueError):
    pass


def _fail(where: str, what: str):
    raise Invalid(f"rejected: {where}: {what}")


def is_int(v) -> bool:
    return type(v) is int                          # not bool, not float


def int_in(v, lo, hi, where, *, null=False):
    if v is None and null:
        return
    if not is_int(v) or not lo <= v <= hi:
        _fail(where, f"expected a whole number {lo}..{hi}, got {v!r}"[:200])


def num_in(v, lo, hi, where, *, null=False):
    if v is None and null:
        return
    if type(v) not in (int, float) or (type(v) is float and not math.isfinite(v)) or not lo <= v <= hi:
        _fail(where, f"expected a number {lo}..{hi}, got {v!r}"[:200])


def text(v, where, *, null=False, max_len=NAME_MAX, pattern=None):
    if v is None and null:
        return
    if not isinstance(v, str) or len(v) > max_len or "\x00" in v or (pattern is not None and not pattern.match(v)):
        _fail(where, f"bad text {v!r}"[:200])


def path(v, where):
    if not isinstance(v, str) or not _PATH_RE.match(v) or ".." in v or "//" in v:
        _fail(where, f"bad file path {v!r}"[:200])


def sha(v, where):
    if not isinstance(v, str) or not _SHA_RE.match(v):
        _fail(where, "bad sha256")


def item_id_key(k, where):
    if not isinstance(k, str) or not k.isdigit() or not 0 < int(k) <= ID_MAX:
        _fail(where, f"bad item id {k!r}"[:200])


# ── manifest ────────────────────────────────────────────────────────────────
def check_manifest(m: dict) -> None:
    """Format 1.0 keys, strictly. Unknown keys are ignored (the data repo may add optional ones)."""
    if not isinstance(m, dict):
        _fail("manifest", "expected an object")
    text(m.get("region") or "us", "manifest.region", pattern=_REGION_RE)
    int_in(m.get("format_minor"), 0, 10_000, "manifest.format_minor", null=True)
    num_in(m.get("keep_hours"), 0, 100_000, "manifest.keep_hours", null=True)
    houses = m.get("houses")
    if houses is not None:
        if not isinstance(houses, list) or len(houses) > 10_000:
            _fail("manifest.houses", "expected a list")
        for i, h in enumerate(houses):
            if not isinstance(h, dict):
                _fail(f"manifest.houses[{i}]", "expected an object")
            int_in(h.get("id"), 1, ID_MAX, f"manifest.houses[{i}].id")
            text(h.get("name"), f"manifest.houses[{i}].name", null=True)
    int_in(m.get("generated_at"), 0, TS_MAX, "manifest.generated_at", null=True)
    text(m.get("attribution"), "manifest.attribution", null=True, max_len=2000)
    int_in(m.get("history_days"), 0, 10_000, "manifest.history_days", null=True)
    errs = m.get("errors")
    if errs is not None and not (isinstance(errs, list) and all(isinstance(e, str) and len(e) < 2000 for e in errs)):
        _fail("manifest.errors", "expected a list of messages")
    for key in ("snapshots", "history"):
        lst = m.get(key)
        if lst is None:
            continue
        if not isinstance(lst, list) or len(lst) > 200_000:
            _fail(f"manifest.{key}", "expected a list")
        paths: set = set()
        idents: set = set()
        ident: tuple
        for i, s in enumerate(lst):
            w = f"manifest.{key}[{i}]"
            if not isinstance(s, dict):
                _fail(w, "expected an object")
            path(s.get("path"), w + ".path")
            sha(s.get("sha256"), w + ".sha256")
            int_in(s.get("house_id"), 1, ID_MAX, w + ".house_id")
            text(s.get("house_name"), w + ".house_name", null=True)
            int_in(s.get("bytes"), 0, SIZE_MAX, w + ".bytes", null=True)
            if key == "snapshots":
                int_in(s.get("last_modified"), 1, TS_MAX, w + ".last_modified")
                int_in(s.get("fetched_at"), 0, TS_MAX, w + ".fetched_at", null=True)
                text(s.get("scope"), w + ".scope", pattern=_SCOPE_RE)
                ident = (s["house_id"], s["scope"], s["last_modified"])
            else:
                int_in(s.get("day"), 0, DAY_MAX, w + ".day")
                int_in(s.get("snapshots"), 0, COUNT_MAX, w + ".snapshots", null=True)
                ident = (s["house_id"], s["day"])
            # the same file, or the same house and time, listed twice: which checksum is the true one?
            if s["path"] in paths or ident in idents:
                _fail(w, "listed twice")
            paths.add(s["path"])
            idents.add(ident)
    for key in ("items", "recipes"):
        meta = m.get(key)
        if meta is None:
            continue
        if not isinstance(meta, dict):
            _fail(f"manifest.{key}", "expected an object")
        if meta.get("sha256") is not None:
            sha(meta["sha256"], f"manifest.{key}.sha256")
        if meta.get("path") is not None:
            path(meta["path"], f"manifest.{key}.path")


# ── history/<house>/<day>.json.gz ───────────────────────────────────────────
PRICE_FIELDS = ("min_unit", "p10_unit", "median_unit", "mean_unit", "max_unit", "market_value")


def check_history(doc: dict, fields: list, demand_fields: list) -> None:
    int_in(doc.get("day"), 0, DAY_MAX, "history.day")
    items = doc.get("items") or {}
    if not isinstance(items, dict):
        _fail("history.items", "expected an object")
    n = len(fields)
    kinds = [("price" if f in PRICE_FIELDS else "thin" if f == "thin" else "count") for f in fields]
    for key, v in items.items():
        if not isinstance(key, str) or not _KEY_RE.match(key):
            _fail("history.items", f"bad item key {key!r}"[:200])
        if not isinstance(v, list) or len(v) != n:
            _fail(f"history.items[{key}]", f"expected {n} values")
        for x, f, kind in zip(v, fields, kinds):
            if kind == "price":
                int_in(x, 0, PRICE_MAX, f"history.items[{key}].{f}", null=True)
            elif kind == "thin":
                if x not in (0, 1) or type(x) not in (int, bool):
                    _fail(f"history.items[{key}].thin", f"expected 0/1, got {x!r}"[:200])
            else:
                int_in(x, 0, COUNT_MAX, f"history.items[{key}].{f}")
    d2 = doc.get("demand2")
    if d2 and doc.get("demand2_fields") == demand_fields:
        if not isinstance(d2, dict):
            _fail("history.demand2", "expected an object")
        m = len(demand_fields)
        for key, v in d2.items():
            if not isinstance(key, str) or not _KEY_RE.match(key):
                _fail("history.demand2", f"bad item key {key!r}"[:200])
            if not isinstance(v, list) or len(v) != m:
                _fail(f"history.demand2[{key}]", f"expected {m} values")
            for x, f in zip(v, demand_fields):
                num_in(x, 0, VALUE_MAX, f"history.demand2[{key}].{f}", null=True)


# ── items.json.gz (names, vendor prices: Blizzard static data) ──────────────
def _cls(v, where):
    if isinstance(v, dict):
        int_in(v.get("id"), 0, 10_000, where + ".id", null=True)
    else:
        int_in(v, 0, 10_000, where, null=True)


def check_items(doc) -> None:
    if not isinstance(doc, dict):
        _fail("items", "expected an object")
    for k, d in doc.items():
        w = f"items[{k}]"[:40]
        item_id_key(k, w)
        if not isinstance(d, dict):
            _fail(w, "expected an object")
        if d.get("missing"):
            continue
        text(d.get("name"), w + ".name", null=True)
        text(d.get("source"), w + ".source", null=True, pattern=re.compile(r"^[a-z0-9_]{1,64}$"))
        q = d.get("quality")
        if isinstance(q, dict):
            text(q.get("type"), w + ".quality.type", null=True, pattern=_WORD_RE)
        else:
            int_in(q, 0, 10, w + ".quality", null=True)
        int_in(d.get("level"), 0, 10_000, w + ".level", null=True)
        int_in(d.get("required_level"), 0, 10_000, w + ".required_level", null=True)
        int_in(d.get("sell_price"), 0, PRICE_MAX, w + ".sell_price", null=True)
        int_in(d.get("fetched_at"), 0, TS_MAX, w + ".fetched_at", null=True)
        for c in ("class", "subclass", "item_class", "item_subclass"):
            if c in d:
                _cls(d[c], f"{w}.{c}")


# ── recipes.json.gz (recipe catalog + Forever client item data) ─────────────
def check_recipes(payload: dict) -> None:
    text(payload.get("build"), "recipes.build", null=True, max_len=64)
    if len(payload["recipes"]) > 1_000_000:
        _fail("recipes", "too many recipes")
    for i, r in enumerate(payload["recipes"]):
        w = f"recipes[{i}]"
        if not isinstance(r, dict):
            _fail(w, "expected an object")
        int_in(r.get("id"), 1, ID_MAX, w + ".id")
        text(r.get("name"), w + ".name")
        prof = r.get("profession")
        if not is_int(prof):
            text(prof, w + ".profession", max_len=64)
        int_in(r.get("skill"), 0, ID_MAX, w + ".skill")
        for c in ("orange", "yellow", "green", "grey"):
            if c != "orange" and c not in r:
                _fail(w, f"missing {c}")
            int_in(r.get(c), 0, 10_000, f"{w}.{c}", null=True)
        text(r.get("orange_source"), w + ".orange_source", null=True, max_len=64)
        text(r.get("learn"), w + ".learn", null=True, max_len=64)
        int_in(r.get("teach_item"), 1, ID_MAX, w + ".teach_item", null=True)
        int_in(r.get("teach_skill"), 0, 10_000, w + ".teach_skill", null=True)
        int_in(r.get("cooldown_ms"), 0, TS_MAX, w + ".cooldown_ms", null=True)
        reag = r.get("reagents")
        if not isinstance(reag, list) or len(reag) > 64:
            _fail(w + ".reagents", "expected a list")
        for j, x in enumerate(reag):
            if not isinstance(x, list) or len(x) != 2:
                _fail(f"{w}.reagents[{j}]", "expected [item id, quantity]")
            int_in(x[0], 1, ID_MAX, f"{w}.reagents[{j}].id")
            num_in(x[1], 0, 10_000, f"{w}.reagents[{j}].qty")
        mk = r.get("makes")
        if mk is not None:
            if not isinstance(mk, list) or len(mk) != 2:
                _fail(w + ".makes", "expected [item id, quantity]")
            int_in(mk[0], 1, ID_MAX, w + ".makes.id", null=True)
            num_in(mk[1], 0, 10_000, w + ".makes.qty", null=True)
    items = payload.get("items") or {}
    if not isinstance(items, dict):
        _fail("recipes.items", "expected an object")
    for k, v in items.items():
        w = f"recipes.items[{k}]"[:50]
        item_id_key(k, w)
        if not isinstance(v, dict):
            _fail(w, "expected an object")
        text(v.get("name"), w + ".name", null=True)
        int_in(v.get("buy"), 0, PRICE_MAX, w + ".buy", null=True)
        int_in(v.get("sell"), 0, PRICE_MAX, w + ".sell", null=True)
        int_in(v.get("q"), 0, 10, w + ".q", null=True)
        for c in ("ilvl", "req", "cls", "sub", "inv"):
            int_in(v.get(c), 0, 10_000, f"{w}.{c}", null=True)
        int_in(v.get("acls"), -2 ** 31, 2 ** 32, w + ".acls", null=True)     # class mask (signed in the client)
        int_in(v.get("armor"), 0, 10 ** 6, w + ".armor", null=True)
        int_in(v.get("spd"), 0, 10 ** 6, w + ".spd", null=True)
        rnd = v.get("rnd")
        if rnd is not None and not (type(rnd) in (int, bool) and abs(int(rnd)) <= ID_MAX):
            _fail(w + ".rnd", f"bad value {rnd!r}"[:200])
        for c in ("st", "fx"):
            st = v.get(c)
            if st is None:
                continue
            if not isinstance(st, dict) or len(st) > 64:
                _fail(f"{w}.{c}", "expected an object")
            for a, b in st.items():
                text(a, f"{w}.{c} key", max_len=64, pattern=_WORD_RE)
                num_in(b, -10 ** 6, 10 ** 6, f"{w}.{c}.{a}")
        dmg = v.get("dmg")
        if dmg is not None:
            if not isinstance(dmg, list) or len(dmg) != 2:
                _fail(w + ".dmg", "expected [min, max]")
            for x in dmg:
                num_in(x, 0, 10 ** 6, w + ".dmg", null=True)


def manifest_houses(m: dict) -> set[int] | None:
    """House ids the manifest declares, or None when it has no house list (then nothing can be checked
    against it). An entry for a house that isn't declared is refused by the importer."""
    houses = m.get("houses")
    if not isinstance(houses, list) or not houses:
        return None
    return {h["id"] for h in houses if isinstance(h, dict) and is_int(h.get("id"))}


# ── additive sections (format 1.1+): read leniently, never trusted unchecked ─
def _ts(v):
    return v if is_int(v) and 0 <= v <= TS_MAX else None


def _count(v, hi=COUNT_MAX):
    return v if is_int(v) and 0 <= v <= hi else None


def _word(v, pattern=_CLASS_RE):
    return v if isinstance(v, str) and pattern.match(v) else None


def read_health(m: dict) -> tuple[dict | None, str | None]:
    """The data repo's fetch health -> (clean copy, None), (None, None) when the manifest has none
    (format 1.0), or (None, reason) when it is there but unreadable. Unknown values stay None."""
    h = m.get("health")
    if h is None:
        return None, None
    if not isinstance(h, dict) or not isinstance(h.get("scopes"), list) or len(h["scopes"]) > 10_000:
        return None, "health section unreadable"
    scopes = []
    for e in h["scopes"]:
        if not isinstance(e, dict) or not is_int(e.get("house_id")) or not 0 < e["house_id"] <= ID_MAX \
                or e.get("scope") not in SCOPES:
            return None, "health section unreadable"
        scopes.append({"house_id": e["house_id"], "scope": e["scope"],
                       "status": _word(e.get("status")) or "unknown",
                       "last_ok": _ts(e.get("last_ok")), "last_new": _ts(e.get("last_new")),
                       "last_modified": _ts(e.get("last_modified")),
                       "consecutive_failures": _count(e.get("consecutive_failures")),
                       "last_error": _word(e.get("last_error")), "last_error_at": _ts(e.get("last_error_at"))})
    return {"status": _word(h.get("status")) or "unknown", "checked_at": _ts(h.get("checked_at")),
            "index": _word(h.get("index")), "history": _word(h.get("history")),
            "ok": _count(h.get("ok")), "failed": _count(h.get("failed")),
            "last_success_at": _ts(h.get("last_success_at")),
            "consecutive_failed_runs": _count(h.get("consecutive_failed_runs")), "scopes": scopes}, None


def read_pipeline(m: dict) -> dict | None:
    """Which rules computed the repo's history files (None: not published, i.e. unknown)."""
    p = m.get("pipeline")
    if not isinstance(p, dict):
        return None
    sha_ = p.get("lifecycle_sha256")
    return {"fetcher": _count(p.get("fetcher")), "history_format": _count(p.get("history_format")),
            "demand_version": _count(p.get("demand_version")),
            "lifecycle_sha256": sha_ if isinstance(sha_, str) and _SHA_RE.match(sha_) else None}


def read_partial(m: dict) -> list[dict] | None:
    """Days in progress at the data repo (None: not published)."""
    lst = m.get("history_partial")
    if not isinstance(lst, list) or len(lst) > 10_000:
        return None
    out = []
    for e in lst:
        if isinstance(e, dict) and is_int(e.get("house_id")) and _count(e.get("day"), DAY_MAX) is not None:
            out.append({"house_id": e["house_id"], "day": e["day"], "snapshots": _count(e.get("snapshots"))})
    return out


# ── snapshots/<house>/<scope>-<ms>.json.gz (the Blizzard payload) ───────────
def check_snapshot(doc) -> dict:
    """A Blizzard auction payload, checked whole before any of it is stored. The row parser
    (ingest/parsers.parse_blizzard_house) drops a bad row and keeps the rest; for the shared repo that
    is not enough, because a snapshot is imported as a COMPLETE picture of the house: every auction a
    dropped row stood for would look sold or expired to the demand model. So one bad row rejects the
    file. Measured on 360 real snapshots (16,991,336 auctions, Dec 2026): no row fails these checks;
    3 auctions appeared twice, each time as an identical row, which is accepted and counted.

    -> {"rows": n, "duplicates": identical repeats}. `auctions` may be absent (Blizzard's answer for
    an empty house), but then the object must carry the house's own fields: a bare {} or an error
    document is not an empty house."""
    if not isinstance(doc, dict):
        _fail("snapshot", "expected an object")
    rows = doc.get("auctions")
    if rows is None:
        if not ({"_links", "id", "name", "commodities"} & doc.keys()):
            _fail("snapshot", "no auctions and none of the house's own fields")
        return {"rows": 0, "duplicates": 0}
    if not isinstance(rows, list) or len(rows) > 50_000_000:
        _fail("snapshot.auctions", "expected a list")
    seen: dict = {}
    dup = 0
    for i, a in enumerate(rows):
        if type(a) is not dict:
            _fail(f"snapshot.auctions[{i}]", "expected an object")
        aid, item, qty = a.get("id"), a.get("item"), a.get("quantity")
        if type(aid) is not int or not 0 < aid <= AUCTION_ID_MAX:
            _fail(f"snapshot.auctions[{i}].id", f"bad auction id {aid!r}"[:200])
        if type(item) is not dict or type(item.get("id")) is not int or not 0 < item["id"] <= ID_MAX:
            _fail(f"snapshot.auctions[{i}].item", "bad item")
        if type(qty) is not int or not 0 < qty <= COUNT_MAX:
            _fail(f"snapshot.auctions[{i}].quantity", f"expected a whole number 1..{COUNT_MAX}, got {qty!r}"[:200])
        for f in ("unit_price", "buyout", "bid"):
            v = a.get(f)
            if v is not None and (type(v) is not int or not 0 <= v <= PRICE_MAX):
                _fail(f"snapshot.auctions[{i}].{f}", f"expected copper 0..{PRICE_MAX}, got {v!r}"[:200])
        tl = a.get("time_left")
        if tl is not None and (type(tl) is not str or len(tl) > 32):
            _fail(f"snapshot.auctions[{i}].time_left", "bad text")
        prev = seen.get(aid)
        if prev is None:
            seen[aid] = a
        elif prev == a:
            dup += 1
        else:
            _fail(f"snapshot.auctions[{i}].id", f"auction {aid} listed twice with different contents")
    return {"rows": len(rows), "duplicates": dup}
