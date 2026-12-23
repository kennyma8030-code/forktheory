# terms: similar restaurants by shared words

Each place is a weighted bag of the words people used for it (`mentions.descriptors`
and `mentions.dishes`). Two places are alike when the bags overlap.

**On 35 fresh seeds drawn by hash, good@5 went from 0.720 (baseline) to 0.846 (final),
a gain of 0.126, 95% interval +0.017 to +0.240.** That set was drawn after the final
version was chosen, and its labels were filed before it was scored.

## The final formula (v7b)

1. **Words.** Every term gets one spelling: plurals, accents, synonyms ("bahn mi",
   "ayce") and rare misspellings are joined. A long term also says the common terms
   inside it, so "detroit pizza" says pizza. "Food hall" and "fast food" stay whole.
   Words for being shut are dropped, since they say nothing about the kind of place.
2. **The name.** Food words in a place's name count as one more person saying them.
   Nobody writes that Boba Life has boba.
3. **Weight.** (1 + ln people who said it) x ln(places in the city / places it is said of).
4. **Other names.** A rare spelling borrows the words of the better known one if the two
   bags agree. The seed's own other names are left out, and each other place is listed once.
5. **Score.** 0.4 x cosine of the two bags + 0.6 x cosine of their *topics*. Topics are 100
   directions from an SVD of all seven cities' bags, which put ramen near tonkotsu.
   Two shared terms are needed, or one if the bags' cosine is 0.3 or more.

## Rounds

good@5, with tiers as popular / known / thin. "Core" is the fixed 42 seeds. "All hand" is
the core and the seven later sets, 143 seeds; every version is scored on the same labels.
The gain is over v1 on those 143, with a paired bootstrap 95% interval.

| Round | Version | What changed | Core | All hand | Gain over v1 |
|---|---|---|---|---|---|
| 1 | v1 | baseline: raw terms, log of people x rarity, cosine | .705 (.76/.80/.56) | .698 (.79/.73/.62) | |
| 2 | v2a | drop the seed's other names, list each place once | .724 (.81/.80/.56) | .712 (.84/.73/.62) | +.014 [+.001, +.027] |
| 2 | **v2** | v2a + rare spellings borrow words | .738 (.81/.81/.59) | .720 (.83/.74/.64) | +.022 [+.006, +.041] |
| 3 | v3a | v2 + one spelling a term | .738 (.84/.80/.57) | .726 (.85/.75/.63) | +.028 [+.003, +.053] |
| 3 | **v3** | v3a + the terms inside a term | .800 (.86/.80/.74) | .762 (.85/.75/.72) | +.064 [+.024, +.106] |
| 4 | v4a | v3 + 60% weight by how telling a term is | .781 (.84/.80/.70) | .754 (.84/.72/.72) | +.056 [+.014, +.098] |
| 4 | v4b | v3 + 100% of it | .762 (.80/.77/.71) | .717 (.81/.67/.70) | +.020 [-.031, +.070] |
| 4 | v4c | v4b + inner terms at half weight | .757 (.74/.81/.71) | .727 (.78/.73/.69) | +.029 [-.017, +.077] |
| 5 | v5a | v3 + square root of people, not log | .800 (.89/.81/.70) | .768 (.86/.75/.73) | +.070 [+.029, +.113] |
| 5 | v5b | v3 + mute only the emptiest words | .805 (.87/.80/.74) | .761 (.85/.74/.72) | +.063 [+.022, +.105] |
| 5 | v5c | v3 + one strong shared term is enough | .795 (.86/.79/.74) | .771 (.85/.75/.74) | +.073 [+.029, +.117] |
| 5 | v5d | v3 + inner terms at half weight | .790 (.84/.77/.76) | .769 (.85/.76/.73) | +.071 [+.034, +.112] |
| 5 | v5 | all four of round 5 | .800 (.84/.81/.74) | .772 (.83/.76/.75) | +.074 [+.034, +.117] |
| 6 | v6 | v3 + "food hall" stays whole | .800 (.86/.80/.74) | .764 (.85/.75/.72) | +.066 [+.025, +.108] |
| 6 | v6a | v6 + 30% topics | .810 (.91/.77/.74) | .787 (.91/.76/.73) | +.090 [+.045, +.137] |
| 6 | **v6b** | v6 + 60% topics | .810 (.89/.79/.76) | .792 (.90/.78/.73) | +.094 [+.049, +.141] |
| 6 | v6c | v6b + v5a, v5c and v5d | .810 (.86/.80/.77) | .793 (.90/.79/.73) | +.095 [+.050, +.143] |
| 7 | v7a | v6b + no words for shut, one strong term is enough | .800 (.87/.77/.76) | .796 (.89/.79/.75) | +.098 [+.050, +.148] |
| 7 | **v7b** (final) | v7a + food words in the name | .790 (.87/.76/.74) | .803 (.89/.79/.76) | +.105 [+.056, +.157] |
| 7 | v7c | v7b + 80% topics | .781 (.86/.74/.74) | .783 (.88/.78/.73) | +.085 [+.032, +.140] |
| 8 | v8a | v7b + square root of rarity | .790 (.87/.77/.73) | .803 (.90/.77/.77) | +.105 [+.053, +.158] |
| 8 | v8b | v7b + reward for covering the whole seed | .781 (.84/.76/.74) | .799 (.88/.79/.76) | +.101 [+.052, +.154] |
| 8 | v8c | v8a + v5a and v5d | .800 (.86/.77/.77) | .810 (.91/.76/.78) | +.112 [+.064, +.162] |

