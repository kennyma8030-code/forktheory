"""The tools Ask's model may call, and dispatch by name.

Each tool is a module with a TOOL dict (name, description, input_schema)
and run(ctx, args). The registry checks that shape once, when it is built,
so a module that lost a key fails there instead of being sent to the API
half-described.

The real modules are imported by name from MODULES. An import that fails
raises: a missing or broken tool must stop Ask with an error someone reads,
never leave the model answering with three tools while the prompt promises
four. Tests build a Registry from stand-in modules instead.

A module may also say it cannot run here, with an `available()` that
returns False (sql, without its own restricted connection). It is then left
out of what the model is sent, and Ask runs on the others; only REQUIRED
tools must be there for Ask to be on. Availability is read once, when the
registry is built, because it is a fact about this deployment, and keeping
the tool list fixed keeps the cached prompt prefix the same on every request.
"""

import importlib
import logging
import threading

log = logging.getLogger("uvicorn.error")

# The tools, in the order their definitions are sent. The order is part of
# the cached prompt prefix, so it never changes from request to request.
MODULES = ("search", "place", "read", "sql", "scan")
# Ask is off without these; sql is the general fallback and may be absent,
# and scan is a check the others can stand in for, slowly.
REQUIRED = ("search", "place", "read")
REQUIRED_KEYS = ("name", "description", "input_schema")


class ToolUnavailable(RuntimeError):
    """A tool cannot run on this deployment at all: its views are missing,
    its role is the wrong kind, its credentials are refused. The loop stops
    offering it for the rest of the request. Any other RuntimeError from a
    tool is taken as passing (a dropped connection, an unmapped driver
    error): an error the model may retry once."""


class SearchUnavailable(Exception):
    """Search was asked for meaning or thread queries and the embedding
    provider would not embed them: it timed out, failed, or refused the key
    or the account. The question ends here with one generic sentence
    (loop.SEARCH_DOWN); the model is not told and asked to answer around it,
    because an answer from keywords alone is silently worse than none. Not
    a RuntimeError, so no tool's passing-fault handling can catch it. The
    message is the real reason, for the log and the trace only."""


class Registry:
    def __init__(self, modules):
        self.modules = list(modules)
        self.by_name = {}
        for m in self.modules:
            tool = getattr(m, "TOOL", None)
            where = getattr(m, "__name__", repr(m))
            if not isinstance(tool, dict):
                raise TypeError(f"{where}: TOOL must be a dict")
            missing = [k for k in REQUIRED_KEYS if not tool.get(k)]
            if missing:
                raise TypeError(f"{where}: TOOL lacks {', '.join(missing)}")
            schema = tool["input_schema"]
            if not isinstance(schema, dict) or schema.get("type") != "object":
                raise TypeError(f"{where}: TOOL input_schema must be a JSON schema of type object")
            if not callable(getattr(m, "run", None)):
                raise TypeError(f"{where}: no run(ctx, args)")
            if tool["name"] in self.by_name:
                raise TypeError(f"{where}: a second tool named {tool['name']!r}")
            self.by_name[tool["name"]] = m
        # Tools that said they cannot run here, by name.
        self.left_out = []
        for name, m in list(self.by_name.items()):
            check = getattr(m, "available", None)
            if callable(check) and not check():
                log.warning("ask: the %s tool is not available here and is left out", name)
                self.left_out.append(name)
                del self.by_name[name]
        self.modules = [m for m in self.modules if m.TOOL["name"] in self.by_name]

    def names(self):
        return list(self.by_name)

    def missing(self, required=REQUIRED):
        """Required tools that are not here."""
        return [n for n in required if n not in self.by_name]

    def definitions(self):
        """What the API is sent: each available TOOL as written, nothing
        added, so the bytes are the same on every request and the cache
        prefix holds."""
        return [dict(m.TOOL) for m in self.modules]

    def find(self, name):
        """The module for a tool name, or None. A name that differs only in
        case is accepted: the model occasionally writes one, and refusing
        would cost a round to say what it obviously meant."""
        if name in self.by_name:
            return self.by_name[name]
        folded = {n.lower(): m for n, m in self.by_name.items()}
        return folded.get(str(name).lower())


_default = None
_default_lock = threading.Lock()


def load(names=None):
    """The registry over app.ask.<name> for each name (MODULES unless
    given). Raises on any import or shape failure. MODULES is read when
    called, not bound as a default, so a test that swaps it is obeyed."""
    return Registry([importlib.import_module(f"app.ask.{n}") for n in (MODULES if names is None else names)])


def default():
    """The real registry, built on first use and kept for the process.
    Raises when a module fails to import or a required tool is unavailable."""
    global _default
    with _default_lock:
        if _default is None:
            reg = load()
            gone = reg.missing()
            if gone:
                raise RuntimeError(f"required Ask tools unavailable: {', '.join(gone)}")
            _default = reg
        return _default
