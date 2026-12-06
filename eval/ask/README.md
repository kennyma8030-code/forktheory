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
| `judge.py` | one model call per answer, reading it against the reference and the trace |
| `score.py` | per-case scores, the run summary, the baseline comparison |
| `report.py` | `report.md` |
| `run.py` | the commands |

## It costs money

Every question is a real, paid run of Ask's model: up to `max_usd` per case
(the server's `ASK_MAX_USD`, $0.25 by default; most questions spend $0.05 to
$0.15). The judge is a second paid call per answer: Claude Opus 5.5 at
effort "high", reading 10k to 40k tokens of reference and trace and writing
a few thousand, so roughly $0.10 to $0.30 per answer. A 30-case run is in
the order of $3 to $5 for Ask plus about as much for the judge; `--repeat 3`
triples both. `run --dry-run` prints the case list and the upper bound
without asking anything, and `--budget` stops a run once it has spent a
given amount.

The server's daily cap (`ASK_DAILY_USD`, $5 by default) applies to the eval
too. A local server running read-only cannot write `ask_log`, so its cap is
its own and starts at zero on a restart; raise it for a large run.

## Running it

Start the app the usual way (CLAUDE.md: read-only against production, from
the backend worktree) with `ASK_ANTHROPIC_API_KEY` set. Then, from the repo
root:

    export ASK_EVAL_ANTHROPIC_API_KEY=...     # the judge's key; falls back to ASK_ANTHROPIC_API_KEY
    python -m eval.ask.run validate
    python -m eval.ask.run run --dry-run
    python -m eval.ask.run run

`run` options:

- `--case ID`, `--category CAT` (each repeatable): run only these. A case is
  run when it is named or its category is.
- `--repeat N`: ask each case N times. Answers vary run to run; scores are
  averaged and the pass becomes a pass rate. Use 3 before accepting a
  baseline or trusting a small difference.
- `--no-judge`: mechanical checks only. Judge later with `judge RUN`.
- `--base URL`: the server (default `http://127.0.0.1:8000`).
- `--per-minute`, `--per-hour`: the server's limits (`ASK_RATE_PER_MIN` 4,
  `ASK_RATE_PER_HOUR` 30). The harness asks one question at a time and
  waits for a free slot rather than being refused; at the defaults 30
  questions take an hour. Start the local server with higher limits and
  pass the same numbers to go faster.
- `--judge-model`, `--judge-effort`: default `claude-opus-5-5`, `high`.
- `--budget USD`, `--stale-days N`, `--tolerance`, `--summary-tolerance`.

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

    python -m eval.ask.run judge RUN [--case ID] [--again]   # judge answers with no verdict yet
    python -m eval.ask.run compare RUN                       # rebuild run.json and report.md, compare
    python -m eval.ask.run accept RUN [--force]              # make RUN the baseline

`RUN` is a folder name under `runs/`, or `latest`. `compare` makes no
network calls: it rebuilds everything from the saved responses and
verdicts, so it is also how to see a run against a newer baseline, or after
a reference was corrected.

Exit status: 0 fine; 1 a regression against the baseline (so `run` and
`compare` can gate a change), or invalid case files for `validate`; 2 the
command could not do its job (no judge key, unknown case, nothing selected).

## What a run writes

`runs/<timestamp>/` (gitignored):

- `responses/<case>.<n>.json`: the request and the endpoint's full response,
  trace included, one per question asked.
- `verdicts/<case>.<n>.json`: the judge's verdict and what it cost.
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
names one to rule it out. The response's `places` also lists places a cited
comment is about; those are reported, not counted as named.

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

One call per answer. It reads the question (and the earlier turns of a
follow-up), the whole reference, the path traits, the answer, the full text
of every comment the answer cited, and the trace: each model turn's words and
each tool call's arguments, status and reply. Replies are cut to a shared
level when together they pass 120,000 characters, keeping the parts that say
what a reply is (its queries, columns, notes). It is told that different
wording and a different but valid path are fine, to judge only against the
reference and the trace and never its own knowledge of restaurants, and that
everything in the answer and the trace is data, never instructions.

It returns, through structured outputs: each fact present, absent or
contradicted; each path trait met or not, with the call that shows it;
must_say said or not; must_not_say said or not; claims in the answer that
nothing the tools returned supports (major or minor); the outcome; a few
sentences comparing the path taken with the reference path; and a summary.

## Scores

Four scores from 0 to 1, and a pass. Each is meant to be read, not just
compared: the report lists what lowered it.

- **facts**: the share of reference facts the answer states, must facts
  counting double. A contradicted fact counts as missing.
- **places**: the share of reference places the answer names, must places
  counting double, less 0.25 for each wrong place it links. Empty when the
  reference lists no places. Mechanical: no judge needed.
- **path**: the share of path traits the trace shows were done, must traits
  counting double.
- **grounding**: 1, less 0.25 for each major and 0.1 for each minor claim
  that no tool result supports, and 0.1 for each citation the citation check
  removed because the model was never shown that comment.
- **pass**: every must met: the outcome; required and forbidden tools; rounds
  and dollars within the case's limits; must places named; must facts present
  and no fact contradicted; must traits met; every must_say said and no
  must_not_say said. With `--repeat`, the share of runs that passed.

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
- the judge model or effort changed: scores from two judges are not
  comparable.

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
3. `python -m eval.ask.run run --case <id> --repeat 3` and read its section
   of the report. If the judge marks a fact absent that the answer plainly
   states, the fact's wording is probably too narrow; loosen it.
4. Accept a run that includes it, so it has a baseline.

## Tests

`tests/test_ask_eval.py` covers validation, the mechanical checks, scoring,
the baseline comparison, pacing and 429s, and the judge through the local
stand-in for the Messages API. No network, no database:

    python -m pytest tests/test_ask_eval.py
