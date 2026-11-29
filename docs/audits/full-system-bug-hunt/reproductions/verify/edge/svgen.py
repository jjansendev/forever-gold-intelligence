"""Build SavedVariables text in WoW's format from a Python dict (for synthetic imports)."""
import copy, math
from common import *
from goldintel.companion.svparser import parse_saved_variables
FIX = "/home/claude/bughunt/src/core/tests/fixtures/GoldIntel_sample.lua"
def _k(k):
    if isinstance(k, bool): return f"[{'true' if k else 'false'}]"
    if isinstance(k, int): return f"[{k}]"
    if isinstance(k, float): return f"[{k!r}]"
    return '["' + str(k).replace("\\", "\\\\").replace('"', '\\"') + '"]'
def _v(v, ind=1):
    if v is None: return "nil"
    if isinstance(v, bool): return "true" if v else "false"
    if isinstance(v, int): return str(v)
    if isinstance(v, float):
        if math.isinf(v): return "1e999" if v > 0 else "-1e999"
        if math.isnan(v): return "0/0"
        return repr(v)
    if isinstance(v, str): return '"' + v.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'
    if isinstance(v, list):
        return "{\n" + "".join("\t" * ind + _v(x, ind + 1) + ", -- [%d]\n" % (i + 1) for i, x in enumerate(v)) + "\t" * (ind - 1) + "}"
    if isinstance(v, dict):
        return "{\n" + "".join("\t" * ind + _k(k) + " = " + _v(x, ind + 1) + ",\n" for k, x in v.items()) + "\t" * (ind - 1) + "}"
    raise TypeError(type(v))
def dump(db, name="GoldIntelDB"):
    return (f"\n{name} = " + _v(db) + "\n").encode()
def base():
    db = parse_saved_variables(open(FIX, "rb").read())["GoldIntelDB"]
    db = copy.deepcopy(db)
    db["schema"] = 2; db["accountKey"] = "6b0735b2-1a2b"; db["savedAt"] = 1795010000
    return db
