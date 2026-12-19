"""Import a GoldIntel SavedVariables export (schema v1/v2/v3) into the platform database.

Idempotent: re-importing the same file changes nothing (scan batches are hashed, money events
carry (character, seq, t) refs, sessions carry their addon id). Every row keeps source 'addon'.

Atomic (GI-011, GI-023): the file is parsed completely first, then written in ONE transaction
(BEGIN IMMEDIATE ... COMMIT). Each section and each scan runs in its own savepoint:
  * a scan that can't be stored (e.g. a time ahead of the file's own save time, GI-023) is rolled
    back alone, reported, and named in the ack's skip list: the rest of the file still imports;
  * any other section that raises rolls the WHOLE import back (all or nothing), and only then is the
    status written (last_addon_import + the in-game receipt name the failed section).
Helpers that commit on their own (write_batch, upsert_market, set_setting, ...) write into the
import's transaction while it runs (_NoCommitConn).

Poison records (GB-016): a value that can't be stored (a table where a name belongs, a number that
isn't finite or doesn't fit in 64 bits, a key that can't be a key) is left out by the parser or the
field helpers here. A record that still can't be imported is skipped alone: a section that raises a
data error is run again record by record (each in its own savepoint, _rec), the bad records are
counted (ImportReport.bad_records) and reported in the warnings and the in-game receipt, and the rest
of the file imports and is acknowledged. Only database errors (locked, disk full) roll the whole import
back; a section that fails even record by record does too (as before).

Honest ack (GI-001): the addon deletes records the app acknowledged. The ack names the save it
covers (t = savedAt) and the scans it did NOT store (skip); a failed import writes no ack, so the
addon keeps everything for the next try.

Unchanged sections (sync Y1): the big cumulative sections (itemStats, items) are most of the file and
usually the same as last time. The file is split into its sections without parsing (svparser.
split_sections); a section whose text has the hash recorded by the last import of this account, whose
tables are exactly as that import left them (a fingerprint, _GUARDS) and whose import is an idempotent
merge (re-importing the same text onto the state it produced changes nothing) is neither parsed nor
imported: the result is the same database. Anything uncertain (the split, a fingerprint, a section that
had unreadable records) means the section is parsed and imported as before. See _skip_plan.
"""
from __future__ import annotations

import contextvars
import copy
import hashlib
import json
import logging
import sqlite3
from dataclasses import dataclass, field

from ..db.repository import SQLiteRepository, now_ms
from ..ingest.service import IngestService
from ..ledger import ledger
from ..markets import canonical_market
from ..models import clean_name, unit_from_total
from ..privacy import counterparty_token
from . import statcodes
from .svparser import (SVParseError, as_list, assemble, decode_text, parse_saved_variables, section_hash,
                       split_sections)

log = logging.getLogger("goldintel.companion")
# SavedVariables export schema (GoldIntelDB.schema, addon Core.lua EXPORT_SCHEMA).
#   1: up to addon 0.10.10.  2: mail records carry an occurrence index `k`; owned-auction lines carry
#   the unit price as a 7th field; scans are no longer evicted before an ack (all readable as 1 too).
#   3: itemStats entries' stats may use short codes ("INT" for ITEM_MOD_INTELLECT_SHORT; statcodes.py),
#   long keys still allowed (entries the addon hasn't converted yet); an entry the app acknowledged may
#   be a stub { t, u } without `s` (skipped here: the reading is already stored; see _import_item_stats
#   and DB_ID_SETTING); everything else as 2.
SUPPORTED_SCHEMAS = (1, 2, 3)
SUPPORTED_SCHEMA = max(SUPPORTED_SCHEMAS)
TIME_LEFT = {1: "SHORT", 2: "MEDIUM", 3: "LONG", 4: "VERY_LONG"}
MAX_SKIP = 500                      # scan ids in one ack's skip list (the addon keeps those scans)


@dataclass
class ImportReport:
    characters: int = 0
    items: int = 0
    recipes: int = 0
    vendors: int = 0
    scans_imported: int = 0
    scans_skipped: int = 0
    scan_rows: int = 0
    scan_rows_rejected: int = 0
    transactions: dict = field(default_factory=lambda: {"inserted": 0, "duplicate": 0, "linked": 0})
    sessions: int = 0
    mail: int = 0
    positions: int = 0
    drop_rates: int = 0
    deposits: int = 0                                         # learned AH deposits (addon 0.10.8+)
    auctionator: int = 0                                      # Auctionator scan prices the addon kept (0.27)
    durations: int = 0                                        # auction duration codes seen in game (GI-015)
    item_stats: int = 0                                       # in-game item stats per variant (GoldIntelDB.itemStats)
    disenchants: int = 0                                      # disenchant records (Disenchant Tracker, addon 0.14+)
    batch_ids: list[int] = field(default_factory=list)       # new scan batches (for scoped rollups)
    warnings: list[str] = field(default_factory=list)
    sections: dict = field(default_factory=dict)              # section -> "ok" | "failed: ..." (GI-011)
    skipped_scans: list[str] = field(default_factory=list)    # scan ids not stored: the addon keeps them
    missing_time: dict = field(default_factory=dict)          # kind -> records without a timestamp (skipped)
    older_ignored: dict = field(default_factory=dict)         # kind -> records older than what's stored
    ack: dict | None = None                                   # what the addon may now delete (None: nothing new)
    schema: int | None = None
    cart_full: int = 0                                        # in-game cart additions refused: the app's cart was full
    stat_stubs: int = 0                                       # itemStats stubs (readings the app already has; skipped)
    stat_stubs_unknown: int = 0                               # ...of which this database has no reading: resend asked
    cart_removed: int = 0                                     # the app's cart lines removed in game (Clear cart / Remove)
    bad_records: dict = field(default_factory=dict)           # kind -> records skipped: unreadable fields (GB-016)
    dropped_values: dict = field(default_factory=dict)        # values the parser left out (non-finite, > 64 bits, bad keys)
    unchanged: list[str] = field(default_factory=list)        # sections not parsed nor imported: same as last time (Y1)


def _ms(sec) -> int:
    return int(float(sec) * 1000)


def _int(v, default=None):
    """An integer that SQLite can store (64 bits), else default."""
    try:
        n = int(v)
    except (TypeError, ValueError, OverflowError):
        return default
    return n if -(2 ** 63) <= n < 2 ** 63 else default


def _s(v, n: int = 200) -> str | None:
    """A text field: a string (cut to n), a number as text, anything else (a table, true) left out."""
    if isinstance(v, str):
        return v[:n]
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return str(v)[:n]
    return None


def _name(v, n: int = 200) -> str | None:
    """A display name (vendor, NPC, node, recipe, mailed item) as plain text, WoW markup removed (GI-112)."""
    return clean_name(_s(v, n))


def _region(v) -> str | None:
    """A character's region as the addon wrote it ("us", "EU"...), or None when it isn't one."""
    from ..markets import REGIONS
    r = v.lower() if isinstance(v, str) else None
    return r if r in REGIONS else None


def _lst(v) -> list:
    """A Lua array, or nothing: a scalar where a list belongs is skipped, not an error (GB-016)."""
    try:
        return as_list(v)
    except TypeError:
        return []


_TX: contextvars.ContextVar = contextvars.ContextVar("goldintel_import_tx", default=None)


class _Rec:
    """One record of a section, in its own savepoint while the section runs record by record (after it
    failed as a whole): a record that raises a data error is rolled back alone, counted and reported."""
    __slots__ = ("kind", "sp")

    def __init__(self, kind: str) -> None:
        self.kind, self.sp = kind, None

    def __enter__(self):
        tx = _TX.get()
        if tx is not None and tx.isolate:
            tx.n += 1
            self.sp = f"gi_r{tx.n}"
            tx.real.execute(f"SAVEPOINT {self.sp}")
        return self

    def __exit__(self, et, e, tb) -> bool:
        if self.sp is None:
            return False
        tx = _TX.get()
        if et is None:
            tx.real.execute(f"RELEASE {self.sp}")
            return False
        tx.real.execute(f"ROLLBACK TO {self.sp}")
        tx.real.execute(f"RELEASE {self.sp}")
        if not issubclass(et, Exception) or issubclass(et, sqlite3.OperationalError):
            return False                          # locked / disk full / interrupted: the whole import stops
        object.__setattr__(tx.proxy, "rolled_back", False)
        tx.bad(self.kind, e)
        return True


_rec = _Rec


def _t_ms(v) -> int | None:
    """A record's time (addon seconds) in ms, or None when it has none (never epoch 0: GI-066)."""
    t = _int(v)
    return t * 1000 if t and t > 0 else None


STATE_SKEW_MS = 5 * 60_000          # a state record may be this much newer than its file's savedAt
STORED_FUTURE_MS = 86_400_000       # a stored state time this far past now is a bad stamp: ignored (GB-074)


def _state_cap(ctx) -> int:
    """The newest time a state record (inventory, own auctions, gear) of this file can honestly have:
    the file's savedAt (+ skew), else now + 1 day (GB-074: one future-dated record froze that state
    for good, every later correct save being "older")."""
    saved = _t_ms(getattr(ctx, "saved", None)) if ctx is not None else None
    return saved + STATE_SKEW_MS if saved else now_ms() + STORED_FUTURE_MS


def _stored_t(v) -> int:
    """A stored state time, or 0 when it lies in the future (left by an old bad stamp)."""
    v = v or 0
    return 0 if v > now_ms() + STORED_FUTURE_MS else v


def parse_scan_row(row: str):
    """'itemID,count,buyoutTotal,minBid,quality,level,itemString[,n]' -> dict (raises ValueError).
    n (addon 0.10.8+, scans marked merged=1): how many identical listings this row stands for;
    absent = 1 (older scans wrote one row per listing). itemStrings use ':' so never hold a comma."""
    parts = row.split(",", 6)
    if len(parts) < 4:
        raise ValueError("too few fields")
    times = 1
    if len(parts) > 6 and "," in parts[6]:
        parts[6], n = parts[6].rsplit(",", 1)
        times = int(n)
        if times <= 0:
            raise ValueError("bad listing count")
    item_id, count, buyout, min_bid = (int(p) for p in parts[:4])
    quality = _int(parts[4]) if len(parts) > 4 and parts[4] else None
    level = _int(parts[5]) if len(parts) > 5 and parts[5] else None
    item_string = parts[6] if len(parts) > 6 else ""
    from ..ingest.variants import from_item_string
    variant = from_item_string(item_string)
    return {"item_id": item_id, "count": count, "buyout": buyout, "min_bid": min_bid,
            "quality": quality, "level": level, "variant": variant, "times": times}


# ── one transaction per import ───────────────────────────────────────────────
class _NoCommitConn:
    """Stands in for repo.conn while an import runs: helpers that commit (write_batch's `with conn`,
    upsert_market, set_setting, ...) write into the import's transaction instead of committing it.
    A helper's own rollback() marks its section failed (the section is rolled back to its savepoint)."""

    def __init__(self, real: sqlite3.Connection) -> None:
        object.__setattr__(self, "_real", real)
        object.__setattr__(self, "rolled_back", False)

    def commit(self) -> None:
        pass

    def rollback(self) -> None:
        object.__setattr__(self, "rolled_back", True)

    def executescript(self, *_a, **_k):
        raise RuntimeError("executescript would commit the import's transaction")

    def __enter__(self):
        return self

    def __exit__(self, *_exc) -> bool:
        return False

    def __getattr__(self, name):
        return getattr(self._real, name)

    def __setattr__(self, name, value) -> None:
        setattr(self._real, name, value)


class ImportSectionError(ValueError):
    """A section of the file could not be imported: the whole import was rolled back."""

    def __init__(self, section: str, msg: str) -> None:
        super().__init__(f"{section}: {msg}")
        self.section = section


