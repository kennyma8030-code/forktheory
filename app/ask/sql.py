"""Ask mode's `sql` tool: one read-only SELECT over the curated views.

The model writes the SQL, and the model reads Reddit comments, any of which
may try to talk it into something. So the query is treated as hostile, and
what it can do is bounded in layers, the strongest first:

  1. Who runs it. A login role of its own (nyceats_ask, ASK_DATABASE_URL)
     with SELECT on schema `ask` and nothing else, member of no role, so
     no `set role` can lead anywhere (ask_role_schema.sql). Every new
     connection is checked to be that kind of role before the query is
     sent: a URL that names a superuser, or a role that can read any table
     in `public`, is refused. The app's own connections (a superuser) are
     never used, because a superuser session can switch back to itself from
     inside a single SELECT with set_config('role', ...).
  2. What the database lets the statement be. It is run read-only, inside
     `declare ... cursor for select ... from ( <the query> ) as q`, so
     Postgres itself rejects anything but a query: a write, a data-modifying
     WITH, SELECT INTO, EXPLAIN, SET, COPY, DO and CALL are all errors
     there, and FOR UPDATE fails as a write. Breaking out of the
     parentheses needs an unbalanced `)` or a second statement, which
     layer 3 refuses.
  3. What the text may contain, checked by a small lexer that reads strings,
     quoted names and comments the way Postgres does: one statement only
     (no `;` but a trailing one), balanced parentheses, no dollar quotes or
     E'' strings (whose escapes a lexer could misread), no reference into
     the system schemas, and no call to a function that acts outside the
     query (advisory locks, settings, sessions, files, sequences) or runs
     SQL from text. Narrow on purpose: an alias called `set` or a call to
     pg_typeof is harmless, and layers 1 and 2 are what hold if this one is
     ever wrong.
  4. Bounds. statement_timeout from ctx.deadline on every statement (and
     the role's transaction_timeout behind it), a row LIMIT added outside
     the query whatever its own says, every variable-width cell cut to size
     by the database before it is sent, rows fetched in batches until their
     serialized size passes what the reply can hold, a cap on the reply's
     size, and the role's temp_file_limit and connection limit.

The city is the views' business: each filters on current_setting('ask.sub'),
which is set here, per transaction, from ctx.sub. Nothing the model writes
can reach set_config (layer 3), so it cannot change city by accident; on
purpose it would have to get past that check, and every city's data is
public on the site anyway.

Saved result sets (ctx.sets) are sent as arrays, one per column, and
unnested in a WITH placed in front of the query, so they are never written
to the database and a set's name or columns never reach the SQL unquoted.
psycopg2 always interpolates parameters into the text (it has no server-side
binding), so the data goes in once, with the DECLARE; the probe that reads
the result's shape first binds empty arrays of the same types.
"""

import json
import math
import os
import re
import time
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation

import psycopg2

from app.ask import schema_doc
from app.ask.tools import ToolUnavailable

DATABASE_URL_ENV = "ASK_DATABASE_URL"
ROLE_HINT = "nyceats_ask"

# Time for one call, under ctx.deadline. Well inside the app's 10 s, so a slow
# query costs the model one round, not the request.
TIMEOUT_MS = int(os.environ.get("ASK_SQL_TIMEOUT_MS", "6000"))
# Kept back from the deadline for the round trips after the query.
MARGIN_S = 0.15
# libpq will not wait less than 2 s for a connection (a connect_timeout
# under 2 is raised to 2), so a call that starts with less time than that
# plus a moment for the query cannot keep its deadline and is not started.
CONNECT_FLOOR_S = 2
MIN_START_S = 2.5

MAX_SQL_CHARS = 20_000
DEFAULT_ROWS, MAX_ROWS = 50, 500
DEFAULT_CHARS, MIN_CHARS, MAX_CHARS = 6_000, 500, 30_000
DEFAULT_CELL, MIN_CELL, MAX_CELL = 300, 20, 4_000
ARRAY_CAP = 50                 # elements kept per array cell
MAX_COLUMNS = 60
DECIMALS = 6                   # places a fractional number is rounded to
NUMERIC_CHARS = 64             # a numeric's text longer than this is shown cut
SAVE_ROWS = 5_000              # the most rows a set holds (ctx contract)
SAVE_CELL = 2_000              # a saved text cell longer than this refuses the save
SAVE_BUDGET = 4_000_000        # serialized characters fetched for a save before giving up
FETCH_BUDGET = 1_000_000       # characters one FETCH may bring back, at most

SUB_RE = re.compile(r"^[A-Za-z0-9_]{2,40}$")
NAME_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")

BUSY = ("The database is busy with other Ask queries right now. Try this query again in a "
        "moment, or use another tool.")
OUT_OF_TIME = ("The query ran out of time and was stopped. Narrow it: start from entity_key, "
               "comment_id, thread_id or a saved set (indexed), bound posted_at, aggregate less, "
               "or use the search tool to find comments by meaning or words.")


