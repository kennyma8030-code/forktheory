"""Build the tables a restaurant's own page is served from (serving_places.sql).

Runs after the scoring views are refreshed, and only rewrites the places
something happened to: a place's row carries a signature of its mentions and
their scores, and a place whose signature stands is left alone. So the first
build reads everything, once, and the next ones cost one pass over
mention_weights, which the refresh has just written, and a few reads for each
place that was talked about since.

The signature is enough because a mention never changes: its row is written
once, its comment's text is never updated (db.settle_items), and the score
and whether it was deleted are settled together, in the step that also sets
score_settled, which the signature covers. A mention that moves to another
place, or is no longer counted, changes the set of ids of both. What it
cannot see is a mentions row edited by hand; `--full` rebuilds everything.

    python serving_places.py          -> bring the tables up to date
    python serving_places.py --full   -> rebuild every place
"""

import argparse
import os
import time
import zlib

from psycopg2.extras import Json, execute_values

import db
import subreddits
from app import dishes

HERE = os.path.dirname(os.path.abspath(__file__))
SQL_FILE = "serving_places.sql"

# Raise this when the code below, or dishes.py, would build a row differently
# from the same mentions, and the next build rewrites every place.
BUILD = 1

TOP = 15             # how many dishes and descriptors a place's page shows
HOODS = 10
STANDOUTS = 50       # the most /standout-negatives gives

# A place with fewer mentions than this has its comments searched where they
# are: at this size that is a few hundred reads.
TEXT_MIN = 100                                               # TUNE
PART = 200           # mentions in one piece of text, about 20 KB compressed

# Mentions handled in one transaction, so a rebuild never holds a lock on
# more than a slice of the places or needs much memory for one.
BATCH = 20_000

# Two builds at once would do the same work twice. The ASCII bytes "plcPages".
LOCK_KEY = 0x706C6350_61676573

# place_pages.bits, lowest bit first. The six v6 levels the page sorts by and
# the price take three bits each, holding level + 3, so 0 is "said nothing".
ASPECTS = ("food", "value", "service", "atmosphere", "wait")
LEVELS = ("overall_level", "taste_level", "value_level", "service_level",
          "atmosphere_level", "wait_level", "price_level")
NEGATED, FIRSTHAND, NOT_FIRSTHAND = 0, 1, 2      # neither of the last two: not known
ASPECT_AT = {a: 3 + i for i, a in enumerate(ASPECTS)}
LEVEL_AT = {c: 8 + 3 * i for i, c in enumerate(LEVELS)}
DELETED = 29

BITS = " + ".join(
    [f"case when m.is_negated then {1 << NEGATED} else 0 end",
     f"case when m.is_firsthand then {1 << FIRSTHAND} when not m.is_firsthand then {1 << NOT_FIRSTHAND} else 0 end",
     f"case when c.was_deleted_later then {1 << DELETED} else 0 end"]
    + [f"case when jsonb_typeof(m.aspects -> '{a}') = 'number' then {1 << at} else 0 end"
       for a, at in ASPECT_AT.items()]
    + [f"coalesce(m.{c} + 3, 0) * {1 << at}" for c, at in LEVEL_AT.items()])


def _dish_sigs():
    """[(subreddit, entity_key, signature)] of every place the dish groups
    files decide something about."""
    return [(sub, key, zlib.crc32(repr((sorted(labels.items()), sorted(dropped))).encode("utf-8"), BUILD))
            for sub in subreddits.SUBREDDITS
            for key, (labels, dropped) in dishes.places(sub).items()]


def _find_changed(cur, full):
    """Fill place_todo with the places whose row is missing or out of date.
    Returns how many there are and how many mentions they have."""
    cur.execute("""
        drop table if exists pg_temp.place_dish_sig, pg_temp.place_todo, pg_temp.place_rows;
        create temp table place_dish_sig (subreddit text, entity_key text, sig bigint);
    """)
    execute_values(cur, "insert into place_dish_sig values %s", _dish_sigs(), page_size=5000)
    cur.execute("analyze place_dish_sig")
    cur.execute("""
        create temp table place_todo as
        select x.*, ((sum(n) over (order by subreddit, entity_key) - n) / %(batch)s)::int as batch
        from (
          select n.subreddit, n.entity_key, n.n, n.sig, coalesce(d.sig, %(build)s) as dish_sig
          from (
            select w.subreddit, w.entity_key, count(*)::int as n,
                   bit_xor(hashint8extended(w.mention_id, coalesce(w.score, 0)::bigint * 2
                                                          + w.score_settled::int)) as sig
            from mention_weights w
            join entity_leaderboard l on l.subreddit = w.subreddit and l.entity_key = w.entity_key
            group by 1, 2
          ) n
          left join place_dish_sig d on d.subreddit = n.subreddit and d.entity_key = n.entity_key
          left join place_pages p on p.subreddit = n.subreddit and p.entity_key = n.entity_key
          where %(full)s or p.sig is distinct from n.sig
             or p.dish_sig is distinct from coalesce(d.sig, %(build)s)
        ) x
    """, {"batch": BATCH, "build": BUILD, "full": full})
    cur.execute("analyze place_todo")
    cur.execute("select count(*), coalesce(sum(n), 0), coalesce(max(batch), -1) + 1 from place_todo")
    return cur.fetchone()


