-- Six merges of November that are live in r/chicagofood and wrong, found on 2026-12-31 while
-- carrying the map pins of merged names over: the names have licences of their own at other
-- addresses. The comments of each were read one person at a time.
--
--   "georges" went to George's Deep Dish on Clark Street. Of the 175 people who typed it about 38,
--   more than one in five, mean another George's: the gyros at 34th and Halsted, the hot dogs in
--   Bucktown, the diner in Oak Park or the ice cream shop that closed. Pinned to itself and hidden;
--   "georges deep dish" has 113 people of its own.
--   "4 seasons" went to Four Seasons Dumpling in Bridgeport. 8 of its 15 people mean the pho place
--   at 48th and Ashland. Pinned to itself and hidden.
--   "cleos southern cuisine" went to Cleo's, the bar on Chicago Avenue. All 7 people mean the
--   Southern kitchen, which has three locations. It gets its own row back, and "cleos bronzeville
--   flagship", "cleos lakeview" and "cleos the loop", those three locations, go with it. "cleos" alone
--   is typed for both, about half and half, and is left as it is until that is decided.
--
-- After it: refresh, then rebuild Chicago's similar restaurants (similar.py --city chicagofood --write).
-- No summary needs a rewrite. Those of George's Deep Dish and Four Seasons Dumpling keep a few words
-- about the others in the longer text, which the site does not show; the lines it shows are right.
-- The one stored for "cleos" (read 2026-12-31) says that two places share the name, a soccer bar in
-- West Town and a Southern kitchen, which stays true while "cleos" alone is typed for both.
--
-- Safe to re-run: every row is an upsert. Undo, then refresh:
--   delete from excluded_entities
--    where subreddit = 'chicagofood' and entity_key in ('georges', '4 seasons') and note like '%(review 2026-12c)';
--   update alias_overrides o
--      set resolved_key = w.to_key, note = w.note, created_at = now()
--     from (values ('georges', 'georges deep dish', 'review 2026-11c: Edgewater deep dish pizza'),
--                  ('4 seasons', 'four seasons dumpling', 'review 2026-11c: bridgeport dumpling place'),
--                  ('cleos southern cuisine', 'cleos', 'review 2026-11c: full name'),
--                  ('cleos bronzeville flagship', 'cleos', 'review 2026-11c: location of same restaurant'),
--                  ('cleos lakeview', 'cleos', 'review 2026-11c: location of same restaurant'),
--                  ('cleos the loop', 'cleos', 'review 2026-11c: location of same restaurant')) w (key, to_key, note)
--    where o.subreddit = 'chicagofood' and o.entity_key = w.key and o.note like 'review 2026-12c:%';

begin;

insert into alias_overrides (subreddit, entity_key, resolved_key, note) values
  ('chicagofood', 'georges', 'georges', 'review 2026-12c: ambiguous, pinned to itself'),
  ('chicagofood', '4 seasons', '4 seasons', 'review 2026-12c: ambiguous, pinned to itself'),
  ('chicagofood', 'cleos southern cuisine', 'cleos southern cuisine', 'review 2026-12c: not the bar on Chicago Avenue'),
  ('chicagofood', 'cleos bronzeville flagship', 'cleos southern cuisine', 'review 2026-12c: a location of Cleo''s Southern Cuisine'),
  ('chicagofood', 'cleos lakeview', 'cleos southern cuisine', 'review 2026-12c: a location of Cleo''s Southern Cuisine'),
  ('chicagofood', 'cleos the loop', 'cleos southern cuisine', 'review 2026-12c: a location of Cleo''s Southern Cuisine')
on conflict (subreddit, entity_key) do update
  set resolved_key = excluded.resolved_key, note = excluded.note, created_at = now();

insert into excluded_entities (subreddit, entity_key, note) values
  ('chicagofood', 'georges', 'ambiguous: George''s Deep Dish and the George''s in Bridgeport, Bucktown and Oak Park (review 2026-12c)'),
  ('chicagofood', '4 seasons', 'ambiguous: Four Seasons Dumpling and the pho place on Ashland (review 2026-12c)')
on conflict (subreddit, entity_key) do update set note = excluded.note, created_at = now();

-- A name still merged into a hidden one would take its comments off the board with it.
do $$
declare bad text;
begin
  select string_agg(entity_key, ', ') into bad from alias_overrides
  where subreddit = 'chicagofood' and resolved_key in ('georges', '4 seasons') and entity_key <> resolved_key;
  if bad is not null then raise exception 'merged into a name this hides: %', bad; end if;
end $$;

commit;
