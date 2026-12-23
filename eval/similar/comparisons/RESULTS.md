# Comparisons: two places are alike when people weigh one against the other

Final version: **round 5** (`rank.r5`), saved as `comparisons/final` for all seven
cities, with a wider list in `final/wide/`.

On 30 fresh seeds drawn by hash, good@5 went from 0.100 (baseline) to **0.373**, and
55 of the 56 answers were good (precision 0.98). It is precise and it is quiet: it has
something to say for 94% of popular places, 60% of known ones and 25% of thin ones.

## The rules

1. **Collect the edges.** Two places are joined when one person
   - ranked one over the other (the `better_than` / `worse_than` lists, which only
     NYC, LA and Chicago have, or the same thing said in the text, in all seven cities);
   - named one in place of the other, likened them, or set them against each other
     ("A vs B", "like A", "instead of A");
   - answered a post whose title asks for a place like the other;
   - named them side by side: "A or B", "A, B or C" (*either*), "A and B" (*together*).
2. **Count people, not comments.** Each person counts once a pair, for the most telling
   thing they said. A ranking is worth 0.8, *instead of* 0.75, *versus*, *asked* and
   *either* 0.6, *like* and *together* 0.5, picking between the two 0.3.
3. **Check they are one kind of place**, by how far their descriptors, dishes and
   cuisine agree. The two numbers give a chance that the pair is a good suggestion, and
   a pair is kept at 0.6 or more. One person is enough between two ramen shops. "I'd
   rather eat at McDonald's" is dropped.
4. **Treat one place's spellings as one.** A slip of a name at least three times better
   known ("rubi rosa") gets that place's answers. Nothing is suggested for itself.
5. Rank by that chance. Say nothing when nothing clears the bar.

## Rounds

Every version is scored on the same seeds. The core is 42 seeds fixed in round 1.
"All" is the 131 development seeds after round 6.

| | what changed | core good@5 | core precision | all good@5 | all precision | places answered | kept |
|---|---|---|---|---|---|---|---|
| r1 | baseline: the two lists, by how many people | 0.205 | 0.80 | 0.098 | 0.83 | 5,623 | |
| r2 | comparisons read from text and post titles, all cities | 0.286 | 0.80 | 0.235 | 0.79 | 15,779 | yes |
| r3 | unlike places dropped unless a crowd joined them | 0.286 | 0.91 | 0.227 | 0.90 | 12,866 | yes, for precision |
| r4 | places named side by side | 0.429 | 0.91 | 0.368 | 0.93 | 18,862 | yes |
| **r5** | one place's spellings treated as one | **0.462** | **0.92** | **0.421** | **0.94** | **21,324** | **yes** |
| rival | one step through a shared rival (probe only, never scored as a version) | | | | | | no |
| r6 | the bar lowered from 0.6 to 0.4 | 0.481 | 0.89 | 0.450 | 0.90 | 22,694 | no |

Work stopped after two ideas in a row brought nothing worth keeping.

**Gain of r5 over r1**, paired bootstrap over seeds, middle 95%:

| seeds | r1 | r5 | gain |
|---|---|---|---|
| core (42) | 0.205 | 0.462 | +0.257 [+0.167, +0.357] |
| all development (131) | 0.098 | 0.421 | +0.324 [+0.263, +0.388] |
| **fresh, drawn from all places (30)** | 0.100 | 0.373 | **+0.273 [+0.173, +0.387]** |
| fresh, drawn from places r5 answers (30) | 0.173 | 0.593 | +0.420 [+0.313, +0.540] |

The last row favours r5, because the seeds were picked for having an r5 answer. Its use
is to test precision: r5 0.957, r1 0.788.

### Fresh seeds by tier (ten a tier)

| | drawn from all: good@5 | precision | drawn from answered: good@5 | precision |
|---|---|---|---|---|
| popular (50+ people) | 0.70 | 0.97 | 0.90 | 0.98 |
| known (10 to 49) | 0.30 | 1.00 | 0.42 | 0.91 |
| thin (3 to 9) | 0.12 | 1.00 | 0.46 | 0.96 |

Real places are 11% popular, 30% known and 60% thin. Weighted that way, good@5 over all
places is about **0.23** (baseline 0.05). The 0.373 comes from equal tiers.

## Coverage

Share of places with any answer, then with three or more:

| | popular | known | thin |
|---|---|---|---|
| New York | .98 / .90 | .66 / .31 | .31 / .10 |
| Los Angeles | .94 / .77 | .60 / .21 | .23 / .05 |
| Chicago | .95 / .79 | .60 / .22 | .22 / .04 |
| Toronto | .92 / .73 | .56 / .23 | .26 / .07 |
| Denver | .88 / .68 | .54 / .20 | .25 / .08 |
| Austin | .93 / .79 | .56 / .20 | .17 / .03 |
| San Diego | .93 / .78 | .60 / .24 | .26 / .07 |
| **all seven** | **.94** / | **.60** / | **.25** / |

## When an edge can be trusted

Share good among every labelled pair an edge joins, before the bar:

| people | unlike (under .1) | .1 to .2 | .2 to .35 | .35 and up |
|---|---|---|---|---|
| 1 | .35 of 72 | .64 of 107 | .90 of 171 | .99 of 206 |
| 2 | .43 of 14 | .82 of 17 | 1.00 of 34 | 1.00 of 67 |
| 3 | .00 of 6 | .82 of 11 | .94 of 17 | .97 of 31 |
| 4+ | .36 of 11 | .93 of 14 | 1.00 of 42 | 1.00 of 64 |

How alike the two places are matters more than how many people joined them. Between
unlike places even four people are not enough.

## Does it say anything the descriptions do not?

