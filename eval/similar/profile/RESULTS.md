# Profile: comparing what people call two places, word by word

**The outcome.** On 140 development seeds the final version gets .887 good
answers in five, against .784 for plain term overlap (TF-IDF cosine): +.103,
95% paired interval .070 to .137. On 35 fresh seeds drawn by hash and scored
once it gets .800 against .691: +.109, interval .034 to .183. Take the fresh
number as the expected level; the hand-picked seeds are easier, and the choices
below were made on them.

**The idea as first written did not work.** One short text a place, embedded
and ranked by cosine, never beat plain overlap (r1 and r2 below). What works is
giving each word its own vector and letting two places match on words that are
close without being equal.

## The final version (`r6 text` in recipes.py)

1. Take everything people called a place and every dish they named, counted in
   people, not mentions. What kind of business they took it for (bakery, bar,
   food truck) counts as one more word. Names, neighborhoods, ratings and
   closure words are left out.
2. Weigh each word: the square root of the people who said it, times the square
   root of its rarity in the city. A dish weighs half as much as a descriptor.
   Keep the 40 heaviest.
3. Give each word one vector (qwen3-embedding-8b, 1024 wide), less the average of
   the city's words, so that unrelated words score near zero.
4. Compare two places word by word: both weights, times the square of the words'
   cosine, added up and divided by the two places' own sizes.
5. Add a fifth of the cosine between two written profiles (the 20 strongest
   words as a sentence, less what all profiles in the city share). It only
   reorders places that already share something.
6. Drop the seed and any repeat under another spelling (names.py).

## Every round

good@5: the share of five slots filled with a good answer (label 2 or 3).
"Then" is the score on the seeds that existed when the round was judged. The last
five columns are all versions rescored on the final 140 seeds. The core is 42
fixed seeds.

| version | what changed | core | then (seeds) | TF-IDF then | all 140 | popular | known | thin | kept |
|---|---|---|---|---|---|---|---|---|---|
| tfidf | plain term overlap, the yardstick | .767 | | | .784 | .829 | .787 | .733 | |
| r1 | 12 strongest words as one text, embedded | .738 | .738 (42) | .767 | .776 | .784 | .774 | .769 | no |
| r2 | text opens with what most people call it | .738 | .746 (56) | .779 | .759 | .763 | .778 | .733 | no |
| r3 | weighted mean of the words' own vectors | .790 | .789 (70) | .786 | .804 | .829 | .787 | .796 | yes |
| r4 | words compared pair by pair; no place twice | .848 | .831 (84) | .795 | .844 | .853 | .822 | .858 | yes |
| r5 | what most people say outweighs a rare dish | .838 | .857 (98) | .782 | .859 | .873 | .848 | .853 | yes |
| r6 | looser word matches; kind of business | .871 | .866 (112) | .780 | .873 | .882 | .887 | .849 | yes |
| **r6 text** | r6 and a fifth of the written profile | .871 | .882 (112) | .780 | **.887** | .902 | .896 | .862 | **final** |
| r7 | less of the business kind, log of the count | .881 | .884 (126) | .786 | .887 | .898 | .887 | .876 | no, flat |
| r8 | r7, holding back places known by one word | .881 | .889 (140) | .784 | .889 | .898 | .883 | .884 | no, flat |

r7 and r8 differ from the final version by .000 and .001 (intervals about ±.017),
so the search stopped there and the simplest of the three was kept. That choice was
made before the fresh seeds were drawn.

## Against term overlap

Some of the gain has nothing to do with embeddings, so overlap was also given the
name filter and the same weights.

| on 140 seeds | good@5 | wrong (label 0) | same place again |
|---|---|---|---|
| tfidf | .784 | .037 | .040 |
| tfidf with the name filter | .804 | .040 | .011 |
| tfidf with r5's weights and the name filter | .814 | .039 | .010 |
| final | .887 | .014 | .013 |

- Final less plain overlap: +.103 (.070 to .137). Better on 55 seeds, the same on
  79, worse on 6.
- Final less overlap with the same weights and filter: +.073 (.044 to .104). This
  is what the embeddings, the business kind and the text add together.
- r5 less that same overlap: +.044 (.020 to .070). Only the matching of close
  words differs here, so this is the clean measure of what synonyms and spellings
  are worth.

**Fresh check** (35 development seeds drawn by hash, five a city, scored once):

