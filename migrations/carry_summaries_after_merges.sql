-- A summary is stored under the name its place had when it was written (place_summaries), and a
-- merge does not move it. Most of the December merges go to the name on the city's licence list,
-- which hardly anyone types and which so has no summary, and the place would lose the one it shows
-- until the summarizer reached it and was paid for. So the kept name gets a copy of the summary of
-- its most discussed spelling, where it has none of its own.
--
-- Run it after the merges, before or after the refresh. Nothing is overwritten and the spelling keeps
-- its row. A copy carries the comments it was written from, so the summarizer writes the place again
-- by its usual rule, once enough of the merged comments are new to it. usage says what was copied,
-- and a copy cost nothing.
--
-- Safe to re-run: a kept name that has a row is left alone. Undo, before undoing the merges:
--   delete from place_summaries where usage ->> 'copied_from' is not null;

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
  and s.summary is not null
  and not exists (select 1 from excluded_entities x
                  where x.subreddit = o.subreddit and x.entity_key = o.resolved_key)
order by o.subreddit, o.resolved_key, s.mention_count desc nulls last, o.entity_key
on conflict (subreddit, resolved_key) do nothing;

commit;
