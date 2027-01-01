-- Short names that two or more restaurants share, and four that only ever meant one. The comments of
-- each were read in December 2026, one person at a time. A name is hidden when more than one person
-- in ten, and more than one person, mean another place by it: its score would mix the two, and no
-- rule by name can tell them apart. Each is pinned to itself, so that nothing merges it again, and
-- the restaurants keep what people wrote under their full names. New York's "kings" and "milanos"
-- are pinned already.
--
-- "renegade" was sent to Renegade Burrito in December, but it is also a brewery. "inaba" is a soba
-- and tempura restaurant in Torrance and a sushi counter; "inaba japanese", the full name of the
-- first, was merged into it and gets its own row back. Everyone who typed "casa blanca" means
-- Casablanca in Venice, not the licence of that name in Hacienda Heights. Toronto's "mimi" is in
-- shared_name_mimi.sql, because its pin has to move with it.
--
-- After it: place_labels.py, refresh, then similar.py --write for New York, Los Angeles, Chicago,
-- Denver, San Diego and Toronto.
--
-- Safe to re-run: every row is an upsert. Undo, then refresh:
--   delete from excluded_entities where note like '%(review 2027-01)';
--   delete from alias_overrides
--    where note like 'review 2027-01:%' and (subreddit, entity_key) not in (('denverfood', 'renegade'), ('FoodLosAngeles', 'inaba japanese'));
--   update alias_overrides set resolved_key = 'renegade burrito', note = 'review 2026-12: short name', created_at = now()
--    where subreddit = 'denverfood' and entity_key = 'renegade' and note like 'review 2027-01:%';
--   update alias_overrides set resolved_key = 'inaba', note = 'review 2026-11: same place', created_at = now()
--    where subreddit = 'FoodLosAngeles' and entity_key = 'inaba japanese' and note like 'review 2027-01:%';

begin;

insert into alias_overrides (subreddit, entity_key, resolved_key, note) values
  ('FoodNYC', 'normas', 'normas', 'review 2027-01: ambiguous, pinned to itself'),
  ('FoodNYC', 'chloes', 'chloes', 'review 2027-01: ambiguous, pinned to itself'),
  ('FoodNYC', 'okiburu', 'okiburu', 'review 2027-01: ambiguous, pinned to itself'),
  ('FoodNYC', 'roman', 'roman', 'review 2027-01: ambiguous, pinned to itself'),
  ('FoodNYC', 'jacob', 'jacob', 'review 2027-01: ambiguous, pinned to itself'),
  ('FoodNYC', 'santa fe', 'santa fe', 'review 2027-01: ambiguous, pinned to itself'),
  ('FoodNYC', 'boat house', 'boat house', 'review 2027-01: ambiguous, pinned to itself'),
  ('FoodNYC', 'lenas', 'lenas', 'review 2027-01: ambiguous, pinned to itself'),
  ('FoodNYC', 'ottomanellis', 'ottomanellis', 'review 2027-01: ambiguous, pinned to itself'),
  ('FoodNYC', 'yayas', 'yayas', 'review 2027-01: ambiguous, pinned to itself'),
  ('FoodLosAngeles', 'maestros', 'maestros', 'review 2027-01: ambiguous, pinned to itself'),
  ('FoodLosAngeles', 'park', 'park', 'review 2027-01: ambiguous, pinned to itself'),
  ('FoodLosAngeles', 'cocos', 'cocos', 'review 2027-01: ambiguous, pinned to itself'),
  ('FoodLosAngeles', 'inaba', 'inaba', 'review 2027-01: ambiguous, pinned to itself'),
  ('FoodLosAngeles', 'ab', 'ab', 'review 2027-01: ambiguous, pinned to itself'),
  ('FoodLosAngeles', 'knead', 'knead', 'review 2027-01: ambiguous, pinned to itself'),
  ('FoodLosAngeles', 'katz deli', 'katz deli', 'review 2027-01: ambiguous, pinned to itself'),
  ('chicagofood', 'perrys', 'perrys', 'review 2027-01: ambiguous, pinned to itself'),
  ('chicagofood', 'rockys', 'rockys', 'review 2027-01: ambiguous, pinned to itself'),
  ('chicagofood', 'claras', 'claras', 'review 2027-01: ambiguous, pinned to itself'),
  ('chicagofood', 'mira', 'mira', 'review 2027-01: ambiguous, pinned to itself'),
  ('denverfood', 'kona', 'kona', 'review 2027-01: ambiguous, pinned to itself'),
  ('denverfood', 'olivers', 'olivers', 'review 2027-01: ambiguous, pinned to itself'),
  ('denverfood', 'odyssey', 'odyssey', 'review 2027-01: ambiguous, pinned to itself'),
  ('denverfood', 'renegade', 'renegade', 'review 2027-01: ambiguous, pinned to itself'),
  ('FoodSanDiego', 'bluewater grill', 'bluewater grill', 'review 2027-01: ambiguous, pinned to itself'),
  ('FoodSanDiego', 'chula', 'chula', 'review 2027-01: ambiguous, pinned to itself'),
  ('FoodSanDiego', 'tap room', 'tap room', 'review 2027-01: ambiguous, pinned to itself'),
  ('FoodToronto', 'chica', 'chica', 'review 2027-01: ambiguous, pinned to itself'),
  ('FoodToronto', 'fresco', 'fresco', 'review 2027-01: ambiguous, pinned to itself'),
  ('FoodLosAngeles', 'inaba japanese', 'inaba japanese', 'review 2027-01: the full name, kept when inaba is hidden'),
  ('FoodNYC', 'roberts', 'robert', 'review 2027-01: spelling'),
  ('FoodNYC', 'cauldron', 'cauldron chicken', 'review 2027-01: short name'),
  ('FoodLosAngeles', 'casa blanca', 'casablanca', 'review 2027-01: spelling, the one in Venice'),
  ('FoodToronto', 'future', 'future bakery', 'review 2027-01: short name')
