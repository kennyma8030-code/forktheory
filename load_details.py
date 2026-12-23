"""Load researched restaurant details: website, phone, hours, price tier, dishes.

They are looked up on the restaurants' own sites outside this repo and arrive
as a CSV, one row per detail:

    subreddit,entity_key,field,value,source_url,confidence,checked_at,branch_address

    python load_details.py ready.csv           check the file, say what would change
    python load_details.py ready.csv --write   and store it

Like every pipeline script it reads DATABASE_URL, which is production. Without
--write the session is read-only. Keep the CSV out of git: the repo is public.

The whole file is checked before anything is written, and one refused row
stops the write: a bad row means whatever made the file went wrong, and that
is better fixed there than loaded around. The write is one transaction.

A load adds and updates and never deletes, so files can come in any order and
the same one twice changes nothing. Each row stands alone:

  - A row checked earlier than the stored one is left out. Checked at the same
    moment or later, it replaces the stored row whole, so a value never keeps
    another check's source, date or branch.
  - Phone and hours are one branch's. When a newer file has them for another
    branch they move with their address. If it has only one of the two, the
    other stays on the old branch, still true of the address it carries. Those
    places are listed, since a reader must not put one address over both.

A key that alias_overrides moves or excluded_entities hides is skipped and
listed. One that is merely not on the board is listed and stored: the board
is a cache, and a place can come onto it later. SPEC.md, "Researched
details", says how to read the table.
"""

import argparse
import collections
import csv
import json
import re
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from psycopg2.extras import execute_values

import db
import subreddits

COLUMNS = ("subreddit", "entity_key", "field", "value", "source_url", "confidence", "checked_at", "branch_address")
DAYS = {"mon", "tue", "wed", "thu", "fri", "sat", "sun"}
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
# Text order is time order for HH:MM. The end may be 24:00, or earlier than
# the start when the place shuts after midnight.
RANGE = re.compile(r"((?:[01][0-9]|2[0-3]):[0-5][0-9])-((?:[01][0-9]|2[0-3]):[0-5][0-9]|24:00)")
SHOWN = 20      # how many refused rows or keys to print in full

Row = collections.namedtuple("Row", COLUMNS)


# ---------------------------------------------------------------------------
# Checking. Each check raises ValueError with what is wrong, in words.
# ---------------------------------------------------------------------------

def check_link(text):
    """An http or https link to a named host. A user name before the host is
    refused because https://known.com@other.com opens other.com."""
    if re.search(r"[\s<>\"\\]", text):
        raise ValueError("a link holds a space, quote, bracket or backslash")
    parts = urlsplit(text)
    if parts.scheme not in ("http", "https"):
        raise ValueError("a link is not http or https")
    if not parts.hostname or "@" in parts.netloc:
        raise ValueError("a link has no plain host")


def check_phone(text):
    if not re.fullmatch(r"[0-9]{3}-[0-9]{3}-[0-9]{4}", text):
        raise ValueError("phone is not like 212-555-0123")


def check_price(text):
    if not re.fullmatch(r"\${1,4}", text):
        raise ValueError("price_tier is not $ to $$$$")


def _json(text):
    def once(pairs):
        if len({k for k, _ in pairs}) < len(pairs):
            raise ValueError("a JSON key is given twice")
        return dict(pairs)
    try:
        return json.loads(text, object_pairs_hook=once)
    except json.JSONDecodeError:
        raise ValueError("not JSON") from None


def check_dishes(text):
    names = _json(text)
    if not isinstance(names, list) or not names:
        raise ValueError("dishes is not a list of names")
    # Looked at after decoding: "\\u0000" is harmless text until then.
    if not all(isinstance(n, str) and n.strip() and not CONTROL.search(n) for n in names):
        raise ValueError("dishes holds something that is not a name")


def check_hours(text):
    week = _json(text)
    if not isinstance(week, dict) or set(week) != DAYS:
        raise ValueError("hours does not have exactly the days mon to sun")
    for day, ranges in week.items():
        if not isinstance(ranges, list):
            raise ValueError(f"hours: {day} is not a list")
        for r in ranges:
            m = RANGE.fullmatch(r) if isinstance(r, str) else None
            if not m:
                raise ValueError(f"hours: {day} has a range that is not HH:MM-HH:MM")
            # Shut all day or open all day? Those are [] and 00:00-24:00.
            if m[1] == m[2]:
                raise ValueError(f"hours: {day} opens and closes at the same time")


