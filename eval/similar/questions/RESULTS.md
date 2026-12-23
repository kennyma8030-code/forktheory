# questions: alike because people recommend them in answer to similar posts

**On 30 seeds drawn by hash and scored once, good@5 is 0.807 against 0.693 for
the baseline: +0.113, 95% interval 0.027 to 0.207.** On the 129 seeds that shaped
the method it is 0.688 against 0.521 (+0.167, 0.118 to 0.219), and on the fixed
core of 43, 0.721 against 0.605 (+0.116, 0.047 to 0.191). The development seeds
score lower because most were picked to be hard.

One reader made every label (Claude, from the snapshot, blind to which version
gave which match). There is no second reader, so read differences between
versions, not the level.

## The final formula (v8)

1. A place is the set of posts it was named under. Each link weighs log2(1 + the
   people who named it there).
2. A post weighs less the more places it drew (idf), and less the vaguer its
   request. Vagueness is learned, not listed: in posts with four or more places,
   how alike are those places in everything else they are asked for? A ridge fit
   from the post's vector gives the answer for all posts, with each post scored
   by a fit that did not see it.
3. A post that collects closed places ("restaurants we miss") counts a tenth.
4. Two posts are alike by the cosine of their vectors, after taking out the
   city's average post and the 20 directions that tell neighborhoods apart.
   Below 0.1 is nothing; the same post is 1.
5. Two places score the sum over all pairs of their posts. Many posts that each
   say a little beat one that says a lot (power 0.7), and the sum is divided by
   the match's own size (power 0.6), so a place named everywhere is not near
   everything.
6. The final score is half that sum, 0.3 how alike the words are that their posts
   ask for (dish, cuisine, occasion words in titles), and 0.2 the cosine of their
   average posts. Each part is first divided by its own top five for that seed.
7. The seed under another spelling, and one match named twice, are left out by
   name (`names.py`).

A score compares matches of one seed. It says nothing across seeds.

## Rounds

Each row compares a version with the one before it on the seeds that existed by
then. The last two columns are the final set of 129.

| Round | Change | Core before, after | All seeds before, after | Kept | Final set | popular / known / thin |
|---|---|---|---|---|---|---|
| 1 | v1: same post only, posts of 40+ places dropped | 0.605 | 0.605 (43) | baseline | 0.521 | 0.692 / 0.530 / 0.435 |
| 2 | v2: similar posts count too | 0.605, 0.684 | 0.579, 0.667 (57) | yes | 0.594 | 0.746 / 0.600 / 0.519 |
| 2 | v3: idf weights, nothing dropped | 0.684, 0.684 | 0.667, 0.667 (57) | as the base of v4 | 0.583 | 0.746 / 0.596 / 0.498 |
| 3 | v4: many small links beat one large; vague and location posts down; neighborhoods out of the vectors | 0.684, 0.674 | 0.659, 0.673 (71) | yes, within noise then | 0.620 | 0.785 / 0.643 / 0.526 |
| 4 | v5: the place's whole request profile blended in | 0.674, 0.698 | 0.685, 0.715 (85) | yes | 0.662 | 0.808 / 0.717 / 0.551 |
| 5 | v6: learned vagueness instead of word lists; acronyms and short forms caught | 0.698, 0.716 | 0.693, 0.717 (101) | yes | 0.678 | 0.831 / 0.713 / 0.579 |
| 6 | v7: posts whose answers sit in one area count less | 0.716, 0.721 | 0.714, 0.714 (116) | **no** | 0.678 | 0.815 / 0.726 / 0.575 |
| 7 | v8: v6 with closure posts at a tenth, slips of spelling caught | 0.716, 0.721 | 0.678, 0.688 (129) | yes, within noise | 0.688 | 0.815 / 0.743 / 0.586 |

Rounds 6 and 7 brought nothing beyond noise (v6 to v8: +0.011, -0.003 to 0.028),
so the work stopped there. v8 was kept over v6 because it is no worse on the core
and better on the seeds its cause touches (+0.09 on 13, itself not certain).
Counting v3 to v8 alone, no single step is proven; together they are.

The fresh seeds by tier, ten each: popular 0.96 to 0.98, known 0.60 to 0.74, thin
0.52 to 0.70. Wrong answers fell from 13.7% to 3.3%.

## Coverage

All 49,834 seeds get an answer, and all but one New York seed get ten, so coverage
is not the limit; evidence is. (574 of the 498,337 rows have reasons but no comment
id.) Below, the share of seeds with three or more usable posts (not about closures,
at most 60 places).

| City | popular | known | thin |
|---|---|---|---|
| FoodNYC | 1.00 | 0.93 | 0.54 |
| FoodLosAngeles | 0.99 | 0.89 | 0.42 |
| chicagofood | 1.00 | 0.91 | 0.47 |
| FoodToronto | 0.99 | 0.90 | 0.48 |
| denverfood | 0.98 | 0.88 | 0.44 |
| austinfood | 1.00 | 0.92 | 0.42 |
| FoodSanDiego | 1.00 | 0.93 | 0.50 |

