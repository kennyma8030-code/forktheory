# How places are judged for a query

One line per candidate. The question: someone typed `q`, meaning `want`. Is this place a good answer?
Judge the place against the wish, from the card (what the database knows of it) and the comments quoted.
General knowledge may settle a doubt about what a place is; it may not replace evidence.

`g`, the grade:
- **3** an answer a knowledgeable local would give: it is clearly what was asked for, and people recommend it for just that.
- **2** a good answer: it fits the wish and breaks no `must`, but it is less known for it, the evidence is thinner, or opinions are mixed.
- **1** a weak answer: near the wish without meeting it (serves the dish but nobody speaks of it, a neighbouring area, right kind of
  place and wrong mood), or people mostly advise against it for this.
- **0** no answer: another kind of place, or it breaks a `must`.

`v`, whether it breaks a hard constraint in `must`:
- **1** the evidence shows it breaks one (wrong area, the excluded cuisine, the place that was ruled out, known to be shut then, clearly too dear).
  Then `g` is 0.
- **0** it does not, or nothing says so. Missing evidence is not a breach: say 0, and let the grade carry the doubt (rarely above 2).

Details:
- Areas: accept the neighbourhood itself and its everyday extent; next door is `g` 1 and `v` 0; another part of the city is `v` 1. A place with
  branches counts when one of them is in the area. The `pinned`/`commenters place it` lines decide, a licence borough is weak evidence.
- An excluded cuisine or dish is a breach when the place is mainly that, not when it is one item on a long menu.
- Prices: $ is a main dish under about $15, $$ 15 to 30, $$$ 30 to 60, $$$$ above. No price known: judge from the comments.
- "open now" means Friday 20:00. Hours unknown: `v` 0 and `g` at most 2 for a query that is about hours.
- "Like X": a stand-in a fan of X would accept, for the reason people go to X, plus whatever else was asked. X itself is `v` 1.
- A closed place (several comments call it closed for good) is at most 1.
- A cuisine or dish alone: popularity is not needed for a 3, being known for it is.
- Evidence against the wish counts as much as evidence for it. A place that several people call loud, packed, touristy or a tasting menu
  only breaks a `must` that rules that out, unless about as many say the opposite (then `g` 1 or 2 and `v` 0). One such comment lowers the grade.
- The kind of place is part of the wish: a truck, stall, bakery or counter is `v` 1 for a sit-down meal when `must` says sit-down, and `g` at most 1
  for a date, a business lunch or a dinner with family even when it does not say so.
- A dish with a modifier ("crispy rice salad"): 3 needs somebody naming that very thing there. The plain dish alone is `g` 1.
- Judge every candidate on its own. There is no quota, and the order of the candidates means nothing.
