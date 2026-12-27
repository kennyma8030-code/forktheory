"""The city's words as files, for make_lessons.py. Reads only; run it against a copy.

    DATABASE_URL=... python eval/searchpack/lesson_data.py     writes data/<subreddit>.pkl beside itself
"""

import os, sys, time, numpy as np, psycopg2, json, pickle
U=os.environ["DATABASE_URL"]; OUT=os.path.join(os.path.dirname(os.path.abspath(__file__)),"data"); os.makedirs(OUT,exist_ok=True)
c=psycopg2.connect(U); 
SUBS=[r for r in "FoodNYC FoodLosAngeles FoodSanDiego austinfood chicagofood denverfood FoodToronto".split()]
q=c.cursor(); q.execute("set max_parallel_workers_per_gather=4; set work_mem='256MB'")
for s in SUBS:
    t=time.time()
    q.execute("""select w.mention_id, w.comment_id, w.entity_key, coalesce(nullif(w.author,'[deleted]'),w.comment_id), w.score, extract(epoch from w.created_utc)::bigint,
      (w.is_negated or coalesce(m.avoid,false) or (m.opinion='stated' and coalesce(m.overall_level,0)<0)) as knock, w.thread_id,
      case when jsonb_typeof(m.dishes)='array' then m.dishes end, case when jsonb_typeof(m.descriptors)='array' then m.descriptors end, m.neighborhood_hint, m.opinion, m.overall_level, m.is_firsthand
      from mention_weights w join mentions m on m.id=w.mention_id where w.subreddit=%s""",(s,))
    ment=q.fetchall()
    q.execute("""select c.id,c.thread_id,c.body,c.was_deleted_later from comments c where c.id in (select comment_id from mention_weights where subreddit=%s)""",(s,)); com=q.fetchall()
    q.execute("select id,title from threads where subreddit=%s",(s,)); thr=dict(q.fetchall())
    q.execute("""select l.entity_key,l.official_name,l.cuisine,l.boroughs,l.distinct_authors,l.is_chain,l.closed, exists(select 1 from excluded_entities x where x.subreddit=l.subreddit and x.entity_key=l.entity_key) from entity_leaderboard l where l.subreddit=%s""",(s,)); pl=q.fetchall()
    q.execute("select resolved_key, coalesce(summary_v1,summary) from place_summaries where subreddit=%s",(s,)); su=dict(q.fetchall())
    pickle.dump(dict(mentions=ment,comments=com,threads=thr,places=pl,summaries=su),open(f"{OUT}/{s}.pkl","wb"),protocol=5)
    print(s,len(ment),len(com),len(pl),round(time.time()-t),flush=True)
