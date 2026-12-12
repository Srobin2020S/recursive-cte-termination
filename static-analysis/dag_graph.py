"""Experiment on acyclic graphs with multiple parents (DAG): non-trivial result size.

On trees (large_graph.py) the UNION ALL result size is trivially N. Here some
vertices have a second parent, so several paths lead to a vertex and the result size
sum W(v) is much larger than the number of vertices. We check that Algorithm 1 predicts
the exact number of rows and iterations without generating the result.

Data: vertices 1..N, root 1. Each vertex v >= 2 has the parent
  p1(v) = 1 + (v * K) mod (v - 1),
and each vertex v > 2 divisible by m also has a second parent
  p2(v) = 1 + (v * K2) mod (v - 1), if p2(v) <> p1(v).
Parents always have a smaller number, so the graph is acyclic.
Table e(id, manager_id): one row per edge manager_id -> id; root row (1, NULL).
Cyclic variant: the root gets a parent -- the deepest vertex.

For each configuration (N, m):
1. Algorithm 1 (Python): cycle, L, result size, median time over REPEAT runs.
2. UNION ALL query from the root in SQLite, PostgreSQL, MySQL, MariaDB: COUNT(*), MAX(depth)+1, time.
3. Operational iteration count: PostgreSQL -- Actual Loops of the WorkTable Scan node,
   MySQL and MariaDB -- minimal recursion limit without an error or warning.
4. Cyclic variant: UNION ALL must not terminate (timeout); Algorithm 1 must find the cycle.

Run: python3 dag_graph.py [DBMS ...] [--repeat=R] [--configs=N:m,...]
Output: results/dag_<date-time>.json.
"""
import datetime, json, os, re, sqlite3, statistics, subprocess, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import large_graph
from large_graph import K, Q_HIER, run_metadata

K2 = 2246822519
CONFIGS = ((10_000, 2), (100_000, 3))
TIMEOUT_S = 10
REPEAT = 5
PSQL = ['psql', '-X', '-U', 'postgres', '-h', 'localhost', '-w', '-A', '-t', '-q']


def edges(n, m):
    E = []
    for v in range(2, n + 1):
        p1 = 1 + (v * K) % (v - 1)
        E.append((v, p1))
        if v > 2 and v % m == 0:
            p2 = 1 + (v * K2) % (v - 1)
            if p2 != p1:
                E.append((v, p2))
    return E


def algorithm1_dag(E, root=1, extra=None):
    """Steps 4-6 of Algorithm 1 for a graph with multiple parents (each edge has weight 1)."""
    children = {}
    for v, p in E + ([extra] if extra else []):
        if p is not None:
            children.setdefault(p, []).append(v)
    color, order, cycle = {root: 1}, [], False
    stack = [(root, iter(children.get(root, [])))]
    while stack:
        v, it = stack[-1]
        u = next(it, None)
        if u is None:
            color[v] = 2; order.append(v); stack.pop()
        elif color.get(u, 0) == 1:
            cycle = True; break
        elif color.get(u, 0) == 0:
            color[u] = 1; stack.append((u, iter(children.get(u, []))))
    if cycle:
        return {'cycle': True}
    order.reverse()
    dist, W = {root: 0}, {root: 1}
    for v in order:
        for u in children.get(v, []):
            dist[u] = max(dist.get(u, 0), dist[v] + 1)
            W[u] = W.get(u, 0) + W[v]
    L = max(dist.values())
    return {'cycle': False, 'L': L, 'iterations': L + 1, 'size': sum(W.values()),
            'vertices': len(order), 'edges': len(E), 'deepest': min(v for v, d in dist.items() if d == L)}


def timed_alg(E, extra=None):
    ts = []
    for _ in range(REPEAT):
        t = time.perf_counter(); res = algorithm1_dag(E, extra=extra); ts.append(time.perf_counter() - t)
    res.update(t_alg=statistics.median(ts), t_alg_runs=ts)
    return res


def sql_insert_generated(n, m, gen):
    """INSERT edges via SQL; gen(n) -- generator expression for numbers g = 2..n."""
    return (f"INSERT INTO e (id, manager_id) SELECT g, 1 + (g * {K}) % (g - 1) FROM {gen} WHERE g >= 2;\n"
            f"INSERT INTO e (id, manager_id) SELECT g, 1 + (g * {K2}) % (g - 1) FROM {gen} "
            f"WHERE g > 2 AND g % {m} = 0 AND (g * {K2}) % (g - 1) <> (g * {K}) % (g - 1);\n")