That count predicts quality, over the 159 labelled seeds: good@5 is 0.42 with 0 or
1 usable posts, 0.66 with 2, 0.59 with 3 or 4, 0.70 with 5 to 9, and 0.88 with 10
or more. **A combination should trust this method by the seed's usable posts.**

By city, final version, 20 to 26 seeds each and so rough: Austin 0.81, New York
0.81, Chicago 0.75, San Diego 0.70, Denver 0.69, Toronto 0.63, Los Angeles 0.60.

## Good at, bad at

`basis.jsonl` says what each good match rests on. Of 565 good ones in the final
first fives: 413 food, 126 occasion or mood, 26 both, none location alone. It was
expected to be poor for food and is not: most posts ask for a dish or a cuisine.
Bars, music rooms, breweries and views are where it adds what food words cannot.

Good:

- Brigantine: C Level, Coasterra, Tom Ham's (waterfront, near the airport)
- Smalls: Tomi Jazz, Flatiron Room, Bathtub Gin (live music with drinks)
- Little Miss: Seek, Harland, Pure Project (beer), once closure posts were turned down
- Shinnick's, six people: Electric Funeral, Cork & Kerry, Chipp Inn (neighborhood bars)
- El Inka, four people: Latin Taste, Nuna (Peruvian)

Bad:

- Singapore's Banana Leaf: other stalls of the same market, whatever they cook
- Harry's Perfect Pastrami: pizza, because it was named under pizza posts
- Brazilian Bowl, Yahya's: one or two posts about many unlike places
- Organ Grinder, Sweet Jesus: known only from posts about closed places
- Basket Burger: pancake houses, from one pancake post

## An "alike for a date / a group / a quick lunch" filter

Only for popular places. The signal is real: of the 100 places most often named
under date posts, 32 to 42% have romance or dates in more than one in twenty of
their descriptors, against 4 to 5% of all places; for groups 20 to 49% against 4 to 7%, for lunch 28
to 49% against 5 to 8%. But two or more such posts exist for only 28 to 56% of
popular places, 6 to 13% of known ones and 0 to 2% of thin ones (four cities
checked). Kids and special occasions are thinner still. As a badge or a filter on
popular places it would work; as a filter on every place it would mostly be empty.

## What failed

Labelled and dropped: map crowding (v7).

Tried only on the proxy below and dropped there, so weaker evidence: posts about
one named place turned down or dropped, asides in them turned down, posts asking
for "something like X" turned up, sour posts dropped in v3, only recommending
mentions, leaving out prompted mentions, weighing links by how usual the post is
for the place, support from the seed's other matches, the average vector alone, a
steeper weight for small posts, a higher floor, raw vectors, latent dimensions.
Weekly and "what did you eat" threads got no rule of their own: they already end up
at about half the usual link weight and under 1% of all weight (Toronto and
Chicago checked).

Not tried: the comment a recommendation replies to, which may ask something
narrower than the post. The snapshot has no parent ids.

`proxy.py` compares the descriptor and dish words of a seed with those of its first
five, on about 250 seeds a tier in four cities. It chose what was worth labelling
and never decided a version. It leans to food, and it rewards matching closed
places with closed ones, since "closed" is itself a descriptor.

## Limits

- Thin places stay weak at 0.59: with two posts, one odd post decides.
- Seeds after the core were chosen to probe failures. The fresh check is the
  number to quote, and it is 30 seeds.
- One label was found swapped with its neighbour while reading v6 and v8 answers
  (Round the Corner: M&D's and NADC) and corrected. It moved v8 against v6 by
  0.002.
- The spelling rule was added after round 7 was first scored. It brought one new
  pair to label, and came before the fresh seeds were drawn.
- Duplicates still get through where the names share little: Banana Leaf for
  Singapore's Banana Leaf, halal carts described by their corner. 2 of the 150 fresh answers were duplicates.
- Closed places are suggested, and were not marked down for it.
- 456 New York posts have no vector and match only by the same post.
- v1 to v7 were run before later changes to `names.py`. Rerun today they would
  leave out a few more duplicates, so v6 and v8 differ by that too.

## In production

The inputs are there: mentions, thread titles and post vectors, embedded with the
model already used for New York. A nightly job per city would rebuild a table of
seed, rank, match, score, reasons and comment ids. It is a cache and can be dropped
and rebuilt. New posts need embedding; nothing else costs money. A city
takes 25 to 75 seconds and about 1 GB of memory on three threads, New York
included.
Every reason names its posts and carries the comments behind it.

## Files

`data.py` posts and links, `method.py` all versions, `names.py` spellings,
`reasons.py`, `sets.json` seeds by round, `fresh.json` the hash-drawn ones,
`labels.jsonl`, `basis.jsonl`, `scores.py`, `show.py`, `proxy.py`,
`test_questions.py`. Runs are under `RUNS/questions/`; `final/wide/` has up to 50
matches a seed.
