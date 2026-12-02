"""Pure scheduling algorithms (no database). Used by the live allocator AND the simulator.

Pipeline for the combined policy:
  1. rank candidates (lexicographic or numeric priority, reproducible lottery)
  2. admit winners in rank order: first the reserved first-time quota, then the
     general pool. A candidate is admitted iff the bipartite matching of admitted
     candidates to slot capacity can be augmented (greedy over a transversal
     matroid => a lower-ranked student can never displace a higher-ranked one).
  3. assign admitted winners to slots by Min-Cost Max-Flow maximising preference score.
"""
import hashlib
import math
from collections import defaultdict, deque
from dataclasses import dataclass, field


@dataclass
class Candidate:
    student_id: int
    missed_prev: bool = False
    consecutive: int = 0
    total_failures: int = 0
    received_in_window: int = 0          # allocations inside the fairness window
    submitted_seq: int = 0               # arrival order (for FCFS)
    edges: dict = field(default_factory=dict)  # slot_id -> preference score (>0)
    aged: bool = False                   # waited >= aging threshold rounds (optional protection tier)


def lottery(seed: int, round_id: int, student_id: int) -> int:
    h = hashlib.sha256(f"{seed}:{round_id}:{student_id}".encode()).digest()
    return int.from_bytes(h[:8], "big")


DEFAULT_WEIGHTS = {"missed_previous": 100, "consecutive_failures": 10, "total_failures": 5, "aging": 50}


def numeric_priority(c: Candidate, weights=None) -> float:
    """P_i = 100*U_i + 10*W_i + 5*A_i (+50 aged) by default (HLD alternative); weights are admin-configurable."""
    w = {**DEFAULT_WEIGHTS, **(weights or {})}
    return (w["missed_previous"] * int(c.missed_prev) + w["consecutive_failures"] * c.consecutive
            + w["total_failures"] * c.total_failures + w["aging"] * int(c.aged))


def weights_from_policy(pol: dict) -> dict:
    return {"missed_previous": pol.get("weight_missed_previous", 100),
            "consecutive_failures": pol.get("weight_consecutive_failures", 10),
            "total_failures": pol.get("weight_total_failures", 5),
            "aging": pol.get("weight_aging", 50)}


def rank(cands, policy="lexicographic", seed=0, round_id=0, weights=None):
    """Sort best-first. Deterministic for fixed (seed, round_id)."""
    if policy == "numeric":
        key = lambda c: (-numeric_priority(c, weights), lottery(seed, round_id, c.student_id))
    else:  # lexicographic: missed-previous, consecutive failures, [already-allocated last], lottery
        key = lambda c: (-int(c.aged), -int(c.missed_prev), -c.consecutive, int(c.received_in_window > 0),
                         lottery(seed, round_id, c.student_id))
    return sorted(cands, key=key)


class Matcher:
    """Capacity-aware Kuhn augmenting-path matching. try_add is O(V*E) worst case."""

    def __init__(self, caps: dict):
        self.caps = caps
        self.occ = defaultdict(list)
        self.match = {}
        self.edges = {}

    def _aug(self, sid, visited):
        for slot in self.edges[sid]:
            if slot in visited or slot not in self.caps:
                continue
            visited.add(slot)
            occ = self.occ[slot]
            if len(occ) < self.caps[slot]:
                occ.append(sid)
                self.match[sid] = slot
                return True
            for other in list(occ):
                if self._aug(other, visited):
                    occ.remove(other)
                    occ.append(sid)
                    self.match[sid] = slot
                    return True
        return False

    def try_add(self, sid, edges) -> bool:
        self.edges[sid] = list(edges)
        if self._aug(sid, set()):
            return True
        del self.edges[sid]
        return False


