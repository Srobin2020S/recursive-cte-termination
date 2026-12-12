"""Multiple recursive SELECTs combined with UNION ALL (paper on semantics).

Recursive member f = f_1 ⊎ ... ⊎ f_m, where block j follows edges of type j of the edge relation e(p, c, t):
  SELECT e.c, h.d + 1 FROM e JOIN h ON e.p = h.id WHERE e.t = j.
f is additive; G(f) is the graph of all edges with summed weights.

Predictions (without running queries), only for an acyclic reachable subgraph:
  rows        -- sum of walk weights (as for a single SELECT under scheme (2));
  L1          -- L + 1, the number of iterations of scheme (2);
  runs1       -- 1 + R, where R is the largest number, over walks from the anchor, of maximal runs of
                 strictly increasing block index. This is the number of iterations under the hypothesis that at each
                 iteration the blocks run in textual order and see rows produced by other blocks
                 since their own previous execution (as described in the MySQL documentation).
For a reachable cycle, non-termination is predicted.

Checked in PostgreSQL, SQLite, MySQL, MariaDB (containers pg_latest, mysql_latest, mariadb_latest;
SQLite -- library from LD_LIBRARY_PATH):
  - number of rows and MAX(d) with a large iteration limit;
  - minimal limit (cte_max_recursion_depth, max_recursive_iterations) at which MySQL and MariaDB
    run the query without an error or warning (binary search);
  - for a cycle -- behaviour with the default limit and with an unlimited limit plus timeout.

Run: LD_LIBRARY_PATH=<directory with libsqlite3.so.0> python3 -I multi_recursive.py [path/to/go-basic.obo]
Output: results/multi_recursive_<date-time>.json.
"""
import collections, datetime, json, os, re, sqlite3, subprocess, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(1, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'static-analysis'))  # large_graph, go_graph
from large_graph import run_metadata

TIMEOUT_S = 10
PG = ['docker', 'exec', '-i', 'pg_latest', 'psql', '-X', '-U', 'postgres', '-A', '-t', '-q']
MY = {'MySQL': ('mysql_latest', 'mysql', 'cte_max_recursion_depth', 'max_execution_time', TIMEOUT_S * 1000),
      'MariaDB': ('mariadb_latest', 'mariadb', 'max_recursive_iterations', 'max_statement_time', TIMEOUT_S)}


# ---------------------------------------------------------------- predictions
def predict(rows, anchor, m):
    S = collections.defaultdict(list)            # u -> [(v, t)] with repetitions
    for p, c, t in rows:
        S[p].append((c, t))
    # reachability and cycle (three-colour depth-first search)
    color, order = {}, []
    for s0 in set(anchor):
        if s0 in color:
            continue
        stack = [(s0, iter(S[s0]))]; color[s0] = 1
        while stack:
            u, it = stack[-1]
            nxt = next(it, None)
            if nxt is None:
                color[u] = 2; order.append(u); stack.pop()
            elif color.get(nxt[0]) == 1:
                return {'cycle': True}
            elif nxt[0] not in color:
                color[nxt[0]] = 1; stack.append((nxt[0], iter(S[nxt[0]])))
    topo = order[::-1]
    # multiplicities (scheme (2)), longest path, maximum number of increasing runs
    mult = collections.Counter(anchor)
    length = {u: 0 for u in mult}
    runs = {(u, 0): 0 for u in mult}             # state (node, index of last block); 0 -- anchor
    best = collections.defaultdict(dict)
    for (u, j), r in runs.items():
        best[u][j] = r
    total = 0
    for u in topo:
        total += mult[u]
        for v, t in S[u]:
            mult[v] += mult[u]
            length[v] = max(length.get(v, 0), length[u] + 1)
            for j, r in best[u].items():
                nr = r + (0 if (j != 0 and t > j) else 1)
                if nr > best[v].get(t, -1):
                    best[v][t] = nr
    R = max(r for d in best.values() for r in d.values())
    return {'cycle': False, 'rows': total, 'L1': 1 + max(length.values()), 'runs1': 1 + R}


