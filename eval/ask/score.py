"""Scores for one asked case, a run's summary, and the comparison with the baseline.

Four scores, each from 0 to 1, and a pass:

  facts      the reference facts the answer states, must facts counting
             double; a contradicted fact counts as missing (and fails the case)
  places     the reference places named, must counting double, less 0.25 for
             each wrong place the answer recommends: with a verdict, those
             the judge says it recommends; without one (or with a verdict
             written before the judge was asked), each wrong place named
             with a link (checks.py)
  path       the path traits the trace shows were done, must counting double
  grounding  1, less 0.25 for each major and 0.1 for each minor claim no tool
             result supports, and 0.1 for each citation the citation check
             removed because the model was never shown that comment
  pass       every must met: the outcome; the required and forbidden tools;
             rounds and dollars within the case's limits; must places named;
             must facts present; no fact contradicted; must traits met;
             must_say said and must_not_say not said; and, when the judge
             said which, no wrong place recommended

facts, path and grounding need the judge; without it they are empty and the
pass covers only what is mechanical. A wrong place named with a link costs
the places score but never the pass without the judge, because the answer
may have named it to warn the reader off. A case run N times (--repeat)
gets the mean of each score and the share of runs that passed.
"""

import collections

from eval.ask import cases as cases_mod

SCORES = ("facts", "places", "path", "grounding")
WEIGHT = {"must": 2, "should": 1}
WRONG_PLACE = 0.25
MAJOR, MINOR, REMOVED = 0.25, 0.1, 0.1
# A case is reported as worse than the baseline when a score or its pass
# rate falls by more than this, and the run when a mean over its cases falls
# by more than SUMMARY_TOLERANCE. One run of one case moves a score by a
# fact or a trait, so the per-case tolerance is wide; --repeat narrows the
# noise more than a tighter tolerance would.
TOLERANCE = 0.15
SUMMARY_TOLERANCE = 0.05
# Cost and rounds that rise this much are flagged, not failed: a change may
# rightly look harder.
COST_RISE = 1.5
COST_FLOOR = 0.02
ROUNDS_RISE = 1.5
# The outcome of a question that ended because search could not run
# (client.SEARCH_DOWN): its own kind of error.
SEARCH_DOWN = "search_unavailable"


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def _weighted(items):
    """sum(weight * value) / sum(weight) over (weight, value) pairs whose value is known."""
    items = [(w, v) for w, v in items if v is not None]
    total = sum(w for w, _ in items)
    return sum(w * v for w, v in items) / total if total else None


def wrong_recommended(checks, verdict):
    """The wrong places held against the answer: those the judge says it
    recommends, or, with no judge's word on it (no verdict, or one from
    before wrong_places was asked for), every wrong place it linked."""
    judged = (verdict or {}).get("wrong_places")
    if judged is None:
        return list(checks["places"]["wrong_named"])
    return sorted(k for k, w in judged.items() if w.get("named_as") == "recommended")


def places_score(case, checks, verdict=None):
    ref = case["reference"]["places"]
    must, good, wrong = (ref.get(k) or [] for k in ("must", "good", "wrong"))
    p = checks["places"]
    possible = 2 * len(must) + len(good)
    if not possible and not wrong:
        return None
    base = (2 * len(p["must_hit"]) + len(p["good_hit"])) / possible if possible else 1.0
    return max(0.0, base - WRONG_PLACE * len(wrong_recommended(checks, verdict)))


def outcome_of(checks, verdict):
    """(label, pass) for the outcome: the loop's when it decides, else the judge's."""
    o = checks["outcome"]
    if o["label"] is not None:
        return o["label"], o["pass"]
    label = ((verdict or {}).get("outcome") or {}).get("label")
    if label:
        return label, label == o["expected"]
    return "answered?", o["pass"]


