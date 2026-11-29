"""SVC misc: (a) my_items DE table has no Classic fallback; (b) capital_plan with an unknown strategy."""
from common import *
from goldintel.market.disenchant import DisenchantTable, table_for
p = sample()
repo = SQLiteRepository(p); svc = Services(repo)
print("disenchant_band rows:", repo.one("SELECT COUNT(*) n FROM disenchant_band")["n"])
print("my_items table truthy:", bool(DisenchantTable(repo)), "| table_for (finder/item page):", type(table_for(repo)).__name__)
info = {"class_id": 4, "quality": 2, "item_level": 25}
print("Classic value for a green ilvl25 armour:", bool(table_for(repo).value(info, lambda m: 1000)),
      "| my_items table value:", DisenchantTable(repo).value(info, lambda m: 1000) if DisenchantTable(repo) else None)
from goldintel.flipping.engine import CapitalRules
try:
    svc.capital_plan(MKT, "yolo", CapitalRules(bankroll=100000))
except Exception as e:
    print("capital_plan('yolo') ->", type(e).__name__, e)
