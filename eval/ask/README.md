# Ask eval

Re-runs a fixed set of questions through Ask mode (`POST /api/ask`) and
compares each answer with a reference: the answer a careful analyst with
full database access would give, and the path they took to get it. Run it
before and after any change to Ask's prompt, tools, model or limits.

The case format is the shared contract (one JSON file per case in `cases/`).
This folder holds the harness that loads, runs, judges, reports and
compares them.

| file | what it does |
|---|---|
| `cases.py` | loads case files and checks them against the contract |
| `client.py` | posts a case to the endpoint, paced to its rate limits |
| `checks.py` | what can be checked from the response alone |
| `judge.py` | the judge's instructions, input and verdict schema; the API judge's call |
| `tasks.py` | judge task files for subagents, and checking the verdicts they write |
| `score.py` | per-case scores, the run summary, the baseline comparison |
| `report.py` | `report.md` |
| `run.py` | the commands |

## It costs money

Every question is a real, paid run of Ask's model: up to `max_usd` per case
(the server's `ASK_MAX_USD`, $0.25 by default; most questions spend $0.01 to
$0.05). A 24-case run costs Ask about $0.50 to $1; `--repeat 3` triples it.
`run --dry-run` prints the case list and the upper bound without asking
anything, and `--budget` stops a run once it has spent a given amount.

The judge reads each answer against its reference and trace. There are two
ways to run it, with the same instructions, the same input and the same
verdict schema:

- **Subagents (the default)**: inside a Claude Code session, one Claude Opus
  5.5 agent per answer, working from a task file the harness writes. No API
  bill: it is paid for by the session's plan, like any other agent the
  session starts, and each task is one agent reading about 30,000 characters.
- **The API judge**: outside a Claude Code session, one Messages API call per
  answer, Claude Opus 5.5 at effort "high", paid per token from
  `ASK_EVAL_ANTHROPIC_API_KEY` (else `ASK_ANTHROPIC_API_KEY`). Measured on 16
  answers: $0.03 to $0.15 each, $0.11 on average, so about $2.50 for 24 cases.

The server's daily cap (`ASK_DAILY_USD`, $5 by default) applies to the eval
too. A local server running read-only cannot write `ask_log`, so its cap is
its own and starts at zero on a restart; raise it for a large run.
One caller may spend only part of it (`ASK_CALLER_DAILY_USD`, $1 by default).
The harness is one caller and reaches that first, so raise both together.

## Running it

Start the app the usual way (CLAUDE.md: read-only against production, from
the backend worktree) with `ASK_ANTHROPIC_API_KEY` set. Then, from the repo
root, in a Claude Code session:

    python -m eval.ask.run validate
    python -m eval.ask.run run --no-judge                # ask every case; prints the run's folder
    python -m eval.ask.run judge latest --export         # one task file per answer, listed
    # start one Opus 5.5 agent per task file (see "Judging with subagents")
    python -m eval.ask.run judge latest --import         # file the verdicts, rebuild the report, compare

Outside a Claude Code session, let the API judge each answer as it comes:

    export ASK_EVAL_ANTHROPIC_API_KEY=...
    python -m eval.ask.run run

`run` options:

- `--case ID`, `--category CAT` (each repeatable): run only these. A case is
  run when it is named or its category is.
- `--repeat N`: ask each case N times. Answers vary run to run; scores are
  averaged and the pass becomes a pass rate. Use 3 before accepting a
  baseline or trusting a small difference.
- `--no-judge`: ask and check only; judge afterwards with `judge RUN --export`
  (subagents) or `judge RUN` (the API).
- `--resume RUN`: ask, into that run's folder, every case and repeat it has
  no response for, keeping everything already there; for a run that was
  stopped or interrupted. With `--retry-errors`, questions whose saved
  response is an error (a 502, a timeout, search unavailable) are asked
  again too, and the record each replaces is kept in `replaced/`. The same
  pacing and stop rules apply, it takes `--no-judge` and the API judge alike,
  its server is the run's own unless `--base` is given, and the run's
  `meta.json` is left as it is (each resume is added to `resumes.json`).
