"""Things people could type, made from the site's own words, to teach the small
encoder (student.py) what the large model says of them.

    python eval/searchpack/make_lessons.py      data/*.pkl -> queries.json

Dishes, descriptors, cuisines and neighborhoods as commenters wrote them, put
into forty shapes a query takes; thread titles; and short runs of words out of
comments. No judged query of eval/search was looked at to write the shapes,
and student.py leaves out any lesson that is one, word for word.
"""

import pickle,collections,random,re,json
R=random.Random(7); S="FoodNYC FoodLosAngeles FoodSanDiego austinfood chicagofood denverfood FoodToronto".split()
dish,tag,hood=collections.Counter(),collections.Counter(),collections.Counter(); titles=[]; bodies=[]; cuisines=set()
for s in S:
    d=pickle.load(open(f"data/{s}.pkl","rb"))
    for m in d["mentions"]:
        for c,vs in((dish,m[8]),(tag,m[9])):
            for v in vs or []:
                if isinstance(v,str) and 1<len(v)<60: c[" ".join(v.lower().split())]+=1
        if m[10] and len(m[10])<30: hood[m[10].lower()]+=1
    titles+=list(d["threads"].values()); bodies+=[c[2] for c in R.sample(d["comments"],20000)]; cuisines|={p[2] for p in d["places"] if p[2]}
out=collections.OrderedDict()
def add(q,src):
    q=" ".join(q.split())[:200].strip()
    if len(q)>1 and q not in out: out[q]=src
for c,k in((dish,3),(tag,2)):
    for v,n in c.items():
        if n>=k: add(v,"term")
for c in cuisines: add(c.lower(),"term")
OCC="""date night|first date|anniversary|birthday dinner|birthday|big group|group of 8|large party|kids|toddlers|family dinner|parents visiting|in laws|business lunch|client dinner|solo dining|eating alone|girls night|bachelorette|late night|after the bar|after midnight|before a show|pre theater|brunch|breakfast|lunch|weekday lunch|quick bite|happy hour|takeout|delivery|picnic|rainy day|cold weather|hangover|summer evening|christmas eve|thanksgiving|new years eve|valentines day|working remotely|studying|catching up with friends|watching the game|celebrating a promotion|graduation|rehearsal dinner|wedding|out of town guests|tourists|locals|dog|stroller|vegans|vegetarians|gluten free|celiac|picky eaters|dairy free|nut allergy|halal|kosher""".split("|")
ADJ="""cheap|affordable|good value|expensive but worth it|splurge|under $20|quiet|loud|lively|cozy|romantic|intimate|fancy|upscale|casual|laid back|hole in the wall|hidden gem|underrated|overrated|trendy|old school|classic|authentic|modern|fusion|spicy|mild|fresh|crispy|juicy|greasy|healthy|light|hearty|rich|homemade|handmade|wood fired|fast|no wait|walk in friendly|easy reservation|outdoor seating|rooftop|with a view|candlelit|good service|friendly staff|great cocktails|good wine list|natural wine|byob|cash only|big portions|small plates|tasting menu|prix fixe|all you can eat|counter service|family style|family run|michelin star|new|open late|open early|instagrammable|kid friendly|dog friendly|unpretentious|not touristy|not too loud|no tipping|consistently good""".split("|")
def w(c,p=.6):
    ks=[k for k,n in c.items() if n>=3]; ws=[c[k]**p for k in ks]; return lambda:R.choices(ks,ws)[0]
D,T,H=w(dish),w(tag),w(hood); O=lambda:R.choice(OCC); A=lambda:R.choice(ADJ); C=lambda:R.choice(sorted(cuisines)).lower()
P=[lambda:f"{A()} {D()}",lambda:f"{A()} {T()}",lambda:f"{D()} for {O()}",lambda:f"{T()} for {O()}",lambda:f"{A()} {O()}",lambda:f"{A()} and {A()}",lambda:f"{A()} place for {O()}",lambda:f"{D()} and {D()}",lambda:f"{T()} with {A()}",
 lambda:f"{D()} in {H()}",lambda:f"{A()} {C()} in {H()}",lambda:f"best {D()}",lambda:f"best {D()} in {H()}",lambda:f"{T()} {D()}",lambda:f"{T()} {T()}",lambda:f"{A()} {A()} {D()}",lambda:f"{C()} {D()}",lambda:f"{C()} {A()}",
 lambda:f"somewhere {A()} for {O()}",lambda:f"where to get {D()}",lambda:f"where can i find {A()} {D()}",lambda:f"place with {A()} {D()}",lambda:f"good {T()} near {H()}",lambda:f"{O()} {H()}",lambda:f"{A()} {D()} {H()}",lambda:f"{D()} that is {A()}",
 lambda:f"not {A()}",lambda:f"{C()} but not {A()}",lambda:f"{D()} no {D()}",lambda:f"i want {D()}",lambda:f"{A()} spot to eat {D()} for {O()}",lambda:f"{T()} {O()} {A()}",lambda:f"restaurants like {T()} but {A()}",lambda:f"{D()} {O()}",lambda:f"what is a good {A()} restaurant for {O()}",lambda:f"{A()} {O()} dinner",lambda:f"{A()} atmosphere",lambda:f"{A()} bar with {D()}"]
for _ in range(150000):
    q=R.choice(P)()
    if R.random()<.04 and len(q)>5: i=R.randrange(1,len(q)-1); q=q[:i]+q[i+1:]   # a typing slip
    add(q,"made")
for t in titles:
    t=t.strip()
    if len(t)<=110: add(t if R.random()<.3 else re.sub(r"[^\w\s'&$-]"," ",t.lower()),"title")
for b in bodies:
    ws=re.sub(r"http\S+|[\[\]()*_>#|]"," ",b).split()
    if len(ws)>=4: n=R.randint(2,10); i=R.randrange(0,max(1,len(ws)-n)); add(" ".join(ws[i:i+n]).lower().strip(".,!?;: "),"span")
L=[(q,s) for q,s in out.items()]; R.shuffle(L); print(collections.Counter(s for _,s in L),len(L)); json.dump(L,open("queries.json","w",encoding="utf-8")); print(R.sample(L,40))