FIELDS = {"website": check_link, "phone": check_phone, "price_tier": check_price,
          "dishes": check_dishes, "hours": check_hours}


def check_row(raw, now):
    """A CSV row as a Row, or ValueError."""
    if None in raw or None in raw.values():
        raise ValueError("the row does not have the header's columns")
    for col in COLUMNS:
        if CONTROL.search(raw[col]):
            raise ValueError(f"{col} holds a control character")
        if not raw[col].strip() and col != "branch_address":
            raise ValueError(f"{col} is empty")
    if raw["subreddit"] not in subreddits.SUBREDDITS:
        raise ValueError("unknown subreddit")
    if raw["entity_key"] != raw["entity_key"].strip():
        raise ValueError("entity_key has spaces around it")
    if raw["field"] not in FIELDS:
        raise ValueError("unknown field")
    FIELDS[raw["field"]](raw["value"])
    try:
        check_link(raw["source_url"])
    except ValueError as e:
        raise ValueError(f"source_url: {e}") from None
    try:
        at = datetime.fromisoformat(raw["checked_at"])
    except ValueError:
        raise ValueError("checked_at is not a time") from None
    if at.tzinfo is None:
        raise ValueError("checked_at has no time zone")
    # A date in the future would keep every later check out.
    if at > now + timedelta(days=1):
        raise ValueError("checked_at is in the future")
    return Row(**{c: raw[c] for c in COLUMNS} | {
        "checked_at": at, "branch_address": raw["branch_address"].strip() or None})