TOOL = {
    "name": "sql",
    "description": (
        "Run one read-only PostgreSQL SELECT over this city's data, described below. Use it when "
        "the other tools do not fit: unusual groupings, comparisons, trends over time, "
        "arithmetic, and above all shaping the result sets other tools saved (\"group s1 by "
        "entity_key, count distinct person, join places\"). One statement: SELECT, WITH or "
        "VALUES, no writes, no system catalogs, a few seconds at most. The reply has columns "
        "with types, rows as arrays, row_count, more_rows, how many long cells were trimmed "
        "(to max_cell characters, marked with an ellipsis; read full comments with the read "
        "tool), notes on anything cut and how to get it, and ms. Fractional numbers are "
        "rounded to 6 decimal places; integers are exact. Pass save with a short description "
        "to also keep the rows (up to 5,000) as a new set you can query again.\n\n"
        + schema_doc.SCHEMA_TEXT),
    "input_schema": {
        "type": "object",
        "properties": {
            "sql": {"type": "string",
                    "description": "One SELECT (or WITH ... SELECT, or VALUES). A trailing ; is fine."},
            "max_rows": {"type": "integer", "minimum": 1, "maximum": MAX_ROWS,
                         "description": f"Rows to return, default {DEFAULT_ROWS}. A LIMIT is applied "
                                        "on top of the query's own."},
            "max_chars": {"type": "integer", "minimum": MIN_CHARS, "maximum": MAX_CHARS,
                          "description": f"Size of the reply in characters, default {DEFAULT_CHARS}."},
            "max_cell": {"type": "integer", "minimum": MIN_CELL, "maximum": MAX_CELL,
                         "description": f"Characters kept per text cell, default {DEFAULT_CELL}."},
            "save": {"type": "string",
                     "description": "If given, one short sentence saying what the rows are: the full "
                                    "result (up to 5,000 rows) is also saved as a new set. Every "
                                    "column needs a distinct lower-case name (use AS)."},
        },
        "required": ["sql"],
    },
}


def available():
    """Whether the tool can run here: it needs its own restricted connection.
    The loop may use this to leave the tool out rather than offer one that
    can only say it is unavailable."""
    return bool(os.environ.get(DATABASE_URL_ENV))


# ---------------------------------------------------------------------------
# Layer 3: reading the text the way Postgres will.
# ---------------------------------------------------------------------------

# Functions that act outside the query (locks, settings, sessions, files,
# sequences, logical replication), or that run SQL given as text and so
# would skip every check on it. Refused only where called: the same word as
# an alias or a column is harmless.
DENIED_CALL = re.compile(r"""^(
      set_config
    | pg_sleep\w* | pg_(try_)?advisory\w*
    | pg_(terminate|cancel)_backend | pg_notify | pg_reload_conf | pg_rotate_logfile
    | pg_read_\w+ | pg_ls_\w+ | pg_stat_file | pg_file_\w+
    | pg_switch_wal | pg_promote | pg_export_snapshot | pg_import_system_collations
    | pg_(create|drop|copy)_\w+ | pg_logical_\w+ | pg_replication_\w+
    | pg_current_xact_id\w* | txid_current\w*
    | lo_\w+ | dblink\w*
    | nextval | setval | currval | lastval
    | (query|cursor|table|schema|database)_to_xml\w* | ts_stat | ts_rewrite
    | brin_\w+ | gin_clean_pending_list
)$""", re.X)
# Schemas outside the curated views, refused where used as a qualifier.
DENIED_SCHEMAS = ("pg_catalog", "information_schema", "public", "pg_toast")

FIRST_WORDS = frozenset(("select", "with", "values", "table"))

WHITESPACE = " \t\n\r\f\v"
NUMBER_RE = re.compile(r"([0-9]+\.?[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?")
DIGITS = "0123456789"
OPERATOR_CHARS = set("+-*/<>=~!@#%^&|`?")
PUNCTUATION = set("(),;[]:.")


def _ident_start(ch):
    return ch.isalpha() or ch == "_" or ord(ch) >= 0x80


def _ident_char(ch):
    return ch.isalnum() or ch == "_" or ord(ch) >= 0x80


def tokens(sql):
    """The query's tokens as (kind, text, offset), comments and whitespace
    dropped. kind is ident (lower-cased, as Postgres folds it), qident (a
    "quoted" name, as written), string, number, op or punct.

    Strict where Postgres is lenient: anything this lexer might read
    differently from the server is refused rather than guessed at, because
    a `;` the lexer thinks is inside a string but the server does not is
    exactly how a second statement would get through. So no dollar quotes,
    no E'' or U&'' strings (backslash and Unicode escapes), no $1
    parameters, no digits run into a name. Ordinary '' strings are read
    with standard_conforming_strings on, which the tool sets for the
    transaction, so a backslash in them is just a backslash.
    """
    out = []
    i, n = 0, len(sql)
    while i < n:
        ch = sql[i]
        if ch in WHITESPACE:
            i += 1
        elif sql.startswith("--", i):
            # Postgres ends a line comment at \r as well as \n.
            j = i + 2
            while j < n and sql[j] not in "\r\n":
                j += 1
            i = j
        elif sql.startswith("/*", i):
            depth, j = 1, i + 2                  # Postgres nests block comments
            while j < n and depth:
                if sql.startswith("/*", j):
                    depth, j = depth + 1, j + 2
                elif sql.startswith("*/", j):
                    depth, j = depth - 1, j + 2
                else:
                    j += 1
            if depth:
                raise ValueError("The SQL has an unterminated /* comment.")
            i = j
        elif ch == "'":
            j = i + 1
            while True:
                k = sql.find("'", j)
                if k < 0:
                    raise ValueError("The SQL has an unterminated string ('...').")
                if sql.startswith("''", k):
                    j = k + 2
                    continue
                break
            out.append(("string", sql[i:k + 1], i))
            i = k + 1
        elif ch == '"':
            j = i + 1
            while True:
                k = sql.find('"', j)
                if k < 0:
                    raise ValueError('The SQL has an unterminated quoted name ("...").')
                if sql.startswith('""', k):
                    j = k + 2
                    continue
                break
            out.append(("qident", sql[i + 1:k].replace('""', '"'), i))
            i = k + 1
        elif ch == "$":
            raise ValueError("$ is not allowed: no dollar-quoted strings or $1 parameters; "
                             "use ordinary '...' strings.")
        elif ch in DIGITS or (ch == "." and i + 1 < n and sql[i + 1] in DIGITS):
            j = NUMBER_RE.match(sql, i).end()
            if j < n and (_ident_char(sql[j]) or sql[j] in "'\""):
                raise ValueError(f"Malformed number near {sql[i:j + 8]!r}: put a space after a "
                                 "number, and write it in plain decimal.")
            out.append(("number", sql[i:j], i))
            i = j
        elif _ident_start(ch):
            j = i + 1
            while j < n and _ident_char(sql[j]):
                j += 1
            word = sql[i:j].lower()
            nxt = sql[j] if j < n else ""
            if word == "e" and nxt == "'":
                raise ValueError("E'...' strings are not allowed; use an ordinary '...' string "
                                 "(a backslash in it is literal).")
            if word == "u" and nxt == "&":
                raise ValueError("U&'...' and U&\"...\" are not allowed.")
            out.append(("ident", word, i))
            i = j
        elif ch in OPERATOR_CHARS:
            # An operator never contains -- or /*: Postgres ends it there and
            # starts a comment, and so does this.
            j = i + 1      # a comment start at i was taken by the branches above
            while j < n and sql[j] in OPERATOR_CHARS and not sql.startswith(("--", "/*"), j):
                j += 1
            out.append(("op", sql[i:j], i))
            i = j
        elif ch == ":" and sql.startswith("::", i):
            out.append(("op", "::", i))
            i += 2
        elif ch in PUNCTUATION:
            out.append(("punct", ch, i))
            i += 1
        else:
            raise ValueError(f"Unexpected character {ch!r} in the SQL.")
    return out


