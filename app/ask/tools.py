"""The tools Ask's model may call, and dispatch by name.

Each tool is a module with a TOOL dict (name, description, input_schema)
and run(ctx, args). The registry checks that shape once, when it is built,
so a module that lost a key fails there instead of being sent to the API
half-described.

The real modules are imported by name from MODULES. An import that fails
raises: a missing or broken tool must stop Ask with an error someone reads,
never leave the model answering with three tools while the prompt promises
four. Tests build a Registry from stand-in modules instead.
"""

import importlib
import threading

# The four tools, in the order their definitions are sent. The order is part
# of the cached prompt prefix, so it never changes from request to request.
MODULES = ("search", "place", "read", "sql")
REQUIRED_KEYS = ("name", "description", "input_schema")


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

    def names(self):
        return list(self.by_name)

    def definitions(self):
        """What the API is sent: each TOOL as written, nothing added, so the
        bytes are the same on every request and the cache prefix holds."""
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


def load(names=MODULES):
    """The registry over app.ask.<name> for each name. Raises on any import
    or shape failure."""
    return Registry([importlib.import_module(f"app.ask.{n}") for n in names])


def default():
    """The real registry, built on first use and kept for the process."""
    global _default
    with _default_lock:
        if _default is None:
            _default = load()
        return _default
