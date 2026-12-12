-- Recursive CTE that simulates a two-counter Minsky machine.
-- Program: state 1 -- dec a (zero -> state 0, halt); state 2 -- dec a (zero -> state 3);
-- state 3 -- inc b, go to state 3 (infinite loop).
-- The machine halts if and only if the initial value of a is even.
-- Run: psql -X -U postgres -h localhost -v a=4 -f minsky_postgresql.sql

\pset pager off
\set ON_ERROR_STOP off
SET statement_timeout = '2s';

WITH RECURSIVE prog(q, op, r, nx, nz) AS (
  VALUES (1, 'dec', 'a', 2, 0), (2, 'dec', 'a', 1, 3), (3, 'inc', 'b', 3, 3)),
run(q, a, b) AS (
  SELECT 1, :a, 0
  UNION ALL
  SELECT CASE WHEN p.op = 'inc' THEN p.nx
              WHEN (CASE p.r WHEN 'a' THEN run.a ELSE run.b END) = 0 THEN p.nz
              ELSE p.nx END,
         run.a + CASE WHEN p.r <> 'a' THEN 0 WHEN p.op = 'inc' THEN 1
                      WHEN run.a > 0 THEN -1 ELSE 0 END,
         run.b + CASE WHEN p.r <> 'b' THEN 0 WHEN p.op = 'inc' THEN 1
                      WHEN run.b > 0 THEN -1 ELSE 0 END
  FROM run JOIN prog p ON p.q = run.q)
SELECT * FROM run;

RESET statement_timeout;
