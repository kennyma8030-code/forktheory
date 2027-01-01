-- "moes" in r/FoodNYC was merged into Moe's Doughs in October. Read again on 2026-12-31, comment by
-- comment, 63 of the 82 people who typed it mean the donut shop in Greenpoint. About 14 mean Moe's
-- Pastrami & Burger on Flatbush Avenue, and a few Moe's Southwest Grill, so nearly one in five was
-- scored for the wrong restaurant. That is past the one in ten this review allows, so the short name
-- is pinned to itself and hidden, as Denver's "moes" already is. The places keep what people wrote
-- under their full names: "moes doughs" has 44 people of its own.
--
-- After it: refresh, then rebuild New York's similar restaurants, which still compare Moe's Doughs by
-- what was said of the pastrami place (similar.py --city FoodNYC --write).
--
-- The stored summary of "moes doughs" stays as it is, because a place is written again when it gains
-- comments and never when it loses them, and 57 of the 75 it was written from were typed "moes". The
-- line the site shows says nothing of pastrami; only the longer text stored beside it
-- does. To write it again, which costs about a tenth of a cent ($0.0011 last time) and puts the daily
-- model's line in place of the hand-loaded one, so it needs a yes of its own:
--   python summarize.py --keys "moes doughs" --force --max-usd 0.10
--
-- Safe to re-run: every row is an upsert. Undo, then refresh:
--   delete from excluded_entities
--    where subreddit = 'FoodNYC' and entity_key = 'moes' and note like '%(review 2026-12c)';
--   update alias_overrides
--      set resolved_key = 'moes doughs', note = 'review 2026-10: was fuzzy -> moes cafe', created_at = now()
--    where subreddit = 'FoodNYC' and entity_key = 'moes' and note like 'review 2026-12c:%';

begin;

insert into alias_overrides (subreddit, entity_key, resolved_key, note) values
  ('FoodNYC', 'moes', 'moes', 'review 2026-12c: ambiguous, pinned to itself')
on conflict (subreddit, entity_key) do update
  set resolved_key = excluded.resolved_key, note = excluded.note, created_at = now();

insert into excluded_entities (subreddit, entity_key, note) values
  ('FoodNYC', 'moes', 'ambiguous: Moe''s Doughs, Moe''s Pastrami & Burger and Moe''s Southwest Grill (review 2026-12c)')
on conflict (subreddit, entity_key) do update set note = excluded.note, created_at = now();

-- A name still merged into a hidden one would take its comments off the board with it.
do $$
declare bad text;
begin
  select string_agg(entity_key, ', ') into bad from alias_overrides
  where subreddit = 'FoodNYC' and resolved_key = 'moes' and entity_key <> 'moes';
  if bad is not null then raise exception 'merged into "moes", which this hides: %', bad; end if;
end $$;

commit;
