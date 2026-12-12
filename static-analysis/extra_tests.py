"""Auxiliary measurements for the paper on static analysis that previously had no saved output.

1. Integer overflow in a recursive query: n is doubled for 70 steps. For each DBMS
   the error, or the type and value at steps 62-64 and 70, is recorded.
2. Step 3 of Algorithm 1: the CHECK constraint (manager_id < id) prevents creating a cycle
   (the root cannot be assigned a manager).
3. Full construction of the transitive closure tc (reach/tc listing, UNION, COUNT(*) of all pairs)
   in PostgreSQL and SQLite for N = 100 000, on the tree and on the cyclic variant, median of REPEAT.

Run: python3 -I extra_tests.py      Output: results/extra_<date-time>.json
Requires the same PostgreSQL and the mysql_cte, mariadb_cte containers as large_graph.py.
"""
import datetime, json, os, re, sqlite3, statistics, subprocess, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from large_graph import K, algorithm1, parents, run_metadata

REPEAT = 3
N = 100_000
PSQL = ['psql', '-X', '-U', 'postgres', '-h', 'localhost', '-w', '-A', '-t', '-q']
TC = ("WITH RECURSIVE reach(id) AS (SELECT id FROM e WHERE id = 1 "
      "UNION SELECT e.id FROM reach JOIN e ON e.manager_id = reach.id), "
      "tc(src, dst) AS (SELECT r.id, e.id FROM reach r JOIN e ON e.manager_id = r.id "
      "UNION SELECT tc.src, e.id FROM tc JOIN e ON e.manager_id = tc.dst) "
      "SELECT COUNT(*), SUM(CASE WHEN src = dst THEN 1 ELSE 0 END) FROM tc")


def overflow_query(start, typeof):
    return (f"WITH RECURSIVE r(n, k) AS (SELECT {start}, 0 UNION ALL SELECT n * 2, k + 1 FROM r WHERE k < 70) "
            f"SELECT k, {typeof}, n FROM r WHERE k IN (30, 31, 62, 63, 64, 70) ORDER BY k")


CHECK_SQL = ["CREATE TABLE e_chk (id INT PRIMARY KEY, manager_id INT, CHECK (manager_id < id))",
             "INSERT INTO e_chk VALUES (1, NULL), (2, 1), (3, 2)",
             "UPDATE e_chk SET manager_id = 3 WHERE id = 1"]


def psql(sql):
    p = subprocess.run(PSQL, input=sql, capture_output=True, text=True)
    return {'stdout': p.stdout.strip(), 'stderr': p.stderr.strip()}


def docker_sql(container, client, sql):
    p = subprocess.run(['docker', 'exec', '-i', container, client, '-uroot', '-pcte', '-N', '--force'],
                       input=sql, capture_output=True, text=True)
    err = '\n'.join(l for l in p.stderr.splitlines() if 'Using a password' not in l)
    return {'stdout': p.stdout.strip(), 'stderr': err.strip()}


def overflow():
    out = {}
    out['PostgreSQL'] = {t: psql(overflow_query(f"CAST(1 AS {t})", 'pg_typeof(n)') + ';')
                         for t in ('integer', 'bigint', 'numeric')}
    c = sqlite3.connect(':memory:')
    try:
        out['SQLite'] = {'integer': {'rows': c.execute(overflow_query('1', 'typeof(n)')).fetchall()}}
    except sqlite3.Error as e:
        out['SQLite'] = {'integer': {'error': str(e)}}
    for name, cont, cl in (('MySQL', 'mysql_cte', 'mysql'), ('MariaDB', 'mariadb_cte', 'mariadb')):
        out[name] = {'bigint': docker_sql(cont, cl, overflow_query('CAST(1 AS SIGNED)', "'bigint'") + ';')}
    return out


