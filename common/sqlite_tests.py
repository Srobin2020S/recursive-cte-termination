import sqlite3, time

c = sqlite3.connect(':memory:')
print('SQLite', sqlite3.sqlite_version)

def run(name, q, timeout=2.0):
    start = time.time()
    c.set_progress_handler(lambda: 1 if time.time() - start > timeout else 0, 10000)
    try:
        rows = c.execute(q).fetchall()
        print(f'== {name}: {len(rows)} rows ->', rows if len(rows) <= 12 else rows[:12] + ['...'])
    except sqlite3.Error as e:
        print(f'== {name}: ERROR {e}')
    finally:
        c.set_progress_handler(None, 0)

run('T1 tree UNION ALL', """
WITH RECURSIVE e(id, manager_id) AS (VALUES (1,NULL),(2,1),(3,2)),
h(id, lvl) AS (SELECT id, 0 FROM e WHERE manager_id IS NULL
  UNION ALL SELECT e.id, h.lvl+1 FROM e JOIN h ON e.manager_id = h.id)
SELECT * FROM h""")

run('T3 rows per depth', """
WITH RECURSIVE e(p, c) AS (VALUES ('a','b'),('b','c'),('c','a'),('c','b')),
h(id, depth) AS (SELECT 'a', 1
  UNION ALL SELECT e.c, h.depth+1 FROM e JOIN h ON e.p = h.id WHERE h.depth < 8)
SELECT depth, count(*) FROM h GROUP BY depth ORDER BY depth""")

run('E1 diamonds k=10 UNION ALL', """
WITH RECURSIVE n(i) AS (SELECT 0 UNION ALL SELECT i+1 FROM n WHERE i < 9),
e(p, c) AS (
  SELECT 'v'||i, 'x'||i FROM n UNION ALL SELECT 'v'||i, 'y'||i FROM n UNION ALL
  SELECT 'x'||i, 'v'||(i+1) FROM n UNION ALL SELECT 'y'||i, 'v'||(i+1) FROM n),
h(id) AS (SELECT 'v0' UNION ALL SELECT e.c FROM e JOIN h ON e.p = h.id)
SELECT count(*), count(DISTINCT id), sum(id = 'v10') FROM h""")

run('E1 diamonds k=10 UNION', """
WITH RECURSIVE n(i) AS (SELECT 0 UNION ALL SELECT i+1 FROM n WHERE i < 9),
e(p, c) AS (
  SELECT 'v'||i, 'x'||i FROM n UNION ALL SELECT 'v'||i, 'y'||i FROM n UNION ALL
  SELECT 'x'||i, 'v'||(i+1) FROM n UNION ALL SELECT 'y'||i, 'v'||(i+1) FROM n),
h(id) AS (SELECT 'v0' UNION SELECT e.c FROM e JOIN h ON e.p = h.id)
SELECT count(*) FROM h""")

cyc = "e(id, manager_id) AS (VALUES (1,3),(2,1),(3,2))"
run('G0 cycle UNION ALL, no guard', f"""
WITH RECURSIVE {cyc}, h(id) AS (SELECT id FROM e WHERE id = 1
  UNION ALL SELECT e.id FROM e JOIN h ON e.manager_id = h.id)
SELECT count(*) FROM h""")
run('G1 cycle UNION, id only', f"""
WITH RECURSIVE {cyc}, h(id) AS (SELECT id FROM e WHERE id = 1
  UNION SELECT e.id FROM e JOIN h ON e.manager_id = h.id)
SELECT * FROM h""")
run('G2 cycle UNION with level', f"""
WITH RECURSIVE {cyc}, h(id, lvl) AS (SELECT id, 0 FROM e WHERE id = 1
  UNION SELECT e.id, h.lvl+1 FROM e JOIN h ON e.manager_id = h.id)
SELECT count(*) FROM h""")
run('G3 cycle UNION ALL, depth < 5', f"""
WITH RECURSIVE {cyc}, h(id, depth) AS (SELECT id, 0 FROM e WHERE id = 1
  UNION ALL SELECT e.id, h.depth+1 FROM e JOIN h ON e.manager_id = h.id WHERE h.depth < 5)
SELECT * FROM h""")
run('G4 cycle UNION ALL, path check', f"""
WITH RECURSIVE {cyc}, h(id, depth, path) AS (SELECT id, 0, ','||id||',' FROM e WHERE id = 1
  UNION ALL SELECT e.id, h.depth+1, h.path||e.id||',' FROM e JOIN h ON e.manager_id = h.id
  WHERE instr(h.path, ','||e.id||',') = 0)
SELECT * FROM h""")
run('G5 cycle UNION ALL, LIMIT 9 in recursive CTE', f"""
WITH RECURSIVE {cyc}, h(id) AS (SELECT id FROM e WHERE id = 1
  UNION ALL SELECT e.id FROM e JOIN h ON e.manager_id = h.id LIMIT 9)
SELECT * FROM h""")
run('R1 aggregate in recursive term', """
WITH RECURSIVE h(n) AS (SELECT 1 UNION ALL SELECT count(*) FROM h WHERE n < 3) SELECT * FROM h""")
run('R2 window function in recursive term', """
WITH RECURSIVE h(n) AS (SELECT 1 UNION ALL SELECT row_number() OVER () + n FROM h WHERE n < 3) SELECT * FROM h""")
run('R3 two self-references', """
WITH RECURSIVE h(n) AS (SELECT 1 UNION ALL SELECT a.n+1 FROM h a, h b WHERE a.n < 3) SELECT * FROM h""")
run('R4 CYCLE clause', f"""
WITH RECURSIVE {cyc}, h(id) AS (SELECT id FROM e WHERE id = 1
  UNION ALL SELECT e.id FROM e JOIN h ON e.manager_id = h.id) CYCLE id SET is_cycle USING path
SELECT * FROM h""")
