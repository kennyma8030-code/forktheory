# Shared fans: results

**Outcome.** good@5 went from .256 to .651 on 217 development seeds, and from
.220 to .613 on 30 seeds drawn by hash and scored once. The idea as first put,
that the same people like both places anywhere in their history, does not work:
pairs with only that behind them are good 7% of the time. What works is one
person naming both places in one thread, weighed by how narrow the thread's
question was, plus a short walk to places named beside those.

## The final formula (v12, saved as `final`)

1. **Who counts.** Everyone who named a place and did not speak against it.
2. **A shared thread.** When one person names both places in one thread, that
   counts 1 / log2(places they named there), so a list of forty says little.
   Each person counts once a pair, by their best thread.
3. **What the thread asked.** The thread's weight runs from 0.2 to 1, by how far
   its title names what the places in it turn out to be (their own descriptors
   and dishes). "Best ramen?" keeps full weight, "visiting for a week" 0.2.
4. **Popularity and thin evidence.** The sum is divided by (size of seed x size
   of match)^0.4, where a person adds 1 / sqrt(places they named) to a place's
   size, then multiplied by n / (n + 1), n being the sum.
5. **One step further.** Matches of the seed's matches add support, through
   places at least ten people named. This weighs 2 against the direct part's 1;
   places nobody named with the seed get half of it.
6. **Learned closeness.** 0.5 x cosine on 256 SVD directions of the same links.
7. **One slot a place.** Other spellings and branches of the seed are dropped,
   and only one spelling of each match is kept (`names.py`).

Steps 1 to 4 are evidence a reader can click. Step 5 can be shown as two halves
("both named together with X"), which is weaker but honest. A match that rests
on step 6 alone has no comment to show, and its reasons are left empty.

## Every round

"Own set" is the enlarged set of the round in which the version was made. The
last columns are the core and the full 217 seeds.

| Round (seeds) | Version | What changed | Own set | Core | 217 seeds | popular | known | thin | Kept |
|---|---|---|---|---|---|---|---|---|---|
| 1 (42) | v1 | cosine over shared people | .286 | .286 | .256 | .427 | .222 | .093 | baseline |
| 2 (58) | v2 | people who praise many places count less | .310 | .295 | .295 | .500 | .255 | .097 | yes |
| 3 (76) | v3 | praise of both in one thread counts most | .521 | .519 | .482 | .676 | .463 | .270 | yes |
| 4 (96) | v4 | support from the seed's other matches | .531 | .548 | .526 | .751 | .506 | .277 | yes |
| 4 (96) | v5 | that support also reaches new places | .544 | .557 | .544 | .754 | .504 | .340 | yes |
| 5 (115) | v6 | history alone is no evidence | .529 | .548 | .535 | .732 | .506 | .330 | with v7 |
| 5 (115) | v7 | naming counts, not only praise | .560 | .571 | .579 | .776 | .518 | .420 | yes |
| 6 (134) | v8 | one slot a place | .573 | .571 | .582 | .784 | .518 | .423 | yes |
| 6 (134) | v9 | history dropped entirely, constants set again | .569 | .595 | .580 | .757 | .547 | .407 | yes, simpler |
| 7 (156) | v10 | learned closeness | .573 | .600 | .595 | .781 | .554 | .423 | yes |
| 7 (156) | v11 | titles asking for anywhere good count half (word list) | .595 | .652 | .610 | .797 | .578 | .423 | replaced |
| 8 (178) | **v12** | threads weighed by what their title names | .635 | .681 | **.651** | .827 | .619 | .477 | **final** |
| 8 (178) | v13 | v12 and the word list | .629 | .690 | .643 | .822 | .600 | .483 | no |
| 9 (199) | v14 | both places must fit the question | .665 | .671 | .662 | .832 | .631 | .493 | no |
| 10 (217) | v15 | constants set again | .648 | .690 | .648 | .827 | .610 | .480 | no |

