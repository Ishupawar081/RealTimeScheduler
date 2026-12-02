"""python -m scripts.simulate [seed]  -> prints policy comparison on one reproducible dataset."""
import json, sys
from app.analytics import run_comparison

seed = int(sys.argv[1]) if len(sys.argv) > 1 else 1
res = run_comparison(seed=seed, n_students=80, n_rounds=10, slots_per_round=10, cap_per_slot=2)
print(json.dumps(res["params"]))
cols = ["allocation_success_rate", "avg_waiting_rounds", "avg_unsuccessful_rounds", "first_time_success_rate",
        "preference_satisfaction", "lab_utilization", "jain_index"]
print(f"{'policy':18}" + "".join(f"{c[:14]:>16}" for c in cols))
for r in res["results"]:
    print(f"{r['policy']:18}" + "".join(f"{r[c]:16.3f}" for c in cols))
