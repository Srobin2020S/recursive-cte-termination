-- Experiments for the paper (MySQL 8.4).
-- Run: docker exec -i mysql_cte mysql -uroot -pcte --force -t < mysql_tests.sql
-- All queries only read data; the database is not modified.
-- For non-terminating tests the recursion depth limit is removed
-- and a 2 s timeout is set (max_execution_time); the default limit is checked separately.

SELECT VERSION() AS version, @@cte_max_recursion_depth AS default_depth_limit;

SELECT '== T1 tree UNION ALL' AS test;
WITH RECURSIVE e(id, manager_id) AS (SELECT 1, NULL UNION ALL SELECT 2, 1 UNION ALL SELECT 3, 2),
h(id, lvl) AS (SELECT id, 0 FROM e WHERE manager_id IS NULL
  UNION ALL SELECT e.id, h.lvl + 1 FROM e JOIN h ON e.manager_id = h.id)
SELECT * FROM h;

SELECT '== T3 rows per depth (Table 1)' AS test;
WITH RECURSIVE e(p, c) AS (SELECT 'a','b' UNION ALL SELECT 'b','c' UNION ALL SELECT 'c','a' UNION ALL SELECT 'c','b'),
h(id, depth) AS (SELECT 'a', 1
  UNION ALL SELECT e.c, h.depth + 1 FROM e JOIN h ON e.p = h.id WHERE h.depth < 8)
SELECT depth, COUNT(*) AS cnt FROM h GROUP BY depth ORDER BY depth;

SELECT '== T4 EXPLAIN ANALYZE for T3 (Scan new records on h)' AS test;
EXPLAIN ANALYZE
WITH RECURSIVE e(p, c) AS (SELECT 'a','b' UNION ALL SELECT 'b','c' UNION ALL SELECT 'c','a' UNION ALL SELECT 'c','b'),
h(id, depth) AS (SELECT 'a', 1
  UNION ALL SELECT e.c, h.depth + 1 FROM e JOIN h ON e.p = h.id WHERE h.depth < 8)
SELECT * FROM h;

SELECT '== E1 diamonds k=10 UNION ALL' AS test;
WITH RECURSIVE n(i) AS (SELECT 0 UNION ALL SELECT i + 1 FROM n WHERE i < 9),
e(p, c) AS (
  SELECT CONCAT('v',i), CONCAT('x',i) FROM n UNION ALL SELECT CONCAT('v',i), CONCAT('y',i) FROM n UNION ALL
  SELECT CONCAT('x',i), CONCAT('v',i+1) FROM n UNION ALL SELECT CONCAT('y',i), CONCAT('v',i+1) FROM n),
h(id) AS (SELECT CAST('v0' AS CHAR(10)) UNION ALL SELECT e.c FROM e JOIN h ON e.p = h.id)
SELECT COUNT(*) AS cnt, COUNT(DISTINCT id) AS distinct_cnt, SUM(id = 'v10') AS mult_v10 FROM h;

SELECT '== E1 diamonds k=10 UNION' AS test;
WITH RECURSIVE n(i) AS (SELECT 0 UNION ALL SELECT i + 1 FROM n WHERE i < 9),
e(p, c) AS (
  SELECT CONCAT('v',i), CONCAT('x',i) FROM n UNION ALL SELECT CONCAT('v',i), CONCAT('y',i) FROM n UNION ALL
  SELECT CONCAT('x',i), CONCAT('v',i+1) FROM n UNION ALL SELECT CONCAT('y',i), CONCAT('v',i+1) FROM n),
h(id) AS (SELECT CAST('v0' AS CHAR(10)) UNION SELECT e.c FROM e JOIN h ON e.p = h.id)
SELECT COUNT(*) AS cnt FROM h;

