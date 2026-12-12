"""Follow-up checks for both papers (latest DBMS versions, containers pg_latest, mysql_latest, mariadb_latest).

1. union_min_limit  -- UNION (scheme (3)): minimal iteration limit without error/warning in MySQL and MariaDB,
                       with and without an index on e(p); prediction 1+r (r -- largest shortest distance).
2. multi_plans      -- several recursive SELECTs (multi_recursive.py data): minimal limit and execution plans
                       in MySQL (EXPLAIN FORMAT=TREE, EXPLAIN ANALYZE) and MariaDB (EXPLAIN/ANALYZE FORMAT=JSON),
                       with and without an index; PostgreSQL plan of the DISTINCT query (HashAggregate position).
3. aggregates       -- aggregate and window functions in the recursive member: default configuration and,
                       in MariaDB, standard_compliant_cte = 0.
4. pg_multi_forms   -- PostgreSQL: two syntactic forms of several recursive SELECTs.
5. cyclic_limits    -- cyclic variants of the hierarchy and the acyclic graph (N = 10^4) from the paper on static
                       analysis: MySQL error / MariaDB partial result at an iteration limit, and the partial row
                       count compared with the exact count of scheme (2) computed in Python.

Run: python3 -I followup_checks.py path/to/go-basic.obo
Output: results/followup_<date-time>.json.
"""
import collections, datetime, json, os, re, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(1, os.path.join(HERE, '..', 'static-analysis'))
from large_graph import run_metadata, parents, algorithm1, Q_HIER
from dag_graph import edges as dag_edges, algorithm1_dag
from go_graph import parse, ROOTS
import distinct_union as du
import multi_recursive as mr

TIMEOUT_S = 120
PG = ['docker', 'exec', '-i', 'pg_latest', 'psql', '-X', '-U', 'postgres', '-A', '-t', '-q']
MY = {'MySQL': ('mysql_latest', 'mysql', 'cte_max_recursion_depth', 'max_execution_time', TIMEOUT_S * 1000),
      'MariaDB': ('mariadb_latest', 'mariadb', 'max_recursive_iterations', 'max_statement_time', TIMEOUT_S)}
LIMIT_CODES = r'\b(1931|3636)\b'
TIMEOUT_CODES = r'\b(1969|3024)\b'


def clean(s):
    return '\n'.join(l for l in s.splitlines() if 'Using a password' not in l).strip()


def my(db, sql):
    container, client = MY[db][:2]
    p = subprocess.run(['docker', 'exec', '-i', container, client, '-uroot', '-pcte', '-N', '--force'],
                       input=sql, capture_output=True, text=True)
    return clean(p.stdout), clean(p.stderr)


def pg(sql):
    p = subprocess.run(PG, input=sql, capture_output=True, text=True)
    return p.stdout.strip(), '\n'.join(l for l in p.stderr.splitlines() if not l.startswith('NOTICE')).strip()


def insert_sql(rows, lit=str):
    return ''.join('INSERT INTO e VALUES ' + ','.join('(' + ','.join(lit(x) for x in r) + ')'
                                                     for r in rows[i:i + 5000]) + ';\n'
                   for i in range(0, len(rows), 5000))


def classify(so, se):
    txt = so + '\n' + se
    if re.search(TIMEOUT_CODES, txt):
        return 'timeout'
    if re.search(LIMIT_CODES, txt):
        return 'limit'
    if se:
        return 'error'
    return 'ok'


def ints(so):
    m = re.findall(r'^\s*(\d+)(?:\t(\d+))?\s*$', so, re.M)
    return [int(x) for x in m[0] if x] if m else None


