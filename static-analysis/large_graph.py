"""Experiment on large synthetic hierarchies (N = 10 000 and 100 000 vertices).

Data: tree rooted at 1, manager_id(id) = 1 + (id * 2654435761) mod (id - 1) for id >= 2.
Cyclic variant: the root gets a manager -- the deepest vertex.

1. Algorithm 1 prediction (Python): building G1, cycle search, longest path L,
   UNION ALL result size.
2. Actual queries in SQLite (in-memory), PostgreSQL (TEMP TABLE via psql) and MySQL
   (mysql_cte container): UNION ALL from the root (rows, iterations, time), check of
   cycle reachability (reach/tc listing), cyclic variant (UNION ALL timeout,
   cycle check).
Run: python3 large_graph.py [DBMS ...] [--n=N1,N2] [--no-cycle] [--repeat=R]
  alg -- Algorithm 1 only, with timing; --n -- sizes (default 10000,100000);
  --no-cycle -- without the SQL cycle check (reach/tc listing).
  --repeat -- number of runs of each measurement (default 3).
"""
import datetime, json, os, platform, re, sqlite3, statistics, subprocess, sys, time

K = 2654435761
REPEAT = 3
TIMEOUT_S = 10


def parents(n):
    return {i: (None if i == 1 else 1 + (i * K) % (i - 1)) for i in range(1, n + 1)}


def algorithm1(par, root=1):
    """Steps 4-6 of Algorithm 1: G1 from the anchor, cycle search (DFS, 3 colours), L and result size."""
    children = {}
    for v, p in par.items():
        if p is not None:
            children.setdefault(p, []).append(v)
    color, order, cycle = {}, [], False
    stack = [(root, iter(children.get(root, [])))]
    color[root] = 1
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
    order.reverse()                       # topological order
    dist, W = {root: 0}, {root: 1}
    for v in order:
        for u in children.get(v, []):
            dist[u] = max(dist.get(u, 0), dist[v] + 1)
            W[u] = W.get(u, 0) + W[v]
    L = max(dist.values())
    deepest = min(v for v, d in dist.items() if d == L)
    return {'cycle': False, 'L': L, 'iterations': L + 1, 'size': sum(W.values()),
            'vertices': len(order), 'deepest': deepest}


def time_algorithm1(par):
    """Algorithm 1 on data already loaded into memory: result and median time over REPEAT runs."""
    ts = []
    for _ in range(REPEAT):
        t = time.perf_counter(); res = algorithm1(par); ts.append(time.perf_counter() - t)
    return res, statistics.median(ts), ts


def run_metadata():
    """Run conditions, so that measurements can later be reproduced and compared."""
    cpu = next((l.split(':', 1)[1].strip() for l in open('/proc/cpuinfo') if l.startswith('model name')), None)
    try:
        here = os.path.dirname(os.path.abspath(__file__))
        commit = subprocess.run(['git', 'rev-parse', '--short', 'HEAD'], capture_output=True,
                                text=True, cwd=here).stdout.strip()
        # script modified after the commit: the result was not produced by the committed version
        dirty = bool(subprocess.run(['git', 'status', '--porcelain', '--', os.path.abspath(__file__)],
                                    capture_output=True, text=True, cwd=here).stdout.strip())
    except OSError:
        commit, dirty = None, None
    return {'started': datetime.datetime.now().astimezone().isoformat(timespec='seconds'),
            'argv': sys.argv[1:], 'python': platform.python_version(), 'platform': platform.platform(),
            'cpu': cpu, 'load_avg': os.getloadavg(), 'git_commit': commit, 'script_modified': dirty,
            'repeat': REPEAT, 'timeout_s': TIMEOUT_S, 'K': K}


Q_HIER = ("WITH RECURSIVE h(id, depth) AS (SELECT id, 0 FROM e WHERE id = 1 "
          "UNION ALL SELECT e.id, h.depth + 1 FROM e JOIN h ON e.manager_id = h.id) "
          "SELECT COUNT(*), MAX(depth) + 1 FROM h")
Q_CYCLE = ("WITH RECURSIVE reach(id) AS (SELECT id FROM e WHERE id = 1 "
           "UNION SELECT e.id FROM reach JOIN e ON e.manager_id = reach.id), "
           "tc(src, dst) AS (SELECT r.id, e.id FROM reach r JOIN e ON e.manager_id = r.id "
           "UNION SELECT tc.src, e.id FROM tc JOIN e ON e.manager_id = tc.dst) "
           "SELECT CASE WHEN EXISTS (SELECT 1 FROM tc WHERE src = dst) THEN 1 ELSE 0 END")


