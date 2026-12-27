"""What the model is told about the views the `sql` tool reads.

The views themselves are ask_views_schema.sql; this module is their
description, one entry per view with its columns in order and the type each
one comes out as. The two are kept in step by tests/test_ask_sql.py, which
reads the view names and output columns out of the SQL file and fails if
they differ from VIEWS here (and, with a test database, compares the types
too). So a column added to a view without a word here, or described here
without existing, fails the build instead of misleading the model.

SCHEMA_TEXT is the listing plus the notes a bare listing cannot give: what a
row is, what the scales mean and what null means, which counts are of people
and which of comments, how the views join, how ids look, how saved sets
appear. It does not name the city: the views are scoped per call, so one
text serves every city and stays in the prompt cache.
"""

# (view, what one row is, ((column, type), ...)). Types are as Postgres
# reports them for the view's output, in the short names the tool's replies
# use.
VIEWS = (
    ("threads", "one row per Reddit post", (
        ("thread_id", "text"), ("title", "text"), ("body", "text"), ("person", "text"),
        ("posted_at", "timestamptz"), ("upvotes", "int4"), ("comment_count", "int4"),
        ("deleted_later", "bool"))),
    ("comments", "one row per comment", (
        ("comment_id", "text"), ("thread_id", "text"), ("parent_comment_id", "text"),
        ("depth", "int4"), ("person", "text"), ("body", "text"), ("posted_at", "timestamptz"),
        ("upvotes", "int4"), ("permalink", "text"), ("deleted_later", "bool"))),
    ("mentions", "one row per place named in a comment: what the extraction read there, "
                 "with the comment's person, date, text and link", (
        ("mention_id", "int8"), ("comment_id", "text"), ("thread_id", "text"),
        ("entity_key", "text"), ("name_as_written", "text"), ("person", "text"),
        ("posted_at", "timestamptz"), ("upvotes", "int4"), ("kind", "text"),
        ("named_in", "text"), ("experience", "text"), ("opinion", "text"),
        ("overall_level", "int2"), ("taste_level", "int2"), ("value_level", "int2"),
        ("service_level", "int2"), ("atmosphere_level", "int2"), ("wait_level", "int2"),
        ("price_level", "int2"), ("avoid", "bool"), ("timeframe", "text"), ("trend", "text"),
        ("status", "text"), ("location", "text"), ("dish_opinions", "jsonb"), ("notes", "jsonb"),
        ("tags", "text[]"), ("body", "text"), ("permalink", "text"))),
    ("places", "one row per place on the city's board", (
        ("entity_key", "text"), ("name", "text"), ("cuisine", "text"), ("areas", "text[]"),
        ("neighborhood", "text"), ("is_chain", "bool"), ("closed", "bool"),
        ("mention_count", "int8"), ("people", "int8"), ("first_mentioned_at", "timestamptz"),
        ("last_mentioned_at", "timestamptz"), ("trending", "bool"), ("recommenders", "int8"),
        ("rated_pos", "int8"), ("rated_neg", "int8"), ("rated_neutral", "int8"),
        ("rated_best", "int8"), ("pct_positive", "float8"), ("rating_lower_bound", "float8"),
        ("rankable", "bool"), ("badge", "text"), ("last_voice_at", "timestamptz"))),
    ("place_summaries", "a written summary of what commenters say about a place, where one exists", (
        ("entity_key", "text"), ("summary", "text"), ("comments_read", "int4"),
        ("newest_comment_at", "timestamptz"), ("written_at", "timestamptz"))),
    ("place_category_ratings", "a place's rating in one category: taste, value, service, "
                               "atmosphere or wait", (
        ("entity_key", "text"), ("category", "text"), ("rated_pos", "int8"), ("rated_neg", "int8"),
        ("rated_neutral", "int8"), ("pct_positive", "float8"), ("rating_lower_bound", "float8"),
        ("rankable", "bool"))),
    ("place_voices", "one person's verdict counted in a place's rating", (
        ("entity_key", "text"), ("person", "text"), ("voice", "text"), ("level", "int4"),
        ("comment_id", "text"), ("mention_id", "int8"), ("posted_at", "timestamptz"))),
    ("place_category_voices", "the same per category", (
        ("entity_key", "text"), ("category", "text"), ("person", "text"), ("voice", "text"),
        ("level", "int2"), ("comment_id", "text"), ("mention_id", "int8"),
        ("posted_at", "timestamptz"))),
    ("official_records", "one row per place on the city's official (health department) list, "
                         "mentioned or not", (
        ("entity_key", "text"), ("official_name", "text"), ("cuisine", "text"), ("areas", "text[]"),
        ("neighborhood", "text"), ("location_count", "int4"), ("addresses", "jsonb"),
        ("is_chain", "bool"), ("closed", "bool"), ("last_inspected", "date"))),
)

VIEW_NAMES = tuple(name for name, _, _ in VIEWS)

