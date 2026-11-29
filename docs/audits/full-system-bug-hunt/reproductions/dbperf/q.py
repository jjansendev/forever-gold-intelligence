import sqlite3,sys,time
c=sqlite3.connect(sys.argv[1]); 
for s in sys.argv[2:]:
    t=time.time()
    try:
        rows=c.execute(s).fetchall()
    except Exception as e: rows=[("ERR",str(e))]
    print("--",s[:120],f"({time.time()-t:.2f}s)")
    for r in rows[:60]: print(r)
