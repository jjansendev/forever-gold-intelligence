"""Rough in-memory / JSON size of a result, for byte-bounded caches (GI-051). Long lists and big dicts are
sampled, so it costs about a millisecond even on a 30 MB response.

GB-189: the sample is spread over the WHOLE list or dict (first and last element included); it used to be a
stride that stopped short of the tail and never sampled dicts. A list or dict that appears more than once in
the result (crafting's rows are shared between its lists, GB-047) is counted once, as it is kept once in
memory: the elements of a sampled list count as accounted for, so a later list holding the same rows adds
only what it doesn't share."""
from __future__ import annotations

SAMPLE = 32          # elements measured in a long list or dict
LONG = 64            # longer than this: sampled


def approx_size(o, _depth: int = 0) -> int:
    """Approximate size of `o` as kept in memory, on the JSON scale (bytes): a list or dict that appears in
    several containers is counted once (an element repeated inside one list counts each time, as in JSON)."""
    return _size(o, {}, {})


def _spread(n: int) -> list[int]:
    return [i * (n - 1) // (SAMPLE - 1) for i in range(SAMPLE)]


def _elem(v, owner: int, seen: dict, sizes: dict) -> int:
    """Size of an element of the container `owner`: 0 when another container already holds it."""
    if isinstance(v, (dict, list, tuple)):
        o = seen.get(id(v))
        if o is not None and o != owner:
            return 0
        if id(v) in sizes:
            return sizes[id(v)]
        seen[id(v)] = owner
    return _size(v, seen, sizes)


def _size(o, seen: dict, sizes: dict) -> int:
    if isinstance(o, (dict, list, tuple)):
        if id(o) in sizes:
            return sizes[id(o)]
        me = id(o)
        if isinstance(o, dict):
            n = len(o)
            keys = sum(len(str(k)) + 4 for k in o)
            if n <= LONG:
                out = 2 + keys + sum(_elem(v, me, seen, sizes) for v in o.values())
            else:
                vals = list(o.values())
                part = sum(_elem(vals[i], me, seen, sizes) for i in _spread(n))
                for v in vals:                   # the rest is accounted for by the estimate
                    seen.setdefault(id(v), me)
                out = 2 + keys + int(part * n / SAMPLE)
        else:
            n = len(o)
            if n <= LONG:
                out = 2 + sum(_elem(v, me, seen, sizes) + 1 for v in o)
            else:
                part = sum(_elem(o[i], me, seen, sizes) + 1 for i in _spread(n))
                for v in o:
                    seen.setdefault(id(v), me)
                out = 2 + int(part * n / SAMPLE)
        sizes[me] = out
        return out
    if isinstance(o, str):
        return len(o) + 2
    return 8
