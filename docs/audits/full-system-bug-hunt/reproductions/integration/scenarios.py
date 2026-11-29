"""Synthetic SavedVariables round trips through the real importer (in-memory DBs). python3 -I scenarios.py"""
import sys
sys.path.insert(0, "/home/claude/bughunt/src/core")
from goldintel.companion.importer import import_export, mail_fingerprint
from goldintel.companion.svparser import parse_saved_variables
from goldintel.db.repository import SQLiteRepository

G = "Player-1-0000AAAA"

def sv(saved, key="acc-1", char="", extra=""):
    return f"""GoldIntelDB = {{
 ["schema"] = 2, ["accountKey"] = "{key}", ["savedAt"] = {saved},
 ["characters"] = {{ ["{G}"] = {{ ["info"] = {{ ["name"] = "Tess", ["guid"] = "{G}", ["faction"] = "alliance",
      ["region"] = "us", ["realm"] = "Forever", ["class"] = "MAGE", ["level"] = LEVEL }}, {char} }} }},
 {extra}
}}"""

def run(title, fn):
    print("==", title, "==")
    fn()

def sale(t, rt):
    return (f'{{ ["t"] = {t}, ["rt"] = {rt}, ["name"] = "Iron Ore", ["qty"] = 20, ["gross"] = 2000, ["cut"] = 100, '
            f'["deposit"] = 30, ["net"] = 1900, ["house"] = "Alliance Auction House", ["k"] = 1 }}')

def mail_jitter():
    # what t_mail_dupes.lua's first test leaves in the save: ONE mail, two records 2 s apart across a 10-min boundary
    t1 = 1795600199
    repo = SQLiteRepository()
    text = sv(1795700000, char=f'["sales"] = {{ {sale(t1, t1)}, {sale(t1 + 2, t1 + 3600)} }}').replace("LEVEL", "60")
    rep = import_export(repo, text.encode())
    n = repo.one("SELECT COUNT(*) n, SUM(gross) g FROM auction_mail WHERE kind='sale'")
    print("  auction_mail sale rows:", n["n"], "gross total:", n["g"], "(one real sale of 2000)")
    print("  fingerprints:", [r["fingerprint"] for r in repo.query("SELECT fingerprint FROM auction_mail")])

def cart_edit():
    repo = SQLiteRepository()
    add = lambda q: f'["cartAdd"] = {{ {{ ["k"] = "g1795600000123", ["id"] = 2772, ["q"] = {q}, ["max"] = 150, ["at"] = "alliance", ["g"] = "item" }} }},'
    import_export(repo, sv(1795600100, extra=add(5)).replace("LEVEL", "60").encode())
    print("  after save 1 (q=5):", [(c["k"], c["q"]) for c in repo.get_setting("cart")])
    # the game changes the quantity of the same in-game line (ns.cartAddLocal updates c.q of the existing key)
    import_export(repo, sv(1795600200, extra=add(40)).replace("LEVEL", "60").encode())
    print("  after save 2 (game now says q=40):", [(c["k"], c["q"]) for c in repo.get_setting("cart")])

def older_file_level():
    repo = SQLiteRepository()
    import_export(repo, sv(1795600200).replace("LEVEL", "60").encode())
    print("  newer save (level 60):", repo.one("SELECT level FROM character")["level"])
    rep = import_export(repo, sv(1795600100).replace("LEVEL", "52").encode())
    print("  then an OLDER save (level 52, savedAt earlier):", repo.one("SELECT level FROM character")["level"],
          " older_ignored:", rep.older_ignored, " ack:", rep.ack)

def reset_account():
    """The same WoW account after GoldIntelDB was reset (new accountKey): both keys stay in sv_ack."""
    repo = SQLiteRepository()
    import_export(repo, sv(1795600200, key="6b072ea0-0").replace("LEVEL", "60").encode())
    import_export(repo, sv(1795600300, key="6b0735b2-0").replace("LEVEL", "60").encode())
    from goldintel.companion.importer import ack_for_addon
    print("  ack for the addon:", ack_for_addon(repo))

run("one mail read twice with a 2 s arrival-estimate jitter across a 10-minute bucket", mail_jitter)
run("in-game cart line quantity edited after its first import", cart_edit)
run("older save imported after a newer one: character level", older_file_level)
run("account key regenerated", reset_account)
