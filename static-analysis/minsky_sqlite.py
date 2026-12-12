"""Recursive CTE that simulates a two-counter Minsky machine.
Program: state 1 -- dec a (zero -> state 0, halt); state 2 -- dec a (zero -> state 3);
state 3 -- inc b, go to state 3 (infinite loop). The machine halts if and only if
the initial value of a is even."""
import sqlite3, time

QUERY = """
WITH RECURSIVE prog(q, op, r, nx, nz) AS (
  VALUES (1, 'dec', 'a', 2, 0), (2, 'dec', 'a', 1, 3), (3, 'inc', 'b', 3, 3)),
run(q, a, b) AS (
  SELECT 1, ?, 0
  UNION ALL
  SELECT CASE WHEN p.op = 'inc' THEN p.nx
              WHEN (CASE p.r WHEN 'a' THEN run.a ELSE run.b END) = 0 THEN p.nz
              ELSE p.nx END,
         run.a + CASE WHEN p.r <> 'a' THEN 0 WHEN p.op = 'inc' THEN 1
                      WHEN run.a > 0 THEN -1 ELSE 0 END,
         run.b + CASE WHEN p.r <> 'b' THEN 0 WHEN p.op = 'inc' THEN 1
                      WHEN run.b > 0 THEN -1 ELSE 0 END
  FROM run JOIN prog p ON p.q = run.q)
SELECT * FROM run
"""

c = sqlite3.connect(':memory:')
print('SQLite', sqlite3.sqlite_version)
for a in (4, 6, 5):
    start = time.time()
    c.set_progress_handler(lambda: 1 if time.time() - start > 2 else 0, 10000)
    try:
        rows = c.execute(QUERY, (a,)).fetchall()
        print(f'a={a}: completed, {len(rows)} rows, last {rows[-1]}')
    except sqlite3.OperationalError as e:
        print(f'a={a}: {e} (timeout 2 s)')
    finally:
        c.set_progress_handler(None, 0)
