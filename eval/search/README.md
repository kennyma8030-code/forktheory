# The search yardstick

274 queries over the seven cities, 137 to tune on (`queries_dev.json`) and 137
held out (`queries_heldout.json`), with graded places for each. Nobody who
tunes the search reads the held-out half: score it, never open it.
`QUERIES_SPEC.md` says how the queries were written, `JUDGING.md` how places
were graded, and `score.py` at its top what the numbers mean.

    python eval/search/score.py run --app . --out run.json          # or --url http://127.0.0.1:8000
    python eval/search/score.py show run.json --types --worst 15    # worst: dev half only
    python eval/search/score.py compare before.json after.json      # paired, 95% intervals

- `queries_dev2.json`: 96 more to tune on, of the kinds the search did worst
  at (like another place, several wishes, a dish in an area, coffee, moods,
  occasions, diets, late hours, the kind of place, rare dishes): `--split dev2`.
- `clean` and `breach`: whether a list is free of places that break a hard
  wish, and what share of the places shown do.
- `judgements.jsonl`: one line per query and place, `g` 0 to 3, `v` 1 where the
  place breaks a hard constraint. Candidates were the first ten or twelve of
  eight systems, shuffled and unlabelled, judged from the comments by separate
  readers. 17% were judged twice: 90% the same grade, weighted kappa 0.96
  (the readers are one model, so they also share its blind spots).
- `unjudged` in the tables says how much of a new system's first ten nobody has
  graded. Above about 5%, judge those places before trusting a difference.
- "open now" is judged as Friday 20:00: run the app with `SEARCH_NOW=4,20:00`.
- `paraphrases.json`: groups of the same wish in other words, for stability.
- `names.py` and `rules.py` make queries by rule, with no grading needed: every
  busy place asked for by name (exact, in a question, cut short, one slip),
  and every cuisine and area ruled out in every wording. `check_rules.py` reads
  them all, and every place's own name, "best <dish>" and "<dish> under $20",
  with the words of all seven cities: run it after any change to the reader.
- `practice.json`: 540 more queries with what a person would read in them and
  no graded places, for work on the reader (`score.py read`). They may be read
  and tuned on. The labels are one reader's: about half of what counts as a
  miss is another name for the same area, or a diet kept as words.
