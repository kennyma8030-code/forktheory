# NYCEats — algorithm spec

Supersedes the working notes where they conflict. Everything under **Decided**
is settled and measured; **Open** is still unresolved.

---

## Pipeline

```
Arctic Shift  ->  comments + threads  ->  mentions  ->  derived scores
   (raw)          (append-only)          (LLM)         (recomputable cache)
```

Only `mentions` and the raw tables are truth. Every score is a cache that can be
dropped and rebuilt.

---

## Decided — ingestion

**Source: Arctic Shift.** Reddit's `.json` API is WAF-blocked and OAuth
registration requires manual approval since late 2025. Arctic Shift retrieves via
the official API, captures ~20s after posting, and re-captures at 36h.

- Collect the seven largest city food subreddits (`subreddits.py`) into the
  same tables, told apart by `subreddit`. Every reader of the corpus
  filters on `subreddit` first. Extraction reads the subreddits it is told
  to (`EXTRACT_SUBREDDITS`, r/FoodNYC by default), and scoring scores every
  subreddit that has mentions, each on its own (see scoring).
- Poll `/comments/search?subreddit=X&limit=100&sort=desc` per city, paging
  back until the page is 8 hours (`POLL_LAG_HOURS`) behind the newest
  comment the previous poll of that city saw (kept in memory, seeded from
  the table at boot -- not the table's max, which thread pulls and the
  backfill move ahead of the poll). The lag is because Arctic Shift
  publishes out of order: comments turn up as much as 8.8 h (p99) after
  newer ones, and stopping at the previous newest lost ~1%. Interval sized
  so the busiest hour of the past week fills half a page, clamped to
  10–60 min. Which cities are polled: `POLL_SUBREDDITS`, default all seven.
- Every boot resumes a per-subreddit backfill cursor in the background.
  Only r/FoodNYC by default: another city's history is swept only when
  `BACKFILL_SUBREDDITS` lists it and `BACKFILL_YEARS_OTHER` is not 0, and
  stops once the database passes `BACKFILL_MAX_DB_MB` (3,500). A city that
  fails three times in a row goes to the back of the queue rather than
  stalling the rest.
- Paging forward (backfill, thread pulls, re-sweep) asks for
  `after = newest - 1` and drops ids already seen: `after` is exclusive, and
  `after = newest` lost the rest of a page's last second.
- Settling scores, a re-sweep of each city's last 48 h (every 6 h, never
  before the city's oldest stored comment), extraction, the scoring refresh
  (after any extraction, and at least every 6 h) and embedding run on one
  30-minute timer of their own, not per city poll.
- Unknown thread -> fetch the post, then every comment in it, before inserting.
  A post the archive does not have yet (posts can trail their comments by
  ~20 h) is asked for again on later polls for 48 h; when it appears its
  whole thread is pulled.
- Dedup on the `t1_`/`t3_` fullname. All inserts idempotent.
- History available back to 2014-08-24 (~747k comments, ~47k posts).

**Score settles once, at 40h** (`db.SETTLE_HOURS`). Arctic Shift's second
pass, at 36h, is the only update; re-fetching later returns the same number.
Asking a few hours after it leaves room for that pass to land late. Comments
and posts alike (posts' score, `upvote_ratio` and `num_comments`), each
tracked with `score_settled`. An item already past 40h when it arrives came
with its final numbers and is stored settled, flagged deleted already if
its record says so (below).

**`was_deleted_later`** flags comments and posts gone from Reddit. Required
for the permalink click-through rule — never link evidence that 404s. Arctic
Shift keeps a deleted item and returns it with its text replaced by
`[deleted]`/`[removed]` in place of its body or selftext, so that is a
deletion; the text we stored is kept. An author of `[deleted]` alone is not
one (a deleted account leaves its comments up), nor is a post's
`removed_by_category` (a post a moderator removed keeps its thread page).
An item the re-read does not return stays unsettled and is asked for again,
once a pass, for 48h (`db.SETTLE_MISSING_HOURS`); then it is settled and
flagged, the protective rule: never link evidence that may 404.

**Edits are ignored, on purpose.** The settle re-read takes scores and
deletions only; a comment's body and a post's selftext stay as first stored,
and nothing is extracted again for an edit. A mention stays tied to the text
it was read from, which is what its click-through shows.

---

## Decided — extraction context

A comment alone is not enough context. Pass:

1. **Post title** (~61 chars avg)
2. **Post selftext** (~1,087 chars avg, present on 82% of posts) — carries the
   real ask: budget, neighborhood, what they've already tried
3. **Immediate parent comment** (~82 chars avg)

**Not the full ancestor chain.** Measured on a 215-comment thread: 70% of
comments are top-level, and only 15 of 215 sit deeper than one reply. Walking to
root costs tokens and usually lands on something unrelated.

`selftext` dominates the prompt. If cost matters, truncate it or extract
per-thread instead of per-comment.

This is the old extractor's input (`prompt.py`). v6 replaces it once switched
on (next section): the benchmark's review traced most missed mentions to the
place being named above the parent or past the post cut, so v6 passes up to
five ancestors.

---

## Decided — v6 extraction

Built in `extract_v6.py`, `prompt_v6.py`, `anthropic_v6.py` and
`extract_v6_schema.sql`, from the benchmark on branch `extraction-v6`
(`eval/prompts/v6_DESIGN.md`, `eval/review_v6r4/`). Off until the owner
switches it on; the handoff is `docs/handoffs/extraction-v6.md`.

**Exactly what was benchmarked.** Comment mode, round-4 prompt (hash
`979dcd6b9267`; post mode `436d834d7edd`). The prompt, schema and v6-to-legacy
mapping are the branch's files copied byte for byte into `prompts_v6/`, and
`tests/test_prompt_v6.py` pins their hashes and diffs them against the branch.
Model `claude-haiku-5-5`, adaptive thinking, effort `medium`, strict
`json_schema` output (nullable unions as `anyOf`), `cache_control` on the
system prompt, `max_tokens` 16,000, no sampling parameters. The benchmark's
code validators are not used at medium. Key: `EXTRACT_ANTHROPIC_API_KEY`,
and optionally `EXTRACT_ANTHROPIC_BACKUP`, a second key on its own balance:
when the key in use is refused as out of spend the other takes over, in
either direction, and `extraction_key` stores which one is in use. A batch
is always read with the key that submitted it. Nothing else.

**Input.** `<post_title>`, `<post_body>` (cut at 1,200; `author="you"` when
the commenter wrote the post), `<thread_above>` (up to five ancestors, oldest
first: the parent cut at 1,500, the rest at 300, labelled OP / you, earlier /
another user, deleted and missing ones marked), `<comment_to_extract>` with
`>` quotes marked. Rows are read from the database the way the benchmark's
builder read them, and `tests/test_extract_v6_db.py` checks the bytes match.

**What is extracted.** The run's subreddits (`EXTRACT_SUBREDDITS` or
`--subreddit`; r/FoodNYC by default). Every comment that is not
`[deleted]`/`[removed]`/blank, however short ("keens" and "+1" are evidence;
the old `length > 15` cut is gone). Every post, in post mode (title plus body
cut at 4,000), whose mentions name the thread instead of a comment.

**Storage.** v6 rows go into `mentions` beside the old ones, which are never
touched: `schema_version = 6`, the v6 fields as columns (levels as -2..2,
kind, opinion, experience, avoid, dish opinions, notes, tags, timeframe,
trend, status, price), each mention's raw JSON, and the legacy columns filled
through the benchmark's adapter so scoring reads v6 rows unchanged.
`extraction_state` is the v6 cursor (not `comments.extracted_at`, so both
extractors can run at once) and keeps the model's whole answer per item.
Chains are kept with `is_chain` instead of deleted; excluded kinds (grocery,
brand, venue, company, other) are kept with their kind.

**One switch for readers.** scoring, resolve and the API read `live_mentions`,
a view over `mentions` chosen by the one row in `extraction_settings`:
`legacy` (default: exactly today's rows) or `v6` (v6 rows minus excluded
kinds, chains.txt names and post mentions, which scoring cannot place yet).
`extract_v6.py --read v6` flips it and refreshes. Separately,
`EXTRACT_VERSION=v6` makes the poller extract new rows with v6.

**Failures.** max_tokens, refusal and invalid JSON are the item's: retried
once, then parked with a coded `extract_error`. A 4xx other than 429 stops
the pass and marks nothing. 429/5xx back off, then stop the pass if they
persist. Spend is capped by reserving each request's worst case (16k tokens
out, all input as cache writes) before it is sent, and again before any
retry after a timeout that may have been billed. That cap is per process;
`--ceiling-usd` / `EXTRACT_CEILING_USD` caps all v6 spend ever: before every
submission, spend recorded in the database plus every batch still in flight
there plus the request's worst case must fit, so a restarted process cannot
spend past it, and reaching it exits 0. A batch or call that costs more than
was held for it, or recorded spend over the ceiling, trips a wire that stops
the run (exit 5; a direct call only trips under a ceiling, so the poller
logs it and goes on). A model without a full, non-zero price list never
starts. Unattended runs go through `extract_runner.py` in a Railway service
of their own, deployed with `railway up` from a copy whose `railway.json` is
`railway.extract.json`. It requires both caps: `EXTRACT_RUN_USD` caps one
attempt (cut to what the ceiling leaves), `EXTRACT_CEILING_USD` is the total
across restarts. `--reset-hash` deletes recorded cost and so loosens it. A batch submission whose
outcome is unknown is never resubmitted; it stays pending until matched to
the API's batch list. One v6 run at a time, by advisory lock.

