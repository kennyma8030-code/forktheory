"""The Ask eval's commands. Run from the repo root:

  python -m eval.ask.run validate                 check every case file
  python -m eval.ask.run run [options]            ask, judge, score, report, compare
  python -m eval.ask.run run --resume RUN         ask what a stopped run never asked
  python -m eval.ask.run judge RUN                judge saved answers that have no verdict (API)
  python -m eval.ask.run judge RUN --export       write a task file per answer for agents to judge
  python -m eval.ask.run judge RUN --import       file the verdicts the agents wrote
  python -m eval.ask.run compare RUN              rebuild a run's report and compare it
  python -m eval.ask.run accept RUN               make a run the baseline

RUN is a folder under eval/ask/runs/ (its name, or "latest"). See README.md.
Exit status: 0 fine, 1 a regression against the baseline (or invalid cases
for validate), 2 the command could not do its job (for judge --import:
a verdict was missing or invalid).
"""

import argparse
import collections
import datetime as dt
import shutil
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from eval.ask import cases as cases_mod  # noqa: E402
from eval.ask import checks as checks_mod  # noqa: E402
from eval.ask import client as client_mod  # noqa: E402
from eval.ask import judge as judge_mod  # noqa: E402
from eval.ask import report as report_mod  # noqa: E402
from eval.ask import score as score_mod  # noqa: E402
from eval.ask import tasks as tasks_mod  # noqa: E402

RUNS_DIR = os.path.join(HERE, "runs")
BASELINE = os.path.join(HERE, "baseline.json")
STALE_DAYS = 30
# What one API judge call is assumed to cost when the run's cost is estimated
# up front. Measured on 16 answers on 2026-12-05 at Opus 5.5, effort "high":
# $0.03 to $0.15, $0.11 on average. Measured costs replace it in the report.
JUDGE_GUESS = 0.15
# Questions in a row that end because search could not run (the embedding
# provider is down) before the run stops: one is a blip and is recorded as
# its case's error; this many is an outage.
SEARCH_DOWN_STOP = 3


