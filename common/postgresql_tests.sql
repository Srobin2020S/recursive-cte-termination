-- Experiments for the paper (PostgreSQL 17).
-- Run: psql -X -U postgres -h localhost -f postgresql_tests.sql
-- All queries only read data (VALUES / generate_series); the database is not modified.
-- Non-terminating queries are interrupted by statement_timeout.

\pset pager off
\set ON_ERROR_STOP off
SELECT version();

\echo == T1 tree UNION ALL
WITH RECURSIVE e(id, manager_id) AS (VALUES (1, NULL::int), (2, 1), (3, 2)),
h(id, lvl) AS (SELECT id, 0 FROM e WHERE manager_id IS NULL
  UNION ALL SELECT e.id, h.lvl + 1 FROM e JOIN h ON e.manager_id = h.id)
SELECT * FROM h;

\echo == T3 rows per depth (Listing 1, Table 1)
WITH RECURSIVE e(p, c) AS (VALUES ('a','b'), ('b','c'), ('c','a'), ('c','b')),
h(id, depth) AS (SELECT 'a', 1
  UNION ALL SELECT e.c, h.depth + 1 FROM e JOIN h ON e.p = h.id WHERE h.depth < 8)
SELECT depth, count(*) FROM h GROUP BY depth ORDER BY depth;

\echo == T4 EXPLAIN ANALYZE for T3 (WorkTable Scan)
EXPLAIN (ANALYZE, COSTS OFF, TIMING OFF, SUMMARY OFF)
WITH RECURSIVE e(p, c) AS (VALUES ('a','b'), ('b','c'), ('c','a'), ('c','b')),
h(id, depth) AS (SELECT 'a', 1
  UNION ALL SELECT e.c, h.depth + 1 FROM e JOIN h ON e.p = h.id WHERE h.depth < 8)
SELECT * FROM h;

\echo == E1 diamonds k=10 UNION ALL (Listing 2)
WITH RECURSIVE e(p, c) AS (
  SELECT 'v'||i, 'x'||i FROM generate_series(0,9) i UNION ALL
  SELECT 'v'||i, 'y'||i FROM generate_series(0,9) i UNION ALL
  SELECT 'x'||i, 'v'||(i+1) FROM generate_series(0,9) i UNION ALL
  SELECT 'y'||i, 'v'||(i+1) FROM generate_series(0,9) i),
h(id) AS (SELECT 'v0'::text UNION ALL SELECT e.c FROM e JOIN h ON e.p = h.id)
SELECT count(*), count(DISTINCT id), sum((id = 'v10')::int) FROM h;

\echo == E1 diamonds k=10 UNION
WITH RECURSIVE e(p, c) AS (
  SELECT 'v'||i, 'x'||i FROM generate_series(0,9) i UNION ALL
  SELECT 'v'||i, 'y'||i FROM generate_series(0,9) i UNION ALL
  SELECT 'x'||i, 'v'||(i+1) FROM generate_series(0,9) i UNION ALL
  SELECT 'y'||i, 'v'||(i+1) FROM generate_series(0,9) i),
h(id) AS (SELECT 'v0'::text UNION SELECT e.c FROM e JOIN h ON e.p = h.id)
SELECT count(*) FROM h;

SET statement_timeout = '2s';

\echo == G0 cycle UNION ALL, no guard (expected: timeout)
WITH RECURSIVE e(id, manager_id) AS (VALUES (1,3), (2,1), (3,2)),
h(id) AS (SELECT id FROM e WHERE id = 1
  UNION ALL SELECT e.id FROM e JOIN h ON e.manager_id = h.id)
SELECT count(*) FROM h;

\echo == G1 cycle UNION, id only
WITH RECURSIVE e(id, manager_id) AS (VALUES (1,3), (2,1), (3,2)),
h(id) AS (SELECT id FROM e WHERE id = 1
  UNION SELECT e.id FROM e JOIN h ON e.manager_id = h.id)
SELECT * FROM h;

\echo == G2 cycle UNION with level (expected: timeout)
WITH RECURSIVE e(id, manager_id) AS (VALUES (1,3), (2,1), (3,2)),
h(id, lvl) AS (SELECT id, 0 FROM e WHERE id = 1
  UNION SELECT e.id, h.lvl + 1 FROM e JOIN h ON e.manager_id = h.id)
SELECT count(*) FROM h;

\echo == G3 cycle UNION ALL, depth < 5
WITH RECURSIVE e(id, manager_id) AS (VALUES (1,3), (2,1), (3,2)),
h(id, depth) AS (SELECT id, 0 FROM e WHERE id = 1
  UNION ALL SELECT e.id, h.depth + 1 FROM e JOIN h ON e.manager_id = h.id WHERE h.depth < 5)
SELECT * FROM h;

\echo == G4 cycle UNION ALL, path check (Listing 3)
WITH RECURSIVE e(id, manager_id) AS (VALUES (1,3), (2,1), (3,2)),
h(id, depth, path) AS (SELECT id, 0, ARRAY[id] FROM e WHERE id = 1
  UNION ALL SELECT e.id, h.depth + 1, h.path || e.id FROM e JOIN h ON e.manager_id = h.id
  WHERE NOT e.id = ANY(h.path))
SELECT * FROM h;

\echo == G5 cycle UNION ALL, CYCLE clause
WITH RECURSIVE e(id, manager_id) AS (VALUES (1,3), (2,1), (3,2)),
h(id) AS (SELECT id FROM e WHERE id = 1
  UNION ALL SELECT e.id FROM e JOIN h ON e.manager_id = h.id)
CYCLE id SET is_cycle USING path
SELECT * FROM h;

\echo == G6 LIMIT in recursive term (expected: error)
WITH RECURSIVE e(id, manager_id) AS (VALUES (1,3), (2,1), (3,2)),
h(id) AS (SELECT id FROM e WHERE id = 1
  UNION ALL SELECT e.id FROM e JOIN h ON e.manager_id = h.id LIMIT 9)
SELECT * FROM h;

RESET statement_timeout;

\echo == R1 aggregate in recursive term (expected: error)
WITH RECURSIVE h(n) AS (SELECT 1 UNION ALL SELECT count(*) FROM h WHERE n < 3) SELECT * FROM h;

\echo == R2 window function in recursive term (allowed)
WITH RECURSIVE h(n) AS (SELECT 1::bigint UNION ALL SELECT row_number() OVER () + n FROM h WHERE n < 3) SELECT * FROM h;

\echo == R3 two self-references (expected: error)
WITH RECURSIVE h(n) AS (SELECT 1 UNION ALL SELECT a.n + 1 FROM h a, h b WHERE a.n < 3) SELECT * FROM h;