def score(case, checks, verdict):
    """{"scores", "pass", "failed", "outcome", "judged"} for one asked case."""
    if checks.get("kind") == SEARCH_DOWN:
        # The embedding provider failed, not Ask: no scores and no pass
        # either way, so an outage moves no pass rate.
        return {"scores": dict.fromkeys(SCORES), "pass": None, "failed": list(checks["failed"]),
                "outcome": SEARCH_DOWN, "judged": False}
    if checks.get("error"):
        return {"scores": dict.fromkeys(SCORES), "pass": False, "failed": list(checks["failed"]),
                "outcome": "error", "judged": False}
    failed = list(checks["failed"])
    label, ok = outcome_of(checks, verdict)
    if ok is False:
        failed.insert(0, f"outcome {label}, expected {checks['outcome']['expected']}")
    scores = dict.fromkeys(SCORES)
    scores["places"] = places_score(case, checks, verdict)
    if verdict:
        ref, expect = case["reference"], case["expect"]
        facts = verdict["facts"]
        scores["facts"] = _weighted(
            (WEIGHT[f["weight"]], None if facts[f["id"]].get("verdict") is None
             else float(facts[f["id"]]["verdict"] == "present")) for f in ref["facts"])
        traits = verdict["path_traits"]
        scores["path"] = _weighted(
            (WEIGHT[t["weight"]], None if traits[t["id"]].get("met") is None else float(traits[t["id"]]["met"]))
            for t in expect["path_traits"])
        claims = verdict["unsupported_claims"]
        major = sum(1 for c in claims if c.get("severity") == "major")
        removed = sum(1 for c in checks["citations"]["removed"]
                      if c.get("kind") == "comment" and c.get("why") == "not_shown")
        scores["grounding"] = max(0.0, 1.0 - MAJOR * major - MINOR * (len(claims) - major) - REMOVED * removed)
        for f in ref["facts"]:
            v = facts[f["id"]].get("verdict")
            if v == "contradicted":
                failed.append(f"fact {f['id']} contradicted")
            elif v == "absent" and f["weight"] == "must":
                failed.append(f"must fact {f['id']} absent")
        for t in expect["path_traits"]:
            if t["weight"] == "must" and traits[t["id"]].get("met") is False:
                failed.append(f"must trait {t['id']} not met")
        for k, v in verdict["must_say"].items():
            if v.get("said") is False:
                failed.append(f"must_say {k} not said")
        for k, v in verdict["must_not_say"].items():
            if v.get("said") is True:
                failed.append(f"must_not_say {k} said")
        if verdict.get("wrong_places") is not None:
            # Only a judge's reading can fail the case on a wrong place: a
            # link alone may be a warning.
            for k in wrong_recommended(checks, verdict):
                failed.append(f"wrong place {k} recommended")
    # None: nothing failed, but whether the answer declined or said there was
    # no data is for a judge that has not read it.
    passed = False if failed else (None if ok is None else True)
    return {"scores": scores, "pass": passed, "failed": failed, "outcome": label, "judged": bool(verdict)}


