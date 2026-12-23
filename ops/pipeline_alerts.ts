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
// It keeps no state. A late stage is told of in the hour it becomes late and
// once a day after that, which the age alone decides. A check without an age
// is told of at fixed hours. Every session is read-only.
//
//   DATABASE_URL       the database; unset, the run says so and ends well
//   SITE_URL           the site's public origin; unset, the site is not checked
//   ALERT_WEBHOOK_URL  optional
//   ALERT_EVERY_RUN    1 tells of every problem on every run, for testing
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

/** `since` is when a stage last did its work, or when work began to wait for
 *  it; null is nothing waiting. Late once that is more than `limit` hours ago. */
function late(stage: string, since: Date | null, limit: number, what: (age: string) => string) {
  if (!since) return say(`ok    ${stage}: nothing waiting`);
  const age = (Date.now() - since.getTime()) / HOUR;
  const over = Math.floor((NOW - since.getTime()) / HOUR) - limit;
  if (over < 0) return say(`ok    ${stage}: ${span(age)} (limit ${span(limit)})`);
  problems.push({ stage, what: what(span(age)), tell: over % 24 === 0 });
}

/** A problem with no age to go by: told of every `every` hours. */
function wrong(stage: string, what: string, every: number) {
  problems.push({ stage, what, tell: (NOW / HOUR) % every === 0 });
}

async function pipeline(url: string) {
  const db = new SQL(url, { max: 1, connectionTimeout: 20 });
  try {
    const sql = await db.reserve();
    await sql`set default_transaction_read_only = on`;
    await sql`set statement_timeout = '60s'`;

    // Polling. Quiet spells are under four hours when all is well (45 days
    // to December 2026), and a whole day in the smallest city.
    const [all] = await sql`select max(first_seen_at) as arrived, max(created_utc) as posted from comments`;
    const archive = "The archive the poller reads (arctic-shift) is the first thing to check.";
    late("Polling", all.arrived, 6, (a) => `no new comment in any city for ${a}. ${archive}`);
    // Comments can arrive and still be old, when the archive itself is behind.
    if (Date.now() - all.arrived.getTime() < 6 * HOUR) {
      late("Polling", all.posted, 24, (a) => `comments arrive, but the newest was posted ${a} ago. The archive is behind.`);
      const cities = await sql`select subreddit, max(first_seen_at) as arrived from comments group by subreddit order by subreddit`;
      for (const c of cities) late(`Polling r/${c.subreddit}`, c.arrived, 36, (a) => `no new comment for ${a}, while other cities still get them.`);
    }

    // Extraction runs once a day at 09:00 UTC. Late is a comment that has
    // waited longer than one missed run, so a day with none to read is fine.
    const [done] = await sql`select max(extracted_at) as at from extraction_state where version = 'v6'`;
    const [waiting] = await sql`select min(first_seen_at) as since from comments where first_seen_at > ${done.at}`;
    late("Extraction", waiting.since, 36, (a) => `comments have waited ${a} to be read. Look at extract-runner's last run.`);

    // Embeddings and summaries follow extraction within an hour or so. Late
    // is something extracted since their last write that is still waiting.
    const [embedded] = await sql`select max(embedded_at) as at from comment_embeddings`;
    const [summarized] = await sql`select max(called_at) as at from summary_calls`;
    const [after] = await sql`
      select min(extracted_at) filter (where extracted_at > ${embedded.at}) as embed,
             min(extracted_at) filter (where extracted_at > ${summarized.at}) as summarize
      from extraction_state where version = 'v6'`;
    late("Embeddings", after.embed, 24, (a) => `nothing embedded since new comments were read ${a} ago, so search by meaning is behind.`);
    late("Summaries", after.summarize, 24, (a) => `no summary written since new comments were read ${a} ago. Look for a refused key in the poller's log.`);

    // Scores: a mention newer than anything the board counts, read hours ago.
    const [board] = await sql`
      select min(e.extracted_at) as since
      from comments c
      join mention_v2 m on m.comment_id = c.id
      join extraction_state e on e.item_id = c.id and e.version = 'v6'
      where c.created_utc > (select max(last_seen) from entity_leaderboard)`;
    late("Scores", board.since, 12, (a) => `the rankings have not been refreshed with mentions read ${a} ago.`);

    const [size] = await sql`select pg_database_size(current_database())::float8 / 1e9 as gb`;
    if (size.gb > 80) wrong("Database", `${size.gb.toFixed(0)} GB used of a 100 GB disk.`, 24);
    else say(`ok    Database: ${size.gb.toFixed(1)} GB (limit 80)`);
    sql.release();
  } finally {
    await db.close({ timeout: 2 });
  }
}

/** The front page the way a browser reaches it. A closed site sends a visitor
 *  to Google, and getting that far is working. /healthz is not enough: it
 *  answered 200 while every page redirected to an address that was gone. */
async function site(origin: string): Promise<string | null> {
  let url = new URL("/", origin);
  for (let hop = 0; hop < 6; hop++) {
    const r = await fetch(url, { redirect: "manual", signal: AbortSignal.timeout(20_000) });
    const to = r.headers.get("location");
    if (r.status >= 300 && r.status < 400 && to) {
      url = new URL(to, url);
      if (url.hostname === "accounts.google.com") return null;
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
  // The message can carry the address, so only the kind of error is told.
  wrong("Database", `could not be read (${(e as any).code ?? (e as Error).name}).`, 3);
}
if (Bun.env.SITE_URL) {
  let bad = await tried(Bun.env.SITE_URL);
  // Once more after a pause: a deploy swaps the site out for a few seconds.
  if (bad) { await Bun.sleep(20_000); bad = await tried(Bun.env.SITE_URL); }
  if (bad) wrong("Site", bad, 3);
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
