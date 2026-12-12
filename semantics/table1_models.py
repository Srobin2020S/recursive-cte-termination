"""Theoretical columns of Table 1 of the paper on semantics: number of tuples added at iteration i
for scheme (2) (delta scheme), the full-accumulation model (4) and the multiset scheme (5)
on the graph a -> b, b -> c, c -> a, c -> b with anchor {a}.

Run: python3 -I table1_models.py      The result is printed and written to results/table1_models.json
"""
import json, os
from collections import Counter

EDGES = {'a': ['b'], 'b': ['c'], 'c': ['a', 'b']}
ITER = 8


def step(X):
    """Additive recursive step f over the multiset X."""
    return Counter(v for u, m in X.items() for v in EDGES[u] for _ in range(m))


def scheme2():
    t, out = Counter({'a': 1}), []
    for _ in range(ITER):
        out.append(sum(t.values())); t = step(t)
    return out


def model4():
    t, out = Counter({'a': 1}), [1]
    for _ in range(ITER - 1):
        d = step(t); out.append(sum(d.values())); t = t + d
    return out


def scheme5():
    S, out = {'a'}, [1]
    for _ in range(ITER - 1):
        new = {v for u in S for v in EDGES[u]} - S
        out.append(len(new)); S |= new
        if not new:
            break
    return out


if __name__ == '__main__':
    res = {'scheme_2': scheme2(), 'model_4': model4(), 'scheme_5': scheme5()}
    res['growth'] = {'scheme_2': round(res['scheme_2'][-1] / res['scheme_2'][-2], 2),
                     'model_4': round(res['model_4'][-1] / res['model_4'][-2], 2)}
    print(json.dumps(res))
    d = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'results')
    os.makedirs(d, exist_ok=True)
    json.dump(res, open(os.path.join(d, 'table1_models.json'), 'w'), indent=1)
