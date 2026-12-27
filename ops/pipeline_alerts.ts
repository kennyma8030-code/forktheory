// The pipeline's alarm: an hourly check that every stage is still moving.
//
// In December 2026 comments stopped arriving three times, for 2.8, 2.8 and 5
// days, and nobody was told. Nothing had crashed: the poller ran, asked an
// archive that was down, and logged "inserted 0". So this looks at what each
// stage last wrote and not at whether its process is up.
//
// It runs as the Railway function `pipeline-alerts` (one file on Bun, cron
// "20 * * * *", restart policy never). It is not deployed from this
// repository: after changing this file, paste it into the function again.
// A problem ends the run with exit code 1, which Railway reports as a crashed
// run; set ALERT_WEBHOOK_URL (a Discord or Slack incoming webhook) to have the
// words sent there as well.
//
// It keeps no state. A late stage is told of in the first three hours it is
// late and then every day at two fixed hours, so a run Railway skips is made
// up by the next one and nobody is told every hour. A check without an age is
// told of at fixed hours. Every session is read-only.
//
// Production's Postgres is small and mostly cold on purpose, so no query here
// reads a whole table: each takes a few days by an index, and at most
// SAMPLE rows of them.
//
//   DATABASE_URL       the database; unset, the run says so and ends well
//   SITE_URL           the site's public origin; unset, the site is not checked
//   ALERT_WEBHOOK_URL  optional
//   ALERT_EVERY_RUN    1 tells of every problem on every run, for testing
//
// What a stage was never asked to do is not late. These say what it was asked,
// under the names the scripts read; set each as a reference to the service that
// has it, so the two cannot differ:
//   EXTRACT_SUBREDDITS, EXTRACT_MIN_POST_AGE_HOURS                (extract-runner)
//   EMBED_SUBREDDITS, SUMMARY_SUBREDDITS, SUMMARY_EVERY_HOURS,
//   SUMMARY_MIN_MENTIONS, SUMMARY_NEW_MENTIONS, SUMMARY_NEW_SHARE (NYCEats)
// Unset, each is the script's own default, except that extraction is expected
// of every city that has a board.
import { SQL } from "bun";

const HOUR = 3_600_000;
// The hour this run stands for, so a cron that starts a few minutes late
// neither skips the hour a stage became late nor counts it twice.
const NOW = Math.floor(Date.now() / HOUR) * HOUR;
const EVERY_RUN = Bun.env.ALERT_EVERY_RUN === "1";

type Problem = { stage: string; what: string; tell: boolean };
const problems: Problem[] = [];
const say = (line: string) => console.log(line);

const span = (h: number) => (h >= 48 ? `${(h / 24).toFixed(1)} days` : `${Math.round(h)} hours`);

/** The hours (UTC) a problem that goes on is told of again: morning in New York. */
const DAILY = [13, 14];
const daily = () => DAILY.includes(new Date(NOW).getUTCHours());

/** `since` is when a stage last did its work, or when work began to wait for
 *  it; null is nothing waiting. Late once that is more than `limit` hours ago.
 *  The checks look back only some days, so in a long failure `since` moves
 *  along with the clock; that is why the reminder goes by the hour of the day
 *  and not by the age. */
function late(stage: string, since: Date | null, limit: number, what: (age: string) => string) {
  if (!since) return say(`ok    ${stage}: nothing waiting over ${span(limit)}`);
  const age = (Date.now() - since.getTime()) / HOUR;
  const over = Math.floor((NOW - since.getTime()) / HOUR) - limit;
  if (over < 0) return say(`ok    ${stage}: ${span(age)} (limit ${span(limit)})`);
  problems.push({ stage, what: what(span(age)), tell: over < 3 || daily() });
}

/** A problem with no age to go by: told of every three hours, or once a day. */
function wrong(stage: string, what: string, often: "3 hours" | "day") {
  problems.push({ stage, what, tell: often === "day" ? daily() : (NOW / HOUR) % 3 === 0 });
}

