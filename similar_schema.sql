-- The similar-places tables on their own, for a database that should get them
-- before the next deploy. schema.sql carries the same block, which is what a
-- poller boot applies; tests/test_similar_schema.py keeps the two alike.
-- similar-places-schema:begin
-- What similar.py worked out: for each place, up to ten places people describe
-- the same way, best first. A cache like every score: drop it and rebuild it.
-- entity_key and match_key are resolved keys as they were when it ran, so a
-- reader joins the board and loses any that has since been merged away.
-- `reasons` is why, strongest first, and never empty: for each, the word said
-- of this place, the word said of the match (often the same one), and a comment
-- saying each: [{"here": "pastrami", "there": "pastrami", "here_comment": "t1_a",
-- "there_comment": "t1_b"}]. The words of the comments are not kept here, so a
-- comment deleted later is never shown from this table.
create table if not exists similar_places (
  subreddit  text not null,
  entity_key text not null,
  rank       smallint not null,
  match_key  text not null,
  score      real not null,
  reasons    jsonb not null,
  primary key (subreddit, entity_key, rank)
);
-- When each city was last worked out, and what it cost.
create table if not exists similar_builds (
  subreddit text primary key,
  built_at  timestamptz not null default now(),
  places    integer not null,
  matches   integer not null,
  cost_usd  numeric(12, 8) not null
);
-- similar-places-schema:end