# ---------------------------------------------------------------- SQLite
def run_sqlite(n, deepest, cycle_check=True):
    c = sqlite3.connect(':memory:')
    c.execute('CREATE TABLE e (id INTEGER PRIMARY KEY, manager_id INTEGER)')
    c.executemany('INSERT INTO e VALUES (?, ?)', parents(n).items())
    c.execute('CREATE INDEX e_m ON e (manager_id)')

    def timed(q):
        ts, res = [], None
        for _ in range(REPEAT):
            t = time.perf_counter(); res = c.execute(q).fetchone(); ts.append(time.perf_counter() - t)
        raw.append(ts)
        return res, statistics.median(ts)

    raw = []
    (rows, iters), t_h = timed(Q_HIER)
    (cyc,), t_c = timed(Q_CYCLE) if cycle_check else ((None,), None)
    c.execute('UPDATE e SET manager_id = ? WHERE id = 1', (deepest,))
    (cyc2,), t_c2 = timed(Q_CYCLE) if cycle_check else ((None,), None)
    raw += [None] * (3 - len(raw))
    start = time.time()
    c.set_progress_handler(lambda: 1 if time.time() - start > TIMEOUT_S else 0, 100000)
    try:
        c.execute(Q_HIER).fetchone(); loop = 'completed'
    except sqlite3.OperationalError:
        loop = 'timeout'
    c.set_progress_handler(None, 0)
    return dict(rows=rows, iterations=iters, t_hier=t_h, cycle=cyc, t_cycle=t_c,
                cycle_cyclic=cyc2, t_cycle_cyclic=t_c2, cyclic_union_all=loop,
                runs=dict(t_hier=raw[0], t_cycle=raw[1], t_cycle_cyclic=raw[2]), version=sqlite3.sqlite_version)


# ---------------------------------------------------------------- PostgreSQL
def run_pg(n, deepest, cycle_check=True):
    rep = lambda q: '\n'.join([q + ';'] * REPEAT)
    rep_c = rep if cycle_check else (lambda q: '')
    sql = f"""\\set ON_ERROR_STOP off
CREATE TEMP TABLE e AS SELECT 1::bigint AS id, NULL::bigint AS manager_id
  UNION ALL SELECT g, 1 + (g::bigint * {K}) % (g - 1) FROM generate_series(2, {n}) g;
CREATE INDEX ON e (manager_id); CREATE UNIQUE INDEX ON e (id); ANALYZE e;
\\timing on
{rep(Q_HIER)}
{rep_c(Q_CYCLE)}
\\timing off
UPDATE e SET manager_id = {deepest} WHERE id = 1;
\\timing on
{rep_c(Q_CYCLE)}
\\timing off
SET statement_timeout = '{TIMEOUT_S}s';
{Q_HIER};
"""
    proc =subprocess.run(['psql', '-X', '-U', 'postgres', '-h', 'localhost', '-w', '-A', '-t', '-q'],
                          input=sql, capture_output=True, text=True)
    lines = [l for l in (proc.stdout + proc.stderr).splitlines() if l.strip()]
    vals = [l for l in lines if not l.startswith('Time:') and 'ERROR' not in l and 'statement timeout' not in l]
    times = [float(re.search(r'Time: ([\d.]+) ms', l).group(1)) / 1000 for l in lines if l.startswith('Time:')]
    rows, iters = map(int, vals[0].split('|'))
    cyc, cyc2 = (int(vals[REPEAT]), int(vals[2 * REPEAT])) if cycle_check else (None, None)
    times += [None] * (3 * REPEAT - len(times))
    med = lambda xs: statistics.median(xs) if None not in xs else None
    loop = 'timeout' if 'statement timeout' in proc.stderr else 'completed'
    return dict(rows=rows, iterations=iters, t_hier=med(times[0:REPEAT]),
                cycle=cyc, t_cycle=med(times[REPEAT:2 * REPEAT]),
                cycle_cyclic=cyc2, t_cycle_cyclic=med(times[2 * REPEAT:3 * REPEAT]),
                cyclic_union_all=loop,
                runs=dict(t_hier=times[0:REPEAT], t_cycle=times[REPEAT:2 * REPEAT],
                          t_cycle_cyclic=times[2 * REPEAT:3 * REPEAT]),
                version=subprocess.run(['psql', '-X', '-U', 'postgres', '-h', 'localhost', '-w', '-A', '-t',
                                        '-c', 'SHOW server_version'], capture_output=True, text=True).stdout.strip())