I stopped after round 8: rounds 7 and 8 both moved less than noise.

| Fresh, n = 35 | good@5 | precision | answered | wrong | dup | popular / known / thin |
|---|---|---|---|---|---|---|
| v1 | .720 | .803 | .886 | .006 | .076 | .94 / .69 / .64 |
| v7b | .846 | .865 | .971 | .029 | .018 | .94 / .86 / .79 |

Weighted by how common each tier is among all seeds (60% thin), fresh is .687 to .824.

### How sure this is

- **The core alone does not prove the final version.** On it v7b beats v1 by .086, interval
  -.010 to +.186.
- **v7b over v6b is a judgement call, and the core argues against it.** On the core v7b is .019
  *worse*, interval -.038 to -.005. On all 143 it is .011 better, interval -.008 to +.035, which is
  noise. I kept it because it answers about 2,500 seeds v6b cannot (48,488 against 45,987 of 49,834) and gives fewer wrong answers.
- **Many versions met the same labels.** I tried 23, so the 143-seed gains flatter the later ones.
- **v8c scored .007 higher and was not taken.** That is noise, and it adds three settings.
- **One judge.** I wrote the method and all 2,354 labels. The sheets hide which version gave an
  answer, but I had read earlier failures. The sheets show about the first 120 characters of a place's
  words, so some labels rest on a few terms.
- **The fresh labels were checked for wobble.** A second list of them, copied out with 28 of 271
  different, gives .737 to .851, a gain of .114, interval +.011 to +.223.
- **Later sets were picked to probe failures**, so they are harder than average for the version
  before them. The fresh set is the fairer number, but it is small.

## What failed

- **Weighting terms by how telling they are** (v4). It scored a term by how far the cuisine labels
  of its places differ from the usual mix. "Dessert", "coffee" and "brunch" spread over many
  cuisines, so real kinds were muted, and a wine bar was matched on its one maple cruller.
- **An earlier try at the same, by how alike a term's places are.** "Coffee" and "burger" came out
  as empty as "closed", because the measure followed bag size. Never run as a version.
- **Muting only the emptiest words, and other ways to count people or rarity** (v5, v8a). No change.
- **More topics** (v7c). 80% scored below 60%, on the core and on all 143.
- **Rewarding an answer that covers the whole seed** (v8b). No change.

## Examples

Good:
- `sabrys seafood` (NYC): `abuqir`, `ibn hamido seafood`, for egyptian seafood, whole fish.
- `mitsuwa` (San Diego): `tokyo central`, `nijiya`, for japanese market, bento.
- `valhalla` (Austin): `crow bar`, for metal bar, dive bar.
- `boba life la mesa` (San Diego): no terms at all, now answered from its name with boba shops.

Bad:
- `liberty public market` (San Diego), a food hall: `nolita hall` is right, then it gets beer bars.
- `trilogy sanctuary` (San Diego), a vegan cafe on a roof: gets rooftop hotel bars.
- `wanaag restaurant grill` (Toronto), Somali: gets five Ethiopian places. `xawaash`, which is
  Somali, is 6th. On words alone (v3) it was 1st.
- `highlander house` (Chicago), Polish with one mention of live music: gets five music venues.
- `ans dry cleaning` (San Diego): gets `ans hatmakers`, its own sister shop.

## Limits

- **Thin places are the weak spot**, .76 against .89 for popular ones. With three people's words,
  one side remark is a third of the bag.
- **Topics blur small cuisines.** They put Somali beside Ethiopian, so a real match on a rare word
  can lose to a near one. I found this after the fresh set was used, so I did not tune for it. A
  combination could keep the words' cosine as its own signal.
- **A trait can pass for a kind.** Rooftop, view and live music weigh as much as vegan or Polish.
- **It cannot see price, quality or mood** unless someone wrote the word.
- **1,346 of 49,834 seeds get no answer**, nearly all thin.
- **Closed places appear**, under the shared candidate rule. They were not marked down.
- **The judge does not penalise one place listed twice in an answer.** Step 4 handles most of that.

## In production

A small script, not a view. Steps 1, 3 and the plain cosine could be SQL, but the spelling rules,
name matching and topics are Python. It reads `mentions` and `places` and rebuilds a cache table of
(place, rank, match, score, reasons, comment ids); nothing here is evidence. All seven cities took
about 160 seconds and 0.73 GB on two threads, with the word tables already built. Topics need
relearning only now and then. Permalinks must be suppressed where `was_deleted_later` is set.

## Files

- `terms.py` the versions and the final run; `words.py` spelling; `names.py` which keys are one place
- `label.py` sheets, labels, scores, the fresh draw; `sets.json`, `labels.jsonl`; `test_terms.py`
- Runs: `RUNS/terms/<version>/`, final in `RUNS/terms/final/`, wide lists (up to 50 a seed) in
  `RUNS/terms/final/wide/<city>.parquet`. The final run has the same answers as v7b, with reasons
  and comment ids. Reserved seeds are answered there and were not read.