- `--base URL`: the server (default `http://127.0.0.1:8000`).
- `--per-minute`, `--per-hour`: the server's limits (`ASK_RATE_PER_MIN` 4,
  `ASK_RATE_PER_HOUR` 30). The harness asks one question at a time and
  waits for a free slot rather than being refused; at the defaults 30
  questions take an hour. Start the local server with higher limits and
  pass the same numbers to go faster.
- `--judge-model`, `--judge-effort`: the API judge's, default
  `claude-opus-5-5`, `high`.
- `--budget USD`, `--stale-days N`, `--tolerance`, `--summary-tolerance`,
  `--dry-run`.

A refused request (429) is waited out (`Retry-After`) and asked again. A
case that errors (a 502, a timeout, an answer that never came) is recorded
as an error and the run goes on. Three things stop the run, because every
later case would fail the same way: the server cannot be reached, Ask is
not available (503), or the daily budget is spent. The cases not asked are
recorded as "not run" with the reason.

A question can also end because search could not run: it asked for meaning
or thread queries and the embedding provider timed out, failed or refused
the key. Ask then answers nothing; the response is a 200 with outcome
`search_unavailable` and a sentence to try again. That case is recorded as
an error of its own kind ("search unavailable: " and the reason from the
trace), with no scores, no pass either way and no judge call, and a case
whose every run ended so is not compared with the baseline. One such case
does not stop the run; three in a row do, since every answer after them
would measure the outage rather than Ask, and `accept` warns about any.

The other commands:

    python -m eval.ask.run judge RUN --export [DIR]          # task files for subagents (default RUN/judge_tasks/)
    python -m eval.ask.run judge RUN --import [DIR]          # file the verdicts they wrote
    python -m eval.ask.run judge RUN                         # judge through the API instead
    python -m eval.ask.run compare RUN                       # rebuild run.json and report.md, compare
    python -m eval.ask.run accept RUN [--force]              # make RUN the baseline

`judge` (all three forms) takes the answers that have no verdict yet: `--case
ID` narrows that, `--again` takes the judged ones too. Errors and search
outages are never judged.

`RUN` is a folder name under `runs/`, or `latest`. `compare` makes no
network calls: it rebuilds everything from the saved responses and
verdicts, so it is also how to see a run against a newer baseline, or after
a reference was corrected.

Exit status: 0 fine; 1 a regression against the baseline (so `run` and
`compare` can gate a change), or invalid case files for `validate`; 2 the
command could not do its job (no judge key, unknown case, nothing selected),
or for `judge --import`, a verdict was missing or invalid.

## Judging with subagents

`judge RUN --export` writes, for each answer to judge, one Markdown file
`<case>.<n>.md` in `RUN/judge_tasks/` (or the DIR given), and a
`manifest.json` listing them. A task file is self-contained, for an agent
that knows nothing else:

1. what it is for, that it must judge only from the file (no other files,
   commands, queries or web), and the one path it must write its verdict
   to, `<case>.<n>.verdict.json` beside the task, as one JSON object and
   nothing else;
2. `## Instructions`: the API judge's system prompt, word for word;
3. `## The case and the answer`: the API judge's message, word for word
   (the question, the reference, the path traits, the answer, the cited
   comments, the trace);
4. `## Verdict schema`: the JSON Schema the verdict must match.

`manifest.json` holds the run, the model the tasks were written for, and per
task its case, repeat, `task` and `verdict` paths, and a fingerprint of the
answer. The session that runs the eval reads it and starts one agent per
task, for example with the prompt "Read <task> and do what it says", on
Claude Opus 5.5. Agents can run in parallel: each writes only its own file.

`judge RUN --import` then reads each verdict file, checks it against the
schema (a single Markdown code fence around the JSON is forgiven), passes it
through the same normalising as an API verdict, and saves it in `verdicts/`
marked `judged_by: "subagent"` at no cost. It names every verdict that is
missing, is not JSON, breaks the schema, or belongs to an answer asked again
since the export, leaves those unjudged, and exits 2; import again once they
are written. An answer that already has a verdict is replaced only when it
was exported with `--again`. The report's header says who judged: the API at
which model and effort, subagents, or both.

A subagent judges without the API judge's settings: the effort it thinks at
is the session's, not "high", and a run judged partly each way mixes two
judges. Keep one way per baseline, and say which in the commit that accepts it.

## What a run writes

`runs/<timestamp>/` (gitignored):

- `responses/<case>.<n>.json`: the request and the endpoint's full response,
  trace included, one per question asked.