**Thread mode (built, not yet chosen).** `extract_v6.py --mode thread` sends
a post and up to ~25 of its comments as one request, to fit the backfill in
the owner's budget; it is benchmarked offline first
(`docs/handoffs/extraction-v6-thread.md`). Same cursor, same mention rows,
its own prompt hash (`bcd9f96bfd29`: round 4's thread prompt plus a
`<post_item>` section, replies to quoted comments pointing to the quote, and
two comparison lists). `better_than` / `worse_than` hold the places a comment
ranks this one above and below, by the names it uses (not resolved keys):
`[]` means none, null means the prompt did not ask, which is every item read
under the earlier hash `d92ec8610d8c`; those stay live and are not re-read.
Whole reply groups (a top-level comment and its
replies) are packed to a soft budget of 15 items or 3,000 tokens; only a
group over 25 comments is split, between branches. A chunk whose comments
hang under comments outside it quotes their whole ancestor chain. A chunk's
own comments are cut at 6,000 characters, quoted ones at 1,500 (rendering
only: the hash is unchanged); `--redo-cut-before T` re-extracts the comments
read with the old 1,500 cut before T and replaces their mentions; a redo
chunk of several that fails has each of its comments retried in a chunk of
its own. A comment over 3,000 characters is always a chunk of its own: dense
lists in busy chunks came back empty or short. The post is
item `[0]` of a thread's first chunk while it is due, else context. Comments
already done, and deleted ones, are context only. A chunk whose answer is no
use (cut off, refused, not JSON, not storable) is split in half once; a half
that fails sends its items one at a time in comment and post mode. A chunk a
batch lost for other reasons (expired, an API error) is resent as it was.
Effort medium by default, `max_tokens` 32,000.

**Live extraction: one batch run a day.** `extract_runner.py`, a Railway
cron job (`0 9 * * *` UTC), runs thread mode through Message Batches over
every thread with anything not yet extracted, chosen by state rather than a
time window: posted at least 48 hours ago (`EXTRACT_MIN_POST_AGE_HOURS`;
a younger thread is not touched at all, so it is read once, whole, with its
first two days of comments), on or after its subreddit's floor
(`EXTRACT_SINCE`, required, one floor per subreddit taken or `all` said
outright: r/FoodNYC from mid-2025, the older backlog left on purpose), in
`EXTRACT_SUBREDDITS` (r/FoodNYC by default), newest first. No upper bound
on age: what a missed day, a cap or a failure leaves is the next run's, and
a late comment on a thread done before goes out with only itself numbered,
under the post and its quoted ancestors. A run caps itself at
`EXTRACT_RUN_USD` under the `EXTRACT_CEILING_USD` total, re-attaches any
batch an earlier run left in flight before sending anything, and after a
spend tripwire does nothing (exit 0, loudly) until a person names the batch
as seen. The redo of cut comments takes the run's subreddits too, as do
comment and post mode. The prompts are written for New York ("a New York
City food subreddit", places outside the five boroughs are not mentions,
"best in NYC"); an item of another subreddit gets the same prompt with
those places rewritten for its city (`subreddits.CITIES`,
`prompt_v6.prompt_for`), under a hash of its own, in every mode.
r/FoodNYC's prompts and hashes are unchanged. The other cities' prompts
have not been graded. Their mentions are scored like New York's, on their
own city's board (see scoring).

**Names in other scripts.** `normalize_entity` keeps the letters of other
scripts when the Latin rules leave only a fragment: no key at all (불짬뽕,
which used to store no mention), or, for a name with letters of another
script, a key with no letter ("산수갚산 2" was "2") or only generic words
(`extract.GENERIC_WORDS`: "불짬뽕 NYC" was "nyc"). Latin letters with no
decomposition are kept there, folded the usual way (ß is ss, ø is o). A key
with a word of its own is kept, so bilingual names ("Xi'an Famous Foods
西安名吃", "游子老鸭粉丝馆 Yozi") still match the city's list, and no purely
Latin name changes key. Stored rows are not re-keyed.
`extract_v6.py --restore-unkeyed --yes` stores, from the answers on record,
the mentions dropped for an empty key.

Known limit: a key in another script is never `prompted` (scoring.sql's
"did the thread name the place?" flattens title and selftext to a-z0-9).
Accepted, and rare. Teaching it other scripts would mean a SQL copy of the
key rules, which would drift from extract.py, and CJK text has no spaces
between words to match a key against.

---

## Decided — storage

Two raw tables (`schema.sql`): `threads`, `comments`.

- Rows are appended, never deleted, and their text never changes. What
  changes in place is what the settle re-read learns: scores and
  `was_deleted_later`. The posts' columns for it (`threads.score_settled`,
  default true, and `threads.was_deleted_later`) are added by
  `migrations/live_extract.sql`, applied by hand (`psql -f`) before the web
  app or the poller is deployed: the feed names `was_deleted_later`
  outright. That file is only the ALTER; schema.sql has the same, and on the
  new poller's first boot also marks, once, the posts collected live up to
  the deploy to settle (first seen less than 40h after they were posted).
- `comments.thread_id` is a real FK; the poller guarantees the post exists first.
- `comments.parent_comment_id` is **not** a FK — 56% of replies arrive before
  their parent. `fill_tree` resolves `root_comment_id` and `depth` after insert
  with a recursive CTE, and self-heals when late parents land.
- Facts get copied in (`restaurant_raw`), conclusions get referenced
  (`entity_id`) so re-resolution never destroys evidence.

---

## Decided — scoring

