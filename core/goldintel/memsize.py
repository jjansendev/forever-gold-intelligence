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
    """Approximate size of `o` as kept in memory, on the JSON scale (bytes): a list or dict that appears
    several times is counted once."""
    return _size(o, set())


def _spread(n: int) -> list[int]:
    return [i * (n - 1) // (SAMPLE - 1) for i in range(SAMPLE)]


def _size(o, seen: set) -> int:
    if isinstance(o, (dict, list, tuple)):
        if id(o) in seen:
            return 0
        seen.add(id(o))
        if isinstance(o, dict):
            n = len(o)
            keys = sum(len(str(k)) + 4 for k in o)
            if n <= LONG:
                return 2 + keys + sum(_size(v, seen) for v in o.values())
            vals = list(o.values())
            part = sum(_size(vals[i], seen) for i in _spread(n))
            seen.update(map(id, vals))
            return 2 + keys + int(part * n / SAMPLE)
        n = len(o)
        if n <= LONG:
            return 2 + sum(_size(v, seen) + 1 for v in o)
        part = sum(_size(o[i], seen) + 1 for i in _spread(n))
        seen.update(map(id, o))
        return 2 + int(part * n / SAMPLE)
    if isinstance(o, str):
        return len(o) + 2
    return 8
