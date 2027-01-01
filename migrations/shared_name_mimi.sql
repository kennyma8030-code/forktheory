-- "mimi" and "mimis" in r/FoodToronto are typed for two restaurants: Mimi Chinese on Davenport Road
-- and the Vietnamese one on Gerrard Street East. Both are pinned to themselves and hidden. "mimi
-- chinese", which about fifty people wrote in full, was merged into "mimi" and gets its own row back,
-- with "mimis chinese" merged into it.
--
-- Run it only once the site serves app/data/toronto_locations.json with the pin under "mimi
-- chinese", or the restaurant is off the map until it does. After it: place_labels.py, refresh, then
-- similar.py --city FoodToronto --write.
--
-- Safe to re-run: every row is an upsert. Undo, then refresh:
--   delete from excluded_entities where note like '%(review 2027-01b)';
--   delete from alias_overrides where subreddit = 'FoodToronto' and entity_key in ('mimi', 'mimis') and note like 'review 2027-01b:%';
--   update alias_overrides o set resolved_key = 'mimi', note = w.note, created_at = now()
--     from (values ('mimi chinese', 'review 2026-12: with descriptor'), ('mimis chinese', 'review 2026-12: spelling')) w (key, note)
--    where o.subreddit = 'FoodToronto' and o.entity_key = w.key and o.note like 'review 2027-01b:%';

begin;

insert into alias_overrides (subreddit, entity_key, resolved_key, note) values
  ('FoodToronto', 'mimi', 'mimi', 'review 2027-01b: ambiguous, pinned to itself'),
  ('FoodToronto', 'mimis', 'mimis', 'review 2027-01b: ambiguous, pinned to itself'),
  ('FoodToronto', 'mimi chinese', 'mimi chinese', 'review 2027-01b: the full name, kept when mimi is hidden'),
  ('FoodToronto', 'mimis chinese', 'mimi chinese', 'review 2027-01b: spelling')
on conflict (subreddit, entity_key) do update
  set resolved_key = excluded.resolved_key, note = excluded.note, created_at = now();

insert into excluded_entities (subreddit, entity_key, note) values
  ('FoodToronto', 'mimi', 'ambiguous: Mimi Chinese and the Vietnamese restaurant on Gerrard Street East (review 2027-01b)'),
  ('FoodToronto', 'mimis', 'ambiguous: Mimi Chinese and the Vietnamese restaurant on Gerrard Street East (review 2027-01b)')
on conflict (subreddit, entity_key) do update set note = excluded.note, created_at = now();

-- A name still merged into a hidden one would take its comments off the board with it.
do $$
declare bad text;
begin
  select string_agg(o.entity_key, ', ') into bad from alias_overrides o
  join excluded_entities x on x.subreddit = o.subreddit and x.entity_key = o.resolved_key
  where x.note like '%(review 2027-01b)' and o.entity_key <> o.resolved_key;
  if bad is not null then raise exception 'merged into a name this hides: %', bad; end if;
end $$;

commit;
