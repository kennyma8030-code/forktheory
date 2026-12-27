# How the search queries were written

The set stands for what people type into the search box of a site that ranks
restaurants by what a city's food subreddit says about them. The writer of the
queries did not see any system's results, and whoever tunes search sees only the
dev half: `queries_heldout.json` is scored, never read.

Cities (`sub`), 274 queries: FoodNYC 81, FoodLosAngeles 35, chicagofood 35,
FoodToronto 33, austinfood 30, denverfood 30, FoodSanDiego 30.

## Types (`type`, one per query, the main difficulty)

| type | about | examples of the kind, not to be copied |
|---|---|---|
| dish | 32 | a dish or drink alone, popular and rare; some with "best" |
| cuisine | 16 | a cuisine alone, easy and rare (Uyghur, Oaxacan), or a style (izakaya) |
| cuisine_area | 26 | cuisine and neighbourhood, borough, suburb; nicknames and abbreviations |
| dish_area | 16 | dish and area |
| occasion | 20 | date, birthday, parents in town, business lunch, solo, pre-theatre |
| mood | 14 | cosy, quiet, lively, old school, rooftop, view, hidden gem |
| constraint | 28 | price words and amounts, hours, open now, late, brunch, kids, groups, diet, BYOB, patio, walk-in |
| negation | 26 | a cuisine, area, dish, chain, place, or quality ruled out, in many wordings |
| misspelling | 14 | misspelled dishes, cuisines, areas |
| name | 20 | one restaurant: exact, partial, misspelled, with extra words ("katz pastrami worth it") |
| similar | 14 | like a named place, sometimes elsewhere, cheaper, less crowded |
| combo | 24 | three or more wishes in search-box shorthand |
| long | 16 | one or two natural sentences, up to 200 characters |
| odd | 8 | slang, emoji, a question, words in an odd order, another language |

A third are easy: what a plain search answers well already. Lower case mostly,
as people type; not every query has "best". No two alike, no template filled in
again and again. Named places must be on the board of that city.

## Record

```json
{"id": "nyc-001", "sub": "FoodNYC", "type": "negation", "q": "date night in the ev, not italian",
 "want": "A place suited to a date in the East Village that is not Italian.",
 "must": ["in the East Village", "not Italian"],
 "gold": {"cuisine": [], "area": ["East Village"], "place": null, "similar_to": null,
          "not_cuisine": ["Italian"], "not_area": [], "not_place": [], "not_other": [],
          "price": null, "hours": null, "diet": [], "meaning": ["date night"]}}
```

- `want`: one plain sentence for a judge. `must`: what a place has to satisfy, or it is wrong
  whatever else it is. Wishes that are a matter of degree (cosy, good, fun) are not in `must`.
- `cuisine`: national, regional or plain cuisine kinds in everyday words ("Italian", "Pizza",
  "Seafood", "Barbecue", "Vegan" goes in `diet`). A dish (ramen, birria) goes in `meaning`.
- `area`: the full, usual name of the neighbourhood, borough or suburb.
- `place`: the board's `entity_key` when the person looks for that one place. `similar_to`: the
  same for "like X". `not_place`: keys.
- `not_other`: anything else ruled out, in a word or two ("chains", "omakase", "loud").
- `price`: "cheap", "mid", "expensive", or "<=N" per person. `hours`: "now", "late", or words
  such as "sunday", "breakfast", "monday 22:00".
- `diet`: vegan, vegetarian, halal, kosher, gluten free, an allergy.
- `meaning`: what is left, as short phrases (dish, occasion, mood, quality). Empty when nothing is.

## Beside it

`paraphrases.json`: 40 groups of 2 or 3 wordings of one wish, over all cities and types:
`{"id": "p-01", "sub": "...", "wordings": ["...", "..."]}`. None may repeat a judged query.
Groups are split into halves in the same way (`split`: dev or heldout).

Split: half of each type to dev and half to heldout, balanced over cities, drawn at random
with a fixed seed after all queries were written.
