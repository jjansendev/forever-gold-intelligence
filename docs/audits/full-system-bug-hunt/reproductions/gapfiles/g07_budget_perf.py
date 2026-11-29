"""crafting/budget.plan cost with many recipes and a large budget (vendor materials: no DB reads)."""
import sys, time
sys.path.insert(0, "/home/claude/bughunt/src/core")
from goldintel.crafting import budget
class Repo:
    def query(self, *a): raise RuntimeError("no recipe db")
def recipe(i):
    return {"recipe_id": i, "name": f"r{i}", "profession": "Tailoring", "complete": True, "profit": 50 + i % 7,
            "outputs": [{"item_id": 100000 + i, "net": 600 + i % 13, "expected_qty": 1}], "checks": [],
            "reagents": [{"item_id": 1000 + (i * 3 + j) % 50, "quantity": 2, "method": "vendor", "unit_cost": 40 + j}
                         for j in range(3)],
            "liquidity_units_per_day": 500.0, "material_cost": 250, "roi": 0.2}
for n in (50, 200):
    ranked = [recipe(i) for i in range(n)]
    t = time.perf_counter()
    out = budget.plan(Repo(), None, "m", 0, ranked, budget=50_000_000, max_share=1.0, sell_days=7)
    print(f"{n} recipes: {time.perf_counter()-t:6.2f} s, crafts planned {sum(c['crafts'] for c in out['crafts'])}")