class MinCostMaxFlow:
    """Successive shortest paths with SPFA (handles negative costs). O(F * V * E) worst case."""

    def __init__(self, n):
        self.n = n
        self.g = [[] for _ in range(n)]

    def add_edge(self, u, v, cap, cost):
        self.g[u].append([v, cap, cost, len(self.g[v])])
        self.g[v].append([u, 0, -cost, len(self.g[u]) - 1])

    def run(self, s, t):
        flow = cost = 0
        while True:
            dist = [math.inf] * self.n
            inq = [False] * self.n
            prev = [None] * self.n
            dist[s] = 0
            q = deque([s])
            while q:
                u = q.popleft()
                inq[u] = False
                for i, (v, cap, c, _) in enumerate(self.g[u]):
                    if cap > 0 and dist[u] + c < dist[v]:
                        dist[v] = dist[u] + c
                        prev[v] = (u, i)
                        if not inq[v]:
                            inq[v] = True
                            q.append(v)
            if dist[t] == math.inf:
                return flow, cost
            v = t
            while v != s:
                u, i = prev[v]
                self.g[u][i][1] -= 1
                rev = self.g[u][i][3]
                self.g[v][rev][1] += 1
                v = u
            flow += 1
            cost += dist[t]


def min_cost_assignment(cands, caps) -> dict:
    """Max-cardinality assignment of `cands` to slots maximising total preference score."""
    slots = sorted({s for c in cands for s in c.edges if s in caps})
    sidx = {s: 1 + len(cands) + i for i, s in enumerate(slots)}
    S, T = 0, 1 + len(cands) + len(slots)
    f = MinCostMaxFlow(T + 1)
    for i, c in enumerate(cands):
        f.add_edge(S, 1 + i, 1, 0)
        for s, score in c.edges.items():
            if s in sidx:
                f.add_edge(1 + i, sidx[s], 1, -score)
    for s in slots:
        f.add_edge(sidx[s], T, caps[s], 0)
    f.run(S, T)
    out = {}
    for i, c in enumerate(cands):
        for v, cap, _, _ in f.g[1 + i]:
            if v in sidx.values() and cap == 0 and v != S:
                # forward edge to slot saturated
                out[c.student_id] = slots[v - 1 - len(cands)]
    return out


def greedy_assign(order, caps) -> dict:
    """Each candidate, in order, takes their best-scored slot with capacity left."""
    left = dict(caps)
    out = {}
    for c in order:
        for s, _ in sorted(c.edges.items(), key=lambda kv: -kv[1]):
            if left.get(s, 0) > 0:
                left[s] -= 1
                out[c.student_id] = s
                break
    return out


def quota_slots(quota: float, total_capacity: int) -> int:
    # ceil: a configured quota > 0 always reserves at least one seat
    return min(total_capacity, math.ceil(quota * total_capacity - 1e-9)) if quota > 0 else 0


@dataclass
class TeamCandidate(Candidate):
    """A team request is ONE entity (student_id = -team_id). Priority fields come from the
    best-served member (see docs), so teaming up can never improve anyone's priority."""
    seats: int = 1                                   # one seat per member, in every slot of the block
    blocks: list = field(default_factory=list)       # candidate blocks (tuples of consecutive slot ids), best first
    allow_partial: bool = False                      # admin opt-in; default is strictly all-or-nothing
    member_order: list = field(default_factory=list) # member ids, highest priority first (who gets seats if partial)
    granted: int = 0                                 # seats actually granted (set by allocate_with_teams)


