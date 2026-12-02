"""Interval overlap detection.

Build: O(n log n) (sort + merge). Query: O(log n) via binary search on merged,
disjoint, sorted intervals (half-open [start, end))."""
from bisect import bisect_left


class IntervalIndex:
    def __init__(self, intervals=()):
        merged = []
        for s, e in sorted(intervals):
            if merged and s <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], e)
            else:
                merged.append([s, e])
        self._starts = [m[0] for m in merged]
        self._ends = [m[1] for m in merged]

    def overlaps(self, start, end) -> bool:
        # rightmost merged interval starting before `end`; ends are increasing
        i = bisect_left(self._starts, end) - 1
        return i >= 0 and self._ends[i] > start
