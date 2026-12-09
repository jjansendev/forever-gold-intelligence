"""Auction House fee model for WoW: Forever.

VERIFIED (ConquestCapped, in-client check 2026-11-13): cut 5% at faction houses, 15% at neutral
(Blackwater: Gadgetzan, Booty Bay, Everlook).
UNVERIFIED: the deposit formula (Blizzard has not published it for Forever), cut rounding,
and the minimum deposit (announced 1s -> 1c, deferred to the 2026-11-17 maintenance).

So the deposit is "unknown" here: it is *excluded* and an assumption is reported, unless the caller
provides an observed deposit (e.g. captured by the addon from C_AuctionHouse.CalculateItemDeposit) or,
failing that, an ESTIMATED one (market/deposit_estimate.estimate: the community-reported formula, given
only where it fits the user's own learned deposits; this module never computes one itself).
The learned/observed deposit (market/deposits.py, market/expiry.DepositRisk) is the one source; the
configured-formula setting was unreachable (nothing ever built one) and had no house dimension, so it
was removed (GB-144, decision 7).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .money import ceil_copper

# ── The AH cut: the ONE table (GI-061). Every Python use and the addon (via GoldIntelData.lua "fees")
# read these; tests/test_fees_single_source.py fails if another cut constant appears anywhere else.
CUT_RATES: dict[str, float] = {"faction": 0.05, "neutral": 0.15}      # VERIFIED in client 2026-11-13
# An unknown house (no market row, unrecognised type): the highest known rate, so a net profit is
# never overstated (conservative default).
DEFAULT_CUT: float = max(CUT_RATES.values())
# The addon names houses by kind (alliance / horde / neutral); faction houses take the faction rate.
KIND_TYPE = {"alliance": "faction", "horde": "faction", "neutral": "neutral"}


def cut_rate(house_type: str | None, model: "FeeModel | None" = None) -> float:
    """The AH cut rate (0..1) for a house type ("faction" | "neutral") or kind ("alliance" | "horde" |
    "neutral"); DEFAULT_CUT when it is unknown."""
    rates = model.cut_rate if model is not None else CUT_RATES
    ht = KIND_TYPE.get(house_type or "", house_type)
    r = rates.get(ht) if ht else None
    return float(r) if r is not None else max(rates.values()) if rates else DEFAULT_CUT


def kind_cuts() -> dict[str, float]:
    """{alliance, horde, neutral: rate} for code that names houses by kind (cart, addon)."""
    return {k: CUT_RATES[t] for k, t in KIND_TYPE.items()}


def for_addon() -> dict:
    """The cut table as the addon reads it (GoldIntelData.fees): per house kind, plus the default."""
    return {"cut": kind_cuts(), "default": DEFAULT_CUT}


@dataclass(frozen=True)
class FeeModel:
    version: str = "forever-1.60.1/2026-11-24"
    cut_rate: dict[str, float] = field(default_factory=lambda: dict(CUT_RATES))
    cut_verified: bool = True


@dataclass
class FeeQuote:
    sale_price: int                  # gross copper the buyer pays
    cut: int
    deposit: int | None              # None = unknown
    deposit_refunded_on_sale: bool
    expected_deposit_loss: int | None   # deposit x P(not sold); None when the deposit is unknown (never 0: GF-13)
    net_if_sold: int
    assumptions: list[str]
    # Structured versions of the caveats above, so a page or the opportunity layer can mark the row without
    # parsing note strings. sell_probability None = unknown (net_if_sold is then "if it sells", nothing more).
    sell_probability: float | None = None
    deposit_known: bool = False
    caveats: list[dict] = field(default_factory=list)   # [{"code", "text"}]: CAVEATS below

    @property
    def deposit_loss_or_zero(self) -> int:
        """The expected deposit loss to SUBTRACT: 0 when the deposit is unknown. Only for arithmetic on a row
        that also carries the `deposit_excluded` caveat (deposit_known False); never show it as the deposit."""
        return self.expected_deposit_loss if self.expected_deposit_loss is not None else 0


# Caveat codes a quote (and the rows built from it) can carry. The text is what a page may show.
CAVEATS = {
    "sale_likelihood_unknown": "sale likelihood unknown: profit shown is if it sells",
    "deposit_excluded": "deposit unknown for this item here: not included in the cost (profit is before any "
                        "deposit lost on expiry)",
}


def caveat(code: str) -> dict:
    return {"code": code, "text": CAVEATS[code]}


def ah_cut(sale_price: int, house_type: str, model: FeeModel) -> tuple[int, list[str]]:
    notes: list[str] = []
    rate = cut_rate(house_type, model)
    if KIND_TYPE.get(house_type, house_type) not in model.cut_rate:
        # unknown house type: be conservative and use the highest known rate
        notes.append(f"house type '{house_type}' unknown; using highest cut rate {rate:.0%}")
    notes.append("cut rounding unverified; rounded up (conservative)")
    if not model.cut_verified:
        notes.append("AH cut rate unverified")
    return ceil_copper(sale_price * rate), notes


def deposit(vendor_sell: int | None, quantity: int, duration_h: int, model: FeeModel,
            observed_deposit: int | None = None, estimated_deposit: int | None = None,
            estimate_basis: str | None = None) -> tuple[int | None, list[str]]:
    """The observed deposit; else the caller's ESTIMATED one (market/deposit_estimate.estimate: only given when
    the reported formula fits the user's learned deposits), labelled as an estimate; else unknown (None).
    No formula is computed here: Forever's is unpublished (GB-144, decision 7)."""
    if observed_deposit is not None:
        return observed_deposit, ["deposit taken from in-game observation"]
    if estimated_deposit is not None:
        return estimated_deposit, ["deposit " + (estimate_basis or "estimated from a reported formula fitted to "
                                                 "your own deposits") + ": an estimate, not an observation"]
    return None, ["deposit formula unknown for Forever; deposit excluded from expected cost"]


