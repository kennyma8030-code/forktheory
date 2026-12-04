"""One Ask request's working memory: the `ctx` every tool call receives.

A request lives for one POST and nothing in it outlives that: the client
resends the conversation each time, so a set saved while answering one
question is gone by the next. That keeps the server stateless between
requests, which matters with two uvicorn workers that never share memory.

The tool modules see only the surface the shared contract names (`sub`,
`deadline`, `sets`, `save_set`, and a ResultSet's `name`, `columns`, `rows`,
`about`). Everything else here is the loop's own bookkeeping and no tool may
rely on it.

Several tool calls of one round run at once on the same session, so naming
a set takes a lock: two searches saving together must not both become "s1".
"""

import re
import threading
import time
from dataclasses import dataclass, field

# The types a saved set's columns may have. They are what the sql tool can
# declare when it exposes a set as a relation, so anything else would only
# fail later, inside the model's query, with a less useful message.
ALLOWED_TYPES = frozenset({"text", "int4", "int8", "float8", "bool", "timestamptz", "text[]"})
MAX_ROWS = 5000
# Sets are held in memory for the request; this bounds a model that saves in
# a loop. Far above what a real question needs.
MAX_SETS = 40
# A column name becomes an SQL identifier in the sql tool, so it is held to
# the plain lower-case form that never needs quoting.
_COLUMN = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


@dataclass
class ResultSet:
    """Rows a tool kept for later calls to read or join.

    `truncated` and `total_rows` are extras: a set offered more than MAX_ROWS
    keeps the first MAX_ROWS, and the tool that saved it reports the cut
    (the contract asks it to)."""
    name: str
    columns: list
    rows: list
    about: str
    truncated: bool = False
    total_rows: int = 0


@dataclass
class Session:
    sub: str
    # When the current tool call should be back. The loop sets it before each
    # round; one round's calls share it because they run together.
    deadline: float = field(default_factory=lambda: time.monotonic() + 30.0)
    sets: dict = field(default_factory=dict)
    # Every string a tool returned during this request. Only an id in here may
    # be cited: a comment id the model wrote from nowhere is not evidence.
    seen: set = field(default_factory=set)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _n: int = 0

    def save_set(self, columns, rows, about):
        """Keep `rows` under a new name ("s1", "s2", ...) and return the name.

        A ValueError is a mistake the caller can fix (the sql tool saves sets
        whose columns the model named), so it says what was wrong."""
        cols = _columns(columns)
        if not isinstance(about, str) or not about.strip():
            raise ValueError("a saved set needs a short sentence saying what it is")
        rows = list(rows)
        total = len(rows)
        kept = []
        for i, row in enumerate(rows[:MAX_ROWS]):
            row = tuple(row)
            if len(row) != len(cols):
                raise ValueError(f"row {i} has {len(row)} values but the set has {len(cols)} columns")
            kept.append(row)
        with self._lock:
            if len(self.sets) >= MAX_SETS:
                raise ValueError(f"this request already saved {MAX_SETS} sets, the most it may; "
                                 "reuse one of them")
            self._n += 1
            name = f"s{self._n}"
            self.sets[name] = ResultSet(name=name, columns=cols, rows=kept, about=" ".join(about.split())[:300],
                                        truncated=total > MAX_ROWS, total_rows=total)
        return name


def _columns(columns):
    try:
        cols = [(str(n), str(t).strip().lower()) for n, t in columns]
    except (TypeError, ValueError):
        raise ValueError("columns must be a list of (name, type) pairs") from None
    if not cols:
        raise ValueError("a saved set needs at least one column")
    names = set()
    for name, kind in cols:
        if not _COLUMN.match(name):
            raise ValueError(f"column name {name[:70]!r} must be lower-case letters, digits and "
                             "underscores, starting with a letter or underscore")
        if name in names:
            raise ValueError(f"column {name!r} appears twice")
        names.add(name)
        if kind not in ALLOWED_TYPES:
            raise ValueError(f"column {name!r} has type {kind[:40]!r}; a saved set allows only "
                             + ", ".join(sorted(ALLOWED_TYPES)))
    return cols
