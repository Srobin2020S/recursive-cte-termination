"""Experiment on real data: the is_a hierarchy of the Gene Ontology (go-basic.obo).

Graph: non-obsolete GO terms, is_a edges (child -> parent). Table e(id, manager_id)
contains a row (child, parent) per edge; the UNION ALL query goes from the anchor term
downwards, to child terms. A term may have several parents, so several paths lead to a term
and the result size greatly exceeds the number of terms.

1. For each term, dynamic programming computes the result size of the query from
   it (number of downward walks) and L. Selection rule fixed before the run: in each of the
   three namespaces -- the term with the largest result size not exceeding 10^6 rows
   (ties broken by larger L, then by smaller number).
2. Algorithm 1 (dag_graph.algorithm1_dag) from the three GO roots and from the selected terms.
3. For the selected terms -- the UNION ALL query in SQLite, PostgreSQL, MySQL, MariaDB:
   COUNT(*), MAX(depth)+1, time (median of REPEAT runs), operational iteration count.
4. For roots with predicted size above 10^8 -- a single run in PostgreSQL with
   statement_timeout = ROOT_TIMEOUT_S.

Run: python3 -I go_graph.py path/to/go-basic.obo [DBMS ...] [--repeat=R]
Output: results/go_<date-time>.json.
"""
import datetime, hashlib, json, os, re, sqlite3, statistics, subprocess, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dag_graph import algorithm1_dag
from large_graph import run_metadata

ROOTS = {'biological_process': 8150, 'molecular_function': 3674, 'cellular_component': 5575}
MAX_ROWS = 10 ** 6
ROOT_TIMEOUT_S = 60
REPEAT = 5
PSQL = ['psql', '-X', '-U', 'postgres', '-h', 'localhost', '-w', '-A', '-t', '-q']


def parse(path):
    """Non-obsolete terms (number -> namespace) and is_a edges (child, parent)."""
    terms, isa = {}, []
    for block in open(path, encoding='utf-8').read().split('\n\n'):
        if not block.startswith('[Term]'):
            continue
        if re.search(r'^is_obsolete: true$', block, re.M):
            continue
        tid = int(re.search(r'^id: GO:(\d+)$', block, re.M).group(1))
        terms[tid] = re.search(r'^namespace: (\w+)$', block, re.M).group(1)
        isa += [(tid, int(p)) for p in re.findall(r'^is_a: GO:(\d+)', block, re.M)]
    edges = [(c, p) for c, p in isa if p in terms]
    return terms, edges, len(isa) - len(edges)


def sizes_and_depths(terms, edges):
    """size(t) = 1 + sum size(children) -- number of downward walks from t; L(t) -- longest downward path."""
    children = {}
    for c, p in edges:
        children.setdefault(p, []).append(c)
    size, L, state = {}, {}, {}
    for t0 in terms:
        if t0 in size:
            continue
        stack = [(t0, iter(children.get(t0, [])))]
        state[t0] = 1
        while stack:
            t, it = stack[-1]
            c = next(it, None)
            if c is None:
                size[t] = 1 + sum(size[x] for x in children.get(t, []))
                L[t] = 1 + max((L[x] for x in children.get(t, [])), default=-1)
                state[t] = 2; stack.pop()
            elif state.get(c) == 1:
                raise ValueError(f'cycle through GO:{c:07d}')
            elif c not in state:
                state[c] = 1; stack.append((c, iter(children.get(c, []))))
    return size, L


def q_hier(root):
    return (f"WITH RECURSIVE h(id, depth) AS (SELECT {root}, 0 "
            f"UNION ALL SELECT e.id, h.depth + 1 FROM e JOIN h ON e.manager_id = h.id) "
            f"SELECT COUNT(*), MAX(depth) + 1 FROM h")


def timed_alg(edges, root):
    ts = []
    for _ in range(REPEAT):
        t = time.perf_counter(); res = algorithm1_dag(edges, root=root); ts.append(time.perf_counter() - t)
    res.update(t_alg=statistics.median(ts), t_alg_runs=ts)
    return res


def table_rows(edges):
    return edges + [(r, None) for r in ROOTS.values()]


# ---------------------------------------------------------------- SQLite
def run_sqlite(edges, anchors):
    c = sqlite3.connect(':memory:')
    c.execute('CREATE TABLE e (id INTEGER, manager_id INTEGER)')
    c.executemany('INSERT INTO e VALUES (?, ?)', table_rows(edges))
    c.execute('CREATE INDEX e_m ON e (manager_id)')
    out = {}
    for a in anchors:
        ts = []
        for _ in range(REPEAT):
            t = time.perf_counter(); rows, iters = c.execute(q_hier(a)).fetchone(); ts.append(time.perf_counter() - t)
        out[a] = dict(rows=rows, depth_iterations=iters, t_hier=statistics.median(ts), runs=ts)
    return dict(per_anchor=out, version=sqlite3.sqlite_version)