def check(sql):
    """The query as it will be sent (any trailing ; removed) and its tokens,
    or ValueError naming what is not allowed."""
    if not isinstance(sql, str) or not sql.strip():
        raise ValueError("sql must be a non-empty string holding one SELECT.")
    if len(sql) > MAX_SQL_CHARS:
        raise ValueError(f"The SQL is over {MAX_SQL_CHARS:,} characters; write a shorter query.")
    if "\x00" in sql:
        raise ValueError("The SQL contains a NUL character.")
    toks = tokens(sql)
    if not toks:
        raise ValueError("The SQL is only comments; write one SELECT.")

    # One statement. A single trailing ; is dropped (and anything after it,
    # which can only be comments), so the query can sit inside the wrapper.
    semis = [t for t in toks if t[:2] == ("punct", ";")]
    if semis:
        if len(semis) > 1 or toks[-1][:2] != ("punct", ";"):
            raise ValueError("Only one statement is allowed: remove the ; between statements.")
        sql = sql[:toks[-1][2]]
        toks = toks[:-1]
        if not toks:
            raise ValueError("The SQL is empty.")

    first = toks[0]
    if not (first[0] == "ident" and first[1] in FIRST_WORDS or first[:2] == ("punct", "(")):
        raise ValueError("Only a single SELECT (or WITH ... SELECT, or VALUES) is allowed; "
                         "this tool only reads.")

    depth = {"(": 0, "[": 0}
    closer = {")": "(", "]": "["}
    for kind, text, _ in toks:
        if kind != "punct":
            continue
        if text in depth:
            depth[text] += 1
        elif text in closer:
            depth[closer[text]] -= 1
            if depth[closer[text]] < 0:
                raise ValueError(f"Unbalanced {text}: there is a {text} with no opening match.")
    if any(depth.values()):
        raise ValueError("Unbalanced parentheses or brackets: an opening ( or [ is never closed.")

    for idx, (kind, text, _) in enumerate(toks):
        if kind not in ("ident", "qident"):
            continue
        word = text.lower()
        nxt = toks[idx + 1][:2] if idx + 1 < len(toks) else None
        prev = toks[idx - 1][:2] if idx else None
        if nxt == ("punct", "(") and DENIED_CALL.match(word):
            raise ValueError(f"{text}() is not allowed: it acts outside the query (locks, "
                             "settings, sessions, files or sequences) or runs SQL from text.")
        if nxt == ("punct", ".") and (word in DENIED_SCHEMAS or word.startswith("pg_temp")):
            raise ValueError(f"{text}.… is outside the views this tool reads: use the views "
                             "in the tool description and saved sets, unqualified.")
        if word.startswith("pg_") and nxt != ("punct", "(") and prev != ("punct", "."):
            raise ValueError(f"{text} names a system catalog, which this tool does not read "
                             "(an alias must not start with pg_ either).")
    return sql, toks


# ---------------------------------------------------------------------------
# Saved sets, bound as arrays.
# ---------------------------------------------------------------------------

TYPE_ALIASES = {
    "text": "text", "varchar": "text", "character varying": "text",
    "int4": "int4", "integer": "int4", "int": "int4",
    "int8": "int8", "bigint": "int8",
    "float8": "float8", "double precision": "float8", "float": "float8",
    "bool": "bool", "boolean": "bool",
    "timestamptz": "timestamptz", "timestamp with time zone": "timestamptz",
    "text[]": "text[]", "_text": "text[]",
}


def quote_ident(name):
    return '"' + name.replace('"', '""') + '"'


def _coerce(value, kind, set_name, column):
    """A set's value in the Python type psycopg2 sends as `kind`. The rows
    come from other tools, not the model, but a wrong one should name the
    set rather than surface as a database error."""
    if value is None:
        return None
    try:
        if kind == "text":
            return value if isinstance(value, str) else str(value)
        if kind in ("int4", "int8"):
            if isinstance(value, float) and not value.is_integer():
                raise ValueError
            return int(value)
        if kind == "float8":
            return float(value)
        if kind == "bool":
            return bool(value)
        if kind == "timestamptz":
            if isinstance(value, datetime):
                return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
            if isinstance(value, date):
                return datetime(value.year, value.month, value.day, tzinfo=timezone.utc)
            return str(value)
        if kind == "text[]":
            if isinstance(value, (list, tuple)):
                # As JSON: unnest would flatten an array of arrays into one.
                return json.dumps([None if v is None else str(v) for v in value])
            raise ValueError
    except (TypeError, ValueError):
        pass
    raise ValueError(f"Saved set {set_name} cannot be read here: column {column} holds a value "
                     f"that is not {kind}.")