def check_constraint():
    out = {}
    pg_sql = [CHECK_SQL[0].replace('CREATE TABLE', 'CREATE TEMP TABLE')] + CHECK_SQL[1:]
    out['PostgreSQL'] = psql(';\n'.join(pg_sql) + ';\nSELECT * FROM e_chk ORDER BY id;\n')
    c = sqlite3.connect(':memory:')
    c.execute(CHECK_SQL[0]); c.execute(CHECK_SQL[1])
    try:
        c.execute(CHECK_SQL[2]); out['SQLite'] = {'update': 'accepted'}
    except sqlite3.Error as e:
        out['SQLite'] = {'update': 'rejected', 'error': str(e)}
    out['SQLite']['rows'] = c.execute('SELECT * FROM e_chk ORDER BY id').fetchall()
    for name, cont, cl in (('MySQL', 'mysql_cte', 'mysql'), ('MariaDB', 'mariadb_cte', 'mariadb')):
        out[name] = docker_sql(cont, cl, 'CREATE DATABASE IF NOT EXISTS cte_chk; USE cte_chk; DROP TABLE IF EXISTS e_chk;\n'
                               + ';\n'.join(CHECK_SQL) + ';\nSELECT * FROM e_chk ORDER BY id;\nDROP DATABASE cte_chk;\n')
    return out


def tc_full():
    par = parents(N)
    deepest = algorithm1(par)['deepest']
    out = {'N': N, 'deepest': deepest}
    # SQLite
    c = sqlite3.connect(':memory:')
    c.execute('CREATE TABLE e (id INTEGER PRIMARY KEY, manager_id INTEGER)')
    c.executemany('INSERT INTO e VALUES (?, ?)', par.items())
    c.execute('CREATE INDEX e_m ON e (manager_id)')
    res = {}
    for variant in ('tree', 'cyclic'):
        if variant == 'cyclic':
            c.execute('UPDATE e SET manager_id = ? WHERE id = 1', (deepest,))
        ts, r = [], None
        for _ in range(REPEAT):
            t = time.perf_counter(); r = c.execute(TC).fetchone(); ts.append(time.perf_counter() - t)
        res[variant] = {'pairs': r[0], 'cycle_pairs': r[1], 't': statistics.median(ts), 'runs': ts}
    out['SQLite'] = dict(res, version=sqlite3.sqlite_version)
    # PostgreSQL
    sql = (f"CREATE TEMP TABLE e AS SELECT 1::bigint AS id, NULL::bigint AS manager_id\n"
           f"  UNION ALL SELECT g, 1 + (g::bigint * {K}) % (g - 1) FROM generate_series(2, {N}) g;\n"
           "CREATE INDEX ON e (manager_id); CREATE UNIQUE INDEX ON e (id); ANALYZE e;\n\\timing on\n"
           + '\n'.join([TC + ';'] * REPEAT) + "\n\\timing off\n"
           f"UPDATE e SET manager_id = {deepest} WHERE id = 1;\n\\timing on\n" + '\n'.join([TC + ';'] * REPEAT) + "\n")
    p = subprocess.run(PSQL, input=sql, capture_output=True, text=True)
    lines = [l for l in p.stdout.splitlines() if l.strip()]
    times = [float(re.search(r'Time: ([\d.]+) ms', l).group(1)) / 1000 for l in lines if l.startswith('Time:')]
    vals = [l for l in lines if re.fullmatch(r'\d+\|\d+', l)]
    pg = {}
    for k, variant in enumerate(('tree', 'cyclic')):
        pairs, cyc = map(int, vals[k * REPEAT].split('|'))
        ts = times[k * REPEAT:(k + 1) * REPEAT]
        pg[variant] = {'pairs': pairs, 'cycle_pairs': cyc, 't': statistics.median(ts), 'runs': ts}
    pg['version'] = subprocess.run(PSQL + ['-c', 'SHOW server_version'], capture_output=True, text=True).stdout.strip()
    out['PostgreSQL'] = pg
    return out


if __name__ == '__main__':
    results = {'_meta': dict(run_metadata(), script='extra_tests.py', repeat=REPEAT)}
    for name, fn in (('overflow', overflow), ('check_constraint', check_constraint), ('tc_full', tc_full)):
        results[name] = fn()
        print(name, json.dumps(results[name], ensure_ascii=False)[:1500], file=sys.stderr, flush=True)
    res_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'results')
    os.makedirs(res_dir, exist_ok=True)
    out = os.path.join(res_dir, f"extra_{datetime.datetime.now().strftime('%Y%m%d-%H%M%S')}.json")
    json.dump(results, open(out, 'w'), ensure_ascii=False, indent=1)
    print(out)
