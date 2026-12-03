"""Gold ledger: transactions with provenance, cross-source de-duplication and analytics.

De-duplication rules
1. Same (source, source_ref) -> ignored (idempotent re-import).
2. Same character + same signed amount within ±DEDUP_WINDOW_MS from a *different* source ->
   both rows are kept, the lower-priority one gets duplicate_of=<canonical tx>. Totals only
   count canonical rows. Original sources and confidence are always retained.
3. Mail gold leaving one of the user's characters and arriving at another (same amount,
   within TRANSFER_WINDOW_MS) is re-labelled 'transfer' on both sides: it is not income.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone

from ..db.repository import SQLiteRepository

DEDUP_WINDOW_MS = 60_000
TRANSFER_WINDOW_MS = 3 * 3_600_000   # mail can take up to an hour between players; alts are instant

CATEGORIES = {
    "auction_sale", "auction_purchase", "auction_spend", "auction_deposit", "vendor_sale", "vendor_purchase",
    "loot", "quest", "mail_in", "mail_out", "crafting_expense", "farming_income", "repair", "training",
    "consumable", "trade_in", "trade_out", "transfer", "adjustment", "unknown_in", "unknown_out",
}
# higher wins when two sources describe the same transaction
SOURCE_PRIORITY = {"manual": 50, "csv": 40, "json": 40, "addon": 30, "addon_inferred": 20}

INCOME_GROUP = {"auction_sale": "Auction House", "mail_in": "Auction House / mail", "vendor_sale": "Vendor",
                "loot": "Farming", "farming_income": "Farming", "quest": "Quests", "trade_in": "Trade",
                "unknown_in": "Other", "adjustment": "Adjustments"}
EXPENSE_GROUP = {"auction_purchase": "Investment / AH buys", "auction_spend": "Investment / AH buys",
                 "auction_deposit": "AH fees", "vendor_purchase": "Vendor", "crafting_expense": "Crafting",
                 "repair": "Repairs", "training": "Training", "consumable": "Consumables",
                 "mail_out": "Mail", "trade_out": "Trade", "unknown_out": "Other", "adjustment": "Adjustments"}


def manual_amount(category: str, amount: int) -> int:
    """A manual entry's signed amount: the sign follows the category (TAB-APPC-006: "Repair 5g" was booked as
    +5g income). Money-in categories are positive, money-out ones negative; an adjustment keeps the sign typed."""
    if category == "adjustment":
        return amount
    if category in INCOME_GROUP:
        return abs(amount)
    if category in EXPENSE_GROUP:
        return -abs(amount)
    raise ValueError(f"category {category!r} can't be entered by hand")


def delete_manual(repo: SQLiteRepository, tx_id: int) -> bool:
    """Remove a manual entry (source 'manual'); False if there is none with that id. Rows that were linked to it
    as duplicates count again: the highest-priority one becomes the canonical row, the rest its duplicates."""
    row = repo.one("SELECT tx_id FROM gold_transaction WHERE tx_id=? AND source='manual'", (tx_id,))
    if not row:
        return False
    kids = repo.query("SELECT tx_id, source FROM gold_transaction WHERE duplicate_of=? ORDER BY tx_id", (tx_id,))
    if kids:
        head = max(kids, key=lambda k: SOURCE_PRIORITY.get(k["source"], 0))["tx_id"]
        repo.conn.execute("UPDATE gold_transaction SET duplicate_of=NULL WHERE tx_id=?", (head,))
        repo.conn.execute("UPDATE gold_transaction SET duplicate_of=? WHERE duplicate_of=?", (head, tx_id))
    repo.conn.execute("DELETE FROM gold_transaction WHERE tx_id=?", (tx_id,))
    return True


@dataclass
class TxIn:
    character_id: int | None
    occurred_at: int
    amount: int
    category: str
    source: str
    source_ref: str
    confidence: float
    item_id: int | None = None
    quantity: int | None = None
    batch_id: int | None = None


def addon_category(ctx: str, delta: int) -> tuple[str, float]:
    """Map the addon's money-change context to a ledger category. Confidence reflects how
    much the context tells us (the amount itself is exact)."""
    pos = delta > 0
    table = {
        "vendor": ("vendor_sale", "vendor_purchase", 0.8), "auction": ("unknown_in", "auction_spend", 0.6),
        # just after a post (addon 0.11+): the money taken is the deposit (GI-094)
        "auction_post": ("unknown_in", "auction_deposit", 0.85),
        "mail": ("mail_in", "mail_out", 0.6), "loot": ("loot", "unknown_out", 0.85),
        "quest": ("quest", "unknown_out", 0.8), "trainer": ("unknown_in", "training", 0.85),
        "repair": ("unknown_in", "repair", 0.85), "trade": ("trade_in", "trade_out", 0.85),
    }
    if ctx in table:
        inc, exp, conf = table[ctx]
        return (inc if pos else exp), conf
    return ("unknown_in" if pos else "unknown_out"), 0.5


def fingerprint(t: TxIn) -> str:
    return f"{t.character_id}|{t.amount}|{t.occurred_at // DEDUP_WINDOW_MS}"


def record(repo: SQLiteRepository, t: TxIn) -> str:
    """Insert one transaction. Returns 'inserted', 'duplicate' (same ref) or 'linked' (cross-source dup)."""
    if t.category not in CATEGORIES:
        raise ValueError(f"unknown category {t.category!r}")
    if t.amount == 0:
        raise ValueError("zero-amount transaction")
    if repo.one("SELECT 1 FROM gold_transaction WHERE source=? AND source_ref=?", (t.source, t.source_ref)):
        return "duplicate"
    match = repo.one(
        """SELECT tx_id, source FROM gold_transaction WHERE character_id IS ? AND amount=? AND source<>?
           AND occurred_at BETWEEN ? AND ? AND duplicate_of IS NULL ORDER BY ABS(occurred_at-?) LIMIT 1""",
        (t.character_id, t.amount, t.source, t.occurred_at - DEDUP_WINDOW_MS, t.occurred_at + DEDUP_WINDOW_MS,
         t.occurred_at))
    cur = repo.conn.execute(
        """INSERT INTO gold_transaction (character_id, occurred_at, amount, category, item_id, quantity, source,
             source_ref, confidence, fingerprint, batch_id) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (t.character_id, t.occurred_at, t.amount, t.category, t.item_id, t.quantity, t.source, t.source_ref,
         t.confidence, fingerprint(t), t.batch_id))
    new_id = cur.lastrowid
    status = "inserted"
    if match:
        status = "linked"
        if SOURCE_PRIORITY.get(t.source, 0) > SOURCE_PRIORITY.get(match["source"], 0):
            repo.conn.execute("UPDATE gold_transaction SET duplicate_of=? WHERE tx_id=? OR duplicate_of=?",
                              (new_id, match["tx_id"], match["tx_id"]))
        else:
            repo.conn.execute("UPDATE gold_transaction SET duplicate_of=? WHERE tx_id=?", (match["tx_id"], new_id))
    return status