def referenced_sets(sets, toks):
    """The saved sets the query names, in the order they were saved. Only
    those are bound: a set the query does not use would only cost bytes."""
    names = {t[1].lower() for t in toks if t[0] in ("ident", "qident")}
    return [rs for key, rs in (sets or {}).items() if str(getattr(rs, "name", key)).lower() in names]


def set_ctes(sets, empty=False):
    """(text, params) for a WITH clause binding each set as a relation, or
    ("", []) for none. The text has %s placeholders for psycopg2; names are
    validated and quoted, types come from a fixed list, values are params.
    With `empty`, every array is empty: the same relations and types with no
    rows, for the probe that only reads the result's shape."""
    parts, params = [], []
    for rs in sets:
        name = str(rs.name)
        if not NAME_RE.match(name) or name in schema_doc.VIEW_NAMES:
            raise ValueError(f"Saved set {name!r} has a name this tool cannot bind.")
        columns = list(rs.columns)
        if not columns:
            raise ValueError(f"Saved set {name} has no columns.")
        kinds = []
        for col, typ in columns:
            if not isinstance(col, str) or not NAME_RE.match(col):
                raise ValueError(f"Saved set {name} has a column name this tool cannot use: {col!r}.")
            kind = TYPE_ALIASES.get(str(typ).strip().lower())
            if kind is None:
                raise ValueError(f"Saved set {name} column {col} has type {typ}, which this tool "
                                 "cannot bind.")
            kinds.append(kind)
        arrays = [[] for _ in columns]
        for row in list(rs.rows)[:SAVE_ROWS]:
            if len(row) != len(columns):
                raise ValueError(f"Saved set {name} has a row of the wrong width.")
            for k, value in enumerate(row):
                arrays[k].append(_coerce(value, kinds[k], name, columns[k][0]))
        args, outs = [], []
        for k in range(len(columns)):
            args.append(f"%s::{kinds[k] if kinds[k] == 'text[]' else kinds[k] + '[]'}")
            params.append([] if empty else arrays[k])
            if kinds[k] == "text[]":
                outs.append(f"case when u.c{k} is null then null else array(select x.e from "
                            f"jsonb_array_elements_text(u.c{k}::jsonb) with ordinality as x(e, n) "
                            f"order by x.n) end")
            else:
                outs.append(f"u.c{k}")
        aliases = ", ".join(f"c{k}" for k in range(len(columns)))
        parts.append(f"{quote_ident(name)}({', '.join(quote_ident(c) for c, _ in columns)}) as "
                     f"(select {', '.join(outs)} from unnest({', '.join(args)}) as u({aliases}))")
    if not parts:
        return "", []
    return "with " + ",\n     ".join(parts) + "\n", params


# ---------------------------------------------------------------------------
# What the database sends back: every variable-width value cut to size
# before it leaves the server.
# ---------------------------------------------------------------------------

PASS_TYPES = {16: "bool", 20: "int8", 21: "int2", 23: "int4", 26: "oid", 700: "float4",
              701: "float8", 1082: "date", 1114: "timestamp", 1184: "timestamptz"}
TEXT_TYPES = {25: "text", 1043: "varchar", 1042: "bpchar", 19: "name", 18: "char", 705: "text"}
JSON_TYPES = {114: "json", 3802: "jsonb"}
NUMERIC = 1700
TEXT_ARRAYS = {1009: "text[]", 1015: "varchar[]"}
FIXED_ARRAYS = {1000: "bool[]", 1005: "int2[]", 1007: "int4[]", 1016: "int8[]", 1021: "float4[]",
                1022: "float8[]", 1182: "date[]", 1115: "timestamp[]", 1185: "timestamptz[]"}

# How each reported type is saved, if it can be.
SAVE_TYPES = {"bool": "bool", "int2": "int4", "int4": "int4", "oid": "int8", "int8": "int8",
              "float4": "float8", "float8": "float8", "numeric": "float8",
              "timestamptz": "timestamptz", "timestamp": "timestamptz", "date": "text",
              "text": "text", "varchar": "text", "bpchar": "text", "name": "text",
              "char": "text", "json": "text", "jsonb": "text",
              "text[]": "text[]", "varchar[]": "text[]"}


def column_plan(description, cell_cap):
    """For each result column: (reported type, server-side expression over
    q.cN, per-row size bound, a flag expression or None). cell_cap is the
    longest text the server sends per value, one more than is kept so a cut
    can be seen.

    An array is rebuilt element by element to cut it to size, which would
    flatten one of two or more dimensions into a list nobody asked for; the
    flag column says so, and run() refuses the result rather than return a
    reshaped value."""
    plan = []
    for k, col in enumerate(description):
        ref = f"q.c{k}"
        oid = col.type_code
        if oid in PASS_TYPES:
            plan.append((PASS_TYPES[oid], ref, 32, None))
        elif oid in TEXT_TYPES or oid in JSON_TYPES:
            plan.append((TEXT_TYPES.get(oid) or JSON_TYPES[oid], f"left({ref}::text, {cell_cap})",
                         cell_cap, None))
        elif oid == NUMERIC:
            plan.append(("numeric", f"left({ref}::text, {NUMERIC_CHARS + 1})", NUMERIC_CHARS + 1, None))
        elif oid in TEXT_ARRAYS or oid in FIXED_ARRAYS:
            element = f"left(e, {cell_cap})" if oid in TEXT_ARRAYS else "e"
            size = (ARRAY_CAP + 1) * ((cell_cap + 3) if oid in TEXT_ARRAYS else 32)
            plan.append((TEXT_ARRAYS.get(oid) or FIXED_ARRAYS[oid],
                         f"case when {ref} is null or array_ndims({ref}) > 1 then null else "
                         f"array(select {element} from unnest({ref}) with ordinality as u(e, n) "
                         f"where n <= {ARRAY_CAP + 1} order by n) end",
                         size, f"coalesce(array_ndims({ref}) > 1, false)"))
        else:
            # Anything else (interval, uuid, records, other arrays) as text,
            # which keeps an array's structure in its literal form.
            plan.append(("text", f"left({ref}::text, {cell_cap})", cell_cap, None))
    return plan


