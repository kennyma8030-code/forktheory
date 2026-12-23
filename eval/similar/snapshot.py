"""One read-only copy of what the similarity experiments need, as parquet files.

Every method is tested on the same frozen data, so a difference between two
results is a difference between methods and not a poller run in between, and
production is read once instead of by every experiment. Nothing here writes to
the database: the session is opened read only.

    python eval/similar/snapshot.py C:/path/to/.env

Files land in SIMILAR_DATA (lab.DATA), outside the repo, because they hold
Reddit users' comments. Authors are kept only as a hash: the experiments need to
know that two comments are one person's, never whose they are.
"""

import concurrent.futures
import io
import json
import sys
import time

import pandas as pd
import psycopg2
from dotenv import dotenv_values

from lab import CITIES, SNAP

PERSON = "md5('similar:' || coalesce(nullif(w.author, '[deleted]'), w.comment_id))"

# Mentions come through mention_weights, so they are the live ones under their
# resolved key, exactly what the board counts. better_than/worse_than are read
# from `mentions` itself: the live_mentions view predates those columns.
QUERIES = {
    "places": """
        select l.subreddit, l.entity_key as key, coalesce(l.official_name, '') as official_name,
               l.distinct_authors as people, l.raw_mentions as mentions, l.last_seen,
               coalesce(pl.cuisine, l.cuisine) as cuisine, pl.neighborhood, l.boroughs::text as areas,
               coalesce(l.closed, false) as closed, l.location_count,
               r.pct_pos, r.recommenders, r.rankable,
               l.food, l.value, l.service, l.atmosphere, l.wait, s.summary
        from entity_leaderboard l
        left join place_labels pl on pl.subreddit = l.subreddit and pl.name_key = l.entity_key
        left join entity_rating r on r.subreddit = l.subreddit and r.entity_key = l.entity_key
        left join place_summaries s on s.subreddit = l.subreddit and s.resolved_key = l.entity_key
        where l.subreddit = '{sub}'""",
    "mentions": f"""
        select w.mention_id, w.entity_key as key, w.typed_key, m.restaurant_raw as typed, w.comment_id,
               w.thread_id, w.chain_id, {PERSON} as person, w.created_utc, w.score, w.is_negated,
               w.prompted, m.is_firsthand, m.kind, m.named_in, m.neighborhood_hint,
               m.opinion, m.overall_level, m.avoid, m.price_level, m.timeframe, m.trend, m.status,
               m.dishes::text as dishes, m.descriptors::text as descriptors, m.notes::text as notes,
               m.better_than::text as better_than, m.worse_than::text as worse_than
        from mention_weights w join mentions m on m.id = w.mention_id
        where w.subreddit = '{{sub}}'""",
    "comments": """
        select c.id as comment_id, c.thread_id, c.body, c.created_utc, c.was_deleted_later is not null as gone
        from comments c
        where c.subreddit = '{sub}'
          and exists (select 1 from mention_weights w where w.comment_id = c.id)""",
    "threads": "select id as thread_id, title, selftext, created_utc from threads where subreddit = '{sub}'",
    "alias": "select entity_key as typed_key, resolved_key as key, method from entity_alias where subreddit = '{sub}'",
}


# COPY writes a boolean as t or f. Named, not guessed from the values: a place
# really can be called "T".
FLAGS = ("closed", "rankable", "is_negated", "prompted", "is_firsthand", "avoid", "gone")


def flags(df):
    for c in set(FLAGS) & set(df.columns):
        b = df[c].map({"t": True, "f": False})
        if b.isna().sum() != df[c].isna().sum():
            raise ValueError(f"{c} holds something other than t and f")
        df[c] = b.astype("boolean" if b.isna().any() else bool)
    return df


def pull(url, name, sub):
    started = time.time()
    conn = psycopg2.connect(url, options="-c default_transaction_read_only=on -c statement_timeout=600000")
    try:
        conn.set_session(readonly=True)
        buf = io.BytesIO()
        with conn.cursor() as cur:
            cur.copy_expert(f"copy ({QUERIES[name].format(sub=sub)}) to stdout with (format csv, header)", buf)
        buf.seek(0)
        # Keys and typed names can be the word "null" or "nan", which pandas
        # would read as missing: only an empty field is.
        df = pd.read_csv(buf, keep_default_na=False, na_values=[""], low_memory=False)
        df = flags(df)
        out = SNAP / sub / f"{name}.parquet"
        out.parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(out, index=False)
        return sub, name, len(df), round(time.time() - started, 1)
    finally:
        conn.close()


def main():
    url = dotenv_values(sys.argv[1])["DATABASE_URL"]
    done = []
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        jobs = [pool.submit(pull, url, name, sub) for sub in CITIES for name in QUERIES]
        for job in concurrent.futures.as_completed(jobs):
            done.append(job.result())
            print(*done[-1], flush=True)
    (SNAP / "manifest.json").write_text(json.dumps(
        {"taken_at": pd.Timestamp.now("UTC").isoformat(), "rows": sorted(d[:3] for d in done)}, indent=1))


if __name__ == "__main__":
    main()
