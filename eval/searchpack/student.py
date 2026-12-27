"""The small encoder of app/queryvec.py, taught to give the large one's vectors.

    python eval/searchpack/student.py 60 big '{"d":384,"ff":1152,"h":6,"layers":4,"p":0.1}'

Reads bought.json and bought.npy (buy_vectors.py) and data/FoodNYC_vec.npy, any
sample of comment vectors, which says along which directions a mistake moves
comments about. Writes big.pt, for export_encoder.py. Needs torch and a graphics
card, and takes minutes. The first 6,000 lessons are kept back to be tested on.

Tried and not better on the judged queries: twice the lessons, in more shapes
(-0.011 nDCG@10 against the large model, this one -0.008, when each was new), a
wider network (-0.009). Smaller ones were worse.
"""

import json,numpy as np,torch,torch.nn as nn,torch.nn.functional as F,re,zlib,collections,sys,time,random,unicodedata,glob,os
G="cuda"; NG=1<<16; MAXW=24; MAXG=20
def words(q):
    q=unicodedata.normalize("NFKC",q.lower()).replace("’","'")
    return re.findall(r"[^\W_]+(?:'[^\W_]+)*|[$&+%]",q)[:MAXW]
def grams(w):
    s=f"<{w}>"; return [zlib.crc32(s[i:i+n].encode())%NG+1 for n in(3,4,5) for i in range(len(s)-n+1)][:MAXG]
class Tok:
    def __init__(s,vocab): s.v={w:i+2 for i,w in enumerate(vocab)}; s.c={}
    def __call__(s,qs):
        W=np.zeros((len(qs),MAXW),np.int32); N=np.zeros((len(qs),MAXW,MAXG),np.int32)
        for i,q in enumerate(qs):
            for j,w in enumerate(words(q) or ["?"]):
                W[i,j]=s.v.get(w,1); g=s.c.get(w)
                if g is None: g=s.c[w]=grams(w)
                N[i,j,:len(g)]=g
        return W,N
class Block(nn.Module):
    def __init__(s,d,h,ff,p): super().__init__(); s.h=h; s.n1=nn.LayerNorm(d); s.n2=nn.LayerNorm(d); s.qkv=nn.Linear(d,3*d); s.o=nn.Linear(d,d); s.f1=nn.Linear(d,ff); s.f2=nn.Linear(ff,d); s.p=p
    def forward(s,x,m):
        B,T,D=x.shape; q,k,v=s.qkv(s.n1(x)).view(B,T,3,s.h,D//s.h).permute(2,0,3,1,4)
        a=F.scaled_dot_product_attention(q,k,v,attn_mask=m[:,None,None,:]); x=x+F.dropout(s.o(a.transpose(1,2).reshape(B,T,D)),s.p,s.training)
        return x+F.dropout(s.f2(F.relu(s.f1(s.n2(x)))),s.p,s.training)
class Student(nn.Module):
    def __init__(s,nv,e=128,d=256,h=4,ff=768,layers=3,p=.05):
        super().__init__(); s.w=nn.Embedding(nv+2,e,padding_idx=0); s.g=nn.Embedding(NG+1,e,padding_idx=0); s.up=nn.Linear(e,d); s.pos=nn.Parameter(torch.randn(MAXW,d)*.02)
        nn.init.normal_(s.w.weight,0,.1); nn.init.normal_(s.g.weight,0,.05); s.b=nn.ModuleList(Block(d,h,ff,p) for _ in range(layers)); s.n=nn.LayerNorm(d); s.att=nn.Linear(d,1); s.out=nn.Linear(d,1024); s.p=p
    def forward(s,W,N):
        m=W>0; w=W
        if s.training: w=torch.where((torch.rand(W.shape,device=W.device)<.05)&m,torch.ones_like(W),W)
        g=(N>0).sum(-1,keepdim=True).clamp(min=1); x=s.up(s.w(w)+s.g(N).sum(2)/g.sqrt())+s.pos
        for b in s.b: x=b(x,m)
        x=s.n(x); a=s.att(x).squeeze(-1).masked_fill(~m,-1e4).softmax(-1); return s.out((x*a[...,None]).sum(1))
def banned():
    "every text of the evaluation set, so that none of it is learned from; read here and shown nowhere"
    out=set()
    def walk(o):
        if isinstance(o,str): out.add(" ".join(words(o)))
        elif isinstance(o,dict): [walk(v) for v in o.values()]
        elif isinstance(o,list): [walk(v) for v in o]
    fs=[f for d in [os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),"search","")] for f in glob.glob(d+"*.json")]
    for f in fs: walk(json.load(open(f,encoding="utf-8")))
    assert fs; return out
