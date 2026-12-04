"""One Ask's trace, shaped for a person reading it: the dev view's flow.

POST /api/ask?trace=true adds this to the response (app/routers/ask.py).
It is built from Result.trace(), the same record the log row and the
evaluation harness keep, so there is one recorder; this only regroups it
for reading top to bottom:

  totals    the request in one line: time (model against tools), rounds,
            dollars, tokens by kind, the model and effort, the outcome and
            why the loop stopped, whether the daily cap is shared
  waves     in order, each one model turn and the tool calls it asked for,
            every turn and call placed on the request's clock (`at`, ms
            from the start) with its duration, so concurrent calls overlap
  citations what the citation check kept and removed, and why
  notes     what the reader was told
  left_out  tools not offered on this server, and why

What is in it is what the model was shown (the tool replies, built from
data any reader of the site can reach), what the model wrote in plain words,
and what it cost. The system prompt, the tool definitions, keys and
connection settings never enter Result.trace() and so are not here; the
thinking blocks' text is not kept either (loop.ask records only how many
there were).

Size. A tool reply may be 30,000 characters and a request a dozen calls, so
each reply is cut to REPLY_CAP here (smaller if the whole would pass
TOTAL_CAP), with `reply_cut` saying which lists and texts were shortened and
`reply_size` the true size. Arguments, the SQL text and search's per-query
lines are never cut: they are what the reader most needs whole.
"""

import json
import re

REPLY_CAP = 12_000
TEXT_CAP = 8_000
TOTAL_CAP = 300_000
# The smallest a reply is cut to when the whole trace is too big.
FLOOR_CAP = 1_500
# A long text in a cut reply keeps this much before lists are shortened.
LONG_TEXT = 1_500

# Parts of a reply that are never shortened: search's query lines, filters
# and set, sql's columns, every tool's notes and its list of what it left out.
PROTECTED = {"queries", "filters", "set", "columns", "notes", "omitted", "matched", "not_resolved",
             "missing", "comment_filters", "legend"}

# Why a tool is not offered here, for each tool that can be left out.
LEFT_OUT_WHY = {
    "sql": "No read-only database connection of its own is configured on this server, so it is "
           "not offered to the model.",
}
LEFT_OUT_DEFAULT = "The tool says it cannot run on this server, so it is not offered to the model."

_SET_NAME = re.compile(r"\b[sS]\d{1,3}\b")


def view(result):
    """The flow of `result` (a loop.Result), ready to serialise."""
    return shape(result.trace(), list(result.notes))


def shape(trace, notes=()):
    """The flow from a trace dict. Built at REPLY_CAP, and again with
    smaller caps while the whole is over TOTAL_CAP."""
    cap = REPLY_CAP
    while True:
        # Through JSON once, so a date or a Decimal a tool returned is the
        # string the model was shown and the response can be serialised.
        out = json.loads(json.dumps(_build(trace, notes, cap), ensure_ascii=False, default=str))
        if cap <= FLOOR_CAP or _size(out) <= TOTAL_CAP:
            out["size"] = _size(out)
            return out
        cap = max(FLOOR_CAP, cap // 2)


def _build(trace, notes, cap):
    calls = list(trace.get("calls") or [])
    steps = list(trace.get("steps") or [])
    usage = trace.get("usage") or {}
    made_by = {}                                   # set name -> id of the call that saved it
    waves = []
    for c in calls:
        n = c.get("round")
        mine = [s for s in steps if s.get("round") == n]
        earlier = dict(made_by)                    # sets saved before this wave began
        wave_calls = [_call(s, earlier, cap) for s in mine]
        for s in mine:
            for saved in s.get("saved") or []:
                made_by[saved["name"]] = s.get("id")
        waves.append({"n": n, "model": _turn(c, trace.get("model")), "calls": wave_calls})

    tokens = _tokens([c.get("usage") for c in calls])
    model_ms = sum(c.get("ms") or 0 for c in calls)
    totals = {
        "ms": trace.get("ms") or 0,
        "model_ms": model_ms,
        # Wall time with at least one tool running: calls of a wave overlap,
        # so their durations are not added up.
        "tool_ms": _covered([(s.get("at") or 0, (s.get("at") or 0) + (s.get("ms") or 0)) for s in steps]),
        "rounds": usage.get("rounds", len(calls)),
        "tool_calls": len(steps),
        "failed_calls": sum(1 for s in steps if s.get("status", "error" if s.get("error") else "ok") != "ok"),
        "usd": usage.get("usd") or 0.0,
        "model_usd": sum(c.get("usd") or 0.0 for c in calls),
        "embedding_usd": usage.get("tool_usd") or 0.0,
        "tokens": tokens,
        "model": trace.get("model"),
        "answered_by": sorted({c.get("model") for c in calls if c.get("model")} - {trace.get("model")}),
        "effort": trace.get("effort"),
        "thinking": trace.get("thinking"),
        "outcome": trace.get("outcome"),
        "stopped": trace.get("stopped"),
        "daily_cap": trace.get("daily_cap"),
    }
    check = trace.get("citation_check") or {}
    return {
        "version": 1,
        "totals": totals,
        "waves": waves,
        "citations": {"kept": check.get("kept", []), "removed": check.get("removed", []),
                      "lookup_failed": bool(check.get("lookup_failed"))},
        "notes": list(notes),
        "left_out": [{"tool": t, "why": LEFT_OUT_WHY.get(t, LEFT_OUT_DEFAULT)}
                     for t in trace.get("tools_left_out") or []],
        "reply_cap": cap,
    }


def _tokens(usages):
    """Tokens by kind over some usage blocks. `thinking` is the part of the
    output the API says went to thinking, when it says (None otherwise)."""
    out = {"input": 0, "cache_read": 0, "cache_write": 0, "output": 0, "thinking": None}
    for u in usages:
        u = u or {}
        out["input"] += u.get("input_tokens") or 0
        out["cache_read"] += u.get("cache_read_input_tokens") or 0
        out["cache_write"] += u.get("cache_creation_input_tokens") or 0
        out["output"] += u.get("output_tokens") or 0
        details = u.get("output_tokens_details")
        if isinstance(details, dict) and isinstance(details.get("thinking_tokens"), int):
            out["thinking"] = (out["thinking"] or 0) + details["thinking_tokens"]
    return out


def _turn(c, model):
    text = c.get("text") or ""
    out = {"at": c.get("at") or 0, "ms": c.get("ms") or 0, "stop": c.get("stop"),
           "tokens": _tokens([c.get("usage")]), "usd": c.get("usd") or 0.0,
           "final": c.get("final") is not None, "final_reason": c.get("final"),
           "effort": c.get("effort"), "thinking_blocks": c.get("thinking_blocks") or 0,
           "tool_calls": c.get("tool_calls") or 0,
           "text": text[:TEXT_CAP], "text_chars": len(text)}
    if c.get("model") and c.get("model") != model:
        out["answered_by"] = c["model"]            # a server-side fallback answered
    return out


def _call(s, earlier, cap):
    status = s.get("status") or ("error" if s.get("error") else "ok")
    out = {"id": s.get("id"), "tool": s.get("tool"), "args": s.get("args"),
           "at": s.get("at") or 0, "ms": s.get("ms") or 0, "status": status,
           "summary": s.get("summary"), "chars": s.get("chars")}
    if status != "ok":
        out["message"] = s.get("message") or s.get("summary")
    if s.get("cut"):
        out["cut_for_model"] = True
    if s.get("usd"):
        out["usd"] = s["usd"]
    out["saved"] = list(s.get("saved") or [])
    out["uses"] = [{"name": n, "by": earlier[n]} for n in _set_names(s.get("args"), earlier)]
    result = s.get("result")
    if result is not None:
        reply, cuts = fit(result, cap)
        out["reply"] = reply
        out["reply_size"] = _size(result)
        if cuts:
            out["reply_cut"] = cuts
    return out


def _set_names(args, known):
    """The earlier sets a call's arguments name (the sql text, within_set),
    in the order they first appear. A word like s1 counts only when a set of
    that name was saved before this wave."""
    found = []

    def walk(v):
        if isinstance(v, str):
            for m in _SET_NAME.findall(v):
                name = m.lower()
                if name in known and name not in found:
                    found.append(name)
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)

    walk(args)
    return found


