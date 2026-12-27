-- ===========================================================================
-- Name resolution status. Read-only: nothing here drops a mention.
--
-- A name missing from the city's list is NOT evidence it is fake. It may have
-- opened since the last inspection, be a truck, sit outside the five boroughs,
-- or be a nickname nobody licenses under ("Luger"). So the join reports, it
-- does not filter.
--
-- Per city: a typed name is one row per subreddit it was typed in, checked
-- against that city's own list (`places`, scoring_mentions.sql).
--
-- What separates a hallucination from an unlisted real place is corroboration:
-- an invented name appears once, from one person. A real one gets repeated.
-- ===========================================================================

-- A table. Every leaderboard row reaches this through a lateral to report how
-- confidently its name matched, and worked out per request that meant
-- a word_similarity lateral over 8,769 keys -- measured at ~2s, which a 50-row
-- page paid fifty times.
create table mention_resolution (
  subreddit        text not null,
  entity_key       text not null,
  mentions         bigint not null,
  distinct_authors bigint not null,
  threads          bigint not null,
  exact_match      text,
  cuisine          text,
  is_chain         boolean,
  -- best trigram candidate when nothing matches exactly (entity_alias.fuzzy_key)
  fuzzy_match      text,
  fuzzy_score      numeric,
  status           text not null,
  constraint mention_resolution_pk primary key (subreddit, entity_key)
);
create index mention_resolution_status_idx on mention_resolution(subreddit, status);

-- Report again on the names of these places (NULL: every name of the city).
-- A name's mentions all lie among its place's rows, so those are all it reads.
create function resolve_names(p_city text, p_places text[]) returns bigint language plpgsql as $$
declare gone bigint; n bigint;
begin
  delete from mention_resolution r
  where r.subreddit = p_city
    and not exists (select 1 from entity_alias a where a.subreddit = p_city and a.entity_key = r.entity_key);
  get diagnostics gone = row_count;

  insert into mention_resolution as r
  select p_city, k.typed_key, k.mentions, k.distinct_authors, k.threads,
         x.name, x.cuisine, x.is_chain,
         fz.name, case when x.name is null then a.score end,
         case
           when x.name is not null       then 'exact'
           -- TUNE. 0.75 sits in the gap measured on real extractions: correct
           -- matches scored 0.80+, incorrect ones 0.60 and below. Tested on the
           -- score itself, not on its two shown digits.
           when fz.near >= 0.75          then 'fuzzy'
           when k.voices >= 3            then 'unlisted'   -- corroborated
           else                               'unverified' -- 1-2 people, no match
         end
  from (select w.entity_key, w.typed_key,
               count(*)                                                        as mentions,
               count(distinct w.author) filter (where w.author <> '[deleted]') as distinct_authors,
               count(distinct w.author)                                        as voices,
               count(distinct w.thread_id)                                     as threads
        from mention_weights w
        where w.subreddit = p_city and (p_places is null or w.entity_key = any(p_places))
        group by 1, 2) k
  join entity_alias a on a.subreddit = p_city and a.entity_key = k.typed_key
  left join lateral (select l.name, l.cuisine, l.is_chain from places l
                     where l.subreddit = p_city and l.name_key = k.typed_key) x on true
  left join lateral (select l.name, word_similarity(k.typed_key, l.name_key) as near from places l
                     where x.name is null and l.subreddit = p_city and l.name_key = a.fuzzy_key) fz on true
  on conflict (subreddit, entity_key) do update
    set mentions = excluded.mentions, distinct_authors = excluded.distinct_authors, threads = excluded.threads,
        exact_match = excluded.exact_match, cuisine = excluded.cuisine, is_chain = excluded.is_chain,
        fuzzy_match = excluded.fuzzy_match, fuzzy_score = excluded.fuzzy_score, status = excluded.status
    where (r.mentions, r.distinct_authors, r.threads, r.exact_match, r.cuisine, r.is_chain, r.fuzzy_match,
           r.fuzzy_score, r.status) is distinct from
          (excluded.mentions, excluded.distinct_authors, excluded.threads, excluded.exact_match, excluded.cuisine,
           excluded.is_chain, excluded.fuzzy_match, excluded.fuzzy_score, excluded.status);
  get diagnostics n = row_count;
  return gone + n;
end $$;
