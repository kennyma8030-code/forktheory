// A stand-in for POST /api/ask, for building the page before the server's
// loop exists. Development only: api/client.ts imports it behind
// import.meta.env.DEV and VITE_ASK_FIXTURE=1, so a production build never
// contains it. Turn it on with
//
//   VITE_ASK_FIXTURE=1 npm run dev -- --port 5180
//
// or VITE_ASK_FIXTURE=off to have /api/ask/status say Ask is switched off.
// It answers after a few seconds with a reply in the contract's shape that
// uses every part of the markup, saying on the way what is being looked up.
// Its restaurants, comments and people are all invented. A tag in the question picks another case:
//
//   #bad      a 200 whose body cannot be read, on the first try only
//   #429      the spend limit, with the server's sentence
//   #503      Ask not switched on (no key)
//   #502      the model call failing, on the first try only
//   #network  no answer at all, on the first try only
//   #422      a body the server refuses
//   #slow     a twenty-second wait, for trying the waiting state and Stop
//   #thin     an answer with little behind it and a dropped citation
//   #searchdown  search could not run (the embedding provider failed): a 200
//                the page shows as a failure to retry, with its flow on ?dev=1
//
// With ?dev=1 every reply carries a trace (fakeTrace) for the flow
// view, and three more tags try its edges:
//
//   #odd        a call whose arguments are null, not an object
//   #flowcrash  a trace that throws while the view draws it (the error boundary)
//   #notrace    the server's note that the trace could not be built
import { ApiError, UNREADABLE } from "../api/client";
import type {
  AskCitation, AskEvent, AskPlace, AskRequest, AskResponse, AskStatus, AskStep, AskTrace, AskTraceCall, AskTraceTurn, AskTraceWave,
} from "../api/types";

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
  "example chophouse": { entity_key: "example chophouse", name: "Example Chophouse", cuisine: "Steakhouse", borough: "Manhattan", location: [40.7356, -74.0007] },
  "saltmarsh sample": { entity_key: "saltmarsh sample", name: "Saltmarsh Sample", cuisine: "Seafood", borough: "Manhattan", location: [40.7615, -73.9818] },
  "old placeholder grill": { entity_key: "old placeholder grill", name: "Old Placeholder Grill", cuisine: "Steakhouse", borough: "Brooklyn", location: [40.7099, -73.9623] },
  "tamarind fixture": { entity_key: "tamarind fixture", name: "Tamarind Fixture", cuisine: "Indian", borough: "Manhattan", location: [40.7187, -73.9878] },
};

const CITATIONS: Record<string, AskCitation> = {
  t1_pa811pu: cite({
    id: "t1_pa811pu", author: "made_up_reader_1", score: 148, entity_key: "example chophouse", name: "Example Chophouse",
    body: "Took my wife for our 10th at Example Chophouse. Dark, tiny, everyone in the room was celebrating something. The prime rib is the reason to go but honestly the room is half of it. Getting the reservation is the hard part.",
  }),
  t1_pb22q9x: cite({
    id: "t1_pb22q9x", author: "made_up_reader_2", score: 61, created_utc: "2026-06-02T12:04:51Z", entity_key: "saltmarsh sample", name: "Saltmarsh Sample",
    body: "Saltmarsh Sample for my mom's 70th. They noticed the card we'd mentioned on the booking and brought a little candle with dessert, no singing, which was exactly right for her.",
  }),
  t1_pc7m3ka: cite({
    id: "t1_pc7m3ka", author: "[deleted]", score: 9, permalink: null, entity_key: "old placeholder grill", name: "Old Placeholder Grill",
    body: "Placeholder is coasting. Fine steak, rude service, cash-only nonsense. I would not spend a birthday there anymore.",
  }),
  t1_pd0r5nn: cite({
    id: "t1_pd0r5nn", author: "made_up_reader_3", score: 33, created_utc: "2026-10-28T23:41:10Z", thread_id: "t3_1fghij",
    thread_title: "Birthday dinner for a group of 8, loud is fine", entity_key: "tamarind fixture", name: "Tamarind Fixture",
    body: "Tamarind Fixture for a group birthday was great. Loud, fun, order the goat and too many breads. They will do a cake if you bring one, small fee.",
  }),
  t1_pe4k8zz: cite({
    id: "t1_pe4k8zz", author: "made_up_reader_4", score: 4, created_utc: "2025-12-19T15:00:00Z",
    body: "Agree on the chophouse but you need to be online at 9am exactly 3 weeks out or forget it.",
  }),
};

