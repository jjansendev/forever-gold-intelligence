"""Items that quests ask for, from QuestieDB's Forever quest data.

Source: QuestieDB (github.com/Questie/QuestieDB), data/Forever/foreverQuestDB.lua: the Classic Era
quest database adapted for WoW: Forever 1.60.1 by the Questie team. Downloaded by this app on your
machine and parsed locally; nothing is redistributed. QuestieDB's licensing: see its LICENSE.md
(GPLv3 terms, with an all-rights-reserved caveat for historic contributions).

What we keep per quest and item: the quest's name and level, which faction can take it (from the
race mask), whether it repeats, and the objectives text (it usually says how many: "Bring 10
Linen Cloth..."). Forever's data is Era's with converted coordinates, so a quest Forever changed
may be listed as it was in Era. Shown as "quest data (QuestieDB)", never as observed demand.
"""
from __future__ import annotations

import logging
import re
from typing import Callable

from ..db.repository import SQLiteRepository, now_ms
from .http import HttpClient, HttpError

log = logging.getLogger("goldintel.questdb")
URL = "https://raw.githubusercontent.com/Questie/QuestieDB/master/data/Forever/foreverQuestDB.lua"
SETTING = "questdb_sync"
REFRESH_MS = 7 * 24 * 3_600_000
RETRY_MS = 6 * 3_600_000
ATTRIBUTION = "QuestieDB (Questie team), Forever quest data"

ALLIANCE_RACES = 1 | 4 | 8 | 64          # Human, Dwarf, Night Elf, Gnome
HORDE_RACES = 2 | 16 | 32 | 128          # Orc, Undead, Tauren, Troll

# quest row fields (QuestieDB.questKeys, 1-based)
Q_NAME, Q_REQ_LEVEL, Q_LEVEL, Q_RACES, Q_TEXT, Q_OBJECTIVES, Q_SOURCE_ITEMS, Q_SPECIAL = 1, 4, 5, 6, 8, 10, 21, 24


# ── a small reader for Lua table literals ───────────────────────────────────
_TOKEN = re.compile(r"""\s*(?:(?P<str>"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')|(?P<num>-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)
                        |(?P<word>[A-Za-z_]\w*)|(?P<sym>[{}\[\]=,;]))""", re.X | re.S)
_ESC = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", '"': '"', "'": "'"}


def _unescape(s: str) -> str:
    return re.sub(r"\\(\d{1,3}|.)", lambda m: chr(int(m.group(1))) if m.group(1).isdigit()
                  else _ESC.get(m.group(1), m.group(1)), s[1:-1])


class _Reader:
    def __init__(self, text: str) -> None:
        self.toks = []
        pos, n = 0, len(text)
        while pos < n:
            m = _TOKEN.match(text, pos)
            if not m:
                if text[pos:].strip() == "":
                    break
                raise ValueError(f"unexpected text at {pos}: {text[pos:pos + 30]!r}")
            pos = m.end()
            kind = m.lastgroup
            self.toks.append((kind, m.group(kind)))
        self.i = 0

    def peek(self):
        return self.toks[self.i] if self.i < len(self.toks) else (None, None)

    def take(self, sym: str | None = None):
        t = self.peek()
        if sym is not None and t[1] != sym:
            raise ValueError(f"expected {sym!r}, got {t[1]!r}")
        self.i += 1
        return t

    def value(self):
        kind, v = self.take()
        if kind == "str":
            return _unescape(v)
        if kind == "num":
            return float(v) if any(c in v for c in ".eE") else int(v)
        if kind == "word":
            return {"nil": None, "true": True, "false": False}.get(v, v)
        if v == "{":
            return self.table()
        raise ValueError(f"unexpected {v!r}")

    def table(self):
        arr, keyed = [], {}
        while self.peek()[1] != "}":
            kind, v = self.peek()
            if v == "[":
                self.take()
                k = self.value()
                self.take("]")
                self.take("=")
                keyed[k] = self.value()
            elif kind == "word" and self.toks[self.i + 1][1] == "=":
                self.take()
                self.take("=")
                keyed[v] = self.value()
            else:
                arr.append(self.value())
            if self.peek()[1] in (",", ";"):
                self.take()
        self.take("}")
        if keyed:
            for i, x in enumerate(arr, 1):
                keyed.setdefault(i, x)
            return keyed
        return arr


def parse_lua_table(text: str):
    r = _Reader(text)
    return r.value()


def _field(row, i):
    if isinstance(row, dict):
        return row.get(i)
    return row[i - 1] if len(row) >= i else None


def _side(mask) -> str:
    if not isinstance(mask, int) or mask <= 0:
        return "both"
    m = mask & 0xFF
    a, h = bool(m & ALLIANCE_RACES), bool(m & HORDE_RACES)
    return "alliance" if a and not h else "horde" if h and not a else "both"


