"""Comparison of the SQL cycle check (transitive closure tc) with UNION and with UNION ALL
on a synthetic tree with N = 100,000 nodes in MySQL and MariaDB.
A tree has no duplicates, so both variants terminate and give the same result;
the time difference shows the cost of duplicate elimination.
Run: python3 tc_union_vs_all.py
"""
import statistics, subprocess

N, K, REPEAT = 100_000, 2654435761, 3


def tc_query(op):
    return ("WITH RECURSIVE reach(id) AS (SELECT id FROM e WHERE id = 1 "
            f"{op} SELECT e.id FROM reach JOIN e ON e.manager_id = reach.id), "
            "tc(src, dst) AS (SELECT r.id, e.id FROM reach r JOIN e ON e.manager_id = r.id "
            f"{op} SELECT tc.src, e.id FROM tc JOIN e ON e.manager_id = tc.dst) "
            "SELECT COUNT(*), SUM(src = dst) FROM tc")


def run(container, client, depth_var):
    sql = f"""CREATE DATABASE IF NOT EXISTS cte_tc; USE cte_tc; DROP TABLE IF EXISTS e;
CREATE TABLE e (id BIGINT PRIMARY KEY, manager_id BIGINT, KEY (manager_id));
SET SESSION {depth_var} = 4294967295;
INSERT INTO e VALUES (1, NULL);
INSERT INTO e (id, manager_id) WITH RECURSIVE g(i) AS (SELECT 2 UNION ALL SELECT i + 1 FROM g WHERE i < {N})
  SELECT i, 1 + (i * {K}) % (i - 1) FROM g;
ANALYZE TABLE e;
"""
    for op in ('UNION', 'UNION ALL'):
        tag = op.replace(' ', '_')
        for _ in range(REPEAT):
            sql += (f"SET @t = NOW(6); SELECT '{tag}', x.* FROM ({tc_query(op)}) x; "
                    f"SELECT '{tag}_t', TIMESTAMPDIFF(MICROSECOND, @t, NOW(6)) / 1e6;\n")
    sql += "DROP DATABASE cte_tc;\n"
    out = subprocess.run(['docker', 'exec', '-i', container, client, '-uroot', '-pcte', '-N'],
                         input=sql, capture_output=True, text=True).stdout
    rec = {}
    for line in out.splitlines():
        f = line.split('\t'); rec.setdefault(f[0], []).append(f[1:])
    return {op: {'pairs': int(rec[op.replace(' ', '_')][0][0]),
                 'cycles': int(rec[op.replace(' ', '_')][0][1]),
                 'time_s': statistics.median(float(x[0]) for x in rec[op.replace(' ', '_') + '_t'])}
            for op in ('UNION', 'UNION ALL')}


if __name__ == '__main__':
    for name, c, cl, dv in (('MySQL', 'mysql_cte', 'mysql', 'cte_max_recursion_depth'),
                            ('MariaDB', 'mariadb_cte', 'mariadb', 'max_recursive_iterations')):
        print(name, run(c, cl, dv), flush=True)
