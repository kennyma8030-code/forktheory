# Combined: does joining the five methods beat the best one?

**The outcome.** Barely. Profile is the best single method by a wide margin, and
nearly everything the combination gains over it comes from two small repairs to
profile, not from the other methods. On 112 development seeds the combination
gets .902 good answers in five against profile's .864: +.037, 95% paired
interval +.016 to +.061. On 35 fresh seeds drawn by hash and scored once it gets
.903 against .891: +.011, interval -.017 to +.046, which is no proven gain.
Profile with the two repairs and no second method gets .895 and .903 on the same
seeds.

**The recommendation: profile alone with its two repairs (`simple`).** Add
questions only if the lists for the 1.4% of places profile cannot answer, or its
reasons ("both named under ..."), are worth a second thing to run each night.

All numbers here are good@5: of the first five suggestions, the share labelled 2
(good) or 3 (a clear stand-in), an empty slot counting as a miss.

## The designs

**`simple`: profile, repaired.** Profile's own score ranks. Then:
1. A match known for one thing is marked down beside a seed known for many, by
   up to .15. "One thing" is the share of a place's commonest descriptor among
   all its descriptors. Without it Thyme Cafe, where somebody liked the cookies,
   was answered with cookie shops.
2. A stricter test for the same place under another name: the name rules of
   terms, profile and fans, any one of which is enough. Repeats fall from 2.5%
   to 0.9% of slots.

**`final`: the same with questions.** score = profile + .14 x questions - .15 x
narrow. Candidates come from the first fifty of either method. Where questions
found nothing it adds nothing. This is the version the rule below picked, and
the one saved as `combined/final` and `combined/product`.

No cut-off: matches scoring .4 to .5 are still good 71% of the time (34 of them),
so hiding them would lose more than it saves. By score of `final`: over .9, 98%
good; .8 to .9, 96%; .7 to .8, 88%; .6 to .7, 81%; .5 to .6, 67%.

### How the choice was made, in order

Written into combine.py before the fresh seeds were drawn: the three-method
version (`trio`: terms too), the two-method one (`lean`, now `final`) and
`backed` (profile ranks, two others push) go to the fresh seeds, and if lean is
within noise of trio there and over all seeds, lean wins as one method less to
run. It was: -.000 (-.017 to +.017) and -.004 (-.019 to +.011).

**After** the fresh seeds were scored I asked whether questions is needed at all.
It is not measurably: +.007 on development seeds (-.007 to +.023), .000 on fresh
(-.023 to +.023), and +.0045 (-.002 to +.011) on 447 other seeds, labelled by the
five earlier judges. `simple` is therefore a choice made after the fact, so its
fresh .903 is weaker evidence than `final`'s. The reserved seeds should settle it.

## All methods on the same seeds, one judge

The first comparison of the five on equal terms. Popular is 50 people or more,
known 10 to 49, thin 3 to 9.

112 development seeds:

| | good@5 | popular | known | thin | clear@5 | against profile |
|---|---|---|---|---|---|---|
| **final** (profile + questions) | .902 | .937 | .900 | .870 | .545 | +.037 (+.016, +.061) |
| **simple** (profile repaired) | .895 | .921 | .900 | .865 | .530 | +.030 (+.011, +.050) |
| trio (terms too) | .907 | .921 | .918 | .885 | .537 | +.043 (+.018, +.070) |
| backed | .886 | .916 | .876 | .865 | .539 | +.021 (-.000, +.043) |
| rank fusion of all five | .823 | .858 | .824 | .790 | .452 | -.041 (-.077, -.007) |
| profile | .864 | .895 | .853 | .845 | .505 | |
| terms | .768 | .795 | .771 | .740 | .427 | -.096 (-.141, -.054) |
| questions | .704 | .868 | .665 | .580 | .357 | -.161 (-.221, -.102) |
| fans | .512 | .679 | .518 | .350 | .259 | -.352 (-.418, -.286) |
| comparisons | .330 | .679 | .218 | .095 | .205 | -.534 (-.604, -.464) |

35 fresh seeds (12 popular, 12 known, 11 thin):

