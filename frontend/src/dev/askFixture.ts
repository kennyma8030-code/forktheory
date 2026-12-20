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
//   #searchdown  search could not run (the embedding provider failed): a 200
//                the page shows as a failure to retry, with its flow on ?dev=1
//
// With ?dev=1 every reply carries a four-wave trace (fakeTrace) for the flow
// view, and three more tags try its edges:
//
//   #odd        a call whose arguments are null, not an object
//   #flowcrash  a trace that throws while the view draws it (the error boundary)
//   #notrace    the server's note that the trace could not be built
import { ApiError, UNREADABLE } from "../api/client";
import type {
  AskCitation, AskPlace, AskRequest, AskResponse, AskStatus, AskTrace, AskTraceCall, AskTraceTurn, AskTraceWave,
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
    outcome: "answered",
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

// ---- The flow, for ?dev=1 (api.ask's trace flag) ----
// Four waves as the server would record them (app/ask/flow.py): a search of
// several queries that saves s1; sql over s1 beside a place lookup and a
// second sql that fails; a read of the comments to cite; the answer, with
// one citation the check removes and one place it could not find.

const PRICE = { in: 2e-6, out: 10e-6, cache_write: 2.5e-6, cache_read: 0.1e-6 };

function turn(at: number, ms: number, stop: string, k: [number, number, number, number], text = "", calls = 0): AskTraceTurn {
  const [input, cache_read, cache_write, output] = k;
  return {
    at, ms, stop, text, text_chars: text.length, tool_calls: calls, thinking_blocks: 1, final: false, final_reason: null,
    effort: "medium", tokens: { input, cache_read, cache_write, output, thinking: null },
    usd: input * PRICE.in + cache_read * PRICE.cache_read + cache_write * PRICE.cache_write + output * PRICE.out,
  };
}

const SEARCH_REPLY = {
  set: {
    name: "s1", rows: 412, truncated: false, row_is: "one (comment, place); entity_key null when the comment names no place",
    columns: ["comment_id text", "entity_key text", "person text", "similarity float8", "keyword_rank float8", "upvotes int4", "created_utc timestamptz", "matched text[]"],
  },
  matched: { comments: 214, people: 171, places: 61 },
  queries: [
    { id: "m1", type: "meaning", q: "celebration dinner", status: "ok", comments: 120 },
    { id: "m2", type: "meaning", q: "anniversary restaurant", status: "ok", comments: 96 },
    { id: "m3", type: "meaning", q: "birthday dinner with parents", status: "ok", comments: 88 },
    { id: "k1", type: "keyword", q: "anniversary", status: "capped", comments: 150, capped: true, why: "stopped at per_query=150" },
    { id: "k2", type: "keyword", q: "birthday", status: "ok", comments: 0, why: "no comment in the last 36 months uses this word first-hand" },
  ],
  filters: ["since=2023-12-04", "firsthand"],
  preview: {
    group_by: "restaurant", sort: "people", total: 61, offset: 0,
    columns: ["entity_key", "name", "people", "comments", "knocks", "similarity", "keyword_rank", "upvotes", "latest", "matched", "ids"],
    rows: [
      ["4 charles prime rib", "4 Charles Prime Rib", 23, 31, 1, 0.71, 0.0612, 512, "2026-11-02", ["m1", "m2", "k1"], ["t1_pa811pu", "t1_pe4k8zz"]],
      ["le bernardin", "Le Bernardin", 17, 22, 0, 0.69, 0.0544, 301, "2026-10-14", ["m1", "m3", "k1"], ["t1_pb22q9x"]],
      ["dhamaka", "Dhamaka", 12, 14, 2, 0.66, 0.0401, 187, "2026-10-28", ["m1", "k1"], ["t1_pd0r5nn"]],
      ["peter luger steak house", "Peter Luger Steak House", 9, 19, 6, 0.64, 0.0388, 244, "2026-09-30", ["m2", "k1"], ["t1_pc7m3ka"]],
      ["gramercy tavern", "Gramercy Tavern", 8, 9, 0, 0.63, 0.0352, 120, "2026-08-21", ["m1", "m2"], ["t1_pf1aa2b"]],
    ],
  },
  notes: ["Meaning search covers New York only."],
};

const SQL_OK = "select s1.entity_key, count(distinct s1.person) as people, count(distinct s1.comment_id) as comments from s1 where s1.entity_key is not null and s1.upvotes >= 2 group by s1.entity_key order by people desc limit 6";

const SQL_REPLY = {
  columns: [["entity_key", "text"], ["people", "int8"], ["comments", "int8"]],
  rows: [["4 charles prime rib", 21, 27], ["le bernardin", 16, 20], ["dhamaka", 11, 13], ["peter luger steak house", 8, 15], ["gramercy tavern", 7, 8], ["carbone", 6, 6]],
  row_count: 6, more_rows: false, cells_trimmed: 0, notes: [], ms: 61,
};

const PLACE_REPLY = {
  places: [
    {
      basics: { entity_key: "4 charles prime rib", name: "4 Charles Prime Rib", cuisine: "Steakhouse", boroughs: ["Manhattan"], mentions: 212, people: 171, first_seen: "2019-03-02" },
      rating: {
        pos: 43, neg: 7, neutral: 4, endorse: 9, superlative: 6, recommenders: 50, pct_pos: 0.86, lb: 0.7391, rankable: true, busy: true,
        badge: "Consensus pick", percent_shown: 86,
        categories: { taste: [30, 2, 1, 0.9375, 0.7985, true, 94], atmosphere: [21, 1, 0, 0.9545, 0.7820, true, 95] },
      },
      summary: { text: "People go for the prime rib and the room: small, dark and full of people marking an occasion. The complaint is the booking, which opens three weeks out and goes in minutes.", ai_written_from_comments: 40 },
    },
    {
      basics: { entity_key: "le bernardin", name: "Le Bernardin", cuisine: "Seafood", boroughs: ["Manhattan"], mentions: 388, people: 301, first_seen: "2018-11-20" },
      rating: {
        pos: 62, neg: 6, neutral: 3, endorse: 14, superlative: 11, recommenders: 74, pct_pos: 0.9118, lb: 0.8213, rankable: true, busy: true,
        badge: "Consensus pick", percent_shown: 91, categories: { service: [24, 1, 0, 0.96, 0.8046, true, 96] },
      },
      summary: { text: "Named again and again for a once-in-a-while dinner, with service people describe as warm rather than stiff.", ai_written_from_comments: 40 },
    },
  ],
  legend: { rating_window_days: 365, rating_category_columns: ["pos", "neg", "neutral", "pct_pos", "lb", "rankable", "percent_shown"] },
};

const READ_REPLY = {
  items: Object.values(CITATIONS).map((c) => ({
    id: c.id, type: "comment", author: c.author, upvotes: c.score, created_utc: c.created_utc, text: c.body,
    thread: [c.thread_id, c.thread_title], parent_id: c.thread_id,
  })),
};

function call(c: Partial<AskTraceCall> & Pick<AskTraceCall, "id" | "tool" | "args" | "at" | "ms">): AskTraceCall {
  const reply = c.reply;
  return {
    status: "ok", summary: null, saved: [], uses: [],
    chars: reply === undefined ? (c.message ?? "").length : JSON.stringify(reply).length,
    reply_size: reply === undefined ? undefined : JSON.stringify(reply).length,
    ...c,
  };
}

function fakeTrace(answer: string, odd = false, crash = false): AskTrace {
  const w1 = turn(0, 3850, "tool_use", [120, 0, 9800, 410], "I'll search for celebration, anniversary and birthday dinners a few ways at once, first-hand comments from the last three years.", 1);
  const w2 = turn(5110, 4420, "tool_use", [2380, 9920, 0, 520], "", 3);
  const w3 = turn(10190, 3100, "tool_use", [1810, 12300, 0, 260], "Reading the comments I mean to cite.", 1);
  const w4 = turn(13450, 9800, "end_turn", [1490, 14110, 0, 1150], answer, 0);
  const waves: AskTraceWave[] = [
    {
      n: 1, model: w1, calls: [call({
        id: "toolu_01", tool: "search", at: 3862, ms: 1240, usd: 0.00004, summary: "saved s1, 214 comments, 171 people, 61 places",
        args: {
          queries: ["celebration dinner", "anniversary restaurant", "birthday dinner with parents"], keywords: ["anniversary", "birthday"],
          months: 36, firsthand: true, group_by: "restaurant", sort: "people", limit: 5,
        },
        reply: SEARCH_REPLY, saved: [{ name: "s1", rows: 412 }],
      })],
    },
    {
      n: 2, model: w2, calls: [
        call({ id: "toolu_02", tool: "sql", at: 9541, ms: 88, args: { sql: SQL_OK, max_rows: 10 }, reply: SQL_REPLY, summary: "6 rows", uses: [{ name: "s1", by: "toolu_01" }] }),
        call({
          id: "toolu_03", tool: "place", at: 9540, ms: 640, summary: "2 places",
          args: { places: ["4 charles prime rib", "le bernardin"], include: ["rating", "summary"] }, reply: PLACE_REPLY,
        }),
        call({
          id: "toolu_04", tool: "sql", at: 9542, ms: 31, status: "error", uses: [{ name: "s1", by: "toolu_01" }],
          args: { sql: "select entity_key, count(distinct author) from s1 join comments using (comment_id) group by 1" },
          message: 'column reference "author" is ambiguous (line 1). Qualify it with its relation, as s1.person or comments.author.',
          summary: 'column reference "author" is ambiguous (line 1).',
        }),
      ],
    },
    {
      n: 3, model: w3, calls: [call({
        id: "toolu_05", tool: "read", at: 13301, ms: 140, summary: "5 items", args: { ids: Object.keys(CITATIONS), parents: false }, reply: READ_REPLY,
      })],
    },
    { n: 4, model: w4, calls: [] },
  ];
  const turns = waves.map((w) => w.model);
  const sum = (f: (t: AskTraceTurn) => number) => turns.reduce((n, t) => n + f(t), 0);
  const model_usd = sum((t) => t.usd);
  const trace: AskTrace = {
    version: 1,
    totals: {
      ms: 23310, model_ms: sum((t) => t.ms), tool_ms: 1240 + 641 + 140, rounds: 4, tool_calls: 5, failed_calls: 1,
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
        ...["4 charles prime rib", "le bernardin", "dhamaka", "peter luger steak house"].map((id) => ({ kind: "place" as const, id })),
        ...Object.keys(CITATIONS).map((id) => ({ kind: "comment" as const, id })),
      ],
      removed: [
        { kind: "place", id: "katzs delicatessen", why: "not_shown" },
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
      id: "toolu_06", tool: "read", at: 13302, ms: 0, status: "error", args: null,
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
    steps: [{ tool: "search", ms: 10012, error: true, args: { queries: ["celebration dinner"] }, summary: "Search could not run." }],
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
        id: "toolu_01", tool: "search", at: 3862, ms: 10012, status: "search_unavailable", args: { queries: ["celebration dinner"] },
        message: why, summary: "Search could not run.",
      })],
    }],
    citations: { kept: [], removed: [], lookup_failed: false },
    notes: [], left_out: [], limits: { result_ceiling: 32_000, reply_cap: 12_000, total_cap: 300_000 }, size: 0,
  };
  t.size = JSON.stringify(t).length;
  return { ...r, trace: t };
}

export async function fakeAsk(req: AskRequest, signal?: AbortSignal, trace = false): Promise<AskResponse> {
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
  if (has("#searchdown")) return searchDown(trace);
  const r = reply(req, has("#thin"));
  if (!trace) return r;
  if (has("#notrace")) return { ...r, trace_error: "The flow of this answer could not be built." };
  return { ...r, trace: fakeTrace(r.answer, has("#odd"), has("#flowcrash")) };
}