# ---------------------------------------------------------------- SQLite
def run_sqlite(n, m, deepest):
    c = sqlite3.connect(':memory:')
    c.execute('CREATE TABLE e (id INTEGER, manager_id INTEGER)')
    c.execute('INSERT INTO e VALUES (1, NULL)')
    c.executemany('INSERT INTO e VALUES (?, ?)', edges(n, m))
    c.execute('CREATE INDEX e_m ON e (manager_id)'); c.execute('CREATE INDEX e_i ON e (id)')
    ts = []
    for _ in range(REPEAT):
        t = time.perf_counter(); rows, iters = c.execute(Q_HIER).fetchone(); ts.append(time.perf_counter() - t)
    c.execute('UPDATE e SET manager_id = ? WHERE id = 1', (deepest,))
    start = time.time()
    c.set_progress_handler(lambda: 1 if time.time() - start > TIMEOUT_S else 0, 100000)
    try:
        c.execute(Q_HIER).fetchone(); loop = 'completed'
    except sqlite3.OperationalError:
        loop = 'timeout'
    return dict(rows=rows, depth_iterations=iters, t_hier=statistics.median(ts), runs=ts,
                cyclic_union_all=loop, version=sqlite3.sqlite_version)


# ---------------------------------------------------------------- PostgreSQL
def run_pg(n, m, deepest):
    gen = f"generate_series(2, {n}) g"
    setup = ("CREATE TEMP TABLE e (id bigint, manager_id bigint);\nINSERT INTO e VALUES (1, NULL);\n"
             + sql_insert_generated(n, m, gen) + "CREATE INDEX ON e (manager_id); CREATE INDEX ON e (id); ANALYZE e;\n")
    sql = (setup + "\\timing on\n" + '\n'.join([Q_HIER + ';'] * REPEAT) + "\n\\timing off\n"
           + f"EXPLAIN (ANALYZE, TIMING OFF, FORMAT JSON) {Q_HIER};\n"
           + f"UPDATE e SET manager_id = {deepest} WHERE id = 1;\nSET statement_timeout = '{TIMEOUT_S}s';\n{Q_HIER};\n")
    p = subprocess.run(PSQL, input=sql, capture_output=True, text=True)
    lines = [l for l in p.stdout.splitlines() if l.strip()]
    times = [float(re.search(r'Time: ([\d.]+) ms', l).group(1)) / 1000 for l in lines if l.startswith('Time:')]
    rows, iters = map(int, next(l for l in lines if re.fullmatch(r'\d+\|\d+', l)).split('|'))
    plan = json.loads(p.stdout[p.stdout.index('['):p.stdout.rindex(']') + 1])

    def walk(node):
        if node.get('Node Type') == 'WorkTable Scan':
            yield node
        for ch in node.get('Plans', []):
            yield from walk(ch)
    loops = [s['Actual Loops'] for s in walk(plan[0]['Plan'])]
    loop = 'timeout' if 'statement timeout' in p.stderr else 'completed'
    version = subprocess.run(PSQL + ['-c', 'SHOW server_version'], capture_output=True, text=True).stdout.strip()
    return dict(rows=rows, depth_iterations=iters, t_hier=statistics.median(times[:REPEAT]), runs=times[:REPEAT],
                operational_iterations=loops[0] if len(loops) == 1 else loops, cyclic_union_all=loop, version=version)


