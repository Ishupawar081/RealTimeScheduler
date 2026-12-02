import random
from .scheduler_core import Candidate, POLICIES


def jains_index(xs) -> float:
    """J(x) = (sum x)^2 / (n * sum x^2); 1.0 = perfectly equal."""
    xs = list(xs)
    if not xs:
        return 1.0
    sq = sum(x * x for x in xs)
    return 1.0 if sq == 0 else (sum(xs) ** 2) / (len(xs) * sq)


def generate_dataset(n_students, n_rounds, slots_per_round, participation, prefs_k, seed):
    """Reproducible workload shared verbatim by every policy."""
    rng = random.Random(seed)
    pop = [1 / (j + 1) ** 0.8 for j in range(slots_per_round)]   # some slots are hotter
    prefs, joins = {}, {}
    for r in range(n_rounds):
        for s in range(n_students):
            joins[(r, s)] = rng.random() < participation
            chosen, pool = [], list(range(slots_per_round))
            for _ in range(min(prefs_k, slots_per_round)):
                w = [pop[j] for j in pool]
                pick = rng.choices(pool, weights=w)[0]
                chosen.append(pick)
                pool.remove(pick)
            prefs[(r, s)] = chosen
    return {"prefs": prefs, "joins": joins}


def _score(rank_idx):  # same scoring as the live system
    return max(10, 100 - 10 * rank_idx)


def simulate(policy_name, data, n_students, n_rounds, slots_per_round, cap_per_slot,
             quota=0.2, ranking="lexicographic", seed=0, aging=0):
    fn = POLICIES[policy_name]
    caps = {j: cap_per_slot for j in range(slots_per_round)}
    st = {s: dict(missed=False, consec=0, fails=0, got=0, wait=0, carried=False) for s in range(n_students)}
    participations = successes = ft_part = ft_succ = 0
    alloc_counts = {s: 0 for s in range(n_students)}
    waits, scores, first_choice, requested_ever = [], [], 0, set()
    for r in range(n_rounds):
        cands = []
        order = list(range(n_students))
        random.Random(f"{seed}-{r}").shuffle(order)    # arrival order, identical for all policies
        for seq, s in enumerate(order):
            if data["joins"][(r, s)] or st[s]["carried"]:
                p = data["prefs"][(r, s)]
                cands.append(Candidate(s, st[s]["missed"], st[s]["consec"], st[s]["fails"], st[s]["got"],
                                       seq, {slot: _score(i) for i, slot in enumerate(p)},
                                       aged=aging > 0 and st[s]["consec"] >= aging))
        if not cands:
            continue
        assign = fn(cands, caps, quota=quota, policy=ranking, seed=seed, round_id=r)
        for c in cands:
            s = c.student_id
            requested_ever.add(s)
            participations += 1
            first = st[s]["got"] == 0
            ft_part += first
            st[s]["wait"] += 1
            if s in assign:
                successes += 1
                ft_succ += first
                alloc_counts[s] += 1
                waits.append(st[s]["wait"] - 1)
                st[s].update(missed=False, consec=0, got=st[s]["got"] + 1, wait=0, carried=False)
                sc = c.edges[assign[s]]
                scores.append(sc)
                first_choice += sc == _score(0)
            else:
                st[s].update(missed=True, consec=st[s]["consec"] + 1, fails=st[s]["fails"] + 1, carried=True)
    total_cap = n_rounds * slots_per_round * cap_per_slot
    hist = {}
    for s in requested_ever:
        hist[alloc_counts[s]] = hist.get(alloc_counts[s], 0) + 1
    n_req = max(len(requested_ever), 1)
    return {
        "policy": policy_name,
        "allocation_success_rate": successes / participations if participations else 0.0,
        "avg_waiting_rounds": sum(waits) / len(waits) if waits else 0.0,
        "avg_unsuccessful_rounds": sum(v["fails"] for v in st.values()) / n_req,
        "first_time_success_rate": ft_succ / ft_part if ft_part else 0.0,
        "preference_satisfaction": (sum(scores) / len(scores) / 100) if scores else 0.0,
        "first_choice_rate": first_choice / len(scores) if scores else 0.0,
        "lab_utilization": successes / total_cap if total_cap else 0.0,
        "allocation_distribution": dict(sorted(hist.items())),
        "jain_index": jains_index([alloc_counts[s] for s in requested_ever]),
    }


def run_comparison(n_students=60, n_rounds=8, slots_per_round=10, cap_per_slot=2, participation=0.6,
                   prefs_k=3, seed=1, quota=0.2, ranking="lexicographic", policies=None, aging=0):
    data = generate_dataset(n_students, n_rounds, slots_per_round, participation, prefs_k, seed)
    out = [simulate(p, data, n_students, n_rounds, slots_per_round, cap_per_slot, quota, ranking, seed, aging)
           for p in (policies or list(POLICIES))]
    return {"params": dict(n_students=n_students, n_rounds=n_rounds, slots_per_round=slots_per_round,
                           cap_per_slot=cap_per_slot, participation=participation, prefs_k=prefs_k,
                           seed=seed, quota=quota, ranking=ranking, aging=aging),
            "results": out}