const FIRST = `For a celebration, people here mostly talk about **rooms that feel like an occasion** rather than the food alone.

- [p:example chophouse] comes up most for anniversaries: a small, dark room where "everyone in the room was celebrating something" [c:t1_pa811pu]. The catch is the booking, which people say opens three weeks out and goes in minutes [c:t1_pe4k8zz].
- [p:saltmarsh sample] is named for milestone birthdays with older family, and one person describes the staff quietly bringing a candle with dessert [c:t1_pb22q9x].
- For a **loud group birthday**, [p:tamarind fixture] gets the warmest words, and they will plate a cake you bring for a small fee [c:t1_pd0r5nn].

Not everyone is sold on the old standbys: one commenter would no longer spend a birthday at [p:old placeholder grill] [c:t1_pc7m3ka].
Older parents come up twice [c:t1_pb22q9x, t1_pd0r5nn], and [p:unlisted sample deli] is named for a casual one [c:t1_unknown], though the reply has no place for it [x:nothing].`;

const FOLLOW = `Of those, **[p:tamarind fixture]** is the one people call good for a group: "Loud, fun, order the goat and too many breads" [c:t1_pd0r5nn].

The other two are described as rooms for two to four people [c:t1_pa811pu][c:t1_pb22q9x].`;

const THIN = `Very little here answers that. One person mentions it in passing [c:t1_pe4k8zz], which is not enough to say what people think.`;

