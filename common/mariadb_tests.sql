-- Experiments for the paper (MariaDB 11.4).
-- Run: docker exec -i mariadb_cte mariadb -uroot -pcte --force -t < mariadb_tests.sql
-- All queries only read data; the database is not modified.
-- For non-terminating tests the recursion depth limit is removed
-- and a 2 s timeout is set (max_statement_time); the default limit is checked separately.

SELECT VERSION() AS version, @@max_recursive_iterations AS default_depth_limit;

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

SELECT '== G0a cycle UNION ALL, no guard, default max_recursive_iterations (expected: error)' AS test;
WITH RECURSIVE e(id, manager_id) AS (SELECT 1, 3 UNION ALL SELECT 2, 1 UNION ALL SELECT 3, 2),
h(id) AS (SELECT id FROM e WHERE id = 1
  UNION ALL SELECT e.id FROM e JOIN h ON e.manager_id = h.id)
SELECT COUNT(*) FROM h;

SET SESSION max_recursive_iterations = 4294967295;
SET SESSION max_statement_time = 2;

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

SELECT '== X1 MariaDB CYCLE ... RESTRICT on cycle 1->3->2->1' AS test;
WITH RECURSIVE e(id, manager_id) AS (SELECT 1, 3 UNION ALL SELECT 2, 1 UNION ALL SELECT 3, 2),
h(id) AS (SELECT id FROM e WHERE id = 1
  UNION ALL SELECT e.id FROM e JOIN h ON e.manager_id = h.id)
CYCLE id RESTRICT
SELECT * FROM h;

SELECT '== X2 DISTINCT in recursive part (a->c, b->c, c->d)' AS test;
WITH RECURSIVE e(p, c) AS (SELECT 'a','c' UNION ALL SELECT 'b','c' UNION ALL SELECT 'c','d'),
h(id) AS (SELECT 'a' UNION ALL SELECT 'b' UNION ALL SELECT DISTINCT e.c FROM e JOIN h ON e.p = h.id)
SELECT id, COUNT(*) AS cnt FROM h GROUP BY id ORDER BY id;

SELECT '== X3 integer overflow' AS test;
SELECT 9223372036854775807 + 1;

SELECT '== X4 cycle check (listing reach/tc), cycle then tree' AS test;
WITH RECURSIVE e(id, manager_id) AS (SELECT 1, 3 UNION ALL SELECT 2, 1 UNION ALL SELECT 3, 2),
reach(id) AS (SELECT id FROM e WHERE id = 1
  UNION SELECT e.id FROM reach JOIN e ON e.manager_id = reach.id),
tc(src, dst) AS (SELECT r.id, e.id FROM reach r JOIN e ON e.manager_id = r.id
  UNION SELECT tc.src, e.id FROM tc JOIN e ON e.manager_id = tc.dst)
SELECT EXISTS (SELECT 1 FROM tc WHERE src = dst) AS has_reachable_cycle;
WITH RECURSIVE e(id, manager_id) AS (SELECT 1, NULL UNION ALL SELECT 2, 1 UNION ALL SELECT 3, 2),
reach(id) AS (SELECT id FROM e WHERE id = 1
  UNION SELECT e.id FROM reach JOIN e ON e.manager_id = reach.id),
tc(src, dst) AS (SELECT r.id, e.id FROM reach r JOIN e ON e.manager_id = r.id
  UNION SELECT tc.src, e.id FROM tc JOIN e ON e.manager_id = tc.dst)
SELECT EXISTS (SELECT 1 FROM tc WHERE src = dst) AS has_reachable_cycle;

SELECT '== X5 DISTINCT anomaly: chain a->b->c, cap 5 iterations (model (4): b x5, c x4; scheme (2): 1,1)' AS test;
SET SESSION max_recursive_iterations = 5;
WITH RECURSIVE e(p, c) AS (SELECT 'a','b' UNION ALL SELECT 'b','c'),
h(id) AS (SELECT 'a' UNION ALL SELECT DISTINCT e.c FROM e JOIN h ON e.p = h.id)
SELECT id, COUNT(*) AS cnt FROM h GROUP BY id ORDER BY id;

SELECT '== X6 DISTINCT anomaly, branching graph a->b,a->c,b->d,c->d,d->e, caps 4 and 3' AS test;
SET SESSION max_recursive_iterations = 4;
WITH RECURSIVE e(p, c) AS (SELECT 'a','b' UNION ALL SELECT 'a','c' UNION ALL SELECT 'b','d' UNION ALL SELECT 'c','d' UNION ALL SELECT 'd','e'),
h(id) AS (SELECT 'a' UNION ALL SELECT DISTINCT e.c FROM e JOIN h ON e.p = h.id)
SELECT id, COUNT(*) AS cnt FROM h GROUP BY id ORDER BY id;
SET SESSION max_recursive_iterations = 3;
WITH RECURSIVE e(p, c) AS (SELECT 'a','b' UNION ALL SELECT 'a','c' UNION ALL SELECT 'b','d' UNION ALL SELECT 'c','d' UNION ALL SELECT 'd','e'),
h(id) AS (SELECT 'a' UNION ALL SELECT DISTINCT e.c FROM e JOIN h ON e.p = h.id)
SELECT id, COUNT(*) AS cnt FROM h GROUP BY id ORDER BY id;

SELECT '== X7 same with UNION instead of UNION ALL (terminates)' AS test;
SET SESSION max_recursive_iterations = 1000;
WITH RECURSIVE e(p, c) AS (SELECT 'a','b' UNION ALL SELECT 'b','c'),
h(id) AS (SELECT 'a' UNION SELECT DISTINCT e.c FROM e JOIN h ON e.p = h.id)
SELECT * FROM h;