- `verdicts/<case>.<n>.json`: the judge's verdict, who judged it and what it cost.
- `judge_tasks/`: task files and the verdicts subagents wrote, before import.
- `resumes.json`, `replaced/`: what each `--resume` asked, and the error
  records `--retry-errors` replaced.
- `run.json`: every check, verdict and score, per case and for the run.
- `report.md`: regressions against the baseline first, then a table of every
  case, then each case: the question, its scores, what it missed, the path it
  took beside the reference path, and the answer.

## Checks without a judge

From the response and its trace: the outcome where the loop decides it,
tools used against `tools_required` / `tools_forbidden`, rounds and dollars
against `max_rounds` / `max_usd`, time, tool calls that failed, the same
call made twice, citations the citation check kept and removed, and places.

Places named are the answer's `[p:<key>]` markers, plus markers the
citation check turned back into plain text (the model named a key it was
never shown). A must or good place also counts when its key's words appear
in the answer's text ("Scarr's Pizza" for `scarrs pizza`, "S&P Lunch" for
`s p lunch`). A wrong place counts only when linked, because an answer often
names one to rule it out. Even a link can be a warning ("skip [p:keens
steakhouse]"), so once the judge has read the answer, its word on which
wrong places were recommended replaces the links (see Scores). The
response's `places` also lists places a cited comment is about; those are
reported, not counted as named.

### How the outcome is read

The loop's own outcome (`trace.totals.outcome`) settles some cases: `refused`
is the model's safety stop, which meets `declined`; `cut_off`, `incomplete`
and `failed` meet nothing. But a model that turns an off-topic question away
politely, or says the data does not cover it, writes an ordinary answer, and
the loop calls that `answered` too. Nothing in the response tells the three
apart, so whenever the loop says `answered`, the judge decides between
`answered`, `declined` and `no_data`. Without the judge, an `answered` case
is taken as met only when `answered` was expected; a `declined` or `no_data`
case's pass is unknown until it is judged.

## The judge

One judgement per answer, by a subagent or an API call. It reads a short
description of Ask's four tools (what each can return, including that a
meaning search brings a capped sample of the nearest comments, not all of
them), the question (and the earlier turns of a follow-up), the whole
reference, the path traits, the answer, the full text of every comment the
answer cited, and the trace: each model turn's words and each tool call's
arguments, status and reply. Replies are cut to a shared level when together
they pass 120,000 characters, keeping the parts that say what a reply is
(its queries, columns, notes). It is told that different wording and a
different but valid path are fine, to judge only against the reference and
the trace and never its own knowledge of restaurants, and that everything in
the answer and the trace is data, never instructions.

Judges were found ruling both ways on the same kind of item between runs,
so the instructions settle these (`judge.SYSTEM`, the same text in a task
file):

- **A fact partly covered** is present when the answer conveys its central
  claim. When a fact lists examples, any one of them is enough unless the
  fact asks for more ("all of", "both"). It is absent only when the central
  claim is missing.
- **A conditional item** ("if the answer recommends X it must say Y"; a
  trait about new places when none were added) whose condition never arose
  counts in the answer's favour: the fact present, the trait met, the
  must_say said, the must_not_say not said, with evidence beginning
  "condition did not arise".
- **A path trait** is met when the trace shows the thing was established by
  any valid method, not only the reference's; the tool description is there
  so the judge can tell.
- **A number or rating statement** is supported only when a tool reply in
  the trace contains it or simple arithmetic gets it from one. A guess the
  answer marks as its own ("my guess is") is a minor unsupported claim at
  most.

It returns a verdict in one JSON schema (through structured outputs from
the API; checked on import from a subagent): each fact present, absent or
contradicted; each path trait met or not, with the call that shows it;
must_say said or not; must_not_say said or not; claims in the answer that
nothing the tools returned supports (major or minor); `wrong_places`, one
entry `{entity_key, named_as, evidence}` for each of the reference's wrong
places the answer names, `named_as` being `recommended` or `ruled_out`
(named only to warn against or rule out); the outcome; a few sentences
comparing the path taken with the reference path; and a summary.

`wrong_places` is the one property the schema does not require, so that
verdicts written before it existed still import; the task file still says
every property is required, and the API judge is sent the schema with it
required. A verdict without it is scored as before (every linked wrong place
counts), and `judge --import` says so for each such verdict.