NOTES = """\
Notes
- Every view is already this city's data only; never filter by city.
- Ids: comment_id 't1_...', thread_id 't3_...'. entity_key is a place's normalised name ('katzs delicatessen'), the key every place view, the other tools' sets and [p:...] citations use. person is the commenter's Reddit username, or the comment's id when the account was deleted (each deleted comment is its own person, as in the ratings). upvotes is Reddit's score. These names match the other tools' sets, so join them with using (comment_id), (entity_key), (thread_id) or (person).
- Joins: mentions.comment_id = comments.comment_id, *.thread_id = threads.thread_id, every place view on entity_key. mentions already carries the comment's person, upvotes, posted_at, body and permalink, so it rarely needs comments. comments.parent_comment_id is null for a direct reply to the post.
- Levels (overall_level, taste/value/service/atmosphere/wait_level, a dish's level, voices' level), from the comment's own words: -2 extreme knock ("worst ever", "got sick"), -1 knock (lukewarm "fine", "meh" included), 0 mixed, 1 praise, 2 superlative ("best in the city"). null means the comment said nothing about it, not neutral: leave nulls out of averages and counts. A high wait_level means the wait was easy or worth it. price_level is a price word, -2 very cheap, 0 moderate, 2 very expensive, and is rarely set; value for money is value_level.
- opinion: 'stated' (a judgment), 'endorse' (a bare recommendation, a name given as an answer), 'none' (a fact, question or passing name). experience: 'firsthand', 'secondhand' (credits someone else), 'none' (not tried or no verdict). avoid: told readers to skip the place. timeframe 'past': about how it used to be; trend 'declined' or 'improved'; status 'closed', 'moved' or 'opened'. named_in 'context': the comment refers to a place named above it. kind: restaurant, bar, cafe, bakery, deli, truck_or_cart, food_hall, market_stall. location: where the comment put it, often null.
- dish_opinions is a jsonb array of {"dish", "level", "avoid"}; notes a jsonb array of {"about", "text"} (prices, tips, comparisons); tags text[] are the commenter's words for what the place is or is for ('omakase', 'date night', 'byob'): where 'omakase' = any(tags); from mentions, jsonb_array_elements(dish_opinions) d where d->>'dish' ilike '%dumpling%'.
- People, not comments: mentions has a row per comment, and one regular can write dozens. Count people with count(distinct person). places.people and every rating count are already people.
- The rating covers every comment there is, however old, one verdict per person, their latest stated one (place_voices and place_category_voices list exactly those, voice 'pos', 'neg' or 'neutral'). pct_positive = pos / (pos + neg). rating_lower_bound is its Wilson lower bound: rank by it, so 3 of 3 does not beat 290 of 300. rankable: at least 10 people (8 in a category) gave a non-neutral verdict; below that pct_positive is noise. rated_best: people whose verdict was 2. recommenders: people whose latest word recommends it, stated or a bare endorse (how many send people there, not how well liked). badge: 'consensus' (busy and rated at or above the city median), 'overhyped_mixed' (busy, rated below it), 'hidden_gem' (not busy, rated in the top 15% of the quieter places), else null; busy is the tenth with the most recommenders. mention_count, people, first/last_mentioned_at and trending (a recent burst of attention) are all time. There is no combined score: order by one column and filter on the others.
- places.name, cuisine and areas come from the official list (areas are boroughs in New York), null where it has no match; name then falls back to entity_key. neighborhood is known outside New York only.
- What the data cannot be trusted for: mentions exist only for comments the extraction has read, which can start much later than comments do (check min(posted_at) from mentions before saying how a place used to be, or that nobody said something earlier). cuisine is the official list's label and is often wrong or null: find a cuisine by tags, dishes and comment text as well. is_chain and closed lag; a comment saying a place closed is better evidence. One restaurant can sit under several entity_keys (a misspelling, a branch, a short name): look for near-identical keys and add them up before ranking or saying a place is barely mentioned. There is no neighbourhood column for New York, but there are street addresses: the place tool's location section and official_records.addresses give each branch's address, and mentions.location and the comment text say where commenters put it. "In the West Village" or "near Penn Station" has to be checked against those, place by place: an address forty blocks away is not near, whatever thread the place turned up in. A place with several branches is near only if one of them is.
- permalink is null when the comment was later deleted from Reddit; it can still be cited by comment_id.
- Speed: start from entity_key, comment_id, thread_id or a saved set; those are indexed. A filter on tags or levels alone reads every mention (about 3 s); a body ilike over all comments needs a posted_at range, or use the search tool. Each call has a few seconds. Array columns must be one-dimensional; build nested data with jsonb_agg.
- Saved sets: a result set another tool saved (s1, s2, ...) is a relation of that name with the columns its reply listed. Join it like a view: from s1 join mentions m using (comment_id). A set from search or place names a comment's date created_utc (posted_at in the views).
- Do arithmetic here (count, sum, avg, round, percentages, differences, date_trunc for trends), never in your head."""


def listing():
    """One line per view: its name, what a row is, then its columns and types."""
    lines = ["Views"]
    for name, about, columns in VIEWS:
        cols = ", ".join(f"{c} {t}" for c, t in columns)
        lines.append(f"{name}: {about}\n  {cols}")
    return "\n".join(lines)


SCHEMA_TEXT = listing() + "\n\n" + NOTES