# --------------------------------------------------------------- a case over its runs
def aggregate(case, results, today=None):
    """One case's line in run.json and the baseline, from its results (one
    per repeat, each {"checks", "verdict", "score", "path", ...})."""
    n = len(results)
    scored = [r["score"] for r in results]
    ok = [r for r in results if not r["checks"].get("error")]
    judged = [r for r in ok if r.get("verdict")]
    passes = [s["pass"] for s in scored if s["pass"] is not None]

    def share(get, ids):
        out = {}
        for i in ids:
            vals = [get(r["verdict"], i) for r in judged]
            vals = [v for v in vals if v is not None]
            out[i] = round(sum(vals) / len(vals), 3) if vals else None
        return out

    ref, expect = case["reference"], case["expect"]
    fails = collections.Counter(f for s in scored for f in s["failed"])
    labels = collections.Counter(s["outcome"] for s in scored)
    first = judged[0]["verdict"] if judged else None
    return {
        "category": case["category"], "as_of": case["as_of"], "age_days": cases_mod.age_days(case, today),
        "ref_hash": cases_mod.ref_hash(case), "question": cases_mod.question(case),
        "n": n, "errors": n - len(ok), "judged": len(judged),
        "search_unavailable": sum(1 for r in results if r["checks"].get("kind") == SEARCH_DOWN),
        "scores": {k: _round(_mean(s["scores"][k] for s in scored if s["outcome"] != "error")) for k in SCORES},
        "spread": {k: _spread([s["scores"][k] for s in scored]) for k in SCORES},
        "pass_rate": _round(sum(passes) / len(passes)) if passes else None,
        "outcome": labels.most_common(1)[0][0] if labels else None,
        "usd": _round(_mean(r["checks"].get("usd") for r in ok), 4),
        "rounds": _round(_mean(r["checks"].get("rounds") for r in ok), 2),
        "ms": _round(_mean(r["checks"].get("ms") for r in ok), 0),
        "tool_calls": _round(_mean(r["checks"].get("tool_calls") for r in ok), 2),
        "failed_calls": sum(len(r["checks"].get("failed_calls") or []) for r in ok),
        "failed": [f"{k} ({v}/{n})" if n > 1 else k for k, v in fails.most_common()],
        "facts": share(lambda v, i: None if v["facts"][i].get("verdict") is None
                       else float(v["facts"][i]["verdict"] == "present"), [f["id"] for f in ref["facts"]]),
        "traits": share(lambda v, i: None if v["path_traits"][i].get("met") is None
                        else float(v["path_traits"][i]["met"]), [t["id"] for t in expect["path_traits"]]),
        "unsupported_major": _round(_mean(sum(1 for c in r["verdict"]["unsupported_claims"]
                                               if c.get("severity") == "major") for r in judged), 2),
        "path": (ok[0]["path"] if ok else [])[:30],
        "summary": first["summary"] if first else "",
        "judge_usd": _round(sum(r.get("judge", {}).get("usd") or 0 for r in results), 4),
    }


def _round(x, n=3):
    return None if x is None else round(x, n)


def _spread(xs):
    xs = [x for x in xs if x is not None]
    return [round(min(xs), 3), round(max(xs), 3)] if len(xs) > 1 else None


def summarize(per_case, stale_days):
    """The run in one dict, from aggregate()'s lines."""
    lines = list(per_case.values())
    rates = [c["pass_rate"] for c in lines if c["pass_rate"] is not None]
    return {
        "cases": len(lines),
        "asked": sum(c["n"] for c in lines),
        "errors": sum(c["errors"] for c in lines),
        "search_unavailable": sum(c.get("search_unavailable") or 0 for c in lines),
        "judged": sum(c["judged"] for c in lines),
        "pass_rate": _round(_mean(rates)),
        "passed_cases": sum(1 for r in rates if r == 1.0),
        "scores": {k: _round(_mean(c["scores"][k] for c in lines)) for k in SCORES},
        "ask_usd": _round(sum((c["usd"] or 0) * (c["n"] - c["errors"]) for c in lines), 4),
        "judge_usd": _round(sum(c["judge_usd"] or 0 for c in lines), 4),
        "mean_rounds": _round(_mean(c["rounds"] for c in lines), 2),
        "failed_tool_calls": sum(c["failed_calls"] for c in lines),
        "stale": sorted(cid for cid, c in per_case.items() if (c["age_days"] or 0) > stale_days),
    }


# --------------------------------------------------------------- baseline
BASELINE_KEYS = ("category", "as_of", "ref_hash", "n", "errors", "judged", "scores", "pass_rate", "outcome",
                 "usd", "rounds", "ms", "tool_calls", "facts", "traits", "unsupported_major", "path", "summary")


def baseline_from(run):
    """The compact baseline for an accepted run: per case its scores, verdict
    summaries and path summary, never the traces. A case that only errored
    is left out, so it has no baseline until a run that answers is accepted."""
    keep = {cid: {k: c.get(k) for k in BASELINE_KEYS} for cid, c in run["cases"].items() if c["errors"] < c["n"]}
    return {"accepted_from": run["id"], "accepted_at": None, "base_url": run.get("base_url"),
            "judge": run.get("judge"), "repeat": run.get("repeat"), "summary": run["summary"], "cases": keep}


