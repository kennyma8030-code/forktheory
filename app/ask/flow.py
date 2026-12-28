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
            from the start) with its duration, so concurrent calls overlap.
            Wave 0, when there is one, is the first look (loop._first_look):
            lookups made before any model turn, so its `model` is null
  citations what the citation check kept and removed, and why
  notes     what the reader was told
  left_out  tools not offered on this server, and why
  limits    the sizes that applied: the loop's cut of a reply to the model,
            this trace's cut of a reply, and its total

What is in it is what the model was shown (the tool replies, built from
data any reader of the site can reach), what the model wrote in plain words,
and what it cost. The system prompt, the tool definitions, keys and
connection settings never enter Result.trace() and so are not here; the
thinking blocks' text is not kept either (loop.ask records only how many
there were).

JSON. Everything is made plain JSON on the way in (_safe): a NaN or an
infinity becomes its name as a string, a date its ISO text, a Decimal a
number, bytes a note of their length. So the response always serialises.

Size. A tool reply may be 30,000 characters and a request a dozen calls.
Everything but the replies (arguments, the SQL text, the model's words) is
kept whole; the replies share what is left of TOTAL_CAP, each cut to the
same level (at most REPLY_CAP), with `reply_cut` saying what went and
`reply_size` the true size. A reply in plain text (find, place, comments)
keeps its beginning. One that is an object (sql) keeps its PROTECTED parts,
its columns and notes above all, and loses long texts first, then rows from
the end of its largest lists, then, if it is still too big, everything but
the protected parts.
"""

import datetime as dt
import decimal
import json
import math

REPLY_CAP = 12_000
TEXT_CAP = 8_000
TOTAL_CAP = 300_000
# No reply is cut below this, so a cut one can still say what it was.
MIN_CAP = 200
# A long text in a cut reply keeps this much before lists are shortened.
LONG_TEXT = 1_500
# Room each call's reply needs beside the reply itself (reply_size,
# reply_cut and their keys), and the trace beside its parts ("size").
PER_REPLY = 400
SLACK = 2_000

# Parts of a reply that are never shortened: what sql says of its rows, which
# means nothing once cut.
PROTECTED = ("queries", "columns", "notes", "row_count", "more_rows", "cells_trimmed")

# Why a tool is not offered here, for each tool that can be left out.
LEFT_OUT_WHY = {
    "sql": "No read-only database connection of its own is configured on this server, so it is "
           "not offered to the model.",
}
LEFT_OUT_DEFAULT = "The tool says it cannot run on this server, so it is not offered to the model."


def view(result):
    """The flow of `result` (a loop.Result), ready to serialise."""
    from .loop import RESULT_CEILING
    return shape(result.trace(), list(result.notes), result_ceiling=RESULT_CEILING)


def shape(trace, notes=(), result_ceiling=None):
    """The flow from a trace dict, within TOTAL_CAP characters of JSON
    whenever its parts other than the replies fit in it."""
    trace = _safe(trace)
    out, replies = _build(trace, _safe(list(notes)))
    base = _jsize(out) + SLACK
    budget = TOTAL_CAP - base - PER_REPLY * len(replies)
    cap = _level([size for _, _, size in replies], budget, REPLY_CAP)
    used = [0] * len(replies)
    for i, (call, result, size) in enumerate(replies):
        call["reply_size"] = size
        used[i] = _attach(call, result, cap)
    # The level is computed, not measured: when the replies still come out
    # over (a cut's own note, a reply that could not get down to it), the
    # ones above a smaller level are cut again; the rest are not touched.
    while base + sum(used) > TOTAL_CAP and cap > MIN_CAP:
        cap = max(MIN_CAP, int(cap * 0.7))
        for i, (call, result, size) in enumerate(replies):
            if size > cap:
                used[i] = _attach(call, result, cap)
    out["limits"] = {"result_ceiling": result_ceiling, "reply_cap": cap, "total_cap": TOTAL_CAP}
    out["size"] = 0
    out["size"] = _jsize(out)
    return out


def _attach(call, result, cap):
    """Put `result`, cut to `cap`, on the call; the characters it adds."""
    reply, cuts = fit(result, cap)
    call["reply"] = reply
    if cuts:
        call["reply_cut"] = cuts
    else:
        call.pop("reply_cut", None)
    return _jsize(reply) + (_jsize(cuts) if cuts else 0) + PER_REPLY


def _level(sizes, budget, top):
    """The largest cap at most `top` with sum(min(size, cap)) within
    `budget`: every reply under it whole, every one over it cut to it."""
    if sum(min(s, top) for s in sizes) <= budget:
        return top
    used, left = 0, len(sizes)
    for s in sorted(sizes):
        share = (budget - used) / left
        if s >= share:
            return max(MIN_CAP, int(share))
        used += s
        left -= 1
    return top


def _build(trace, notes):
    """The flow without its replies, and [(call dict, reply, reply size)]
    for the replies to attach once their caps are known."""
    calls = list(trace.get("calls") or [])
    steps = list(trace.get("steps") or [])
    usage = trace.get("usage") or {}
    # Set names are unique in a request, so who saved each is known up front.
    made_by = {}
    for s in steps:
        for saved in s.get("saved") or []:
            if isinstance(saved, dict) and saved.get("name"):
                made_by.setdefault(saved["name"], s.get("id"))
    replies = []
    waves = []
    # The first look is round 0, which no model call asked for.
    turns = [(c.get("round"), c) for c in calls]
    if any(s.get("round") == 0 for s in steps):
        turns.insert(0, (0, None))
    for n, c in turns:
        wave_calls = []
        for s in (s for s in steps if s.get("round") == n):
            call = _call(s, made_by)
            if s.get("result") is not None:
                replies.append((call, s["result"], _jsize(s["result"])))
            wave_calls.append(call)
        waves.append({"n": n, "model": c and _turn(c, trace.get("model")), "calls": wave_calls})

    tokens = _tokens([c.get("usage") for c in calls])
    totals = {
        "ms": trace.get("ms") or 0,
        "model_ms": sum(c.get("ms") or 0 for c in calls),
        # Wall time with at least one tool running: calls of a wave overlap,
        # so their durations are not added up.
        "tool_ms": _covered([(s.get("at") or 0, (s.get("at") or 0) + (s.get("ms") or 0)) for s in steps]),
        "rounds": usage.get("rounds", len(calls)),
        "tool_calls": len(steps),
        "failed_calls": sum(1 for s in steps if _status(s) != "ok"),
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
    out = {
        "version": 1,
        "totals": totals,
        "waves": waves,
        "citations": {"kept": check.get("kept", []), "removed": check.get("removed", []),
                      "lookup_failed": bool(check.get("lookup_failed"))},
        "notes": list(notes),
        "left_out": [{"tool": t, "why": LEFT_OUT_WHY.get(t, LEFT_OUT_DEFAULT)}
                     for t in trace.get("tools_left_out") or []],
    }
    return out, replies


def _status(s):
    return s.get("status") or ("error" if s.get("error") else "ok")


def _tokens(usages):
    """Tokens by kind over some usage blocks. `thinking` is the part of the
    output the API says went to thinking, when it says (None otherwise)."""
    out = {"input": 0, "cache_read": 0, "cache_write": 0, "output": 0, "thinking": None}
    for u in usages:
        u = u if isinstance(u, dict) else {}
        out["input"] += _int(u.get("input_tokens"))
        out["cache_read"] += _int(u.get("cache_read_input_tokens"))
        out["cache_write"] += _int(u.get("cache_creation_input_tokens"))
        out["output"] += _int(u.get("output_tokens"))
        details = u.get("output_tokens_details")
        if isinstance(details, dict) and isinstance(details.get("thinking_tokens"), int):
            out["thinking"] = (out["thinking"] or 0) + details["thinking_tokens"]
    return out


def _int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else 0


def _turn(c, model):
    text = c.get("text") if isinstance(c.get("text"), str) else ""
    out = {"at": c.get("at") or 0, "ms": c.get("ms") or 0, "stop": c.get("stop"),
           "tokens": _tokens([c.get("usage")]), "usd": c.get("usd") or 0.0,
           "final": c.get("final") is not None, "final_reason": c.get("final"),
           "effort": c.get("effort"), "thinking_blocks": c.get("thinking_blocks") or 0,
           "tool_calls": c.get("tool_calls") or 0,
           "text": text[:TEXT_CAP], "text_chars": len(text)}
    if c.get("model") and c.get("model") != model:
        out["answered_by"] = c["model"]            # a server-side fallback answered
    return out


def _call(s, made_by):
    status = _status(s)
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
    # The sets the call read, as the session recorded them (Call.note_read),
    # each with the call that saved it.
    out["uses"] = [{"name": n, "by": made_by.get(n)} for n in s.get("read") or []]
    return out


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


# --------------------------------------------------------------- plain JSON
def _safe(v, depth=0):
    """`v` as plain JSON values: what json.dumps(allow_nan=False) takes."""
    if v is None or isinstance(v, (bool, int, str)):
        return v
    if isinstance(v, float):
        return v if math.isfinite(v) else ("NaN" if v != v else ("Infinity" if v > 0 else "-Infinity"))
    if depth > 60:
        return str(v)[:200]
    if isinstance(v, dict):
        return {str(k): _safe(x, depth + 1) for k, x in v.items()}
    if isinstance(v, (list, tuple, set, frozenset)):
        return [_safe(x, depth + 1) for x in v]
    if isinstance(v, decimal.Decimal):
        return _safe(float(v)) if v.is_finite() else str(v)
    if isinstance(v, (dt.datetime, dt.date, dt.time)):
        return v.isoformat()
    if isinstance(v, (bytes, bytearray, memoryview)):
        return f"<{len(v)} bytes>"
    return str(v)


def _copy(v):
    """A copy of plain JSON values, far quicker than copy.deepcopy."""
    if isinstance(v, dict):
        return {k: _copy(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_copy(x) for x in v]
    return v


def _dumps(v):
    return json.dumps(v, ensure_ascii=False, allow_nan=False)


def _jsize(v):
    """The characters of `v` as JSON (the C encoder: far quicker than any
    walk in Python). _sized is the walk, for when the lists' own sizes are
    wanted too; both count the default separators, ", " and ": "."""
    return len(_dumps(v))


# --------------------------------------------------------------- cutting a reply
def fit(value, cap):
    """(value, cuts): a plain-JSON `value` within `cap` characters of JSON.
    Long texts are shortened first, then lists lose items from the end (the
    largest list first), never inside a PROTECTED field; if that is not
    enough, only the protected fields are kept, with a note of the rest.
    `cuts` says what went, as plain lines true of the value returned."""
    size = _jsize(value)
    if size <= cap:
        return value, []
    if isinstance(value, str):
        # A reply in plain lines (look.Reply) keeps its beginning. JSON writes
        # a line break or a quote as two characters, hence the second cut.
        kept = value[:cap]
        while kept and _jsize(kept) > cap:
            kept = kept[:len(kept) - (_jsize(kept) - cap) - 1]
        return kept, [f"{len(kept):,} of {len(value):,} characters kept"]
    v = _copy(value)
    cuts = []
    clipped = _clip_texts(v, LONG_TEXT, top=True)
    if clipped:
        cuts.append(f"{clipped} long text{'s' if clipped != 1 else ''} shortened")
        size = _jsize(v)
    if size > cap:
        lists = []
        _sized(v, "", True, lists)
        lists.sort(key=lambda x: -x[2])
        dead, trimmed = set(), []
        for path, items, _ in lists:
            if size <= cap:
                break
            if id(items) in dead:
                continue                     # went with an item of a list cut before it
            sizes = [_jsize(x) for x in items]
            keep = len(items)
            while keep > 1 and size > cap:
                keep -= 1
                size -= sizes[keep] + 2
            if keep < len(items):
                for x in items[keep:]:
                    _lists_in(x, dead)
                trimmed.append((path, items, len(items)))
                del items[keep:]
        alive = set()
        _lists_in(v, alive)
        cuts += [f"{path}: {len(items)} of {was} kept" for path, items, was in trimmed if id(items) in alive]
    if _jsize(v) <= cap:
        return v, cuts
    return _protected_only(v, cap)


def _protected_only(v, cap):
    """What is left when cutting lists was not enough: the protected fields
    that fit, and a note naming what was left out."""
    keep = {k: v[k] for k in PROTECTED if isinstance(v, dict) and k in v}
    rest = [k for k in v if k not in keep] if isinstance(v, dict) else ["the reply"]
    out = {}
    for k, x in keep.items():
        if _jsize(dict(out, **{k: x}, trace_note="x" * 160)) <= cap:
            out[k] = x
    gone = rest + [k for k in keep if k not in out]
    note = f"Left out to fit the trace: {', '.join(gone)}"[:150]
    out["trace_note"] = note
    if _jsize(out) > cap:
        out = {"trace_note": "Left out to fit the trace."}
    return out, [f"only {', '.join(k for k in out if k != 'trace_note') or 'a note'} kept"]


def _clip_texts(v, limit, top=False):
    n = 0
    if isinstance(v, dict):
        for k, x in v.items():
            if top and k in PROTECTED:
                continue
            if isinstance(x, str) and len(x) > limit:
                v[k] = x[:limit] + f" [... {len(x) - limit:,} more characters]"
                n += 1
            else:
                n += _clip_texts(x, limit)
    elif isinstance(v, list):
        for i, x in enumerate(v):
            if isinstance(x, str) and len(x) > limit:
                v[i] = x[:limit] + f" [... {len(x) - limit:,} more characters]"
                n += 1
            else:
                n += _clip_texts(x, limit)
    return n


def _sized(v, path, top, out):
    """The JSON size of `v`, adding (path, list, size) to `out` for every
    list of two or more items outside the protected fields, in one walk."""
    if isinstance(v, dict):
        if not v:
            return 2
        total = 2 * len(v)
        for k, x in v.items():
            p = f"{path}.{k}" if path else str(k)
            if top and k in PROTECTED:
                total += _leaf(k) + 2 + _jsize(x)
            else:
                total += _leaf(k) + 2 + _sized(x, p, False, out)
        return total
    if isinstance(v, list):
        if not v:
            return 2
        total = 2 * len(v) + sum(_sized(x, f"{path}[{i}]", False, out) for i, x in enumerate(v))
        if len(v) > 1:
            out.append((path, v, total))
        return total
    return _leaf(v)


_encode_str = json.encoder.encode_basestring      # the C one where there is one


def _leaf(x):
    """The JSON length of a string, number, true, false or null, without a
    json.dumps call each: _sized meets one per cell of a reply."""
    if isinstance(x, str):
        return len(_encode_str(x))
    if x is None or x is True:
        return 4
    if x is False:
        return 5
    if isinstance(x, int):
        return len(int.__repr__(x))
    if isinstance(x, float):
        return len(float.__repr__(x))
    return len(_dumps(x))


def _lists_in(v, ids):
    """Add the id of every list in `v` (itself included) to `ids`."""
    if isinstance(v, list):
        ids.add(id(v))
        for x in v:
            _lists_in(x, ids)
    elif isinstance(v, dict):
        for x in v.values():
            _lists_in(x, ids)