Paired by seed on the 217, with 95% bootstrap intervals:

| Step | Gain | Interval |
|---|---|---|
| v1 to v2 | +.039 | +.021 to +.057 |
| v2 to v3 | +.187 | +.154 to +.221 |
| v3 to v4 | +.044 | +.024 to +.065 |
| v4 to v5 | +.018 | +.004 to +.032 |
| v5 to v7 | +.035 | +.006 to +.065 |
| v7 to v8 | +.004 | -.003 to +.010 |
| v8 to v9 | -.003 | -.020 to +.014 |
| v9 to v10 | +.016 | +.003 to +.029 |
| v10 to v11 | +.015 | -.004 to +.033 |
| v11 to v12 | +.041 | +.015 to +.066 |
| v12 to v13 | -.007 | -.020 to +.006 |
| v12 to v14 | +.011 | -.010 to +.033 |
| v12 to v15 | -.003 | -.015 to +.009 |
| **v1 to v12** | **+.394** | **+.345 to +.444** |

Rounds 9 and 10 brought nothing beyond noise, so it stopped there. v14 scores a
little above v12 on the 217 and a little below on the core. It was left out
because the gain is inside chance, and the choice was made before the last check.

## The last check

30 seeds drawn by hash (`draw_fresh.py`), labelled, and scored once:

| | good@5 | popular (7) | known (10) | thin (13) | wrong | glad@5 |
|---|---|---|---|---|---|---|
| v1 | .220 | .429 | .180 | .138 | .398 | .347 |
| v12 | **.613** | .857 | .600 | .492 | .179 | .727 |

The gain is +.393 (+.280 to +.513), the same as on the development seeds. The
score itself is .04 lower, and 30 seeds cannot tell that from chance. This set
has more thin seeds (43% against 28%). Weighed to the development mix of tiers,
it comes to .657.

## Coverage, every seed in every city

| | Seeds | With answers | No direct evidence in the top 5 |
|---|---|---|---|
| popular | 5,243 | 99.9% | 0.2% |
| known | 14,804 | 96.5% | 4.4% |
| thin | 29,787 | 80.3% | 21.2% |

A seed with any answer has at least five. No direct evidence includes seeds with
no answer. By city:

| City | Seeds | With answers | good@5 (judged seeds) |
|---|---|---|---|
| FoodNYC | 12,556 | 89.6% | .728 (39) |
| FoodLosAngeles | 8,839 | 86.9% | .658 (38) |
| chicagofood | 7,601 | 87.5% | .521 (33) |
| FoodToronto | 6,713 | 85.8% | .714 (37) |
| denverfood | 5,625 | 85.4% | .544 (36) |
| austinfood | 3,663 | 87.5% | .710 (31) |
| FoodSanDiego | 4,837 | 85.1% | .636 (33) |

The city scores rest on 31 to 39 seeds each, many picked to probe failures, so
they are not a ranking of cities.

## How good each kind of evidence is

Top-five pairs of `final` on the 247 judged seeds:

| Evidence | Pairs | Good | Wrong |
|---|---|---|---|
| named together, worth over 2 | 190 | .95 | .01 |
| worth 1 to 2 | 155 | .87 | .03 |
| worth .7 to 1 | 118 | .76 | .07 |
| worth .35 to .7 | 203 | .65 | .14 |
| worth .1 to .35 | 163 | .61 | .18 |
| worth under .1 | 51 | .45 | .33 |
| only through a third place | 273 | .51 | .27 |
| neither, learned closeness alone | 7 | .14 | .86 |

"Worth" is the sum over people of steps 2 and 3. It compares across seeds, which
the score does not: scores only order one seed's matches. The wide files carry
it as `together_worth`, beside `together_people`.

## Similar list, or a list of its own?

The similar list. A fan would plausibly be glad of 78% of the slots against 65%
that are good stand-ins. The difference is thin links (label 1), 82% of which a
fan would be glad of, and it is too small to fill a second list.

