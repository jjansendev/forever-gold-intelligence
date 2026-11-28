"""GI-099: no broad `except Exception: pass` left in the app code: each one logs a warning (or the
handler is narrowed). A regression guard over the source, plus one handler's warning end to end."""
import logging
import re
from pathlib import Path

PKG = Path(__file__).resolve().parents[1] / "goldintel"
BROAD = re.compile(r"^\s*except\s*(\(?[^)]*\b(Exception|BaseException)\b[^)]*\)?)?\s*(as\s+\w+)?\s*:")


def test_no_silent_broad_except_pass():
    found = []
    for p in sorted(PKG.rglob("*.py")):
        ls = p.read_text(encoding="utf-8").split("\n")
        for i, line in enumerate(ls):
            if not BROAD.match(line) or ("Exception" not in line and not re.match(r"^\s*except\s*:", line)):
                continue
            j = i + 1
            while j < len(ls) and ls[j].strip().startswith("#"):
                j += 1
            if j < len(ls) and ls[j].strip() == "pass":
                found.append(f"{p.relative_to(PKG)}:{i + 1}")
    assert not found, "silent broad except/pass (log a warning or narrow it): " + ", ".join(found)


def test_unknown_time_zone_warns_once(caplog):
    from goldintel.market import hours
    hours._ZONE_WARNED.discard("Nowhere/Atlantis")
    with caplog.at_level(logging.WARNING, logger="goldintel.market.hours"):
        a = hours.tz_from("Nowhere/Atlantis", 60)
        b = hours.tz_from("Nowhere/Atlantis", 60)
    assert a[0] is not None and b[1] == a[1]                      # the fallback is unchanged
    assert sum("Nowhere/Atlantis" in r.getMessage() for r in caplog.records) == 1
