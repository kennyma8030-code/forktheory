# Similar restaurants: testing the methods

Five ways to say two restaurants are alike, each tested alone, then together.
Nothing here is wired to the app, and nothing here writes to production.

| method | "similar" means |
|---|---|
| `terms` | described with the same words (descriptors and dishes) |
| `profile` | a short profile of each place embeds close by |
| `fans` | the same people praise both, in any comment |
| `questions` | recommended in answer to similar posts |
| `comparisons` | people weigh one against the other |

## Shared ground

`lab.py` loads the snapshot (`C:\Users\km\foodnyc-data\similar\snapshot`, one
parquet per table and city, taken once from production) and holds the rules:

- **Seeds** are open places at least 3 people named. A method answers for as
  many as it honestly can. No answer is better than a bad one, but silence
  costs `good@5`.
- **Candidates**, the only places that may be suggested, are open places at
  least 10 people named.
- Answers are saved with `lab.save_run(method, version, city, rows)`, up to 10
  a seed, each with the reasons a reader could be shown and the comment ids
  behind them. Every score on this site clicks through to its comments.
- Python: `C:\Users\km\foodnyc-data\similar\venvs\lab\Scripts\python.exe -X utf8`
  (numpy, scipy, pandas, sklearn, rapidfuzz). Use the snapshot, not production.

## What counts as similar

The question behind a label: *a reader likes the seed, cannot go there tonight,
and is shown this instead. Is that a good suggestion?*

- `3` a clear stand-in: same kind of place, for the same reason people go
- `2` good: same kind of place, or the same defining dish or occasion, with a
  difference a reader would accept
- `1` a thin link: only the broad cuisine, or only a generic trait
- `0` wrong
- `dup` the seed itself under another spelling, or a branch of it

2 and 3 are good. Quality is not similarity: a worse pastrami is still pastrami.
Neighborhood and price are filters, so a match elsewhere in the city is not
marked down, unless it changes what the place is for. Label from the card and
the comments first; general knowledge may settle a doubt, and a label resting
on it alone should be rare. When a card says too little to tell, read the
place's comments in the snapshot before labelling.

## Development sets, and keeping them honest

Each method keeps its own hand-made set, which grows as failures are found. Two
rules stop a changing set from making a method look better than it is:

1. **A fixed core.** The seeds chosen in round 1 stay in the set for good, and
   every version is scored on them.
2. **Score backwards.** When seeds are added, every earlier version is scored on
   the new set too. A round's gain is the new version against the old one *on
   the same seeds*, never against last round's number. Never drop a seed
   because the method does badly on it.

Seeds come from `lab.dev_seeds` only, spread over the cities and all three
tiers (`popular` 50+ people, `known` 10-49, `thin` 3-9). Labels go through
`judge.sheet`, which pools versions and hides which one suggested what. Label
every pair on a sheet by reading it, not with a rule or a script: a label that
comes from the same signal the method uses only measures itself.

`lab.reserved` is the held-out set: 12 seeds a city, drawn by hash. No method may
use them for development or look at its answers for them (a final run includes
them, unread). They are judged once, blind, when every method is frozen.
Those are the numbers that compare methods.