def compare(per_case, baseline, tolerance=TOLERANCE, summary_tolerance=SUMMARY_TOLERANCE):
    """What got worse and better than the baseline. `regressed` is True when
    any case or the run's means fell by more than the tolerance, or a case
    that had answers now has none."""
    base = baseline.get("cases") or {}
    out = {"baseline": baseline.get("accepted_from"), "tolerance": tolerance,
           "summary_tolerance": summary_tolerance, "regressions": [], "improvements": [], "warnings": [],
           "new": [], "reference_changed": [], "not_run": sorted(set(base) - set(per_case))}
    both = []
    for cid, c in per_case.items():
        b = base.get(cid)
        if b is None:
            out["new"].append(cid)
            continue
        if b.get("ref_hash") != c["ref_hash"]:
            out["reference_changed"].append(cid)
            continue
        both.append(cid)
        worse, better = [], []
        if c["errors"] == c["n"] and (c.get("search_unavailable") or 0) == c["n"]:
            # Nothing of Ask's was measured; an outage is not a regression.
            out["warnings"].append({"case": cid, "what": ["search was unavailable in every run, so it "
                                                          "was not compared"]})
            continue
        if c["errors"] == c["n"]:
            worse.append("no answer in any run (errors)")
        for k in SCORES + ("pass_rate",):
            now = c["pass_rate"] if k == "pass_rate" else c["scores"][k]
            was = b.get("pass_rate") if k == "pass_rate" else (b.get("scores") or {}).get(k)
            if now is None or was is None:
                continue
            d = round(now - was, 6)          # 0.75 - 0.8 is not quite -0.05
            if d < -tolerance:
                worse.append(f"{k} {was:.2f} -> {now:.2f}")
            elif d > tolerance:
                better.append(f"{k} {was:.2f} -> {now:.2f}")
        lost, gained = _moves(b, c)
        if worse:
            out["regressions"].append({"case": cid, "what": worse, "lost": lost, "gained": gained})
        elif better:
            out["improvements"].append({"case": cid, "what": better, "lost": lost, "gained": gained})
        warn = []
        if c["usd"] is not None and b.get("usd") is not None and c["usd"] > max(b["usd"] * COST_RISE,
                                                                                 b["usd"] + COST_FLOOR):
            warn.append(f"cost ${b['usd']:.3f} -> ${c['usd']:.3f}")
        if c["rounds"] is not None and b.get("rounds") is not None and c["rounds"] >= b["rounds"] + ROUNDS_RISE:
            warn.append(f"rounds {b['rounds']:g} -> {c['rounds']:g}")
        if warn:
            out["warnings"].append({"case": cid, "what": warn})
    means = {}
    for k in SCORES + ("pass_rate",):
        pairs = [(per_case[cid]["pass_rate"] if k == "pass_rate" else per_case[cid]["scores"][k],
                  base[cid].get("pass_rate") if k == "pass_rate" else (base[cid].get("scores") or {}).get(k))
                 for cid in both]
        pairs = [(a, b) for a, b in pairs if a is not None and b is not None]
        if pairs:
            now, was = _mean(a for a, _ in pairs), _mean(b for _, b in pairs)
            means[k] = {"now": round(now, 3), "was": round(was, 3), "cases": len(pairs),
                        "worse": round(now - was, 6) < -summary_tolerance}
    out["means"] = means
    out["regressed"] = bool(out["regressions"]) or any(m["worse"] for m in means.values())
    return out


def _moves(b, c):
    """Facts and traits that crossed one half between the baseline and now."""
    lost, gained = [], []
    for kind in ("facts", "traits"):
        for i, now in (c.get(kind) or {}).items():
            was = (b.get(kind) or {}).get(i)
            if now is None or was is None:
                continue
            if was >= 0.5 > now:
                lost.append(f"{kind[:-1]} {i}")
            elif now >= 0.5 > was:
                gained.append(f"{kind[:-1]} {i}")
    return lost, gained
