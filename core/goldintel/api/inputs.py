"""Input validation for API handlers (GB-114 / APP-009): bad input is a 400 that names the field,
never a 500 "internal error" with a traceback in the log.

Every helper raises ApiError(400, "<field> ...") with `.field` set; the HTTP handler sends the field
in the JSON answer ({"error": ..., "field": ...}) and the dashboard shows it next to the control.
"""
from __future__ import annotations

import math

from ..money import parse_money

SQLITE_MAX = 2 ** 63 - 1           # the largest integer SQLite can bind (bigger ones raised OverflowError)


class ApiError(Exception):
    def __init__(self, status: int, msg: str, field: str | None = None) -> None:
        super().__init__(msg)
        self.status = status
        self.field = field


def bad(field: str, msg: str) -> ApiError:
    """A 400 for one field: `raise bad("min_profit", "enter an amount like 5g")`."""
    return ApiError(400, f"{field}: {msg}" if not msg.startswith(field) else msg, field)


def as_int(v, field: str, *, default=None, lo: int | None = None, hi: int | None = None, required: bool = False):
    """An integer from a query string or JSON value: ASCII digits only (int('²') raised ValueError,
    '١٢' passed isdigit()), within SQLite's range and [lo, hi] when given. None/"" -> default."""
    if v is None or v == "":
        if required:
            raise bad(field, f"{field} is required")
        return default
    if isinstance(v, bool):
        raise bad(field, f"{field} must be a whole number")
    if isinstance(v, float):
        if not math.isfinite(v) or v != int(v):
            raise bad(field, f"{field} must be a whole number")
        v = int(v)
    elif isinstance(v, str):
        t = v.strip()
        body = t[1:] if t[:1] in "+-" else t
        if not (body.isascii() and body.isdigit()) or len(body) > 19:
            raise bad(field, f"{field} must be a whole number")
        v = int(t)
    elif not isinstance(v, int):
        raise bad(field, f"{field} must be a whole number")
    if abs(v) > SQLITE_MAX:
        raise bad(field, f"{field} is out of range")
    if lo is not None and v < lo or hi is not None and v > hi:
        rng = f"{lo if lo is not None else '…'}-{hi if hi is not None else '…'}"
        raise bad(field, f"{field} must be in the range {rng}")
    return v


def as_float(v, field: str, *, default=None, lo: float | None = None, hi: float | None = None):
    """A finite number (nan/inf refused) within [lo, hi] when given."""
    if v is None or v == "":
        return default
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        raise bad(field, f"{field} must be a number")
    try:
        f = float(v)
    except ValueError:
        raise bad(field, f"{field} must be a number") from None
    if not math.isfinite(f):
        raise bad(field, f"{field} must be a number")
    if lo is not None and f < lo or hi is not None and f > hi:
        raise bad(field, f"{field} must be between {lo} and {hi}")
    return f


def as_money(v, field: str, *, default=None, allow_negative: bool = False, required: bool = False):
    """Copper from '1g 2s 3c', '25s', '0' or an integer. Refuses lists, bools, floats that aren't
    whole, and amounts SQLite can't store. A valid 0 stays 0 (it is not 'missing')."""
    if v is None or v == "":
        if required:
            raise bad(field, f"{field} is required")
        return default
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        raise bad(field, "enter an amount like 5g or 50s")
    if isinstance(v, float):
        if not math.isfinite(v) or v != int(v):
            raise bad(field, "enter an amount like 5g or 50s")
        v = int(v)
    neg = isinstance(v, str) and v.strip().startswith("-")
    try:
        c = parse_money(v.strip().lstrip("-") if neg else v)   # type: ignore[union-attr]
    except ValueError:
        raise bad(field, "enter an amount like 5g or 50s") from None
    c = -c if neg else c
    if abs(c) > SQLITE_MAX:
        raise bad(field, "amount out of range")
    if c < 0 and not allow_negative:
        raise bad(field, "must be zero or more")
    return c


def as_str(v, field: str, *, default=None, max_len: int = 200):
    if v is None:
        return default
    if not isinstance(v, str):
        raise bad(field, f"{field} must be text")
    if len(v) > max_len:
        raise bad(field, f"{field} is too long (at most {max_len} characters)")
    return v


def as_bool(v, field: str, *, default=None):
    """A JSON boolean (bool('no') was True)."""
    if v is None:
        return default
    if not isinstance(v, bool):
        raise bad(field, f"{field} must be true or false")
    return v


def choice(v, field: str, allowed, *, default=None):
    if v is None:
        return default
    try:
        ok = v in allowed
    except TypeError:                               # a list or dict is never a member (unhashable)
        ok = False
    if not ok or isinstance(v, (list, dict)):
        raise bad(field, f"{field} must be one of: {', '.join(map(str, allowed))}")
    return v