# ---------------------------------------------------------------- MySQL / MariaDB
def run_mysql(n, m, deepest, L, container='mysql_cte', client='mysql', var='cte_max_recursion_depth',
              limit_hit=lambda p: 'ERROR 3636' in p.stderr,
              timeout_set=f'SET SESSION max_execution_time = {TIMEOUT_S * 1000};',
              timeout_msg='maximum statement execution time exceeded'):
    def run(sql):
        return subprocess.run(['docker', 'exec', '-i', container, client, '-uroot', '-pcte', '-N', '--force'],
                              input=sql, capture_output=True, text=True)
    gen = (f"(WITH RECURSIVE s(g) AS (SELECT 2 UNION ALL SELECT g + 1 FROM s WHERE g < {n}) SELECT g FROM s) t")
    run(f"""CREATE DATABASE IF NOT EXISTS cte_dag; USE cte_dag; DROP TABLE IF EXISTS e;
CREATE TABLE e (id BIGINT, manager_id BIGINT, KEY (manager_id), KEY (id));
SET SESSION {var} = 4294967295;
INSERT INTO e VALUES (1, NULL);
{sql_insert_generated(n, m, gen)}ANALYZE TABLE e;""")
    sql = f"USE cte_dag; SET SESSION {var} = 4294967295;\n" + ''.join(
        f"SET @t = NOW(6); SELECT 'h', x.* FROM ({Q_HIER}) x; SELECT 'h_t', TIMESTAMPDIFF(MICROSECOND, @t, NOW(6)) / 1e6;\n"
        for _ in range(REPEAT)) + "SELECT 'v', VERSION();\n"
    p = run(sql)
    rec = {}
    for l in p.stdout.splitlines():
        f = l.split('\t'); rec.setdefault(f[0], []).append(f[1:])
    ts = [float(x[0]) for x in rec['h_t']]
    limits = {}
    for lim in (L - 1, L, L + 1):
        q = run(f"USE cte_dag; SET SESSION {var} = {lim}; {Q_HIER}; SHOW WARNINGS;")
        limits[lim] = {'limit_hit': limit_hit(q), 'stdout': q.stdout.strip()[:500], 'stderr': q.stderr.strip()[-300:]}
    q = run(f"USE cte_dag; SET SESSION {var} = 4294967295; UPDATE e SET manager_id = {deepest} WHERE id = 1;\n"
            f"{timeout_set}\n{Q_HIER};")
    loop = 'timeout' if timeout_msg in q.stderr else 'completed'
    run("DROP DATABASE cte_dag;")
    ok = [lim for lim, r in limits.items() if not r['limit_hit']]
    return dict(rows=int(rec['h'][0][0]), depth_iterations=int(rec['h'][0][1]), t_hier=statistics.median(ts), runs=ts,
                operational_iterations=min(ok) if ok else None, limits=limits, cyclic_union_all=loop,
                version=rec['v'][0][0])


def run_mariadb(n, m, deepest, L):
    return run_mysql(n, m, deepest, L, container='mariadb_cte', client='mariadb', var='max_recursive_iterations',
                     limit_hit=lambda p: '1931' in p.stdout or '1931' in p.stderr,
                     timeout_set=f'SET SESSION max_statement_time = {TIMEOUT_S};',
                     timeout_msg='ERROR 1969')   # same code in MariaDB 11.4 and 13.x; the message text changed


if __name__ == '__main__':
    flags = [a for a in sys.argv[1:] if a.startswith('--')]
    only = {a for a in sys.argv[1:] if not a.startswith('--')}
    REPEAT = next((int(f[9:]) for f in flags if f.startswith('--repeat=')), REPEAT)
    large_graph.REPEAT = REPEAT
    # --configs=N:m,N:m -- other sizes (e.g. for a trial run)
    CONFIGS = next((tuple(tuple(int(x) for x in c.split(':')) for c in f[10:].split(',')) for f in flags if f.startswith('--configs=')), CONFIGS)
    results = {'_meta': dict(run_metadata(), script='dag_graph.py', K2=K2, configs=CONFIGS)}
    for n, m in CONFIGS:
        E = edges(n, m)
        pred = timed_alg(E)
        pred_c = timed_alg(E, extra=(1, pred['deepest']))
        key = f'{n}_m{m}'
        results[key] = {'prediction': pred, 'prediction_cyclic': pred_c}
        print(key, 'prediction', {k: v for k, v in pred.items() if k != 't_alg_runs'}, file=sys.stderr, flush=True)
        for name, fn in (('SQLite', lambda: run_sqlite(n, m, pred['deepest'])),
                         ('PostgreSQL', lambda: run_pg(n, m, pred['deepest'])),
                         ('MySQL', lambda: run_mysql(n, m, pred['deepest'], pred['L'])),
                         ('MariaDB', lambda: run_mariadb(n, m, pred['deepest'], pred['L']))):
            if only and name not in only:
                continue
            results[key][name] = fn()
            r = results[key][name]
            print(key, name, {k: v for k, v in r.items() if k not in ('runs', 'limits')}, file=sys.stderr, flush=True)
    res_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'results')
    os.makedirs(res_dir, exist_ok=True)
    tag = ('_' + '_'.join(sorted(only))) if only else ''
    out = os.path.join(res_dir, f"dag{tag}_{datetime.datetime.now().strftime('%Y%m%d-%H%M%S')}.json")
    json.dump(results, open(out, 'w'), ensure_ascii=False, indent=1)
    print(out)
