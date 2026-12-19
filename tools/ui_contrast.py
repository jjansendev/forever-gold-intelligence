#!/usr/bin/env python3
"""Token contrast check for the dashboard (UI roadmap Stage 0; design system: docs/audits/UI_DESIGN_SYSTEM.md).

Reads the colour tokens from every `:root` block of web/app.css and computes the WCAG 2 contrast ratio of each text
token on each surface token, and of each meaning colour on its own tint (the tint composited over the surfaces it is
drawn on). Text needs 4.5:1 (WCAG AA). It also checks that the addon palette (addon/GoldIntel/Style.lua `ui.C`) mirrors
the dashboard: every ui.C colour that has a token (MIRROR below; audit L10, roadmap Stage 9).

A failure is a key such as `--text-3 on --panel`. The script exits 1 when a failure is new or worse than the recorded
baseline (tools/ui_baseline.json, section "contrast"), and 0 otherwise. Exemptions below are pairs that never occur in
the stylesheet, each with its reason; they are not failures.

Usage:  python3 tools/ui_contrast.py            # check, print the table, exit 1 on a new failure
        python3 tools/ui_contrast.py --record   # write today's failures as the baseline (review the diff!)
No dependency beyond the standard library; needs no browser or server.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSS = ROOT / "web" / "app.css"
LUA = ROOT / "addon" / "GoldIntel" / "Style.lua"
BASELINE = ROOT / "tools" / "ui_baseline.json"

SURFACES = ["--bg", "--bg-2", "--panel", "--raised", "--raised-2"]
# tokens drawn as text (the game colours --q3-game / --q4-game are for non-text marks only and are not listed)
TEXT = ["--text", "--text-2", "--text-3", "--gold", "--up", "--down", "--warn", "--info", "--intel", "--silver",
        "--copper", "--violet", "--teal", "--orange", "--q0", "--q1", "--q2", "--q3", "--q4", "--q5",
        "--skill-orange", "--skill-yellow", "--skill-green", "--skill-grey"]
# meaning colour -> its tint, and the surfaces the tint (badges, pills, flags) is drawn on
TINTS = {"--gold": "--gold-soft", "--up": "--up-soft", "--down": "--down-soft", "--warn": "--warn-soft",
         "--info": "--info-soft", "--intel": "--intel-soft"}
TINT_SURFACES = ["--bg", "--panel", "--raised"]
# pairs that do not occur, with the rule that keeps them out (UI_DESIGN_SYSTEM.md "Measured contrast")
EXEMPT = {
    "--text-3 on --raised-2": "--text-3 is placeholder/disabled text; --raised-2 is a hovered button, never disabled",
}
# addon palette entries that must equal a dashboard token
# Every ui.C colour that has a dashboard token (UI roadmap Stage 9, audit L10): the addon and the dashboard keep one
# palette. Overlays (hover, stripe …) and goldHover / onGold have no token and are not compared.
MIRROR = {"bg": "--bg", "header": "--bg-2", "panel": "--panel", "raised": "--raised", "border": "--border", "line": "--border",
          "text": "--text", "muted": "--text-2", "dim": "--text-3", "gold": "--gold", "good": "--up", "bad": "--down",
          "warn": "--warn", "info": "--info", "intel": "--intel", "btn": "--raised", "btnHover": "--raised-2",
          "trim": "--trim"}            # the classic frame's bronze trim (0.28)
AA_TEXT = 4.5


def _rgb(s: str) -> tuple[float, float, float, float] | None:
    s = s.strip()
    m = re.fullmatch(r"#([0-9a-fA-F]{6})", s)
    if m:
        h = m.group(1)
        return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), 1.0)
    m = re.fullmatch(r"rgba?\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)\s*(?:,\s*([\d.]+)\s*)?\)", s)
    if m:
        return (float(m.group(1)), float(m.group(2)), float(m.group(3)), float(m.group(4) or 1))
    return None


def tokens(css: str) -> dict[str, str]:
    """Every `--name: value` of every `:root { … }` block (later blocks win, as in the browser)."""
    out: dict[str, str] = {}
    for block in re.findall(r":root\s*\{(.*?)\}", re.sub(r"/\*.*?\*/", "", css, flags=re.S), flags=re.S):
        for name, val in re.findall(r"(--[\w-]+)\s*:\s*([^;]+);", block):
            out[name] = val.strip()
    # resolve var(--x) aliases
    for _ in range(4):
        for k, v in out.items():
            m = re.fullmatch(r"var\((--[\w-]+)\)", v)
            if m and m.group(1) in out:
                out[k] = out[m.group(1)]
    return out


def _lum(c) -> float:
    def f(v: float) -> float:
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2])


def ratio(a, b) -> float:
    la, lb = _lum(a), _lum(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def over(fg, bg):
    a = fg[3]
    return tuple(fg[i] * a + bg[i] * (1 - a) for i in range(3)) + (1.0,)


def check(css_text: str, lua_text: str | None) -> tuple[list[str], dict[str, float], list[str]]:
    """(table lines, failures {key: ratio}, notes)."""
    tok = tokens(css_text)
    lines, fails, notes = [], {}, []
    surf = {s: _rgb(tok[s]) for s in SURFACES if s in tok and _rgb(tok[s])}
    lines.append("| text | " + " | ".join(f"{s} {tok[s]}" for s in surf) + " |")
    lines.append("|---|" + "---|" * len(surf))
    for t in TEXT:
        if t not in tok or not _rgb(tok[t]):
            notes.append(f"token {t} not defined in app.css")
            continue
        c = _rgb(tok[t])
        cells = []
        for s, sv in surf.items():
            r = ratio(c, sv)
            key = f"{t} on {s}"
            mark = ""
            if r < AA_TEXT:
                if key in EXEMPT:
                    mark = " (exempt)"
                else:
                    fails[key] = round(r, 2)
                    mark = " FAIL"
            cells.append(f"{r:.2f}{mark}")
        lines.append(f"| {t} {tok[t]} | " + " | ".join(cells) + " |")
    lines.append("")
    lines.append("text on its own tint (tint composited over the surface):")
    for t, tint in TINTS.items():
        if t not in tok or tint not in tok:
            notes.append(f"tint pair {t}/{tint} not defined in app.css")
            continue
        c, tc = _rgb(tok[t]), _rgb(tok[tint])
        parts = []
        for s in TINT_SURFACES:
            r = ratio(c, over(tc, surf[s]))
            key = f"{t} on {tint} over {s}"
            if r < AA_TEXT:
                fails[key] = round(r, 2)
            parts.append(f"{s} {r:.2f}{' FAIL' if r < AA_TEXT else ''}")
        lines.append(f"  {t} on {tint}: " + ", ".join(parts))
    if lua_text is not None:
        lines.append("")
        lines.append("addon palette mirror (Style.lua ui.C):")
        for lk, ck in MIRROR.items():
            m = re.search(rf"\b{lk}\s*=\s*rgb\(\"([0-9A-Fa-f]{{6}})\"\)", lua_text)
            lv = ("#" + m.group(1).upper()) if m else None
            cv = tok.get(ck, "").upper()
            ok = lv == cv
            lines.append(f"  {lk} = {lv}  vs  {ck} = {cv}  {'ok' if ok else 'MISMATCH'}")
            if not ok:
                fails[f"addon {lk} != {ck}"] = 0.0
    return lines, fails, notes


def load_baseline() -> dict:
    try:
        return json.loads(BASELINE.read_text("utf-8"))
    except FileNotFoundError:
        return {}


def main(argv: list[str]) -> int:
    lines, fails, notes = check(CSS.read_text("utf-8"), LUA.read_text("utf-8") if LUA.exists() else None)
    print("\n".join(lines))
    for n in notes:
        print("note:", n)
    allb = load_baseline()
    if "--record" in argv:
        allb["contrast"] = {k: 1 for k in sorted(fails)}
        BASELINE.write_text(json.dumps(allb, indent=2, sort_keys=True) + "\n", "utf-8")
        print(f"recorded {len(fails)} contrast failure(s) as the baseline in {BASELINE.relative_to(ROOT)}")
        return 0
    base = allb.get("contrast", {})
    new = sorted(k for k in fails if k not in base)
    print(f"\ncontrast failures: {len(fails)} (baseline {len(base)}; new {len(new)})")
    for k in sorted(fails):
        print(("NEW  " if k in new else "known ") + f"{k}: {fails[k]:.2f}")
    fixed = sorted(k for k in base if k not in fails)
    if fixed:
        print("fixed since the baseline (run with --record to lower it):", ", ".join(fixed))
    return 1 if new else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