# ---------------------------------------------------------------- queries
def query(anchor, m, cast=False, single=False):
    """m blocks by edge type; single=True -- one SELECT over all edges (for comparison)."""
    lit = (lambda a: f"CAST({a} AS SIGNED)") if cast else str
    a = ' UNION ALL '.join(f"SELECT {lit(x)}, 0" for x in anchor)
    rec = ("SELECT e.c, h.d + 1 FROM e JOIN h ON e.p = h.id" if single else
           ' UNION ALL '.join(f"SELECT e.c, h.d + 1 FROM e JOIN h ON e.p = h.id WHERE e.t = {j}"
                              for j in range(1, m + 1)))
    return f"WITH RECURSIVE h(id, d) AS ({a} UNION ALL {rec}) SELECT COUNT(*), MAX(d) FROM h"


def last_ints(text):
    m = re.findall(r'^\s*(\d+)[|\t](\d+)\s*$', text, re.M)
    return [int(x) for x in m[-1]] if m else None


def run_pg(rows, anchor, m):
    data = '\n'.join(f"{p}\t{c}\t{t}" for p, c, t in rows)
    p = subprocess.run(PG, input=f"DROP TABLE IF EXISTS e; CREATE TABLE e (p bigint, c bigint, t int);\n"
                       f"COPY e FROM STDIN;\n{data}\n\\.\nSET statement_timeout = '{TIMEOUT_S}s';\n"
                       f"{query(anchor, m)};\n", capture_output=True, text=True)
    r = last_ints(p.stdout)
    out = {'rows': r[0], 'max_d': r[1]} if r else {'error': p.stderr.strip()[-300:]}
    out['version'] = subprocess.run(PG, input="SHOW server_version;", capture_output=True, text=True).stdout.strip()
    return out


def run_sqlite(rows, anchor, m):
    c = sqlite3.connect(':memory:')
    c.execute('CREATE TABLE e (p, c, t)'); c.executemany('INSERT INTO e VALUES (?, ?, ?)', rows)
    c.execute('CREATE INDEX e_p ON e (p)')
    deadline = time.monotonic() + TIMEOUT_S
    c.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10000)
    try:
        r = c.execute(query(anchor, m)).fetchone()
        out = {'rows': r[0], 'max_d': r[1]}
    except sqlite3.OperationalError as ex:
        out = {'timeout_s': TIMEOUT_S} if 'interrupted' in str(ex) else {'error': str(ex)}
    out['version'] = sqlite3.sqlite_version
    return out


def run_my(name, rows, anchor, m, cycle, hi=1000):
    container, client, var, tvar, tval = MY[name]
    def run(sql):
        p = subprocess.run(['docker', 'exec', '-i', container, client, '-uroot', '-pcte', '-N', '--force'],
                           input=sql, capture_output=True, text=True)
        clean = lambda s: '\n'.join(l for l in s.splitlines() if 'Using a password' not in l).strip()
        return clean(p.stdout), clean(p.stderr)
    ins = ''.join('INSERT INTO e VALUES ' + ','.join(f"({p},{c},{t})" for p, c, t in rows[i:i + 5000]) + ';\n'
                  for i in range(0, len(rows), 5000))
    out = {}
    # the execution plan (and with it, in MySQL, the number of iterations) depends on the index on e(p)
    for index in (False, True):
        run(f"CREATE DATABASE IF NOT EXISTS cte_mr; USE cte_mr; DROP TABLE IF EXISTS e;\n"
            f"CREATE TABLE e (p BIGINT, c BIGINT, t INT{', KEY (p)' if index else ''});\n{ins}ANALYZE TABLE e;\n")
        for single in ((False,) if cycle else (True, False)):
            key = f"{'index' if index else 'no_index'}/{'single' if single else 'blocks'}"
            out[key] = measure(run, var, tvar, tval, query(anchor, m, cast=True, single=single), cycle, hi)
    out['version'] = run("SELECT VERSION();")[0]
    run("DROP DATABASE cte_mr;")
    return out


