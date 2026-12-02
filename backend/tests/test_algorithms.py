import itertools
from datetime import datetime, timedelta
from app.analytics import jains_index, run_comparison
from app.exchange import find_cycles
from app.intervals import IntervalIndex
from app.scheduler_core import (Candidate, Matcher, allocate, lottery, min_cost_assignment, numeric_priority,
                                quota_slots, rank)


def C(sid, missed=False, consec=0, fails=0, got=0, edges=None, seq=0):
    return Candidate(sid, missed, consec, fails, got, seq, edges or {1: 100})


def test_lexicographic_order():
    cs = [C(1, got=1), C(2, missed=True, consec=1), C(3, missed=True, consec=3), C(4)]
    order = [c.student_id for c in rank(cs, seed=7)]
    assert order[:2] == [3, 2]            # missed previous, more consecutive first
    assert order[2] == 4 and order[3] == 1  # already-allocated considered afterwards


def test_lottery_reproducible_and_seed_dependent():
    cs = [C(i) for i in range(20)]
    a = [c.student_id for c in rank(cs, seed=1, round_id=5)]
    assert a == [c.student_id for c in rank(list(reversed(cs)), seed=1, round_id=5)]
    assert a != [c.student_id for c in rank(cs, seed=2, round_id=5)]
    assert lottery(1, 5, 3) == lottery(1, 5, 3)


def test_numeric_differs_from_lexicographic():
    a = C(1, missed=True, consec=1, fails=0)     # P = 110
    b = C(2, missed=False, consec=9, fails=9)    # P = 135, lexicographic ranks it below a
    assert numeric_priority(a) == 110 and numeric_priority(b) == 135
    assert rank([a, b], "lexicographic")[0].student_id == 1
    assert rank([a, b], "numeric")[0].student_id == 2


def test_quota_slots_ceil():
    assert quota_slots(0.2, 10) == 2 and quota_slots(0.05, 10) == 1 and quota_slots(0, 10) == 0


def test_first_time_quota_reserves_seats():
    # 2 seats, 0.5 quota -> 1 reserved. Veterans with failures outrank the newcomer generally,
    # but the quota still seats the first-timer.
    cs = [C(1, missed=True, consec=5, got=1), C(2, missed=True, consec=4, got=1), C(3)]
    assign, reasons, _ = allocate(cs, {1: 2}, quota=0.5, seed=1)
    assert 3 in assign and reasons[3] == "first_time_quota"
    assert 1 in assign and 2 not in assign
    assign0, _, _ = allocate(cs, {1: 2}, quota=0.0, seed=1)
    assert set(assign0) == {1, 2}


def test_matcher_never_displaces_higher_priority():
    m = Matcher({1: 1, 2: 1})
    assert m.try_add("hi", [1, 2])
    assert m.try_add("mid", [1])          # forces hi to slot 2
    assert not m.try_add("low", [1, 2])   # full: low cannot displace anyone
    assert set(m.match) == {"hi", "mid"} and m.match["mid"] == 1


def test_mcmf_matches_bruteforce_optimum():
    cs = [Candidate(i, edges=e) for i, e in enumerate(
        [{0: 100, 1: 90}, {0: 100, 2: 80}, {1: 100, 2: 90}, {0: 70, 1: 100}])]
    caps = {0: 1, 1: 1, 2: 1}
    got = min_cost_assignment(cs, caps)
    best = 0
    for perm in itertools.permutations([0, 1, 2, None], 4):
        used = [p for p in perm if p is not None]
        if len(used) < 3 or len(set(used)) != len(used):
            continue
        if all(p is None or p in cs[i].edges for i, p in enumerate(perm)):
            best = max(best, sum(cs[i].edges[p] for i, p in enumerate(perm) if p is not None))
    assert len(got) == 3
    assert sum(cs[i].edges[s] for i, s in got.items()) == best


def test_preference_optimisation_does_not_override_fairness():
    # one seat both want; fair winner must get it even though the other values it far more
    hi = Candidate(1, missed_prev=True, consecutive=2, edges={1: 10})
    lo = Candidate(2, edges={1: 100})
    assign, _, _ = allocate([hi, lo], {1: 1}, seed=3)
    assert assign == {1: 1}


def test_jain():
    assert jains_index([1, 1, 1, 1]) == 1.0
    assert abs(jains_index([4, 0, 0, 0]) - 0.25) < 1e-12
    assert jains_index([]) == 1.0 and jains_index([0, 0]) == 1.0


def test_interval_index():
    t = datetime(2026, 1, 1, 9)
    h = lambda a, b: (t + timedelta(hours=a), t + timedelta(hours=b))
    idx = IntervalIndex([h(1, 2), h(1.5, 3), h(5, 6)])
    assert idx.overlaps(*h(2.5, 4)) and idx.overlaps(*h(0, 1.2)) and idx.overlaps(*h(5.5, 7))
    assert not idx.overlaps(*h(3, 5)) and not idx.overlaps(*h(6, 8)) and not idx.overlaps(*h(0, 1))
    assert not IntervalIndex([]).overlaps(*h(0, 1))


def test_find_cycles():
    g = {1: {2}, 2: {3}, 3: {1}, 4: {5}, 5: set()}
    assert find_cycles(g) == [[1, 2, 3]]
    assert find_cycles({1: {2}, 2: {1}}) == [[1, 2]]
    assert find_cycles({1: {2}, 2: {3}, 3: {4}, 4: {1}}, max_len=3) == []
    assert find_cycles({1: {2, 3}, 2: {1, 3}, 3: {1, 2}}, 3) == [[1, 2], [1, 2, 3], [1, 3], [1, 3, 2], [2, 3]]


def test_simulation_is_reproducible_and_jain_improves_over_fcfs():
    a, b = run_comparison(seed=5), run_comparison(seed=5)
    assert a == b
    by = {r["policy"]: r for r in a["results"]}
    assert by["combined"]["jain_index"] >= by["fcfs"]["jain_index"]
    assert by["preference_only"]["preference_satisfaction"] >= by["combined"]["preference_satisfaction"] - 1e-9