def _float(v):
    """A float as JSON should carry it: integers untouched, a fractional
    value rounded to DECIMALS places (never to significant digits, which
    would change a large sum or an epoch)."""
    if not math.isfinite(v):
        return str(v)
    if v.is_integer():
        return v
    return round(v, DECIMALS)


def _numeric(text):
    """(value, trimmed) for a numeric sent as text: an integer stays an exact
    integer however large, a fraction is rounded to DECIMALS places, and a
    value too long to send whole is shown cut rather than misread."""
    if len(text) > NUMERIC_CHARS:
        return text[:NUMERIC_CHARS] + "…", True
    try:
        d = Decimal(text)
    except InvalidOperation:
        return text, False
    if not d.is_finite():
        return str(d), False
    if d == d.to_integral_value():
        return int(d), False
    d = round(d, DECIMALS)
    return (float(d) if abs(d) < 10 ** 15 else str(d)), False


def _plain(value, kind, max_cell):
    """(value as JSON wants it, whether it was trimmed)."""
    if value is None:
        return None, False
    if isinstance(value, bool) or isinstance(value, int):
        return value, False
    if isinstance(value, float):
        return _float(value), False
    if isinstance(value, Decimal):
        return _numeric(str(value))
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc).replace(tzinfo=None)
            return value.isoformat(timespec="seconds") + "Z", False
        return value.isoformat(timespec="seconds"), False
    if isinstance(value, date):
        return value.isoformat(), False
    if isinstance(value, list):
        cut = len(value) > ARRAY_CAP
        items = []
        for v in value[:ARRAY_CAP]:
            item, trimmed = _plain(v, kind[:-2] if kind.endswith("[]") else kind, max_cell)
            items.append(item)
            cut = cut or trimmed
        if len(value) > ARRAY_CAP:
            items.append("…")
        return items, cut
    if kind == "numeric":
        return _numeric(str(value))
    text = str(value)
    if len(text) > max_cell:
        return text[:max_cell] + "…", True
    if kind in ("json", "jsonb"):
        try:
            return json.loads(text), False
        except ValueError:
            pass
    return text, False


def _size(value):
    # ensure_ascii as json.dumps does by default, which is how the loop is
    # likely to send it: a non-ASCII character costs six.
    return len(json.dumps(value, default=str))


def display_row(row, kinds, max_cell):
    """(the row as the reply shows it, how many of its cells were trimmed)."""
    out, cut = [], 0
    for value, kind in zip(row, kinds):
        v, t = _plain(value, kind, max_cell)
        out.append(v)
        cut += t
    return out, cut


def shape(names, kinds, rows, max_rows, max_chars, max_cell, saving=False):
    """The reply: columns with types, rows as arrays, and what was cut.

    `rows` are as fetched, which is either every row the query had, or
    max_rows + 1 or more (so at least one is known to be beyond), or enough
    that their serialized size passed max_chars. The first max_rows are
    shown, as many as fit in max_chars; long cells were already cut by the
    server to just over max_cell and are trimmed to it here, counted. Each
    note says what would actually get more: a larger limit only while one
    is below its ceiling.
    """
    reply = {"columns": [[n, k] for n, k in zip(names, kinds)], "rows": [], "row_count": 0,
             "more_rows": False, "cells_trimmed": 0, "notes": []}
    shown = rows[:max_rows]
    budget = max_chars - _size(reply) - 400          # room for the notes and counts
    used, trimmed = 0, 0
    for row in shown:
        out, cut = display_row(row, kinds, max_cell)
        size = _size(out) + 2
        if used + size > budget:
            break
        reply["rows"].append(out)
        used += size
        trimmed += cut
    n = len(reply["rows"])
    reply["row_count"] = n
    reply["cells_trimmed"] = trimmed
    if n < len(shown):
        if n == 0:
            reply["notes"].append(
                f"One row is larger than max_chars={max_chars}: select fewer columns or lower "
                "max_cell" + (", or raise max_chars (up to 30,000)." if max_chars < MAX_CHARS else "."))
        else:
            reply["notes"].append(
                f"Only {n} rows fit in max_chars={max_chars}: "
                + ("raise max_chars (up to 30,000), " if max_chars < MAX_CHARS else "")
                + "select fewer or narrower columns, lower max_cell, or page with LIMIT/OFFSET.")
    elif len(rows) > max_rows:
        reply["notes"].append(
            f"More rows exist beyond these {n}: "
            + (f"raise max_rows (up to {MAX_ROWS}), " if max_rows < MAX_ROWS else "")
            + ("page with LIMIT/OFFSET, or aggregate." if saving else
               "page with LIMIT/OFFSET, aggregate, or pass save to keep the whole result as a set."))
    if trimmed:
        reply["notes"].append(f"{trimmed} long cells were trimmed to max_cell={max_cell} "
                              "characters (ending in …): raise max_cell, or read a full comment "
                              "with the read tool.")
    reply["more_rows"] = n < len(rows)
    return reply


# ---------------------------------------------------------------------------
# Errors: the database's sentence, fit for the model to act on.
# ---------------------------------------------------------------------------

TIMEOUT_CODES = ("57014", "25P04", "25P03")
TOO_BIG_CODES = ("53100", "53200", "53400", "54000", "54001")
BUSY_CODES = ("53300",)


def _redact(message):
    """A data error's message with its quoted values taken out. "invalid
    input syntax for type integer: \"Katz's\"" quotes a value from some row,
    and that row may be one a view is there to hide."""
    return re.sub(r"'[^']*'", "'…'", re.sub(r'"[^"]*"', '"…"', message))


