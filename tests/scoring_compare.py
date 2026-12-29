"""The scores as the old files worked them out, to hold the new ones to.

tests/oracle_scoring holds scoring.sql, scoring_v2.sql and resolve.sql as they
were at 9a0bb0d, when every refresh rebuilt eleven materialized views from the
raw tables. oracle() runs them into a schema of their own at a clock of the
caller's choosing, and differences() compares two sets of tables row by row.
Slow and plain, which is the point of an oracle.
"""

import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
TOLERANCE = 1e-9

# table: its key. rating_mentions and mention_v2 are views now and compared all
# the same; the columns left out are gone (aspects is five columns today).
KEYS = {
    "entity_alias": ("subreddit", "entity_key"),
    "mention_weights": ("mention_id",),
    "rating_mentions": ("mention_id",),
    "place_voices": ("subreddit", "entity_key", "person"),
    "place_recommenders": ("subreddit", "entity_key", "person"),
    "place_category_voices": ("subreddit", "entity_key", "category", "person"),
    "entity_rating": ("subreddit", "entity_key"),
    "entity_category_rating": ("subreddit", "entity_key", "category"),
    "mention_v2": ("mention_id",),
    "momentum_windows": ("subreddit", "window_days"),
    "mention_resolution": ("subreddit", "entity_key"),
    "entity_leaderboard": ("subreddit", "entity_key"),
    "entity_leaderboard_v2": ("subreddit", "entity_key"),
    "aspect_scores": ("subreddit", "entity_key", "aspect"),
    "aspect_scores_v2": ("subreddit", "entity_key", "aspect"),
    "entity_momentum_all": ("subreddit", "entity_key", "window_days"),
}


def oracle_sql(now, folder=os.path.join(HERE, "oracle_scoring")):
    """The old files as one script that only creates, with now() at `now`, and
    with the rating's window of today: all time, which they had a year for."""
    out = []
    for name in ("scoring.sql", "scoring_v2.sql", "resolve.sql"):
        with open(os.path.join(folder, name), encoding="utf-8") as f:
            sql = re.sub(r"--[^\n]*", "", f.read())
        sql = re.sub(r"do \$\$.*?end \$\$;", "", sql, flags=re.S)
        sql = re.sub(r"drop view if exists[^;]*;", "", sql)
        sql = re.sub(r"\b365(\s+as window_days)", r"36500\1", sql)
        out.append(re.sub(r"\bnow\(\)", f"'{now}'::timestamptz", sql))
    return "\n".join(out)


def oracle(conn, now, schema="oracle"):
    """Build the old views in `schema`, from the raw tables in public."""
    with conn.cursor() as cur:
        cur.execute(f"drop schema if exists {schema} cascade; create schema {schema}")
        cur.execute("select set_config('search_path', %s, true)", (f"{schema}, public",))
        cur.execute(oracle_sql(now))
    conn.commit()


def differences(conn, old="oracle", new="public", tables=tuple(KEYS), show=3, now=None):
    """{table: rows that are missing, extra or different}, for the tables where
    there are any. Numbers may differ by TOLERANCE, relative above one."""
    found = {}
    with conn.cursor() as cur:
        if now is not None:
            cur.execute("select set_config('nyceats.now', %s, true)", (str(now),))
        for table in tables:
            cur.execute("""select a.attname, a.atttypid::regtype::text from pg_attribute a
                           where a.attrelid = %s::regclass and a.attnum > 0 and not a.attisdropped
                             and exists (select 1 from pg_attribute b where b.attrelid = %s::regclass
                                                                       and b.attname = a.attname)
                           order by a.attnum""", (f"{old}.{table}", f"{new}.{table}"))
            key, tests = KEYS[table], []
            for col, kind in cur.fetchall():
                if col in key:
                    continue
                a, b = f'a."{col}"', f'b."{col}"'
                if kind in ("double precision", "numeric", "real"):
                    tests.append(f"(({a} is null) <> ({b} is null) or abs({a}::float8 - {b}::float8) > "
                                 f"{TOLERANCE} * greatest(1, abs({a}::float8)))")
                else:
                    tests.append(f"{a} is distinct from {b}")
            on = " and ".join(f'a."{k}" = b."{k}"' for k in key)
            cur.execute(f"""select row_to_json(a)::text, row_to_json(b)::text, count(*) over ()
                            from {old}.{table} a full join {new}.{table} b on {on}
                            where a."{key[0]}" is null or b."{key[0]}" is null or {' or '.join(tests)}
                            limit {show}""")
            rows = cur.fetchall()
            if rows:
                found[table] = (rows[0][2], [r[:2] for r in rows])
    conn.commit()
    return found
