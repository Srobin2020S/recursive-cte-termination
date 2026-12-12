-- DISTINCT in the recursive member: PostgreSQL applies it to the whole working table,
-- SQLite applies it to the result for each queue row separately.
-- Anchor {a, b}, edges a -> c, b -> c, c -> d.
-- PostgreSQL: psql -X -U postgres -h localhost -f distinct_semantics.sql
-- SQLite: python3 -c "import sqlite3; c = sqlite3.connect(':memory:'); print(c.execute(open('distinct_semantics.sql').read()).fetchall())"
WITH RECURSIVE e(p, c) AS (VALUES ('a','c'), ('b','c'), ('c','d')),
h(id) AS (SELECT 'a' UNION ALL SELECT 'b'
  UNION ALL SELECT DISTINCT e.c FROM e JOIN h ON e.p = h.id)
SELECT id, count(*) FROM h GROUP BY id ORDER BY id;