class _Atomic:
    def __init__(self, repo, rep: ImportReport) -> None:
        self.repo, self.rep = repo, rep
        self.real = repo.conn
        self.proxy = _NoCommitConn(self.real)
        self.n = 0
        self.failed: list[str] = []
        self.isolate = False                      # True while a failed section is run again record by record

    def bad(self, kind: str, e: BaseException) -> None:
        n = self.rep.bad_records.get(kind, 0) + 1
        self.rep.bad_records[kind] = n
        if n <= 3:
            log.warning("import: skipped a %s record: %s: %s", kind, type(e).__name__, str(e)[:200])

    def begin(self) -> None:
        if self.real.in_transaction:
            self.real.commit()
        self.real.execute("BEGIN IMMEDIATE")          # the write lock now, not half-way through the file
        self.repo.conn = self.proxy
        self._tok: contextvars.Token | None = _TX.set(self)

    def section(self, name: str, fn, *args, scan: bool = False) -> bool:
        """Run fn in a savepoint. A scan that raises is rolled back alone (False: skipped and reported);
        any other section that raises aborts the whole import (ImportSectionError names it)."""
        self.n += 1
        sp = f"gi_s{self.n}"
        snap = copy.deepcopy(self.rep.__dict__) if not scan and not self.isolate else None
        self.real.execute(f"SAVEPOINT {sp}")
        object.__setattr__(self.proxy, "rolled_back", False)
        try:
            fn(*args)
            if self.proxy.rolled_back:
                raise RuntimeError("a write inside this section was rolled back")
        except sqlite3.OperationalError:
            raise                                     # locked / disk full / I-O: the whole import is retried
        except Exception as e:  # noqa: BLE001 - one bad scan must not cost the rest
            msg = f"{type(e).__name__}: {e}"[:300]
            if not scan and not self.isolate:
                # a data error somewhere in this section: undo it and run it again record by record, so
                # only the bad records are skipped (GB-016); the report is put back as it was before
                self.real.execute(f"ROLLBACK TO {sp}")
                self.real.execute(f"RELEASE {sp}")
                self.rep.__dict__.update(copy.deepcopy(snap or {}))
                log.warning("import of %s failed as a whole (%s): importing it record by record", name, msg)
                self.isolate = True
                try:
                    return self.section(name, fn, *args)
                finally:
                    self.isolate = False
            if not scan:
                self.rep.sections[name] = f"failed: {msg}"
                self.failed.append(name)
                raise ImportSectionError(name, msg) from e
            self.real.execute(f"ROLLBACK TO {sp}")
            self.real.execute(f"RELEASE {sp}")
            log.warning("import of %s failed: %s", name, msg)
            self.rep.warnings.append(f"{name}: not imported ({msg})")
            return False
        self.real.execute(f"RELEASE {sp}")
        if not scan:
            self.rep.sections.setdefault(name, "ok")
        return True

    def _untrack(self) -> None:
        tok = getattr(self, "_tok", None)
        if tok is not None:
            _TX.reset(tok)
            self._tok = None

    def commit(self) -> None:
        self._untrack()
        self.repo.conn = self.real
        self.real.commit()

    def rollback(self) -> None:
        self._untrack()
        self.repo.conn = self.real
        try:
            if self.real.in_transaction:
                self.real.rollback()
        except sqlite3.Error:
            pass


@dataclass
class _Ctx:
    repo: SQLiteRepository
    rep: ImportReport
    ruleset: str
    default_region: str
    saved: int | None                 # savedAt (s): the file's own clock
    account: str
    char_ids: dict = field(default_factory=dict)      # addon key -> character_id
    unchanged: set = field(default_factory=set)       # skippable sections not parsed: same as last import (Y1)
    clean_runs: dict = field(default_factory=dict)    # skippable section -> imported without a record skipped
    char_info: dict = field(default_factory=dict)     # addon key -> {region, faction, realm}
    per_realm: bool = False                            # markets.per_realm: file the data per realm (C-22)

    def missing(self, kind: str, n: int = 1) -> None:
        self.rep.missing_time[kind] = self.rep.missing_time.get(kind, 0) + n

    def older(self, kind: str, n: int = 1) -> None:
        self.rep.older_ignored[kind] = self.rep.older_ignored.get(kind, 0) + n

    def state_t(self, v) -> int:
        """Time of a state record (catalogue row, trainer): its own, else the save's (an upper bound for
        when it was seen), else now (as before). Observations without a time are skipped instead."""
        return _t_ms(v) or (_t_ms(self.saved) if self.saved else None) or now_ms()

    def realm(self, realm) -> str | None:
        """The realm to key markets by: only with per-realm markets switched on."""
        return realm if self.per_realm and isinstance(realm, str) and realm else None

    def file_realm(self) -> str | None:
        """The realm of the file's characters when they all play on one (account-wide records: deposits)."""
        realms = {i.get("realm") for i in self.char_info.values() if i.get("realm")}
        return self.realm(next(iter(realms))) if len(realms) == 1 else None

    def file_region(self) -> str:
        regions = [i["region"] for i in self.char_info.values() if i.get("region")]
        return max(set(regions), key=regions.count) if regions else self.default_region

    def scan_owner(self, sc: dict) -> dict | None:
        """The character that made a scan: scan ids are '<character key>-<time>' / '<key>-s<time>'."""
        sid = str(sc.get("id") or "")
        best = None
        for key, info in self.char_info.items():
            if sid.startswith(key + "-") and (best is None or len(key) > len(best[0])):
                best = (key, info)
        if best:
            return best[1]
        me = sc.get("me")
        if me:
            for info in self.char_info.values():
                if info.get("name") == me:
                    return info
        return None


# ── unchanged sections (Y1) ────────────────────────────────────────────────────────────────────
SKIP_SETTING = "import.unchanged"     # {accountKey: {"v": .., "s": {section: {"h": text hash, "g": fingerprint}}}}
SKIP_FORMAT = 1                       # bump when what a section's import does changes (and on any doubt)


def _fp_rows(repo, table: str) -> str:
    """Every row of `table` (all columns, in key order), hashed: any change anywhere shows."""
    cols = [r[1] for r in repo.conn.execute(f"PRAGMA table_info({table})")]
    expr = "||','||".join(f"quote({c})" for c in cols)
    row = repo.conn.execute(f"SELECT count(*), group_concat(r, char(10)) FROM "
                            f"(SELECT {expr} r FROM {table} ORDER BY rowid)").fetchone()
    return f"{row[0]}:" + hashlib.blake2b((row[1] or "").encode("utf-8", "surrogatepass"), digest_size=16).hexdigest()


def _fp_link_stats(repo) -> str:
    """item_link_stats is written only by the itemStats import, always with INSERT OR REPLACE of a NEWER
    reading: every write adds a row, replaces one (a new rowid or, for the last row, a larger
    observed_at) or a delete drops the count, so these three numbers change with any write. (VACUUM may
    renumber rowids: that only means one full import.)"""
    r = repo.conn.execute("SELECT count(*), max(rowid), total(observed_at) FROM item_link_stats").fetchone()
    return f"{r[0]}:{r[1]}:{r[2]}"


# Sections whose import is an idempotent merge into tables nothing else in the import writes:
#   items     -> item (repo.upsert_item: same updated_at and source => COALESCE gives the same row; other
#                writers outside imports - Blizzard API, data hub - change the fingerprint)
#   itemStats -> item_link_stats (itemstats.import_saved writes only readings newer than the stored one)
# section -> (fingerprint of the tables it writes, check of the parsed value: may its import be skipped
# when unchanged? e.g. an item without its own time would be stamped with each save's time)
def _items_skippable(v) -> bool:
    if not isinstance(v, dict):
        return isinstance(v, list) and not v
    ids = set()
    for k, e in v.items():
        i = _int(k)
        if i is None or i in ids or not isinstance(e, dict) or _t_ms(e.get("t")) is None:
            return False
        ids.add(i)
    return True


_GUARDS = {
    "items": (lambda repo: _fp_rows(repo, "item"), _items_skippable),
    "itemStats": (_fp_link_stats, lambda v: isinstance(v, (dict, list))),
}


def _skip_version(schema) -> str:
    from ..version import app_version
    return f"{SKIP_FORMAT}:{app_version()}:{schema}"


def _parse_entry(raw: str) -> tuple[object, dict]:
    """One depth-1 entry's value, parsed alone (with the counts of values left out)."""
    dropped: dict = {}
    v = parse_saved_variables("GoldIntelDB = {\n" + raw + "\n}\n", dropped)["GoldIntelDB"]
    if not isinstance(v, dict) or len(v) != 1:
        raise SVParseError("section split mismatch")
    return next(iter(v.values())), dropped


@dataclass
class _Plan:
    """What the parse found about the skippable sections."""
    hashes: dict = field(default_factory=dict)          # section -> hash of its text (sections the file has)
    raw: dict = field(default_factory=dict)             # section -> its text (to parse later if needed)
    skipped: set = field(default_factory=set)           # sections not parsed (unchanged, so far)
    clean: dict = field(default_factory=dict)           # section -> parsed with no value left out
    state: dict = field(default_factory=dict)           # the stored state for this account
    version: str = ""


def _parse(repo, data: bytes | str, dropped: dict) -> tuple[dict, _Plan | None]:
    """The file parsed; the skippable sections unchanged since the last import left out (see _Plan)."""
    text = decode_text(data)
    split = split_sections(text) if repo is not None else None
    if split is None:
        return parse_saved_variables(text, dropped), None
    keys = [k for k, _ in split["entries"]]
    cand = [k for k in keys if k in _GUARDS]
    try:
        sv = parse_saved_variables(assemble(split, set(keys) - set(cand)), dropped)
        db = sv.get("GoldIntelDB")
        if not isinstance(db, dict) or set(db) != {k for k in keys if k not in cand}:
            raise SVParseError("section split mismatch")
    except SVParseError:
        dropped.clear()                               # parse it all: the errors name the real lines
        return parse_saved_variables(text, dropped), None
    plan = _Plan(version=_skip_version(_int(db.get("schema"))))
    raw = dict(split["entries"])
    acct = db.get("accountKey")
    st = (repo.get_setting(SKIP_SETTING) or {}).get(acct) if isinstance(acct, str) and acct else None
    plan.state = st if isinstance(st, dict) and st.get("v") == plan.version and isinstance(st.get("s"), dict) else {}
    for k in cand:
        plan.hashes[k], plan.raw[k] = section_hash(raw[k]), raw[k]
        prev = (plan.state.get("s") or {}).get(k)
        if isinstance(prev, dict) and prev.get("h") == plan.hashes[k] and prev.get("g") == _GUARDS[k][0](repo):
            plan.skipped.add(k)
            continue
        try:
            _parse_into(db, plan, k, dropped)
        except SVParseError:
            dropped.clear()                           # the whole file, so the error names the real line
            return parse_saved_variables(text, dropped), None
    return sv, plan


def _parse_into(db: dict, plan: _Plan, k: str, dropped: dict) -> None:
    v, d = _parse_entry(plan.raw[k])
    db[k] = v
    for kk, n in d.items():
        dropped[kk] = dropped.get(kk, 0) + n
    plan.clean[k] = not any(d.values()) and bool(_GUARDS[k][1](v))
    plan.skipped.discard(k)


def _recheck_skips(repo, db: dict, plan: _Plan | None, dropped: dict) -> None:
    """Under the import's write lock: a table changed since the parse looked -> parse that section now."""
    if plan is None:
        return
    for k in sorted(plan.skipped):
        prev = (plan.state.get("s") or {}).get(k) or {}
        if prev.get("g") != _GUARDS[k][0](repo):
            _parse_into(db, plan, k, dropped)


def _record_skips(ctx, plan: _Plan | None, clean_runs: dict) -> None:
    """The state the next import compares with: per skippable section its text hash and the fingerprint
    of its tables as this import leaves them; a section that wasn't imported cleanly is left out."""
    repo = ctx.repo
    all_st = dict(repo.get_setting(SKIP_SETTING) or {})
    if not ctx.account:
        return
    if plan is None:
        if all_st.pop(ctx.account, None) is not None:
            repo.set_setting(SKIP_SETTING, all_st)
        return
    secs = {}
    for k, h in plan.hashes.items():
        if k in plan.skipped or (plan.clean.get(k) and clean_runs.get(k, True)):
            secs[k] = {"h": h, "g": _GUARDS[k][0](repo)}
    all_st[ctx.account] = {"v": plan.version, "s": secs}
    repo.set_setting(SKIP_SETTING, dict(list(all_st.items())[-20:]))


