"""The large model's vectors of the lessons. A PAID call: 330,000 of them cost about 0.15 dollars.

    OPENROUTER_API_KEY=... python eval/searchpack/buy_vectors.py 0.20     queries.json -> bought.json, bought.npy

The number is the most it may spend. Safe to stop and start again.
"""
import sys,json,time,os,numpy as np,concurrent.futures as cf,threading; sys.path.insert(0,os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import embedding as E
Q=json.load(open("queries.json",encoding="utf-8")); sp=[x for x in Q if x[1]=="span"][:40000]; Q=[x for x in Q if x[1]!="span"]+sp
import random; random.Random(3).shuffle(Q); json.dump(Q,open("bought.json","w",encoding="utf-8"))
n=len(Q); M=np.lib.format.open_memmap("bought.npy","w+",dtype="f2",shape=(n,1024)) if not os.path.exists("bought.npy") else np.lib.format.open_memmap("bought.npy","r+")
b=E.Budget(float(sys.argv[1])); t0=time.time(); done=[0]
todo=[i for i in range(0,n,128) if not M[i].any()]
def one(i):
    try:
        r=E.embed_batch([E.format_query(q) for q,_ in Q[i:i+128]],b,timeout=60)
        M[i:i+128]=np.array([v if v else [0]*1024 for v,_ in r],dtype="f2"); done[0]+=1
        if done[0]%200==0: print(done[0],len(todo),round(time.time()-t0),"s $",round(b.spent,4),flush=True)
    except Exception as e: print(type(e).__name__,str(e)[:120],flush=True)
with cf.ThreadPoolExecutor(12) as ex: list(ex.map(one,todo))
M.flush(); print("done",n,"spent",b.spent,"tokens",b.tokens,round(time.time()-t0),"s; empty",int((~np.asarray(M[:,:8]).any(1)).sum()))