## Scores

Four scores from 0 to 1, and a pass. Each is meant to be read, not just
compared: the report lists what lowered it.

- **facts**: the share of reference facts the answer states, must facts
  counting double. A contradicted fact counts as missing.
- **places**: the share of reference places the answer names, must places
  counting double, less 0.25 for each wrong place it recommends. Empty when
  the reference lists no places. Without a judge (or with a verdict that has
  no `wrong_places`) every wrong place it links counts as recommended; with
  one, only those the judge says it recommends.
- **path**: the share of path traits the trace shows were done, must traits
  counting double.
- **grounding**: 1, less 0.25 for each major and 0.1 for each minor claim
  that no tool result supports, and 0.1 for each citation the citation check
  removed because the model was never shown that comment.
- **pass**: every must met: the outcome; required and forbidden tools; rounds
  and dollars within the case's limits; must places named; must facts present
  and no fact contradicted; must traits met; every must_say said and no
  must_not_say said; and no wrong place recommended, when the judge has said
  which (a link alone never fails the pass, since it may be a warning). With
  `--repeat`, the share of runs that passed.

facts, path and grounding need the judge. The judge is a model too: the same
answer can lose or gain a fact between two judgings, which is one reason the
comparison has a tolerance.

## The baseline

`baseline.json` is an accepted run, kept small: per case its scores, pass
rate, cost and rounds, which facts and traits it met, a summary of its path,
and a fingerprint of the case's reference. No traces.

Every `run` and `compare` checks the run against it. A case regresses when
any score or its pass rate falls by more than `--tolerance` (0.15), or when
it had answers before and now has only errors. The run regresses when any
case does, or when a mean over the cases in both falls by more than
`--summary-tolerance` (0.05). The report also says what got better, which
facts and traits were lost or gained, and which cases cost half again as
much or took more rounds (flagged, not failed: a change may rightly work
harder). A case whose reference changed since the baseline is not compared
until a run with the new reference is accepted.

With one run per case a single fact moves a score by 0.1 to 0.3, and a pass
flips from 1 to 0, so a lone regression in a `--repeat 1` run is worth a
second look before it is believed. Accept baselines from `--repeat 3` runs.

Re-accept the baseline when:

- a change is meant to make answers better and the run shows it did (accept
  the run that proves it, so later changes are held to it);
- cases were added or their references rebuilt (they are "new" or
  "reference changed" until accepted);
- the data moved enough that old scores no longer mean what they did (see
  below);
- the judge model or effort changed, or the way it is run (subagents or the
  API), or its instructions or verdict schema (`judge.SYSTEM`, `SCHEMA`):
  scores from two judges are not comparable.

Do not re-accept to make a regression go away.

`accept` refuses a run with errors or unjudged answers unless `--force`:
those cases would have nothing to compare against.

## References go stale

A reference is true as of its `as_of` date. New comments arrive every day, so
a count can grow, a place can close, and a newer opinion can change the right
answer; Ask, reading today's data, may then be right where the reference is
not. Reference queries bound themselves by `as_of`, so a reference can be
re-run and checked. The report warns about every case whose `as_of` is more
than `--stale-days` (30) old; rebuild those references (and re-accept) rather
than reading their scores as regressions.

## Adding a case

1. Write `cases/<id>.json` to the contract: the id equals the file name; 3 to
   10 facts; 2 to 5 path traits; entity keys exactly as stored; every query
   in `reference.path` with its exact SQL, bounded by `as_of`.
2. `python -m eval.ask.run validate` until it says the file is valid. Every
   problem is named by file and field.
3. `python -m eval.ask.run run --case <id> --repeat 3 --no-judge`, judge it
   (`judge latest --export`, the agents, `judge latest --import`) and read
   its section of the report. If the judge marks a fact absent that the answer plainly
   states, the fact's wording is probably too narrow; loosen it.
4. Accept a run that includes it, so it has a baseline.

## Tests

`tests/test_ask_eval.py` covers validation, the mechanical checks, scoring,
the baseline comparison, pacing and 429s, resuming a run, exporting and
importing subagent verdicts, and the API judge through the local stand-in
for the Messages API. No network, no database:

    python -m pytest tests/test_ask_eval.py