def read(path, now=None):
    """The file as ({(subreddit, entity_key, field): Row}, [what was refused])."""
    now = now or datetime.now(timezone.utc)
    rows, refused = {}, []
    with open(path, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if sorted(reader.fieldnames or ()) != sorted(COLUMNS):
            raise SystemExit(f"{path}: the columns must be {','.join(COLUMNS)}")
        for raw in reader:
            try:
                row = check_row(raw, now)
                if row[:3] in rows:
                    raise ValueError("the file already has this detail")
                rows[row[:3]] = row
            except ValueError as e:
                # ascii(), so text from a website cannot drive the terminal.
                what = " ".join(ascii(raw[c]) for c in COLUMNS[:3])
                refused.append(f"line {reader.line_num}: {e}: {what} {ascii(raw['value'])[:80]}")
    return rows, refused


# ---------------------------------------------------------------------------
# Against the database
# ---------------------------------------------------------------------------

def has(cur, relation):
    cur.execute("select to_regclass(%s) is not null", (relation,))
    return cur.fetchone()[0]


def names(cur, keys):
    """Where people's decisions and the board leave these (subreddit, key)
    pairs: ({key: moved to}, {hidden}, {not on the board}, or None with no board).

    The tables are asked before the board, which only catches up with them at
    its next refresh. A key moved to a hidden one is hidden.
    """
    subs, ents = zip(*keys)
    asked = "unnest(%s::text[], %s::text[]) k(subreddit, entity_key)"
    cur.execute(f"""
        select k.subreddit, k.entity_key, o.resolved_key, x.entity_key is not null
        from {asked}
        left join alias_overrides o on o.subreddit = k.subreddit and o.entity_key = k.entity_key
        left join excluded_entities x on x.subreddit = k.subreddit
             and x.entity_key = coalesce(o.resolved_key, k.entity_key)""", (list(subs), list(ents)))
    moved, hidden = {}, set()
    for sub, key, to, excluded in cur.fetchall():
        if excluded:
            hidden.add((sub, key))
        elif to not in (None, key):
            moved[sub, key] = to
    if not has(cur, "entity_leaderboard"):
        return moved, hidden, None
    cur.execute(f"select k.subreddit, k.entity_key from {asked} join entity_leaderboard b using (subreddit, entity_key)",
                (list(subs), list(ents)))
    return moved, hidden, set(keys) - set(cur.fetchall()) - set(moved) - hidden


def stored(cur, subs):
    cur.execute(f"select {', '.join(COLUMNS)} from restaurant_details where subreddit = any(%s)", (list(subs),))
    return {r[:3]: Row(*r) for r in cur.fetchall()}


def plan(rows, have):
    """What a load does to each row: {"new" | "changed" | "same" | "older": [Row]}."""
    out = {"new": [], "changed": [], "same": [], "older": []}
    for key, row in rows.items():
        old = have.get(key)
        out["new" if old is None else "same" if old == row
            else "older" if row.checked_at < old.checked_at else "changed"].append(row)
    return out


def split(after):
    """Places whose phone and hours are for two different branches."""
    return sorted({k[:2] for k, r in after.items() if k[2] == "phone" and (h := after.get((*k[:2], "hours")))
                   and h.branch_address != r.branch_address})


def listing(what, lines):
    lines = list(lines)
    if lines:
        print(f"{len(lines):,} {what}")
        for line in lines[:SHOWN]:
            print(f"  {line}")
        if len(lines) > SHOWN:
            print(f"  and {len(lines) - SHOWN:,} more")


def place(key):
    return f"r/{key[0]} {ascii(key[1])}"


def load(conn, rows, write=False):
    """Compare the checked rows with the database, say so, and store them if
    asked. Returns the counts plan() gives, with "skipped" for the names."""
    with conn, conn.cursor() as cur:
        if write:
            # Two loads at once would each plan against the other's old rows.
            cur.execute("select pg_advisory_xact_lock(hashtext('restaurant_details'))")
        there = has(cur, "restaurant_details")
        if write and not there:
            raise SystemExit("this database has no restaurant_details: apply schema.sql first (the poller does at boot)")
        moved, hidden, absent = names(cur, sorted({k[:2] for k in rows})) if rows else ({}, set(), set())
        keep = {k: r for k, r in rows.items() if k[:2] not in moved and k[:2] not in hidden}
        have = stored(cur, {k[0] for k in keep}) if there else {}
        todo = plan(keep, have)
        if write and (todo["new"] or todo["changed"]):
            execute_values(cur, f"""
                insert into restaurant_details ({', '.join(COLUMNS)}) values %s
                on conflict (subreddit, entity_key, field) do update set
                  {', '.join(f'{c} = excluded.{c}' for c in COLUMNS[3:])}""",
                           todo["new"] + todo["changed"], page_size=2000)

    listing("restaurants skipped, merged into another name:",
            (f"{place(k)} is now {ascii(to)}" for k, to in sorted(moved.items())))
    listing("restaurants skipped, kept off the board:", map(place, sorted(hidden)))
    if absent is None:
        print("this database has no board, so names were not looked for on it")
    else:
        listing("restaurants not on the board, not shown until they are:", map(place, sorted(absent)))
    changed = [(have[r[:3]], r) for r in todo["changed"]]
    listing("phone or hours rows move to another branch:",
            (f"{place(r)} {r.field}: {ascii(old.branch_address)} to {ascii(r.branch_address)}" for old, r in changed
             if r.field in ("phone", "hours") and old.branch_address != r.branch_address))
    after = have | {r[:3]: r for r in todo["new"] + todo["changed"]}
    listing("restaurants have a phone for one branch and hours for another:",
            map(place, (k for k in split(after) if k in {r[:2] for r in keep})))

    counts = {k: len(v) for k, v in todo.items()} | {"skipped": len(rows) - len(keep)}
    print(f"{'written' if write else 'would write'}: {counts['new']:,} new, {counts['changed']:,} changed "
          f"({sum(old.value != r.value for old, r in changed):,} with a new value)")
    print(f"left alone: {counts['same']:,} the same, {counts['older']:,} checked earlier than the stored row, "
          f"{counts['skipped']:,} skipped for their name")
    return counts


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("csv", help="the file of details")
    ap.add_argument("--write", action="store_true", help="store them; without it nothing in the database changes")
    args = ap.parse_args(argv)

    began = time.monotonic()
    rows, refused = read(args.csv)
    print(f"{len(rows):,} good rows for {len({k[:2] for k in rows}):,} restaurants, {len(refused):,} refused")
    listing("rows refused:", refused)
    if refused and args.write:
        raise SystemExit("nothing written: fix the refused rows first")

    conn = db.connect()
    try:
        conn.set_session(readonly=not args.write)
        to = conn.info
        print(f"{'writing to' if args.write else 'dry run, reading'} {to.dbname} on {to.host}:{to.port}", flush=True)
        load(conn, rows, args.write)
    finally:
        conn.close()
    print(f"{time.monotonic() - began:.1f}s" + ("" if args.write else "; nothing written, --write stores it"))
    if refused:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
