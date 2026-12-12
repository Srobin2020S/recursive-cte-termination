"""Restrictions on the recursive member that the paper on semantics states without its own test:
DISTINCT in MySQL, multiple recursive SELECTs, non-deterministic functions in the recursive member.
For each DBMS the result or the error is recorded.

Run: python3 -I restrictions_tests.py      Output: results/restrictions_<date-time>.json
Requires PostgreSQL on localhost and containers mysql_cte, mariadb_cte (as for large_graph.py).
Other containers can be set via the environment variables CTE_PG_CONTAINER (psql then runs inside it),
CTE_MYSQL_CONTAINER and CTE_MARIADB_CONTAINER, e.g. for the latest DBMS versions.
"""
import datetime, json, os, sqlite3, subprocess, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(1, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'static-analysis'))  # large_graph, go_graph
from large_graph import run_metadata

PG_CONTAINER = os.environ.get('CTE_PG_CONTAINER')
PSQL = (['docker', 'exec', '-i', PG_CONTAINER, 'psql', '-X', '-U', 'postgres', '-A', '-t', '-q'] if PG_CONTAINER
        else ['psql', '-X', '-U', 'postgres', '-h', 'localhost', '-w', '-A', '-t', '-q'])
MYSQL_C = os.environ.get('CTE_MYSQL_CONTAINER', 'mysql_cte')
MARIADB_C = os.environ.get('CTE_MARIADB_CONTAINER', 'mariadb_cte')

TESTS = {
    'distinct': "WITH RECURSIVE h(n) AS (SELECT 1 UNION ALL SELECT DISTINCT n + 1 FROM h WHERE n < 3) "
                "SELECT COUNT(*) FROM h",
    'two_recursive_selects': "WITH RECURSIVE h(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM h WHERE n < 3 "
                             "UNION ALL SELECT n + 10 FROM h WHERE n < 3) SELECT COUNT(*) FROM h",
    'nondeterministic': "WITH RECURSIVE h(n, r) AS (SELECT 1, {zero} UNION ALL SELECT n + 1, {rnd} FROM h WHERE n < 3) "
                        "SELECT COUNT(*) FROM h",
}
FUNCS = {'PostgreSQL': ('CAST(0 AS double precision)', 'random()'), 'SQLite': ('0.0', 'random()'),
         'MySQL': ('0e0', 'RAND()'), 'MariaDB': ('0e0', 'RAND()')}


def q(name, dbms):
    zero, rnd = FUNCS[dbms]
    return TESTS[name].format(zero=zero, rnd=rnd)


def pg(sql):
    p = subprocess.run(PSQL + ['-c', sql], capture_output=True, text=True)
    return {'result': p.stdout.strip()} if p.returncode == 0 else {'error': p.stderr.strip()}


def sqlite(sql):
    try:
        return {'result': sqlite3.connect(':memory:').execute(sql).fetchall()}
    except sqlite3.Error as e:
        return {'error': str(e)}


def docker(container, client, sql):
    p = subprocess.run(['docker', 'exec', '-i', container, client, '-uroot', '-pcte', '-N'],
                       input=sql + ';', capture_output=True, text=True)
    err = '\n'.join(l for l in p.stderr.splitlines() if 'Using a password' not in l).strip()
    return {'error': err} if err else {'result': p.stdout.strip()}


if __name__ == '__main__':
    runners = {'PostgreSQL': pg, 'SQLite': sqlite,
               'MySQL': lambda s: docker(MYSQL_C, 'mysql', s),
               'MariaDB': lambda s: docker(MARIADB_C, 'mariadb', s)}
    results = {'_meta': dict(run_metadata(), script='restrictions_tests.py'),
               'versions': {'SQLite': sqlite3.sqlite_version,
                            'PostgreSQL': pg('SHOW server_version').get('result'),
                            'MySQL': docker(MYSQL_C, 'mysql', 'SELECT VERSION()').get('result'),
                            'MariaDB': docker(MARIADB_C, 'mariadb', 'SELECT VERSION()').get('result')}}
    for name in TESTS:
        results[name] = {d: dict(query=q(name, d), **fn(q(name, d))) for d, fn in runners.items()}
        print(name, {d: (r.get('result') or r.get('error'))[:120] if isinstance(r.get('result') or r.get('error'), str)
                     else r.get('result') for d, r in results[name].items()}, file=sys.stderr, flush=True)
    res_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'results')
    os.makedirs(res_dir, exist_ok=True)
    out = os.path.join(res_dir, f"restrictions_{datetime.datetime.now().strftime('%Y%m%d-%H%M%S')}.json")
    json.dump(results, open(out, 'w'), ensure_ascii=False, indent=1)
    print(out)
