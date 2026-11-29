"""GAP: advisor grounding check accepts invented round amounts because ANY number in the tool results
(counts, days, item ids, limits) 'grounds' them within a whole gold / whole silver."""
import sys
sys.path.insert(0, "/home/claude/bughunt/src/core")
from goldintel.advisor.advisor import ground, render_amounts, tool_numbers
# a tool result with no money near these amounts: just counts, days and an item id
results = [{"opportunities": [], "evaluated": 412, "days_of_history": 30, "item_key": "14047", "limit": 5, "item_id": 14047}]
text = ("Buy Runecloth at 1g and sell at 2g for 1g profit each. Thorium is 5s cheaper. "
        "Expect 15g a day.")
print(ground(text, results))
print(render_amounts(text, tool_numbers(results)))