def import_export(repo: SQLiteRepository, data: bytes, *, default_ruleset: str | None = None,
                  default_region: str = "us", skip_unchanged: bool = True) -> ImportReport:
    rep = ImportReport()
    dropped: dict = {}
    # everything parsed before anything is written (but the sections unchanged since the last import)
    sv, plan = _parse(repo if skip_unchanged else None, data, dropped)
    db = sv.get("GoldIntelDB")
    if not isinstance(db, dict):
        raise ValueError("file does not contain GoldIntelDB")
    schema = _int(db.get("schema"))
    if schema not in SUPPORTED_SCHEMAS:
        if schema is not None and schema > SUPPORTED_SCHEMA:
            raise ValueError(f"this save was written by a newer Gold Intel addon (export schema {schema}); "
                             f"update the app (it reads schema {', '.join(map(str, SUPPORTED_SCHEMAS))})")
        raise ValueError(f"unsupported export schema {schema!r} (supported: {SUPPORTED_SCHEMAS})")
    rep.schema = schema
    rep.dropped_values = {k: v for k, v in dropped.items() if v}
    t_import = now_ms()
    saved = _int(db.get("savedAt"))
    saved = saved if saved and saved > 0 else None
    key = db.get("accountKey")
    account = key if isinstance(key, str) and 0 < len(key) <= 40 else ""
    tx = _Atomic(repo, rep)
    try:
        ruleset = default_ruleset or repo.get_setting("ruleset", "pvp")
        ctx = _Ctx(repo, rep, ruleset, default_region, saved, account)
        from ..markets import per_realm
        ctx.per_realm = per_realm(repo)
        tx.begin()
        _recheck_skips(repo, db, plan, dropped)
        rep.dropped_values = {k: v for k, v in dropped.items() if v}
        ctx.unchanged = set(plan.skipped) if plan else set()
        rep.unchanged = sorted(ctx.unchanged)
        _import_all(tx, ctx, db)
        _record_skips(ctx, plan, ctx.clean_runs)
        _write_ack(ctx, db, tx)
        pending = set(repo.get_setting("rollup_pending") or []) | set(rep.batch_ids)
        repo.set_setting("rollup_pending", sorted(pending))       # cleared once the rollups ran (refresh_after_import)
        repo.set_setting("last_addon_import", {"at": t_import, "ok": not tx.failed, "report": rep.__dict__})
        tx.commit()
    except BaseException as e:
        tx.rollback()                                   # first undo everything, then say what happened
        err = f"{type(e).__name__}: {e}"[:300]
        try:
            repo.set_setting("last_addon_import", {"at": t_import, "ok": False, "error": err, "report": rep.__dict__})
            if account and not isinstance(e, sqlite3.OperationalError):
                rc = repo.get_setting("sv_receipt", {}) or {}
                rc[account] = {"t": t_import // 1000, "saved": saved or 0, "ok": 0, "scans": 0, "skipped": 0,
                               "rows": 0, "mail": 0, "w": 1, "msg": f"import failed, nothing stored: {err}"[:120]}
                repo.set_setting("sv_receipt", rc)
        except Exception:  # noqa: BLE001 - e.g. the database is locked: the error is raised anyway
            try:
                repo.conn.rollback()
            except Exception as exc:  # noqa: BLE001
                log.warning("import: rollback after a failed import failed: %s", exc)
        raise
    try:                                  # your auctions -> mail outcomes -> measured demand weights / share
        # after the commit, as a post-commit job when the app runs one (writer.py): the import
        # returns at once and the calibration takes its own short write turn
        from ..writer import after_commit
        after_commit("calibration", _calibrate, repo, raise_inline=True)
    except Exception as e:  # noqa: BLE001 - calibration must never fail an import (it runs after the commit)
        rep.warnings.append(f"demand calibration skipped: {e}")
        try:
            repo.conn.rollback()
        except Exception as exc:  # noqa: BLE001
            log.warning("import: rollback after calibration failed: %s", exc)
    try:                                  # bags, recipes, mail and trackers feed the pages too
        from ..services import bump_settings_epoch
        bump_settings_epoch()
    except Exception as exc:  # noqa: BLE001
        log.warning("import: couldn't invalidate the page caches: %s", exc)
    return rep


def _counts(rep: ImportReport) -> tuple:
    return (repr(rep.bad_records), repr(rep.missing_time), repr(rep.older_ignored), len(rep.warnings))


def _skippable_section(tx: _Atomic, ctx: _Ctx, name: str, fn, *args) -> None:
    """A section that may be skipped when unchanged (Y1): skipped, or run noting whether it was clean."""
    if name in ctx.unchanged:
        ctx.rep.sections[name] = "unchanged"
        return
    before = _counts(ctx.rep)
    tx.section(name, fn, *args)
    ctx.clean_runs[name] = _counts(ctx.rep) == before


def _import_all(tx: _Atomic, ctx: _Ctx, db: dict) -> None:
    repo, rep = ctx.repo, ctx.rep
    _skippable_section(tx, ctx, "items", _import_items, ctx, db)
    # ── characters (each in its own savepoint) ────────────────────────────
    chars = db.get("characters") or {}
    for key, c in (chars.items() if isinstance(chars, dict) else []):
        if isinstance(c, dict) and isinstance(c.get("info"), dict):
            info = c["info"]
            ctx.char_info[str(key)] = {"region": _region(info.get("region")),
                                       "faction": (_s(info.get("faction"), 20) or "").lower() or None,
                                       "realm": info.get("realm") if isinstance(info.get("realm"), str) else None,
                                       "name": info.get("name")}
    _note_account_reset(ctx, chars)
    for key, c in (chars.items() if isinstance(chars, dict) else []):
        if not isinstance(c, dict) or not isinstance(c.get("info"), dict):
            continue
        tx.section(f"character {c['info'].get('name') or key}", _import_one_character, ctx, str(key), c)
    if "itemStats" in ctx.unchanged or isinstance(db.get("itemStats"), dict) and db["itemStats"]:
        _skippable_section(tx, ctx, "itemStats", _import_item_stats, ctx, db)
    if isinstance(db.get("durations"), (dict, list)) and db["durations"]:    # before deposits: they store the hours
        tx.section("durations", _import_durations, ctx, db)
    if db.get("deposits"):
        tx.section("deposits", _import_deposits, ctx, db)
    if isinstance(db.get("atr"), dict) and db["atr"]:
        tx.section("auctionator", _import_auctionator, ctx, db)
    tx.section("vendors", _import_vendors, ctx, db)
    tx.section("positions", _import_positions, ctx, db)
    tx.section("cart", _import_cart, ctx, db)
    if db.get("tabReq"):
        tx.section("in-game requests", _import_tab_requests, ctx, db)
    tx.section("npcLevels", _import_npc_levels, ctx, db)
    tx.section("trainers", _import_trainers, ctx, db)
    tx.section("drops", _import_drops, ctx, db)
    # ── AH scans: one savepoint each; a scan that can't be stored is skipped, named, and kept in game ──
    ing = IngestService(repo, clock=(lambda: _ms(ctx.saved)) if ctx.saved else now_ms)   # the file's clock (GI-023)
    for sc in _lst(db.get("scans")):
        if not isinstance(sc, dict):
            continue
        before = rep.scans_skipped
        ok = tx.section(f"scan {sc.get('id')}", _import_scan, repo, ing, sc, ctx.ruleset, ctx.default_region,
                        ctx.char_ids, rep, ctx, scan=True)
        if not ok:
            rep.scans_skipped = before + 1
            _skip(ctx, sc)
    tx.section("sessions", _import_sessions, ctx, db)
    tx.section("diagnostics", _import_diagnostics, ctx, db)
    if db.get("errors"):
        rep.warnings.append(f"addon recorded {len(_lst(db['errors']))} runtime error(s); see /gi in game")
    tx.section("auction sales", ledger.mark_auction_sales, repo)      # before transfers (GI-094)
    tx.section("transfers", ledger.mark_transfers, repo)
    for kind, n in rep.missing_time.items():
        rep.warnings.append(f"{n} {kind} record(s) without a time were not imported")
    for kind, n in rep.older_ignored.items():
        rep.warnings.append(f"{n} {kind} record(s) older than what is stored were ignored (older file)")
    for kind, n in rep.bad_records.items():
        rep.warnings.append(f"bad records: {n} {kind} record(s) with unreadable fields were skipped")
    if rep.dropped_values:
        rep.warnings.append("bad values: " + ", ".join(f"{n} {k}" for k, n in rep.dropped_values.items())
                            + " could not be read (not a finite number, too large, or an invalid key) and were left out")


ACCOUNT_OF_SETTING = "account.of_character"    # {character GUID: accountKey it was last saved under}
ACCOUNT_RESET_SETTING = "account.reset"         # the last detected reset: {"at", "new", "old", "characters"}


def _note_account_reset(ctx: _Ctx, chars) -> None:
    """GB-145: a character that was saved under another account key now comes with a new one: the addon's
    GoldIntelDB was reset (or replaced), so what only the game kept (mail already recorded, cart
    counters, queued requests) is gone. Said in the warnings and kept for the dashboard."""
    if not ctx.account or not isinstance(chars, dict):
        return
    seen = dict(ctx.repo.get_setting(ACCOUNT_OF_SETTING) or {})
    moved, old_keys = [], set()
    for key in chars:
        g = str(key)
        if not g.startswith("Player-"):
            continue
        prev = seen.get(g)
        if prev and prev != ctx.account:
            moved.append(g)
            old_keys.add(prev)
        seen[g] = ctx.account
    if moved:
        ctx.rep.warnings.append(f"the addon's saved data was reset: {len(moved)} character(s) last saved under account "
                                f"key {', '.join(sorted(old_keys))[:60]} now come with {ctx.account}; mail it had "
                                "recorded, cart counts and queued requests in game may be lost")
        ctx.repo.set_setting(ACCOUNT_RESET_SETTING, {"at": now_ms(), "new": ctx.account, "old": sorted(old_keys),
                                                     "characters": len(moved)})
    if seen != (ctx.repo.get_setting(ACCOUNT_OF_SETTING) or {}):
        ctx.repo.set_setting(ACCOUNT_OF_SETTING, dict(list(seen.items())[-500:]))


def _skip(ctx: _Ctx, sc: dict) -> None:
    sid = sc.get("id")
    if sid is not None and str(sid) not in ctx.rep.skipped_scans:
        ctx.rep.skipped_scans.append(str(sid))
    elif sid is None:
        ctx.rep.skipped_scans.append(f"t:{_int(sc.get('tEnd')) or _int(sc.get('t')) or 0}")


def _write_ack(ctx: _Ctx, db: dict, tx: _Atomic) -> None:
    """Tell the addon (via GoldIntelData.lua) what it may delete: records up to this save, except the
    scans named in skip. Nothing new when a section failed (the addon keeps it all for the next try)."""
    repo, rep = ctx.repo, ctx.rep
    receipt: dict = {"t": now_ms() // 1000, "saved": ctx.saved or 0, "ok": 0 if tx.failed else 1,
               "scans": rep.scans_imported, "skipped": len(rep.skipped_scans), "rows": rep.scan_rows,
               "mail": rep.mail, "w": len(rep.warnings)}
    if tx.failed:
        receipt["msg"] = f"not acknowledged: {', '.join(tx.failed)[:100]} failed"
    elif rep.skipped_scans:
        receipt["msg"] = next((w for w in rep.warnings if w.startswith("scan ")), "")[:120]
    if rep.bad_records and not tx.failed:
        n = sum(rep.bad_records.values())
        note = f"{n} record(s) with unreadable fields skipped ({', '.join(sorted(rep.bad_records))[:60]})"
        receipt["msg"] = ("; ".join(x for x in (receipt.get("msg"), note) if x))[:160]
    if rep.cart_full and not tx.failed:
        # GB-026: the game said "Added ... to your cart"; say there that the app refused it
        receipt["cart"] = rep.cart_full
        note = next((w for w in rep.warnings if w.startswith("cart full")), "")
        receipt["msg"] = ("; ".join(x for x in (receipt.get("msg"), note) if x))[:160]
    if not ctx.account:
        return
    rc = repo.get_setting("sv_receipt", {}) or {}
    rc[ctx.account] = receipt
    repo.set_setting("sv_receipt", rc)
    if tx.failed or not ctx.saved:
        return
    t = ctx.saved
    skip = [s for s in rep.skipped_scans if not s.startswith("t:")][:MAX_SKIP]
    for s in rep.skipped_scans:                       # a scan without an id can only be kept by stopping short of it
        if s.startswith("t:") and _int(s[2:]):
            t = min(t, _int(s[2:]) - 1)
    if len([s for s in rep.skipped_scans if not s.startswith("t:")]) > MAX_SKIP:
        t = min(t, min((_int(sc.get("tEnd")) or _int(sc.get("t")) or t) for sc in _lst(db.get("scans"))
                       if isinstance(sc, dict) and str(sc.get("id")) in rep.skipped_scans[MAX_SKIP:]) - 1)
    acks = repo.get_setting("sv_ack", {}) or {}
    prev = acks.get(ctx.account)
    prev_t = prev.get("t") if isinstance(prev, dict) else _int(prev)
    if prev_t and prev_t > t:
        rep.ack = None                                   # an older file than the last one acknowledged: keep that ack
        return
    acks[ctx.account] = {"t": t, "skip": skip}
    if rep.stat_stubs_unknown:
        acks[ctx.account]["rs"] = 1                      # item stats stubs this database can't back: resend
    rep.ack = acks[ctx.account]
    repo.set_setting("sv_ack", acks)
    db_id(repo, create=True)


def ack_for_addon(repo) -> dict:
    """sv_ack as GoldIntelData.ack: {accountKey: {t=, skip={...}, db=, rs=}} (older databases stored a
    number). db = this database's id (the addon cuts item stats entries down to stubs only under an ack
    that names its database, and drops them when the id changes); rs = 1: resend the stubbed item stats.
    Older addons ignore both."""
    out = {}
    did = db_id(repo)
    for k, v in (repo.get_setting("sv_ack", {}) or {}).items():
        if isinstance(v, dict) and _int(v.get("t")):
            out[str(k)] = {"t": int(v["t"]), "skip": [str(x) for x in (v.get("skip") or [])][:MAX_SKIP]}
            if v.get("rs"):
                out[str(k)]["rs"] = 1
        elif _int(v):
            out[str(k)] = {"t": int(v), "skip": []}
        if did and str(k) in out:
            out[str(k)]["db"] = did
    return out


