"""Generate the per-file tables for 01_REPOSITORY_INVENTORY.md and AUDIT_PROGRESS.md from the snapshot."""
import ast, json, re
from pathlib import Path
SRC = Path("/home/claude/bughunt/src")
W = Path("/home/claude/bughunt/work/inventory")
files = [l.split("\t") for l in (W/"files.tsv").read_text().splitlines()]
testmap = json.loads((W/"testmap.json").read_text())
EXT = {".py": "Python", ".lua": "Lua", ".js": "JavaScript", ".css": "CSS", ".html": "HTML", ".md": "Markdown",
       ".sql": "SQL", ".toc": "WoW TOC", ".xml": "XML", ".yml": "YAML", ".yaml": "YAML", ".toml": "TOML",
       ".swift": "Swift", ".sh": "Bash", ".command": "Bash", ".iss": "Inno Setup", ".json": "JSON", ".gz": "gzip (JSON)",
       ".png": "PNG", ".ico": "ICO", ".txt": "text", ".in": "text"}
def lang(p):
    n = Path(p).name
    if n == "Dockerfile": return "Dockerfile"
    if n.startswith("."): return "config"
    return EXT.get(Path(p).suffix, "text")
MANUAL = {
 ".dockerignore": "Docker build-context exclusions (hosted mode)", ".env.example": "Template of environment variables (secrets, provider, DB path)",
 ".gitignore": "Git ignore list", "Dockerfile": "Hosted-mode container image (Railway/Render)", "README.md": "Project overview",
 "render.yaml": "Render Blueprint for hosted mode", "ruff.toml": "ruff lint config (rule set F)", "start-mac.command": "Mac source-checkout launcher (venv-free, starts server)",
 ".github/workflows/ci.yml": "CI: pytest (3.11/3.12), luarun on Lua 5.1 + 5.4-emulation, ruff, mypy ratchet, version, API docs",
 ".github/workflows/windows-installer.yml": "Windows release: CI gate, release_decide, PyInstaller, self-test, Inno Setup, signing, checksum",
 "addon/GoldIntel/GoldIntel.toc": "Addon manifest: Interface 16001, SavedVariables, load order of 31 Lua files",
 "addon/GoldIntel/Bindings.xml": "Key bindings: Next/Post/Cancel/Buy/Search/Sniper (one press = one request)",
 "addon/GoldIntel/README.md": "Addon readme", "core/mypy-baseline.txt": "mypy ratchet baseline (358 errors)",
 "core/pyproject.toml": "Package metadata (stdlib-only), pytest + mypy config",
 "core/goldintel/db/schema.sql": "SQLite schema: 71 tables, 17 extra indexes (baseline v6)",
 "core/goldintel/data/recipes.json.gz": "Bundled recipe/item catalogue snapshot (offline first run)",
 "core/goldintel/data/recipes.meta.json": "Provenance of the bundled catalogue", "core/goldintel/guides/library.json": "Gold-guide library content",
 "core/tests/fixtures/GoldIntel_sample.lua": "Sample SavedVariables fixture for importer tests",
 "data-repo/.github/workflows/snapshot.yml": "Data repo Action: hourly Blizzard snapshots + recipes, force-pushed to `data` branch",
 "data-repo/.gitignore": "Data repo ignore list", "data-repo/README.md": "Data repo readme",
 "macos/icon.png": "Mac app icon", "macos/GoldIntelApp.swift": "Native macOS window (AppKit+WebKit) around the dashboard",
 "macos/app-launcher.sh": "Mac .app launcher script", "macos/install.command": "Mac installer (app bundle, LaunchAgent, addon copy)",
 "macos/uninstall.command": "Mac uninstaller", "windows/icon.ico": "Windows icon", "windows/installer.iss": "Inno Setup installer script",
 "windows/release_decide.sh": "Decides Windows release number/tag (TOC + patch)", "windows/requirements-build.in": "Pinned build tools: pyinstaller 6.16.0, pytest 8.4.2",
 "windows/requirements-build.txt": "Hash-lock placeholder: NOT GENERATED (no hashes)", "windows/goldintel_win.py": "Windows launcher: tray/app window, addon install/update, service, self-test, updater",
 "web/index.html": "Dashboard shell: nav (31 links), top bar, view section", "web/app.css": "Dashboard styles", "web/app.js": "Dashboard SPA: 32 views, 148 /api/ call sites",
 "tools/luarun.py": "ctypes Lua runner: syntax + 5.1 lint + offline addon tests", "tools/check_version.py": "Checks one version (TOC) everywhere",
 "tools/gen_api_docs.py": "Generates/checks docs/API.md route table", "tools/lock_build_deps.py": "Generates hash-locked Windows build deps",
 "tools/mypy_ratchet.py": "mypy ratchet against baseline", "tools/addon_test/run.lua": "Lua test driver: mock + TOC-order boot per test",
 "tools/addon_test/mock_wow.lua": "WoW API mock (frames, events, C_AuctionHouse, mail, tooltips, map)", "tools/addon_test/compat51.lua": "Lua 5.1 emulation on 5.4",
 "tools/addon_test/tabharness.lua": "Harness that runs the in-game tabs against app-built sections (pytest)", "tools/addon_test/tabs/TabDemo.lua": "Demo in-game tab (test-only)",
}
def role(p):
    if p in MANUAL: return MANUAL[p]
    f = SRC / p
    if p.endswith(".py"):
        try:
            d = ast.get_docstring(ast.parse(f.read_text()))
        except SyntaxError:
            d = None
        if d:
            s = " ".join(d.split("\n\n")[0].split())
            first = re.split(r"(?<=[.;])\s", s)[0]
            if first.endswith(":") or len(first) < 25: first = s
            return (first[:160] + ("…" if len(first) > 160 else "")).replace("|", "/")
        if f.stat().st_size == 0: return "package marker (empty)"
        return "(no docstring)"
    if p.endswith(".md"): 
        for l in f.read_text().splitlines():
            if l.startswith("#"): return "Doc: " + l.lstrip("# ").strip()[:120]
    if p.endswith(".lua") or p.endswith(".js"):
        for l in f.read_text().splitlines()[:6]:
            l = l.strip()
            if l.startswith("--") or l.startswith("//") or l.startswith("/*"):
                return l.lstrip("-/* ").strip()[:150].replace("|", "/")
    if p.startswith("tools/addon_test/test_"): return "Lua tests: " + Path(p).stem[5:].replace("_", " ")
    return ""