def min_limit(db, dbname, q, hi=1000):
    """Minimal iteration limit at which q completes without error or warning (binary search)."""
    var, tvar, tval = MY[db][2:]
    def at(k):
        so, se = my(db, f"USE {dbname}; SET SESSION {tvar} = {tval}; SET SESSION {var} = {k}; {q}; SHOW WARNINGS;")
        return classify(so, se), so, se
    st, so, se = at(hi)
    out = {'status_at_hi': st, 'result_at_hi': ints(so), 'hi': hi}
    if st != 'ok':
        out['stdout'], out['stderr'] = so[-300:], se[-300:]
        return out
    lo, top = 1, hi
    while lo < top:
        mid = (lo + top) // 2
        if at(mid)[0] == 'ok':
            top = mid
        else:
            lo = mid + 1
    below = at(lo - 1) if lo > 1 else None
    out.update(min_limit=lo, below={'limit': lo - 1, 'status': below[0], 'result': ints(below[1]),
                                    'stdout': below[1][-250:]} if below else None)
    return out


# ---------------------------------------------------------------- 1. UNION without an index
def union_min_limit(go_path):
    terms, isa, _ = parse(go_path)
    go = [(p, c) for c, p in isa]
    cases = {'A_dup_edge': (['a', 'b'], [('a', 'c'), ('a', 'c'), ('b', 'c'), ('c', 'd')], False),
             'diamonds_k10': (['v0'], du.diamonds(10), False),
             'cycle_123': ([1], [(1, 2), (2, 3), (3, 1)], True)}
    for ns, r in ROOTS.items():
        cases[f'GO_{ns}'] = ([r], go, True)
    res = {}
    for name, (anchor, rows, num) in cases.items():
        pred = du.predict(rows, anchor)['union']
        q = du.queries(anchor, num, cast=True)['union']
        typ = 'BIGINT' if num else 'VARCHAR(20)'
        lit = str if num else (lambda v: f"'{v}'")
        rec = {'prediction': pred}
        for db in MY:
            for index in (True, False):
                my(db, f"CREATE DATABASE IF NOT EXISTS cte_fu; USE cte_fu; DROP TABLE IF EXISTS e;\n"
                       f"CREATE TABLE e (p {typ}, c {typ}{', KEY (p)' if index else ''});\n"
                       f"{insert_sql(rows, lit)}ANALYZE TABLE e;\n")
                rec[f"{db}/{'index' if index else 'no_index'}"] = min_limit(db, 'cte_fu', q)
        res[name] = rec
        print('union', name, pred, {k: (v.get('min_limit'), v['status_at_hi'], v['result_at_hi'])
                                    for k, v in rec.items() if '/' in k}, file=sys.stderr, flush=True)
    for db in MY:
        my(db, "DROP DATABASE IF EXISTS cte_fu;")
    return res


# ---------------------------------------------------------------- 2. plans for several recursive SELECTs
def multi_plans():
    wanted = {'chain_12x5', 'chain_123x4', 'diamonds_k10', 'chain_21x5'}
    res = {}
    for name, rows, anchor, m in mr.datasets(None):
        if name not in wanted:
            continue
        pred = mr.predict(rows, anchor, m)
        q = mr.query(anchor, m, cast=True)
        rec = {'prediction': pred}
        for db in MY:
            for index in (False, True):
                my(db, f"CREATE DATABASE IF NOT EXISTS cte_fu; USE cte_fu; DROP TABLE IF EXISTS e;\n"
                       f"CREATE TABLE e (p BIGINT, c BIGINT, t INT{', KEY (p)' if index else ''});\n"
                       f"{insert_sql(rows)}ANALYZE TABLE e;\n")
                r = min_limit(db, 'cte_fu', q)
                pre = f"USE cte_fu; SET SESSION {MY[db][2]} = 1000;"
                if db == 'MySQL':
                    r['explain_tree'] = my(db, f"{pre} EXPLAIN FORMAT=TREE {q};")[0].replace('\\n', '\n')
                    r['explain_analyze'] = my(db, f"{pre} EXPLAIN ANALYZE {q};")[0].replace('\\n', '\n')
                else:
                    r['explain_json'] = my(db, f"{pre} EXPLAIN FORMAT=JSON {q};")[0].replace('\\n', '\n')
                    r['analyze_json'] = my(db, f"{pre} ANALYZE FORMAT=JSON {q};")[0].replace('\\n', '\n')
                rec[f"{db}/{'index' if index else 'no_index'}"] = r
        res[name] = rec
        print('multi', name, {k: pred.get(k) for k in ('iterations', 'R', 'L')},
              {k: v.get('min_limit') for k, v in rec.items() if '/' in k}, file=sys.stderr, flush=True)
    for db in MY:
        my(db, "DROP DATABASE IF EXISTS cte_fu;")
    # PostgreSQL: DISTINCT in the recursive member, data A
    rows = [('a', 'c'), ('a', 'c'), ('b', 'c'), ('c', 'd')]
    q = du.queries(['a', 'b'], False)['distinct']
    so, se = pg(du.pg_load(rows, False) + f"EXPLAIN (ANALYZE, COSTS OFF, TIMING OFF) {q};\n")
    res['pg_distinct_plan_A'] = {'query': q, 'plan': so, 'stderr': se}
    return res