function reply(req: AskRequest, thin: boolean): AskResponse {
  const asked = req.messages.filter((m) => m.role === "user").length;
  const answer = thin ? THIN : asked > 1 ? FOLLOW : FIRST;
  return {
    answer,
    outcome: "answered",
    citations: CITATIONS,
    places: PLACES,
    steps: ROUNDS.flat().map(stepOf),
    usage: { rounds: 3, input_tokens: 18342, output_tokens: 911, usd: 0.0687 },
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

// ---- The lookups ----
// As the server would make them (app/ask/loop.py): the first look, before the
// model is asked anything; a round that looks further and counts, one count
// failing; and a round that opens what it means to cite. Every tool but sql
// answers in plain lines.

type Made = Partial<AskTraceCall> & Pick<AskTraceCall, "id" | "tool" | "at" | "ms"> & { args: Record<string, unknown>; summary: string };

const FIND_REPLY = `Read as: matching 'celebration dinner parents'
61 places pass; the first 4:

1. [p:example chophouse] Example Chophouse: Steakhouse, West Village, over $60, 12 Sample St
171 people ever, 64 in the past year, 58 the year before. Rating: 86% positive (43 for, 7 against, past year)
On "celebration dinner", noted by 23:
  [t1_pa811pu] Sep 2026, 148 up praise: Took my wife for our 10th at Example Chophouse. Dark, tiny, everyone in the room was celebrating something.
  [t1_pe4k8zz] Dec 2025, 4 up: Agree on the chophouse but you need to be online at 9am exactly 3 weeks out or forget it.

2. [p:saltmarsh sample] Saltmarsh Sample: Seafood, Midtown, over $60, 34 Example Ave
301 people ever, 88 in the past year, 91 the year before. Rating: 91% positive (62 for, 6 against, past year)
On "celebration dinner", noted by 17:
  [t1_pb22q9x] Jun 2026, 61 up praise: Saltmarsh Sample for my mom's 70th. They noticed the card we'd mentioned on the booking and brought a little candle with dessert

3. [p:tamarind fixture] Tamarind Fixture: Indian, Lower East Side, under $60, 56 Fixture St
140 people ever, 52 in the past year, 31 the year before. Rating: 88% positive (38 for, 5 against, past year)
On "celebration dinner", noted by 12:
  [t1_pd0r5nn] Oct 2026, 33 up praise: Tamarind Fixture for a group birthday was great. Loud, fun, order the goat and too many breads.

4. [p:old placeholder grill] Old Placeholder Grill: Steakhouse, Williamsburg, over $60, 78 Placeholder Rd
244 people ever, 49 in the past year, 70 the year before. Rating: 55% positive (24 for, 20 against, past year)
On "celebration dinner", noted by 9:
  [t1_pc7m3ka] Sep 2026, 9 up knock: Placeholder is coasting. Fine steak, rude service, cash-only nonsense.`;

const THREADS_REPLY = `Threads near 'where should I take my parents for a celebration':
Thread [t3_1abcde] "Where to take my parents for their 40th anniversary?" Sep 2026, 84 comments. Post: They like quiet rooms and nothing too modern.
  [t1_pa811pu] Sep 2026, 148 up: Took my wife for our 10th at Example Chophouse. Dark, tiny, everyone in the room was celebrating something.
Thread [t3_1fghij] "Birthday dinner for a group of 8, loud is fine" Oct 2026, 41 comments
  [t1_pd0r5nn] Oct 2026, 33 up: Tamarind Fixture for a group birthday was great.
People in these threads recommend: [p:example chophouse] (9), [p:tamarind fixture] (6)`;

const PLACE_REPLY = `[p:example chophouse] Example Chophouse: Steakhouse, West Village, over $60, 12 Sample St
Talked about by 171 people ever, 64 in the past year, 58 the year before; last on 2026-11-02.
Rating: 86% positive (43 for, 7 against, past year). 50 people recommend it. By category: taste 94% of 32, atmosphere 95% of 22. The site calls it a consensus pick.
Hours, phone and menu were not looked up for this place.
On "reservations", noted by 14:
  [t1_pe4k8zz] Dec 2025, 4 up: Agree on the chophouse but you need to be online at 9am exactly 3 weeks out or forget it.

[p:saltmarsh sample] Saltmarsh Sample: Seafood, Midtown, over $60, 34 Example Ave
Talked about by 301 people ever, 88 in the past year, 91 the year before; last on 2026-10-14.
Rating: 91% positive (62 for, 6 against, past year). 74 people recommend it.
Hours, phone and menu were not looked up for this place.
On "reservations":
  nobody found speaking to it`;

const READ_REPLY = `[t1_pc7m3ka] 2026-09-14, 9 up, in [t3_1abcde] "Where to take my parents for their 40th anniversary?"
  Placeholder is coasting. Fine steak, rude service, cash-only nonsense. I would not spend a birthday there anymore.
[t1_pd0r5nn] 2026-10-28, 33 up, in [t3_1fghij] "Birthday dinner for a group of 8, loud is fine"
  Tamarind Fixture for a group birthday was great. Loud, fun, order the goat and too many breads. They will do a cake if you bring one, small fee.`;

const SQL_OK = "select entity_key, count(distinct person) as people, count(*) as comments from mentions where entity_key in ('example chophouse', 'saltmarsh sample', 'tamarind fixture') and posted_at >= '2026-01-01' group by entity_key order by people desc";

const SQL_REPLY = {
  columns: [["entity_key", "text"], ["people", "int8"], ["comments", "int8"]],
  rows: [["saltmarsh sample", 88, 104], ["example chophouse", 64, 79], ["tamarind fixture", 52, 60]],
  row_count: 3, more_rows: false, cells_trimmed: 0, notes: [], ms: 61,
};

/** By round, from 0, the first look. */
const ROUNDS: Made[][] = [
  [
    {
      id: "first_0", tool: "find", at: 6, ms: 118, usd: 0.00002, summary: "4 places and 5 comments",
      args: { query: "where should I take my parents for a celebration", limit: 8 }, reply: FIND_REPLY,
    },
    {
      id: "first_1", tool: "comments", at: 6, ms: 94, usd: 0.00002, summary: "2 places and 2 comments",
      args: { about: ["where should I take my parents for a celebration"], threads_only: true }, reply: THREADS_REPLY,
    },
  ],
  [
    {
      id: "toolu_01", tool: "place", at: 3190, ms: 140, summary: "2 places and 1 comment",
      args: { places: ["example chophouse", "saltmarsh sample"], about: ["reservations"], quotes: 3 }, reply: PLACE_REPLY,
    },
    { id: "toolu_02", tool: "sql", at: 3191, ms: 88, summary: "3 rows", args: { sql: SQL_OK, max_rows: 10 }, reply: SQL_REPLY },
    {
      id: "toolu_03", tool: "sql", at: 3191, ms: 31, status: "error",
      args: { sql: "select entity_key, count(distinct author) from mentions join comments using (comment_id) group by 1" },
      message: 'column "author" does not exist (line 1). The person who wrote a comment is comments.person.',
      summary: 'column "author" does not exist (line 1).',
    },
  ],
  [{
    id: "toolu_04", tool: "comments", at: 5630, ms: 72, summary: "2 comments", args: { ids: ["t1_pc7m3ka", "t1_pd0r5nn"] }, reply: READ_REPLY,
  }],
];

const stepOf = ({ tool, args, ms, summary, status }: Made): AskStep => ({ tool, args, ms, summary, error: (status ?? "ok") !== "ok" });

/** Says what is being looked up as the server's stream does, over about `ms`. */
async function lookUp(ms: number, onEvent: (e: AskEvent) => void, signal?: AbortSignal): Promise<void> {
  const each = ms / (2 * ROUNDS.length + 1);
  for (const [n, calls] of ROUNDS.entries()) {
    if (n > 0) onEvent({ type: "round", n });
    if (n > 0) await wait(each, signal);
    onEvent({ type: "tools", calls: calls.map(({ tool, args }) => ({ tool, args })) });
    await wait(each, signal);
    onEvent({ type: "steps", steps: calls.map(stepOf) });
  }
  onEvent({ type: "round", n: ROUNDS.length });
  await wait(2 * each, signal);
}

// ---- The flow, for ?dev=1 (api.ask's trace flag) ----
// The same lookups as the server would record them (app/ask/flow.py), then the
// answer, with one citation the check removes and one place it could not find.

const PRICE = { in: 2e-6, out: 10e-6, cache_write: 2.5e-6, cache_read: 0.1e-6 };

function turn(at: number, ms: number, stop: string, k: [number, number, number, number], text = "", calls = 0): AskTraceTurn {
  const [input, cache_read, cache_write, output] = k;
  return {
    at, ms, stop, text, text_chars: text.length, tool_calls: calls, thinking_blocks: 1, final: false, final_reason: null,
    effort: "medium", tokens: { input, cache_read, cache_write, output, thinking: null },
    usd: input * PRICE.in + cache_read * PRICE.cache_read + cache_write * PRICE.cache_write + output * PRICE.out,
  };
}

function call(c: Partial<AskTraceCall> & Pick<AskTraceCall, "id" | "tool" | "args" | "at" | "ms">): AskTraceCall {
  const reply = c.reply;
  return {
    status: "ok", summary: null,
    chars: reply === undefined ? (c.message ?? "").length : typeof reply === "string" ? reply.length : JSON.stringify(reply).length,
    reply_size: reply === undefined ? undefined : JSON.stringify(reply).length,
    ...c,
  };
}

function fakeTrace(answer: string, odd = false, crash = false): AskTrace {
  const turns = [
    turn(130, 3050, "tool_use", [2120, 9800, 0, 310], "I'll check how hard the two leading rooms are to book, and count who talks about each this year.", 3),
    turn(3340, 2280, "tool_use", [1380, 11920, 0, 140], "Reading the comments I mean to cite.", 1),
    turn(5710, 6200, "end_turn", [490, 13300, 0, 610], answer, 0),
  ];
  const waves: AskTraceWave[] = [null, ...turns].map((model, n) => ({ n, model, calls: (ROUNDS[n] ?? []).map(call) }));
  const sum = (f: (t: AskTraceTurn) => number) => turns.reduce((n, t) => n + f(t), 0);
  const model_usd = sum((t) => t.usd);
  const trace: AskTrace = {
    version: 1,
    totals: {
      ms: 11930, model_ms: sum((t) => t.ms), tool_ms: 118 + 141 + 72, rounds: 3, tool_calls: 6, failed_calls: 1,
      usd: model_usd + 0.00004, model_usd, embedding_usd: 0.00004,
      tokens: {
        input: sum((t) => t.tokens.input), cache_read: sum((t) => t.tokens.cache_read), cache_write: sum((t) => t.tokens.cache_write),
        output: sum((t) => t.tokens.output), thinking: null,
      },
      model: "claude-sonnet-5-5", answered_by: [], effort: "medium", thinking: "adaptive", outcome: "answered", stopped: "finished",
      daily_cap: "per_process",
    },
    waves,
    citations: {
      kept: [
        ...Object.keys(PLACES).map((id) => ({ kind: "place" as const, id })),
        ...Object.keys(CITATIONS).map((id) => ({ kind: "comment" as const, id })),
      ],
      removed: [
        { kind: "place", id: "unlisted sample deli", why: "not_shown" },
        { kind: "comment", id: "t1_unknown", why: "not_shown" },
      ],
      lookup_failed: false,
    },
    notes: ["Search by meaning covers New York only; other cities are matched by the words used.", "Removed 1 citation that did not match a comment read while answering."],
    left_out: [],
    limits: { result_ceiling: 32_000, reply_cap: 12_000, total_cap: 300_000 },
    size: 0,
  };
  if (odd) {
    // The model sent input that is not an object; the loop answered with an error.
    waves[2].calls.push(call({
      id: "toolu_05", tool: "comments", at: 5631, ms: 0, status: "error", args: null,
      message: "Tool input must be a JSON object.", summary: "Tool input must be a JSON object.",
    }));
    trace.totals.tool_calls += 1;
    trace.totals.failed_calls += 1;
  }
  trace.size = JSON.stringify(trace).length;
  if (crash) {
    // A trace the view throws on while drawing, for its error boundary.
    Object.defineProperty(trace, "waves", { get() { throw new Error("an injected failure in the flow view"); } });
  }
  return trace;
}

/** A question that ended because search could not embed its queries: the
 *  server's generic sentence, the one round it paid for, and on ?dev=1 the
 *  flow up to the search that failed. */
function searchDown(trace: boolean): AskResponse {
  const why = "the embedding provider did not answer within 10.0 s";
  const r: AskResponse = {
    answer: "Search is having trouble right now. Please try again in a minute.", outcome: "search_unavailable",
    citations: {}, places: {}, notes: [],
    steps: [{ tool: "find", ms: 10012, error: true, args: { query: "celebration dinner" }, summary: "Search could not run." }],
    usage: { rounds: 1, input_tokens: 10330, output_tokens: 410, usd: 0.0055 },
  };
  if (!trace) return r;
  const w1 = turn(0, 3850, "tool_use", [120, 0, 9800, 410], "I'll search for celebration dinners.", 1);
  const t: AskTrace = {
    version: 1,
    totals: {
      ms: 13880, model_ms: w1.ms, tool_ms: 10012, rounds: 1, tool_calls: 1, failed_calls: 1, usd: w1.usd, model_usd: w1.usd,
      embedding_usd: 0, tokens: w1.tokens, model: "claude-sonnet-5-5", answered_by: [], effort: "medium", thinking: "adaptive",
      outcome: "search_unavailable", stopped: "search_unavailable", daily_cap: "per_process",
    },
    waves: [{
      n: 1, model: w1, calls: [call({
        id: "toolu_01", tool: "find", at: 3862, ms: 10012, status: "search_unavailable", args: { query: "celebration dinner" },
        message: why, summary: "Search could not run.",
      })],
    }],
    citations: { kept: [], removed: [], lookup_failed: false },
    notes: [], left_out: [], limits: { result_ceiling: 32_000, reply_cap: 12_000, total_cap: 300_000 }, size: 0,
  };
  t.size = JSON.stringify(t).length;
  return { ...r, trace: t };
}

export async function fakeAsk(req: AskRequest, signal?: AbortSignal, trace = false, onEvent: (e: AskEvent) => void = () => {}): Promise<AskResponse> {
  // Counted, so a check in the browser can see how many requests were made
  // (window.__askCalls): arriving at a question must make none.
  const w = window as unknown as { __askCalls?: number };
  w.__askCalls = (w.__askCalls ?? 0) + 1;
  const q = req.messages[req.messages.length - 1]?.content ?? "";
  const has = (tag: string) => q.includes(tag);
  if (has("#4") || has("#5") || has("#searchdown")) await wait(1200, signal);
  else await lookUp(has("#slow") ? 20_000 : 4500, onEvent, signal);
  if (has("#429")) throw new ApiError("Ask has used today's budget. It will answer again after midnight Eastern.", 429);
  if (has("#503")) throw new ApiError("Ask is not configured.", 503);
  if (has("#422")) throw new ApiError("messages: the last message must be the user's", 422);
  const once = (tag: string) => has(tag) && !tried.has(`${tag}|${q}`) && (tried.add(`${tag}|${q}`), true);
  if (once("#502")) throw new ApiError("The model call failed.", 502);
  if (once("#network")) throw new TypeError("Failed to fetch");
  if (once("#bad")) throw new ApiError(UNREADABLE, 200, true);
  if (has("#searchdown")) return searchDown(trace);
  const r = reply(req, has("#thin"));
  if (!trace) return r;
  if (has("#notrace")) return { ...r, trace_error: "The flow of this answer could not be built." };
  return { ...r, trace: fakeTrace(r.answer, has("#odd"), has("#flowcrash")) };
}