Two places of one kind are usually alike whether or not anybody joined them, so the
looser evidence was tested against pairs just as alike that nobody joined (agreement
.2 and up, three probes together):

| | pairs | good | clearly alike (3) | against control |
|---|---|---|---|---|
| nobody joined them | 86 | .80 | .49 | |
| together | 46 | .93 | .70 | better (p = .046 and .027) |
| either | 46 | .91 | .61 | leans better, not settled (p = .13 and .21) |
| one step through a rival | 72 | .89 | .49 | not better on 3s (p = 1.0) |

So part of the high precision belongs to the kind check, not to the comparison. The
margin is about 13 points for *together*, on a p-value that would not survive a
correction for the three sorts tested, and it is widest where
the descriptions agree least.

## Are the names resolved right?

120 names were read beside their comment, drawn by how each was resolved. Of the 102
that were resolved, 101 went to the right place. The doubtful one is "masa", sent to
`barmasa masa`. The 18 left unresolved were all chains or places out of town that the
snapshot does not list. About 95% of names are easy, because the comment itself names the
place in full. This checks which place a name means, not whether the comment really
compares the two. Some comments answer a parent that was not shown, so for those only
the name was checked. "McDonald's" goes to small misspelled twins (`mc donalds`,
`mcdonald`), because the chain itself is not a place in the snapshot.

## What failed

- **One step through a shared rival.** 24 pairs looked good (23 of 24 through one
  rival). On 40 more it matched the control: .85 good against .82, and .50 clear against .55.
- **A lower bar (r6).** good@5 rose by .03, but only 19 of the 34 answers it added
  were good. That is padding.
- **Questions asked in the body of a comment** ("anything like A?"): 1 good in 12 from
  one person.
- **Fuzzy matching of short names**: Marty's became `marys`. Now only for nine letters or more.
- **More people without the kind check**: unlike pairs stay bad at any count.

## Examples

Good: L'Artusi gives I Sodi ("weighed against it by 8 people"), Via Carota, Ci Siamo.
Danforth Dragon gives Hakka Bistro.
Chiangmai Diner, a place ten people named, gives Ugly Baby and Zaab Zaab.

Bad: Athenian Room gives Bavette's (one person's top ten, and one asking if its steak
beats Bavette's). Versailles gives Porto's (five people rank the two, but one of them is
a bakery). Hide Sushi gives Daikokuya, a ramen shop (a list of dinner options in one
neighborhood). Wolf in the Woods gives Animae (six people name both, as great places in
general). The last two show the weakness of side by side naming: people also put
places together because they are near or because they are good.

## Limits

- **Thin places stay mostly silent.** 75% have no answer: about 65% were never
  compared with a place that may be suggested, and the rest did not clear the bar.
- **The judge is one reader, and it is me.** I built the method and labelled every
  pair. The sheets were blind to version and rank, but nobody has checked my labels.
- **The judging card shows the descriptors that the kind check uses**, so the check and
  the labels are not independent. The precision is probably somewhat flattering.
- **The chance formula was fitted on labels from the core, round 2 and the first
  probe.** Fresh seeds are the fair test, and they agree with it.
- **19 of the 120 labels of the second probe were first typed in differently from how
  the pairs had been read.** They were put back from the notes (commit c67df0b). The
  control moved from 15 to 14 good of 24. No round's score changed.
- **Closed places are suggested** (Ugly Baby). `closed` is false for every place in the
  snapshot, in all seven cities.
- **Evidence ids are not checked for deleted comments.** The snapshot's `gone` is true
  for every comment: `snapshot.py` asks whether `was_deleted_later` is null, and it is a
  true or false column. 165 answers rest on a post alone and carry no comment id.
- About 0.5% of answers repeat a place under a second spelling of much the same size
  (`mitchs`, `mitchs seafood`), and some twins are missed (`minneta tavern`).
- A few twins are wrong (`radio city` read as Radio Bakery). In samples of the names
  they looked about 95% right. That was read by eye and not scored.
- Early looks at raw mentions and post titles were drawn from all places, so names of
  held-out places may have been seen there. No method's answers for them were.

## What production would take

- The full build is about 7 minutes for seven cities on 3 threads, with no paid calls.
  It could be a nightly table, rebuilt from `mentions` and `comments`, never edited.
- Filter `was_deleted_later` when a comment is shown, and closed places when one is suggested.
- Merge the misspelled twins in `entity_alias` first. That helps the whole site, and it
  makes rule 4 unnecessary.
- Filling in `better_than` / `worse_than` for the other four cities would add the
  clearest sort of evidence there. Over all 191 labelled seeds they score good@5 0.40 at
  precision 0.96, against 0.47 at 0.95 in the three cities that have the lists.

## For the combination

- Use it as a **high-precision vote with a reason to show**, not as the backbone. Where
  it speaks, trust it. Silence means nobody
  compared the place in a way that can be trusted, not that nothing is like it.
- `final/wide/` goes down to any edge. `score` is the chance the pair is good, and 0.6
  was the bar here.
- The kind check overlaps with the terms and profile methods. A combination that has
  those should weigh `people` and `kind` itself, or it will count the descriptions twice.
- `together` is the main evidence behind 40 to 55% of the answers. It is the loosest
  sort kept, because it can also mean near or simply good.

## Files

`names.py` resolves names, `phrases.py` and `evidence.py` find the comparisons,
`kinds.py` measures kind, `twins.py` finds spellings, `rank.py` holds every version,
`rounds.py` writes sheets and scores, `probe.py` and `probe_kind.py` test one sort of
evidence at a time, `gain.py` gives the intervals and the trust table, `final.py` saves
the answers. `seeds.json` and `labels.jsonl` (1,099 labels) are the evaluation set.