# ---------------------------------------------------------------- 3. aggregates and window functions
AGG = "WITH RECURSIVE h(n) AS (SELECT 1 UNION ALL SELECT MAX(n) + 1 FROM h WHERE n < 5) SELECT * FROM h"
WIN = ("WITH RECURSIVE h(n, r) AS (SELECT 1, 1 UNION ALL "
       "SELECT n + 1, ROW_NUMBER() OVER (ORDER BY n) FROM h WHERE n < 5) SELECT * FROM h")


def aggregates():
    res = {}
    for db in MY:
        for label, pre in (('default', ''), ('standard_compliant_cte_0', 'SET SESSION standard_compliant_cte = 0;')):
            if db == 'MySQL' and label != 'default':
                continue
            for qn, q in (('aggregate', AGG), ('window', WIN)):
                tvar, tval = MY[db][3], (10 if db == 'MariaDB' else 10000)
                so, se = my(db, f"SET SESSION {tvar} = {tval}; {pre} {q}; SHOW WARNINGS;")
                res[f"{db}/{label}/{qn}"] = {'status': classify(so, se), 'stdout': so[-300:], 'stderr': se[-300:]}
        res[f"{db}/standard_compliant_cte_value"] = my(db, "SELECT @@standard_compliant_cte;")
    for qn, q in (('aggregate', AGG), ('window', WIN.replace('SELECT 1, 1 ', 'SELECT 1, 1::bigint '))):
        so, se = pg(f"SET statement_timeout = '10s'; {q};")
        res[f"PostgreSQL/default/{qn}"] = {'stdout': so[-300:], 'stderr': se[-300:]}
    return res


# ---------------------------------------------------------------- 4. PostgreSQL forms
def pg_multi_forms():
    rows, anchor = mr.chain([1, 2] * 5)
    load = ("DROP TABLE IF EXISTS e; CREATE TABLE e (p bigint, c bigint, t int);\n"
            + insert_sql(rows))
    r1 = "SELECT e.c, h.d + 1 FROM e JOIN h ON e.p = h.id WHERE e.t = 1"
    r2 = "SELECT e.c, h.d + 1 FROM e JOIN h ON e.p = h.id WHERE e.t = 2"
    forms = {'flat': f"WITH RECURSIVE h(id, d) AS (SELECT 0, 0 UNION ALL {r1} UNION ALL {r2}) SELECT COUNT(*), MAX(d) FROM h",
             'parenthesized': f"WITH RECURSIVE h(id, d) AS (SELECT 0, 0 UNION ALL ({r1} UNION ALL {r2})) SELECT COUNT(*), MAX(d) FROM h"}
    res = {}
    for k, q in forms.items():
        so, se = pg(load + q + ';\n')
        res[k] = {'query': q, 'stdout': so[-300:], 'stderr': se[-400:]}
    return res


