-- Check whether a cycle is reachable from the anchor (static analysis by Theorem 2).
-- Queries with UNION and no computed attributes terminate by Corollary 1.
-- Run (PostgreSQL): psql -X -U postgres -h localhost -f cycle_check.sql
-- SQLite: the same queries without ::int. MySQL: replace VALUES with SELECT 1, 3 UNION ALL SELECT 2, 1 ...
-- Verified: PostgreSQL 17.6, SQLite 3.46.1, MySQL 8.4.13 -- true/1 for the cycle, false/0 for the tree.

-- data with the cycle 1 -> 3 -> 2 -> 1 (expected true)
WITH RECURSIVE e(id, manager_id) AS (VALUES (1, 3), (2, 1), (3, 2)),
reach(id) AS (SELECT id FROM e WHERE id = 1
  UNION SELECT e.id FROM reach JOIN e ON e.manager_id = reach.id),
tc(src, dst) AS (SELECT r.id, e.id FROM reach r JOIN e ON e.manager_id = r.id
  UNION SELECT tc.src, e.id FROM tc JOIN e ON e.manager_id = tc.dst)
SELECT EXISTS (SELECT 1 FROM tc WHERE src = dst) AS has_reachable_cycle;

-- tree CEO -> IT -> HR (expected false)
WITH RECURSIVE e(id, manager_id) AS (VALUES (1, NULL::int), (2, 1), (3, 2)),
reach(id) AS (SELECT id FROM e WHERE id = 1
  UNION SELECT e.id FROM reach JOIN e ON e.manager_id = reach.id),
tc(src, dst) AS (SELECT r.id, e.id FROM reach r JOIN e ON e.manager_id = r.id
  UNION SELECT tc.src, e.id FROM tc JOIN e ON e.manager_id = tc.dst)
SELECT EXISTS (SELECT 1 FROM tc WHERE src = dst) AS has_reachable_cycle;