def receipts_for_addon(repo) -> dict:
    out = {}
    for k, v in (repo.get_setting("sv_receipt", {}) or {}).items():
        if isinstance(v, dict):
            out[str(k)] = {kk: (vv if isinstance(vv, (int, str)) else int(vv or 0)) for kk, vv in v.items()
                           if kk in ("t", "saved", "ok", "scans", "skipped", "rows", "mail", "w", "msg", "cart")}
    return out


def _calibrate(repo) -> None:
    from ..market.calibration import refresh as calibrate
    calibrate(repo, now_ms())


def refresh_after_import(repo: SQLiteRepository, rep: ImportReport | None = None, svc=None) -> int:
    """Daily aggregates for what an import stored, plus any batch whose rollup never ran (an earlier
    failure, or a scan stored before this fix): price_daily heals itself (GI-011)."""
    from ..services import Services
    svc = svc or Services(repo)
    ids = set(rep.batch_ids if rep else []) | set(repo.get_setting("rollup_pending") or [])
    ids |= set(orphan_batches(repo))
    if not ids:
        return 0
    n = svc.refresh_rollups(batch_ids=sorted(ids))
    left = set(repo.get_setting("rollup_pending") or []) - ids
    repo.set_setting("rollup_pending", sorted(left))
    return n


