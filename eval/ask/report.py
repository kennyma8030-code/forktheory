"""report.md: a run for a person to read.

It leads with what got worse against the baseline, because that is what a
change is checked for; then one table of every case; then each case on its
own: the question, its scores, what it missed, and the path it took beside
the reference path. A case run more than once shows the scores' mean and
every failure with how often it happened, and the details of its first
answered run.
"""

from eval.ask import score as score_mod


def _cell(x):
    return str(x).replace("|", "\\|").replace("\n", " ").strip()


def _num(x, fmt="{:.2f}"):
    return "-" if x is None else fmt.format(x)


def _pass(rate):
    if rate is None:
        return "?"
    return "yes" if rate == 1 else ("no" if rate == 0 else f"{rate:.0%}")


def _quote(text):
    return "\n".join("> " + line for line in (text or "").splitlines() or [""])


def render(run, results, cases_by_id):
    """The report for `run` (run.json's dict) with its `results` grouped by
    case id, each a list over repeats."""
    s, st = run["summary"], run["settings"]
    out = [f"# Ask eval run {run['id']}", ""]
    out.append(" · ".join([
        f"base {st.get('base_url')}",
        judge_line(st),
        f"{s['cases']} cases × {st.get('repeat', 1)}",
        f"{s['asked']} asked, {s['errors']} errors"
        + (f" ({s['search_unavailable']} search unavailable)" if s.get("search_unavailable") else ""),
        f"Ask ${s['ask_usd'] or 0:.2f}", f"judge ${s['judge_usd'] or 0:.2f}"]))
    out.append("")
    out.append(f"Passed {s['passed_cases']} of {s['cases']} cases · means: " + ", ".join(
        f"{k} {_num(s['scores'][k])}" for k in score_mod.SCORES) + f" · mean rounds {_num(s['mean_rounds'], '{:g}')}")
    out.append("")
    out += _comparison(run.get("comparison"))
    out += _warnings(run, results, st)
    out += _table(run)
    out.append("## Per case")
    out.append("")
    for cid, line in run["cases"].items():
        out += _case(cid, line, results.get(cid) or [], cases_by_id.get(cid))
    return "\n".join(out) + "\n"


def judge_line(settings):
    """Who judged the run's verdicts: the API at a model and effort, agents
    in a Claude Code session, or both when a run was judged in parts."""
    parts = []
    for j in settings.get("judges") or []:
        if j["by"] == "subagent":
            parts.append(f"{j['model'] or 'agent'} subagents ×{j['n']}")
        else:
            parts.append(f"{j['model']} ({j['effort']}) API ×{j['n']}")
    if parts:
        return "judge " + ", ".join(parts)
    return "not judged yet" if settings.get("judge") else "no judge"


def _comparison(c):
    out = ["## Against the baseline", ""]
    if c is None:
        return out + ["No baseline yet: accept a run with `python -m eval.ask.run accept <run>`.", ""]
    n = len(c["regressions"])
    out.append(f"Baseline: run {c['baseline']}. Tolerance {c['tolerance']} per case, "
               f"{c['summary_tolerance']} on the means.")
    out.append("")
    out.append(f"**{n} regression{'s' if n != 1 else ''}**" if n else "**No case regressed.**")
    out.append("")
    for r in c["regressions"]:
        out.append(f"- `{r['case']}`: {'; '.join(r['what'])}" + _moves(r))
    if c.get("means"):
        out.append("")
        out.append("Means over the cases in both: " + ", ".join(
            f"{k} {m['was']:.2f} -> {m['now']:.2f}" + (" **(worse)**" if m["worse"] else "")
            for k, m in c["means"].items()))
    if c["improvements"]:
        out += ["", "Better:"] + [f"- `{r['case']}`: {'; '.join(r['what'])}" + _moves(r) for r in c["improvements"]]
    if c["warnings"]:
        out += ["", "Costlier or longer (not counted as regressions):"]
        out += [f"- `{w['case']}`: {'; '.join(w['what'])}" for w in c["warnings"]]
    if c["new"]:
        out += ["", "New cases, not in the baseline: " + ", ".join(f"`{x}`" for x in c["new"])]
    if c["reference_changed"]:
        out += ["", "Reference changed since the baseline, not compared (re-accept to compare them again): "
                + ", ".join(f"`{x}`" for x in c["reference_changed"])]
    if c["not_run"]:
        out += ["", "In the baseline but not in this run: " + ", ".join(f"`{x}`" for x in c["not_run"])]
    return out + [""]


def _moves(r):
    bits = []
    if r.get("lost"):
        bits.append("lost " + ", ".join(r["lost"]))
    if r.get("gained"):
        bits.append("gained " + ", ".join(r["gained"]))
    return f" ({'; '.join(bits)})" if bits else ""


def _warnings(run, results, st):
    lines = []
    stale = run["summary"]["stale"]
    if stale:
        lines.append(f"- References older than {st.get('stale_days')} days (new comments may have changed the "
                     "right answer; rebuild them): " + ", ".join(
                         f"`{c}` ({run['cases'][c]['as_of']})" for c in stale))
    for cid, rs in results.items():
        for r in rs:
            if r["checks"].get("error"):
                lines.append(f"- `{cid}` run {r['rep']}: {r['checks']['error']}")
            if r.get("judge_error"):
                lines.append(f"- `{cid}` run {r['rep']}: judge: {r['judge_error']}")
    for note in st.get("stopped") or []:
        lines.append(f"- The run stopped early: {note}")
    return (["## Warnings", ""] + lines + [""]) if lines else []


