"""Rough in-memory / JSON size of a result, for byte-bounded caches (GI-051). Long lists are sampled,
so it costs microseconds even on a 30 MB response."""
from __future__ import annotations


def approx_size(o, _depth: int = 0) -> int:
    """Approximate JSON size (bytes) of `o`."""
    if isinstance(o, dict):
        return 2 + sum(len(str(k)) + 4 + approx_size(v, _depth + 1) for k, v in o.items())
    if isinstance(o, (list, tuple)):
        n = len(o)
        if n > 64:
            sample = o[:: max(1, n // 32)][:32]
            return 2 + int(sum(approx_size(v, _depth + 1) + 1 for v in sample) * n / len(sample))
        return 2 + sum(approx_size(v, _depth + 1) + 1 for v in o)
    if isinstance(o, str):
        return len(o) + 2
    return 8