def _gather(cur):
    """Copy what the changed places' rows are made of into place_rows, in one
    statement: for a few places Postgres looks their mentions up, for all of
    them it reads each table through once."""
    cur.execute(f"""
        create temp table place_rows as
        select d.batch, d.n, w.subreddit, w.entity_key, w.mention_id::int as id, w.comment_id,
               extract(epoch from w.created_utc)::int as at, coalesce(w.score, 0) as score, {BITS} as bits,
               case when jsonb_typeof(m.dishes) = 'array' and m.dishes <> '[]' then m.dishes end as dishes,
               case when jsonb_typeof(m.descriptors) = 'array' then m.descriptors end as descriptors,
               m.neighborhood_hint as hood,
               case when v.is_firsthand and v.worst <= p.strong_neg and v.age_days <= p.recent_days
                    then v.worst * v.w_agree end as harsh,
               case when d.n >= {TEXT_MIN} then c.body end as body
        from place_todo d
        join mention_weights w on w.subreddit = d.subreddit and w.entity_key = d.entity_key
        join mentions m on m.id = w.mention_id
        join comments c on c.id = w.comment_id
        left join mention_v2 v on v.mention_id = w.mention_id
        cross join scoring_v2_params p
        order by d.batch
    """)
    cur.execute("create index on place_rows (batch)")
    cur.execute("analyze place_rows")


# The most named values of a list column, as the page orders them: by how
# many mentions name them, then by name. A mention counts once per time it
# lists a value, as queries._jsonb_top counts.
def _top_sql(source, limit):
    return f"""
        select subreddit, entity_key,
               jsonb_agg(jsonb_build_array(name, n) order by n desc, name) as top
        from (select subreddit, entity_key, name, count(*) as n,
                     row_number() over (partition by subreddit, entity_key order by count(*) desc, name) as nth
              from ({source}) named
              group by 1, 2, 3) counted
        where nth <= {limit}
        group by 1, 2"""


WRITE_PAGES = f"""
    with r as materialized (select * from place_rows where batch = %(batch)s),
    lists as (
      select subreddit, entity_key,
             array_agg(id order by at desc, id) as ids, array_agg(at order by at desc, id) as times,
             array_agg(score order by at desc, id) as scores, array_agg(bits order by at desc, id) as bits,
             (array_agg(id order by harsh, at desc, id) filter (where harsh is not null))[1:{STANDOUTS}] as standouts
      from r group by 1, 2
    ),
    descriptors as ({_top_sql("select subreddit, entity_key, v as name from r "
                              "cross join lateral jsonb_array_elements_text(r.descriptors) v", TOP)}),
    hoods as ({_top_sql("select subreddit, entity_key, hood as name from r where hood is not null", HOODS)})
    insert into place_pages as p (subreddit, entity_key, sig, dish_sig, ids, times, scores, bits,
                                  dishes, descriptors, hoods, standouts)
    select d.subreddit, d.entity_key, d.sig, d.dish_sig, l.ids, l.times, l.scores, l.bits,
           coalesce(o.top, '[]'), coalesce(e.top, '[]'), coalesce(h.top, '[]'), l.standouts
    from place_todo d
    join lists l on l.subreddit = d.subreddit and l.entity_key = d.entity_key
    left join descriptors e on e.subreddit = d.subreddit and e.entity_key = d.entity_key
    left join hoods h on h.subreddit = d.subreddit and h.entity_key = d.entity_key
    left join (select x->>0 as subreddit, x->>1 as entity_key, x->2 as top
               from jsonb_array_elements(%(dishes)s) x) o
      on o.subreddit = d.subreddit and o.entity_key = d.entity_key
    where d.batch = %(batch)s
    -- In the table's own order, so places that are written together lie
    -- together, and two writers could never wait on each other.
    order by d.subreddit, d.entity_key
    on conflict (subreddit, entity_key) do update
      set sig = excluded.sig, dish_sig = excluded.dish_sig, ids = excluded.ids, times = excluded.times,
          scores = excluded.scores, bits = excluded.bits, dishes = excluded.dishes,
          descriptors = excluded.descriptors, hoods = excluded.hoods, standouts = excluded.standouts
"""

