"""Full-accumulation model (4) with duplicate elimination at each step for queries with DISTINCT
that MariaDB aborts at the default limit max_recursive_iterations = 1000 (MDEV-41818).

t_1 = anchor, t_{i+1} = t_i (+) Dist(f(t_i)); a tuple is (vertex, depth), as in the query from distinct_union.py
(SELECT DISTINCT e.c, h.d + 1). After ITER steps it prints COUNT(*) and MAX(d)+1 -- the same quantities
that the query returns in results/distinct_union_*.json (MariaDB, distinct, default_limit).
The result does not depend on the machine: this is an exact computation, not a measurement.

Run: python3 -I mariadb_acc_dist_model.py      Output: results/mariadb_acc_dist_model.json
"""
import collections, json, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from distinct_union import succ, diamonds

ITER = 1000


def acc_dist(rows, anchor, iters=ITER):
    S = succ(rows)
    t = collections.Counter((a, 0) for a in anchor)
    for _ in range(iters):
        new = {(c, d + 1) for (u, d) in t for c in S[u]}
        if not new:
            break
        t.update(new)
    return {'rows': sum(t.values()), 'max_depth_plus_1': max(d for _, d in t) + 1}


if __name__ == '__main__':
    cases = {'A_dup_edge': ([('a', 'c'), ('a', 'c'), ('b', 'c'), ('c', 'd')], ['a', 'b']),
             'diamonds_k10': (diamonds(10), ['v0']),
             'cycle_123': ([(1, 2), (2, 3), (3, 1)], [1])}
    res = {name: acc_dist(rows, anchor) for name, (rows, anchor) in cases.items()}
    res['_iterations'] = ITER
    print(json.dumps(res))
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'results', 'mariadb_acc_dist_model.json')
    json.dump(res, open(out, 'w'), indent=1)