def allocate_with_teams(cands, teams, caps, policy="lexicographic", quota=0.0, seed=0, round_id=0, optimize=True,
                        weights=None):
    """Fairness-aware allocation of individuals and all-or-nothing team blocks in ONE priority order.
    A team block is admitted only if every previously admitted individual stays matchable, so a
    lower-ranked entity never displaces a higher-ranked one.
    Returns (assignment {student: slot}, team_assignment {-team_id: block}, reasons, remaining_caps)."""
    ranked = rank(list(cands) + list(teams), policy, seed, round_id, weights)
    caps = dict(caps)
    matcher = Matcher(caps)
    admitted = {}                    # individuals only
    reasons, team_assign = {}, {}

    def try_admit(c):
        nonlocal matcher, caps
        if isinstance(c, TeamCandidate):
            sizes = range(c.seats, 0, -1) if c.allow_partial else [c.seats]
            for sz in sizes:                       # prefer the full team; shrink only if partial is allowed
                for blk in c.blocks:
                    if not all(caps.get(s, 0) >= sz for s in blk):
                        continue
                    nc = dict(caps)
                    for s in blk:
                        nc[s] -= sz
                    m = Matcher(nc)
                    if all(m.try_add(x.student_id, x.edges) for x in admitted.values()):
                        caps, matcher = nc, m
                        team_assign[c.student_id] = tuple(blk)
                        c.granted = sz
                        return True
            return False
        if matcher.try_add(c.student_id, c.edges):
            admitted[c.student_id] = c
            return True
        return False

    def size(c):
        return (c.granted or c.seats) if isinstance(c, TeamCandidate) else 1

    q_left = quota_slots(quota, sum(caps.values()))
    for c in ranked:
        if q_left <= 0:
            break
        if c.received_in_window == 0 and try_admit(c):
            reasons[c.student_id] = "first_time_quota"
            q_left -= size(c)
    for c in ranked:
        if c.student_id in reasons:
            continue
        if try_admit(c):
            reasons[c.student_id] = ("previous_round_failure" if c.missed_prev else
                                     "consecutive_failures" if c.consecutive > 0 else "general_priority")
        else:
            has = bool(c.blocks) if isinstance(c, TeamCandidate) else bool(c.edges)
            reasons[c.student_id] = "deferred_capacity" if has else "no_feasible_slot"
    order = [c for c in ranked if c.student_id in admitted]
    assignment = min_cost_assignment(order, caps) if optimize else dict(matcher.match)
    return assignment, team_assign, reasons, caps


def allocate(cands, caps, policy="lexicographic", quota=0.0, seed=0, round_id=0, optimize=True):
    """Individuals only. Returns (assignment, reasons, admitted_order)."""
    assignment, _, reasons, _ = allocate_with_teams(cands, [], caps, policy, quota, seed, round_id, optimize)
    admitted = [c for c in rank(cands, policy, seed, round_id) if c.student_id in assignment]
    return assignment, reasons, admitted


# ---- baselines used by the simulator ----------------------------------------------------

def policy_fcfs(cands, caps, **kw):
    return greedy_assign(sorted(cands, key=lambda c: c.submitted_seq), caps)


def policy_priority_only(cands, caps, policy="lexicographic", seed=0, round_id=0, **kw):
    return greedy_assign(rank(cands, policy, seed, round_id), caps)


def policy_first_time_quota(cands, caps, quota=0.2, policy="lexicographic", seed=0, round_id=0, **kw):
    ranked = rank(cands, policy, seed, round_id)
    left, out = dict(caps), {}
    q = quota_slots(quota, sum(caps.values()))
    for c in [c for c in ranked if c.received_in_window == 0]:
        if q <= 0:
            break
        out_one = greedy_assign([c], left)
        if out_one:
            s = out_one[c.student_id]
            out[c.student_id] = s
            left[s] -= 1
            q -= 1
    rest = [c for c in ranked if c.student_id not in out]
    out.update(greedy_assign(rest, left))
    return out


def policy_preference_only(cands, caps, **kw):
    return min_cost_assignment(cands, caps)


def policy_combined(cands, caps, quota=0.2, policy="lexicographic", seed=0, round_id=0, **kw):
    return allocate(cands, caps, policy, quota, seed, round_id, optimize=True)[0]


POLICIES = {
    "fcfs": policy_fcfs,
    "priority_only": policy_priority_only,
    "first_time_quota": policy_first_time_quota,
    "preference_only": policy_preference_only,
    "combined": policy_combined,
}