SELECT '== G0a cycle UNION ALL, no guard, default cte_max_recursion_depth (expected: error)' AS test;
WITH RECURSIVE e(id, manager_id) AS (SELECT 1, 3 UNION ALL SELECT 2, 1 UNION ALL SELECT 3, 2),
h(id) AS (SELECT id FROM e WHERE id = 1
  UNION ALL SELECT e.id FROM e JOIN h ON e.manager_id = h.id)
SELECT COUNT(*) FROM h;

SET SESSION cte_max_recursion_depth = 4294967295;
SET SESSION max_execution_time = 2000;

SELECT '== G0b cycle UNION ALL, no guard, depth limit removed (expected: timeout)' AS test;
WITH RECURSIVE e(id, manager_id) AS (SELECT 1, 3 UNION ALL SELECT 2, 1 UNION ALL SELECT 3, 2),
h(id) AS (SELECT id FROM e WHERE id = 1
  UNION ALL SELECT e.id FROM e JOIN h ON e.manager_id = h.id)
SELECT COUNT(*) FROM h;

SELECT '== G1 cycle UNION, id only' AS test;
WITH RECURSIVE e(id, manager_id) AS (SELECT 1, 3 UNION ALL SELECT 2, 1 UNION ALL SELECT 3, 2),
h(id) AS (SELECT id FROM e WHERE id = 1
  UNION SELECT e.id FROM e JOIN h ON e.manager_id = h.id)
SELECT * FROM h;

SELECT '== G2 cycle UNION with level (expected: timeout)' AS test;
WITH RECURSIVE e(id, manager_id) AS (SELECT 1, 3 UNION ALL SELECT 2, 1 UNION ALL SELECT 3, 2),
h(id, lvl) AS (SELECT id, 0 FROM e WHERE id = 1
  UNION SELECT e.id, h.lvl + 1 FROM e JOIN h ON e.manager_id = h.id)
SELECT COUNT(*) FROM h;

SELECT '== G3 cycle UNION ALL, depth < 5' AS test;
WITH RECURSIVE e(id, manager_id) AS (SELECT 1, 3 UNION ALL SELECT 2, 1 UNION ALL SELECT 3, 2),
h(id, depth) AS (SELECT id, 0 FROM e WHERE id = 1
  UNION ALL SELECT e.id, h.depth + 1 FROM e JOIN h ON e.manager_id = h.id WHERE h.depth < 5)
SELECT * FROM h;

SELECT '== G4 cycle UNION ALL, path check' AS test;
WITH RECURSIVE e(id, manager_id) AS (SELECT 1, 3 UNION ALL SELECT 2, 1 UNION ALL SELECT 3, 2),
h(id, depth, path) AS (SELECT id, 0, CAST(CONCAT(',', id, ',') AS CHAR(200)) FROM e WHERE id = 1
  UNION ALL SELECT e.id, h.depth + 1, CONCAT(h.path, e.id, ',') FROM e JOIN h ON e.manager_id = h.id
  WHERE INSTR(h.path, CONCAT(',', e.id, ',')) = 0)
SELECT * FROM h;

SELECT '== G5 cycle UNION ALL, LIMIT 9 in recursive part' AS test;
WITH RECURSIVE e(id, manager_id) AS (SELECT 1, 3 UNION ALL SELECT 2, 1 UNION ALL SELECT 3, 2),
h(id) AS (SELECT id FROM e WHERE id = 1
  UNION ALL SELECT e.id FROM e JOIN h ON e.manager_id = h.id LIMIT 9)
SELECT * FROM h;

SELECT '== G6 CYCLE clause (expected: syntax error)' AS test;
WITH RECURSIVE e(id, manager_id) AS (SELECT 1, 3 UNION ALL SELECT 2, 1 UNION ALL SELECT 3, 2),
h(id) AS (SELECT id FROM e WHERE id = 1
  UNION ALL SELECT e.id FROM e JOIN h ON e.manager_id = h.id)
CYCLE id SET is_cycle USING path
SELECT * FROM h;