# Only the pieces whose mentions changed: a comment's text never does.
WRITE_TEXTS = f"""
    with r as (
      select subreddit, entity_key, id, body,
             (row_number() over (partition by subreddit, entity_key order by at, id) - 1) / {PART} as part
      from place_rows where batch = %(batch)s and n >= {TEXT_MIN}
    ),
    parts as (
      select subreddit, entity_key, part::int as part, array_agg(id order by id) as ids,
             array_agg(body order by id) as bodies
      from r group by 1, 2, 3
    )
    insert into place_texts as t (subreddit, entity_key, part, ids, bodies)
    select x.* from parts x
    left join place_texts old on old.subreddit = x.subreddit and old.entity_key = x.entity_key and old.part = x.part
    where old.ids is distinct from x.ids
    order by x.subreddit, x.entity_key, x.part
    on conflict (subreddit, entity_key, part) do update set ids = excluded.ids, bodies = excluded.bodies
"""

# Pieces past the end of a place that shrank, or of one now too small to keep.
TRIM_TEXTS = f"""
    delete from place_texts t using place_todo d
    where d.batch = %(batch)s and t.subreddit = d.subreddit and t.entity_key = d.entity_key
      and (d.n < {TEXT_MIN} or t.part > (d.n - 1) / {PART})
"""


def _write(cur, batch):
    cur.execute("""
        select subreddit, entity_key, jsonb_agg(dishes) from place_rows
        where batch = %s and dishes is not null group by 1, 2
    """, (batch,))
    named = [[sub, key, [[d["name"], d["n"]] for d in dishes.top(rows, sub, key, TOP)]]
             for sub, key, rows in cur.fetchall()]
    cur.execute(WRITE_PAGES, {"batch": batch, "dishes": Json([x for x in named if x[2]])})
    cur.execute(WRITE_TEXTS, {"batch": batch})
    cur.execute(TRIM_TEXTS, {"batch": batch})


def _forget_gone(cur):
    """Drop the places that have left the board: merged into another, put on
    the excluded list, or with no mention left that counts."""
    gone = 0
    for table in ("place_pages", "place_texts"):
        cur.execute(f"""delete from {table} p where not exists (
                          select 1 from entity_leaderboard l
                          where l.subreddit = p.subreddit and l.entity_key = p.entity_key)""")
        gone = gone or cur.rowcount
    return gone


def apply(conn):
    """Create the tables where they are missing."""
    with open(os.path.join(HERE, SQL_FILE), encoding="utf-8") as f, conn.cursor() as cur:
        cur.execute(f.read())
    conn.commit()


def build(conn, verbose=True, full=False):
    """Bring the tables up to date with the scoring views as they are now.
    Returns how many places were rewritten.

    Committed a batch at a time. A reader in between finds each place either
    as it was or as it is, never half of one, and the site goes on answering
    throughout: nothing here takes a lock a read waits for."""
    began = time.time()
    apply(conn)
    with conn.cursor() as cur:
        cur.execute("select pg_advisory_lock(%s)", (LOCK_KEY,))
        conn.commit()
        try:
            cur.execute("select set_config('work_mem', '64MB', false)")
            places, mentions, batches = _find_changed(cur, full)
            if places:
                _gather(cur)
            conn.commit()
            for batch in range(batches):
                _write(cur, batch)
                conn.commit()
            gone = _forget_gone(cur)
            cur.execute("""update place_version set version = version + 1, at = now()""")
            cur.execute("drop table if exists pg_temp.place_dish_sig, pg_temp.place_todo, pg_temp.place_rows")
            conn.commit()
        finally:
            conn.rollback()
            cur.execute("reset work_mem")
            cur.execute("select pg_advisory_unlock(%s)", (LOCK_KEY,))
            conn.commit()
    if verbose:
        print(f"  place pages: {places:,} of the places rewritten from {mentions:,} mentions, "
              f"{gone:,} dropped ({time.time() - began:.1f}s)", flush=True)
    return places


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--full", action="store_true", help="rebuild every place, changed or not")
    args = ap.parse_args()
    build(db.connect(), full=args.full)


if __name__ == "__main__":
    main()
