// A stand-in for POST /api/ask, for building the page before the server's
// loop exists. Development only: api/client.ts imports it behind
// import.meta.env.DEV and VITE_ASK_FIXTURE=1, so a production build never
// contains it. Turn it on with
//
//   VITE_ASK_FIXTURE=1 npm run dev -- --port 5180
//
// or VITE_ASK_FIXTURE=off to have /api/ask/status say Ask is switched off.
// It answers after a few seconds with a reply in the contract's shape that
// uses every part of the markup. A tag in the question picks another case:
//
//   #bad      a 200 whose body cannot be read, on the first try only
//   #429      the spend limit, with the server's sentence
//   #503      Ask not switched on (no key)
//   #502      the model call failing, on the first try only
//   #network  no answer at all, on the first try only
//   #422      a body the server refuses
//   #slow     a twenty-second wait, for trying the waiting state and Stop
//   #thin     an answer with little behind it and a dropped citation
import { ApiError, UNREADABLE } from "../api/client";
import type { AskCitation, AskPlace, AskRequest, AskResponse, AskStatus } from "../api/types";

const tried = new Set<string>();

function wait(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) return reject(new DOMException("Aborted", "AbortError"));
    const t = setTimeout(resolve, ms);
    signal?.addEventListener("abort", () => {
      clearTimeout(t);
      reject(new DOMException("Aborted", "AbortError"));
    }, { once: true });
  });
}

const cite = (c: Partial<AskCitation> & Pick<AskCitation, "id" | "author" | "body">): AskCitation => ({
  score: 12, created_utc: "2026-09-14T19:22:05Z", permalink: `/r/FoodNYC/comments/1abcde/x/${c.id.slice(3)}/`,
  thread_id: "t3_1abcde", thread_title: "Where to take my parents for their 40th anniversary?", entity_key: null, name: null,
  ...c,
});

const PLACES: Record<string, AskPlace> = {
  "4 charles prime rib": { entity_key: "4 charles prime rib", name: "4 Charles Prime Rib", cuisine: "Steakhouse", borough: "Manhattan", location: [40.7356, -74.0007] },
  "le bernardin": { entity_key: "le bernardin", name: "Le Bernardin", cuisine: "Seafood", borough: "Manhattan", location: [40.7615, -73.9818] },
  "peter luger steak house": { entity_key: "peter luger steak house", name: "Peter Luger Steak House", cuisine: "Steakhouse", borough: "Brooklyn", location: [40.7099, -73.9623] },
  "dhamaka": { entity_key: "dhamaka", name: "Dhamaka", cuisine: "Indian", borough: "Manhattan", location: [40.7187, -73.9878] },
};

const CITATIONS: Record<string, AskCitation> = {
  t1_pa811pu: cite({
    id: "t1_pa811pu", author: "brisket_and_rye", score: 148, entity_key: "4 charles prime rib", name: "4 Charles Prime Rib",
    body: "Took my wife for our 10th at 4 Charles. Dark, tiny, everyone in the room was celebrating something. The prime rib is the reason to go but honestly the room is half of it. Getting the reservation is the hard part.",
  }),
  t1_pb22q9x: cite({
    id: "t1_pb22q9x", author: "upper_west_eats", score: 61, created_utc: "2026-06-02T12:04:51Z", entity_key: "le bernardin", name: "Le Bernardin",
    body: "Le Bernardin for my mom's 70th. They noticed the card we'd mentioned on the booking and brought a little candle with dessert, no singing, which was exactly right for her.",
  }),
  t1_pc7m3ka: cite({
    id: "t1_pc7m3ka", author: "[deleted]", score: 9, permalink: null, entity_key: "peter luger steak house", name: "Peter Luger Steak House",
    body: "Luger is coasting. Fine steak, rude service, cash-only nonsense. I would not spend a birthday there anymore.",
  }),
  t1_pd0r5nn: cite({
    id: "t1_pd0r5nn", author: "dosa_hunter", score: 33, created_utc: "2026-10-28T23:41:10Z", thread_id: "t3_1fghij",
    thread_title: "Birthday dinner for a group of 8, loud is fine", entity_key: "dhamaka", name: "Dhamaka",
    body: "Dhamaka for a group birthday was great. Loud, fun, order the goat and too many breads. They will do a cake if you bring one, small fee.",
  }),
  t1_pe4k8zz: cite({
    id: "t1_pe4k8zz", author: "nycfoodie2011", score: 4, created_utc: "2025-12-19T15:00:00Z",
    body: "Agree on Charles but you need to be online at 9am exactly 3 weeks out or forget it.",
  }),
};