def quest_items(text: str) -> list[tuple]:
    """(item_id, quest_id, name, quest_level, min_level, side, repeatable, objective_text) for every
    item a quest asks you to bring or needs in your bags. `text` is the foreverQuestDB.lua file."""
    m = re.search(r"questData\s*=\s*\[(=*)\[\s*return\s*(\{.*\})\s*\]\1\]", text, re.S)
    if not m:
        raise ValueError("questData not found")
    data = parse_lua_table(m.group(2))
    out = []
    for qid, row in (data.items() if isinstance(data, dict) else enumerate(data, 1)):
        if not row or not isinstance(qid, int):
            continue
        objs = _field(row, Q_OBJECTIVES) or []
        items = []
        item_objs = _field(objs, 3) if objs else None
        for o in item_objs or []:
            iid = o[0] if isinstance(o, list) and o else (o.get(1) if isinstance(o, dict) else None)
            if isinstance(iid, int):
                items.append(iid)
        for iid in _field(row, Q_SOURCE_ITEMS) or []:
            if isinstance(iid, int):
                items.append(iid)
        if not items:
            continue
        text_ = " ".join(x for x in (_field(row, Q_TEXT) or []) if isinstance(x, str)).strip()
        special = _field(row, Q_SPECIAL)
        rep = 1 if isinstance(special, int) and special & 1 else 0
        for iid in dict.fromkeys(items):
            out.append((iid, qid, _field(row, Q_NAME), _field(row, Q_LEVEL), _field(row, Q_REQ_LEVEL),
                        _side(_field(row, Q_RACES)), rep, text_[:400] or None))
    return out


def save(repo: SQLiteRepository, rows: list[tuple]) -> int:
    repo.conn.execute("DELETE FROM quest_item")
    repo.conn.executemany("INSERT OR IGNORE INTO quest_item VALUES (?,?,?,?,?,?,?,?)", rows)
    repo.commit()
    return len(rows)


def run_sync(db_path: str, *, http: HttpClient | None = None, clock: Callable[[], int] = now_ms,
             force: bool = False) -> dict:
    """Download and parse the quest data, at most weekly (every 6 h after a failure)."""
    repo = SQLiteRepository(db_path)
    st = repo.get_setting(SETTING) or {}
    try:
        wait = REFRESH_MS if st.get("state") == "complete" else RETRY_MS
        if not force and st.get("last_run_at") and clock() - st["last_run_at"] < wait:
            return st
        st["last_run_at"] = clock()
        http = http or HttpClient(timeout=120, retries=1, max_wait_s=30)
        body = http.get(URL).body.decode("utf-8", "replace")
        rows = quest_items(body)
        n = save(repo, rows)
        st.update(state="complete", finished_at=clock(), rows=n, quests=len({r[1] for r in rows}),
                  items=len({r[0] for r in rows}), message=None, source=ATTRIBUTION)
        log.info("quest data: %s quest items from %s quests", n, st["quests"])
    except (HttpError, OSError, ValueError, IndexError) as e:
        st.update(state="waiting", message=f"quest data unavailable ({e})")
        log.warning("quest data sync failed: %s", e)
    finally:
        repo.set_setting(SETTING, st)
        repo.close()
    return st


def count_needed(text: str | None, name: str | None) -> int | None:
    """How many of `name` the objectives text asks for ("Bring 10 Linen Cloth ..."), if it says."""
    if not text or not name:
        return None
    base = re.escape(name.rstrip("s"))
    m = re.search(rf"\b(\d{{1,3}})\s+(?:\w+\s+){{0,2}}?{base}", text, re.I)
    return int(m.group(1)) if m else None


def uses(repo: SQLiteRepository, item_ids, names: dict[int, str | None] | None = None) -> dict[int, dict]:
    """Per item: how many quests ask for it, by faction, levels and a few examples."""
    ids = sorted({int(i) for i in item_ids})
    out: dict[int, dict] = {}
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        for r in repo.query(f"SELECT * FROM quest_item WHERE item_id IN ({','.join('?' * len(chunk))}) "
                            "ORDER BY quest_level", chunk):
            u = out.setdefault(r["item_id"], {"quests": 0, "alliance": 0, "horde": 0, "both": 0, "repeatable": 0,
                                              "min_level": None, "max_level": None, "examples": [],
                                              "source": ATTRIBUTION})
            u["quests"] += 1
            u[r["side"]] += 1
            u["repeatable"] += r["repeatable"]
            lv = r["quest_level"]
            if isinstance(lv, int) and lv > 0:
                u["min_level"] = lv if u["min_level"] is None else min(u["min_level"], lv)
                u["max_level"] = lv if u["max_level"] is None else max(u["max_level"], lv)
            if len(u["examples"]) < 5:
                u["examples"].append({"quest_id": r["quest_id"], "name": r["name"], "level": lv, "side": r["side"],
                                      "count": count_needed(r["objective_text"], (names or {}).get(r["item_id"])),
                                      "repeatable": bool(r["repeatable"])})
    return out


def favours(u: dict | None, faction: str | None) -> bool:
    """Quests on this faction's side ask for the item (its own faction or both)."""
    if not u or faction not in ("alliance", "horde"):
        return bool(u)
    return u[faction] + u["both"] > 0


class QuestDataWorker:
    """Checks daily; downloads weekly (run_sync decides)."""

    def __init__(self, db_path: str, every_s: float = 24 * 3600, first_delay_s: float = 90) -> None:
        self.db_path, self.every_s, self.first_delay_s = db_path, every_s, first_delay_s
        self._wake = __import__("threading").Event()
        self._force = False

    def trigger(self) -> None:
        self._force = True
        self._wake.set()

    def start(self):
        import threading

        def loop() -> None:
            self._wake.wait(self.first_delay_s)
            while True:
                self._wake.clear()
                force, self._force = self._force, False
                try:
                    run_sync(self.db_path, force=force)
                except Exception as e:  # noqa: BLE001 - never kill the server
                    log.error("quest data sync failed: %s", e)
                self._wake.wait(self.every_s)

        t = threading.Thread(target=loop, name="goldintel-questdb", daemon=True)
        t.start()
        return t