// Only the kind of an error is told: its message can carry the address.
const kind = (e: unknown) => (e as any).code ?? (e as Error).name;

const number = (name: string, otherwise: number) => {
  const v = Number(Bun.env[name]?.trim() || NaN);
  return Number.isFinite(v) ? v : otherwise;
};

/** The cities a setting names, spelled as the database has them, joined for
 *  string_to_array. Read as subreddits.parse reads it. */
function cities(name: string, known: string[], otherwise: string[]): string {
  const wanted = (Bun.env[name] ?? "").split(",").map((s) => s.trim().replace(/^r\//, "").toLowerCase()).filter(Boolean);
  if (!wanted.length) return otherwise.join(",");
  if (wanted.length === 1 && wanted[0] === "all") return known.join(",");
  const unknown = wanted.filter((w) => !known.some((k) => k.toLowerCase() === w));
  if (unknown.length) wrong("Settings", `${name} names ${unknown.join(", ")}, which has no comments.`, "day");
  return known.filter((k) => wanted.includes(k.toLowerCase())).join(",");
}

const HOME = "FoodNYC"; // subreddits.HOME
// embedding.MODEL_KEY: a comment is embedded when it has a vector under this
// key. tests/test_pipeline_alerts.py fails when the two differ.
const MODEL_KEY = "qwen/qwen3-embedding-8b@1024:deepinfra/us:unknown";
// The newest mentions a check looks at, however many a backfill just stored.
const SAMPLE = 10_000;
// Embeddings and summaries are asked about by city, and a mention does not say
// which it is of. So they start from the comments posted these last days, which
// an index has by city. Going back through the mentions instead means looking
// up each one's comment until enough are of the city: after half a million of
// other cities' were loaded in a day, that ran into the time limit.
const POSTED_DAYS = 14;
// A chunk that fails twice in a run leaves its comments for the next, so a
// few unread comments are normal and only this many are a stall.
const FEW = 10;

async function pipeline(url: string) {
  const db = new SQL(url, { max: 1, connectionTimeout: 20 });
  try {
    const sql = await db.reserve();
    await sql`set default_transaction_read_only = on`;
    await sql`set statement_timeout = '60s'`;
    // One stage that cannot be checked must not hide the ones after it.
    const check = async (stage: string, run: () => Promise<void>) => {
      try { await run(); } catch (e) { wrong(stage, `could not be checked (${kind(e)}).`, "3 hours"); }
    };

    // Every city with comments, found by stepping through the index from one
    // name to the next, and when its newest comments arrived. By the date they
    // were posted, so a load of old history does not pass for polling. Both
    // columns are in the order by, and the least name stands for "is there
    // one", because Postgres otherwise answers from another index or the
    // whole table, reading back through every city to the last comment of one
    // that has stopped.
    const found: { name: string; arrived: Date; board: boolean }[] = await sql`
      with recursive city(name) as (
        (select subreddit from comments order by subreddit limit 1)
        union all
        select (select c.subreddit from comments c where c.subreddit > city.name order by c.subreddit limit 1)
        from city where city.name is not null)
      select name,
             (select max(n.first_seen_at) filter (where n.subreddit = city.name)
              from (select c.subreddit, c.first_seen_at from comments c
                    where (c.subreddit, c.created_utc) <= (city.name, 'infinity'::timestamptz)
                    order by c.subreddit desc, c.created_utc desc limit 20) n) as arrived,
             (select min(b.entity_key) from entity_leaderboard b where b.subreddit = city.name) is not null as board
      from city where name is not null`;
    const known = found.map((c) => c.name);

    // Polling. Quiet spells are under four hours when all is well (45 days
    // to December 2026), and a whole day in the smallest city.
    await check("Polling", async () => {
      const [all] = await sql`select (select max(first_seen_at) from comments) as arrived,
                                     (select max(created_utc) from comments) as posted`;
      const archive = "The archive the poller reads (arctic-shift) is the first thing to check.";
      late("Polling", all.arrived, 6, (a) => `no new comment in any city for ${a}. ${archive}`);
      // Comments can arrive and still be old, when the archive itself is behind.
      if (all.arrived && Date.now() - all.arrived.getTime() < 6 * HOUR) {
        late("Polling", all.posted, 24, (a) => `comments arrive, but the newest was posted ${a} ago. The archive is behind.`);
        for (const c of found) late(`Polling r/${c.name}`, c.arrived, 36, (a) => `no new comment for ${a}, while other cities still get them.`);
      }
    });

    // Extraction runs once a day at 09:00 UTC, and takes a thread once its
    // post is two days old. A comment is due from then, or from when it
    // arrived if that is later, and late when it has waited longer than one
    // missed run. Each city by itself, and by the comments left unread, not
    // by when anything was last read: a run that stops at its cap, or skips a
    // city, still reads something every day. Only posts of the last week, so
    // history left unread on purpose does not count.
    await check("Extraction", async () => {
      const minAge = Math.ceil(number("EXTRACT_MIN_POST_AGE_HOURS", 48));
      const read = cities("EXTRACT_SUBREDDITS", known, found.filter((c) => c.board).map((c) => c.name));
      const waiting = await sql`
        select city.name, w.unread, w.since
        from unnest(string_to_array(${read}::text, ',')) as city(name)
        cross join lateral (
          select count(*)::int as unread, (array_agg(d.due order by d.due))[${FEW}::int] as since
          from (select greatest(c.first_seen_at, t.created_utc + make_interval(hours => ${minAge}::int)) as due
                from threads t
                join comments c on c.thread_id = t.id
                left join extraction_state s on s.item_id = c.id and s.version = 'v6'
                where t.subreddit = city.name
                  and t.created_utc > now() - make_interval(hours => ${minAge}::int + 120)
                  and t.created_utc < now() - make_interval(hours => ${minAge}::int + 36)
                  and c.first_seen_at < now() - interval '36 hours'
                  and btrim(c.body) not in ('', '[deleted]', '[removed]')
                  and s.extracted_at is null and s.extract_error is null) d) w`;
      for (const c of waiting) {
        late(`Extraction r/${c.name}`, c.since, 36, (a) => `${c.unread} comments on last week's posts are still unread, ` +
          `after up to ${a}. Look at extract-runner's last run: did it start, reach its cap, or leave this city out?`);
      }
    });

    // Embeddings follow extraction within an hour or so. What should have a
    // vector is what embed.py gives one: a comment with a mention, in a city
    // it is told to embed, not deleted, and with no error that still blocks it.
    // (Written as a lookup, not as "not exists", which reads every vector.)
    await check("Embeddings", async () => {
      const [w] = await sql`
        with recent as materialized (
          select m.comment_id, m.created_at
          from comments c join mentions m on m.comment_id = c.id
          where c.created_utc > now() - make_interval(days => ${POSTED_DAYS}::int)
            and m.created_at > now() - interval '7 days' and m.created_at < now() - interval '24 hours'
            and c.subreddit = any(string_to_array(${cities("EMBED_SUBREDDITS", known, [HOME])}::text, ','))
          order by m.created_at desc limit ${SAMPLE}::int)
        select count(distinct c.id)::int as missing, min(r.created_at) as since
        from recent r
        join comments c on c.id = r.comment_id
        where c.body not in ('[deleted]', '[removed]')
          and (select e.comment_id from comment_embeddings e where e.comment_id = c.id and e.model = ${MODEL_KEY}::text) is null
          and not exists (select 1 from embedding_errors x
                          where x.kind = 'comment' and x.item_id = c.id and x.model = ${MODEL_KEY}::text
                            and (x.failures >= 3 or x.failed_at > now() - interval '1 day'))`;
      late("Embeddings", w.since, 24, (a) => `${w.missing} comments with a mention have no vector after up to ${a}, so search by ` +
        `meaning misses them. The poller only goes back three days: older ones need embed.py run by hand.`);
    });

    // Summaries, in two parts. The poller notes when its summary step starts,
    // so a step that no longer runs shows there. A refused key or a reached
    // spend limit does not: the step starts, is turned away and leaves nothing
    // behind. That shows as places which are due and stay so. Due as
    // summarize.py has it, for places that have a summary: enough comments
    // that the summary has not seen, among the mentions of the last week.
    await check("Summaries", async () => {
      const [step] = await sql`select max(last_pass_at) as at,
                                      (select called_at from summary_calls order by id desc limit 1) as called
                               from summary_state`;
      const every = number("SUMMARY_EVERY_HOURS", 6);
      late("Summaries", step.at, Math.ceil(every) + 6, (a) => `the poller has not started its summary step for ${a}.`);
      const fresh = Math.max(1, number("SUMMARY_NEW_MENTIONS", 5));
      const [w] = await sql`
        with recent as materialized (
          select m.comment_id, m.entity_key, m.created_at
          from comments c join live_mentions m on m.comment_id = c.id
          where c.created_utc > now() - make_interval(days => ${POSTED_DAYS}::int)
            and m.created_at > now() - interval '7 days' and m.created_at < now() - interval '24 hours'
            and c.subreddit = any(string_to_array(${cities("SUMMARY_SUBREDDITS", known, [HOME])}::text, ','))
          order by m.created_at desc limit ${SAMPLE}::int),
        said as (
          select c.subreddit, coalesce(a.resolved_key, r.entity_key) as place, c.id, min(r.created_at) as at
          from recent r
          join comments c on c.id = r.comment_id
          left join entity_alias a on a.subreddit = c.subreddit and a.entity_key = r.entity_key
          where c.created_utc > now() - interval '365 days'
            and not coalesce(c.was_deleted_later, false) and c.author is distinct from 'AutoModerator'
          group by 1, 2, 3),
        due as (
          select n.subreddit, n.place, count(*) as unseen, (array_agg(n.at order by n.at))[${fresh}::int] as since
          from said n
          join place_summaries s on s.subreddit = n.subreddit and s.resolved_key = n.place
          where s.written_at is not null and coalesce(s.attempts, 0) < 3
            and not (n.id = any(coalesce(s.seen_comment_ids, '{}')))
            and not exists (select 1 from excluded_entities x where x.subreddit = n.subreddit and x.entity_key = n.place)
          group by 1, 2 having count(*) >= ${fresh}::int)
        select count(*)::int as places, min(d.since) as since
        from due d
        cross join lateral (select count(distinct m.comment_id) as n from mention_weights m
                            where m.subreddit = d.subreddit and m.entity_key = d.place
                              and m.created_utc > now() - interval '365 days') q
        where q.n >= ${number("SUMMARY_MIN_MENTIONS", 10)}::int
          and d.unseen >= ceil(${number("SUMMARY_NEW_SHARE", 0)}::float8 * q.n)`;
      const called = step.called ? `The last answer from the model was ${span((Date.now() - step.called.getTime()) / HOUR)} ago.` : "The model has never answered.";
      late("Summaries", w.since, 24, (a) => `${w.places} places have been due a new summary for up to ${a}. ${called} ` +
        `Look for a refused key or a reached spend limit in the poller's log.`);
    });

    // Scores: a mention the board should count and does not, hours after it
    // was stored. After a refresh every live mention is in mention_weights,
    // which every score is made of. The few that are not there are then asked
    // of live_mentions, in that order, because most of the sample is and an
    // id is looked up in the index alone. Not asked of score_changes, the
    // refresh's own list of what waits: a fault there would go unnoticed.
    // And every city is scored at least once a day, whatever is new.
    await check("Scores", async () => {
      const [w] = await sql`
        with recent as materialized (
          select id, created_at from mentions
          where created_at > now() - interval '7 days' and created_at < now() - interval '12 hours'
          order by created_at desc limit ${SAMPLE}::int),
        absent as materialized (
          select r.id, r.created_at from recent r
          where (select w.mention_id from mention_weights w where w.mention_id = r.id) is null)
        select count(*)::int as missing, min(a.created_at) as since,
               (select min(as_of) from scoring_clock) as scored
        from absent a
        where (select l.id from live_mentions l where l.id = a.id) is not null`;
      late("Scores", w.since, 12, (a) => `the rankings leave out ${w.missing} mentions, stored up to ${a} ago. The refresh has stopped or fails.`);
      late("Scores", w.scored, 36, (a) => `a city was last scored ${a} ago, and each should be once a day. The refresh has stopped or fails.`);
    });

    // The tables the site reads are built after the scores, a city at a time
    // (serving.py). One that fails is tried again every half hour, and until it
    // works the site answers from slower queries.
    await check("Site tables", async () => {
      const [w] = await sql`
        select count(*)::int as failing, min(failed_since) as since,
               (array_agg(area || ' for r/' || subreddit order by failed_since))[1] as first
        from serving_cities where failures > 0`;
      late("Site tables", w.since, 3, (a) => `${w.failing} cannot be built, the first (${w.first}) for ${a}. ` +
        `Pages are slow meanwhile. The poller's log has the error.`);
    });

    await check("Database", async () => {
      const [size] = await sql`select pg_database_size(current_database())::float8 / 1e9 as gb`;
      if (size.gb > 80) wrong("Database", `${size.gb.toFixed(0)} GB used of a 100 GB disk.`, "day");
      else say(`ok    Database: ${size.gb.toFixed(1)} GB (limit 80)`);
    });
    sql.release();
  } finally {
    await db.close({ timeout: 2 });
  }
}

/** The front page the way a browser reaches it. A closed site redirects a
 *  visitor to its password page, and that page answering is working. /healthz
 *  is not enough: it answered 200 while every page redirected to an address
 *  that was gone. */
async function site(origin: string): Promise<string | null> {
  let url = new URL("/", origin);
  for (let hop = 0; hop < 6; hop++) {
    const r = await fetch(url, { redirect: "manual", signal: AbortSignal.timeout(20_000) });
    const to = r.headers.get("location");
    if (r.status >= 300 && r.status < 400 && to) {
      url = new URL(to, url);
      continue;
    }
    return r.ok ? null : `${url.origin} answered ${r.status}.`;
  }
  return `${origin} redirects in a circle.`;
}

async function tried(origin: string) {
  try { return await site(origin); } catch (e) { return `${origin} did not answer (${(e as Error).name}).`; }
}

if (!Bun.env.DATABASE_URL) {
  say("not set up: DATABASE_URL is missing");
  process.exit(0);
}
try {
  await pipeline(Bun.env.DATABASE_URL);
} catch (e) {
  wrong("Database", `could not be read (${kind(e)}).`, "3 hours");
}
if (Bun.env.SITE_URL) {
  let bad = await tried(Bun.env.SITE_URL);
  // Once more after a pause: a deploy swaps the site out for a few seconds.
  if (bad) { await Bun.sleep(20_000); bad = await tried(Bun.env.SITE_URL); }
  if (bad) wrong("Site", bad, "3 hours");
  else say("ok    Site: the front page opens");
}

for (const p of problems) say(`${p.tell || EVERY_RUN ? "ALERT" : "still"} ${p.stage}: ${p.what}`);
const tell = problems.filter((p) => p.tell || EVERY_RUN);
if (tell.length && Bun.env.ALERT_WEBHOOK_URL) {
  const text = ["forktheory needs a look", ...tell.map((p) => `${p.stage}: ${p.what}`)].join("\n");
  try {
    const slack = new URL(Bun.env.ALERT_WEBHOOK_URL).hostname.endsWith("slack.com");
    const r = await fetch(Bun.env.ALERT_WEBHOOK_URL, {
      method: "POST", headers: { "content-type": "application/json" }, signal: AbortSignal.timeout(15_000),
      body: JSON.stringify(slack ? { text } : { content: text.slice(0, 1900) }),
    });
    say(r.ok ? "sent to the webhook" : `the webhook refused it (${r.status})`);
  } catch (e) { say(`the webhook did not answer (${(e as Error).name})`); }
}
process.exit(tell.length ? 1 : 0);
