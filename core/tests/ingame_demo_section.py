"""The example in-game section of docs/INGAME_TABS.md (test-only; the harness pairs it with
tools/addon_test/tabs/TabDemo.lua). A real section is the same shape in companion/ingame/<name>.py."""
NAME = "demo"
VERSION = 1
BUDGET = 4096
LIMIT = 3


def build(ctx):
    houses = {}
    for kind in sorted(ctx.houses):
        rows = [{"id": f"demo:{kind}:{i}", "item": 2588 + i, "n": f"Demo item {i}", "p": 1000 * i, "u": i, "b": 100,
                 **ctx.trust({"conf": 0.2 * i, "age": 600 * i, "basis": "live" if i % 2 else "median",
                              "flags": ["thin"] if i == 2 else []})}
                for i in range(1, 6)]
        houses[kind] = ctx.cap(rows, LIMIT)
    return {"houses": houses}