# ---------------------------------------------------------------- MySQL
def run_mysql(n, deepest, container='mysql_cte', client='mysql',
              depth_var='cte_max_recursion_depth',
              timeout_set=f'SET SESSION max_execution_time = {TIMEOUT_S * 1000};',
              timeout_msg='maximum statement execution time exceeded', cycle_check=True):
    def t(q, tag):
        return (f"SET @t = NOW(6); SELECT '{tag}', x.* FROM ({q}) x; "
                f"SELECT '{tag}_t', TIMESTAMPDIFF(MICROSECOND, @t, NOW(6)) / 1e6;")
    sql = f"""CREATE DATABASE IF NOT EXISTS cte_exp; USE cte_exp;
SELECT 'v', VERSION();
DROP TABLE IF EXISTS e;
CREATE TABLE e (id BIGINT PRIMARY KEY, manager_id BIGINT, KEY (manager_id));
SET SESSION {depth_var} = 4294967295;
INSERT INTO e VALUES (1, NULL);
INSERT INTO e (id, manager_id) WITH RECURSIVE g(i) AS (SELECT 2 UNION ALL SELECT i + 1 FROM g WHERE i < {n})
  SELECT i, 1 + (i * {K}) % (i - 1) FROM g;
ANALYZE TABLE e;
"""
    sql += ''.join(t(Q_HIER, 'h') for _ in range(REPEAT))
    if cycle_check:
        sql += ''.join(t(Q_CYCLE, 'c') for _ in range(REPEAT))
    sql += f"UPDATE e SET manager_id = {deepest} WHERE id = 1;\n"
    if cycle_check:
        sql += ''.join(t(Q_CYCLE, 'cc') for _ in range(REPEAT))
    sql += f"{timeout_set}\n{Q_HIER};\nDROP DATABASE cte_exp;\n"
    proc = subprocess.run(['docker', 'exec', '-i', container, client, '-uroot', '-pcte', '-N', '--force'],
                          input=sql, capture_output=True, text=True)
    rec = {}
    for l in proc.stdout.splitlines():
        f = l.split('\t')
        rec.setdefault(f[0], []).append(f[1:])
    loop = 'timeout' if timeout_msg in proc.stderr else 'completed'
    med = lambda k: statistics.median(float(x[0]) for x in rec[k]) if k in rec else None
    first = lambda k: int(rec[k][0][0]) if k in rec else None
    return dict(rows=int(rec['h'][0][0]), iterations=int(rec['h'][0][1]), t_hier=med('h_t'),
                cycle=first('c'), t_cycle=med('c_t'),
                cycle_cyclic=first('cc'), t_cycle_cyclic=med('cc_t'), cyclic_union_all=loop,
                runs={k: [float(x[0]) for x in rec.get(k + '_t', [])] for k in ('h', 'c', 'cc')},
                version=rec.get('v', [[None]])[0][0])


def run_mariadb(n, deepest, cycle_check=True):
    return run_mysql(n, deepest, container='mariadb_cte', client='mariadb', cycle_check=cycle_check,
                     depth_var='max_recursive_iterations',
                     timeout_set=f'SET SESSION max_statement_time = {TIMEOUT_S};',
                     timeout_msg='ERROR 1969')   # same code in MariaDB 11.4 and 13.x; the message text changed


if __name__ == '__main__':
    # e.g.: python3 large_graph.py MariaDB; python3 large_graph.py --n=1000000 --no-cycle
    flags = [a for a in sys.argv[1:] if a.startswith('--')]
    only = {a for a in sys.argv[1:] if not a.startswith('--')}
    sizes = next((tuple(int(x) for x in f[4:].split(',')) for f in flags if f.startswith('--n=')), (10_000, 100_000))
    cycle_check = '--no-cycle' not in flags
    REPEAT = next((int(f[9:]) for f in flags if f.startswith('--repeat=')), REPEAT)
    results = {'_meta': run_metadata()}
    for n in sizes:
        par = parents(n)
        pred, t_alg, runs = time_algorithm1(par)
        par_c = dict(par); par_c[1] = pred['deepest']
        pred_c, t_alg_c, runs_c = time_algorithm1(par_c)
        pred.update(t_alg=t_alg, t_alg_runs=runs); pred_c.update(t_alg=t_alg_c, t_alg_runs=runs_c)
        results[n] = {'prediction': pred, 'prediction_cyclic': pred_c}
        for name, fn in (('SQLite', run_sqlite), ('PostgreSQL', run_pg), ('MySQL', run_mysql), ('MariaDB', run_mariadb)):
            if only and name not in only:
                continue
            results[n][name] = fn(n, pred['deepest'], cycle_check=cycle_check)
            print(n, name, results[n][name], file=sys.stderr, flush=True)
        print(n, 'prediction', pred, 'cyclic:', pred_c, file=sys.stderr, flush=True)
    # each run writes a separate file in results/; previous results are not overwritten
    tag = '_'.join(sorted(only)) if only else 'all'
    tag += ''.join('_n' + '-'.join(map(str, sizes)) for _ in [0] if sizes != (10_000, 100_000))
    tag += '' if cycle_check else '_nocycle'
    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    res_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'results')
    os.makedirs(res_dir, exist_ok=True)
    out = os.path.join(res_dir, f'large_graph_{tag}_{stamp}.json')
    json.dump(results, open(out, 'w'), ensure_ascii=False, indent=1)
    print(json.dumps(results, ensure_ascii=False, indent=1))
