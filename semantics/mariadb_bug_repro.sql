CREATE DATABASE IF NOT EXISTS cte_bug;
USE cte_bug;

DROP TABLE IF EXISTS edges;
CREATE TABLE edges (
  parent CHAR(1) NOT NULL,
  child  CHAR(1) NOT NULL,
  PRIMARY KEY (parent, child)
);
INSERT INTO edges VALUES ('a','b'), ('b','c');

-- 1. UNION ALL + DISTINCT in the recursive part (wrong result)
SET SESSION max_recursive_iterations = 5;
WITH RECURSIVE h(id) AS (
  SELECT CAST('a' AS CHAR(1))
  UNION ALL
  SELECT DISTINCT e.child FROM edges e JOIN h ON e.parent = h.id
)
SELECT id, COUNT(*) AS cnt FROM h GROUP BY id ORDER BY id;
SHOW WARNINGS;

-- 2. Same query without DISTINCT (correct result)
SET SESSION max_recursive_iterations = 1000;
WITH RECURSIVE h(id) AS (
  SELECT CAST('a' AS CHAR(1))
  UNION ALL
  SELECT e.child FROM edges e JOIN h ON e.parent = h.id
)
SELECT id, COUNT(*) AS cnt FROM h GROUP BY id ORDER BY id;

-- 3. UNION + DISTINCT (correct result)
WITH RECURSIVE h(id) AS (
  SELECT CAST('a' AS CHAR(1))
  UNION
  SELECT DISTINCT e.child FROM edges e JOIN h ON e.parent = h.id
)
SELECT id, COUNT(*) AS cnt FROM h GROUP BY id ORDER BY id;

-- 4. Branching acyclic graph
DELETE FROM edges;
INSERT INTO edges VALUES ('a','b'), ('a','c'), ('b','d'), ('c','d'), ('d','e');
SET SESSION max_recursive_iterations = 4;
WITH RECURSIVE h(id) AS (
  SELECT CAST('a' AS CHAR(1))
  UNION ALL
  SELECT DISTINCT e.child FROM edges e JOIN h ON e.parent = h.id
)
SELECT id, COUNT(*) AS cnt FROM h GROUP BY id ORDER BY id;

DROP DATABASE cte_bug;