def _write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        if isinstance(data, str):
            f.write(data)
        else:
            json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _read(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# --------------------------------------------------------------- validate
def cmd_validate(args, say=print, **_):
    folder = args.cases_dir
    found = cases_mod.load_all(folder)
    if args.files:
        want = {os.path.abspath(p) for p in args.files}
        found = [x for x in found if os.path.abspath(x[0]) in want]
    if not found:
        say(f"no case files in {folder}")
        return 1
    bad = 0
    for path, _, p in found:
        name = os.path.relpath(path, ROOT)
        if p.errors:
            bad += 1
            say(f"FAIL {name}")
        else:
            say(f"ok   {name}" + (f" ({len(p.warnings)} warning{'s' if len(p.warnings) != 1 else ''})"
                                   if p.warnings else ""))
        for e in p.errors:
            say(f"  error   {name}: {e}")
        for w in p.warnings:
            say(f"  warning {name}: {w}")
    say(f"{len(found) - bad} of {len(found)} case files valid")
    return 1 if bad else 0


# --------------------------------------------------------------- shared
def _cases(folder, say=print):
    """{id: case} for every case file that parses and passes, plus the
    problems of those that do not, which are printed."""
    good, broken = {}, {}
    for path, case, p in cases_mod.load_all(folder):
        if p.errors:
            broken[os.path.basename(path)] = p.errors
        elif case:
            good[case["id"]] = case
    return good, broken


def select(all_cases, ids=None, categories=None):
    """Cases named by id or in a named category, in file order; all when
    neither is given."""
    if not ids and not categories:
        return list(all_cases.values())
    ids, categories = set(ids or []), set(categories or [])
    return [c for cid, c in all_cases.items() if cid in ids or c["category"] in categories]


def _run_dir(name, runs_dir=RUNS_DIR):
    if name == "latest":
        found = sorted(d for d in glob.glob(os.path.join(runs_dir, "*")) if os.path.isdir(d))
        if not found:
            raise SystemExit("no runs yet in eval/ask/runs/")
        return found[-1]
    path = name if os.path.isdir(name) else os.path.join(runs_dir, name)
    if not os.path.isdir(path):
        raise SystemExit(f"no run folder {name!r}")
    return path


def _resp_path(run_dir, cid, rep):
    return os.path.join(run_dir, "responses", f"{cid}.{rep}.json")


def _verdict_path(run_dir, cid, rep):
    return os.path.join(run_dir, "verdicts", f"{cid}.{rep}.json")


def build(run_dir, cases_dir, baseline_path=BASELINE, tolerance=score_mod.TOLERANCE,
          summary_tolerance=score_mod.SUMMARY_TOLERANCE, today=None, say=print):
    """Rebuild run.json and report.md from the saved responses and verdicts,
    and compare with the baseline. No network: this is what compare runs,
    and what run and judge end with. Returns the run dict."""
    meta = _read(os.path.join(run_dir, "meta.json"))
    all_cases, _ = _cases(cases_dir)
    records = {}
    for path in sorted(glob.glob(os.path.join(run_dir, "responses", "*.json"))):
        rec = _read(path)
        records.setdefault(rec["case_id"], []).append(rec)
    order = [c for c in meta.get("order") or [] if c in records] + sorted(set(records) - set(meta.get("order") or []))
    resumes = _resumes(run_dir)
    # A resume that got further replaces the stop the run first ended on.
    notes = list((resumes[-1] if resumes else meta).get("stopped") or [])
    judges = collections.Counter()
    results, per_case = {}, {}
    for cid in order:
        case = all_cases.get(cid)
        if case is None:
            notes.append(f"{cid}: its case file is missing or invalid now, so it is left out")
            continue
        rs = []
        for rec in sorted(records[cid], key=lambda r: r["rep"]):
            ch = checks_mod.check(case, rec)
            vpath = _verdict_path(run_dir, cid, rec["rep"])
            saved = _read(vpath) if os.path.exists(vpath) else {}
            verdict = saved.get("verdict")
            if verdict:
                j = saved.get("judge") or {}
                judges[(j.get("judged_by") or "api", j.get("model"), j.get("effort"))] += 1
            body = rec.get("body") or {}
            rs.append({"case_id": cid, "rep": rec["rep"], "status": rec.get("status"), "error": rec.get("error"),
                       "seconds": rec.get("seconds"), "checks": ch, "verdict": verdict,
                       "judge": saved.get("judge") or {}, "judge_error": saved.get("error"),
                       "score": score_mod.score(case, ch, verdict),
                       "path": checks_mod.path_taken(body) if not ch.get("error") else [],
                       "answer": body.get("answer")})
        results[cid] = rs
        per_case[cid] = score_mod.aggregate(case, rs, today)
    stale_days = meta.get("stale_days", STALE_DAYS)
    settings = dict(meta, stopped=notes, resumes=resumes,
                    judges=[{"by": by, "model": m, "effort": e, "n": n} for (by, m, e), n in judges.most_common()])
    run = {"id": os.path.basename(run_dir), "settings": settings,
           "summary": score_mod.summarize(per_case, stale_days), "comparison": None, "cases": per_case,
           "results": [r for rs in results.values() for r in rs]}
    if baseline_path and os.path.exists(baseline_path):
        run["comparison"] = score_mod.compare(per_case, _read(baseline_path), tolerance, summary_tolerance)
    _write(os.path.join(run_dir, "run.json"), run)
    _write(os.path.join(run_dir, "report.md"), report_mod.render(run, results, all_cases))
    return run


def _print_outcome(run, run_dir, say=print):
    s = run["summary"]
    down = s.get("search_unavailable") or 0
    say(f"\n{s['cases']} cases, {s['asked']} asked, {s['errors']} errors"
        + (f" ({down} search unavailable)" if down else "") + f", passed {s['passed_cases']}; "
        + ", ".join(f"{k} {'-' if v is None else f'{v:.2f}'}" for k, v in s["scores"].items())
        + f"; Ask ${s['ask_usd'] or 0:.2f}, judge ${s['judge_usd'] or 0:.2f}")
    for cid in s["stale"]:
        say(f"stale reference: {cid} (as_of {run['cases'][cid]['as_of']})")
    c = run.get("comparison")
    if c is None:
        say("no baseline to compare with")
    else:
        for r in c["regressions"]:
            say(f"REGRESSION {r['case']}: {'; '.join(r['what'])}")
        for k, m in (c.get("means") or {}).items():
            if m["worse"]:
                say(f"REGRESSION mean {k}: {m['was']:.2f} -> {m['now']:.2f}")
        if not c["regressed"]:
            say(f"no regression against the baseline (run {c['baseline']})")
    say(f"report: {os.path.relpath(os.path.join(run_dir, 'report.md'), ROOT)}")
    return 1 if c and c["regressed"] else 0


# --------------------------------------------------------------- run
def _judge_settings(args):
    return {"model": args.judge_model, "effort": args.judge_effort}


def _judge_one(case, body, cl, settings):
    """{"verdict", "judge"} or {"error", "judge"} for one answer."""
    try:
        verdict, meta = judge_mod.judge(case, body, cl, settings["model"], settings["effort"])
        return {"verdict": verdict, "judge": meta}
    except judge_mod.JudgeError as e:
        return {"error": str(e), "judge": {"model": settings["model"]}}


def _judge_client(judge_client, say):
    """The judge's API client, or None (said) when there is no key."""
    if judge_client is not None:
        return judge_client
    api_key = judge_mod.key()
    if not api_key:
        say("no judge key: set ASK_EVAL_ANTHROPIC_API_KEY (or ASK_ANTHROPIC_API_KEY), or pass --no-judge "
            "and judge with agents (judge RUN --export)")
        return None
    return judge_mod.client(api_key)


def _not_run(stop):
    return {"status": None, "body": None, "seconds": 0, "error": f"not run: {stop}", "waited": 0, "attempts": 0}


def _unasked(rec):
    """Whether a saved record stands for a question never asked (a stopped
    run's placeholder), which a resume asks without being told to."""
    return (rec.get("error") or "").startswith("not run")


def _ask_all(todo, run_dir, args, base, cl, judge_settings, say, post, kw):
    """Ask each (case, rep) of `todo` into run_dir, judging each answer when
    `cl` is given. Returns the sentence the asking stopped on, or None."""
    pacer = client_mod.Pacer(args.per_minute, args.per_hour, say=say, **kw)
    spent, stop, down = 0.0, None, 0
    for i, (case, rep) in enumerate(todo):
        cid = case["id"]
        if stop is None and args.budget is not None and spent >= args.budget:
            stop = f"the run's budget of ${args.budget:.2f} is spent (${spent:.2f})"
        if stop is not None:
            rec = _not_run(stop)
        else:
            say(f"[{i + 1}/{len(todo)}] {cid}" + (f" run {rep}" if rep > 1 or args.repeat > 1 else ""))
            try:
                rec = client_mod.ask(base, case, pacer, post=post, say=say, **kw)
            except client_mod.Stop as e:
                stop = str(e)
                say(f"  stopping: {stop}")
                rec = _not_run(stop)
        rec = dict(rec, case_id=cid, rep=rep, asked_at=dt.datetime.now().isoformat(timespec="seconds"),
                   request={"subreddit": case["city"], "messages": case["messages"]})
        path = _resp_path(run_dir, cid, rep)
        if os.path.exists(path):
            # Asked again by a resume: the record it replaces is kept aside,
            # and a placeholder never replaces what is there.
            if _unasked(rec):
                continue
            stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            os.makedirs(os.path.join(run_dir, "replaced"), exist_ok=True)
            shutil.copy2(path, os.path.join(run_dir, "replaced", f"{cid}.{rep}.{stamp}.json"))
        _write(path, rec)
        if rec.get("error_kind") == client_mod.SEARCH_DOWN:
            # Paid for, never judged. One may be a blip; several in a row
            # mean embeddings are down, and every answer after them would
            # measure the outage, not Ask.
            spent += ((rec["body"] or {}).get("usage") or {}).get("usd") or 0.0
            down += 1
            say(f"  error: {rec['error']}")
            if down >= SEARCH_DOWN_STOP and stop is None:
                stop = (f"search was unavailable for {down} questions in a row (the embedding provider "
                        "is failing); a run taken now would measure the outage, not Ask")
                say(f"  stopping: {stop}")
            continue
        if not _unasked(rec):
            down = 0
        if rec.get("error"):
            if not _unasked(rec):
                say(f"  error: {rec['error']}")
            continue
        usd = ((rec["body"] or {}).get("usage") or {}).get("usd") or 0.0
        spent += usd
        line = f"  answered in {rec['seconds']:.0f} s, ${usd:.3f}"
        if cl is not None:
            saved = _judge_one(case, rec["body"], cl, judge_settings)
            _write(_verdict_path(run_dir, cid, rep), saved)
            spent += saved["judge"].get("usd") or 0.0
            line += "; judge: " + (f"error: {saved['error']}" if "error" in saved
                                    else f"${saved['judge'].get('usd') or 0:.3f}")
        say(line)
    return stop


def _plan(head, todo, base, args, judged, say):
    n = len(todo)
    upper = sum(c["expect"]["max_usd"] for c, _ in todo)
    say(f"{head} to {base}; Ask spends at most about "
        f"${upper:.2f}" + (f", the API judge about ${n * JUDGE_GUESS:.2f} more" if judged
                           else ", no judge (judge later: judge RUN --export, or judge RUN)")
        + f". At {args.per_minute}/min and {args.per_hour}/hour this takes at least "
        f"{_minutes(n, args.per_minute, args.per_hour):.0f} min.")


def cmd_run(args, say=print, post=None, judge_client=None, sleep=None, clock=None, today=None, **_):
    if args.resume:
        return cmd_resume(args, say, post, judge_client, sleep, clock, today)
    if args.retry_errors:
        say("--retry-errors goes with --resume RUN")
        return 2
    all_cases, broken = _cases(args.cases_dir)
    chosen = select(all_cases, args.case, args.category)
    asked_for = set(args.case or [])
    missing = sorted(asked_for - set(all_cases))
    if missing:
        for cid in missing:
            errs = broken.get(f"{cid}.json")
            say(f"case {cid}: " + ("; ".join(errs) if errs else "no such case file"))
        return 2
    if broken and not (args.case or args.category):
        say(f"skipping {len(broken)} invalid case file(s): {', '.join(sorted(broken))} "
            "(python -m eval.ask.run validate says why)")
    if not chosen:
        say("no cases selected")
        return 2
    base = args.base or client_mod.DEFAULT_BASE
    judged = not args.no_judge
    todo = [(c, rep) for c in chosen for rep in range(1, args.repeat + 1)]
    _plan(f"{len(chosen)} cases × {args.repeat} = {len(todo)} questions", todo, base, args, judged, say)
    if args.dry_run:
        for c in chosen:
            say(f"  {c['id']} ({c['category']}): {cases_mod.question(c)[:100]}")
        return 0
    cl = _judge_client(judge_client, say) if judged else None
    if judged and cl is None:
        return 2
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    run_dir = os.path.join(args.runs_dir, stamp)
    n_dir = 1
    while os.path.exists(run_dir):           # two runs started in one second
        n_dir += 1
        run_dir = os.path.join(args.runs_dir, f"{stamp}-{n_dir}")
    meta = {"started": dt.datetime.now().isoformat(timespec="seconds"), "base_url": base,
            "judge": _judge_settings(args) if judged else None, "repeat": args.repeat,
            "selection": {"case": args.case or [], "category": args.category or []},
            "order": [c["id"] for c in chosen], "stale_days": args.stale_days, "stopped": []}
    _write(os.path.join(run_dir, "meta.json"), meta)
    kw = {k: v for k, v in (("sleep", sleep), ("clock", clock)) if v is not None}
    stop = _ask_all(todo, run_dir, args, base, cl, meta["judge"], say, post, kw)
    if stop:
        meta["stopped"] = [stop]
    meta["finished"] = dt.datetime.now().isoformat(timespec="seconds")
    _write(os.path.join(run_dir, "meta.json"), meta)
    run = build(run_dir, args.cases_dir, args.baseline, args.tolerance, args.summary_tolerance, today, say)
    return _print_outcome(run, run_dir, say)


def _resumes(run_dir):
    path = os.path.join(run_dir, "resumes.json")
    return _read(path) if os.path.exists(path) else []


def cmd_resume(args, say, post, judge_client, sleep, clock, today):
    """Ask, into an existing run, every question it has no response for (and
    with --retry-errors those whose response is an error), keeping the rest.
    Its meta.json is left as it is; each resume is added to resumes.json."""
    run_dir = _run_dir(args.resume, args.runs_dir)
    meta = _read(os.path.join(run_dir, "meta.json"))
    all_cases, _ = _cases(args.cases_dir)
    order = meta.get("order") or []
    for cid in order:
        if cid not in all_cases:
            say(f"skipping {cid}: its case file is missing or invalid now")
    wanted = select({cid: all_cases[cid] for cid in order if cid in all_cases}, args.case, args.category)
    repeat = meta.get("repeat", 1)
    todo, retried = [], 0
    for case in wanted:
        for rep in range(1, repeat + 1):
            path = _resp_path(run_dir, case["id"], rep)
            rec = _read(path) if os.path.exists(path) else None
            if rec is None or _unasked(rec):
                todo.append((case, rep))
            elif rec.get("error") and args.retry_errors:
                todo.append((case, rep))
                retried += 1
    base = args.base or meta.get("base_url") or client_mod.DEFAULT_BASE
    judged = not args.no_judge
    if not todo:
        say(f"nothing left to ask in run {os.path.basename(run_dir)}"
            + ("" if args.retry_errors else " (errors are asked again only with --retry-errors)"))
    else:
        _plan(f"{len(todo)} questions left in run {os.path.basename(run_dir)}", todo, base, args, judged, say)
        if retried:
            say(f"{retried} of them ended in an error before and are asked again")
        if args.dry_run:
            for c, rep in todo:
                say(f"  {c['id']} run {rep}")
            return 0
        cl = _judge_client(judge_client, say) if judged else None
        if judged and cl is None:
            return 2
        started = dt.datetime.now().isoformat(timespec="seconds")
        settings = _judge_settings(args) if judged else None
        kw = {k: v for k, v in (("sleep", sleep), ("clock", clock)) if v is not None}
        stop = _ask_all(todo, run_dir, args, base, cl, settings, say, post, kw)
        _write(os.path.join(run_dir, "resumes.json"), _resumes(run_dir) + [{
            "started": started, "finished": dt.datetime.now().isoformat(timespec="seconds"), "base_url": base,
            "asked": len(todo), "retry_errors": bool(args.retry_errors), "judge": settings,
            "stopped": [stop] if stop else []}])
    run = build(run_dir, args.cases_dir, args.baseline, args.tolerance, args.summary_tolerance, today, say)
    return _print_outcome(run, run_dir, say)


def _minutes(n, per_minute, per_hour):
    """The least time n questions take at these limits, ignoring how long
    each takes to answer."""
    if n <= per_hour:
        return max(0, (n - 1) // per_minute)
    return (n - 1) // per_hour * 60


# --------------------------------------------------------------- judge, compare, accept
def _to_judge(run_dir, all_cases, args):
    """[(case, record, again)] for the answers to judge: those with no verdict
    yet (an API call that failed leaves none), every one with --again, only
    the named cases with --case. Errors and search outages are never judged."""
    out = []
    for path in sorted(glob.glob(os.path.join(run_dir, "responses", "*.json"))):
        rec = _read(path)
        cid, rep = rec["case_id"], rec["rep"]
        if args.case and cid not in args.case:
            continue
        case = all_cases.get(cid)
        if case is None or rec.get("error") or rec.get("status") != 200:
            continue
        vpath = _verdict_path(run_dir, cid, rep)
        judged = os.path.exists(vpath) and "verdict" in _read(vpath)
        if judged and not args.again:
            continue
        out.append((case, rec, judged))
    return out


def cmd_judge(args, say=print, judge_client=None, today=None, **_):
    run_dir = _run_dir(args.run, args.runs_dir)
    all_cases, _ = _cases(args.cases_dir)
    if args.export is not None:
        return cmd_export(args, run_dir, all_cases, say)
    if args.import_ is not None:
        return cmd_import(args, run_dir, all_cases, say, today)
    todo = _to_judge(run_dir, all_cases, args)
    cl = _judge_client(judge_client, say) if todo else None
    if todo and cl is None:
        return 2
    settings = _judge_settings(args)
    for case, rec, _ in todo:
        say(f"judging {case['id']} run {rec['rep']}")
        saved = _judge_one(case, rec["body"], cl, settings)
        _write(_verdict_path(run_dir, case["id"], rec["rep"]), saved)
        if "error" in saved:
            say(f"  judge error: {saved['error']}")
    say(f"judged {len(todo)} answer(s)")
    run = build(run_dir, args.cases_dir, args.baseline, args.tolerance, args.summary_tolerance, today, say)
    return _print_outcome(run, run_dir, say)


def _task_dir(run_dir, given):
    return os.path.abspath(given or os.path.join(run_dir, tasks_mod.TASK_DIR))


def cmd_export(args, run_dir, all_cases, say):
    """One task file per answer to judge, for agents in a Claude Code session."""
    out_dir = _task_dir(run_dir, args.export)
    todo = _to_judge(run_dir, all_cases, args)
    if not todo:
        say("no answers to judge (every answer has a verdict; --again exports them all)")
        return 0
    entries = tasks_mod.export(run_dir, out_dir, todo, args.judge_model)
    say(f"{len(entries)} judge task(s) in {out_dir}; manifest: {os.path.join(out_dir, tasks_mod.MANIFEST)}")
    for e in entries:
        say(f"  {e['task']}" + ("  (a verdict is already written there)" if e["already_written"] else ""))
    say(f"Give each task file to one {args.judge_model} agent: it writes only the verdict JSON to the path the "
        f"file names. Then: python -m eval.ask.run judge {os.path.basename(run_dir)} --import"
        + (f" {args.export}" if args.export else ""))
    return 0


def cmd_import(args, run_dir, all_cases, say, today):
    """File the verdicts agents wrote for exported tasks; exit 2 when any is
    missing or invalid (those stay unjudged)."""
    out_dir = _task_dir(run_dir, args.import_)
    mpath = os.path.join(out_dir, tasks_mod.MANIFEST)
    if not os.path.exists(mpath):
        say(f"no {tasks_mod.MANIFEST} in {out_dir}: export the tasks first (judge RUN --export)")
        return 2
    manifest = _read(mpath)
    filed, bad, skipped = 0, 0, 0
    for e in manifest["tasks"]:
        cid, rep = e["case_id"], e["rep"]
        if args.case and cid not in args.case:
            continue
        where = os.path.relpath(e["verdict"], ROOT) if e["verdict"].startswith(ROOT) else e["verdict"]
        case = all_cases.get(cid)
        rpath = _resp_path(run_dir, cid, rep)
        vpath = _verdict_path(run_dir, cid, rep)
        problem = None
        if case is None:
            problem = "its case file is missing or invalid now"
        elif not os.path.exists(rpath) or tasks_mod.answer_hash(_read(rpath)) != e["answer"]:
            problem = "the answer was asked again after the task was exported; export it again"
        if problem is None:
            raw, problem = tasks_mod.read_verdict(e["verdict"])
        if problem:
            bad += 1
            say(f"INVALID {where}: {problem}")
            continue
        if os.path.exists(vpath) and "verdict" in _read(vpath) and not e.get("replace"):
            skipped += 1
            say(f"skipped {where}: {cid} run {rep} already has a verdict (export with --again to replace it)")
            continue
        verdict = judge_mod.normalize(case, raw)
        _write(vpath, {"verdict": verdict, "judge": {
            "judged_by": "subagent", "model": manifest.get("model"), "effort": None, "usd": 0.0,
            "task": e["task"], "imported_at": dt.datetime.now().isoformat(timespec="seconds")}})
        filed += 1
        gaps = tasks_mod.unruled(verdict)
        notes = [f"{gaps} item(s) not ruled on, scored as unknown"] if gaps else []
        if verdict.get("wrong_places") is None and (case["reference"].get("places") or {}).get("wrong"):
            # The schema lets it through so that verdicts written before the
            # field existed still import; say so, since every linked wrong
            # place then counts against the answer.
            notes.append("no wrong_places, so every linked wrong place counts")
        say(f"ok      {where}" + (f" ({'; '.join(notes)})" if notes else ""))
    say(f"filed {filed} verdict(s); {bad} missing or invalid" + (f"; {skipped} skipped" if skipped else ""))
    run = build(run_dir, args.cases_dir, args.baseline, args.tolerance, args.summary_tolerance, today, say)
    code = _print_outcome(run, run_dir, say)
    return 2 if bad else code


def cmd_compare(args, say=print, today=None, **_):
    run_dir = _run_dir(args.run, args.runs_dir)
    run = build(run_dir, args.cases_dir, args.baseline, args.tolerance, args.summary_tolerance, today, say)
    return _print_outcome(run, run_dir, say)


def cmd_accept(args, say=print, today=None, **_):
    run_dir = _run_dir(args.run, args.runs_dir)
    # Rebuilt first, so the baseline holds what the current case files say.
    run = build(run_dir, args.cases_dir, None, today=today, say=say)
    s = run["summary"]
    problems = []
    down = s.get("search_unavailable") or 0
    if s["errors"] - down:
        problems.append(f"{s['errors'] - down} question(s) ended in an error and will have no baseline")
    if down:
        problems.append(f"{down} question(s) ended because search was unavailable: a baseline taken while "
                        "embeddings are down is not one to compare with; run them again")
    if s["judged"] < s["asked"] - s["errors"]:
        problems.append("not every answer was judged, so facts, path and grounding have no baseline")
    for p in problems:
        say(f"warning: {p}")
    if problems and not args.force:
        say("not accepted; pass --force to accept it anyway")
        return 2
    base = score_mod.baseline_from(run)
    base["accepted_at"] = dt.datetime.now().isoformat(timespec="seconds")
    _write(args.baseline, base)
    say(f"baseline is now run {run['id']} ({len(base['cases'])} cases): {os.path.relpath(args.baseline, ROOT)}")
    return 0


# --------------------------------------------------------------- arguments
def parser():
    p = argparse.ArgumentParser(prog="python -m eval.ask.run", description="Ask mode's evaluation harness.")
    p.add_argument("--cases-dir", default=cases_mod.CASES_DIR, help=argparse.SUPPRESS)
    p.add_argument("--runs-dir", default=RUNS_DIR, help=argparse.SUPPRESS)
    p.add_argument("--baseline", default=BASELINE, help="baseline file (default eval/ask/baseline.json)")
    sub = p.add_subparsers(dest="command", required=True)

    v = sub.add_parser("validate", help="check case files against the contract")
    v.add_argument("files", nargs="*", help="only these files (default: every file in eval/ask/cases/)")

    def compare_opts(x):
        x.add_argument("--tolerance", type=float, default=score_mod.TOLERANCE,
                       help="a case regresses when a score or its pass rate falls by more than this (default 0.15)")
        x.add_argument("--summary-tolerance", type=float, default=score_mod.SUMMARY_TOLERANCE,
                       help="the run regresses when a mean over its cases falls by more than this (default 0.05)")

    def judge_opts(x):
        x.add_argument("--judge-model", default=judge_mod.MODEL, help=f"default {judge_mod.MODEL}")
        x.add_argument("--judge-effort", default=judge_mod.EFFORT, choices=("low", "medium", "high", "xhigh", "max"),
                       help=f"default {judge_mod.EFFORT}")

    r = sub.add_parser("run", help="ask every selected case, judge, score, report and compare")
    r.add_argument("--case", action="append", help="a case id (repeatable)")
    r.add_argument("--category", action="append", choices=cases_mod.CATEGORIES, help="a category (repeatable)")
    r.add_argument("--repeat", type=int, default=1, help="ask each case this many times (default 1)")
    r.add_argument("--no-judge", action="store_true",
                   help="mechanical checks only; judge later with agents (judge RUN --export) or the API (judge RUN)")
    r.add_argument("--resume", metavar="RUN",
                   help="ask, into this run's folder, the cases and repeats it has no response for")
    r.add_argument("--retry-errors", action="store_true", help="with --resume: ask again those that ended in an error")
    r.add_argument("--base", help=f"server (default {client_mod.DEFAULT_BASE}; with --resume, the run's own)")
    r.add_argument("--per-minute", type=int, default=client_mod.PER_MINUTE, help="the server's ASK_RATE_PER_MIN")
    r.add_argument("--per-hour", type=int, default=client_mod.PER_HOUR, help="the server's ASK_RATE_PER_HOUR")
    r.add_argument("--budget", type=float, help="stop asking once Ask and the judge have spent this many dollars")
    r.add_argument("--stale-days", type=int, default=STALE_DAYS,
                   help=f"warn about references older than this (default {STALE_DAYS})")
    r.add_argument("--dry-run", action="store_true", help="list the cases and the cost bound, ask nothing")
    judge_opts(r)
    compare_opts(r)

    j = sub.add_parser("judge", help="judge a run's answers that have no verdict yet")
    j.add_argument("run", help="run folder name, or latest")
    how = j.add_mutually_exclusive_group()
    how.add_argument("--export", nargs="?", const="", metavar="DIR",
                     help=f"write a task file per answer for agents instead (default RUN/{tasks_mod.TASK_DIR}/)")
    how.add_argument("--import", dest="import_", nargs="?", const="", metavar="DIR",
                     help="file the verdicts agents wrote for exported tasks")
    j.add_argument("--case", action="append", help="only this case id (repeatable)")
    j.add_argument("--again", action="store_true", help="judge answers that already have a verdict too")
    judge_opts(j)
    compare_opts(j)

    c = sub.add_parser("compare", help="rebuild a run's report from its saved files and compare with the baseline")
    c.add_argument("run", help="run folder name, or latest")
    compare_opts(c)

    a = sub.add_parser("accept", help="make a run the baseline")
    a.add_argument("run", help="run folder name, or latest")
    a.add_argument("--force", action="store_true", help="accept a run with errors or unjudged answers")
    return p


def main(argv=None, say=print, **deps):
    """The commands. `deps` stand in for the network in tests: post (the
    endpoint), judge_client, sleep, clock, and today for the stale check."""
    # A question or answer may hold characters a Windows console's code page
    # lacks; a progress line is not worth a crash.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    args = parser().parse_args(argv)
    if getattr(args, "repeat", 1) < 1:
        raise SystemExit("--repeat must be at least 1")
    return {"validate": cmd_validate, "run": cmd_run, "judge": cmd_judge, "compare": cmd_compare,
            "accept": cmd_accept}[args.command](args, say=say, **deps)


if __name__ == "__main__":
    sys.exit(main())
