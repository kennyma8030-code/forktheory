"""What can be checked from a response without a judge.

Everything here reads the endpoint's body: `answer`, `places` and the trace
that ?trace=true adds (app/ask/flow.py: totals, waves of model turns and
tool calls, the citation check's report).

The outcome is only partly mechanical. The loop's own outcome
(trace.totals.outcome, app/ask/loop.py) says "refused" when the model's
safety stop declined, and "cut_off", "incomplete" or "failed" when no whole
answer was written; all of those are decided here. But a model that turns
down an off-topic question politely, or says the data does not cover it,
writes an ordinary answer: outcome "answered", like any other. The response
has no field that tells those apart, so when the loop says "answered" the
judge decides between answered, declined and no_data (judge.py).
"""

import json
import re

MARK = re.compile(r"\[(c|p):([^\[\]\n]{1,300})\]")
# A case expecting "declined" is met by the model's safety stop too.
LOOP_DECLINED = "refused"
LOOP_UNFINISHED = {"cut_off": "the answer was cut off at its length limit",
                   "incomplete": "Ask stopped before it wrote an answer",
                   "failed": "Ask failed"}


def trace_of(body):
    t = (body or {}).get("trace")
    return t if isinstance(t, dict) else {}


def calls_of(body):
    """Every tool call in order, each with its round: from the trace, or
    from the public `steps` when there is no trace."""
    t = trace_of(body)
    out = []
    if t.get("waves"):
        for w in t["waves"]:
            for c in w.get("calls") or []:
                out.append(dict(c, round=w.get("n")))
        return out
    for s in (body or {}).get("steps") or []:
        out.append({"tool": s.get("tool"), "args": s.get("args"), "status": "error" if s.get("error") else "ok",
                    "summary": s.get("summary"), "round": None})
    return out


def markers(answer):
    """(comment ids, place keys) the answer's markers name, in order."""
    cids, keys = [], []
    for m in MARK.finditer(answer or ""):
        if m.group(1) == "c":
            cids += [x.strip() for x in m.group(2).split(",") if x.strip()]
        else:
            keys.append(m.group(2).strip())
    return list(dict.fromkeys(cids)), list(dict.fromkeys(keys))


def plain(text):
    """Text reduced to lowercase words, apostrophes dropped, so a key like
    "scarrs pizza" is found in "Scarr's Pizza" and "p j clarkes" in "P.J. Clarke's".
    The judge's place keys are matched to the reference's this way too."""
    text = re.sub(r"['’]", "", text.lower())
    return " " + " ".join(re.sub(r"[^0-9a-z]+", " ", text).split()) + " "


def places_named(body):
    """{entity_key: how} for the places the answer names. "link": a [p:] marker
    that survived the citation check; "unlinked": a marker the check turned
    back into plain text (the model named it, but the key was not one it was
    shown or does not exist)."""
    _, keys = markers(body.get("answer"))
    out = {k: "link" for k in keys}
    for r in (trace_of(body).get("citations") or {}).get("removed") or []:
        if r.get("kind") == "place" and r.get("id"):
            out.setdefault(r["id"], "unlinked")
    return out


def check_places(case, body):
    """The answer's places against the reference's must / good / wrong.

    must and good count when linked, or when the key's words appear in the
    answer's text (the model wrote the name without a marker). wrong counts
    only when linked: a name in passing ("not Keens, which is in Midtown")
    is more often a place ruled out than one recommended. Even a link can
    be a warning ("skip [p:keens steakhouse]"), which only reading tells
    apart, so once a verdict says which wrong places the answer recommends,
    score.py counts those instead of wrong_named; wrong_named stands only
    for a run with no judge, or a verdict written before the judge was
    asked."""
    named = places_named(body)
    text = plain(MARK.sub(" ", body.get("answer") or ""))
    ref = case["reference"]["places"]

    def found(key):
        if key in named:
            return named[key]
        # A possessive ("Via Carota's tables") reads as "via carotas" once the
        # apostrophe is dropped, so the key is also looked for with that s.
        k = plain(key)
        return "text" if len(key) >= 4 and (k in text or k.rstrip() + "s " in text) else None

    out = {"named": sorted(named)}
    for name in ("must", "good"):
        keys = [p["entity_key"] for p in ref.get(name) or []]
        out[f"{name}_hit"] = {k: found(k) for k in keys if found(k)}
        out[f"{name}_missed"] = [k for k in keys if not found(k)]
    wrong = [p["entity_key"] for p in ref.get("wrong") or []]
    out["wrong_named"] = [k for k in wrong if k in named]
    out["wrong_in_text"] = [k for k in wrong if k not in named and found(k)]
    # Places the response lists only because a cited comment is about them.
    out["via_citations"] = sorted(set((body.get("places") or {})) - set(named))
    return out


def _arg_key(c):
    return (c.get("tool"), json.dumps(c.get("args"), sort_keys=True, ensure_ascii=False))


