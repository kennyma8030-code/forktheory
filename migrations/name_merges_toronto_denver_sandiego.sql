-- Places that sat on the board under two names, from the pairs with 5 or more people on the smaller
-- name that search already hid (issue 30). Each pair was read against its comments, the city's
-- list and what was looked up on the web; every doubtful one and a random 50 of the others were
-- read a second time by a reader who had not seen the first verdict. A name that several places
-- share is left as it was: it is neither merged nor hidden here.
--
-- A pair goes to the name on the city's list, so the row keeps its licence and address, and to the
-- one more people use where both or neither are listed. A spelling merged earlier into a name that
-- moves is moved with it ('follows ...'), because overrides do not chain.
--
-- Researched details do not follow a merge (SPEC.md): load the file that puts them under the kept
-- names after this, and rebuild the similar restaurants of these cities after the refresh.
--
-- Order: after city_merges_toronto_denver_sandiego.sql, whose upserts would otherwise overwrite the
-- names both files decide. It sent "friends house korean" and "cochinos" apart from the other names
-- of the same two places; this puts each place under the one target that file had already chosen.
--
-- Safe to re-run: every row is an upsert. Undo, then refresh:
--   delete from alias_overrides
--    where subreddit in ('FoodToronto', 'denverfood', 'FoodSanDiego') and note like 'review 2026-12b:%';
--   insert into alias_overrides (subreddit, entity_key, resolved_key, note) values
--     ('denverfood', 'cochino', 'cochino taco', 'review 2026-12: short name'),
--     ('FoodSanDiego', 'friends house', 'friends house kitchen', 'review 2026-12: licensed name of the same place');

begin;

do $$
declare missing text;
begin
  select string_agg(c, ', ') into missing from unnest(array['FoodToronto', 'denverfood', 'FoodSanDiego']) c
  where not exists (select 1 from alias_overrides o where o.subreddit = c and o.note like 'review 2026-12:%');
  if missing is not null then
    raise exception 'run migrations/city_merges_toronto_denver_sandiego.sql before this file (no rows of it for %)', missing;
  end if;
end $$;

-- r/FoodToronto
insert into alias_overrides (subreddit, entity_key, resolved_key, note) values
  ('FoodToronto', 'crumb', 'crumbs', 'review 2026-12b: plural or spacing'),
  ('FoodToronto', 'greens', 'greens vegetarian', 'review 2026-12b: short or longer name'),
  ('FoodToronto', 'hot house', 'hothouse', 'review 2026-12b: plural or spacing'),
  ('FoodToronto', 'hotpot', 'hot pot', 'review 2026-12b: plural or spacing'),
  ('FoodToronto', 'king noodle', 'kings noodle', 'review 2026-12b: plural or spacing'),
  ('FoodToronto', 'lucy', 'lucys', 'review 2026-12b: plural or spacing'),
  ('FoodToronto', 'maru japanese bistro', 'maru', 'review 2026-12b: short or longer name'),
  ('FoodToronto', 'sarang', 'sarang kitchen', 'review 2026-12b: short or longer name'),
  ('FoodToronto', 'side piece pizza', 'side piece', 'review 2026-12b: short or longer name'),
  ('FoodToronto', 'taste of china', 'taste of china seafood', 'review 2026-12b: short or longer name'),
  ('FoodToronto', 'tata', 'tatas', 'review 2026-12b: plural or spacing'),
  ('FoodToronto', 'toto', 'toto sushi', 'review 2026-12b: short or longer name'),
  ('FoodToronto', 'yu', 'yu seafood', 'review 2026-12b: short or longer name'),
  ('FoodToronto', 'yummy yummy', 'yummy yummy dumplings', 'review 2026-12b: short or longer name')
on conflict (subreddit, entity_key) do update
  set resolved_key = excluded.resolved_key, note = excluded.note, created_at = now()
  where (alias_overrides.resolved_key, alias_overrides.note) is distinct from (excluded.resolved_key, excluded.note);

-- r/denverfood
insert into alias_overrides (subreddit, entity_key, resolved_key, note) values
  ('denverfood', 'cochino', 'cochino taco', 'review 2026-12b: same place'),
  ('denverfood', 'cochinos', 'cochino taco', 'review 2026-12b: same place'),
  ('denverfood', 'hideaway', 'hideaway steakhouse', 'review 2026-12b: short or longer name'),
  ('denverfood', 'pomodoros', 'pomodoro', 'review 2026-12b: plural or spacing')
on conflict (subreddit, entity_key) do update
  set resolved_key = excluded.resolved_key, note = excluded.note, created_at = now()
  where (alias_overrides.resolved_key, alias_overrides.note) is distinct from (excluded.resolved_key, excluded.note);

-- r/FoodSanDiego
insert into alias_overrides (subreddit, entity_key, resolved_key, note) values
  ('FoodSanDiego', 'annies', 'annies burgers', 'review 2026-12b: short or longer name'),
  ('FoodSanDiego', 'cotija', 'cotijas', 'review 2026-12b: plural or spacing'),
  ('FoodSanDiego', 'early bird', 'earlybird', 'review 2026-12b: plural or spacing'),
  ('FoodSanDiego', 'friends house', 'friends house kitchen', 'review 2026-12b: same place'),
  ('FoodSanDiego', 'friends house korean', 'friends house kitchen', 'review 2026-12b: same place'),
  ('FoodSanDiego', 'mission bagels', 'mission bagel', 'review 2026-12b: plural or spacing'),
  ('FoodSanDiego', 'nonnas', 'nonna', 'review 2026-12b: plural or spacing'),
  ('FoodSanDiego', 'pop up bagels', 'popup bagels', 'review 2026-12b: plural or spacing'),
  ('FoodSanDiego', 'sombrero', 'sombreros', 'review 2026-12b: plural or spacing'),
  ('FoodSanDiego', 'sonnys pizza', 'sonnys', 'review 2026-12b: short or longer name')
on conflict (subreddit, entity_key) do update
  set resolved_key = excluded.resolved_key, note = excluded.note, created_at = now()
  where (alias_overrides.resolved_key, alias_overrides.note) is distinct from (excluded.resolved_key, excluded.note);

-- Overrides do not chain, so no name may still point at one that this file moved on, and nothing
-- may be merged into a name that is hidden.
do $$
declare bad text;
begin
  select string_agg(o.subreddit || ':' || o.entity_key || ' -> ' || o.resolved_key || ' -> ' || t.resolved_key, ', ') into bad
  from alias_overrides o
  join alias_overrides t on t.subreddit = o.subreddit and t.entity_key = o.resolved_key
  where o.subreddit in ('FoodToronto', 'denverfood', 'FoodSanDiego') and t.resolved_key <> t.entity_key
    and (o.note like 'review 2026-12b:%' or t.note like 'review 2026-12b:%');
  if bad is not null then raise exception 'merge target re-pointed by another override: %', bad; end if;
  select string_agg(o.subreddit || ':' || o.entity_key || ' -> ' || o.resolved_key, ', ') into bad
  from alias_overrides o
  join excluded_entities x on x.subreddit = o.subreddit and x.entity_key = o.resolved_key
  where o.subreddit in ('FoodToronto', 'denverfood', 'FoodSanDiego') and o.note like 'review 2026-12b:%';
  if bad is not null then raise exception 'merged into a hidden name: %', bad; end if;
end $$;

commit;