# ---------------------------------------------------------------- PostgreSQL
def pg_setup(edges):
    data = '\n'.join(f"{c}\t{'\\N' if p is None else p}" for c, p in table_rows(edges))
    return ("CREATE TEMP TABLE e (id integer, manager_id integer);\nCOPY e FROM STDIN;\n" + data + "\n\\.\n"
            "CREATE INDEX ON e (manager_id); ANALYZE e;\n")


def walk(node):
    if node.get('Node Type') == 'WorkTable Scan':
        yield node
    for ch in node.get('Plans', []):
        yield from walk(ch)


def run_pg(edges, anchors, big_roots):
    out = {}
    for a in anchors:
        sql = (pg_setup(edges) + "\\timing on\n" + '\n'.join([q_hier(a) + ';'] * REPEAT) + "\n\\timing off\n"
               + f"EXPLAIN (ANALYZE, TIMING OFF, FORMAT JSON) {q_hier(a)};\n")
        p = subprocess.run(PSQL, input=sql, capture_output=True, text=True)
        lines = [l for l in p.stdout.splitlines() if l.strip()]
        times = [float(re.search(r'Time: ([\d.]+) ms', l).group(1)) / 1000 for l in lines if l.startswith('Time:')]
        rows, iters = map(int, next(l for l in lines if re.fullmatch(r'\d+\|\d+', l)).split('|'))
        plan = json.loads(p.stdout[p.stdout.index('['):p.stdout.rindex(']') + 1])
        loops = [s['Actual Loops'] for s in walk(plan[0]['Plan'])]
        out[a] = dict(rows=rows, depth_iterations=iters, t_hier=statistics.median(times[:REPEAT]),
                      runs=times[:REPEAT], operational_iterations=loops[0] if len(loops) == 1 else loops)
    roots = {}
    for r in big_roots:
        sql = (pg_setup(edges) + f"SET statement_timeout = '{ROOT_TIMEOUT_S}s';\n\\timing on\n{q_hier(r)};\n")
        p = subprocess.run(PSQL, input=sql, capture_output=True, text=True)
        roots[r] = dict(timeout_s=ROOT_TIMEOUT_S, finished='statement timeout' not in p.stderr,
                        stdout=p.stdout.strip()[-300:], stderr=p.stderr.strip()[-300:])
    version = subprocess.run(PSQL + ['-c', 'SHOW server_version'], capture_output=True, text=True).stdout.strip()
    return dict(per_anchor=out, roots_with_timeout=roots, version=version)


# ---------------------------------------------------------------- MySQL / MariaDB
def run_mysql(edges, anchors, Ls, container='mysql_cte', client='mysql', var='cte_max_recursion_depth',
              limit_hit=lambda p: 'ERROR 3636' in p.stderr):
    def run(sql):
        return subprocess.run(['docker', 'exec', '-i', container, client, '-uroot', '-pcte', '-N', '--force'],
                              input=sql, capture_output=True, text=True)
    rows = table_rows(edges)
    ins = ''.join('INSERT INTO e VALUES ' + ','.join(f"({c},{'NULL' if p is None else p})" for c, p in rows[i:i + 5000]) + ';\n'
                  for i in range(0, len(rows), 5000))
    run("CREATE DATABASE IF NOT EXISTS cte_go; USE cte_go; DROP TABLE IF EXISTS e;\n"
        "CREATE TABLE e (id BIGINT, manager_id BIGINT, KEY (manager_id));\n" + ins + "ANALYZE TABLE e;")
    out = {}
    for a in anchors:
        sql = f"USE cte_go; SET SESSION {var} = 4294967295;\n" + ''.join(
            f"SET @t = NOW(6); SELECT 'h', x.* FROM ({q_hier(a)}) x; SELECT 'h_t', TIMESTAMPDIFF(MICROSECOND, @t, NOW(6)) / 1e6;\n"
            for _ in range(REPEAT))
        p = run(sql)
        rec = {}
        for l in p.stdout.splitlines():
            f = l.split('\t'); rec.setdefault(f[0], []).append(f[1:])
        ts = [float(x[0]) for x in rec['h_t']]
        L = Ls[a]
        limits = {}
        for lim in (L - 1, L, L + 1):
            q = run(f"USE cte_go; SET SESSION {var} = {lim}; {q_hier(a)}; SHOW WARNINGS;")
            limits[lim] = {'limit_hit': limit_hit(q), 'stdout': q.stdout.strip()[:300], 'stderr': q.stderr.strip()[-300:]}
        ok = [lim for lim, r in limits.items() if not r['limit_hit']]
        out[a] = dict(rows=int(rec['h'][0][0]), depth_iterations=int(rec['h'][0][1]), t_hier=statistics.median(ts),
                      runs=ts, operational_iterations=min(ok) if ok else None, limits=limits)
    version = run("SELECT VERSION();").stdout.strip()
    run("DROP DATABASE cte_go;")
    return dict(per_anchor=out, version=version)