def _table(run):
    out = ["## Cases", "", "| case | category | pass | outcome | facts | places | path | grounding | rounds | $ | s |",
           "|---|---|---|---|---|---|---|---|---|---|---|"]
    for cid, c in run["cases"].items():
        sc = c["scores"]
        out.append("| " + " | ".join(_cell(x) for x in [
            f"`{cid}`", c["category"], _pass(c["pass_rate"]), c["outcome"] or "-",
            _num(sc["facts"]), _num(sc["places"]), _num(sc["path"]), _num(sc["grounding"]),
            _num(c["rounds"], "{:g}"), _num(c["usd"], "{:.3f}"),
            _num(None if c["ms"] is None else c["ms"] / 1000, "{:.1f}")]) + " |")
    return out + [""]


def _case(cid, line, rs, case):
    out = [f"### {cid} ({line['category']})", ""]
    if case and len(case["messages"]) > 1:
        out += ["Follow-up to:", "", _quote(case["messages"][0]["content"]), ""]
    out += [_quote(line["question"]), ""]
    sc = line["scores"]
    bits = [f"pass {_pass(line['pass_rate'])}", f"outcome {line['outcome']}"
            + (f" (expected {case['expect']['outcome']})" if case else "")]
    for k in score_mod.SCORES:
        spread = line["spread"].get(k)
        bits.append(f"{k} {_num(sc[k])}" + (f" [{spread[0]:.2f}-{spread[1]:.2f}]" if spread else ""))
    bits += [f"{_num(line['rounds'], '{:g}')} rounds", f"${_num(line['usd'], '{:.3f}')}",
             f"{_num(None if line['ms'] is None else line['ms'] / 1000, '{:.1f}')} s"]
    if line["n"] > 1:
        bits.append(f"{line['n']} runs")
    out += [" · ".join(bits), ""]
    if line["age_days"] is not None:
        out += [f"Reference as of {line['as_of']} ({line['age_days']} days old).", ""]
    first = next((r for r in rs if not r["checks"].get("error")), None)
    if first and first.get("verdict"):
        out += [f"Judge: {first['verdict']['summary']}", ""]
    missed = _missed(line, first, case)
    if missed:
        out += ["**What it missed**", ""] + [f"- {m}" for m in missed] + [""]
    if first is None:
        return out
    out += ["**Path taken beside the reference path**", "", "| # | taken | reference |", "|---|---|---|"]
    ref_path = [f"{s['step']}. {s['did']} -> {s['found']}" for s in (case["reference"]["path"] if case else [])]
    taken = first["path"]
    for i in range(max(len(taken), len(ref_path))):
        out.append(f"| {i + 1} | {_cell(taken[i]) if i < len(taken) else ''} | "
                   f"{_cell(ref_path[i]) if i < len(ref_path) else ''} |")
    out.append("")
    if first.get("verdict") and first["verdict"].get("path_comparison"):
        out += [f"Judge on the path: {first['verdict']['path_comparison']}", ""]
    answer = (first.get("answer") or "").strip()
    out += ["<details><summary>Answer</summary>", "", answer or "(empty)", "", "</details>", ""]
    return out


def _missed(line, first, case):
    """What the answer lacked, in words: the failed musts across every run,
    then from the first answered run the details behind them."""
    out = ["**failed musts**: " + "; ".join(line["failed"])] if line["failed"] else []
    if first is None or case is None:
        return out
    ch, v = first["checks"], first.get("verdict")
    ref, expect = case["reference"], case["expect"]
    places = ch.get("places") or {}
    if places.get("good_missed"):
        out.append("good places not named: " + ", ".join(places["good_missed"]))
    judged_wrong = (v or {}).get("wrong_places")
    if judged_wrong is None:
        # No judge's word on them: what the markers show, and the names a
        # reader has to check.
        if places.get("wrong_named"):
            out.append("wrong places named: " + ", ".join(places["wrong_named"]))
        if places.get("wrong_in_text"):
            out.append("wrong places mentioned without a link (check whether recommended or ruled out): "
                       + ", ".join(places["wrong_in_text"]))
    else:
        for how, words in (("recommended", "wrong place recommended"),
                           ("ruled_out", "wrong place named only to rule it out (not counted)")):
            for k, w in sorted(judged_wrong.items()):
                if w.get("named_as") == how:
                    out.append(f"{words}: {k}" + (f" ({w['evidence']})" if w.get("evidence") else ""))
    if v:
        from eval.ask import judge as judge_mod
        say, not_say = judge_mod.say_ids(case)
        for f in ref["facts"]:
            fv = v["facts"][f["id"]]
            if fv.get("verdict") != "present":
                out.append(f"fact {f['id']} [{f['weight']}] {fv.get('verdict') or 'not ruled on'}: {f['claim']}"
                           + (f" ({fv.get('evidence')})" if fv.get("verdict") == "contradicted" else ""))
        for t in expect["path_traits"]:
            tv = v["path_traits"][t["id"]]
            if tv.get("met") is not True:
                out.append(f"trait {t['id']} [{t['weight']}] not met: {t['trait']} ({tv.get('evidence')})")
        for k, text in say.items():
            if v["must_say"][k].get("said") is not True:
                out.append(f"must_say {k} not said: {text}")
        for k, text in not_say.items():
            if v["must_not_say"][k].get("said") is not False:
                out.append(f"must_not_say {k} said: {text} ({v['must_not_say'][k].get('evidence')})")
        for c in v["unsupported_claims"]:
            out.append(f"unsupported ({c.get('severity')}): {c.get('claim')} ({c.get('why')})")
    for c in ch.get("failed_calls") or []:
        out.append(f"tool call {c['tool']} {c['status']}: {c['message']}")
    if ch.get("repeated_calls"):
        out.append("same call made twice: " + ", ".join(ch["repeated_calls"]))
    for c in (ch.get("citations") or {}).get("removed") or []:
        out.append(f"citation check removed {c['kind']} {c['id']} ({c['why']})")
    return out
