"""memsize.approx_size accuracy / cost on shapes the memo actually holds."""
import sys, json, time, random
sys.path.insert(0, "/home/claude/bughunt/src/core")
from goldintel.memsize import approx_size
random.seed(1)
def case(name, o):
    t=time.perf_counter(); a=approx_size(o); dt=(time.perf_counter()-t)*1000
    real=len(json.dumps(o, separators=(",",":")))
    print(f"{name:42s} approx={a:>10,} json={real:>10,} ratio={a/real:5.2f} cost={dt:7.1f} ms")
# a list whose rows grow along the list (e.g. sorted by richness) - stride sampling
case("70 small rows then 10 huge rows", [{"a":1}]*70 + [{"t":"x"*100_000}]*10)
case("dict of 20k item rows (not sampled)", {str(i): {"name":"Item %d"%i,"v":i,"h":[1,2,3]} for i in range(20000)})
case("floats", [random.random()*1e6 for _ in range(1000)])
case("long strings with quotes/unicode", ["é\"\\"*1000]*10)