SELECT '== R1 aggregate in recursive part (expected: error)' AS test;
WITH RECURSIVE h(n) AS (SELECT 1 UNION ALL SELECT COUNT(*) FROM h WHERE n < 3) SELECT * FROM h;

SELECT '== R2 window function in recursive part (expected: error)' AS test;
WITH RECURSIVE h(n) AS (SELECT 1 UNION ALL SELECT ROW_NUMBER() OVER () + n FROM h WHERE n < 3) SELECT * FROM h;

SELECT '== R3 two self-references (expected: error)' AS test;
WITH RECURSIVE h(n) AS (SELECT 1 UNION ALL SELECT a.n + 1 FROM h a, h b WHERE a.n < 3) SELECT * FROM h;

SELECT '== M Minsky machine, a = 4, 6 (halts), a = 5 (expected: timeout)' AS test;
WITH RECURSIVE prog(q, op, r, nx, nz) AS (
  SELECT 1, 'dec', 'a', 2, 0 UNION ALL SELECT 2, 'dec', 'a', 1, 3 UNION ALL SELECT 3, 'inc', 'b', 3, 3),
run(q, a, b) AS (
  SELECT 1, 4, 0
  UNION ALL
  SELECT CASE WHEN p.op = 'inc' THEN p.nx
              WHEN (CASE p.r WHEN 'a' THEN run.a ELSE run.b END) = 0 THEN p.nz
              ELSE p.nx END,
         run.a + CASE WHEN p.r <> 'a' THEN 0 WHEN p.op = 'inc' THEN 1 WHEN run.a > 0 THEN -1 ELSE 0 END,
         run.b + CASE WHEN p.r <> 'b' THEN 0 WHEN p.op = 'inc' THEN 1 WHEN run.b > 0 THEN -1 ELSE 0 END
  FROM run JOIN prog p ON p.q = run.q)
SELECT * FROM run;
WITH RECURSIVE prog(q, op, r, nx, nz) AS (
  SELECT 1, 'dec', 'a', 2, 0 UNION ALL SELECT 2, 'dec', 'a', 1, 3 UNION ALL SELECT 3, 'inc', 'b', 3, 3),
run(q, a, b) AS (
  SELECT 1, 6, 0
  UNION ALL
  SELECT CASE WHEN p.op = 'inc' THEN p.nx
              WHEN (CASE p.r WHEN 'a' THEN run.a ELSE run.b END) = 0 THEN p.nz
              ELSE p.nx END,
         run.a + CASE WHEN p.r <> 'a' THEN 0 WHEN p.op = 'inc' THEN 1 WHEN run.a > 0 THEN -1 ELSE 0 END,
         run.b + CASE WHEN p.r <> 'b' THEN 0 WHEN p.op = 'inc' THEN 1 WHEN run.b > 0 THEN -1 ELSE 0 END
  FROM run JOIN prog p ON p.q = run.q)
SELECT COUNT(*) AS cnt FROM run;
WITH RECURSIVE prog(q, op, r, nx, nz) AS (
  SELECT 1, 'dec', 'a', 2, 0 UNION ALL SELECT 2, 'dec', 'a', 1, 3 UNION ALL SELECT 3, 'inc', 'b', 3, 3),
run(q, a, b) AS (
  SELECT 1, 5, 0
  UNION ALL
  SELECT CASE WHEN p.op = 'inc' THEN p.nx
              WHEN (CASE p.r WHEN 'a' THEN run.a ELSE run.b END) = 0 THEN p.nz
              ELSE p.nx END,
         run.a + CASE WHEN p.r <> 'a' THEN 0 WHEN p.op = 'inc' THEN 1 WHEN run.a > 0 THEN -1 ELSE 0 END,
         run.b + CASE WHEN p.r <> 'b' THEN 0 WHEN p.op = 'inc' THEN 1 WHEN run.b > 0 THEN -1 ELSE 0 END
  FROM run JOIN prog p ON p.q = run.q)
SELECT COUNT(*) AS cnt FROM run;