def error_message(pgcode, primary, hint, position, sql, offset, set_names):
    """The ValueError text for a database error on the model's query, or
    None when it is not the model's to fix (the views are missing).

    Only the primary message and hint are used: the detail and context can
    carry view internals. Outside the syntax and naming errors (class 42),
    whose quotes are the model's own names, quoted values are removed and
    the hint dropped. `position` is Postgres's 1-based character offset in
    the whole statement sent; `offset` is where the model's SQL starts in
    it, so the snippet shows the model its own text.
    """
    if pgcode in TIMEOUT_CODES:
        return OUT_OF_TIME
    if pgcode in BUSY_CODES:
        return BUSY
    if pgcode == "55P03":
        return "The views are being rebuilt by a data refresh. Try again in a minute."
    if pgcode == "42501":
        return ("Only the views listed in the tool description and saved sets can be read, "
                "with ordinary functions.")
    if pgcode == "25006":
        return "This tool only reads: no writes, and no FOR UPDATE or FOR SHARE."
    if pgcode == "0A000" and "data-modifying" in (primary or ""):
        return "This tool only reads: a WITH clause cannot INSERT, UPDATE, DELETE or MERGE."
    if pgcode in TOO_BIG_CODES:
        return ("The query needed too much memory or temporary space. Narrow it, aggregate "
                "earlier, or select fewer columns.")
    message = re.sub(r"\bpublic\.", "", (primary or "SQL error").strip())[:300]
    naming = bool(pgcode) and pgcode.startswith("42")
    if not naming:
        message, hint = _redact(message), None
    if pgcode == "42P01":
        missing = re.search(r'relation "(?:ask\.)?([^"]+)" does not exist', message)
        if missing and missing.group(1) in schema_doc.VIEW_NAMES:
            return None
        message += (". Views: " + ", ".join(schema_doc.VIEW_NAMES)
                    + (". Saved sets: " + ", ".join(set_names) if set_names else ". No saved sets yet")
                    + ".")
    text = f"SQL error: {message}"
    if hint:
        text += f" Hint: {hint.strip()[:200]}"
    if position:
        try:
            p = int(position) - 1 - offset
        except ValueError:
            p = -1
        if 0 <= p <= len(sql):
            text += f" Near: {sql[max(0, p - 40):p].lstrip()}>>>{sql[p:p + 40].rstrip()}"
    return text


def _first_line(exc):
    return (str(exc).strip().splitlines() or [type(exc).__name__])[0][:200]


def _infrastructure_error(exc):
    """The exception to raise for a database error that is not about the
    model's SQL (connecting, the per-call settings, a dropped connection):
    a ValueError the model can act on when it is time, load or a refresh; a
    ToolUnavailable when the deployment is wrong (views missing, grants or
    credentials refused), which the loop reads as "not for this request";
    else a RuntimeError, a passing fault the model may retry once. Never
    the raw driver text to the model."""
    code = getattr(exc, "pgcode", None)
    text = str(exc).lower()
    if code in TIMEOUT_CODES or (code is None and "timeout" in text):
        return ValueError(OUT_OF_TIME)
    if code in BUSY_CODES or "too many connections" in text or "too many clients" in text:
        return ValueError(BUSY)
    if code == "55P03":
        return ValueError("The views are being rebuilt by a data refresh. Try again in a minute.")
    if code == "42P01":
        return ToolUnavailable("the ask views are missing: apply ask_views_schema.sql")
    if code in CONFIG_CODES or _config_fault(text):
        return ToolUnavailable(f"ask sql is misconfigured: {_first_line(exc)}")
    return RuntimeError(f"ask sql database error: {_first_line(exc)}")


# SQLSTATEs that mean the deployment, not the moment: privileges, a role or
# database that does not exist, refused credentials.
CONFIG_CODES = ("42501", "28000", "28P01", "3D000", "42704")


def _config_fault(text):
    """Whether a connection failure's text says the setup is wrong (it has
    no SQLSTATE before the session exists)."""
    return any(s in text for s in ("password authentication failed", "no password supplied",
                                   "does not exist", "permission denied", "pg_hba.conf"))


def _raise_sql_error(exc, sql, offset, set_names):
    """Raise the model-facing error for a failure of a statement carrying
    the model's SQL."""
    code = getattr(exc, "pgcode", None)
    if code is None:
        # No SQLSTATE: the connection itself failed (a FATAL such as the
        # role's transaction_timeout, or the server going away).
        raise _infrastructure_error(exc) from exc
    diag = getattr(exc, "diag", None)
    text = error_message(code, getattr(diag, "message_primary", None) or _first_line(exc),
                         getattr(diag, "message_hint", None),
                         getattr(diag, "statement_position", None),
                         sql, offset, set_names)
    if text is None:
        raise ToolUnavailable("the ask views are missing: apply ask_views_schema.sql "
                              "(scoring.sql or resolve.sql was re-applied after it)") from exc
    raise ValueError(text) from exc


# ---------------------------------------------------------------------------
# The connection: its own, as the restricted role, one per call.
# ---------------------------------------------------------------------------

# Run on every new connection before anything the model wrote: the role the
# URL names must be unable to do anything but read `ask`. It must not be a
# superuser or able to make roles or databases, must not be a member of any
# role, and must be unable to read any column of the app's own relations in
# `public`. Relations an extension installed are left out of that last test:
# pg_stat_statements' views, or postgis's spatial_ref_sys, are granted to
# PUBLIC by their extension, and counting them would refuse a correctly
# restricted role for good. (On production on 2026-12-03 nothing outside the
# catalogs was granted to PUBLIC; the extensions were btree_gin, fuzzystrmatch,
# pg_trgm and vector, none with a relation in `public`.)
IDENTITY_SQL = """
    select r.rolsuper or r.rolbypassrls or r.rolcreaterole or r.rolcreatedb
           or session_user <> current_user
           or exists (select 1 from pg_auth_members a where a.member = r.oid)
           or exists (select 1 from pg_class c
                      where c.relnamespace = 'public'::regnamespace
                        and c.relkind in ('r', 'v', 'm', 'p', 'f')
                        and not exists (select 1 from pg_depend d
                                        where d.classid = 'pg_class'::regclass
                                          and d.objid = c.oid and d.deptype = 'e')
                        and has_any_column_privilege(c.oid, 'select'))
    from pg_roles r where r.rolname = current_user
"""


