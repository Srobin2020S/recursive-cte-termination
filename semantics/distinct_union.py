"""DISTINCT in the recursive member and the iteration count for UNION (paper on semantics).

Predictions (without running queries), graph of the edge relation e(p, c) with possible duplicate rows:
  union_all   -- scheme (2): multiplicities = sums of walk weights, L+1 iterations;
  pg_distinct -- t_{i+1} = pi(f(t_i)): layer k -- vertices reached by a walk of length exactly k;
  row_distinct-- t_{i+1} = U_u m(u) pi(f({u})): walks in the graph with edge weights truncated to 1;
  union       -- scheme (3): breadth-first search layers, 1 + largest shortest distance iterations.
Non-termination is predicted if a cycle is reachable from the anchor.

Verification: the same queries in PostgreSQL, SQLite, MySQL, MariaDB (latest versions, containers
pg_latest, mysql_latest, mariadb_latest; SQLite -- library from LD_LIBRARY_PATH).
Data: A -- a->c (twice), b->c, c->d, anchor {a, b}; diamonds k=10; cycle 1->2->3->1; Gene Ontology (is_a);
Gene Ontology with repeated rows: each edge to a term whose number is divisible by 5 is stored twice
(distinguishes the SQLite scheme from scheme (2), since edges of weight 2 appear).

Run: LD_LIBRARY_PATH=<directory with libsqlite3.so.0> python3 -I distinct_union.py path/to/go-basic.obo
Output: results/distinct_union_<date-time>.json.
"""
import collections, datetime, json, os, re, sqlite3, subprocess, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(1, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'static-analysis'))  # large_graph, go_graph
from large_graph import run_metadata
from go_graph import parse, ROOTS

TIMEOUT_S = 10
PG = ['docker', 'exec', '-i', 'pg_latest', 'psql', '-X', '-U', 'postgres', '-A', '-t', '-q']


# ---------------------------------------------------------------- predictions
def succ(rows):
    s = collections.defaultdict(collections.Counter)
    for p, c in rows:
        s[p][c] += 1
    return s


def reachable_cycle(S, start):
    """Whether a cycle is reachable from the set start (three-colour depth-first search, without recursion)."""
    color = {}
    for s0 in start:
        if s0 in color:
            continue
        stack = [(s0, iter(S[s0]))]; color[s0] = 1
        while stack:
            u, it = stack[-1]
            v = next(it, None)
            if v is None:
                color[u] = 2; stack.pop()
            elif color.get(v) == 1:
                return True
            elif v not in color:
                color[v] = 1; stack.append((v, iter(S[v])))
    return False


def predict(rows, anchor):
    S = succ(rows)
    t1 = collections.Counter(anchor)
    if reachable_cycle(S, set(t1)):
        bfs = {u: 0 for u in t1}; layer = list(t1)
        while layer:
            nxt = []
            for u in layer:
                for v in S[u]:
                    if v not in bfs:
                        bfs[v] = bfs[u] + 1; nxt.append(v)
            layer = nxt
        return {'cycle': True, 'union': {'rows': len(bfs), 'iterations': 1 + max(bfs.values())}}
    out = {'cycle': False}
    # union_all and row_distinct: layer multiplicities
    for name, w in (('union_all', lambda m: m), ('row_distinct', lambda m: 1)):
        layer, rows_total, it = t1.copy(), 0, 0
        while layer:
            rows_total += sum(layer.values()); it += 1
            nxt = collections.Counter()
            for u, m in layer.items():
                for v, k in S[u].items():
                    nxt[v] += m * w(k)
            layer = nxt
        out[name] = {'rows': rows_total, 'iterations': it}
    # pg_distinct: anchor with multiplicities, then sets
    rows_total, it, layer = sum(t1.values()), 1, set(t1)
    while True:
        nxt = {v for u in layer for v in S[u]}
        if not nxt:
            break
        rows_total += len(nxt); it += 1; layer = nxt
    out['pg_distinct'] = {'rows': rows_total, 'iterations': it}
    # union: breadth-first search
    bfs = {u: 0 for u in t1}; layer = list(t1)
    while layer:
        nxt = []
        for u in layer:
            for v in S[u]:
                if v not in bfs:
                    bfs[v] = bfs[u] + 1; nxt.append(v)
        layer = nxt
    out['union'] = {'rows': len(bfs), 'iterations': 1 + max(bfs.values())}
    return out