def mark_auction_sales(repo: SQLiteRepository) -> int:
    """GI-094: gold taken from an AH sale mail is an AH sale, not 'mail in'. A mail_in on a character whose
    amount equals the money on one of its sale mails (auction_mail kind 'sale', net), taken after the mail
    arrived and within 31 days, becomes 'auction_sale'. Each sale mail explains one transaction (counted
    per character and amount, so re-imports don't relabel twice). Returns rows relabelled."""
    since = max(0, (repo.one("SELECT MAX(occurred_at) t FROM gold_transaction")["t"] or 0) - 30 * 86_400_000)
    try:
        mails = repo.query("SELECT character_id, occurred_at, net FROM auction_mail WHERE kind='sale' AND net>0 "
                           "AND occurred_at>=? ORDER BY occurred_at", (since - 31 * 86_400_000,))
    except Exception:  # noqa: BLE001 - no mail table yet
        return 0
    if not mails:
        return 0
    avail: dict[tuple, list[int]] = defaultdict(list)
    for m in mails:
        avail[(m["character_id"], m["net"])].append(m["occurred_at"])
    for r in repo.query("SELECT character_id, amount, COUNT(*) n FROM gold_transaction WHERE category='auction_sale' "
                        "AND duplicate_of IS NULL AND occurred_at>=? GROUP BY character_id, amount", (since,)):
        lst = avail.get((r["character_id"], r["amount"]))
        if lst:
            del lst[:r["n"]]                       # already explained by an earlier import
    n = 0
    for t in repo.query("SELECT tx_id, character_id, occurred_at, amount FROM gold_transaction WHERE category='mail_in' "
                        "AND duplicate_of IS NULL AND occurred_at>=? ORDER BY occurred_at", (since,)):
        lst = avail.get((t["character_id"], t["amount"]))
        if not lst:
            continue
        ok = [i for i, at in enumerate(lst) if at - 60_000 <= t["occurred_at"] <= at + 31 * 86_400_000]
        if not ok:
            continue
        lst.pop(ok[0])
        repo.conn.execute("UPDATE gold_transaction SET category='auction_sale' WHERE tx_id=? OR duplicate_of=?",
                          (t["tx_id"], t["tx_id"]))
        n += 1
    return n