CORE_OWN = [
 (r"api/(httpguard|remote)\.py$|secrets_store\.py$|privacy\.py$|appupdate\.py$", "security"),
 (r"(db/|writer\.py$|userwrite\.py$|backup\.py$|recovery\.py$|maintenance\.py$|memsize\.py$)", "dbperf"),
 (r"(market/|crafting/|flipping/|farming/|ledger/|gear/|fees\.py$|posting\.py$|money\.py$|worth\.py$|inventory_health\.py$|cartcheck\.py$|markets\.py$)", "engine"),
 (r"(companion/|sources/|ingest/)", "integration"),
 (r".*", "companion"),
]
ADDCORE = set("Core Press Diagnostics Data Collectors Scanner Selling Sniper Mail Deposits Farming World Gear Professions Helpers Bounds AHButton".split())
ADDUI = set("Shell Style UI Tabs TabDeals TabCraft TabAuctions TabIntel AHPanel Options Extras RouteMap".split())
def owner(p):
    if p.startswith("core/goldintel/"):
        r = p[len("core/goldintel/"):]
        if r.startswith("data/") or r.endswith("library.json"): return "engine" if "library" in r else "integration"
        for rx, o in CORE_OWN:
            if re.search(rx, r): return o
    if p.startswith("addon/GoldIntel/"):
        n = Path(p).stem
        if n in ADDCORE: return "addoncore"
        if n in ADDUI or p.endswith((".toc", ".xml")): return "addonui"
        if n == "Tooltip": return "addoncore (data) + addonui (render)"
        if n == "GoldIntelData": return "integration"
        return "addonui"
    if p.startswith("web/"): return "companion"
    if p.startswith(("windows/", "macos/")) or p in ("Dockerfile", "render.yaml", ".env.example", ".dockerignore", "start-mac.command", ".github/workflows/windows-installer.yml"): return "security"
    if p.startswith("data-repo/.github") : return "security"
    if p.startswith("data-repo/"): return "integration"
    if p.startswith("core/tests/"):
        n = Path(p).name
        mods = testmap["py"].get(n, {}).get("mods", [])
        for m in mods:
            m = m.lstrip(".")
            if not m: continue
            return owner("core/goldintel/" + m.replace(".", "/") + ".py") + " (tests)"
        return "inventory (tests)"
    if p.startswith("tools/addon_test/"):
        n = Path(p).stem.replace("test_", "")
        ui = ("ahpanel", "shell", "tabs", "tab_auctions", "tabcraft", "tabdeals", "intel", "route", "confirm", "smallfix", "loadtime")
        return ("addonui" if n in ui else "addoncore") + " (tests)" if p.endswith(".lua") and "test_" in p else "inventory (test tooling)"
    if p.startswith("tools/"):
        return "dbperf" if re.search(r"make_(perf|sample)_db|bench_api", p) else "inventory (tooling)"
    if p.startswith("docs/") or p in ("README.md", "ruff.toml", ".gitignore", ".github/workflows/ci.yml", "core/pyproject.toml", "core/mypy-baseline.txt"): return "inventory"
    return "inventory"
def component(p):
    if p.startswith("addon/"): return "Addon"
    if p.startswith("core/goldintel/api"): return "Companion API"
    if p.startswith("core/goldintel/companion"): return "Companion integration"
    if p.startswith("core/goldintel/sources"): return "External sources"
    if p.startswith("core/goldintel/db"): return "Database"
    if p.startswith("core/goldintel/"):
        sub = p.split("/")[2]
        return {"market": "Engine: market", "crafting": "Engine: crafting", "flipping": "Engine: flipping", "farming": "Engine: farming",
                "ledger": "Engine: ledger", "gear": "Engine: gear", "advisor": "Advisor (LLM)", "ingest": "Ingest", "guides": "Guides",
                "data": "Bundled data"}.get(sub, "Companion core")
    if p.startswith("core/tests"): return "Python tests"
    if p.startswith("tools/addon_test"): return "Lua tests"
    if p.startswith("tools"): return "Dev tooling"
    if p.startswith("web"): return "Web dashboard"
    if p.startswith("windows"): return "Windows packaging"
    if p.startswith("macos") or p == "start-mac.command": return "Mac packaging"
    if p.startswith("data-repo"): return "Data-repo pipeline"
    if p.startswith("docs"): return "Docs"
    if p.startswith(".github"): return "CI"
    if p in ("Dockerfile", "render.yaml", ".dockerignore"): return "Hosted mode"
    return "Repo config"
rows = []
for n, p in files:
    rows.append({"path": p, "lines": int(n), "lang": lang(p), "component": component(p), "role": role(p), "owner": owner(p)})
json.dump(rows, open(W/"filerows.json", "w"), indent=1)
from collections import Counter
print(Counter(r["lang"] for r in rows)); print(Counter(r["owner"].split(" ")[0] for r in rows))
print(sum(r["lines"] for r in rows if r["lang"] in ("Python","Lua","JavaScript","SQL","Swift","Bash","CSS","HTML")))