def data():
    Q=json.load(open("bought.json",encoding="utf-8")); Y=np.load("bought.npy")
    ban=banned(); ok=np.abs(Y[:,:8]).sum(1)>0; q=[a for a,_ in Q]; src=np.array([b for _,b in Q])
    bad=np.array([" ".join(words(a)) in ban for a in q]); print("left out because the evaluation has them:",int(bad.sum())); return q,src,Y,ok&~bad
if __name__=="__main__":
    ep=int(sys.argv[1]); name=sys.argv[2]; cfg=json.loads(sys.argv[3]) if len(sys.argv)>3 else {}
    q,src,Y,ok=data(); n=len(q); test=np.zeros(n,bool); test[:6000]=True; tri=np.flatnonzero(ok&~test)[::int(os.environ.get("EVERY","1"))]; tei=np.flatnonzero(ok&test)
    cnt=collections.Counter(w for i in tri for w in words(q[i])); vocab=[w for w,c in cnt.most_common(30000) if c>=3]; tok=Tok(vocab); print("words",len(vocab),"train",len(tri))
    W,N=tok(q); W=torch.tensor(W,device=G); N=torch.tensor(N,device=G); Y=torch.tensor(Y.astype("f4"),device=G); Y=F.normalize(Y,dim=1); mu=Y[tri].mean(0)
    X=torch.tensor(np.load("data/FoodNYC_vec.npy",mmap_mode="r")[::4].astype("f4"),device=G); C=torch.cov(X.T); ev,U=torch.linalg.eigh(C); Dm=U*ev.clamp(min=0).sqrt(); Dm=Dm/Dm.norm()*32
    m=Student(len(vocab),**cfg).to(G); print("params",sum(p.numel() for p in m.parameters())/1e6)
    with torch.no_grad(): m.out.bias.copy_(mu); m.out.weight.mul_(.1)
    opt=torch.optim.AdamW(m.parameters(),lr=2e-3,weight_decay=.02); B=1024; T=ep*len(tri)//B; sch=torch.optim.lr_scheduler.OneCycleLR(opt,2e-3,total_steps=T+1,pct_start=.05); tr=torch.tensor(tri,device=G); t0=time.time(); step=0
    def ev_():
        m.eval()
        with torch.no_grad(), torch.autocast(G,dtype=torch.bfloat16): P=torch.cat([m(W[tei[a:a+2000]],N[tei[a:a+2000]]) for a in range(0,len(tei),2000)]).float()
        P=F.normalize(P,dim=1); c=(P*Y[tei]).sum(1).cpu().numpy(); m.train(); s_=src[tei]
        # agreement of the scores over documents, the thing that ranks
        A=P@X[:20000].T; Bt=Y[tei]@X[:20000].T; A=A-A.mean(1,keepdim=True); Bt=Bt-Bt.mean(1,keepdim=True); r=((A*Bt).sum(1)/A.norm(dim=1)/Bt.norm(dim=1)).cpu().numpy()
        return " ".join(f"{k}:{c[s_==k].mean():.3f}/{r[s_==k].mean():.3f}" for k in("term","made","title","span"))
    for e in range(ep):
        p=tr[torch.randperm(len(tr),device=G)]
        for a in range(0,len(p)-B+1,B):
            i=p[a:a+B]
            with torch.autocast(G,dtype=torch.bfloat16): o=m(W[i],N[i])
            o=F.normalize(o.float(),dim=1); d=o-Y[i]; loss=(d**2).sum(1).mean()+((d@Dm)**2).sum(1).mean()
            opt.zero_grad(); loss.backward(); nn.utils.clip_grad_norm_(m.parameters(),1.); opt.step()
            if step<T: sch.step()
            step+=1
        if e%5==4 or e==ep-1: print(e+1,round(time.time()-t0),"s loss",round(loss.item(),4),"cos/score agreement",ev_(),flush=True)
    torch.save(dict(sd=m.state_dict(),vocab=vocab,cfg=cfg),f"{name}.pt")