def run_mariadb(edges, anchors, Ls):
    return run_mysql(edges, anchors, Ls, container='mariadb_cte', client='mariadb', var='max_recursive_iterations',
                     limit_hit=lambda p: '1931' in p.stdout or '1931' in p.stderr)


if __name__ == '__main__':
    args = sys.argv[1:]
    path = args[0]
    flags = [a for a in args[1:] if a.startswith('--')]
    only = {a for a in args[1:] if not a.startswith('--')}
    REPEAT = next((int(f[9:]) for f in flags if f.startswith('--repeat=')), REPEAT)
    raw = open(path, 'rb').read()
    header = raw[:2000].decode('utf-8')
    terms, edges, dropped = parse(path)
    size, L = sizes_and_depths(terms, edges)
    has_parent = {c for c, _ in edges}
    roots_found = sorted(t for t in terms if t not in has_parent)
    selected = {}
    for ns in ROOTS:
        cand = [t for t in terms if terms[t] == ns and size[t] <= MAX_ROWS]
        selected[ns] = max(cand, key=lambda t: (size[t], L[t], -t))
    meta = dict(run_metadata(), script='go_graph.py', repeat=REPEAT, go_file=os.path.basename(path),
                go_sha256=hashlib.sha256(raw).hexdigest(),
                go_data_version=re.search(r'^data-version: (.+)$', header, re.M).group(1),
                terms=len(terms), is_a_edges=len(edges), is_a_to_obsolete_dropped=dropped,
                roots_without_parents=[f'GO:{t:07d}' for t in roots_found], max_rows=MAX_ROWS)
    results = {'_meta': meta}
    print(json.dumps({k: v for k, v in meta.items() if k.startswith(('go_', 'terms', 'is_a', 'roots'))}), file=sys.stderr, flush=True)
    results['roots'] = {}
    for ns, r in ROOTS.items():
        pred = timed_alg(edges, r)
        assert pred['size'] == size[r] and pred['L'] == L[r]
        results['roots'][ns] = dict(term=f'GO:{r:07d}', prediction=pred)
        print('root', ns, {k: v for k, v in pred.items() if k != 't_alg_runs'}, file=sys.stderr, flush=True)
    results['selected'] = {}
    for ns, t in selected.items():
        pred = timed_alg(edges, t)
        assert pred['size'] == size[t] and pred['L'] == L[t]
        results['selected'][ns] = dict(term=f'GO:{t:07d}', prediction=pred)
        print('selected', ns, f'GO:{t:07d}', {k: v for k, v in pred.items() if k != 't_alg_runs'}, file=sys.stderr, flush=True)
    anchors = list(selected.values())
    Ls = {t: L[t] for t in anchors}
    big_roots = [r for r in ROOTS.values() if size[r] > 10 ** 8]
    for name, fn in (('SQLite', lambda: run_sqlite(edges, anchors)),
                     ('PostgreSQL', lambda: run_pg(edges, anchors, big_roots)),
                     ('MySQL', lambda: run_mysql(edges, anchors, Ls)),
                     ('MariaDB', lambda: run_mariadb(edges, anchors, Ls))):
        if only and name not in only:
            continue
        results[name] = fn()
        print(name, {a: {k: v for k, v in r.items() if k not in ('runs', 'limits')} for a, r in results[name]['per_anchor'].items()},
              file=sys.stderr, flush=True)
    res_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'results')
    os.makedirs(res_dir, exist_ok=True)
    tag = ('_' + '_'.join(sorted(only))) if only else ''
    out = os.path.join(res_dir, f"go{tag}_{datetime.datetime.now().strftime('%Y%m%d-%H%M%S')}.json")
    json.dump(results, open(out, 'w'), ensure_ascii=False, indent=1, default=str)
    print(out)