on conflict (subreddit, entity_key) do update
  set resolved_key = excluded.resolved_key, note = excluded.note, created_at = now();

insert into excluded_entities (subreddit, entity_key, note) values
  ('FoodNYC', 'normas', 'ambiguous: typed for more than one restaurant (review 2027-01)'),
  ('FoodNYC', 'milanos', 'ambiguous: typed for more than one restaurant (review 2027-01)'),
  ('FoodNYC', 'chloes', 'ambiguous: typed for more than one restaurant (review 2027-01)'),
  ('FoodNYC', 'okiburu', 'ambiguous: typed for more than one restaurant (review 2027-01)'),
  ('FoodNYC', 'kings', 'ambiguous: typed for more than one restaurant (review 2027-01)'),
  ('FoodNYC', 'roman', 'ambiguous: typed for more than one restaurant (review 2027-01)'),
  ('FoodNYC', 'jacob', 'ambiguous: typed for more than one restaurant (review 2027-01)'),
  ('FoodNYC', 'santa fe', 'ambiguous: typed for more than one restaurant (review 2027-01)'),
  ('FoodNYC', 'boat house', 'ambiguous: typed for more than one restaurant (review 2027-01)'),
  ('FoodNYC', 'lenas', 'ambiguous: typed for more than one restaurant (review 2027-01)'),
  ('FoodNYC', 'ottomanellis', 'ambiguous: typed for more than one restaurant (review 2027-01)'),
  ('FoodNYC', 'yayas', 'ambiguous: typed for more than one restaurant (review 2027-01)'),
  ('FoodLosAngeles', 'maestros', 'ambiguous: typed for more than one restaurant (review 2027-01)'),
  ('FoodLosAngeles', 'park', 'ambiguous: typed for more than one restaurant (review 2027-01)'),
  ('FoodLosAngeles', 'cocos', 'ambiguous: typed for more than one restaurant (review 2027-01)'),
  ('FoodLosAngeles', 'inaba', 'ambiguous: typed for more than one restaurant (review 2027-01)'),
  ('FoodLosAngeles', 'ab', 'ambiguous: typed for more than one restaurant (review 2027-01)'),
  ('FoodLosAngeles', 'knead', 'ambiguous: typed for more than one restaurant (review 2027-01)'),
  ('FoodLosAngeles', 'katz deli', 'ambiguous: typed for more than one restaurant (review 2027-01)'),
  ('chicagofood', 'perrys', 'ambiguous: typed for more than one restaurant (review 2027-01)'),
  ('chicagofood', 'rockys', 'ambiguous: typed for more than one restaurant (review 2027-01)'),
  ('chicagofood', 'claras', 'ambiguous: typed for more than one restaurant (review 2027-01)'),
  ('chicagofood', 'mira', 'ambiguous: typed for more than one restaurant (review 2027-01)'),
  ('denverfood', 'kona', 'ambiguous: typed for more than one restaurant (review 2027-01)'),
  ('denverfood', 'olivers', 'ambiguous: typed for more than one restaurant (review 2027-01)'),
  ('denverfood', 'odyssey', 'ambiguous: typed for more than one restaurant (review 2027-01)'),
  ('denverfood', 'renegade', 'ambiguous: typed for more than one restaurant (review 2027-01)'),
  ('FoodSanDiego', 'bluewater grill', 'ambiguous: typed for more than one restaurant (review 2027-01)'),
  ('FoodSanDiego', 'chula', 'ambiguous: typed for more than one restaurant (review 2027-01)'),
  ('FoodSanDiego', 'tap room', 'ambiguous: typed for more than one restaurant (review 2027-01)'),
  ('FoodToronto', 'chica', 'ambiguous: typed for more than one restaurant (review 2027-01)'),
  ('FoodToronto', 'fresco', 'ambiguous: typed for more than one restaurant (review 2027-01)')
on conflict (subreddit, entity_key) do update set note = excluded.note, created_at = now();

-- A name still merged into a hidden one would take its comments off the board with it.
do $$
declare bad text;
begin
  select string_agg(o.entity_key, ', ') into bad from alias_overrides o
  join excluded_entities x on x.subreddit = o.subreddit and x.entity_key = o.resolved_key
  where x.note like '%(review 2027-01)' and o.entity_key <> o.resolved_key;
  if bad is not null then raise exception 'merged into a name this hides: %', bad; end if;
end $$;

commit;