def quote(sale_price: int, *, house_type: str, model: FeeModel, vendor_sell: int | None = None,
          quantity: int = 1, duration_h: int | None = None, sell_probability: float | None = None,
          observed_deposit: int | None = None, estimated_deposit: int | None = None,
          estimate_basis: str | None = None) -> FeeQuote:
    """Fees for selling one posting (stack) at `sale_price` (total, copper).

    sell_probability: chance the posting sells before expiry. If None, 1.0 is assumed *and stated*.
    The deposit is refunded on sale (classic and modern behaviour; Forever UNVERIFIED -> stated)."""
    if sale_price < 0:
        raise ValueError("sale_price must be >= 0")
    cut, notes = ah_cut(sale_price, house_type, model)
    if duration_h is None:                    # the posting default's hours (market/durations.py; assumed)
        from .market.durations import hours as _hours
        duration_h = _hours()
    dep, dnotes = deposit(vendor_sell, quantity, duration_h, model, observed_deposit, estimated_deposit, estimate_basis)
    notes += dnotes
    if sell_probability is None:
        p = 1.0
        notes.append("sell-through probability unknown; assumed 100% (optimistic)")
    else:
        if not 0 <= sell_probability <= 1:
            raise ValueError("sell_probability must be in [0,1]")
        p = sell_probability
    if dep is not None:
        notes.append("deposit assumed refunded on sale (unverified for Forever)")
    cav: list[dict] = []
    if sell_probability is None:
        cav.append(caveat("sale_likelihood_unknown"))
    if dep is None:
        # an unknown deposit has an unknown expected loss: None, never 0 (GF-02 / GF-13). The row says
        # "deposit excluded" (assumptions) and carries the structured caveat.
        exp_loss: int | None = None
        cav.append(caveat("deposit_excluded"))
    else:
        exp_loss = ceil_copper(dep * (1 - p))
    return FeeQuote(sale_price, cut, dep, True, exp_loss, sale_price - cut, notes,
                    sell_probability=sell_probability, deposit_known=dep is not None, caveats=cav)