# ---------------------------------------------------------------- queries
def lit(a, num, cast):
    # in MySQL and MariaDB the anchor determines the recursive CTE column type, so strings are widened explicitly
    return str(a) if num else (f"CAST('{a}' AS CHAR(20))" if cast else f"'{a}'")


def queries(anchor, num, cast=False):
    a = ' UNION ALL '.join(f"SELECT {lit(x, num, cast)}, 0" for x in anchor)
    a1 = ' UNION '.join(f"SELECT {lit(x, num, cast)}" for x in anchor)   # MariaDB does not allow mixing ALL and DISTINCT
    rec = "FROM e JOIN h ON e.p = h.id"
    return {
        'union_all': f"WITH RECURSIVE h(id, d) AS ({a} UNION ALL SELECT e.c, h.d + 1 {rec}) SELECT COUNT(*), MAX(d) + 1 FROM h",
        'distinct': f"WITH RECURSIVE h(id, d) AS ({a} UNION ALL SELECT DISTINCT e.c, h.d + 1 {rec}) SELECT COUNT(*), MAX(d) + 1 FROM h",
        'union': f"WITH RECURSIVE h(id) AS ({a1} UNION SELECT e.c {rec}) SELECT COUNT(*) FROM h",
    }


def parse_int_row(text):
    m = re.findall(r'^\s*(\d+)(?:[|\t](\d+))?\s*$', text, re.M)
    return [int(x) for x in m[-1] if x] if m else None


# ---------------------------------------------------------------- PostgreSQL
def pg_run(sql):
    return subprocess.run(PG, input=sql, capture_output=True, text=True)


def pg_load(rows, num):
    typ = 'integer' if num else 'text'
    data = '\n'.join(f"{p}\t{c}" for p, c in rows)
    return (f"DROP TABLE IF EXISTS e; CREATE TABLE e (p {typ}, c {typ});\nCOPY e FROM STDIN;\n{data}\n\\.\n"
            "CREATE INDEX ON e (p); ANALYZE e;\n")


def pg_loops(node):
    if node.get('Node Type') == 'WorkTable Scan':
        yield node['Actual Loops']
    for ch in node.get('Plans', []):
        yield from pg_loops(ch)


def run_pg(rows, anchor, num):
    out = {}
    for name, q in queries(anchor, num).items():
        p = pg_run(pg_load(rows, num) + f"SET statement_timeout = '{TIMEOUT_S}s';\n{q};\n")
        if 'statement timeout' in p.stderr:
            out[name] = {'timeout_s': TIMEOUT_S}; continue
        err = '\n'.join(l for l in p.stderr.splitlines() if l.strip() and not l.startswith('NOTICE'))
        if p.returncode or err:
            out[name] = {'error': err[-300:]}; continue
        r = parse_int_row(p.stdout)
        e = pg_run(pg_load(rows, num) + f"EXPLAIN (ANALYZE, TIMING OFF, FORMAT JSON) {q};\n")
        plan = json.loads(e.stdout[e.stdout.index('['):e.stdout.rindex(']') + 1])
        out[name] = {'rows': r[0], 'depth_iterations': r[1] if len(r) > 1 else None,
                     'worktable_loops': list(pg_loops(plan[0]['Plan']))}
    out['version'] = pg_run("SHOW server_version;").stdout.strip()
    return out


# ---------------------------------------------------------------- SQLite
def run_sqlite(rows, anchor, num):
    c = sqlite3.connect(':memory:')
    c.execute('CREATE TABLE e (p, c)'); c.executemany('INSERT INTO e VALUES (?, ?)', rows)
    c.execute('CREATE INDEX e_p ON e (p)')
    out = {}
    for name, q in queries(anchor, num).items():
        deadline = time.monotonic() + TIMEOUT_S
        c.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10000)
        try:
            r = c.execute(q).fetchone()
            out[name] = {'rows': r[0], 'depth_iterations': r[1] if len(r) > 1 else None}
        except sqlite3.OperationalError as ex:
            out[name] = {'timeout_s': TIMEOUT_S} if 'interrupted' in str(ex) else {'error': str(ex)}
        c.set_progress_handler(None, 0)
    out['version'] = sqlite3.sqlite_version
    return out


