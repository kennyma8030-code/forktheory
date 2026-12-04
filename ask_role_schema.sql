-- ===========================================================================
-- Ask mode's SQL tool (app/ask/sql.py), step one: the schema its views live
-- in and the only role it reads them as. APPLIED BY HAND, once, by the
-- owner; nothing applies it automatically (it is not in refresh.SQL_FILES).
--
-- The tool runs one SELECT a model wrote, and that model reads Reddit
-- comments, any of which may try to steer it. So what the query can touch is
-- decided by the database, not by inspecting its text:
--
--   * schema `ask` holds the curated views of ask_views_schema.sql and
--     nothing else;
--   * role `nyceats_ask` logs in on a connection of its own (ASK_DATABASE_URL)
--     and can read that schema and nothing else: no grant on any table in
--     `public`, no membership in any role (so SET ROLE has nowhere to go),
--     read-only transactions, short timeouts and a temp-file cap by default.
--     The views run with their owner's rights, which is how the role reads
--     tables it has no grant on, and only through them.
--
-- What the role can still do that no grant controls: call the functions
-- PUBLIC may call. The tool's text check refuses the ones with effects
-- outside the query (advisory locks, set_config, sleeping, signalling); the
-- role's own limits bound the rest. Nothing is revoked from PUBLIC, which
-- would reach every role the pipeline might run as.
--
-- Needs a superuser (temp_file_limit is a superuser setting). Idempotent.
-- The owner's steps, in order:
--   1. psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -1 -f ask_role_schema.sql
--   2. psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -1 -f ask_views_schema.sql
--      (or let the poller's next boot build the views: it does so only once
--      schema `ask` exists, and rebuilds them whenever the scoring files take
--      them away)
--   3. psql "$DATABASE_URL" -c '\password nyceats_ask'
--   4. on the web service: ASK_DATABASE_URL=postgresql://nyceats_ask:<password>@<host>:<port>/<db>
-- The role has no password until step 3: a secret never goes in a file. On
-- production's pg_hba (checked 2026-12-03) a role without a password can log
-- in only over the local socket or loopback, as every role there can; over
-- the network it needs the password.
-- ===========================================================================

select set_config('lock_timeout', '5s', true) where current_setting('lock_timeout') = '0';

create schema if not exists ask;
comment on schema ask is
  'Curated, read-only views for Ask mode''s SQL tool (ask_views_schema.sql). Nothing else belongs here.';
revoke all on schema ask from public;

-- NOINHERIT and no memberships: with nothing to switch to, a `set role` or
-- set_config('role', ...) smuggled into a query has no target. The
-- connection limit keeps a burst of tool calls from using the database's
-- connections up: two web processes run at most four tools at a time each,
-- one connection per call. Attributes are re-asserted on every run, so an
-- accidental grant of one is undone here.
--
-- The session defaults bound a connection made some other way with these
-- credentials too (psql, a misconfigured client), under the per-call
-- settings the tool makes itself:
--   read-only       a second line behind the missing write grants
--   timeouts        no statement past 8 s, no transaction past 12 s, no lock
--                   wait past 1 s (a refresh's drop must not stall it), no
--                   idle transaction past 10 s: whatever a session holds,
--                   an advisory lock included, is gone within seconds even
--                   if the web process dies mid-call
--   temp_file_limit a sort or hash that spills cannot fill the volume
--   search_path     the curated views first, the catalog only after them
-- transaction_timeout is Postgres 17's; production is 18.
do $$
begin
  if not exists (select 1 from pg_roles where rolname = 'nyceats_ask') then
    create role nyceats_ask login;
  end if;
  alter role nyceats_ask login nosuperuser nocreatedb nocreaterole noinherit noreplication
    nobypassrls connection limit 8;
  alter role nyceats_ask set default_transaction_read_only = on;
  alter role nyceats_ask set statement_timeout = '8s';
  alter role nyceats_ask set lock_timeout = '1s';
  alter role nyceats_ask set idle_in_transaction_session_timeout = '10s';
  alter role nyceats_ask set temp_file_limit = '256MB';
  alter role nyceats_ask set work_mem = '32MB';
  alter role nyceats_ask set search_path = ask, pg_catalog;
  alter role nyceats_ask set standard_conforming_strings = on;
  if current_setting('server_version_num')::int >= 170000 then
    execute 'alter role nyceats_ask set transaction_timeout = ''12s''';
  end if;
end $$;

grant usage on schema ask to nyceats_ask;
-- Views made later in `ask` by the same owner are readable as they appear;
-- ask_views_schema.sql grants again after every rebuild all the same.
alter default privileges in schema ask grant select on tables to nyceats_ask;
grant select on all tables in schema ask to nyceats_ask;