def _remaining_ms(stop):
    ms = int((stop - time.monotonic() - MARGIN_S) * 1000)
    if ms < 100:
        raise ValueError("No time is left for a query in this round; answer with what you have "
                         "or try a smaller query next round.")
    return ms


def _connect(url, stop):
    """A fresh connection, closed after the call. Not pooled: a session the
    model's query ran in is never handed to the next one, so nothing it
    managed to change in its session (a setting, an advisory lock) can
    outlive the call.

    The wait for it is bounded by the deadline: run() does not start a call
    with less than MIN_START_S left, and the timeout is what is left less a
    moment for the query, never under libpq's own 2 s floor. libpq applies
    it per address tried; the database's host has one.

    When the role's connection limit is reached (two web processes, four
    tools each, one connection per call: the ninth waits for none), the
    server refuses at once and the model is told to try again.
    """
    left = stop - time.monotonic()
    timeout = max(CONNECT_FLOOR_S, min(5, int(left - 0.5)))
    try:
        conn = psycopg2.connect(url, connect_timeout=timeout, application_name="nyceats-ask-sql")
    except psycopg2.Error as exc:
        text = str(exc).lower()
        if "too many connections" in text or "too many clients" in text:
            raise ValueError(BUSY) from exc
        if "timeout expired" in text:
            raise ValueError("The database did not answer in the time left for this query. "
                             "Try again, or use another tool.") from exc
        if _config_fault(text):
            raise ToolUnavailable(f"ask sql cannot log in: {_first_line(exc)}") from exc
        raise RuntimeError(f"ask sql connection failed: {_first_line(exc)}") from exc
    try:
        conn.set_session(readonly=True, autocommit=False)
    except psycopg2.Error as exc:
        _close(conn)
        raise _infrastructure_error(exc) from exc
    return conn


def _close(conn):
    """Roll back and close, whatever state the connection is in. A
    read-only transaction left open would still pin a snapshot."""
    try:
        if not conn.closed:
            conn.rollback()
    except psycopg2.Error:
        pass
    try:
        conn.close()
    except psycopg2.Error:
        pass


def _setup(cur, sub, stop):
    """Transaction settings, then the identity check, in one round trip."""
    cur.execute(cur.mogrify(
        "set local statement_timeout = %s; set local lock_timeout = '1s';"
        " set local search_path = ask, pg_catalog; set local standard_conforming_strings = on;"
        " set local timezone = 'UTC'; set local work_mem = '32MB'; set local ask.sub = %s;"
        + IDENTITY_SQL, (_remaining_ms(stop), sub)).decode())
    row = cur.fetchone()
    if row is None or row[0]:
        raise ToolUnavailable(f"{DATABASE_URL_ENV} must name a restricted role like {ROLE_HINT} "
                              "(see ask_role_schema.sql); refusing to run model SQL as this one")


def _execute(cur, text, sql, offset, set_names):
    """One round trip carrying the model's SQL; a database error becomes the
    model's ValueError (or a RuntimeError when the views are missing or the
    connection failed)."""
    try:
        cur.execute(text)
    except psycopg2.Error as exc:
        _raise_sql_error(exc, sql, offset, set_names)


# ---------------------------------------------------------------------------
# The tool.
# ---------------------------------------------------------------------------

def _int_arg(args, key, default, low, high):
    value = args.get(key, default)
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != int(value):
        raise ValueError(f"{key} must be a whole number between {low} and {high}.")
    return max(low, min(high, int(value)))