def _covered(spans):
    """Milliseconds covered by at least one of the (start, end) spans."""
    total, end = 0, None
    for a, b in sorted(spans):
        if end is None or a > end:
            total += b - a
            end = b
        elif b > end:
            total += b - end
            end = b
    return total


# --------------------------------------------------------------- cutting a reply
def _size(v):
    return len(json.dumps(v, ensure_ascii=False, default=str))


def fit(value, cap):
    """(value, cuts): `value` within `cap` characters of JSON, still JSON.
    Long texts are shortened first, then lists lose items from the end
    (the largest list first), never inside a PROTECTED field. `cuts` says
    what went, as plain lines; empty when nothing did."""
    if _size(value) <= cap:
        return value, []
    v = json.loads(json.dumps(value, ensure_ascii=False, default=str))
    cuts = []
    clipped = _clip_texts(v, LONG_TEXT)
    if clipped:
        cuts.append(f"{clipped} long text{'s' if clipped != 1 else ''} shortened")
    lists = {}
    while _size(v) > cap:
        found = _largest_list(v, "")
        if found is None:
            break
        path, items = found
        lists.setdefault(path, (items, len(items)))
        del items[-max(1, len(items) // 8):]
    for path, (items, was) in lists.items():
        cuts.append(f"{path}: {len(items)} of {was} kept")
    if _size(v) > cap:
        text = json.dumps(v, ensure_ascii=False, default=str)
        v = {"clipped_json": text[:cap]}
        cuts.append("the rest cut as text")
    return v, cuts


def _clip_texts(v, limit, top=True):
    n = 0
    if isinstance(v, dict):
        for k, x in v.items():
            if top and k in PROTECTED:
                continue
            if isinstance(x, str) and len(x) > limit:
                v[k] = x[:limit] + f" [... {len(x) - limit:,} more characters]"
                n += 1
            else:
                n += _clip_texts(x, limit, False)
    elif isinstance(v, list):
        for i, x in enumerate(v):
            if isinstance(x, str) and len(x) > limit:
                v[i] = x[:limit] + f" [... {len(x) - limit:,} more characters]"
                n += 1
            else:
                n += _clip_texts(x, limit, False)
    return n


def _largest_list(v, path, top=True):
    """(path, list) of the largest list of two or more items outside the
    protected fields, or None."""
    best, best_size = None, -1

    def consider(p, x):
        nonlocal best, best_size
        if isinstance(x, list) and len(x) > 1:
            size = _size(x)
            if size > best_size:
                best, best_size = (p, x), size

    if isinstance(v, dict):
        for k, x in v.items():
            if top and k in PROTECTED:
                continue
            p = f"{path}.{k}" if path else str(k)
            consider(p, x)
            inner = _largest_list(x, p, False)
            if inner is not None:
                consider(*inner)
    elif isinstance(v, list):
        for i, x in enumerate(v):
            p = f"{path}[{i}]"
            inner = _largest_list(x, p, False)
            if inner is not None:
                consider(*inner)
    return best
