"""UNION with DISTINCT in the recursive member (paper on semantics).

Checks that in PostgreSQL and SQLite, DISTINCT in the recursive member of a UNION query changes neither
the number of rows nor (in PostgreSQL) the number of WorkTable Scan executions.
Run: LD_LIBRARY_PATH=<directory with libsqlite3.so.0> python3 -I union_distinct_check.py > results/union_distinct_<date-time>.txt
"""
import sqlite3, subprocess
def dia(k):
    r=[]
    for i in range(k):
        v,a,b,w=3*i,3*i+1,3*i+2,3*i+3; r+=[(v,a),(a,w),(v,b),(b,w)]
    return r
DS={'repeated':([(1,3),(1,3),(2,3),(3,4)],[1,2]),'diamonds_k10':(dia(10),[0]),'cycle':([(1,2),(2,3),(3,1)],[1])}
for name,(rows,anc) in DS.items():
    a=' UNION '.join(f'SELECT {x}' for x in anc)
    qs={'union':f"WITH RECURSIVE h(id) AS ({a} UNION SELECT e.c FROM g e JOIN h ON e.p=h.id) SELECT COUNT(*) FROM h",
        'union_distinct':f"WITH RECURSIVE h(id) AS ({a} UNION SELECT DISTINCT e.c FROM g e JOIN h ON e.p=h.id) SELECT COUNT(*) FROM h"}
    c=sqlite3.connect(':memory:'); c.execute('create table g(p,c)'); c.executemany('insert into g values(?,?)',rows)
    sq={k:c.execute(q).fetchone()[0] for k,q in qs.items()}
    data='\n'.join(f'{p}\t{q}' for p,q in rows)
    pg={}
    for k,q in qs.items():
        p=subprocess.run(['docker','exec','-i','pg_latest','psql','-X','-U','postgres','-A','-t','-q'],input=f"DROP TABLE IF EXISTS g; CREATE TABLE g(p int,c int);\nCOPY g FROM STDIN;\n{data}\n\\.\nEXPLAIN (ANALYZE, TIMING OFF, COSTS OFF) {q};\n{q};\n",capture_output=True,text=True)
        loops=[l.strip() for l in p.stdout.splitlines() if 'WorkTable Scan' in l]
        pg[k]=(p.stdout.strip().splitlines()[-1], loops, p.stderr.strip()[:100])
    print(name,'SQLite',sqlite3.sqlite_version,sq,'| PG',pg)