const FIRST = `For a celebration, people here mostly talk about **rooms that feel like an occasion** rather than the food alone.

- [p:4 charles prime rib] comes up most for anniversaries: a small, dark room where "everyone in the room was celebrating something" [c:t1_pa811pu]. The catch is the booking, which people say opens three weeks out and goes in minutes [c:t1_pe4k8zz].
- [p:le bernardin] is named for milestone birthdays with older family, and one person describes the staff quietly bringing a candle with dessert [c:t1_pb22q9x].
- For a **loud group birthday**, [p:dhamaka] gets the warmest words, and they will plate a cake you bring for a small fee [c:t1_pd0r5nn].

Not everyone is sold on the old standbys: one commenter would no longer spend a birthday at [p:peter luger steak house] [c:t1_pc7m3ka].
Older parents come up twice [c:t1_pb22q9x, t1_pd0r5nn], and [p:katzs delicatessen] is named for a casual one [c:t1_unknown], though the reply has no place for it [x:nothing].`;

const FOLLOW = `Of those, **[p:dhamaka]** is the one people call good for a group: "Loud, fun, order the goat and too many breads" [c:t1_pd0r5nn].

The other two are described as rooms for two to four people [c:t1_pa811pu][c:t1_pb22q9x].`;

const THIN = `Very little here answers that. One person mentions it in passing [c:t1_pe4k8zz], which is not enough to say what people think.`;

function reply(req: AskRequest, thin: boolean): AskResponse {
  const asked = req.messages.filter((m) => m.role === "user").length;
  const answer = thin ? THIN : asked > 1 ? FOLLOW : FIRST;
  return {
    answer,
    citations: CITATIONS,
    places: PLACES,
    steps: [
      {
        tool: "search", ms: 412, error: false,
        args: { meaning: ["celebration dinner", "anniversary restaurant", "birthday dinner"], keywords: ["anniversary", "birthday"], group_by: "place" },
        summary: "Found 214 comments about 61 places, saved as s1.",
      },
      {
        tool: "sql", ms: 96, error: true,
        args: { query: "select entity_key, count(distinct author) from s1 join comments using (comment_id) group by 1" },
        summary: "Column \"author\" is ambiguous.",
      },
      {
        tool: "sql", ms: 88, error: false,
        args: { query: "select s1.entity_key, count(distinct c.author) as people from s1 join comments c on c.id = s1.comment_id group by 1 order by 2 desc limit 10" },
        summary: "10 rows: 4 Charles Prime Rib leads with 23 people.",
      },
      { tool: "read", ms: 140, error: false, args: { ids: Object.keys(CITATIONS) }, summary: "Read 5 comments in full." },
    ],
    usage: { rounds: 4, input_tokens: 18342, output_tokens: 911, usd: 0.0687 },
    notes: [
      "Search by meaning covers New York only; other cities are matched by the words used.",
      ...(thin ? ["A citation the answer gave could not be found and was removed."] : []),
    ],
  };
}

/** GET /api/ask/status: on with VITE_ASK_FIXTURE=1, off with =off, after a
 *  short wait so the page is seen before it knows. */
export async function fakeStatus(mode: string): Promise<AskStatus> {
  await wait(300);
  return { enabled: mode === "1" };
}

export async function fakeAsk(req: AskRequest, signal?: AbortSignal): Promise<AskResponse> {
  // Counted, so a check in the browser can see how many requests were made
  // (window.__askCalls): arriving at a question must make none.
  const w = window as unknown as { __askCalls?: number };
  w.__askCalls = (w.__askCalls ?? 0) + 1;
  const q = req.messages[req.messages.length - 1]?.content ?? "";
  const has = (tag: string) => q.includes(tag);
  await wait(has("#slow") ? 20_000 : has("#4") || has("#5") ? 1200 : 4500, signal);
  if (has("#429")) throw new ApiError("Ask has used today's budget. It will answer again after midnight Eastern.", 429);
  if (has("#503")) throw new ApiError("Ask is not configured.", 503);
  if (has("#422")) throw new ApiError("messages: the last message must be the user's", 422);
  const once = (tag: string) => has(tag) && !tried.has(`${tag}|${q}`) && (tried.add(`${tag}|${q}`), true);
  if (once("#502")) throw new ApiError("The model call failed.", 502);
  if (once("#network")) throw new TypeError("Failed to fetch");
  if (once("#bad")) throw new ApiError(UNREADABLE, 200, true);
  return reply(req, has("#thin"));
}