def measure(run, var, tvar, tval, q, cycle, hi):
    def at(limit):
        so, se = run(f"USE cte_mr; SET SESSION {tvar} = {tval}; SET SESSION {var} = {limit}; {q}; SHOW WARNINGS;")
        ok = not se and not re.search(r'\b(1931|3636|1969|3024)\b', so)
        return ok, so, se
    out = {}
    if cycle:
        for label, limit in (('default_limit', 1000), ('no_limit', 4294967295)):
            ok, so, se = at(limit)
            out[label] = {'completed': ok, 'stdout': so[:300], 'stderr': se[-300:]}
    else:
        ok, so, se = at(hi)
        r = last_ints(so)
        out = {'rows': r[0] if r else None, 'max_d': r[1] if r else None, 'completed_at_hi': ok}
        lo, top = 1, hi                            # minimal limit without error/warning
        while lo < top:
            mid = (lo + top) // 2
            if at(mid)[0]:
                top = mid
            else:
                lo = mid + 1
        out['min_limit'] = lo
        out['check_below'] = {'limit': lo - 1, 'completed': at(lo - 1)[0]} if lo > 1 else None
    return out


# ---------------------------------------------------------------- data
def chain(types):
    return [(i, i + 1, t) for i, t in enumerate(types)], [0]


def diamonds(k):
    # v_i = 3i, a_i = 3i+1, b_i = 3i+2; v_i->a_i (1), a_i->v_{i+1} (2), v_i->b_i (2), b_i->v_{i+1} (1)
    rows = []
    for i in range(k):
        v, a, b, w = 3 * i, 3 * i + 1, 3 * i + 2, 3 * i + 3
        rows += [(v, a, 1), (a, w, 2), (v, b, 2), (b, w, 1)]
    return rows, [0]


def go_rows(path):
    from go_graph import parse, ROOTS
    terms, edges, _ = parse(path)
    # edge parent -> child; block chosen by the parity of the child term number
    return [(p, c, 1 + c % 2) for c, p in edges], list(ROOTS.values())


def datasets(go_path):
    yield 'chain_12x5', *chain([1, 2] * 5), 2
    yield 'chain_21x5', *chain([2, 1] * 5), 2
    yield 'chain_123x4', *chain([1, 2, 3] * 4), 3
    yield 'chain_321x4', *chain([3, 2, 1] * 4), 3
    yield 'chain_1122x3', *chain([1, 1, 2, 2] * 3), 2
    yield 'diamonds_k10', *diamonds(10), 2
    yield 'repeated', [(1, 3, 1), (1, 3, 2), (2, 3, 1), (3, 4, 2)], [1, 2], 2
    yield 'cycle', [(1, 2, 1), (2, 3, 2), (3, 1, 1)], [1], 2
    if go_path:
        rows, roots = go_rows(go_path)
        for r in roots:
            yield f'go_is_a_{r}', rows, [r], 2


def main():
    go_path = sys.argv[1] if len(sys.argv) > 1 else None
    res = {'_meta': run_metadata()}
    for name, rows, anchor, m in datasets(go_path):
        pred = predict(rows, anchor, m)
        rec = {'blocks': m, 'edges': len(rows), 'anchor': anchor, 'prediction': pred,
               'PostgreSQL': run_pg(rows, anchor, m), 'SQLite': run_sqlite(rows, anchor, m)}
        for db in MY:
            rec[db] = run_my(db, rows, anchor, m, pred['cycle'])
        res[name] = rec
        brief = lambda d: {k: (v['rows'], v['max_d'], v['min_limit']) if 'min_limit' in v else
                           {kk: vv['completed'] for kk, vv in v.items()} for k, v in d.items() if '/' in k}
        print(name, pred, 'SQLite:', rec['SQLite'].get('rows', rec['SQLite']), 'PG:', 'error' in rec['PostgreSQL'],
              'MySQL:', brief(rec['MySQL']), 'MariaDB:', brief(rec['MariaDB']), flush=True)
    os.makedirs('results', exist_ok=True)
    fn = f"results/multi_recursive_{datetime.datetime.now():%Y%m%d-%H%M%S}.json"
    json.dump(res, open(fn, 'w'), ensure_ascii=False, indent=1)
    print(fn)


if __name__ == '__main__':
    main()
