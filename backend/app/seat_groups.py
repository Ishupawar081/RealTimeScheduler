"""Spatial seat grouping for TeamSync "nearby seats" (pure functions, no database).

Seats live on an integer (row, col) grid; aisles are real gaps in the column coordinate, so they break adjacency.
Two free seats are adjacent when they are king-move neighbours (adjacency=8) or orthogonal neighbours (adjacency=4).

find_group(free, k):
  1. Build the adjacency graph G over FREE seats only.                       O(F^2) (F = free seats, <= a few hundred)
  2. Connected components by BFS; a seed whose component has < k seats cannot host the team.   O(F + E)
  3. From every viable seed grow a group best-first: repeatedly add the frontier seat (graph neighbour of the
     group) closest to the group's current centroid. Growth only follows graph edges, so the result is always
     a CONNECTED set of k seats (every member sits next to at least one teammate); centroid-greedy keeps it
     compact (a 2x2 block beats a 1x4 line).                                 O(F * k * F) worst case
  4. Score = (sum of pairwise euclidean distances, bounding-box area, seed position); the minimum wins, so the
     result is deterministic.
If no connected group exists and `max_distance` is given (mode "nearby"), fall back to the k seats nearest to each
seed and accept the best set whose largest pairwise distance <= max_distance (seats close but not touching).
"""
from collections import deque
from itertools import combinations
from math import dist


def adjacent(a, b, adjacency=8) -> bool:
    dr, dc = abs(a[1] - b[1]), abs(a[2] - b[2])
    if adjacency == 4:
        return dr + dc == 1
    return max(dr, dc) == 1


def build_graph(free, adjacency=8):
    """free: list of (id, row, col). Returns {id: [neighbour ids]}."""
    g = {s[0]: [] for s in free}
    for i, a in enumerate(free):
        for b in free[i + 1:]:
            if adjacent(a, b, adjacency):
                g[a[0]].append(b[0])
                g[b[0]].append(a[0])
    return g


def components(g) -> dict:
    """seat id -> component id (BFS)."""
    comp, cid = {}, 0
    for start in sorted(g):
        if start in comp:
            continue
        q = deque([start])
        comp[start] = cid
        while q:
            u = q.popleft()
            for v in g[u]:
                if v not in comp:
                    comp[v] = cid
                    q.append(v)
        cid += 1
    return comp


def _score(ids, pos):
    pts = [pos[i] for i in ids]
    pair = sum(dist(a, b) for a, b in combinations(pts, 2))
    rows, cols = [p[0] for p in pts], [p[1] for p in pts]
    area = (max(rows) - min(rows) + 1) * (max(cols) - min(cols) + 1)
    return round(pair, 6), area


def _grow(seed, k, g, pos):
    chosen, chosen_set = [seed], {seed}
    frontier = set(g[seed])
    while len(chosen) < k and frontier:
        cy = sum(pos[i][0] for i in chosen) / len(chosen)
        cx = sum(pos[i][1] for i in chosen) / len(chosen)
        nxt = min(frontier, key=lambda i: (dist((cy, cx), pos[i]), pos[i]))
        chosen.append(nxt)
        chosen_set.add(nxt)
        frontier.discard(nxt)
        frontier |= {v for v in g[nxt] if v not in chosen_set}
    return chosen if len(chosen) == k else None


def find_group(free, k, adjacency=8, max_distance=None):
    """Returns dict(ids=[...], mode='adjacent'|'nearby', score=..., largest_component=n) or dict(ids=None, ...)."""
    pos = {s[0]: (s[1], s[2]) for s in free}
    g = build_graph(free, adjacency)
    comp = components(g)
    sizes = {}
    for c in comp.values():
        sizes[c] = sizes.get(c, 0) + 1
    largest = max(sizes.values(), default=0)
    if k <= 0:
        return {"ids": [], "mode": "adjacent", "score": (0, 0), "largest_component": largest}
    best = None
    for seed in sorted(pos, key=lambda i: pos[i]):
        if sizes[comp[seed]] < k:
            continue
        grp = _grow(seed, k, g, pos)
        if grp:
            key = (_score(grp, pos), pos[seed])
            if best is None or key < best[0]:
                best = (key, grp)
    if best:
        return {"ids": best[1], "mode": "adjacent", "score": best[0][0], "largest_component": largest}
    if max_distance is not None and len(pos) >= k:
        for seed in sorted(pos, key=lambda i: pos[i]):
            near = sorted(pos, key=lambda i: (dist(pos[seed], pos[i]), pos[i]))[:k]
            spread = max((dist(pos[a], pos[b]) for a, b in combinations(near, 2)), default=0)
            if spread <= max_distance:
                key = (_score(near, pos), pos[seed])
                if best is None or key < best[0]:
                    best = (key, near)
        if best:
            return {"ids": best[1], "mode": "nearby", "score": best[0][0], "largest_component": largest}
    return {"ids": None, "mode": None, "score": None, "largest_component": largest}


def validate_group(ids, free, adjacency=8, max_distance=None):
    """Checks a hand-picked set: all free, and connected (or within max_distance when given). Returns mode or raises."""
    pos = {s[0]: (s[1], s[2]) for s in free}
    if any(i not in pos for i in ids):
        raise ValueError("one of the chosen seats is not free")
    sub = [s for s in free if s[0] in set(ids)]
    g = build_graph(sub, adjacency)
    if len(ids) != len(set(ids)):
        raise ValueError("a seat was chosen twice")
    if len(set(components(g).values())) <= 1:
        return "adjacent"
    if max_distance is not None and max(dist(pos[a], pos[b]) for a, b in combinations(ids, 2)) <= max_distance:
        return "nearby"
    raise ValueError("the chosen seats are not next to each other")