def mark_transfers(repo: SQLiteRepository) -> int:
    """Pair mail_out on one character with an equal mail_in on another -> 'transfer'."""
    # only recent ones: an unpaired mail from months ago won't pair now (each was re-checked on every import)
    since = max(0, (repo.one("SELECT MAX(occurred_at) t FROM gold_transaction")["t"] or 0) - 30 * 86_400_000)
    outs = repo.query("SELECT tx_id, character_id, occurred_at, amount FROM gold_transaction "
                      "WHERE category='mail_out' AND duplicate_of IS NULL AND occurred_at>=? ORDER BY occurred_at", (since,))
    n = 0
    for o in outs:
        m = repo.one(
            """SELECT tx_id FROM gold_transaction WHERE category='mail_in' AND duplicate_of IS NULL
               AND amount=? AND character_id<>? AND occurred_at BETWEEN ? AND ? ORDER BY occurred_at LIMIT 1""",
            (-o["amount"], o["character_id"], o["occurred_at"], o["occurred_at"] + TRANSFER_WINDOW_MS))
        if m:
            repo.conn.execute("UPDATE gold_transaction SET category='transfer' WHERE tx_id IN (?,?)",
                              (o["tx_id"], m["tx_id"]))
            n += 1
    repo.commit()
    return n


def _day(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d")


def summary(repo: SQLiteRepository, *, since: int, until: int, character_id: int | None = None) -> dict:
    """Income/expense analytics over canonical (non-duplicate) transactions, excluding transfers."""
    where = "duplicate_of IS NULL AND category<>'transfer' AND occurred_at>=? AND occurred_at<?"
    params: list = [since, until]
    if character_id is not None:
        where += " AND character_id=?"
        params.append(character_id)
    rows = repo.query(f"SELECT occurred_at, amount, category, confidence FROM gold_transaction WHERE {where}", params)
    income = sum(r["amount"] for r in rows if r["amount"] > 0)
    expense = -sum(r["amount"] for r in rows if r["amount"] < 0)
    by_group: dict[str, int] = defaultdict(int)
    daily: dict[str, dict[str, int]] = defaultdict(lambda: {"income": 0, "expense": 0})
    for r in rows:
        if r["amount"] > 0:
            by_group[INCOME_GROUP.get(r["category"], "Other") + " (in)"] += r["amount"]
            daily[_day(r["occurred_at"])]["income"] += r["amount"]
        else:
            by_group[EXPENSE_GROUP.get(r["category"], "Other") + " (out)"] += -r["amount"]
            daily[_day(r["occurred_at"])]["expense"] += -r["amount"]
    low_conf = sum(1 for r in rows if r["confidence"] < 0.7)
    dup = repo.one("SELECT COUNT(*) n FROM gold_transaction WHERE duplicate_of IS NOT NULL AND occurred_at>=? AND occurred_at<?"
                   + (" AND character_id=?" if character_id is not None else ""),      # the character picked (TAB-APPC-017)
                   [since, until] + ([character_id] if character_id is not None else []))["n"]
    return {
        "income": income, "expense": expense, "net": income - expense, "transactions": len(rows),
        "by_group": dict(sorted(by_group.items(), key=lambda kv: -kv[1])),
        "daily": [{"day": d, **v, "net": v["income"] - v["expense"]} for d, v in sorted(daily.items())],
        "low_confidence_transactions": low_conf, "duplicates_excluded": dup,
    }


def balances(repo: SQLiteRepository) -> list[dict]:
    """Latest observed gold per character (observed snapshots only; never derived)."""
    return repo.query(
        """SELECT c.character_id, c.name, c.faction, c.level, g.copper, g.observed_at, g.source
           FROM character c LEFT JOIN gold_snapshot g ON g.character_id=c.character_id
             AND g.observed_at=(SELECT MAX(observed_at) FROM gold_snapshot WHERE character_id=c.character_id)
           ORDER BY g.copper DESC""")


def balance_history(repo: SQLiteRepository, character_id: int | None = None, since: int = 0) -> list[dict]:
    """Each character's last balance per hour in the window (every money event was sent: MBs)."""
    q = """SELECT g.character_id, g.observed_at, g.copper FROM gold_snapshot g JOIN (
             SELECT character_id, MAX(observed_at) t FROM gold_snapshot WHERE observed_at>=?{c}
             GROUP BY character_id, observed_at / 3600000) h
           ON h.character_id=g.character_id AND h.t=g.observed_at ORDER BY g.observed_at"""
    if character_id:
        return repo.query(q.format(c=" AND character_id=?"), (since, character_id))
    return repo.query(q.format(c=""), (since,))