# ---------------------------------------------------------------- 5. cyclic variants with an iteration limit
def layers_count(E, extra, k):
    """Exact row count of scheme (2) after k layers (anchor + k-1 recursive steps), root 1, edges (child, parent)."""
    ch = collections.defaultdict(list)
    for v, p in E + [extra]:
        ch[p].append(v)
    layer, tot, out = {1: 1}, 0, []
    for _ in range(k):
        tot += sum(layer.values()); out.append(tot)
        nxt = collections.Counter()
        for u, m in layer.items():
            for w in ch.get(u, []):
                nxt[w] += m
        layer = nxt
    return out


def cyclic_limits():
    res = {}
    par = parents(10 ** 4)
    H = [(v, p) for v, p in par.items() if p is not None]
    a = algorithm1(par)
    D = dag_edges(10 ** 4, 2)
    b = algorithm1_dag(D)
    plans = {'hierarchy_1e4': (H, a, [10 * a['iterations']]),
             'dag_1e4_m2': (D, b, [a_ for a_ in (10, 15, 20)])}
    for name, (E, alg, limits) in plans.items():
        extra = (1, alg['deepest'])
        counts = layers_count(E, extra, max(limits) + 2)
        rec = {'acyclic_prediction': alg, 'limits': {}}
        for db in MY:
            var, tvar, tval = MY[db][2:]
            my(db, "CREATE DATABASE IF NOT EXISTS cte_fu; USE cte_fu; DROP TABLE IF EXISTS e;\n"
                   "CREATE TABLE e (id BIGINT, manager_id BIGINT, KEY (manager_id));\n"
                   f"{insert_sql(E)}INSERT INTO e VALUES (1, {alg['deepest']});\nANALYZE TABLE e;\n")
            for k in limits:
                so, se = my(db, f"USE cte_fu; SET SESSION {tvar} = {tval}; SET SESSION {var} = {k}; {Q_HIER}; SHOW WARNINGS;")
                rec['limits'][f'{db}/{k}'] = {'status': classify(so, se), 'result': ints(so),
                                              'stdout': so[-250:], 'stderr': se[-250:]}
        rec['predicted_rows_after_layers'] = {str(i + 1): c for i, c in enumerate(counts)}
        res[name] = rec
        print('cyclic', name, {k: (v['status'], v['result']) for k, v in rec['limits'].items()},
              file=sys.stderr, flush=True)
    for db in MY:
        my(db, "DROP DATABASE IF EXISTS cte_fu;")
    return res


def digests():
    out = {}
    for c in ('pg_latest', 'mysql_latest', 'mariadb_latest'):
        img = subprocess.run(['docker', 'inspect', '--format', '{{.Image}}', c], capture_output=True, text=True).stdout.strip()
        rd = subprocess.run(['docker', 'image', 'inspect', '--format', '{{json .RepoDigests}}', img],
                            capture_output=True, text=True).stdout.strip()
        out[c] = {'image_id': img, 'repo_digests': json.loads(rd or '[]')}
    return out


if __name__ == '__main__':
    go_path = sys.argv[1]
    res = {'_meta': dict(run_metadata(), script='followup_checks.py', timeout_s=TIMEOUT_S,
                         go_file=os.path.basename(go_path), containers=digests(),
                         versions={'PostgreSQL': pg('SHOW server_version;')[0],
                                   'MySQL': my('MySQL', 'SELECT VERSION();')[0],
                                   'MariaDB': my('MariaDB', 'SELECT VERSION();')[0]})}
    only = set(sys.argv[2:])
    for name, fn in (('aggregates', aggregates), ('pg_multi_forms', pg_multi_forms), ('multi_plans', multi_plans),
                     ('union_min_limit', lambda: union_min_limit(go_path)), ('cyclic_limits', cyclic_limits)):
        if only and name not in only:
            continue
        res[name] = fn()
    os.makedirs(os.path.join(HERE, 'results'), exist_ok=True)
    out = os.path.join(HERE, 'results', f"followup_{datetime.datetime.now():%Y%m%d-%H%M%S}.json")
    json.dump(res, open(out, 'w'), ensure_ascii=False, indent=1)
    print(out)