A separate "people who like this also like" list would have to rest on people
who like both places in different threads. Those baseline pairs were good 7% and
glad 21% of the time (481 pairs), and 36% glad even with five or more shared
people (56 pairs). That mostly finds places everyone likes. I would not build it.

## Examples

Good:
- Ghadir (Toronto): Sumaq, Shawarma Empire, Empire, Alforat, Alpha's.
- Monkey Nest Coffee (Austin): Epoch, Flightpath, Bennu, Quack's, Russell's.
- Fatso's Last Stand (Chicago): Redhot Ranch, RHR, JR's Red Hots, Superdawg,
  Devil Dawgs. The first two are one place under two names, a miss of `names.py`.
- Wrench & Rodent (San Diego): Hidden Fish, Soichi, Kinme, Plot, Ichifuji.

Bad:
- Butterfly Thai (Chicago): Bari, D'Amato's, Tempesta, Vinnie's, J.P. Graziano.
  One person named them all in a thread asking which street has the best food.
- Nicky's Hot Dogs (Chicago): two bakeries and two Ethiopian places, from another
  thread about which street to eat on.
- Tocabe (Denver): MAKfam, Yuan Wonton, Ginger Pig, Kawa Ni, La Diabla. 17 people
  agree, but on places worth a visit. It serves Native American food, and
  nothing suggested does.
- Si! Mon (Los Angeles): Gjelina, RVR, Felix, Funke, Bavel. A list of hot tables.

## What failed

- **Shared history.** Useless alone, and no help as an extra once threads count.
- **Factorisation alone** was clearly worse than direct links. Blended in, it
  adds a little.
- **A longer walk**, dividing by thread size, counting a crowded thread's people
  less, favouring the same neighbourhood and letting one person's repeats add up
  all gained nothing in screening.
- **A word list of vague titles** (v11) was written after seeing failures. What
  titles name (v12) does the same job from the data, and better.

Screening used a rough stand-in score (shared cuisine words) to choose what to
build. Only labels decided what was kept.

## Limits

- **Thin seeds.** One person's one thread can be all there is, and the walk then
  repeats that thread's topic five times over. This is the largest weakness.
- **One judge.** I made every label, without knowing which version gave a pair
  but knowing the method. The intervals do not cover my own bias. The "glad"
  answers come from the same reading, so they are not independent of the labels.
- **The development seeds are not a random sample.** Rounds 2 to 10 added seeds
  that probe failures. The fresh 30 are the fairer number.
- **It is less about fans than the name says.** It measures being recommended
  together, so expect overlap with the questions and comparisons methods. Step 3
  borrows descriptors and dishes, so it is not independent of terms either.
- **Reasons follow the evidence, not the weight.** "3 people named both in one
  thread" is true, but the walk may have done more to rank the match.
- Places that have closed can appear, as the shared rules ask.

## In production

A small script, run nightly or weekly, that rebuilds one table of matches. No
paid calls. A city takes 14 to 69 seconds here and memory peaked at 2.2 GB, on
New York. That is over the 1.5 GB this work was meant to stay within; reading
fewer columns and building the links in blocks should bring it down.

Steps 1, 2 and 4 are a plain SQL view (a self-join of mentions on person and
thread), and step 5 is that view joined to itself. Step 3 needs word counts for
each place, which SQL can do but a script does more readably. Step 6 needs the
script. Dropping it costs about .016, and removes every match with no comment to
show.

## Files

`fans.py` (the method, every version), `names.py` (one place, many names),
`final.py` (reasons and evidence), `work.py` (sheets, labels, scores),
`interval.py`, `facts.py` (the numbers above), `screen.py`, `draw_fresh.py`,
`test_fans.py`; `core.json`, `round2.json` to `round10.json`, `fresh.json`;
`marks/`, `labels.jsonl`, `glad.jsonl`.