def check(case, record):
    """The mechanical checks of one asked case. `record` is what client.ask
    returned. Returns a dict whose `failed` lists the mechanical musts that
    were not met, each as a short sentence."""
    expect = case["expect"]
    if record.get("error") or record.get("status") != 200:
        return {"error": record.get("error") or f"HTTP {record.get('status')}",
                "kind": record.get("error_kind"),
                "failed": [f"no answer: {record.get('error') or record.get('status')}"]}
    body = record["body"]
    t = trace_of(body)
    totals = t.get("totals") or {}
    failed = []
    out = {"error": None, "trace": bool(t), "trace_error": body.get("trace_error")}
    if not t:
        failed.append("the response has no trace (was ?trace=true honoured?)")

    loop_outcome = totals.get("outcome") or ("refused" if body.get("answer") == "I can't help with that question."
                                             else "answered")
    want = expect["outcome"]
    if loop_outcome == LOOP_DECLINED:
        label, ok, how = "declined", want == "declined", "the model's safety stop declined"
    elif loop_outcome in LOOP_UNFINISHED:
        label, ok, how = loop_outcome, False, LOOP_UNFINISHED[loop_outcome]
    else:
        # An answer was written; whether it declines or says there is no
        # data is for the judge. Until then only "answered" is taken as met.
        label, ok, how = None, (True if want == "answered" else None), "an answer was written; the judge reads which kind"
    out["outcome"] = {"expected": want, "loop": loop_outcome, "label": label, "pass": ok, "how": how}

    calls = calls_of(body)
    used = sorted({c.get("tool") for c in calls if c.get("tool")})
    missing = [x for x in expect.get("tools_required") or [] if x not in used]
    forbidden = [x for x in expect.get("tools_forbidden") or [] if x in used]
    out["tools"] = {"used": used, "missing": missing, "forbidden_used": forbidden}
    if missing:
        failed.append(f"required tool not used: {', '.join(missing)}")
    if forbidden:
        failed.append(f"forbidden tool used: {', '.join(forbidden)}")

    rounds = totals.get("rounds", (body.get("usage") or {}).get("rounds"))
    usd = totals.get("usd", (body.get("usage") or {}).get("usd"))
    out["rounds"] = rounds
    out["usd"] = usd
    out["ms"] = totals.get("ms") or int(record.get("seconds", 0) * 1000)
    if isinstance(rounds, int) and rounds > expect["max_rounds"]:
        failed.append(f"{rounds} rounds, more than {expect['max_rounds']}")
    if isinstance(usd, (int, float)) and usd > expect["max_usd"]:
        failed.append(f"${usd:.3f}, more than ${expect['max_usd']:.2f}")
    out["stopped"] = totals.get("stopped")

    bad = [c for c in calls if (c.get("status") or "ok") != "ok"]
    seen, dupes = set(), []
    for c in calls:
        k = _arg_key(c)
        if k in seen:
            dupes.append(c.get("tool"))
        seen.add(k)
    out["tool_calls"] = len(calls)
    out["failed_calls"] = [{"tool": c.get("tool"), "status": c.get("status"),
                            "message": (c.get("message") or c.get("summary") or "")[:200]} for c in bad]
    out["repeated_calls"] = dupes

    cites = t.get("citations") or {}
    kept = cites.get("kept") or []
    removed = cites.get("removed") or []
    out["citations"] = {
        "comments_kept": sum(1 for c in kept if c.get("kind") == "comment"),
        "places_kept": sum(1 for c in kept if c.get("kind") == "place"),
        "removed": [{"kind": c.get("kind"), "id": c.get("id"), "why": c.get("why")} for c in removed],
        "lookup_failed": bool(cites.get("lookup_failed")),
    }
    out["places"] = check_places(case, body)
    missed = out["places"]["must_missed"]
    if missed:
        failed.append(f"must place not named: {', '.join(missed)}")
    # A wrong place named with a link lowers the places score but is not a
    # failed must here: the answer may have named it to rule it out. Only
    # the judge can say it was recommended, and then score.py fails it.
    out["failed"] = failed
    return out


def path_taken(body):
    """The path the model took, one short line per tool call, for the
    report and the baseline."""
    lines = []
    for c in calls_of(body):
        line = f"r{c.get('round')} {c.get('tool')}: {args_line(c.get('tool'), c.get('args'))}"
        status = c.get("status") or "ok"
        line += f" -> {c.get('summary') or ''}" if status == "ok" else f" -> {status}: {(c.get('message') or '')[:120]}"
        lines.append(line)
    return lines


def args_line(tool, args, cap=240):
    """A tool call's arguments in one line: the SQL text for sql (which is
    what matters there), compact JSON otherwise."""
    if tool == "sql" and isinstance(args, dict):
        q = next((args[k] for k in ("query", "sql", "q") if isinstance(args.get(k), str)), None)
        if q:
            q = " ".join(q.split())
            return q if len(q) <= cap else q[:cap] + " ..."
    s = json.dumps(args, ensure_ascii=False, separators=(",", ":"))
    return s if len(s) <= cap else s[:cap] + " ..."