**One board per city.** Every subreddit with live mentions is scored, in
the same views, and a place is `(subreddit, entity_key)`: r/FoodNYC's
"joes pizza" and r/FoodLosAngeles's are two places. Everything a place is
measured against is its own subreddit's: the activity its volume and
momentum are a share of, the city mean its aspects are shrunk toward, the
percentiles its badge is cut at. Names resolve against the city's own
restaurant list (`places`: `restaurants` for New York, `city_restaurants`
for the rest) and its own `alias_overrides` and `excluded_entities` rows,
which carry a `subreddit` (rows from before are New York's). The API takes
`?subreddit=` on every route, r/FoodNYC when it is left out, and
`/api/cities` lists the subreddits that have a board. The constants below
were tuned on r/FoodNYC's volume and are shared by every city until one
shows it needs its own.

Unchanged from the working notes:

- **Volume** — decayed mention count, half-life ~180d.
- **Momentum** — 7d decayed count ÷ volume. Cancels "famous", leaves "changing".
- **Lazy decay** — store `(value, last_updated)`, shrink on next touch. Do the
  shrink-and-add in one `on conflict do update` so concurrent mentions can't
  clobber each other.
- **Weighting at mention time** — per-author cap, `N/sqrt(N)` thread divisor,
  momentum floor ~5 weighted mentions, separate "new" label for no-baseline
  entities.
- **Price is two fields** — `expensiveness` (fact) and `value` (opinion).
- **Aspects** — per `(entity, aspect)` decayed `W` and `S`, mean `S/W`, shrunk
  toward city mean. Missing renders as absent, never neutral. A 0 is "mixed".

### Upvotes (new)

**Score does not multiply volume.** Volume measures attention; a mention is a
mention.

Score weights the **aspect sentiment** mean only:

```
w = 1 + log(1 + max(score, 0))
```

Log-compressed, or one +347 comment outweighs 300 others. Floor negatives at 0.

Caveats: 49% of comments sit at score 1, so it adds signal for a minority. And
score partly measures *posted early*, not *is right* — the same correlation the
thread divisor already fights.

**`controversiality`** is Reddit's own mixed-vote flag. Free input to the
deferred polarization work, though it describes the comment's reception rather
than the restaurant's.

### Keeping the scores up to date

`refresh.py` owns this. Only `mentions` and the raw tables are truth; the
scores are ordinary tables rebuilt from them, a city at a time.

- **What changed is written down, not looked for.** Triggers (`changes.sql`)
  leave a row in `score_changes`, in the same transaction, for every mention
  added, edited or deleted, every comment read again, voted on, settled or
  deleted, every merge, exclusion, cuisine label and list loaded, and every
  summary, detail or picture (which no score reads, but the serving tables do).
- **A refresh takes in only those** (`refresh.refresh_views`): it weighs the
  changed mentions again, and the others of the same places, whose thread and
  author discounts they move (`change_mentions`), then scores that city. The
  poller asks every half hour; with nothing written down it is over at once.
  New votes alone wait for the city's next refresh.
- **Once a day for the decay** (`REFRESH_DECAY_HOURS`, 24), every city is
  scored again though nothing in it changed, from `mention_weights` alone.
  Decay moves no place past another in the same city by volume: every place
  fades by the same factor. What a day moves is the pull of the city mean on
  an aspect, and the mentions that leave momentum's windows of 14 to 365 days.
  Measured on December 27,
  2026 over all seven cities, a day alone changed no place's rank by volume
  and no aspect score by more than 0.0013; it changed 42 rising or falling
  marks (536 were showing), 28 of 7,455 badges and 9 flags, while the rating
  still had a window of a year to leave. After a week those
  are 184, 85 and 79, which is why a day is the longest a city waits.
- **A file that changed is built beside the live tables** (`refresh.apply_sql`,
  every poller boot): in the schema `scoring_next`, then swapped in by one
  transaction of a few milliseconds. If a build fails the tables before it stay,
  and the poller polls on and tries again after an hour, then two
  (`poller.build_scores`). `scoring_mentions.sql` is the only file
  that reads the raw tables, so a change to a formula in `scoring.sql` or
  `scoring_v2.sql` rebuilds from `mention_weights`. Changing what the board
  reads (`live_mentions`, `read_version`) builds everything again.
- **Same answer either way.** `tests/test_refresh_incremental.py` adds, edits,
  deletes and merges at random and compares the tables, row by row, with the
  materialized views they replaced (`tests/oracle_scoring`).
- **The tables the site reads follow each city** (`serving.py`). What each was
  made from is kept per city (`serving_cities`): a city that fails stops no
  other, and the site answers it from the plain queries until it is right
  again. Scores somebody else moved are noticed by their time
  (`scoring_clock`), and that city's tables are built whole by the next pass.
- The extract-runner does not refresh (`--no-refresh`): it is deployed by
  itself and may hold older scoring files. The poller takes its mentions in.
- One refresh at a time, whoever asks (an advisory lock, `app/locks.py`). It
  works in small transactions and can be stopped anywhere: the rows asking for
  the work go only when the work is stored.

### Rating and recommenders (new, v6)

Built in `scoring.sql` section 8 (`rating_params`, `rating_mentions`,
`place_voices`, `place_recommenders`, `place_category_voices`,
`entity_rating`, `entity_category_rating`), served by `/api/boards`,
`/api/restaurants/{key}/voices` and a `rating` object on ledger rows and the
detail page. Reads v6's columns, so it needs `live_mentions` in v6 mode.

**Why.** 44.5% of v6's positive mentions are bare recommendations, a name
dropped with no judgment (`opinion = 'endorse'`). Counted as praise they put
the median place at 90% positive and 361 places at 100%; over stated opinions
only the board is about 74.5% positive. So the rating and the volume come from
different signals: stated opinions make the rating, and a bare endorse is
volume only. It can never change the rating, not even by being someone's
latest word.

**Window and exclusions** (`rating_mentions`, one row per mention, shared by
everything below). All time: `window_days` is 0, and a number there would
count only voices that recent (`rating_from`). It was 365 until December 27,
2026. That left a third of the places with 30 comments without a score, most
of what was said of them being older, and with no new comments arriving every
day took more scores away. All time gave 11,977 places a score instead of
7,445 and took none away; half of the old scores moved by less than 0.32 out
of ten, and 13% by more than one. A place that has changed lately is slower to
show it (GitHub issue #29). Left out:
everything `live_mentions` already leaves out,
`excluded_entities`, and mentions the model marked `status = 'closed'`
("RIP Florent" nostalgia was ranking shut places). AutoModerator is dropped;
`[deleted]` counts once per comment.

**What a mention says**, tested in this order:

| voice | rule |
|---|---|
| neg | `avoid` ("skip it"), whatever else it says, so a warning is never a recommendation. Its level is made negative: `least(coalesce(level, -1), -1)` |
| endorse | `opinion = 'endorse'`, whatever level it carries |
| pos | `opinion = 'stated'`, overall level 1 or 2 |
| neg | `opinion = 'stated'`, overall level -1 or -2 |
| neutral | `opinion = 'stated'`, overall level 0 |

A mention with none of these (a fact, a question, a remark on the wait alone)
is not a voice and never hides an earlier one.

**Past mentions.** v6's `timeframe = 'past'` mostly marks a verdict on how a
place used to be. A read of 60 production mentions with a level (Nov 3) found
52 historical ("I used to love it", "it was great back in the day") and 8 the
commenter's view now. Rule 9 of the prompt says levels are what the commenter
thinks now, and where the text says the place changed, `trend` says which
way. So `rating_mentions.past_sign` is -1 for `trend = 'declined'` ("it was
better before, now it's mid"), +1 for `'improved'`, 0 for a past mention with
no trend and null for one that is not past, and a level (the overall voice,
an endorse reading as +1, or any category's) counts only when its sign times
`past_sign` is 1, or `past_sign` is null. In the sample that kept 3, all
current, and dropped 57, of which 5 were current. An avoid is a neg whatever
its timeframe: "used to be my spot, skip it now" warns readers off today.
Known limit, with the prompt (GitHub issue #3): a
present-day view the model tagged past without a trend is lost, about 1 in 12
past mentions.

**One voice per person per place, picked twice**, because the two axes ask
different things:

- **Rating** (`place_voices`): each person's latest *stated* voice (pos, neg,
  neutral). A later bare endorse does not replace it.
- **Volume** (`place_recommenders`): each person's latest voice of any kind.
  Two mentions of one place in the same comment (two spellings that resolve
  together) tie on time; the stated one wins. A **recommender** is a person
  whose latest voice is a stated pos, or a bare endorse from someone whose
  latest stated voice is not a neg: a detractor who later only names the
  place has not changed their mind, and a latest voice that is an avoid is a
  neg, so never recommends.

**Per place** (`entity_rating`, a full join of the two passes so a place keeps
its row whichever holds it): pos, neg, neutral and `superlative` (latest
stated level 2) from the rating pass; `pct_pos = pos / (pos + neg)`; `lb` =
its Wilson lower bound at z = 1.28. The API's `neg_share` is `1 - pct_pos`,
kept for compatibility and not stored.
`recommenders` and `endorse` (the recommenders whose latest voice is a bare
endorse) from the volume pass. recommenders is not pos + endorse: someone who
praised a place and later only named it is one pos and one recommender.
**Rankable** at 10 or more stated non-neutral people (`min_rated`).

**Categories** (`entity_category_rating`): taste, value, service, atmosphere,
wait. Each person's latest *stated* level for that category, by sign (a level
on a bare endorse is left out, as overall). pos, neg, pct_pos and lb as above;
rankable at 8 non-neutral people (`min_category_rated`).

**Badges**, one column, cut at percentiles at every rebuild so they keep their
meaning as the corpus grows. The lines are taken over rankable places the
boards can show (not on the city's chain list, not closed), then every
rankable place is badged against them:

- busy: recommenders at or above the top 10% (`busy_pct = 0.10`)
- share_line: median `lb` (`share_pct = 0.50`)
- gem_line: 85th percentile of `lb` among rankable places that are not busy (`gem_pct = 0.85`)
- `consensus` = busy and lb ≥ share_line; `overhyped_mixed` = busy and lb <
  share_line; `hidden_gem` = not busy and lb ≥ gem_line; otherwise none.

Measured Nov 4, 2026: 1,319 rankable places; busy at 76 recommenders,
share_line 0.661, gem_line 0.823; 80 consensus, 52 overhyped / mixed, 177
hidden gems.

**Boards.** Each ranks by one value; the rest are filters. Top (shown as
"Highest rated"): every place with a stated pos or neg, by lb, with no floor
of its own. lb is what keeps thin evidence down the list rather than off it:
1 for 1 is 0.38, 10 for 10 is 0.86, 50 of 52 is 0.91. Popular: by recommenders, among places with lb ≥ share_line. Hidden gems:
by lb. Category boards: by the category's lb, among places rankable in it.
Overhyped / mixed is a badge, not a board. There is no Divisive badge.

**Click-through.** `place_voices`, `place_recommenders` and
`place_category_voices` keep the one mention each person was counted by, so
every count lists exactly its comments (`/voices?voice=pos` totals the card's
pos, `voice=opinions` its pos + neg, the people `pct_pos` and `neg_share` are
shares of, `voice=recommenders` its recommenders), with permalinks suppressed
where `was_deleted_later` is set.

**Rollout order.** The web app reads these views and never builds them.
Apply the scoring files first (`refresh.py --apply`, or the poller's boot), then
deploy the web app. A web app that finds them missing (deployed first, or
after a rollback dropped them) serves `rating: null` on the ledger and the
detail page and 503 on `/api/boards` and `/voices`, rather than failing. It
looks again every 5 seconds while they are missing (every 30 while they are
there), and at once after a query finds them gone.

Known limits: v6 codes lukewarm words (fine, meh, mid) as knocks and almost
nothing as neutral (0.6%) (the prompt fix is tracked separately). Generic keys
("grill", "modern", "joes") still merge several places; that is identity's
problem (resolve.sql), not the rating's.

---

## Decided — the lists are answered from memory

The ledger, its pins, the rating boards, one place's row, the names, the
filters' values, the neighborhoods, the cities and the first page of the feed
are answered by the web process itself, not by a query. After each refresh
`serving_lists.sql` packs every city into one row of `list_packs`; each web
worker loads them at boot and whenever a newer one is there (it looks every
five seconds, from a thread of its own), and ranks in Python
(`app/lists.py`, `app/pack.py`). It is a **cache**, like every score:
dropping the tables loses only the time to build them, a few minutes.

* **The definitions stay in SQL.** What a pack holds comes from the scoring
  views. Only the counting, ordering and filtering that a request asks for is
  written twice, once in `app/queries.py` and once in `app/pack.py`, and
  `tests/test_app_lists.py` asks both the same questions. Change a sort or a
  filter in both.
* **What is exact.** A pack holds the time of every mention of the last two
  years, so counts and series are worked out when they are asked for and not
  at the refresh, for windows that end at the last whole hour: the same for
  every worker, or a browser would seldom hear that it has the answer already.
  The finished answer is then kept (`app/ready.py`) until the hour, the city's
  pack or a table beside it moves, so a list and its pins are always of the
  same hour. "Open now" and a map area are never kept.
  Scores, badges and names are as of the last refresh, as they always were.
* **A tie in the rising list** goes to the higher count, then the name. The
  old ranking took a rounded square root, so of two equal rises one could
  come out larger by a rounding error.
* **A topic** (`?topic=`) is looked up in `list_places` and `topic_packs`,
  which are read when asked for and not held.
* **What a mention says is read once.** `list_places` holds, a row a place,
  what the lists need of `mentions` that the scoring tables do not carry (the
  words a topic is looked for in, the neighborhoods named, the tags behind
  "date night" and "drinks"). A refresh reads only the mentions that are new; the
  first build reads them all, a city at a time and ten thousand at a time.
* **How old is too old.** Each city's pack is judged by the scores it was made
  from: `serving_cities.scored_at` against `scoring_clock.as_of`. Not by the
  newest mention, because scores fade and are worked out again on days when
  nothing new is written. Scores more than three hours old that the pack is
  not of mean nobody is making packs, and that city alone is answered from
  the views.
* **Without the packs** (not built yet, another format, unreadable, too old,
  `LISTS=off`) the same routes ask the scoring views, slower. **Without the
  database** the lists go on as they were last read. Both, and a database that
  has said nothing for 30 seconds, make `/healthz` say `degraded` and name the
  city or the cause, with status 200: restarting a worker would lose what it
  holds.
* **A database that hangs** (`app/db.py`) keeps no thread for long: a
  connection is made in 4 seconds or not at all, a statement unanswered 2
  seconds past its own time limit has its socket shut from this side, and
  whoever comes next is told 503 at once until one request in every 2 seconds
  finds it back. At most 48 requests are at the database or waiting for it, of
  140 threads, so what is held here is always answered, and `/healthz` within
  2 seconds in every state.
* **The admin's refresh** is a row in `refresh_request`, which the poller looks
  at every 30 seconds and which it runs. The site only asks: the work takes
  more memory than its container has. Without that table, on an older poller,
  the answer is that the next pass will take it.
* **A deleted comment** leaves the feed's first page at the next look (five
  seconds), and the pages below with the places' pages (`app/pagecache.py`).
* **To check** a change on a copy of the real data:
  `tests/lists_compare.py` puts random questions to the lists and to the
  views and prints where they differ.

---

## Decided — what a returning browser already has

* **The page itself is kept for a day** (`app/pages.py`) and asked after
  behind the reader's back once it is up (`frontend/index.html`), so a repeat
  visit waits for no trip to the server. The price: the first opening after a
  deploy can still show the old page, on the old files, which that browser
  has. A page that names a file it does not have loads itself again, once.
  The page holds nothing about its reader; without access its first request
  is refused and it goes to the password page.
* **Every answer** it holds is shown at once and asked about behind it
  (`frontend/src/lib/keep.ts`), unless it is over a week old.
* **Where the map's names stood** (`frontend/src/lib/mapNames.ts`), so that
  the faces, which keep clear of them, need not wait for the map to draw them.

---

## Decided — semantic search embeddings

Vectors for semantic search are a **cache**, like every score: three tables
(`comment_embeddings`, `thread_embeddings`, `embedding_errors`) that can be
dropped and rebuilt with `embed.py`. They are never columns on `comments`.
The model was picked by the benchmark on branch `worktree-agent-abf6969e5737447f0`
(`eval/embeddings/RESULTS.md`).

**What is embedded here.** Only r/FoodNYC (`subreddits.HOME`), so both
candidate queries filter on `subreddit`. The index below knows nothing of
cities, and another city's rows in it would slow Ask and spoil what it finds.
The other cities' comments have vectors too, made for "similar places" and
kept on the owner's computer; search has them as codes (next section).
- **Comments.** Every comment with at least one `mentions` row (under any
  prompt hash) whose body is not `[deleted]`/`[removed]`, about 97k. The text
  is thread title, a blank line, then the comment body. No parent and no
  selftext: selftext is shared by the whole thread and would pull its comments
  together. One vector per comment. Search groups by restaurant through
  `mentions` when it reads, never at embed time.
- **Threads.** All of r/FoodNYC's, about 44k. The text is the title, a blank line,
  then the selftext cut to 1,500 characters (blank if removed).
- **Nothing is filtered at embed time** for `excluded_entities`, unresolved
  names, `is_negated` or `reference_only`. Those move with identity decisions
  and prompt versions, so filtering them belongs to the query.

**The model.** `qwen/qwen3-embedding-8b` through OpenRouter, pinned to one
DeepInfra endpoint with no fallback. DeepInfra and Nebius disagree (cos 0.9976).
The pin is the endpoint's exact tag, `deepinfra/us` (`order` and `only`),
plus its quantization label, `unknown` (`quantizations`), as OpenRouter's
endpoint listing gave them on 2026-10-19. A bare `deepinfra` would match
every DeepInfra endpoint, so a second region or a quantized variant could be
mixed in while the response still said DeepInfra. The response names only
the provider, so that is all `embedding.py` can check on the way back; the
tag and quantization rest on the routing. If the endpoint is renamed or
relabelled, requests get a 404 and the run stops; nothing is stored.
The model returns 4,096 dims; the first 1,024 are kept and L2-renormalised, stored as
`halfvec(1024)`. That scored within noise of full size on comments, and HNSW
cannot index a halfvec over 4,000 dims. OpenRouter's `dimensions: 1024` was
checked to give the same vector, so it is sent to shrink responses.
Documents are embedded raw. Queries get the model card's instruction
(`embedding.format_query`), because OpenRouter ignores `input_type` for Qwen.
All of it lives in `embedding.py`. `model` in the tables is
`embedding.MODEL_KEY` (`qwen/qwen3-embedding-8b@1024:deepinfra/us:unknown`:
model, dims, endpoint tag, quantization), and vectors are only comparable
within one value.

**Keys.** `EMBED_OPENROUTER_API_KEY` if set, else `OPENROUTER_API_KEY`. Give
embeddings their own key with its own limit, so they can never exhaust the
key extraction runs on.

**Running the backlog.** It costs about $0.09 (8.6M tokens at $0.01/M).
`embed.py` is a pipeline script like `refresh.py` and `backfill.py`: it
reads `DATABASE_URL` and writes to production, so it is run on purpose, one
run at a time, never as an experiment. Only `--dry-run` and
`--build-index --dry-run` are read-only.

Production has pgvector 0.8.6 available but not installed (checked
2026-10-19). The next poller boot installs it through the guarded block in
`schema.sql`, which needs a superuser role because pgvector is not a
trusted extension (`select rolsuper from pg_roles where rolname =
current_user`). Without one the block logs a notice, the boot carries on,
and embedding stays off until a superuser applies `embed_schema.sql`.

```
psql "$DATABASE_URL" -f embed_schema.sql     # once: pgvector, the tables, mentions_created_idx
python embed.py --dry-run                    # rows, tokens, projected cost; no call, no write
python embed.py --max-usd 0.50               # comments, then threads; resumable
python embed.py --build-index                # HNSW, only after the backlog has loaded
```

In this order, and with these preconditions:
1. **Deploy before the dry run.** Both candidate queries filter on `comments.subreddit`
   and `threads.subreddit`, which the multi-city deploy adds. Production did
   not have `comments.subreddit` yet on 2026-10-19, so until then even
   `embed.py --dry-run` fails on the missing column.
2. **The migration** (`embed_schema.sql`, or the boot after the deploy as a
   superuser). It can go before the deploy: it reads no `subreddit` column.
   Its index on `mentions` takes a SHARE lock, which blocks writes to
   `mentions`, and gives up after waiting 5 s for it. The build itself is
   well under a second, but the lock is held until the transaction commits.
   Applied by hand that is the file's own `commit`, right after. Left to the
   boot it is the end of the whole `schema.sql` transaction, v6 block
   included. Applying the file by hand first keeps it off the boot.
3. **Check the routing with one request**, right after the deploy and
   before any run. The quantization filter (`quantizations: ["unknown"]`)
   could not be tried without a paid call while this was built. This sends
   the exact routing `embedding.ROUTING` sends, for one short input, at a
   cost of about four tokens ($0.00000004). It writes nothing:
   ```
   curl -s https://openrouter.ai/api/v1/embeddings \
     -H "Authorization: Bearer $EMBED_OPENROUTER_API_KEY" -H 'Content-Type: application/json' \
     -d '{"model": "qwen/qwen3-embedding-8b", "input": ["NYCEats routing check"],
          "dimensions": 1024, "encoding_format": "base64",
          "provider": {"order": ["deepinfra/us"], "only": ["deepinfra/us"],
                       "quantizations": ["unknown"], "allow_fallbacks": false}}' \
     | jq '{provider, usage, error}'
   ```
   - A 200 with `"provider": "DeepInfra"` and a `usage` block: the pin works.
   - A 404 (no endpoint matches) or a 400 about the routing: first read the
     free listing,
     `curl -s https://openrouter.ai/api/v1/models/qwen/qwen3-embedding-8b/endpoints | jq '.data.endpoints[] | {tag, quantization}'`.
     If it still shows `deepinfra/us` with `"unknown"`, the filter is what
     fails. Delete the `"quantizations"` entry from `embedding.ROUTING`,
     keeping `only` and `order` (and update `PIN` in
     `tests/test_embedding.py`). `MODEL_KEY` stays as it is: the endpoint is
     the same, and the key's quantization records the listing's label. If
     the tag is gone or the label changed, that is a different endpoint:
     change `ENDPOINT`/`QUANTIZATION`, which is a model swap (below).
   `embed.py` would hit the same 404 on its first request and stop without
   storing or marking anything, so a skipped check costs nothing worse than a
   failed run.
4. **The dry run**, then the backlog. Only one run at a time: `embed.py`
   exits if the poller's embed pass holds the lock, and the pass skips while
   `embed.py` holds it. The lock belongs to a Postgres session. If the
   connection holding it goes half-open (the client vanished, say a dropped
   proxy, and the server never saw the connection close), the server keeps
   that session, and the lock, until its TCP keepalive reaps it. Until then
   every run reports "holds the lock". It heals by itself. To see who holds
   it (read-only):
   `select a.pid, a.state, a.backend_start, a.client_addr from pg_locks l join pg_stat_activity a using (pid) where l.locktype = 'advisory' and l.classid = 28281 and l.objid = 1667591522`
   (`embed.LOCK_KEY` split into its high and low 32 bits).
   `pg_terminate_backend(pid)` frees it at once, with the owner's go-ahead.
5. **The index build** needs at least 1 GB of free disk and about 256 MB
   of RAM headroom (`--index-mem 256MB`, serial). Expect the database to grow
   by about 0.75 GB in all: roughly 0.3 GB of `halfvec(1024)` rows for 141k
   vectors, and as much again for the two HNSW graphs. That is an estimate,
   not a measurement; check free disk on the Railway volume before the build.

A row is due when it has no vector for the current `MODEL_KEY`, or its stored
`input_hash` (sha256 of the exact text) no longer matches. Kill and restart
freely. A refused input is isolated by splitting its batch, then recorded in
`embedding_errors`. A recorded error is retried by itself once a day has
passed since it failed, while it has failed fewer than 3 times on the same
text, by `embed.py` and the poller alike (the poller retries them wherever
they fall in time). After that it waits for a new text, which starts the
count again, or `--retry-errors`. A 400 can also be about the request rather than the input
(an unsupported parameter, a routing error), and then every batch is refused.
So the first time a run gets down to one refused input, it sends a one-line
canary with the same request shape. If that is refused too, the run stops.
A run also stops after 50 rejected rows, and never splits deeper than 8
levels. An auth, credit, outage or malformed-response failure stops the run
too, and leaves the rows to do. The spend cap reserves each request before sending it.
Attempts that may have been billed without returning vectors (timeouts, 5xx,
a 200 without vectors) are charged against it.

The poller keeps up with new comments when `POLL_EMBED=1`. Its 30-minute
chores pass runs settle, extract, refresh, then embed, over the last
`POLL_EMBED_DAYS` (3). For comments that window is on when a mention was
stored (`mentions.created_at`, indexed by `mentions_created_idx`), not when
the comment was written: a comment can get its first mention long after it
was posted (a v6 backfill, an extraction retry), and a window on
`comments.created_utc` never embedded those. Inside the window only rows
with no vector yet are taken. Nothing the poller does rewrites a comment's
or a thread's text, and without that filter a backfill that touched every
mentioned comment would have each pass walk all of them for three days.
Changed text is found by a run without `--since-days`. Threads are
windowed on when they were posted.
**After every extraction backfill, run `python embed.py --max-usd <N>`.**
The poller would get there, but at 2,000 rows a pass, and only for mentions
stored in its last 3 days; anything it has not reached by then is left for
`embed.py`.
Embedding goes last so it can never delay the board. It is capped by
`POLL_EMBED_LIMIT` (2,000 rows) and `POLL_EMBED_MAX_USD` ($0.05) per pass,
and stops starting new batches after 5 minutes; the city polls wait behind
it, which costs freshness, not comments, since each poll pages back. `POLL_EMBED_SCOPE` is
`comments` by default, so new threads need `both` or a periodic
`embed.py --scope threads`. The step is fail-soft: with no key or an invalid
scope it switches off at boot, and an error or outage in it is logged and
skipped.

**The index** is built after the backlog, never before: a graph maintained
through 140k inserts is far slower than one built once. There is one partial
index per table and model (`... where model = '<MODEL_KEY>'`). The build is
`CONCURRENTLY` and serial: Railway's small `/dev/shm` kills parallel builds
the same way it killed the parallel refresh.

**A model, endpoint or quantization swap** is new rows, not a migration:
1. Change `MODEL`/`DIMS`/`PROVIDER`/`ENDPOINT`/`QUANTIZATION` in
   `embedding.py`. That gives a new `MODEL_KEY`, and a new index name (a
   long one ends in a hash of the key, so two keys never share one).
2. Run `embed.py`. Every row is due under the new key; the old rows are
   untouched and search keeps working.
3. Run `embed.py --build-index` for the new partial index.
4. Point search at the new key, then
   `delete from comment_embeddings where model = '<old key>'` (and the same for
   threads and `embedding_errors`), and drop the old index.

A dims change past 1,024 also needs a new column type, since the columns are
`halfvec(1024)`.

**Who reads the tables.** `serving_search.py`, to make the codes that search
and Ask compare with. Nothing uses the HNSW indexes any more.

---

## Decided — a place's page

What one restaurant's page reads is laid out by place in two tables
(`serving_places.sql`), because the evidence is laid out by when it was
written: Katz's 3,900 mentions lie all over two tables of a gigabyte or more,
and opening a page cold read thousands of blocks to show twenty comments.

They are a **cache**, brought up to date after the scores by the contract in
`serving.py`:

- **`place_pages`**, one row per place on a board: its mentions as four lists
  (id, time, upvotes, and what the page filters by packed into one number), its
  dish names, and its descriptors and neighborhoods already counted. A page of
  comments in any order is picked from that row.
- **`place_texts`**, the comments of places with 100 mentions or more, for the
  search inside a place's comments, which has to look at every one.

Only places whose mentions, upvotes or deleted comments changed are rewritten, or
all of them when the rules in `scoring_v2.sql` do.

- **What is shown of a comment is read live**, from `comments`, whatever the
  lists say. So a permalink goes the moment `was_deleted_later` is set.
- **What waits for the next refresh:** a new comment joins the page together
  with the number on the card that counts it. Upvotes order the list as they
  were at the last refresh, and a comment deleted since still counts in the
  total until then.
- **Without the tables** (not built yet, or a place newer than they are) every
  page is answered from the scoring views and the raw tables as before, slower
  and the same (`tests/test_serving_places.py` compares the two).

Each web worker also keeps the pages it answered lately, and those of the live
feed below its first (`app/pagecache.py`),
under the version of the data they came from: the city's number in
`data_version`, which moves after a refresh, and `place_version`, which a
trigger on `comments` and `threads` moves whenever `was_deleted_later` changes,
whoever changes it. The version is read again every 3 seconds, so a kept page
can link to a deleted comment for that long at most. A summary or a looked-up phone number can be 5 minutes old.

---

## Decided — search

`app/search.py` answers `/api/search/*`. It reads a query, ranks places, and
shows the comments behind each count. No step of an ordinary search waits for
another company, and the database is asked for one thing, the text of the
comments that are shown, by primary key.

**The order.** A place's rank is how many different people wrote a comment
that matches (`ranked_by: matching_people`), or everyone who brought it up
where nothing is left to match (`people`). Which comments match is the only
thing the settings below decide; no blended score is ever shown or ranked by.
Knocks never count toward a place, excluded names, and chains and closed
places unless named, are never listed.

**Reading the query** (`reading.py`, `lexicon.py`, `meaning.py`) turns words
into filters (cuisine, area, price, hours, diet, a named place), things ruled
out, dishes and descriptors, and what is left to match by meaning. It is code
and the city's own vocabulary. A model reads only what the vocabulary cannot.

**The data.** `serving_search.py` packs each city after a refresh into two
tables that can be dropped and rebuilt (`serving_search.sql`):
- `search_codes`: each comment's vector in 320 bytes (`app/searchcodec.py`):
  one bit for each of its first 512 numbers, and 256 bytes that say where it
  lies along the 576 directions that matter most to a query.
- `search_packs`: which mention is of which place, by whom, in whose words;
  the rows the vocabulary is made of; and what the builder remembers of each
  mention, so that it reads one only once.

Each city has a second part of both, `against`: the mentions that knock their
place, which a list of what to eat has no use for and leaves out. Only Ask
reads it, because "how many people talk about Katz's" counts those who left
unhappy, and an answer has to give both sides. Its codes stand under
`<codec>.against`.

For seven cities and 1.18 million comments that is 380 MB of codes and 62 MB
of packs. Codes come from `comment_embeddings` for New York and for the other
cities from `load_codes.py`, run once from the computer that has their vectors.

**The web process** (`app/searchpack.py`) looks for new versions every 20
seconds, keeps the arrays in files of the container's own disk and maps them,
so that all workers share one copy. A search compares the signs of every
comment of the city, reads the fine codes of the nearest 4,000 (and of the
nearest 1,500 that use the query's own words), and counts the mentions within
0.14 of the best, 300 at most. What everybody says of a place moves its
mentions a little, and so does using the query's words. Two searches at a time
have the processor. New York stays in memory. Another city gives its memory
back after five minutes, and its files' sooner past `SEARCH_WARM_MB` (150) of
them. The files are made by a process beside it, one city after another
(`app/searchprep.py`), which needs 180 MB while it runs.
A change of the scores is in the answers some twenty-five seconds after its
city is packed. The thread that waits for that process has no transaction
open: a build that alters a table would wait for it, and the process for the
build.

**Places that left the site** are not shown from the next look on, whenever
the next refresh is: `excluded_entities` is read with the versions. A pack
older than the scores still serves, because who said what does not fade as a
score does and the live tables know no meaning; but where it is three hours
behind, or its last build failed (`serving_cities`), what is not on the board
any more is left out, and `/healthz` says so. A city whose build fails keeps
its old pack and stops no other; only it is tried again.

**The query's vector** comes from a small network in the process
(`app/queryvec.py`), two or three milliseconds, taught on 326,000 made-up
queries what the large model says of them. A query with a word it was not
taught, or of more than twelve, is sent to the large model for one second at
most, and answered with the network's own vector if that is late. That is at
most `SEARCH_ASK_PER_DAY` (3,000) calls a day for the whole service, and none
for a minute after three that failed in a row.

**How it was judged.** 274 queries over seven cities, half of them held out
(`eval/search`), nDCG@10 on the held-out half, everything else as shipped:

| | held-out nDCG@10 |
|---|---|
| before, given all the time it needs | 0.492 |
| now | 0.722 |
| the large model's vector for every query | 0.721 |
| vectors in full instead of codes | the same within 0.003 (measured apart) |
| words only (no encoder, or a city without codes) | 0.579 |
| words from the live tables (no packs yet), which takes seconds | 0.534 |

The network was not shown a judged query. On the held-out queries that share
their content words with none of its lessons it does as well as the large
model (+0.001, 95% interval -0.011 to +0.012). The settings were chosen on the
other half, with the held-out scores in view beside them.

**When something is missing** search says less and never fails for it:
- no codes for a city, or no encoder: its words are matched in dishes,
  descriptors and thread titles (`semantic: text`);
- no packs, or tables not there yet: the same from the live tables, slower;
- the database is down, or takes more than 1.2 seconds over the comments:
  places and counts are right, without comments;
- a file is damaged (each ends in a checksum, read when it is first opened) or
  gone: it is fetched again, and the words of a city come from the database
  until then;
- the disk is full: what is loaded serves, and the rest is tried again after a
  minute, then after twice as long each time, up to an hour.
- more than 60 searches are in at once: the next is refused for two seconds
  (429), which the page waits out by itself, so that waiting searches never
  hold the threads the other pages are answered on (`app/routers/search.py`).

**A new codec** (another fit, other sizes) has another version and its codes
stand beside the old ones. Build New York's (`serving_search.py`), run
`load_codes.py` for the rest, deploy, then
`delete from search_codes where codec not in ('<new version>', '<new version>.against')`.

---

## Decided — Ask

A reader asks in a sentence and Claude answers from the comments
(`app/ask/`, `POST /api/ask`). It is off where `ASK_ANTHROPIC_API_KEY` is not set.

**The first look** (`first.py`). Most of the time of an answer is the model
writing, and a first turn spent on asking for the obvious costs three seconds.
So code reads the question with the search box's own reader and makes the
lookups any answer would begin with: the places it names, the places that fit,
the order it asks for ("gone downhill"), the threads that asked the same. They
take a fifth of a second and stand above the question. About four in ten
questions are then answered in one turn; for the rest the model asks for what
is missing, several lookups at once.

**Four tools**, each a view of the same arrays the search box uses, so that a
lookup takes a tenth of a second:
- `find`: which places, by any mix of filters, in any order, or grouped by
  area, cuisine or dish. Every condition is looked up at every place by
  itself, and "nobody found saying it" is an answer.
- `place`: everything on places that are named.
- `comments`: a subject, exact words, the most upvoted, or whole texts.
- `sql`: one read-only query over `ask.*` views, as a role that can read
  nothing else, for counts the others do not give.

They reply in plain lines and not JSON, which is a third shorter.

**What keeps an answer honest:**
- Only a comment or place whose id was shown for this question can be cited.
  The loop checks each marker and takes out the rest (`loop.cite`).
- Counts are of people and not of comments, over those for and against.
- Among the quotes on a condition one is from somebody who disagrees, where
  there is one.
- For every place that is shown, what the last two years say of it having
  closed, moved or changed hands stands beside it, asked or not. The official
  record is often a year late.
- Of a comment on several places only the sentences on this one are quoted,
  and a comment in a thread says which places it is about.
- A short reply is shown with what it answers.
- The day and hour are the city's own.

**Streaming.** Claude Sonnet 5.6 holds back the text of a turn that follows a
`tool_result` until the turn is over. So the results of its lookups go back as
text in the reader's message (`loop._hand_over`), and the answer appears as it
is written.

**How it was judged.** By an exam of 198 questions over all seven cities, kept
outside the repository because it quotes comments. 134 were for learning from
and 64 were sealed and asked once, at the end. Judges who did not know which
version wrote an answer marked it 0 to 4 and checked its claims in the
database.

| | Questions | Mark | Marked 3 or 4 | Time |
|---|---|---|---|---|
| Before, Sonnet 5.5 | 27 | 3.41 | 89% | 20.0 s |
| Haiku 5.5 | 106 | 2.65 | 53% | 9.3 s |
| Sonnet 5.6, low effort, last round | 106 | 3.75 | 96% | 9.2 s |
| The same on 28 new kinds of question | 28 | 3.46 | 82% | 11.0 s |
| The same on the sealed questions | 64 | 3.66 | 94% | 12.4 s |

The sealed ones were asked while the test suite ran on the same machine, so
their time is an upper bound. Medium effort was no better (3.78 against 3.80)
and took 2.5 s longer. The commonest fault left is a pick that is given
without a known problem of it.

---

## Decided — place summaries

GitHub issue #2 and its Decisions (2026-11-03) comment. Built in
`summarize.py`, `summary_checks.py` and `summary_schema.sql`; shown on a
place's page, on list cards and to Ask.

A summary is a **cache**: `place_summaries`, one row per place
(`subreddit`, `entity_alias.resolved_key`), rebuildable from the comments;
every paid call is in `summary_calls`, which the caps are checked against.

- **One city at a time.** A run reads, writes and prompts for one
  subreddit: `--subreddit` by hand (r/FoodNYC by default), and in the poller
  each of `SUMMARY_SUBREDDITS` in turn (r/FoodNYC alone when unset) under
  the one cap, ceiling and limit. The instructions name the subreddit and
  its city, so each city's summaries have a prompt hash of their own.

- **Who.** At least `n` = 10 comments in the last 365 days mention the place
  (`SUMMARY_MIN_MENTIONS`), counted on the mentions the board counts:
  whatever `live_mentions` holds in v6 mode, comment-mode fallbacks for a
  failed thread chunk included. The run's subreddit, not deleted later, not
  AutoModerator, not in `excluded_entities`. Every mention counts, opinion
  or not; a comment counts once. About 2,750 places on Nov 3, 2026. Nothing
  is written while the board reads legacy mentions.
- **When again.** Only after the larger of `x` = 5 (`SUMMARY_NEW_MENTIONS`)
  and `SUMMARY_NEW_SHARE` (default 0) times the place's count of qualifying
  comments are new to the summary. A model or prompt change makes a place
  due only in a run made by hand, never in the poller, which would spend the
  ceiling rewriting every city at once. The summaries loaded by hand on
  Dec 24, 2026 (`summary_v1` differs from `summary`) are due for new comments
  only. A summary
  keeps the ids of every comment that qualified when it was written
  (`seen_comment_ids`), and new means a qualifying comment not among them:
  by comment, so a comment extracted late is new and the same comment
  extracted again (a new hash, a failed chunk that later succeeds) is not;
  not by time, so the order mentions are committed in does not matter; and
  not by count, which is over a rolling year and can stand still while new
  comments come in. A place that qualifies with nothing to send is recorded
  with no summary and its seen comments, and waits the same way.
- **Input.** Every opinionated comment of the year (`opinion` endorse or
  stated, not `timeframe = 'past'`), topped up with older ones, newest
  first, to 60. Each with a number, a number for its author (never the
  name), its date, thread title, the names used, and v6's
  read of it as a label the prompt calls a pointer, not evidence. Plus the
  newest 5 comments of the year saying the place closed or moved, whatever
  their opinion or timeframe: 95% of closure mentions are tagged past, so
  without this no summary could say a place closed. A token budget keeps the
  newest only past an estimated 500k (`SUMMARY_MAX_INPUT_TOKENS`); Haiku 5.5
  reads 1M. Everything users wrote is escaped, so a comment cannot forge
  the tags around it.
- **Output.** One or two sentences, 15 to 40 words, that open with what is
  particular to the place: no "commenters say", no stock praise, no users,
  scores or counts; closures first; a complaint several people make is kept.
  The model first lists each claim with the comments behind it. Written to
  both `summary` and `summary_v1`. Haiku 5.5, adaptive thinking at
  `SUMMARY_EFFORT` (low), strict JSON, direct calls.
- **What it may not say** (`summary_checks.py`, the owner's rules of Dec 24,
  2026). An accusation (pests, illness, filth, racism, mistreated staff,
  cheating) needs three different people, counted by author, whose comments
  talk about it, or one that points to an official act or a news story.
  Never one against a person, and never anyone's politics. A draft that
  breaks a rule goes back once with the reason; a broken rule after that
  fails the place, which keeps its last summary. Poor wording is let through.
- **Spend.** `SUMMARY_RUN_USD` ($1) a pass and `SUMMARY_CEILING_USD` ($10)
  in all, each call's worst case held first (extract_v6's `Budget` and
  `Ceiling`). Each call is in the ledger before its summary is stored, and a
  pass that fails part way records what it paid for on a fresh connection.
  Key `SUMMARY_ANTHROPIC_API_KEY` only.
- **Failures.** A refusal every call would get (401, 403, a billing error,
  "credit balance", a 404 about the model) stops the run and charges no place.
  Every other failure charges its place one attempt when it happens. After
  3 a place is parked for `SUMMARY_PARK_HOURS` (168) from its last failure,
  then gets one more try (`--retry-errors` unparks at once), so an outage
  delays healthy places a week at most and a place that always fails costs
  at most three worst cases a week (about $0.60 for Katz's). A run stops
  after 3 failures in a row, not counting a place's own content refusals.
  A timed-out call is not sent again in the run; calls may take 300 s.
- **Where.** The poller's chores pass, last, with `POLL_SUMMARIZE=1`, at most
  once every `SUMMARY_EVERY_HOURS` (6), the last run's time kept in
  `summary_state` so restarts keep the rhythm; each run takes the full scan
  of qualifying places. At most `POLL_SUMMARIZE_LIMIT` (200) places with
  something to send a run, 90 s a call, two tries, and nothing started,
  retried or waited for after 5 minutes. Every setting is checked at boot; a
  bad one turns summaries off.

---

## Decided — similar places

For each place, up to ten that people describe the same way. Built in
`similar.py`, `similar_names.py` and `similar_schema.sql`; shown at the foot of
a restaurant's About tab. Needs `requirements-similar.txt`, which the site and
the poller do not.

It is a **cache**: `similar_places`, one row per place and rank, rebuilt whole
for a city from the mentions the board counts.

- **From descriptions, not from comments naming two places.** Most places
  are never named beside another, so shared comments answer for very few.
- **How.** A place is its descriptors and dishes, counted in people, a rarer
  word weighing more and a dish half as much. Two places are compared word
  by word, with close words (by embedding) counting too, plus a fifth of the
  likeness of a short written profile. A place known for one thing is marked
  down beside one known for many.
- **One axis.** Likeness only. Rating, price and distance are shown or not,
  never mixed in, and the site gives no number for likeness.
- **Who.** 3 people for a place to have answers, 10 to be one.
- **Not itself.** Three name tests, any one enough (`similar_names.py`). They
  drop a match and must never be used to merge places. A place listed under
  two names is given the one most people use, after closed ones are dropped.
- **Not closed.** `closed` on the board is never set, so closings are read from
  what people say (`similar.is_closed`). Right on 82% of the hard cases:
  enough to stop recommending a place, not enough to tell a reader it closed.
  Of a place 50 people or more have named, one person's word is not taken.
- **Always explained.** A match needs a word for each of the two and a comment
  still up that says it, or it is dropped. The row keeps comment ids only, so
  a comment deleted since never shows.
- **Why this one.** Five methods and their combination were compared on
  labelled pairs, then on 84 places nobody had looked at, with the rule for
  choosing written down first (`eval/similar/exam`). Of its first five answers
  91.5% were judged good. The combination had 93.6%, but beat it clearly under
  only one of the two judges and needs a second method run beside it.
  `eval/similar/combined/check_port.py` compares `similar.py` with the answers
  that were judged: 98% of the first fives are the same places. The names
  differ more often, since the judged run often gave a misspelling.

```
python similar.py --status                    # what is built, and when; reads only
python similar.py --city FoodSanDiego         # work a city out, store nothing
python similar.py --write --max-usd 0.10      # every city, stored
```

Run by hand after an extraction backfill or when names have been merged; no
service runs it. The poller would need numpy and a gigabyte or two for it. Word
vectors are kept on the machine that runs it (`SIMILAR_CACHE`), not in the
database, and buying all of them again costs about five cents.

**Known weaknesses.** A word that misleads (Bao Brewhouse gets breweries), a
place that is two things, and a few places still listed under two spellings
("kats" beside Katz's).

---

## Decided — researched details

A restaurant's website, phone, hours, price tier and dishes, looked up on its
own site rather than read out of comments. The research happens outside this
repo and arrives as a CSV; `load_details.py` checks it and puts it in
`restaurant_details` (`schema.sql`), one row per detail, keyed
`(subreddit, entity_key, field)`. The detail endpoint gives it as `researched`,
and a restaurant's About tab lists it under the summary. The CSV is never
committed: the repo is public.

```
python load_details.py ready.csv           # check it, say what would change; reads only
python load_details.py ready.csv --write   # store it, in one transaction
```

- **All or nothing.** Every row is checked first, and one refused row stops the
  write.
- **Loading again.** A load adds and updates, never deletes. The later
  `checked_at` wins, whichever file comes first; at the same moment the file
  being loaded wins, so a value can be corrected without a new check. A row is
  replaced whole, with its source, date and branch.
- **Branches.** Phone and hours are for `branch_address` when it is set. They
  move to another branch each with its own row, so one can move before the
  other. The loader lists the places left that way.
- **Names.** A key `alias_overrides` moves or `excluded_entities` hides is
  skipped and listed. One only missing from the board is stored and listed,
  since the board is rebuilt and may yet have it.

**Reading it.** Join the board on the key itself:

```sql
select d.field, d.value, d.source_url, d.checked_at, d.branch_address
from restaurant_details d
join entity_leaderboard b using (subreddit, entity_key)
where d.subreddit = %s and d.entity_key = %s
```

A key merged away after loading matches nothing and its details stop showing.
Do not follow the merge through `entity_alias`: some merges fold one location
or a short name into a chain, and would put that location's phone on the whole
chain. A name that is merged needs its details in the next file under the name
it now has.

- `value` is text from other websites. Escape it, and link only `http` and
  `https`, checked again where the link is made.
- Show `checked_at` and link `source_url` beside a detail: hours go out of date.
- Show `branch_address` beside phone and hours, each its own; when the two
  differ, never put one address over both.
- `hours` is JSON, `mon` to `sun`, each a list of `HH:MM-HH:MM`; an empty list
  is closed that day. An end can be `24:00`, or earlier than the start when it
  is after midnight, so never cast one to a time.
- `price_tier` is the price of a usual main dish, a fact from a menu. It is not
  `expensiveness`, which is what commenters say, and the two are not mixed.

---

## Decided — where a place is

The database holds no coordinates. Each city has a file of them in
`app/data/*_locations.json`, written by `locations.py` from the city's own
restaurant licences or inspections and served from memory (`app/geo.py`).

- **A location is found by name.** A place has one when its key, or a spelling
  merged into it, is a name in the city's list. One that is missing from the
  list, or is filed there under its company's name, has none: it is in the
  lists and in search, and never on the map.
- **Several locations** are all kept, oldest licence first, and the map pins
  the first. `pin_review.py` names another where that one is wrong.
- **The map asks twice.** The first 3,000 places of a list come with it
  (`PIN_POOL`), and the places in view come when the reader moves the map. The
  second changes the map and not the list.
- **Neighborhoods** come from two sources (`app/hoods.py`). New York's is the
  one commenters name most (`neighborhoods.py`). Every other city's is the
  published boundary its first pin falls in, kept in `place_labels`;
  `pin_neighborhoods.py` writes them for Toronto, Denver and San Diego. A place
  with no pin there has no neighborhood to filter by, and its card falls back
  to what its comments say.
- **The order matters.** After `locations.py` moves a pin, run
  `pin_neighborhoods.py`, then `place_labels.py`. After names are merged, pins,
  neighborhoods, dish groups and summaries have to follow to the name that is
  kept; `tests/test_merge_leftovers.py` fails when one is left behind.

---

## Decided — who can open the site

The web app can be closed by one shared password (`app/auth.py`,
`app/routers/password.py`). Anyone who has it is in. "Sign in with Google"
(`app/routers/auth.py`) is a separate and optional step that only says who a
reader is, so their own places can be kept: it never gets anyone past the
password, and signing out of it or deleting the account leaves the site open
to them. Signing in writes nothing to the database: a person gets a row
there only when they keep a place of their own (see "a reader's own
places"). There is no list of addresses.

**Unset means public.** The gate is configured only by variables on the web
service, and with none of them set there is no gate at all: the site is
public, as it is locally and in the tests. Every boot says which it is in the
log. With some set and not others the app does not start, because a
half-configured gate that started anyway would be an open site that its owner
believes is closed.

| Variable | Rule |
|---|---|
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | The OAuth client from Google Cloud. Its authorized redirect URI must be `PUBLIC_URL` + `/auth/callback`. |
| `SITE_PASSWORD` | Closes the site. 8 to 200 characters; surrounding spaces are ignored. Changing it ends everyone's access. |
| `ALLOWED_EMAILS` | Only `*`, for a public site (below), and not together with `SITE_PASSWORD`. Anything else, a list of addresses included, stops the boot. |
| `SESSION_SECRET` | Signs both cookies. At least 32 characters. Changing it ends everyone's access and signs them out. |
| `PUBLIC_URL` | The site's public origin, `https://…` with no path. The redirect URI is built from this and never from the request: behind Railway's edge the app sees plain http and a Host header the client chose. |
| `SESSION_DAYS` | Optional, 7. How long either cookie lasts. |

- **The gate is a middleware in front of everything**: the API, the built
  page, `/docs`, `/redoc`, `/openapi.json` and the sign-in routes. Open
  without the password are only `/healthz`, which Railway's health check
  calls with no cookie, `/password`, and the terms, privacy and contact pages. Exact
  paths, not everything beneath them: the page is a static mount that
  resolves dot segments, so an open prefix would serve
  `/prefix/../index.html` to anyone.
- **It works on `PUBLIC_URL`'s hostname only.** Google returns there, and a
  cookie set on any other hostname the service answers on is never sent to
  it. So a request on another hostname is redirected to the same path on
  `PUBLIC_URL` before anything else (an API request gets the 401 with the
  absolute password page address). The redirect goes to `PUBLIC_URL` and
  never to anything the request named. `/healthz` and a request with the
  admin token are answered on any hostname.
- **A page request is redirected** to `/password?next=<where it was going>`.
  **An API request gets 401** `{"error": "sign in", "login": "/password"}`,
  and the page reads that and goes to the password page itself, once
  (`frontend/src/lib/signin.ts`). `next` is followed only if it is a path on
  this site.
- **The access cookie** is an expiry signed with HMAC-SHA256 under a key made
  from the secret and the password, so changing either one voids it, and
  without the secret it is no help in guessing the password. It is HttpOnly,
  Secure, SameSite=Lax and named with the `__Host-` prefix, and is separate
  from the session cookie.
- **Guesses are limited** (`app/guesses.py`), whatever `RATE_LIMIT` says.
  A caller has three, then waits 30 seconds, then three more, and each wait
  is twice the last, up to an hour. During a wait the right password is
  refused too: 429 with `Retry-After`. Getting it right clears the count, and
  a day without a wrong guess does too. A caller is the address
  `ratelimit.py` reads (an IPv6 /64), taken from a header Railway's edge is
  said to overwrite; because that is all it rests on, there is also a ceiling
  of 200 wrong guesses an hour from everyone together, which under attack
  keeps newcomers out and leaves those already in alone. The counts are in a
  locked file that both uvicorn workers share; a deploy clears them, and more
  than one replica would need a shared store.
- **The form is refused from another site** (`Origin`, `Sec-Fetch-Site`),
  and its body is read no further than 32 KB.
- **Sign-in is the OAuth code flow with OpenID Connect**, scope
  `openid email profile`; `profile` is asked for only for the account's
  picture, and the name that comes with it is not kept. `/auth/login` sends
  the visitor to Google with a random `state` kept in a ten-minute cookie of
  its own, so tabs signing in side by side all finish (at most five at once
  per browser; the oldest gives way).
  `/auth/callback` checks the state and spends only the cookie it matches,
  trades the code at Google's token endpoint server-to-server, and reads the
  ID token. The token's signature is not verified, because it came straight
  from Google over TLS (OpenID Connect Core 3.1.3.7 allows this) and that
  saves a dependency. Its claims are: `aud` is our client, `iss` is Google,
  `exp` is ahead, `email_verified` is true, and there is an `email`. Any
  address that passes may sign in.
- **The session cookie** is the address, the address of the account's picture
  and an expiry, signed the same way with the secret. The picture is there
  because signing in writes nothing to the database. `/api/me` hands it to the
  page, which loads it from Google and shows the email's first letter where
  there is none or it does not load. A new picture at Google shows after the
  next sign-in. `/auth/logout` removes it and goes back to the site.
- **`X-Admin-Token` passes the gate**, so scripts that use the admin routes
  keep working with no browser. Those routes still check the token
  themselves.
- **Nothing gated is cacheable by anyone else.** A few routes send
  `Cache-Control: public` so browsers reuse the answer; with the site closed
  it is rewritten to `private`, or a cache between the visitor and the app
  could hand the answer to someone without the password.

- **The terms, privacy and contact pages are open on a closed site.** They are
  plain files (`frontend/public/terms.html`, `privacy.html`, `contact.html`, and
  the stylesheet and font they share with the password page), let through by
  their exact paths. Google asks for terms and privacy links anyone can open,
  and someone who wants their comment removed may not have the password.
- **`privacy.html` states what the code does**, so a change to what is kept, for
  how long or who it is sent to changes that page and its date too. It says that
  Ask keeps questions and answers (`ask_log`) and sends them to Anthropic. A
  search key (`SEARCH_ANTHROPIC_API_KEY`) would be the next such change.

- **`ALLOWED_EMAILS=*` is a public site with sign-in.** Anyone reads without
  signing in: the gate passes every request through, the `public` cache
  headers stay as the routes sent them, and there is no password page. Any
  verified Google address may sign in. It has to be asked for outright, as
  exactly `*`, because it is the opposite of a closed site. With no variables
  set there is still no sign-in at all, and nothing can be kept.

---

## Decided — a reader's own places

A signed-in reader can mark a place **been** or **want to go**, date the
visit, and rate it (`app/mine.py`, `app/routers/me.py`, `users` and
`user_places` in `schema.sql`). Nobody else ever reads it, so nothing here
needs moderating.

- **It is theirs alone.** Nothing a reader keeps is shown to anyone else or
  reaches a score. No view in `scoring.sql` reads these tables and none may:
  with a handful of readers an aggregate would be noise, and keeping it
  private is what lets this ship with no moderation and no fake-rating
  defence.
- **Raw, like `mentions`.** These rows cannot be rebuilt from anything, so
  they are truth and not a cache. Nothing derived is stored beside them.
- **Rated on the extraction's scale, on the things the rating is split
  into.** `overall`, `taste`, `value`, `service`, `atmosphere`, `wait`, each
  -2 (bad) to 2 (great) or null for "did not say". For the wait, 2 is a short
  one. The same six the place page shows for the subreddit, so the reader's
  word sits beside the subreddit's for the same thing, and so a later recommender has
  inputs in the units the pipeline already speaks. A visit and a rating
  belong to having been; "want to go" has neither, enforced by a check
  constraint.
- **A row follows its place through a merge.** Identity is still being
  decided, so a row stores the key it was written under and every read
  resolves it through `entity_alias` again. Two rows that come to name one
  place read as the newer, and the next save folds them into one. A row
  whose place has left the board is still listed, by the name stored with
  it, and opens nothing.
- **A person exists from their first save.** The `users` row is made then,
  keyed by the lowercased address the session carries, and removed with
  their last kept place. Signing in and reading leaves nothing.
- **The routes.** `GET /api/me` says who is signed in and whether the site
  has sign-in at all, without touching the database. `GET /api/me/places`
  is one city's kept places, empty for nobody. `PUT` and `DELETE
  /api/me/places/{key}` keep and stop keeping one; `GET /api/me/export` is
  everything stored for the person; `DELETE /api/me` deletes them and all of
  it and signs them out. All are `no-store`.
- **A change needs a session and this site's own page.** Without a session
  it is a 401 that is not the gate's `{"error": "sign in"}`, which the page
  would answer by leaving for Google. The cookie is `SameSite=Lax`, and a
  request whose `Origin` is not `PUBLIC_URL` is refused as well.
- **The local read-only run cannot save**, and says so with a 503 rather
  than a database error. Writes are tested against a throwaway local
  Postgres (`tests/test_app_me.py`), never production.
- **In the page.** The place panel has a "Yours" box under the subreddit's
  rating. The list marks kept rows, and a signed-in reader gets three more
  controls: their two lists, each shown in the ranking's place and pinned
  whole on the map as a search's answer is, and "hide been", which leaves
  those rows and pins out and keeps every other place's rank. All of it is
  in the link as `?mine=`, which means nothing to a reader who is not
  signed in.
- **The profile.** A profile icon sits in the top right of every screen
  beside the theme switch (`ProfileMenu.tsx`); on a phone's city screen it
  is in the panel's top row. Its menu has "My profile", "Settings" (which
  does nothing yet) and "Sign out". The profile page is `?profile=1`: the
  reader's visited places and wishlist, every city together, asked of
  `/api/me/places` once per city, with the download and the account's
  deletion at its foot.
- **Not built:** recommendations from what a reader keeps (issue tracked
  separately), reviews, photos, public lists, corrections. Sharing a list is
  what collections are for, below.

---

## Decided — collections

A signed-in reader can put restaurants of one city together under a name,
with a word on each, and send the result to somebody
(`app/collection_store.py`, `app/routers/collections.py`, `collections`,
`collection_places` and `collection_saves` in `schema.sql`).

- **The id is the link.** 22 random characters, made by the page. Whoever has
  it can read the collection without signing in, so sharing is copying a link
  and there is no state to turn on or off. Deleting the collection ends the
  link. Undoing the deletion sends the same id again, and the link works as
  it did, except that people who had saved it have to save it again.
- **Nobody is told whose it is.** The site knows a person by their address
  and nothing else, so an answer says only whether the collection is the
  asker's own.
- **The words in one can be read by others,** unlike a visit's note. They are
  plain text, one line each, 60 characters for a name and 200 for the rest.
  There is no list of everyone's collections and no way to search them, which
  is what lets this ship without moderation.
- **Saved whole.** `PUT /api/me/collections/{id}` replaces the collection,
  its restaurants in order, and answers with what the board knows of each.
  Sending it twice makes one. Only the row's owner can, which the statement
  that writes it checks.
- **Raw, and resolved on every read,** as `user_places` is. Neither reaches a
  score. A person is forgotten once they keep no place, no collection and
  nobody else's either (`mine.forget_if_empty`).
- **The tables come with the poller's boot.** Until then the page has no
  collections and says it cannot save any.

---

## Open

- **Entity resolution.** Still the hardest part and most likely to sink it.
  pgvector is available in Postgres, so embedding + gazetteer blocking can live
  in the same database.
- **Short, generic keys** ("joes", "rays", "blue ribbon"). Decided by hand for
  now, in `migrations/generic_keys.sql`: a fragment that in context means one
  place is merged into it, one that means several is pinned to itself and put
  in `excluded_entities` as ambiguous, and one that is a real restaurant ("The
  Modern", "The Grill", "Craft") is left alone. No general rule yet, because
  the evidence is against the obvious ones. Being contained in several longer
  keys flagged 29 keys in Nov 2026, and 12 of them were single real places.
  Choosing the longer key that the same thread names sent "The Grill" to Rudy's
  and Bobby Van's, because steakhouse threads name those too. A rule
  that splits one typed key across places would also need identity per mention,
  where `entity_alias` is per typed key and every reader joins it that way.
  What the reviews by hand go by since January 2027: a name is hidden when more
  than one person in ten, and more than one person, mean another place by it
  (`migrations/shared_names_2027_01.sql`). Several such files are run as one
  transaction with `migrations/run_together.py`, because each has a commit of
  its own and `psql -1` does not hold them together.
- Unresolved names: pending-cluster, drop, or manual queue.
- Chains, closed restaurants.
- Exact half-lives, pseudo-count, momentum floor. All still placeholders.
- Whether aspects beyond `food` and `value` produce signal at low volume.
- Frontend framework.

---

## Deferred — now buildable

The original notes deferred these for lack of history. **The history exists** —
12 years of it — so these are buildable as soon as backfill runs, not in two
years:

- **Polarization** — 5-bucket decayed histogram per aspect.
- **Longevity** — undecayed `first_seen`, `total_mentions`, monthly coverage
  bitmap. Note ~145 months of history, so one 64-bit int is not enough.
- **Sentiment momentum**, separate from volume momentum.

---

## Non-negotiable

Every score clicks through to the comments that produced it, with live Reddit
permalinks. Suppress links where `was_deleted_later` is set.

A comment also brings what it answers (`reply_to`): the post, or its parent
comment. Once that is deleted the page says so and gives none of its words,
title or author.

## Rejected

A single composite score. Rank by whichever axis the user picks; everything else
is a filter or a badge.
