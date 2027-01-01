-- A summary is stored under the name its place had when it was written (place_summaries), and a
-- merge does not move it. Most of the December merges go to the name on the city's licence list,
-- which hardly anyone types and which so has no summary, and the place would lose the one it shows
-- until the summarizer reached it and was paid for. So the kept name gets a copy of the summary of
-- its most discussed spelling, where it has none of its own or a row with no text in it (nothing to
-- send, or a failed attempt). Only a row from before the merge is filled: one emptied since was
-- emptied with the merged comments in view, because the ones behind the old text are gone. A merge
-- noted "a location of ..." is left out: what was said of one branch is not a summary of the chain.
--
-- Run it in ONE transaction with the merges, last, and only this way (from the repo root):
--   python migrations/run_together.py migrations/city_merges_toronto_denver_sandiego.sql \
--       migrations/name_merges_toronto_denver_sandiego.sql migrations/shared_name_moes.sql \
--       migrations/shared_names_chicago.sql migrations/carry_summaries_after_merges.sql
-- Not psql -1, and not the files one by one: each has its own begin and commit, so psql commits
-- after the first file whatever it was told. It reads the merges, so it cannot go first, and the
-- poller refreshes the board by itself every half hour: a refresh that lands between the merges and
-- this puts the kept names on the board without a summary, the summary step after it pays for new
-- ones (200 places a pass), and a name that has one is skipped here.
--
-- A spelling keeps its row, and a summary that is there is never overwritten. A copy carries the
-- comments it was written from, so the summarizer writes the place again by its usual rule, once
-- five of the merged comments are new to it. usage says what was copied, and holds the whole row
-- without text that a copy took the place of.
--
-- Safe to re-run: a kept name that has a summary is left alone. Undo, before undoing the merges and
-- in one transaction with them. A copy the summarizer has written again since is a summary of its
-- own and stays:
--   delete from place_summaries where usage ->> 'copied_from' is not null and not usage ? 'replaced';
--   update place_summaries p
--      set (summary, summary_v1, model, prompt_hash, mention_count, last_mention_at, seen_comment_ids, input_comments,
--           input_chars, written_at, cost_usd, usage, attempts, error, failed_at, updated_at) =
--          (select r.summary, r.summary_v1, r.model, r.prompt_hash, r.mention_count, r.last_mention_at, r.seen_comment_ids, r.input_comments,
--                  r.input_chars, r.written_at, r.cost_usd, r.usage, r.attempts, r.error, r.failed_at, r.updated_at
--             from jsonb_populate_record(null::place_summaries, p.usage -> 'replaced') r)
--    where p.usage ->> 'copied_from' is not null;

begin;

insert into place_summaries (subreddit, resolved_key, summary, summary_v1, model, prompt_hash, mention_count,
                             last_mention_at, seen_comment_ids, input_comments, input_chars, written_at, usage)
select distinct on (o.subreddit, o.resolved_key)
       o.subreddit, o.resolved_key, s.summary, s.summary_v1, s.model, s.prompt_hash, s.mention_count,
       s.last_mention_at, s.seen_comment_ids, s.input_comments, s.input_chars, s.written_at,
       jsonb_build_object('copied_from', o.entity_key)
from alias_overrides o
join place_summaries s on s.subreddit = o.subreddit and s.resolved_key = o.entity_key
where o.resolved_key <> o.entity_key
  and o.note like 'review 2026-12%'
  and o.note not like '%: a location of %'
  and s.summary is not null
  and not exists (select 1 from place_summaries k
                  where k.subreddit = o.subreddit and k.resolved_key = o.resolved_key
                    and (k.summary is not null or k.written_at >= o.created_at))
  and not exists (select 1 from excluded_entities x
                  where x.subreddit = o.subreddit and x.entity_key = o.resolved_key)
order by o.subreddit, o.resolved_key, s.mention_count desc nulls last, o.entity_key
on conflict (subreddit, resolved_key) do update set
  summary = excluded.summary, summary_v1 = excluded.summary_v1, model = excluded.model,
  prompt_hash = excluded.prompt_hash, mention_count = excluded.mention_count,
  last_mention_at = excluded.last_mention_at, seen_comment_ids = excluded.seen_comment_ids,
  input_comments = excluded.input_comments, input_chars = excluded.input_chars,
  written_at = excluded.written_at, cost_usd = null, attempts = 0, error = null, failed_at = null,
  updated_at = now(), usage = excluded.usage || jsonb_build_object('replaced', to_jsonb(place_summaries))
  where place_summaries.summary is null;

commit;