def orphan_batches(repo, days: int = 21, limit: int = 200) -> list[int]:
    """Addon scan batches (within the raw-data retention) that have no daily aggregate for their day:
    stored by an import whose rollup step never ran."""
    since = now_ms() - days * 86_400_000
    out = []
    for b in repo.query("SELECT batch_id, market_id, observed_at FROM ingest_batch WHERE source='addon' "
                        "AND rows_accepted>0 AND observed_at>=? AND market_id NOT IN "
                        "(SELECT market_id FROM market WHERE provisional=1) ORDER BY batch_id DESC LIMIT 2000",
                        (since,)):
        o = repo.one("SELECT item_key FROM auction_observation WHERE batch_id=? AND unit_buyout IS NOT NULL LIMIT 1",
                     (b["batch_id"],))
        if o and not repo.one("SELECT 1 FROM price_daily WHERE market_id=? AND item_key=? AND day=?",
                              (b["market_id"], o["item_key"], b["observed_at"] // 86_400_000)):
            out.append(b["batch_id"])
            if len(out) >= limit:
                break
    return out


# ── sections ────────────────────────────────────────────────────────────────
def _import_items(ctx: _Ctx, db: dict) -> None:
    """Item catalogue (live client data => confirmed)."""
    repo = ctx.repo
    for iid, e in (db.get("items") or {}).items() if isinstance(db.get("items"), dict) else []:
        if not isinstance(e, dict) or _int(iid) is None:
            continue
        with _rec("item"):
            t = ctx.state_t(e.get("t"))
            repo.upsert_item(int(iid), name=_s(e.get("name")), quality=_int(e.get("q")), item_level=_int(e.get("ilvl")),
                             required_level=_int(e.get("req")), vendor_sell=_int(e.get("sell")),
                             stackable=_int(e.get("stack")), source="addon", verification="confirmed",
                             class_id=_int(e.get("cls")), subclass_id=_int(e.get("sub")), updated_at=t)
            ctx.rep.items += 1


DISPLAY_SETTING = "character.display"     # {character_id: "Name Surname"}: how a character is shown (GB-031)
FACTS_SETTING = "character.facts_t"       # {guid (or name|region|realm): save time the facts came from} (GB-076)


def _claim_surnamed_row(repo, display: str, name: str, region: str, guid: str | None) -> None:
    """A row an older version stored as "Name Surname": give it the GUID (so it is matched by that) or,
    without a GUID, its plain name, unless another row already has that name."""
    if guid and repo.one("SELECT 1 FROM character WHERE guid=?", (guid,)):
        return
    row = repo.one("SELECT character_id, guid FROM character WHERE name=? AND region=? AND (guid IS NULL OR guid=?)",
                   (display, region, guid or ""))
    if row is None:
        return
    if guid and not row["guid"]:
        repo.conn.execute("UPDATE character SET guid=? WHERE character_id=?", (guid, row["character_id"]))
    elif not guid:
        repo.conn.execute("UPDATE OR IGNORE character SET name=? WHERE character_id=?", (name, row["character_id"]))


def display_names(repo) -> dict[int, str]:
    """{character_id: "Name Surname"} for characters that have a surname shown in game."""
    return {int(k): v for k, v in (repo.get_setting(DISPLAY_SETTING) or {}).items() if str(k).isdigit()}


def _import_one_character(ctx: _Ctx, key: str, c: dict) -> None:
    repo, rep = ctx.repo, ctx.rep
    info = c["info"]
    region = _region(info.get("region")) or ctx.default_region
    faction = (_s(info.get("faction"), 20) or "").lower() or None
    realm = info.get("realm") if isinstance(info.get("realm"), str) else None
    home = canonical_market(region, ctx.ruleset, faction, ctx.realm(realm)) if faction in ("alliance", "horde") else None
    if home and repo.get_market(home.market_id) is None:
        repo.upsert_market(home)
    # GB-031: the character's name is its plain in-game name (what UnitName and a mail recipient box
    # take); "Name Surname" is only how it is shown (character.display). A row stored under the
    # surnamed name by an older version is claimed by its GUID (or renamed once by name).
    name = _s(info.get("name"), 80) or str(key)
    suffix = _s(info.get("nameSuffix"), 80)
    display = f"{name} {suffix}" if suffix else name
    guid = info.get("guid") if isinstance(info.get("guid"), str) else (key if key.startswith("Player-") else None)
    if suffix:
        _claim_surnamed_row(repo, display, name, region, guid)
    # GB-076: level, class, race, faction and home market only from a save at least as new as the one
    # they were last taken from (info.t, else the save's own time): a restored or copied older WTF, or a
    # re-imported .bak, no longer overwrites them
    facts_t = _int(info.get("t")) or ctx.saved or 0
    fkey = guid or f"{name}|{region}|{realm or ''}"
    seen_t = repo.get_setting(FACTS_SETTING) or {}
    newer = not facts_t or facts_t >= int(seen_t.get(fkey) or 0)
    if not newer:
        ctx.older("character facts")
    cid = repo.upsert_character(name, region, faction=faction if newer else None,
                                cls=_s(info.get("class"), 40) if newer else None,
                                race=_s(info.get("race"), 40) if newer else None,
                                level=_int(info.get("level")) if newer else None,
                                home_market_id=home.market_id if home and newer else None,
                                guid=guid, realm=realm)
    if newer and facts_t and int(seen_t.get(fkey) or 0) != facts_t:
        seen_t[fkey] = facts_t
        repo.set_setting(FACTS_SETTING, seen_t)
    ctx.char_ids[key] = cid
    disp = repo.get_setting(DISPLAY_SETTING) or {}
    if disp.get(str(cid)) != display:
        disp[str(cid)] = display
        repo.set_setting(DISPLAY_SETTING, disp)
    rep.characters += 1
    _import_character(repo, cid, c, rep, region, ctx.ruleset, faction, ctx)
    _import_gear(repo, cid, c, rep, ctx)
    _import_mail(repo, cid, c, region, ctx.ruleset, rep, realm=ctx.realm(realm))


def _import_item_stats(ctx: _Ctx, db: dict) -> None:
    """Item stats the game reported per variant (Gear.lua), for Upgrades for you; older saves have none."""
    from ..gear import itemstats
    saved = db["itemStats"]
    if ctx.rep.schema is not None and ctx.rep.schema >= 3 and isinstance(saved, dict):
        saved = _without_stubs(ctx, saved, itemstats)
    # format 3: short stat codes -> the game's own keys (item_link_stats keeps those, as before)
    ctx.rep.item_stats = itemstats.import_saved(ctx.repo, statcodes.expand_entries(saved), ms=_ms)
    if ctx.rep.item_stats:
        try:
            itemstats.log_check(ctx.repo)
        except Exception:                                   # the check is a report, never an import failure
            log.exception("item stats check failed")


DB_ID_SETTING = "db.id"            # this database's random id, written into every ack (GoldIntelData.ack[..].db)


def db_id(repo, create: bool = False) -> str | None:
    """The id that tells the addon which app database acknowledged its data. It lives in the database, so a
    new database (or another install's) has another one; made at the first import that acknowledges."""
    v = repo.get_setting(DB_ID_SETTING)
    if isinstance(v, str) and v:
        return v
    if not create:
        return None
    import secrets
    v = secrets.token_hex(8)
    repo.set_setting(DB_ID_SETTING, v)
    return v


def _without_stubs(ctx: _Ctx, saved: dict, itemstats) -> dict:
    """Format 3: an entry without `s` is a stub - the addon kept only { t, u } of a reading this app
    acknowledged. It carries no stats, so it is never imported (a stored row is never replaced or
    deleted because of one). A stub whose reading this database does NOT have (a new or restored
    database) is counted: the ack then asks the addon to read and send those items again (rs)."""
    stubs = [(k, e) for k, e in saved.items() if isinstance(e, dict) and "s" not in e]
    if not stubs:
        return saved
    ctx.rep.stat_stubs = len(stubs)
    have = {r["item_string"]: r["observed_at"] for r in ctx.repo.query("SELECT item_string, observed_at FROM item_link_stats")}
    unknown = 0
    for k, e in stubs:
        p = itemstats.parse_key(k)
        t = e.get("t")
        if p is None or isinstance(t, bool) or not isinstance(t, (int, float)) or not t:
            continue
        got = have.get(itemstats.make_key(p["item_id"], p["suffix"] if p["suffix_id"] else None, p["bonus_ids"]))
        if got is None or got < _ms(t):
            unknown += 1
    if unknown:
        ctx.rep.stat_stubs_unknown = unknown
        ctx.rep.warnings.append(f"item stats: {unknown} reading(s) the game kept only a stub of are not in this "
                                "database (new or restored?); the game will read and send them again")
    return {k: e for k, e in saved.items() if not (isinstance(e, dict) and "s" not in e)}


def _import_durations(ctx: _Ctx, db: dict) -> None:
    """What the addon saw the client's duration codes mean (hours), so the app can stop assuming (C-01)."""
    from ..market.durations import import_saved
    ctx.rep.durations = import_saved(ctx.repo, db.get("durations"), now_ms())


def _import_deposits(ctx: _Ctx, db: dict) -> None:
    """AH deposits the addon learned (quotes at the AH, at posting, and what you were charged)."""
    from ..market.deposits import import_saved
    repo = ctx.repo
    region = ctx.file_region()                          # the account's characters' region (GI-029)

    def _dep_market(house):
        if house not in ("alliance", "horde", "neutral"):
            return None
        m = canonical_market(region, ctx.ruleset, house, ctx.file_realm())
        if repo.get_market(m.market_id) is None:
            repo.upsert_market(m)
        return m.market_id
    ctx.rep.deposits = import_saved(repo, db.get("deposits"), _dep_market)


def _atr_table(v) -> dict | None:
    """An Auctionator table keyed by item id: a dict (keys int or str) or a Lua array (keys 1..n) as {id: value},
    or None when it is neither."""
    if isinstance(v, dict):
        return v
    if isinstance(v, list):
        return {i: x for i, x in enumerate(v, start=1)}
    return None


def _import_auctionator(ctx: _Ctx, db: dict) -> None:
    """Your Auctionator scans as the addon kept them (Auctionator.lua: GoldIntelDB.atr[house kind] = {t, n, p =
    {item: copper}, ts = {item: unix s}}), into auctionator_price: per house, per item, the newest observation wins;
    an older one never replaces a newer row. SPEC-2 C1: each item's own time comes from ts; t (the newest of the
    record) is used only for a record with no ts at all (an older addon). In a record with ts, an item absent from
    it is an older addon's leftover: skipped, not counted (it would warn on every import). An item whose ts is
    invalid is skipped and counted. Neither is ever given t. A time later than the file's savedAt (+ skew) is cut to that,
    as for other state records (GB-074). Malformed entries are skipped and counted."""
    repo = ctx.repo
    region = ctx.file_region()
    now = int(__import__("time").time() * 1000)
    cap = _state_cap(ctx)
    n = 0
    for house, r in db["atr"].items():
        if house not in ("alliance", "horde", "neutral") or not isinstance(r, dict):
            ctx.missing("auctionator")
            continue
        prices = _atr_table(r.get("p"))
        has_ts = r.get("ts") is not None
        t = _t_ms(r.get("t"))
        if prices is None or (not has_ts and t is None):
            ctx.missing("auctionator")
            continue
        t = min(t, cap) if t is not None else None
        times: dict[int, int] = {}
        stamped: set[int] = set()                 # items ts names at all, valid or not
        if has_ts:
            for k, v in (_atr_table(r.get("ts")) or {}).items():
                iid, sec = _int(k), (None if isinstance(v, bool) or not isinstance(v, (int, float)) else _t_ms(v))
                if iid is not None:
                    stamped.add(iid)
                if iid is not None and iid > 0 and sec is not None:
                    times[iid] = max(times.get(iid, 0), min(sec, cap))
        m = canonical_market(region, ctx.ruleset, house, ctx.file_realm())
        if repo.get_market(m.market_id) is None:
            repo.upsert_market(m)
        rows = []
        for k, v in prices.items():
            iid = _int(k)
            if iid is None or iid <= 0 or isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 < v < 10**12:
                ctx.missing("auctionator")
                continue
            when = times.get(iid) if has_ts else t
            if when is None:                      # never t: see above
                if iid in stamped:
                    ctx.missing("auctionator")
                continue
            rows.append((m.market_id, iid, int(v), when, now))
        repo.conn.executemany(
            """INSERT INTO auctionator_price (market_id, item_id, price, scanned_at, imported_at) VALUES (?,?,?,?,?)
               ON CONFLICT(market_id, item_id) DO UPDATE SET price=excluded.price, scanned_at=excluded.scanned_at,
                 imported_at=excluded.imported_at WHERE excluded.scanned_at > auctionator_price.scanned_at""", rows)
        n += len(rows)
    ctx.rep.auctionator = n


def _import_vendors(ctx: _Ctx, db: dict) -> None:
    repo = ctx.repo
    for npc, v in (db.get("vendors") or {}).items() if isinstance(db.get("vendors"), dict) else []:
        if not isinstance(v, dict) or _int(npc) is None:
            continue
        ts = _t_ms(v.get("t"))
        if ts is None:
            ctx.missing("vendor")
            continue
        for iid, row in (v.get("items") or {}).items() if isinstance(v.get("items"), dict) else []:
            row = _lst(row)
            if len(row) >= 2 and _int(iid) and _int(row[0]) is not None:
                with _rec("vendor price"):
                    repo.add_vendor_price(int(npc), _name(v.get("name"), 120) or f"npc {npc}", int(iid), _int(row[0]),
                                          max(1, _int(row[1], 1)), bool(_int(row[2], 0)) if len(row) > 2 else False,
                                          ts, "addon", zone=_s(v.get("zone"), 120))
        ctx.rep.vendors += 1


def _import_positions(ctx: _Ctx, db: dict) -> None:
    """World positions (where you looted nodes/mobs) and map names."""
    repo = ctx.repo
    for mid, name in (db.get("maps") or {}).items() if isinstance(db.get("maps"), dict) else []:
        with _rec("map name"):
            if _int(mid) is not None and isinstance(name, str) and name:
                repo.conn.execute("INSERT INTO map_name VALUES (?,?,?) ON CONFLICT(map_id) DO UPDATE SET name=excluded.name",
                                  (int(mid), name[:120], "addon"))
    for p in (db.get("positions") or {}).values() if isinstance(db.get("positions"), dict) else []:
        if not isinstance(p, dict) or p.get("k") not in ("npc", "object"):
            continue
        t = _t_ms(p.get("t"))
        if t is None:
            ctx.missing("position")
            continue
        try:
            x, y = float(p["x"]), float(p["y"])
            if not (0 <= x <= 100 and 0 <= y <= 100):
                continue
            pid, pmap = _int(p["id"]), _int(p["map"])
            if pid is None or pmap is None:
                continue
            with _rec("position"):
                repo.conn.execute("INSERT OR IGNORE INTO world_position VALUES (?,?,?,?,?,?,?,?,?)",
                                  (p["k"], pid, _name(p.get("name"), 120), pmap, x, y, _int(p.get("lv")), "addon", t))
                ctx.rep.positions += 1
        except (KeyError, TypeError, ValueError):
            continue


MAX_CART = 100
CART_DONE_SETTING = "cart.done"      # {cart key: when}: in-game additions the app deleted or refused (GI-068)
CART_DONE_MAX = 300


def trim_cart_done(done: dict) -> dict:
    return dict(sorted(done.items(), key=lambda kv: -int(kv[1] or 0))[:CART_DONE_MAX])


# the groups and sell destinations the app's cart accepts (api/server.py CART_GROUPS / save_cart)
_CART_GROUPS = ("cross", "flip", "swing", "event", "craft", "shuffle", "disenchant", "vendor", "vendor_ah", "item", "upgrade")
_CART_TO = ("neutral", "alliance", "horde", "vendor", "")


def _cart_add_route(a: dict, at: str) -> tuple[str, str, int, str]:
    """(group, sell house, sell price each, why) of an in-game cart addition, validated like the app's own
    cart save: a tab (Deals & flips) sends g/to/s/w; anything missing or invalid falls back to a plain
    "item" line with no sell house, so a malformed entry is still kept, never dropped."""
    g, to, w = a.get("g"), a.get("to"), a.get("w")
    group = g if isinstance(g, str) and g in _CART_GROUPS and g != "vendor_ah" else "item"   # vendor_ah buys at a vendor, not here
    to = to if isinstance(to, str) and to in _CART_TO else ""
    if group == "cross" and (to == at or to not in ("neutral", "alliance", "horde")):
        group, to = "item", ""            # a cross line needs another house to sell at
    if group == "item":
        to = ""                           # a hand-picked line has no sell destination in the app's cart
    s = a.get("s")
    sell = int(s) if isinstance(s, (int, float)) and not isinstance(s, bool) and 0 < s < 10**12 else 0
    why = w.strip()[:60] if isinstance(w, str) and w.strip() else "added in game"
    return group, to, sell, why


def _game_t(a: dict) -> int | None:
    t = a.get("t")
    return int(t) if isinstance(t, (int, float)) and not isinstance(t, bool) and 0 < t < 10**11 else None


def _cart_gone_keys(v) -> set[str]:
    """GoldIntelDB.cartGone: {cart key: when} of the lines removed in game (Clear cart, Remove from cart)."""
    if isinstance(v, dict):
        ks = list(v.keys())
    elif isinstance(v, list):
        ks = v
    else:
        return set()
    return {str(k)[:24] for k in ks[:1000] if isinstance(k, (str, int)) and not isinstance(k, bool) and str(k)}


def _import_cart_removals(ctx: _Ctx, db: dict) -> None:
    """Lines removed from the cart in game: removed from the app's cart too, by key. Only the keys the game
    names go: a line added in the app after the data file the game read has a key the game never saw, so
    it is kept. Each key is tombstoned (cart.done), so a copy still in an older save is never added back,
    and the next data file's cartDone tells the game it can forget the key."""
    keys = _cart_gone_keys(db.get("cartGone"))
    if not keys:
        return
    repo = ctx.repo
    cart = repo.get_setting("cart") or []
    keep = [c for c in cart if c.get("k") not in keys]
    removed = len(cart) - len(keep)
    done = dict(repo.get_setting(CART_DONE_SETTING) or {})
    now = now_ms()
    new_done = {k: now for k in keys if k not in done}
    vals: dict = {}
    if new_done:
        done.update(new_done)
        vals[CART_DONE_SETTING] = trim_cart_done(done)
    if removed:
        from .cartsync import REV_SETTING, current_rev
        vals["cart"] = keep
        vals[REV_SETTING] = current_rev(repo) + 1          # an open dashboard page learns its copy is older
        checks = repo.get_setting("cart.check") or {}
        if isinstance(checks, dict) and any(k in checks for k in keys):
            vals["cart.check"] = {k: v for k, v in checks.items() if k not in keys}
        ctx.rep.cart_removed += removed
    for k, v in vals.items():
        repo.set_setting(k, v)


def _import_cart(ctx: _Ctx, db: dict) -> None:
    repo = ctx.repo
    _import_cart_removals(ctx, db)
    # items added to the cart in game (right-click > Add to cart): into the app's cart once
    adds = db.get("cartAdd")
    if isinstance(adds, (list, dict)) and adds:
        cart = repo.get_setting("cart") or []
        before = repr(cart)
        have = {c.get("k"): c for c in cart}
        # GI-068: keys already dealt with (deleted in the app, or refused because the cart was full)
        # are never added again; the game is told (cartDone) so it stops sending them
        done = dict(repo.get_setting(CART_DONE_SETTING) or {})
        now = now_ms()
        full = 0
        for a in _lst(adds):
            if not isinstance(a, dict):
                continue
            k, iid, q, mx, at = str(a.get("k") or "")[:24], _int(a.get("id")), _int(a.get("q")), _int(a.get("max")), a.get("at")
            if not k or k in done or not iid or not q or q <= 0 or not mx or mx <= 0 \
                    or at not in ("neutral", "alliance", "horde"):
                continue
            q = min(q, 10_000)
            if k in have:
                # GB-025: the game changed the quantity or limit of a line the app already has. The line
                # remembers what the game said last (gq/gmax); only a change on the game's side is taken,
                # so an edit made in the app since isn't undone by the game's older copy. A line imported
                # before this fix has no gq: the game's copy is noted, the app's values are kept.
                c = have[k]
                gt = _game_t(a)
                newer = gt is not None and gt > int(c.get("gt") or 0)
                # e = true: the game changed this line itself (an app line edited in game, TAB-PAR-004/005):
                # taken when its time is newer than the last game change the app took
                edit = a.get("e") is True and newer
                if edit or ("gq" in c and (newer or (c.get("gq"), c.get("gmax")) != (q, mx))):
                    c["q"], c["max"] = q, mx
                c["gq"], c["gmax"] = q, mx
                if gt is not None:
                    c["gt"] = gt
                continue
            if len(cart) >= MAX_CART:
                full += 1
                done[k] = now
                continue
            name = (repo.items([iid]).get(iid) or {}).get("name") or ""
            group, to, sell, why = _cart_add_route(a, at)
            line = {"k": k, "id": iid, "q": q, "max": mx, "from": at, "to": to, "sell": sell,
                    "name": name[:80], "group": group, "why": why, "src": "game", "gq": q, "gmax": mx}
            if _game_t(a) is not None:
                line["gt"] = _game_t(a)
            cart.append(line)
            have[k] = line
        if full:
            # GB-026: said in the import receipt too, which the game shows (GoldIntelData.receipt.msg)
            msg = (f"cart full ({MAX_CART} lines): {full} item(s) added in game were not added; "
                   f"remove lines in the app's Cart and add them again")
            ctx.rep.warnings.append(msg)
            ctx.rep.cart_full = full
            repo.set_setting(CART_DONE_SETTING, trim_cart_done(done))
        if repr(cart) != before:
            from .cartsync import REV_SETTING, current_rev
            repo.set_setting(REV_SETTING, current_rev(repo) + 1)   # an open dashboard page learns its copy is older
        repo.set_setting("cart", cart[:MAX_CART])
    # cart purchases the addon counted (per cart entry key; cumulative)
    cb = db.get("cartBought")
    if isinstance(cb, dict):
        keep = {str(k)[:24]: _int(v) for k, v in cb.items() if _int(v) is not None and _int(v) >= 0}
        if keep:
            cur = repo.get_setting("cart.bought") or {}
            cur.update({k: max(v, int(cur.get(k) or 0)) for k, v in keep.items()})
            live = {c["k"] for c in (repo.get_setting("cart") or [])}
            repo.set_setting("cart.bought", {k: v for k, v in cur.items() if k in live})


def _import_tab_requests(ctx: _Ctx, db: dict) -> None:
    """Requests queued in game by the My auctions & trackers tab (watch, unwatch, tracker removals):
    applied once each by key (companion/ingame/auctions.py; the keys go back in its section)."""
    from .ingame.auctions import apply_requests
    apply_requests(ctx.repo, db["tabReq"], now_ms(), ctx.rep.warnings, account=ctx.account)


def _import_npc_levels(ctx: _Ctx, db: dict) -> None:
    """Mob levels you saw (target / mouseover): cumulative min-max per mob."""
    repo = ctx.repo
    for nid, e in (db.get("npcLevels") or {}).items() if isinstance(db.get("npcLevels"), dict) else []:
        lo, hi = _int((e or {}).get("lo")) if isinstance(e, dict) else None, _int((e or {}).get("hi")) if isinstance(e, dict) else None
        if _int(nid) is None or not lo or not hi or lo <= 0 or hi < lo or hi > 200:
            continue
        t = _t_ms(e.get("t"))
        if t is None:
            ctx.missing("mob level")
            continue
        with _rec("mob level"):
            repo.conn.execute(
                """INSERT INTO npc_level VALUES (?,?,?,?,?,'addon') ON CONFLICT(npc_id) DO UPDATE SET
                   name=COALESCE(excluded.name, npc_level.name), level_min=MIN(npc_level.level_min, excluded.level_min),
                   level_max=MAX(npc_level.level_max, excluded.level_max), observed_at=MAX(npc_level.observed_at, excluded.observed_at)""",
                (int(nid), _name(e.get("n"), 120), lo, hi, t))


def _import_trainers(ctx: _Ctx, db: dict) -> None:
    """Profession trainers: what each teaches, the skill/level it needs and its cost. Newest wins."""
    repo = ctx.repo
    for prof, book in (db.get("trainers") or {}).items() if isinstance(db.get("trainers"), dict) else []:
        if not isinstance(book, dict):
            continue
        for name, e in book.items():
            if not isinstance(e, dict) or not name:
                continue
            with _rec("trainer"):
                t = ctx.state_t(e.get("t"))
                cur = repo.conn.execute(
                    """INSERT INTO trainer_service VALUES (?,?,?,?,?,?) ON CONFLICT(profession, name) DO UPDATE SET
                       req_skill=excluded.req_skill, cost=excluded.cost, req_level=excluded.req_level,
                       observed_at=excluded.observed_at WHERE excluded.observed_at >= trainer_service.observed_at""",
                    (str(prof)[:80], str(name)[:120], _int(e.get("s")), _int(e.get("c")), _int(e.get("l")), t))
                if not cur.rowcount:
                    ctx.older("trainer")


def _import_drops(ctx: _Ctx, db: dict) -> None:
    """Your own drop data: cumulative totals per WoW account. A save replaces only its own account's
    totals, and only when it is newer; the tables the pages read are the sums over accounts (GI-032)."""
    repo = ctx.repo
    drops = db.get("drops")
    if not isinstance(drops, dict) or not drops:
        return
    saved_ms = _t_ms(ctx.saved) or now_ms()
    touched = set()
    for key, e in drops.items():
        with _rec("drop total"):
            kind, _, ref = str(key).partition(":")
            w = _int((e or {}).get("w")) if isinstance(e, dict) else None
            if kind not in ("npc", "object") or not ref.isdigit() or not w or w <= 0:
                continue
            have = repo.one("SELECT saved_at FROM addon_drop_total WHERE account_key=? AND kind=? AND ref_id=?",
                            (ctx.account, kind, int(ref)))
            if have and have["saved_at"] > saved_ms:
                ctx.older("drop total")
                continue
            items = {}
            for iid, it in (e.get("items") or {}).items() if isinstance(e.get("items"), dict) else []:
                d, q = _int((it or {}).get("d")) if isinstance(it, dict) else None, _int((it or {}).get("q")) if isinstance(it, dict) else None
                if _int(iid) is None or not d or d <= 0 or q is None:
                    continue
                items[str(int(iid))] = [d, q]
            cw, c = _int(e.get("cw")), _int(e.get("c"))
            repo.conn.execute("INSERT OR REPLACE INTO addon_drop_total VALUES (?,?,?,?,?,?,?,?)",
                              (ctx.account, kind, int(ref), w, cw if cw and cw > 0 else None,
                               c if c is not None and c >= 0 else None, json.dumps(items, sort_keys=True), saved_ms))
            touched.add((kind, int(ref)))
    for kind, ref in touched:
        rows = repo.query("SELECT looted, coin_kills, copper, items FROM addon_drop_total WHERE kind=? AND ref_id=?",
                          (kind, ref))
        w = sum(r["looted"] for r in rows)
        col = "npc_id" if kind == "npc" else "object_id"
        if kind == "npc":
            cw = sum(r["coin_kills"] or 0 for r in rows if r["copper"] is not None)
            c = sum(r["copper"] or 0 for r in rows if r["coin_kills"])
            if cw > 0:
                repo.conn.execute("INSERT OR REPLACE INTO npc_coin VALUES (?,?,?,'addon:your-loot')", (ref, cw, c))
        tot: dict[int, list[int]] = {}
        for r in rows:
            for iid, (d, q) in json.loads(r["items"]).items():
                t = tot.setdefault(int(iid), [0, 0])
                t[0] += d
                t[1] += q
        repo.conn.execute(f"DELETE FROM loot_table_entry WHERE {col}=? AND source='addon:your-loot'", (ref,))
        for iid, (d, q) in tot.items():
            repo.conn.execute(
                f"""INSERT INTO loot_table_entry ({col}, item_id, drop_rate, sample_size, source, verification, avg_quantity)
                    VALUES (?,?,?,?,?,?,?)""",
                (ref, iid, min(1.0, d / w), w, "addon:your-loot", "observed", round(q / d, 3)))
            ctx.rep.drop_rates += 1


def _import_sessions(ctx: _Ctx, db: dict) -> None:
    """Farming sessions (finished ones; a running session is imported once it ends)."""
    repo = ctx.repo
    for s in _lst(db.get("sessions")):
        with _rec("session"):
            if not isinstance(s, dict) or not s.get("id") or not s.get("endT"):
                continue
            start, end = _t_ms(s.get("startT")), _t_ms(s.get("endT"))
            if start is None or end is None:
                ctx.missing("session")
                continue
            cid = ctx.char_ids.get(str(s.get("char")))
            items = s.get("items") if isinstance(s.get("items"), dict) else {}
            cur = repo.conn.execute(
                """INSERT OR IGNORE INTO farming_session (character_id, started_at, ended_at, start_money, end_money,
                     consumables_cost, zone, external_ref, source, notes) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (cid, start, end, _int(s.get("startMoney")), _int(s.get("endMoney")), 0,
                 _s(s.get("zone"), 120), str(s["id"])[:80], "addon",
                 json.dumps({"lootCopper": _int(s.get("lootCopper"), 0), "otherCopper": _int(s.get("otherCopper"), 0),
                             "resumed": bool(s.get("resumedT"))})))
            if cur.rowcount:
                sid = cur.lastrowid
                repo.conn.executemany("INSERT INTO farming_session_item VALUES (?,?,?)",
                                      [(sid, int(i), int(q)) for i, q in items.items()
                                       if _int(i) and _int(q, 0) > 0])
                ctx.rep.sessions += 1


def _import_diagnostics(ctx: _Ctx, db: dict) -> None:
    repo = ctx.repo
    d = db.get("diagnostics") if isinstance(db.get("diagnostics"), dict) else {}
    t = _t_ms(d.get("t")) or 0
    for check, r in (d.get("results") or {}).items() if isinstance(d.get("results"), dict) else []:
        with _rec("diagnostic"):
            if isinstance(r, dict):
                detail = _s(r.get("missing"), 300) or None
                if r.get("optional"):
                    detail = "optional fallback" + (f" (absent: {detail})" if detail else "")
                repo.set_diagnostic(None, str(check)[:80], bool(r.get("ok")), detail, _s(d.get("clientBuild"), 40), t)


def _as_dict(v) -> dict | None:
    """A Lua table that should be a map. WoW writes an emptied one as `{}`, which the parser returns as
    [] (it can't tell an empty map from an empty list): that is an empty map (GI-010)."""
    if isinstance(v, dict):
        return v
    if isinstance(v, list) and not v:
        return {}
    return None


def _import_character(repo: SQLiteRepository, cid: int, c: dict, rep: ImportReport, region: str = "us",
                      ruleset: str = "pvp", faction: str | None = None, ctx: _Ctx | None = None) -> None:
    def missing(kind):
        if ctx:
            ctx.missing(kind)

    def older(kind):
        if ctx:
            ctx.older(kind)

    money = c.get("money")
    if isinstance(money, dict) and _int(money.get("copper")) is not None:
        t = _t_ms(money.get("t"))
        if t is None:
            missing("gold")
        else:
            repo.conn.execute("INSERT OR IGNORE INTO gold_snapshot VALUES (?,?,?,?)", (cid, t, int(money["copper"]), "addon"))
    for name, p in (_as_dict(c.get("professions")) or {}).items():
        with _rec("profession"):
            if not isinstance(p, dict):
                continue
            pid = repo.profession_id(str(name))
            if pid is None and p.get("parent"):
                pid = repo.profession_id(str(p["parent"]))       # e.g. an expansion sub-line of a profession
            if pid is None:
                rep.warnings.append(f"unknown profession name {name!r} (non-English client?)")
                continue
            sl = _int(p.get("skillLine"))
            if sl is not None and sl != pid:
                repo.add_quality_issue("profession_id_mismatch", f"{name}: client skillLine {sl} vs classic id {pid}")
            # no time: kept as the oldest possible state (0), so any timed record wins over it
            repo.set_profession(cid, pid, _int(p.get("skill"), 0), _int(p.get("max"), 0), _t_ms(p.get("t")) or 0)
    for name, dt in (_as_dict(c.get("profDropped")) or {}).items():
        # GB-035: the addon saw this profession dropped entirely (two complete reads of the skill lines);
        # its recipes go for this character only, unless a newer reading of the profession is stored
        with _rec("profession"):
            pid, t = repo.profession_id(str(name)), _t_ms(dt)
            if pid is None or t is None:
                continue
            cur = repo.one("SELECT observed_at FROM character_profession WHERE character_id=? AND profession_id=?",
                           (cid, pid))
            if cur is not None and (cur["observed_at"] or 0) > t:
                continue                                   # learned again after the drop (a newer reading)
            repo.conn.execute("DELETE FROM character_profession WHERE character_id=? AND profession_id=?", (cid, pid))
            n = repo.conn.execute("DELETE FROM character_recipe WHERE character_id=? AND recipe_id IN "
                                  "(SELECT recipe_id FROM recipe WHERE profession_id=?)", (cid, pid)).rowcount
            if n or cur is not None:
                rep.warnings.append(f"{name} dropped: {n} recipe(s) of it removed from this character")
    prof_skill = {r["name"]: r["skill"] for r in repo.character_professions(cid)}
    known = []
    for rid, r in (_as_dict(c.get("recipes")) or {}).items():
        with _rec("recipe"):
            rid = _int(rid)
            if rid is None or not isinstance(r, dict):
                continue
            known.append(rid)
            pid = repo.profession_id(_s(r.get("prof"), 80) or "")
            if pid is None and r.get("profParent"):
                pid = repo.profession_id(str(r["profParent"]))     # e.g. an expansion sub-line name
            out = _int(r.get("out"))
            if pid is None:
                rep.warnings.append(f"recipe {rid}: profession unknown; stored as known but not priced")
                continue
            reagents = [(_int(a[0]), _int(a[1])) for a in map(_lst, _lst(r.get("reagents")))
                        if len(a) >= 2 and _int(a[0]) and _int(a[1], 0) > 0]
            outputs = [(out, max(1, _int(r.get("qmin"), 1)), max(1, _int(r.get("qmax"), 1)))] if out else []
            if outputs and outputs[0][2] < outputs[0][1]:
                outputs = [(out, outputs[0][1], outputs[0][1])]
            repo.upsert_recipe(recipe_id=rid, name=_name(r.get("name"), 120) or f"recipe {rid}", profession_id=pid,
                               reagents=reagents, outputs=outputs, source="addon:GetRecipeSchematic",
                               verification="confirmed")
            if prof_skill and (r.get("prof") or "") not in prof_skill and _int(r.get("profFix")) != 2:
                # older addon versions took the profession from the open window, which could lag
                repo.add_quality_issue("recipe_profession_suspect",
                                       f"recipe {rid} {r.get('name')!r} labelled {r.get('prof')!r}, which this character "
                                       "doesn't have; update the addon to 0.5.3+ and log in to fix")
            rep.recipes += 1
            diff = _int(r.get("diff"))
            skill = prof_skill.get(r.get("prof") or "")
            rt = _t_ms(r.get("t"))
            if diff is not None and skill is not None and rt is not None:
                repo.conn.execute("INSERT OR REPLACE INTO recipe_difficulty_obs VALUES (?,?,?,?,?)",
                                  (cid, rid, skill, diff, rt))
    repo.set_known_recipes(cid, known, now_ms())
    # crafts (Craft Tracker): a batch keeps its first time; its count grows with Create All
    for cr in _lst(c.get("crafts")):
        with _rec("craft"):
            if not isinstance(cr, dict):
                continue
            rid, t, n = _int(cr.get("r")), _int(cr.get("t")), _int(cr.get("n"))
            if not rid or not t or not n or n <= 0:
                continue
            repo.conn.execute("INSERT INTO craft_log VALUES (?,?,?,?,?) ON CONFLICT(fingerprint) DO UPDATE SET "
                              "crafts=MAX(crafts, excluded.crafts)", (cid, rid, n, _ms(t), f"{cid}|{rid}|{t}"))
            t2 = _int(cr.get("t2"))
            if t2 is not None and t2 >= t and _has_action_time(repo):     # the batch's span: the time model's casts
                repo.conn.execute(
                    "INSERT INTO action_time VALUES (?,?,?,?,?,?) ON CONFLICT(character_id, action, started_at) DO UPDATE "
                    "SET n=MAX(n, excluded.n), ended_at=MAX(ended_at, excluded.ended_at)",
                    (cid, "craft", _ms(t), _ms(t2), n, rid))
    _import_acts(repo, cid, c)
    _import_disenchants(repo, cid, c, rep, missing)
    inv = _as_dict(c.get("inventory")) or {}
    inv_seen = None
    inv_read: dict | None = None
    for loc in ("bags", "bank", "auctions"):
        with _rec("inventory"):
            snap = inv.get(loc)
            items_in = _as_dict(snap.get("items")) if isinstance(snap, dict) else None
            if items_in is None:
                continue
            t = _t_ms(snap.get("t"))
            if t is None:
                missing("inventory")
                continue
            t = min(t, _state_cap(ctx))           # GB-074
            if loc == "auctions":
                # GB-078: "auctions" is both houses' auctions together, stamped when one house was read;
                # the other house's part may be days old. Its time is the older of the houses that hold
                # some (c.owned[n|f].t), so the stale part isn't counted as held now
                for h in (_as_dict(c.get("owned")) or {}).values():
                    ht = _t_ms(h.get("t")) if isinstance(h, dict) else None
                    if ht and _as_dict(h.get("items")):
                        t = min(t, ht)
            if inv_seen is None:
                inv_seen = repo.get_setting("inventory.seen") or {}
            items = {int(i): int(q) for i, q in items_in.items() if _int(i) and _int(q, 0) > 0}
            if loc != "auctions" and not items and (items_in or _int((snap or {}).get("slots"), 0) <= 0):
                # SPEC-1 C1: bags/bank with no items and no readable slots is unknown (the client returned
                # nothing, e.g. at logout), not empty: delete nothing, stamp nothing. An empty location
                # with `slots` > 0 was read and is empty; one whose rows are all malformed is unknown as well.
                # "auctions" keeps its own rule (GI-010).
                continue
            sk = f"{cid}:{loc}"
            newest = repo.one("SELECT MAX(observed_at) t FROM inventory_snapshot WHERE character_id=? AND location=?",
                              (cid, loc))
            newest_t = _stored_t((newest or {}).get("t"))
            seen_t = _stored_t(_int(inv_seen.get(sk), 0))
            if max(newest_t, seen_t) > t:
                older("inventory")              # an older file: not the current state (GI-032)
                if items and newest_t >= seen_t:
                    repo.replace_inventory(cid, loc, items, t)   # kept as history (the newer snapshot stays latest)
                continue                        # (after an emptied location, an older snapshot would bring it back)
            if not items:          # e.g. all your auctions sold: the location is empty now (GI-010)
                repo.conn.execute("DELETE FROM inventory_snapshot WHERE character_id=? AND location=? AND observed_at<=?",
                                  (cid, loc, t))
            # the same record read again (the combined "auctions" keeps the older house's time, GB-078): drop its
            # rows first, or an item that has left one house would stay listed until the other is re-read
            repo.conn.execute("DELETE FROM inventory_snapshot WHERE character_id=? AND location=? AND observed_at=?",
                              (cid, loc, t))
            repo.replace_inventory(cid, loc, items, t)
            inv_seen[sk] = t
            if loc != "auctions":              # SPEC-1 C2: a proven read (items, or slots > 0); seen is not proof
                if inv_read is None:
                    stored = repo.get_setting("inventory.read")
                    inv_read = stored if isinstance(stored, dict) else {}
                inv_read[sk] = max(t, _stored_t(_int(inv_read.get(sk), 0)))
    if inv_seen is not None:
        repo.set_setting("inventory.seen", inv_seen)
    if inv_read is not None:
        repo.set_setting("inventory.read", inv_read)
    owned = _as_dict(c.get("owned")) or {}
    if owned:
        faction = (faction or "").lower()
        seen = repo.get_setting("own_auction.seen") or {}
        for house, snap in owned.items():
            with _rec("own auctions"):
                if house not in ("n", "f") or not isinstance(snap, dict):
                    continue
                t = _t_ms(snap.get("t"))
                if t is None:
                    missing("own auctions")
                    continue
                t = min(t, _state_cap(ctx))       # GB-074
                sk = f"{cid}:{house}"
                last = max(_stored_t(_int(seen.get(sk), 0)), _stored_t((repo.one(
                    "SELECT IFNULL(MAX(seen_at),0) t FROM own_auction WHERE character_id=? AND house=?", (cid, house)) or {}).get("t")))
                if last > t:
                    older("own auctions")       # an older file must not bring back auctions that are gone (GI-032)
                    continue
                mk = None
                try:
                    realm = ctx.realm((c.get("info") or {}).get("realm")) if ctx else None
                    mk = canonical_market(region, ruleset, "neutral" if house == "n" else faction, realm).market_id \
                        if house == "n" or faction in ("alliance", "horde") else None
                except ValueError:
                    mk = None
                repo.conn.execute("DELETE FROM own_auction WHERE character_id=? AND house=?", (cid, house))
                for line in _lst(snap.get("list")):
                    a = parse_owned_line(line)
                    if a is None:
                        continue
                    repo.conn.execute(
                        "INSERT INTO own_auction (character_id, house, market_id, auction_id, item_id, quantity, buyout, "
                        "status, time_left_s, seen_at, unit_price) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        (cid, house, mk, a["auction_id"], a["item_id"], a["quantity"], a["buyout"], a["status"],
                         a["time_left_s"], t, a["unit"]))
                seen[sk] = t
                from ..market.calibration import track_owned
                track_owned(repo, cid, house, t, now_ms())   # kept for demand calibration
        repo.set_setting("own_auction.seen", seen)
    for ev in _lst(c.get("moneyLog")):
        with _rec("money"):
            if not isinstance(ev, dict) or not _int(ev.get("delta")):
                continue
            t = _t_ms(ev.get("t"))
            if t is None:
                missing("money")
                continue
            cat, conf = ledger.addon_category(str(ev.get("ctx") or "unknown"), int(ev["delta"]))
            res = ledger.record(repo, ledger.TxIn(cid, t, int(ev["delta"]), cat, "addon",
                                                  f"{cid}:{ev.get('seq')}:{ev.get('t')}", conf))
            rep.transactions[res] += 1
            if _int(ev.get("bal")) is not None:
                repo.conn.execute("INSERT OR IGNORE INTO gold_snapshot VALUES (?,?,?,?)", (cid, t, int(ev["bal"]), "addon"))


# The addon's action codes (Collectors.lua ns.act; addon 0.22+, an additive per-character key `acts`):
# "seconds,code". Unknown codes are skipped (a newer addon may add some).
ACT_CODES = {"p": "post", "b": "buy", "m": "mail", "o": "ah_open", "on": "ah_open_neutral",
             "of": "ah_open_faction", "x": "ah_close"}
MAX_ACTS = 2000          # per character per import: the addon keeps 500; anything beyond is not an addon's list


def _has_action_time(repo) -> bool:
    """migration 20 ran (always, through SQLiteRepository; a bare test connection may lack it)."""
    got = getattr(repo, "_gi_has_action_time", None)
    if got is None:
        got = bool(repo.conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='action_time'").fetchone())
        try:
            repo._gi_has_action_time = got
        except AttributeError:
            pass
    return got


def parse_acts(v) -> dict[tuple[str, int], int]:
    """The addon's `acts` list -> {(action, seconds): count}. Bad entries are skipped (never guessed)."""
    out: dict[tuple[str, int], int] = {}
    for e in _lst(v)[:MAX_ACTS]:
        if not isinstance(e, str) or e.count(",") < 1:
            continue
        t_s, code = e.split(",", 2)[:2]
        t, act = _int(t_s), ACT_CODES.get(code.strip())
        if t is None or t <= 0 or act is None or _t_ms(t) is None:
            continue
        out[(act, t)] = out.get((act, t), 0) + 1
    return out


def _import_acts(repo: SQLiteRepository, cid: int, c: dict) -> None:
    """The action times (time model, timing.py): one row per (action, second) with its count. A re-import (the
    same list, or the same list with older entries gone) keeps the larger count: idempotent."""
    acts = parse_acts(c.get("acts"))
    if not acts or not _has_action_time(repo):
        return
    with _rec("acts"):
        repo.conn.executemany(
            "INSERT INTO action_time VALUES (?,?,?,?,?,NULL) ON CONFLICT(character_id, action, started_at) DO UPDATE "
            "SET n=MAX(n, excluded.n)", [(cid, a, _ms(t), _ms(t), n) for (a, t), n in sorted(acts.items())])


def _import_disenchants(repo: SQLiteRepository, cid: int, c: dict, rep: ImportReport, missing) -> None:
    """Disenchant Tracker: the character's disenchant records (disenchanting/records.py). Each record in its
    own savepoint (a bad one is counted and named, the rest are stored); a re-import updates in place."""
    dropped = _int(c.get("deDropped"))
    if dropped and dropped > 0:          # the addon's list was full for a long time: it said how many went
        key = f"de.dropped.{cid}"
        if dropped > int(repo.get_setting(key) or 0):
            rep.warnings.append(f"{dropped - int(repo.get_setting(key) or 0)} disenchant record(s) were dropped in game "
                                "before the app could import them (the addon keeps the newest 1000): import more often")
            repo.set_setting(key, dropped)
    des = _lst(c.get("disenchants"))
    if not des:
        return
    from ..disenchanting import records as de_records
    now = now_ms()
    for r in des:
        with _rec("disenchant"):
            d = de_records.parse(r, _t_ms)
            if d is None:
                if isinstance(r, dict) and r.get("k") is not None and _t_ms(r.get("t")) is None:
                    missing("disenchant")
                else:
                    rep.bad_records["disenchant"] = rep.bad_records.get("disenchant", 0) + 1
                continue
            de_records.store(repo, cid, d, now)
            rep.disenchants += 1


def parse_owned_line(line) -> dict | None:
    """One of your auctions as the addon wrote it (the one shared reading of the contract, GI-031):
    'itemID,qty,buyout,status,timeLeftSec,auctionID[,unit]'.
      unit given: buyout = the whole auction's buyout (copper), unit = per unit (schema-2 addons, once the
      game said whether the item is a commodity).
      unit empty: buyout = the game's raw buyoutAmount, per unit for a commodity and for the whole auction
      otherwise (every schema-1 line; schema 2 while the game hadn't said). Stored as recorded; read with
      the app's knowledge of the item by market/owned.py (never divided by the quantity blindly).
    status 1 = sold (money waiting in the mailbox)."""
    p_ = [_int(x) for x in str(line).split(",")]
    if len(p_) < 5 or not p_[0] or not p_[1] or p_[1] <= 0:
        return None
    unit = p_[6] if len(p_) > 6 and p_[6] and p_[6] > 0 else None
    buyout = p_[2] or 0
    return {"item_id": p_[0], "quantity": p_[1], "buyout": buyout, "status": p_[3] or 0, "time_left_s": p_[4],
            "auction_id": p_[5] if len(p_) > 5 and p_[5] else None, "unit": unit}


def parse_item_link(link: str) -> dict:
    """An item link or item string -> id, enchant, random suffix and bonus ids (whatever it carries).
    item:itemID:enchant:gem1:gem2:gem3:gem4:suffixID:uniqueID:linkLevel:spec:modifiersMask:context:numBonus:bonus1..."""
    out = {"item_id": None, "enchant_id": None, "suffix_id": None, "bonus_ids": []}
    i = (link or "").find("item:")
    if i < 0:
        return out
    s = link[i + 5:]
    end = len(s)
    for ch in ("|", "[", " "):
        j = s.find(ch)
        if j >= 0:
            end = min(end, j)
    f = s[:end].split(":")
    out["item_id"] = _int(f[0])
    if len(f) > 1 and _int(f[1]):
        out["enchant_id"] = _int(f[1])
    if len(f) > 6 and _int(f[6]):
        out["suffix_id"] = _int(f[6])
    n = _int(f[12]) if len(f) > 12 else None
    if n and n > 0:
        out["bonus_ids"] = [b for b in (_int(x) for x in f[13:13 + n]) if b]
    return out


def _import_gear(repo: SQLiteRepository, cid: int, c: dict, rep: ImportReport, ctx=None) -> None:
    """Equipped items per slot and talent points per tree (addon Gear.lua), for Upgrades for you.
    Each is replaced only by a newer snapshot."""
    g = c.get("gear")
    if isinstance(g, dict) and _int(g.get("t")):
        t = min(_ms(g["t"]), _state_cap(ctx))
        have = repo.one("SELECT MAX(observed_at) t FROM character_gear WHERE character_id=?", (cid,))
        if not have or have["t"] is None or t > _stored_t(have["t"]):
            repo.conn.execute("DELETE FROM character_gear WHERE character_id=?", (cid,))
            for it in _lst(g.get("items")):
                with _rec("gear"):
                    if not isinstance(it, dict):
                        continue
                    slot, iid = _int(it.get("s")), _int(it.get("id"))
                    if not slot or not iid or not 0 <= slot <= 19:
                        continue
                    link = it.get("link") if isinstance(it.get("link"), str) else None
                    p = parse_item_link(link or "")
                    stats = it.get("stats") if isinstance(it.get("stats"), dict) else None
                    stats = {str(k): float(v) for k, v in (stats or {}).items() if isinstance(v, (int, float))} or None
                    repo.conn.execute("INSERT OR REPLACE INTO character_gear VALUES (?,?,?,?,?,?,?,?,?)",
                                      (cid, slot, iid, link, p["enchant_id"], p["suffix_id"],
                                       json.dumps(p["bonus_ids"]) if p["bonus_ids"] else None,
                                       json.dumps(stats, sort_keys=True) if stats else None, t))
            lvl = _int(g.get("level"))
            if lvl:
                repo.conn.execute("UPDATE character SET level=? WHERE character_id=? AND (level IS NULL OR level<?)",
                                  (lvl, cid, lvl))
    tl = c.get("talents")
    if isinstance(tl, dict) and _int(tl.get("t")):
        t = min(_ms(tl["t"]), _state_cap(ctx))
        have = repo.one("SELECT MAX(observed_at) t FROM character_talents WHERE character_id=?", (cid,))
        if not have or have["t"] is None or t > _stored_t(have["t"]):
            repo.conn.execute("DELETE FROM character_talents WHERE character_id=?", (cid,))
            for tab in _lst(tl.get("tabs")):
                with _rec("talents"):
                    if isinstance(tab, dict) and _int(tab.get("i")):
                        repo.conn.execute("INSERT OR REPLACE INTO character_talents VALUES (?,?,?,?,?,?)",
                                          (cid, _int(tab["i"]), tab.get("name") if isinstance(tab.get("name"), str) else None,
                                           _int(tab.get("points")), str(tl.get("via") or "") or None, t))


def _mail_market(house: str | None, region: str, ruleset: str, realm: str | None = None) -> str | None:
    h = (_s(house, 40) or "").lower()
    if not h:
        return None
    faction = "horde" if "horde" in h else "alliance" if "alliance" in h else "neutral"
    return canonical_market(region, ruleset, faction, realm).market_id


def mail_fingerprint(cid: int, kind: str, r: dict, qty: int, amount: int | None) -> str:
    """One auction mail. A record from an addon with the stable mail identity (GB-013, GB-021) carries
    u, the mail's own arrival as the addon first recorded it, unique per kind/item/quantity/amount:
    that is the identity. Older records: identical mails (same item, quantity, price, within the same
    10 minutes) are told apart by k, their occurrence number in one mailbox pass (addon schema 2,
    GI-009); k = 1 keeps the fingerprint older imports stored, so nothing is counted twice."""
    u = _int(r.get("u"))
    if u is not None and u > 0:
        return f"{cid}|{kind}|{_s(r.get('name'), 120)}|{qty}|{amount or 0}|u{u}"
    return legacy_mail_fingerprint(cid, kind, r, qty, amount)


def legacy_mail_fingerprint(cid: int, kind: str, r: dict, qty: int, amount: int | None) -> str:
    t = _int(r.get("t")) or _int(r.get("rt")) or 0
    fp = f"{cid}|{kind}|{r.get('name')}|{qty}|{amount or 0}|{t // 600}"
    k = _int(r.get("k"), 1) or 1
    return fp if k <= 1 else f"{fp}#{k}"


def _import_mail(repo: SQLiteRepository, cid: int, c: dict, region: str, ruleset: str, rep: ImportReport,
                 realm: str | None = None) -> None:
    """Sales, purchases and expired/cancelled auctions the addon read from the mailbox (0.7.0+)."""
    by_name = None
    for list_name, kind_of in (("sales", lambda r: "sale"), ("purchases", lambda r: "purchase"),
                               ("returns", lambda r: "cancelled" if r.get("why") == "cancelled" else "expired")):
        for r in _lst(c.get(list_name)):
            with _rec("mail"):
                if not isinstance(r, dict):
                    continue
                t = _int(r.get("t")) or _int(r.get("rt"))         # arrival (estimated), else when it was read
                if not t or t <= 0:
                    rep.missing_time["mail"] = rep.missing_time.get("mail", 0) + 1
                    continue
                kind = kind_of(r)
                qty = max(1, _int(r.get("qty"), 1))
                item_id = _int(r.get("id"))
                if item_id is None and r.get("name"):
                    if by_name is None:
                        by_name = {x["name"]: x["item_id"] for x in repo.query("SELECT item_id, name FROM item WHERE name IS NOT NULL")}
                    item_id = by_name.get(str(r["name"]))
                amount = _int(r.get("gross")) if kind == "sale" else _int(r.get("paid")) if kind == "purchase" else None
                fp = mail_fingerprint(cid, kind, r, qty, amount)
                if _int(r.get("u")):
                    # migration (decision 4): this very record imported earlier by an app without u is
                    # stored under the old fingerprint with the same arrival; not counted twice
                    old = repo.one("SELECT 1 FROM auction_mail WHERE fingerprint=? AND occurred_at=?",
                                   (legacy_mail_fingerprint(cid, kind, r, qty, amount), t * 1000))
                    if old:
                        continue
                cur = repo.conn.execute(
                    "INSERT OR IGNORE INTO auction_mail (character_id, kind, occurred_at, market_id, item_id, item_name, quantity,"
                    " gross, cut, deposit, net, counterparty, fingerprint) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (cid, kind, t * 1000, _mail_market(r.get("house"), region, ruleset, realm), item_id, _name(r.get("name"), 120), qty,
                     amount, _int(r.get("cut")), _int(r.get("deposit")), _int(r.get("net")),
                     counterparty_token(repo, r.get("buyer") or r.get("seller")), fp))   # never the name (GI-086)
                rep.mail += cur.rowcount


def _import_scan(repo, ing: IngestService, sc: dict, ruleset: str, default_region: str,
                 char_ids: dict, rep: ImportReport, ctx: _Ctx | None = None) -> None:
    status = sc.get("status")
    entries = as_list(sc.get("entries"))
    if status not in ("complete", "partial"):
        rep.scans_skipped += 1
        if entries:                                   # rows we can't file: keep them in game (skip list)
            rep.warnings.append(f"scan {sc.get('id')}: status {status!r}, not imported")
            if ctx:
                _skip(ctx, sc)
        return                                        # a failed scan without rows: nothing to keep
    owner = ctx.scan_owner(sc) if ctx else None
    faction = "neutral" if sc.get("neutral") else (sc.get("faction") or "").lower()
    if faction not in ("alliance", "horde", "neutral") and owner and owner.get("faction") in ("alliance", "horde"):
        faction = owner["faction"]                    # UnitFactionGroup was nil at the scan: the scanning character's
    if faction not in ("alliance", "horde", "neutral"):
        rep.scans_skipped += 1
        rep.warnings.append(f"scan {sc.get('id')}: unknown faction")
        if ctx:
            _skip(ctx, sc)
        return
    t = _t_ms(sc.get("t"))
    if t is None:
        rep.scans_skipped += 1
        rep.warnings.append(f"scan {sc.get('id')}: no time, not imported")
        if ctx:
            ctx.missing("scan")
            _skip(ctx, sc)
        return
    # the scanning character's region (GI-029), else the file's characters', else the default
    region = (owner or {}).get("region") or (ctx.file_region() if ctx else default_region)
    m = canonical_market(region, ruleset, faction, ctx.realm((owner or {}).get("realm")) if ctx else None)
    if repo.get_market(m.market_id) is None:
        repo.upsert_market(m)
    observations = []
    rejected = 0
    for idx, row in enumerate(entries):
        try:
            r = parse_scan_row(str(row))
        except ValueError:
            rejected += 1
            continue
        if r["count"] <= 0:
            rejected += 1
            continue
        # whole-copper unit (at least 1c) plus the exact stack total (GI-065: 200 for 37c used to give unit 0,
        # rejected; 4.5c units were floored to 4c)
        unit = unit_from_total(r["buyout"], r["count"])
        # a merged row stands for `times` identical listings: expand it back to one observation each,
        # so the database holds exactly what an unmerged scan gave (refs stay unique per listing)
        for k in range(r["times"]):
            observations.append({"item_id": r["item_id"], "variant": r["variant"], "quantity": r["count"],
                                 "unit_buyout": unit, "bid": r["min_bid"] or None, "item_level": r["level"],
                                 **({"stack_buyout": r["buyout"]} if unit is not None else {}),
                                 "auction_ref": f"gi:{sc.get('id')}:{idx}" + (f":{k}" if k else "")})
    payload = json.dumps({"observed_at": t, "complete": status == "complete",
                          "observations": observations}, sort_keys=True).encode()
    res = ing.import_bytes("addon", payload, parser="json", market_id=m.market_id, scope="all",
                           note=f"addon scan {sc.get('id')} ({sc.get('subzone') or sc.get('zone')})"
                                + (f"; neutral house (detected by {sc.get('houseBy') or 'town'})" if faction == "neutral" else ""))
    if res.duplicate_batch:
        rep.scans_skipped += 1                        # already stored (an earlier import): fine to ack
        return
    rep.scans_imported += 1
    if res.batch_id:
        rep.batch_ids.append(res.batch_id)
    rep.scan_rows += res.accepted
    rep.scan_rows_rejected += res.rejected + rejected


def loopback_url(url: str) -> bool:
    """http(s)://localhost, 127.0.0.1 or [::1] exactly: never `localhost.example.net` or `127.0.0.1.nip.io`."""
    import urllib.parse
    try:
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
    except ValueError:
        return False
    return host in ("localhost", "127.0.0.1", "::1")


def check_push_url(url: str, allow_http_lan: bool = False) -> None:
    """Where `watch --remote` may send its bearer token (GB-108): https anywhere; plain http only to this
    computer (exact loopback host), or to a private LAN address literal when explicitly allowed."""
    import ipaddress
    import urllib.parse
    try:
        u = urllib.parse.urlsplit(url)
        host = (u.hostname or "").lower()
    except ValueError:
        raise ValueError("remote URL is not a valid URL") from None
    if u.scheme == "https" and host:
        return
    if u.scheme == "http" and loopback_url(url):
        return
    if u.scheme == "http" and allow_http_lan:
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            ip = None
        if ip is not None and (ip.is_private or ip.is_link_local) and not ip.is_loopback:
            return
        raise ValueError("--allow-http-lan takes only a private LAN IP address (e.g. http://192.168.1.20:8765)")
    raise ValueError("remote URL must use https:// (plain http only to 127.0.0.1/localhost, or to a LAN "
                     "address with --allow-http-lan)")


def _no_redirect_transport(method, url, headers, body, timeout):
    """urllib transport that never follows a redirect: urllib would resend the Authorization header to
    wherever the server points (GB-108)."""
    import urllib.error
    import urllib.request
    from ..sources.http import MAX_RESPONSE_BYTES, Response

    class _Refuse(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    opener = urllib.request.build_opener(_Refuse)
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with opener.open(req, timeout=timeout) as r:
            return Response(r.status, r.read(MAX_RESPONSE_BYTES + 1), {k.lower(): v for k, v in r.headers.items()})
    except urllib.error.HTTPError as e:
        return Response(e.code, e.read(1_000_000) if e.fp else b"", {k.lower(): v for k, v in (e.headers or {}).items()})


def push_export(url: str, token: str, data: bytes, http=None, allow_http_lan: bool = False) -> dict:
    """Send a SavedVariables export to a hosted Gold Intel server (HTTPS + bearer token), or to the app on
    this computer (http://127.0.0.1, its sign-in secret). Redirects are never followed."""
    from ..sources.http import HttpClient
    check_push_url(url, allow_http_lan)
    http = http or HttpClient(_no_redirect_transport, timeout=300, retries=2)
    return http.request("POST", url.rstrip("/") + "/api/import/savedvariables", body=data,
                        headers={"Authorization": f"Bearer {token}",
                                 "Content-Type": "application/octet-stream"}).json()


def watch(repo_path: str, sv_path: str, interval_s: float = 5.0, once: bool = False,
          remote: str | None = None, token: str | None = None, allow_http_lan: bool = False) -> None:
    """Poll the SavedVariables file and import whenever WoW rewrites it (logout or /reload). With
    `remote`, the file is pushed to a hosted server instead of a local database. Decision 5: this is the
    server's watcher (companion/autowatch.watch_forever: every account of that WoW folder, retries on a
    half-written save, never stops on a bad file)."""
    from .autowatch import watch_forever
    watch_forever(repo_path, sv_path, interval_s=interval_s, once=once, remote=remote, token=token,
                  allow_http_lan=allow_http_lan)
