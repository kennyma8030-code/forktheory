-- Ask's log: one row per question that reached the model (app/ask/loop.py).
--
-- A log, not evidence: nothing reads it to rank or score anything. It exists
-- to see what people ask and what the answers cost, to replay a question's
-- steps, and to hold the day's spend so the daily cap (ASK_DAILY_USD) is
-- shared by both uvicorn workers and survives a restart (loop.Ledger sums
-- today's usd here).
--
-- Nothing about the caller is kept beyond whether they were signed in: the
-- site stores nothing about who reads it (app/auth.py), and the question is
-- the only text a caller wrote.
--
-- The app writes with a plain INSERT and fails soft without this table, so
-- applying it is safe at any time. Idempotent.

create table if not exists ask_log (
  id                 bigserial primary key,
  created_at         timestamptz not null default now(),
  subreddit          text not null,
  signed_in          boolean not null,
  question           text not null,          -- the last user message
  turns              int not null,           -- messages in the conversation sent
  model              text not null,          -- ASK_MODEL; a fallback shows in trace.calls
  rounds             int not null,           -- model calls made
  input_tokens       int not null,           -- uncached input
  output_tokens      int not null,           -- thinking included
  cache_read_tokens  int not null,
  cache_write_tokens int not null,
  usd                numeric(12, 6) not null,
  ms                 int not null,
  outcome            text not null,          -- answered | cut_off | refused | failed
  answer             text,                   -- after citation checks; null when it failed
  notes              jsonb not null,
  trace              jsonb not null          -- every tool step with its full result, every model call
);

-- The daily cap sums today's rows on every request (at most every 15 s per worker).
create index if not exists ask_log_created_idx on ask_log (created_at);
