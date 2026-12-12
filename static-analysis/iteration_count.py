"""Operational iteration count of a recursive CTE on synthetic hierarchies.

In large_graph.py the iteration count is computed as MAX(depth) + 1, i.e. the length
of the longest path plus 1. This is the same quantity Algorithm 1 predicts, so agreement
does not show how many times the DBMS actually executed the recursive member. Here iterations
are measured by the DBMS itself:
- PostgreSQL: Actual Loops of the WorkTable Scan node in EXPLAIN ANALYZE;
- MySQL: minimal value of cte_max_recursion_depth for which the query raises no error;
- MariaDB: minimal value of max_recursive_iterations for which there is no warning 1931.
SQLite processes rows as a queue and has no notion of iteration, so it is not measured.

Run: python3 iteration_count.py [--n=N1,N2,...]   (default 10000,100000,1000000)
Requires the same PostgreSQL and the mysql_cte, mariadb_cte containers as large_graph.py.
Output: results/iterations_<date-time>.json.
"""
import datetime, json, os, subprocess, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from large_graph import K, Q_HIER, algorithm1, parents, run_metadata

PSQL = ['psql', '-X', '-U', 'postgres', '-h', 'localhost', '-w', '-A', '-t', '-q']


def pg_loops(n):
    sql = f"""CREATE TEMP TABLE e AS SELECT 1::bigint AS id, NULL::bigint AS manager_id
  UNION ALL SELECT g, 1 + (g::bigint * {K}) % (g - 1) FROM generate_series(2, {n}) g;
CREATE INDEX ON e (manager_id); CREATE UNIQUE INDEX ON e (id); ANALYZE e;
EXPLAIN (ANALYZE, TIMING OFF, FORMAT JSON) {Q_HIER};
"""
    out = subprocess.run(PSQL, input=sql, capture_output=True, text=True, check=True).stdout
    plan = json.loads(out[out.index('['):])

    def walk(node):
        if node.get('Node Type') == 'WorkTable Scan':
            yield node
        for ch in node.get('Plans', []):
            yield from walk(ch)
    scans = list(walk(plan[0]['Plan']))
    assert len(scans) == 1, scans
    return {'worktable_scan_loops': scans[0]['Actual Loops'],
            'version': subprocess.run(PSQL + ['-c', 'SHOW server_version'], capture_output=True,
                                      text=True).stdout.strip()}


def mysql_threshold(n, L, container, client, var, failed):
    """For each limit in L-1, L, L+1: whether the limit was hit (error or warning)."""
    def run(sql):
        return subprocess.run(['docker', 'exec', '-i', container, client, '-uroot', '-pcte', '-N', '--force'],
                              input=sql, capture_output=True, text=True)
    run(f"""CREATE DATABASE IF NOT EXISTS cte_it; USE cte_it; DROP TABLE IF EXISTS e;
CREATE TABLE e (id BIGINT PRIMARY KEY, manager_id BIGINT, KEY (manager_id));
SET SESSION {var} = 4294967295;
INSERT INTO e VALUES (1, NULL);
INSERT INTO e (id, manager_id) WITH RECURSIVE g(i) AS (SELECT 2 UNION ALL SELECT i + 1 FROM g WHERE i < {n})
  SELECT i, 1 + (i * {K}) % (i - 1) FROM g;
ANALYZE TABLE e;""")
    res = {}
    for lim in (L - 1, L, L + 1):
        p = run(f"USE cte_it; SET SESSION {var} = {lim}; {Q_HIER}; SHOW WARNINGS;")
        res[lim] = {'limit_hit': failed(p), 'stdout': p.stdout.strip(), 'stderr': p.stderr.strip()}
    version = run("SELECT VERSION();").stdout.strip()
    run("DROP DATABASE cte_it;")
    ok = [lim for lim, r in res.items() if not r['limit_hit']]
    return {'limits': res, 'min_limit_without_hit': min(ok) if ok else None, 'version': version}


def mysql(n, L):
    return mysql_threshold(n, L, 'mysql_cte', 'mysql', 'cte_max_recursion_depth',
                           lambda p: 'ERROR 3636' in p.stderr)


def mariadb(n, L):
    return mysql_threshold(n, L, 'mariadb_cte', 'mariadb', 'max_recursive_iterations',
                           lambda p: '1931' in p.stdout or '1931' in p.stderr)


if __name__ == '__main__':
    flags = [a for a in sys.argv[1:] if a.startswith('--')]
    sizes = next((tuple(int(x) for x in f[4:].split(',')) for f in flags if f.startswith('--n=')),
                 (10_000, 100_000, 1_000_000))
    results = {'_meta': run_metadata()}
    for n in sizes:
        pred = algorithm1(parents(n))
        L = pred['L']
        results[n] = {'prediction': pred, 'PostgreSQL': pg_loops(n), 'MySQL': mysql(n, L), 'MariaDB': mariadb(n, L)}
        print(n, 'L =', L, 'PG loops =', results[n]['PostgreSQL']['worktable_scan_loops'],
              'MySQL min =', results[n]['MySQL']['min_limit_without_hit'],
              'MariaDB min =', results[n]['MariaDB']['min_limit_without_hit'], file=sys.stderr, flush=True)
    res_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'results')
    os.makedirs(res_dir, exist_ok=True)
    out = os.path.join(res_dir, f"iterations_{datetime.datetime.now().strftime('%Y%m%d-%H%M%S')}.json")
    json.dump(results, open(out, 'w'), ensure_ascii=False, indent=1)
    print(out)