| | good@5 | wrong | popular | known | thin |
|---|---|---|---|---|---|
| tfidf | .691 | .109 | .800 | .650 | .618 |
| tfidf, same weights and filter | .737 | .131 | .867 | .667 | .673 |
| final | .800 | .057 | .883 | .867 | .636 |

Final less tfidf: +.109 (.034 to .183). Final less the stronger overlap: +.063
(-.017 to .143), so on the fresh seeds alone that second gain is not settled.
Thin places gain almost nothing here (.636 against .618; 11 seeds).

## The score can be trusted as confidence

All 875 judged answers of the final version, development and fresh:

| score | answers | good | label 0 |
|---|---|---|---|
| above .9 | 272 | .97 | .00 |
| .8 to .9 | 216 | .97 | .00 |
| .7 to .8 | 184 | .86 | .01 |
| .6 to .7 | 120 | .78 | .00 |
| .5 to .6 | 52 | .58 | .13 |
| .4 to .5 | 15 | .20 | .27 |
| below .4 | 16 | .12 | .44 |

Saying nothing below .5 would lift the share of good answers among those given
from .887 to .907 (development) and from .800 to .847 (fresh). The cut was read
off these same labels, so check it again. The saved runs are not cut.

## Tried and dropped

On judged seeds: r1, r2, r7, r8 above. Only on pairs already labelled (probe.py,
a filter and not a result): an instruction on the seed's side only, requiring
every word of the seed to be met (steadily worse the more it counted), half or
more of the score from the written profile, 80 words instead of 40, removing the
three strongest directions from the word vectors, other strengths of rarity, and
a larger allowance for places known by one word.

## Good and bad

- schwartzs (Los Angeles): wexlers, arts, daughters, nate n als, morts. All
  delis; overlap was three answers worse.
- hideout (Chicago), a small music venue: liars club, empty bottle, reggies,
  bottom lounge, dorians.
- guac time (New York), fast casual Mexican: chipotle first, then taquerias.
  Overlap got one of five.
- casa yari (Chicago), Puerto Rican with many vegan dishes: five vegan
  restaurants, none Puerto Rican. Overlap got four of five. The worst loss.
- injera beyond (Austin): the city's three Ethiopian places, then two that have
  nothing to do with it (scores .28 and .27).
- miners diner (San Diego), la cocina de mama (New York): one or two vague words
  such as "cheap", and nothing useful comes of it.

## Limits

- **Combinations.** One loud word can take over a place that is two things at
  once. This is the largest weakness left, and two attempts at it failed.
- **Places with almost nothing said.** They get weak answers instead of none,
  unless the score is cut.
- It says two places are the same kind of thing, not that they are equally good,
  priced alike or near each other. Closed places are suggested; the snapshot
  cannot tell, and the combined stage handles it.
- Some spellings of one place still get through (musso frank grill and m f), and
  a few different places are taken for one (toms bbq, toms chinese bbq), which
  costs a suggestion.
- One reader made all 2,509 labels, from what commenters said, without having
  eaten anywhere. Labels were given without knowing which version answered.
- Versions were chosen on the development seeds. Only the fresh check is free of
  that, and it is 35 seeds.

## Files, cost and production

- `RUNS/profile/final/<city>.parquet`: ten matches a seed with reasons and
  comment ids. About 3% of matches have no reason: no pair of words
  close enough to show, with a comment behind each, explains them. Treat those as weak.
- `RUNS/profile/final/wide/<city>.parquet`: up to 50 a seed (seed, rank, match,
  score).
- `C:/Users/km/foodnyc-data/similar/work/profile/final/`: the vectors; README.txt
  there says how to load them.
- Spent: $0.079 of the $0.40 allowed, every round and the final run included.
- To rerun: `python final.py "r6 text"`, then `python -m pytest test_method.py`.

49,834 seeds were run, the held-out ones included and unread; 49,135 got answers.
The other 699 had no usable words. Rescored from these files, the development
seeds give the same .887; the fresh seeds give .794, because one new suggestion
(grams, juniors) was never judged and counts as a miss.
A first answer scoring .5 or more exists for 96% of seeds (94% of thin ones), and
five such answers for 89% (86% of thin ones).

In production this is a table of matches rebuilt from `mentions` by a daily job,
never evidence itself. The job needs an embedding only for words it has not seen,
which costs under a cent, and takes one to five minutes a city and under 1 GB of
memory. Every
reason carries comment ids, so a match can click through to its comments; the
site must still hide links to comments deleted later.