# ---------------------------------------------------------------- MySQL / MariaDB
def run_my(rows, anchor, num, container, client, var, tvar, tval, pred_union_iter):
    def run(sql):
        return subprocess.run(['docker', 'exec', '-i', container, client, '-uroot', '-pcte', '-N', '--force'],
                              input=sql, capture_output=True, text=True)
    typ = 'BIGINT' if num else 'VARCHAR(20)'
    lit = (lambda v: str(v)) if num else (lambda v: f"'{v}'")
    ins = ''.join('INSERT INTO e VALUES ' + ','.join(f"({lit(p)},{lit(c)})" for p, c in rows[i:i + 5000]) + ';\n'
                  for i in range(0, len(rows), 5000))
    setup = (f"CREATE DATABASE IF NOT EXISTS cte_du; USE cte_du; DROP TABLE IF EXISTS e;\n"
             f"CREATE TABLE e (p {typ}, c {typ}, KEY (p));\n{ins}ANALYZE TABLE e;\n")
    run(setup)
    clean = lambda s: '\n'.join(l for l in s.splitlines() if 'Using a password' not in l).strip()
    out = {}
    for name, q in queries(anchor, num, cast=True).items():
        res = {}
        tl = f"SET SESSION {tvar} = {tval};"
        for mode, pre in (('default_limit', tl), ('no_limit', f"SET SESSION {var} = 4294967295; {tl}")):
            p = run(f"USE cte_du; {pre} {q}; SHOW WARNINGS;")
            res[mode] = {'stdout': clean(p.stdout)[:400], 'stderr': clean(p.stderr)[-400:]}
        out[name] = res
    if pred_union_iter:   # minimal limit without error/warning for UNION
        q = queries(anchor, num, cast=True)['union']; lim = {}
        for k in (pred_union_iter - 1, pred_union_iter):
            p = run(f"USE cte_du; SET SESSION {tvar} = {tval}; SET SESSION {var} = {k}; {q}; SHOW WARNINGS;")
            lim[k] = {'stdout': clean(p.stdout)[:300], 'stderr': clean(p.stderr)[-300:]}
        out['union_limits'] = lim
    out['version'] = run("SELECT VERSION();").stdout.strip()
    run("DROP DATABASE cte_du;")
    return out


# ---------------------------------------------------------------- data
def diamonds(k):
    r = []
    for j in range(k):
        r += [(f'v{j}', f'x{j}'), (f'v{j}', f'y{j}'), (f'x{j}', f'v{j+1}'), (f'y{j}', f'v{j+1}')]
    return r


if __name__ == '__main__':
    go_path = sys.argv[1]
    terms, isa, _ = parse(go_path)
    go_rows = [(p, c) for c, p in isa]          # edge parent -> child
    cases = {
        'A_dup_edge': (['a', 'b'], [('a', 'c'), ('a', 'c'), ('b', 'c'), ('c', 'd')], False),
        'diamonds_k10': (['v0'], diamonds(10), False),
        'cycle_123': ([1], [(1, 2), (2, 3), (3, 1)], True),
    }
    for ns, r in ROOTS.items():
        cases[f'GO_{ns}'] = ([r], go_rows, True)
    go_dup = go_rows + [(p, c) for p, c in go_rows if c % 5 == 0]
    for ns, r in ROOTS.items():
        cases[f'GOdup5_{ns}'] = ([r], go_dup, True)
    results = {'_meta': dict(run_metadata(), script='distinct_union.py', timeout_s=TIMEOUT_S, repeat=None, K=None,
                             go_file=os.path.basename(go_path))}
    for name, (anchor, rows, num) in cases.items():
        pred = predict(rows, anchor)
        rec = {'anchor': anchor, 'edges': len(rows), 'prediction': pred}
        rec['PostgreSQL'] = run_pg(rows, anchor, num)
        rec['SQLite'] = run_sqlite(rows, anchor, num)
        if True:
            rec['MySQL'] = run_my(rows, anchor, num, 'mysql_latest', 'mysql', 'cte_max_recursion_depth',
                                  'max_execution_time', TIMEOUT_S * 1000, pred['union']['iterations'])
            rec['MariaDB'] = run_my(rows, anchor, num, 'mariadb_latest', 'mariadb', 'max_recursive_iterations',
                                    'max_statement_time', TIMEOUT_S, pred['union']['iterations'])
        results[name] = rec
        print(name, json.dumps(pred), file=sys.stderr, flush=True)
    d = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'results')
    out = os.path.join(d, f"distinct_union_{datetime.datetime.now().strftime('%Y%m%d-%H%M%S')}.json")
    json.dump(results, open(out, 'w'), ensure_ascii=False, indent=1)
    print(out)
