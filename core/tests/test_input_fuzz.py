"""Bad input never answers 500 (GB-114 / APP-009, with SVC-006 item-names and SVC-010 capital-plan
strategy merged into it).

A fuzz over every route of the server's own table, in the style of the bug hunt's
reproductions/edge/py/e02_fresh_routes.py and e02b_sample_odd.py: each GET query parameter and each
POST body field the handler reads (found in the handler's source, plus the fields of the route's case
in test_routes_all.CASES) is set, one at a time, to a value of the wrong type or range (text where a
number belongs, an empty string, -1, 2^66, nan, inf, unicode digits, a 5,000-character string, null,
a list, an object, a bool, a float). Every call must succeed or fail with ApiError (a 4xx with a
message); any other exception is what the HTTP handler answers as 500 "internal error".
"""
from __future__ import annotations

import inspect
import json
import logging
import re

import pytest

from test_routes_all import CASES, Dyn, env, sample  # noqa: F401 - fixtures used by name

from goldintel.api.inputs import as_int, as_money, choice  # noqa: E402
from goldintel.api.server import ApiError, App  # noqa: E402

# writes whose effect a fuzz must not have even on a copy (they restart, install or wipe something);
# each has its own validation tests in test_routes_all / test_backup / test_privacy
SKIP = {("POST", "/api/backups/restore"), ("POST", "/api/app-update/install"), ("POST", "/api/privacy/purge-names"),
        ("POST", "/api/import/savedvariables")}
BAD = ["zz", "", "-1", "99999999999999999999", "nan", "inf", "²", "١٢", "x" * 5000, None, [], {}, True, -5,
       1e308, 1.5, "0"]


def _names(fn) -> tuple[set, set]:
    """Query parameters and body fields a handler reads (from its source)."""
    try:
        src = inspect.getsource(fn)
    except (OSError, TypeError):
        return set(), set()
    qs = (set(re.findall(r'q\.get\("([\w.]+)"', src)) | set(re.findall(r'q\["([\w.]+)"\]', src))
          | set(re.findall(r'_(?:int|float)\(q, "([\w.]+)"', src)))
    bs = set(re.findall(r'd\.get\("([\w.]+)"', src)) | set(re.findall(r'd\["([\w.]+)"\]', src))
    return qs, bs


def _concrete(pattern: str) -> str:
    p = pattern.strip("^$")
    p = re.sub(r"\(\?P<\w+>[^)]*\)(\?)?(\))?", "1", p).replace("(?:\\|[\\w:.;=,-]+)?", "")
    return p.replace("\\", "")


def test_no_route_answers_500_for_bad_input(env, caplog):  # noqa: F811
    app = env["app"]
    caplog.set_level(logging.CRITICAL)
    fails: dict = {}
    calls = 0

    def call(m, p, q, body: bytes):
        nonlocal calls
        calls += 1
        try:
            app.dispatch(m, p, q, body)
        except ApiError as e:
            assert 400 <= e.status < 600 and e.status != 500, (m, p, e.status, str(e))
        except Exception as e:  # noqa: BLE001 - what the HTTP handler would answer with a 500
            fr = [f for f in inspect.getinnerframes(e.__traceback__, 0)][-1]
            fails.setdefault((m, re.sub(r"\d+", "N", p), type(e).__name__),
                             (q, body[:160], f"{str(e)[:120]} @ {fr.filename.split('/goldintel/')[-1]}:{fr.lineno}"))

    bases: dict = {}
    for m, p, q, body, _st, _chk in CASES:
        if isinstance(p, Dyn) or callable(p):
            continue
        bases.setdefault((m, p), []).append(({k: str(v) for k, v in (q or {}).items()}, body))
    for m, pat, fn in app.routes:
        p = _concrete(pat.pattern)
        if (m, p) in SKIP:
            continue
        qs, bs = _names(fn)
        for q, body in bases.get((m, p), [({"market": "forever.us.pvp.horde"}, {} if m == "POST" else None)]):
            raw = body if isinstance(body, bytes) else (json.dumps(body).encode() if body is not None else b"")
            for v in BAD:
                sv = "" if v is None else (v if isinstance(v, str) else json.dumps(v))
                for k in set(q) | qs | {"market"}:
                    call(m, p, {**q, k: sv}, raw)
                if m != "POST":
                    continue
                base = body if isinstance(body, dict) else {}
                for k in set(base) | bs:
                    call(m, p, q, json.dumps({**base, k: v}).encode())
                for k, sub in base.items():
                    if isinstance(sub, dict):
                        for kk in sub:
                            call(m, p, q, json.dumps({**base, k: {**sub, kk: v}}).encode())
                    elif isinstance(sub, list) and sub and isinstance(sub[0], dict):
                        for kk in sub[0]:
                            call(m, p, q, json.dumps({**base, k: [{**sub[0], kk: v}]}).encode())
                        call(m, p, q, json.dumps({**base, k: [v]}).encode())
                call(m, p, q, json.dumps(v).encode())             # a body that isn't an object
            if m == "POST":
                call(m, p, q, b"{not json")
    assert calls > 3000
    assert not fails, "bad input answered 500:\n" + "\n".join(f"{k}: {v}" for k, v in sorted(fails.items()))