def run(ctx, args):
    """Run the model's query and return a compact table (see TOOL)."""
    started = time.monotonic()
    if not isinstance(args, dict):
        raise ValueError("Arguments must be an object with at least sql.")
    max_rows = _int_arg(args, "max_rows", DEFAULT_ROWS, 1, MAX_ROWS)
    max_chars = _int_arg(args, "max_chars", DEFAULT_CHARS, MIN_CHARS, MAX_CHARS)
    max_cell = _int_arg(args, "max_cell", DEFAULT_CELL, MIN_CELL, MAX_CELL)
    about = args.get("save")
    if about is not None:
        if not isinstance(about, str) or not about.strip():
            raise ValueError("save must be one short sentence saying what the rows are.")
        about = about.strip()[:300]
    sql, toks = check(args.get("sql"))

    sub = getattr(ctx, "sub", None)
    if not isinstance(sub, str) or not SUB_RE.match(sub):
        raise RuntimeError(f"ctx.sub is not a subreddit name: {sub!r}")
    # One read of ctx.sets, a snapshot the loop takes under its lock: other
    # calls of this round may be saving sets meanwhile.
    saved = dict(getattr(ctx, "sets", None) or {})
    sets = referenced_sets(saved, toks)
    set_names = [str(getattr(rs, "name", "")) for rs in saved.values()]
    cte_text, cte_params = set_ctes(sets)
    probe_text, probe_params = set_ctes(sets, empty=True)

    url = os.environ.get(DATABASE_URL_ENV)
    if not url:
        raise ValueError("The sql tool is not configured on this server; use the other tools.")
    stop = min(ctx.deadline, started + TIMEOUT_MS / 1000)
    if stop - time.monotonic() < MIN_START_S:
        raise ValueError("Too little time is left in this round to run a query; answer with what "
                         "you have, or run it next round.")

    # The sets the query binds are what this call reads, for the trace's
    # data flow (the loop's Call.note_read; a test's plain ctx has none).
    noted = getattr(ctx, "note_read", None)
    if callable(noted) and sets:
        noted([str(getattr(rs, "name", "")) for rs in sets])
    conn = _connect(url, stop)
    try:
        cur = conn.cursor()
        _setup(cur, sub, stop)
        probe_cte = cur.mogrify(probe_text, probe_params).decode() if probe_text else ""
        cte = cur.mogrify(cte_text, cte_params).decode() if cte_text else ""

        # The shape first: column names and types, with nothing executed
        # (LIMIT 0 stops before the first row is read) and the sets empty.
        head = f"set local statement_timeout = {_remaining_ms(stop)};\n{probe_cte}select * from (\n"
        _execute(cur, head + sql + "\n) as q limit 0", sql, len(head), set_names)
        description = cur.description or ()
        if not description:
            raise ValueError("The query returns no columns.")
        if len(description) > MAX_COLUMNS:
            raise ValueError(f"The query returns {len(description)} columns; select at most "
                             f"{MAX_COLUMNS}.")
        names = [d.name for d in description]

        cell_cap = (max(max_cell, SAVE_CELL) if about else max_cell) + 1
        plan = column_plan(description, cell_cap)
        kinds = [p[0] for p in plan]
        flags = [(k, p[3]) for k, p in enumerate(plan) if p[3]]
        target = SAVE_ROWS if about else max_rows
        aliases = ", ".join(f"c{k}" for k in range(len(plan)))
        select = ", ".join([p[1] for p in plan] + [f for _, f in flags])
        declare = (f"set local statement_timeout = {_remaining_ms(stop)};\n"
                   f"declare ask_q no scroll cursor for {cte}select {select} from (\n")
        _execute(cur, declare + sql + f"\n) as q({aliases}) limit {target + 1}",
                 sql, len(declare), set_names)

        # Fetched in batches until every row is in (the cursor runs dry),
        # max_rows + 1 are (one is known to be beyond), or the rows' size
        # as the reply would serialize them passes what it can hold. Each
        # batch is sized so it cannot bring back much more than
        # FETCH_BUDGET characters, and each FETCH gets only the time left.
        per_row = sum(p[2] for p in plan) + 4 * len(plan)
        budget = SAVE_BUDGET if about else max_chars
        batch = max(1, min(500, FETCH_BUDGET // per_row, max(10, budget // per_row + 1)))
        width = len(plan)
        rows, size, over_budget = [], 0, False
        while len(rows) < target + 1:
            want = min(batch, target + 1 - len(rows))
            _execute(cur, f"set local statement_timeout = {_remaining_ms(stop)};"
                          f" fetch forward {want} from ask_q", sql, 0, set_names)
            got = cur.fetchall()
            for row in got:
                for j, (k, _) in enumerate(flags):
                    if row[width + j]:
                        raise ValueError(
                            f"Column {names[k]} holds a multi-dimensional array, which this tool "
                            "would have to flatten. Return it as JSON instead: jsonb_agg or "
                            "json_agg to build it, or to_jsonb(column) to convert it.")
                data = row[:width]
                rows.append(data)
                size += _size(display_row(data, kinds, SAVE_CELL if about else max_cell)[0]) + 2
            if len(got) < want:
                break                                  # the cursor ran dry: every row is in
            if size > budget:
                over_budget = True
                break
    except psycopg2.Error as exc:
        # Only what did not carry the model's SQL gets here (_execute maps
        # its own): the per-call settings, building the set literals, a
        # connection that died between statements.
        raise _infrastructure_error(exc) from exc
    finally:
        _close(conn)

    reply = shape(names, kinds, rows, max_rows, max_chars, max_cell, saving=bool(about))
    if about:
        _save(ctx, reply, names, kinds, rows, over_budget, about)
    reply["ms"] = int((time.monotonic() - started) * 1000)
    return reply


def _save(ctx, reply, names, kinds, rows, over_budget, about):
    """Keep the full result as a set, if every column can be one, and say in
    the reply which set it became or why it could not."""
    def refuse(why):
        reply["notes"].append(f"Not saved: {why}")

    if over_budget:
        return refuse("the result is too large to save; save ids and numbers, not long text.")
    if len(set(names)) != len(names) or not all(NAME_RE.match(n) for n in names):
        return refuse("every column needs a distinct lower-case name; add AS to each.")
    types = [SAVE_TYPES.get(k) for k in kinds]
    if None in types:
        bad = [n for n, t in zip(names, types) if t is None]
        return refuse(f"columns {', '.join(bad)} have a type a set cannot hold; cast them to text.")
    out = []
    for row in rows[:SAVE_ROWS]:
        values = []
        for value, typ in zip(row, types):
            if value is None:
                pass
            elif typ == "text":
                if not isinstance(value, str):
                    value = value.isoformat() if isinstance(value, date) else str(value)
                if len(value) > SAVE_CELL:
                    return refuse(f"a text cell is over {SAVE_CELL:,} characters; save ids and "
                                  "read the text with the read tool.")
            elif typ == "text[]":
                if len(value) > ARRAY_CAP or any(v is not None and len(v) > SAVE_CELL for v in value):
                    return refuse(f"an array cell has over {ARRAY_CAP} items or a long item.")
            elif typ == "float8":
                if isinstance(value, str):
                    if len(value) > NUMERIC_CHARS:
                        return refuse("a number is too long to save exactly; cast it to text.")
                    value = float(Decimal(value))
                else:
                    value = float(value)
            elif typ == "timestamptz" and value.tzinfo is None:
                value = value.replace(tzinfo=timezone.utc)
            values.append(value)
        out.append(tuple(values))
    name = ctx.save_set(list(zip(names, types)), out, about)
    reply["saved_set"] = name
    reply["saved_rows"] = len(out)
    if len(rows) > SAVE_ROWS:
        reply["notes"].append(f"Saved the first {SAVE_ROWS:,} rows as {name}; the query had more.")