| | good@5 | popular | known | thin | clear@5 | against profile |
|---|---|---|---|---|---|---|
| **final** | .903 | .883 | 1.000 | .818 | .600 | +.011 (-.017, +.046) |
| **simple** (added afterwards) | .903 | .883 | .983 | .836 | .594 | +.011 (+.000, +.029) |
| trio | .903 | .867 | 1.000 | .836 | .594 | +.011 (-.023, +.046) |
| backed | .891 | .850 | .983 | .836 | .583 | .000 (-.034, +.029) |
| profile | .891 | .850 | .983 | .836 | .543 | |
| terms | .806 | .833 | .783 | .800 | .451 | -.086 (-.189, +.011) |
| questions | .766 | .900 | .867 | .509 | .417 | -.126 (-.234, -.029) |
| fans | .497 | .700 | .500 | .273 | .274 | -.394 (-.526, -.269) |
| comparisons | .383 | .767 | .183 | .182 | .251 | -.509 (-.651, -.366) |

Comparisons is right 93% of the time when it speaks on the fresh seeds, and
speaks for 43% of them.

By round (each set's own seeds):

| | core (42) | round 2 (14) | round 3 (21) | round 4 (21) | round 5 (14) | fresh (35) |
|---|---|---|---|---|---|---|
| final | .876 | .900 | .886 | .943 | .943 | .903 |
| trio | .890 | .914 | .867 | .952 | .943 | .903 |
| profile | .824 | .914 | .838 | .914 | .900 | .891 |
| terms | .690 | .729 | .781 | .838 | .914 | .806 |
| questions | .643 | .786 | .667 | .743 | .800 | .766 |
| fans | .505 | .529 | .438 | .552 | .571 | .497 |
| comparisons | .338 | .200 | .333 | .343 | .414 | .383 |

The core and round 2 were picked by hand to be varied and awkward, the rest by hash.

## The rounds

1. **First joins.** Rank fusion lost to profile alone: it gives the two weak
   methods as much say as the strong one. A logistic model on the five folders'
   labels (one intercept a judge, whole seeds left out) did better, .862 on the core.
2. **Topics out.** Small cuisines were blurred: a Lao place got Thai ones. Terms'
   topic half was dropped at no loss (.900 with and without).
3. **Fewer signals, better name test.** Three signals (profile, shared words,
   questions) did as well as six. Any-of-five name votes threw out good places
   ("banh" is not Banh Anh Em), so only trustworthy rules vote alone.
4. **The markdown for one-thing places**: +.011 (+.002, +.021).
5. **Simpler designs again, and round weights.** Profile ranking with a push or a
   veto stayed below the blend (backed -.021, veto -.037). Rounding the weights
   changed nothing.
6. **Leave each method out, candidates included**, below.

Rounds 5 and 6 brought nothing beyond noise, so I stopped.

## Which methods earn their place

Good@5 lost when the method and its candidates are left out, 112 development seeds:

| | from the version | lost |
|---|---|---|
| profile | trio | .064 (.036, .096) |
| questions | trio | .016 (.005, .029) |
| terms | trio | .009 (-.007, .027) |
| fans | trio + fans | -.002 (-.007, .004) |
| comparisons | trio + comparisons | .000 (-.005, .005) |
| terms | trio, not refitted (this is final) | .005 (-.012, .023) |
| questions | final (this is simple) | .007 (-.007, .023) |
| the one-thing markdown | final | .013 (.000, .025) |

Only profile clearly earns its place. The rows from trio were each refitted;
questions looks worth more there than it does beside the plain rounded sum.
Fans and comparisons know real things (comparisons most of all) but about places
profile already answers well.

## What failed

- Rank fusion; gradient boosting and a pairwise model (no better than the line).
- Trust in questions by the seed's number of posts; people counts; agreement
  between the two families; gaps in the ratings (food, value, service, atmosphere).
- A veto on matches no second method backs.

## The judge

2,741 pairs labelled by hand from a blind sheet, all by me, so differences between
versions are firmer than levels.

- **Between the five judges**: about 51 pairs were labelled in two folders. Good
  or bad agreed on all of them, the exact label on 60% to 91% by folder pair.
- **Me against them**: 90 of their pairs relabelled blind (agreement.json): good or
  bad agreed on 87%, the exact label on 68%. **I am the more lenient**, 80% good
  against their 71%. Profile's own judge gave it .80 on its fresh seeds and I give
  it .89 on mine. Read the levels here as some nine points generous.
- **One label changed unblinded.** "mk" and "magna kainan" are one place, which I
  saw after scoring; the comments bear it out. It cost profile a slot on the core.
  With the first label profile's core is .829; no conclusion changes.
- About twenty versions were tried on the development seeds, so their lead there
  is flattered. On 447 other seeds, profile's lead by the rubric is .830 to .838:
  +.008 (+.000, +.016). **A gain of about one point is the realistic figure.**

## After the exam: one name for a place

The judged run kept whichever name of a place scored best, so "hawksmore" (11
people) stood for Hawksmoor (676), and a closed twin could take the place off
the list with it. similar.py now drops closed places first and gives the name
most people use, in the best twin's position. Over the seven cities, against
the judged first fives (242,158 slots):

| | same name | same place |
|---|---|---|
| before | 99.9% | |
| now | 91.5% | 98.1% |

Nearly all of the change is a bigger name for a place already listed (17,874
slots, 1,558 pairs of names). The rest follows from it: the bigger name is
marked down less for being known for one thing and moves up, or a place moves
into a slot that two names had shared. A closed twin had hidden 83, and rule 4
below lets 92 back in. Of 100 swaps drawn at random about 5 were two different
places ("one bite omakase" and "omakaseed", "michaels of brooklyn" and
"michaels"): the name test's known error, which used to hide the bigger place
and now hides the smaller one.

## Closed places

`closed.py` decides from what people say (`python closed.py check` scores it on
everything below). A place has closed when:
1. those who say so, plus those who since speak of it only in the past, outnumber
   the people who came after the last such report and spoke of it as open;
2. those who say so are at least a quarter of the people naming it as current
   since the first report (one branch of a busy chain is not the chain);
3. it has not come back: two or more people saying "opened" after half of the
   closing reports were in, and more of them than have said closed since;
4. two people or more say so, by 1's count, if 50 or more have ever named it.

Written on 40 places, then checked on 60 others near the boundary, read before
looking at the rule's answer. 57 could be decided. **It was right on 47 (82%).
Of 36 it called closed 31 were (86%); of 21 it called open 16 were (76%).** These
are the hard cases: of 1,544 places it calls closed, 984 are of this kind and the
other 560 have several reports and little talk of them as open. It handles Ugly
Baby, Absolute Bagels and Gale Street Inn (reopened) and Picnik (reopened, then
shut for good).

Its misses: places that moved or lost one of two branches (Harbord Fish & Chips
moved next door, The Morrison is still in Burbank), and closings only one person
mentioned while others went on recommending the place (Slutty Vegan). An announced
closing counts as closed. Both sets of answers are in closed_read.jsonl.

**Rule 4 was added after the exam**, when a review asked why one person could
drop a place hundreds had named. Read by hand from closed_lone.jsonl: places
that a build some day in the last three years would have dropped on one person's
word, nobody having spoken since, judged by what was said later. Right, of those
that could be decided:

| | rules 1 to 3 (before) | two people always | two people from 50 up (now) |
|---|---|---|---|
| the 40 it was written on (36 decided) | 31 | 25 | 30 |
| the 60 it was checked on (57) | 47 (82%) | 45 (79%) | 47 (82%) |
| one report, 50 people or more: all 48 (46) | 10 | 36 | 36 |
| one report, 10 to 49 people: 36 drawn of 291 (33) | 20 | 13 | 20 |

Asking for two people always is worse: on the first two sets each of its eight
changes that could be decided was wrong, since a small place that shuts is
often mentioned once and never again. Of a busy place one word is mostly one
branch, or a misreading ("Daniel", "Two Boots", "Phil's BBQ"). The price is a
busy place that did close staying on the lists until a second person says so:
Agi's Counter, Hokkaisan and Briny Swine in this snapshot. The line at 50 is
the exam's "popular" tier and was not tuned.

4% to 10% of `final`'s first five answers, by city, are places that have closed.
With them removed `product` scores the same: .902 and .903.

## Good and bad

Good: King Edward (afternoon tea) gets the Four Seasons, Royal York, Shangri-La,
Old Mill and Windsor Arms. Druid (an Irish pub) gets five pubs, four of them Irish.
Samurai Mama (udon) gets five udon places. Shahristan (halal gyro in a gas
station) gets Halal Guys and Gyros & Kabobs first.

Bad:
- **Bao Brewhouse** gets five breweries. It is a bao place; "brewhouse" is in its
  name and people repeat it. No method and no version got this right.
- **Tilt** (arcade bar) gets one arcade bar and dive bars.
- **Crescent City Beignets**, closed itself, gets a bakery that makes beignets
  and then plain ones. In profile's first ten it also meets other closed places,
  because "closed" is one of its few words.
- **King Tut's Hibachi** gets tacos.

**The biggest weakness left** is the place that is two things, or is known by a
word that misleads. One word decides and the other half is lost. It is profile's
weakness, and none of the other four corrects it.

## Limits

- One judge, reading descriptors, dishes and a summary, not the places.
- Price and neighbourhood are not considered.
- "closed" is a word profile matches on. The product drops the closed matches,
  but a better fix is to take the word out of profile.
- The name test still drops Cafe Brazil and Little Brazil for Aroma de Brazil,
  and lists Cherry Street BBQ for "cherry".
- A chain with one closed branch, or two places sharing a name, share one entry.

## The saved runs

49,834 seeds in seven cities, the reserved ones included and unread.

| run | what | seeds answered | matches |
|---|---|---|---|
| `final` | profile + questions, closed places left in | 49,834 | 498,340 |
| `product` | the same without closed places | 49,830 | 497,328 |
| `simple` | profile repaired, closed places left in | 49,135 | 491,350 |
| `simple product` | the same without closed places | 48,632 | 481,283 |

Ten matches for `product`: every popular seed, 99.9% of known, 99.1% of thin.
For `simple product`: 99.98%, 99.4% and 92.6%. All matches of both product runs
have a reason and a comment behind them, and none points at a deleted comment.
In `final` 243 to 1,704 matches a city have neither, since it is kept comparable. `final` and `simple` share 74% of their first fives.

`simple` gives reasons in profile's words only ("both: udon"). `final` adds "Both
come up when people ask for ..." and "Both named under ...".

## What production would need

- **For `simple`**: profile's word vectors and written-profile vectors (an
  embedding only for new words, under a cent), the descriptor shares, the three
  name rules, and each mention's status and timeframe for closings. No thread
  vectors, no fans, no comparisons.
- **For `final`** also the post vectors and questions' run.
- **Time**: profile takes one to five minutes a city, questions 25 to 75 seconds,
  the table of pairs 15 to 55 seconds (less without the other three methods in it),
  the joining, reasons and closures 35 to 101 seconds. Seven cities within an hour
  on four threads. Peak memory here was 1.9 GB (New York).
- **Table**: about 500,000 rows (seed, rank, match, score, reasons, comment ids),
  38 MB as parquet, 22 MB for `simple`. A cache: drop it and rebuild it.
- places.closed is never set in production. `closed.py` could fill it, but it is
  right often enough to stop recommending a place, not to tell a reader it closed.
- The site's rule is one axis and no composite score. `simple` keeps it: one
  method ranks. `final` is a small sum of two.

## Files

`signals.py` all five methods' word on every pair; `combine.py` every version;
`fit.py` and `weights.json` the fitted ones; `names.py` the name test;
`closed.py` closings; `final.py` the saved runs; `sheets.py` blind sheets,
labels and tables; `closed_read.jsonl` the places read for it; `addset.py`, `sets.json`, `labels.jsonl` (the last line for a
pair counts), `agreement.json`, `test_combined.py`.