# ── the specific reproductions ───────────────────────────────────────────────
@pytest.mark.parametrize("q", ["²", "12²", "١٢", "9" * 30, "-1", "x" * 5000])
def test_item_names_odd_digits_never_500(env, q):  # noqa: F811
    """SVC-006 (r02_item_names_digits.py): '²' passed isdigit() then int() raised; 30 digits overflowed."""
    assert isinstance(env["app"].dispatch("GET", "/api/item-names", {"q": q}, b""), list)


def test_capital_plan_unknown_strategy_is_400(env):  # noqa: F811
    """SVC-010 (r06_misc.py): an unknown strategy reached STRATEGIES[...] -> KeyError -> 500."""
    for st in ("yolo", ["balanced"], {"x": 1}):
        with pytest.raises(ApiError) as e:
            env["app"].dispatch("POST", "/api/capital-plan", {"market": "forever.us.pvp.horde"},
                                json.dumps({"bankroll": "50g", "strategy": st}).encode())
        assert e.value.status == 400 and "strategy" in str(e.value)


@pytest.mark.parametrize("path,body,field", [
    ("/api/recipes/9100002/bands", {"orange": 1, "yellow": 50, "green": 60}, "grey"),            # KeyError before
    ("/api/recipes/9100002/bands", {"orange": "x", "yellow": 50, "green": 60, "grey": 70}, "orange"),
    ("/api/alert-settings", {"min_profit": "zz"}, "min_profit"),                                   # post_battery.sh
    ("/api/guides/state", {"guide_id": "yt:BEZJxNYR-SU", "state": "saved", "user_gph": "zz"}, "user_gph"),
    ("/api/tracker/remove", {"tracker": "flip", "item_id": 9000001, "quantity": 1, "reason": "used", "value": "zz"}, "value"),
])
def test_post_battery_bad_fields_are_400_naming_the_field(env, path, body, field):  # noqa: F811
    """APP-009's post_battery.sh: each answered 500 'internal error: ValueError ...'."""
    with pytest.raises(ApiError) as e:
        env["app"].dispatch("POST", path, {}, json.dumps(body).encode())
    assert e.value.status == 400 and field in str(e.value) and getattr(e.value, "field", None) == field


def test_own_sync_enabled_text_is_refused(env):  # noqa: F811
    """post_battery minor: own-sync {"enabled": "no"} stored True (bool("no"))."""
    with pytest.raises(ApiError) as e:
        env["app"].dispatch("POST", "/api/own-sync", {}, json.dumps({"enabled": "no"}).encode())
    assert e.value.status == 400 and e.value.field == "enabled"


def test_alert_min_profit_zero_can_be_set(env):  # noqa: F811
    """post_battery minor: `parse_money("0") or DEFAULT` made 0 impossible to save."""
    r = env["app"].dispatch("POST", "/api/alert-settings", {}, json.dumps({"min_profit": "0"}).encode())
    assert r["min_profit"] == 0


def test_items_huge_id_is_400_not_overflow(env):  # noqa: F811
    """09 scenario 3: /api/items/99999999999999999999 -> OverflowError."""
    with pytest.raises(ApiError) as e:
        env["app"].dispatch("GET", "/api/items/99999999999999999999", {"market": "forever.us.pvp.horde"}, b"")
    assert e.value.status in (400, 404)


def test_input_helpers():
    """The generic helpers every handler uses (api/inputs.py)."""
    assert as_int("42", "n") == 42 and as_int(7, "n") == 7 and as_int(None, "n", default=3) == 3
    for bad in ("²", "١٢", "1.5", "x", True, [], 2 ** 70, "9" * 30):
        with pytest.raises(ApiError) as e:
            as_int(bad, "n")
        assert e.value.status == 400 and e.value.field == "n"
    with pytest.raises(ApiError):
        as_int("5", "n", lo=6)
    assert as_money("1g 50s", "m") == 15000 and as_money(0, "m") == 0 and as_money("0", "m") == 0
    for bad in ("zz", [], {}, True, -1, float("nan")):
        with pytest.raises(ApiError) as e:
            as_money(bad, "m")
        assert e.value.field == "m"
    assert choice("a", "c", ("a", "b")) == "a"
    with pytest.raises(ApiError) as e:
        choice(["a"], "c", ("a", "b"))
    assert e.value.status == 400 and "c must be one of" in str(e.value)
