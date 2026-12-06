// The flow view's pure parts (src/lib/askFlow.ts): number formats, the
// timeline's maths, SQL broken into lines, sets tied to the calls that made
// them, and each tool's request in words. Run with `npm test`.
import assert from "node:assert/strict";
import { test } from "node:test";
import type { AskTrace, AskTraceCall, AskTraceTurn } from "../src/api/types.ts";
import {
  asTrace, axisOf, barOf, callAnchor, callLabel, callName, cellText, isCount, otherArgs, clip, facts, fmtInt, fmtMs, fmtTick, fmtUsd, formatSql, MIN_BAR, objectsTable, overlap, placeRequest, prettyJson,
  outcomeWords, readRequest, replySet, searchFilters, searchGrouping, searchQueries, setLinks, sqlResult, STATUS_WORDS, stoppedWords, tableOf, ticks, timeline,
  toldModel, toolSpan, usersOf,
} from "../src/lib/askFlow.ts";

const turnAt = (at: number, ms: number, extra: Partial<AskTraceTurn> = {}): AskTraceTurn => ({
  at, ms, stop: "tool_use", tokens: { input: 100, cache_read: 900, cache_write: 0, output: 50, thinking: null }, usd: 0.001,
  final: false, final_reason: null, effort: "medium", thinking_blocks: 1, tool_calls: 1, text: "", text_chars: 0, ...extra,
});

const callOf = (c: Partial<AskTraceCall> & Pick<AskTraceCall, "id" | "tool">): AskTraceCall => ({
  args: {}, at: 0, ms: 0, status: "ok", summary: null, chars: 0, saved: [], uses: [], ...c,
});

function traceOf(waves: AskTrace["waves"], ms = 10_000): AskTrace {
  return {
    version: 1,
    totals: {
      ms, model_ms: 0, tool_ms: 0, rounds: waves.length, tool_calls: 0, failed_calls: 0, usd: 0.0123, model_usd: 0.0123, embedding_usd: 0,
      tokens: { input: 1000, cache_read: 3000, cache_write: 0, output: 400, thinking: null }, model: "claude-sonnet-5-5", answered_by: [],
      effort: "medium", thinking: "adaptive", outcome: "answered", stopped: "finished", daily_cap: "shared",
    },
    waves, citations: { kept: [], removed: [], lookup_failed: false }, notes: [], left_out: [],
    limits: { result_ceiling: 32000, reply_cap: 12000, total_cap: 300000 }, size: 0,
  };
}

// ---- Numbers ----

test("milliseconds under a second, seconds with one decimal above", () => {
  assert.equal(fmtMs(0), "0 ms");
  assert.equal(fmtMs(412.4), "412 ms");
  assert.equal(fmtMs(999.4), "999 ms");
  assert.equal(fmtMs(999.6), "1.0 s");
  assert.equal(fmtMs(1000), "1.0 s");
  assert.equal(fmtMs(23_310), "23.3 s");
  assert.equal(fmtMs(-5), "0 ms");
});

test("dollars to four places and counts with separators", () => {
  assert.equal(fmtUsd(0.06871), "$0.0687");
  assert.equal(fmtUsd(0), "$0.0000");
  assert.equal(fmtUsd(0.00004), "under $0.0001");
  assert.deepEqual([0, 200, 5000, 2500].map(fmtTick), ["0", "200 ms", "5 s", "2.5 s"]);
  assert.equal(fmtInt(18342), "18,342");
  assert.equal(fmtInt(1234567.6), "1,234,568");
});

test("the summary strip says time, cost, rounds, calls, tokens with cache, and the outcome", () => {
  const f = facts(traceOf([]));
  assert.deepEqual(f.map((x) => x.label), ["Time", "Cost", "Rounds", "Tool calls", "Tokens", "Outcome"]);
  assert.equal(f[0].value, "10.0 s");
  assert.equal(f[1].value, "$0.0123");
  assert.equal(f[4].value, "4,000 in, 400 out");
  assert.equal(f[4].sub, "3,000 read from cache (75%)");
  assert.equal(f[5].value, "Answered");
  assert.equal(f[5].sub, "Stopped because the model finished");
});

// ---- The timeline ----

test("a bar sits at its start and is as long as it took, on the shared axis", () => {
  assert.deepEqual(barOf(2000, 1000, 10_000), { left: 20, width: 10 });
  assert.deepEqual(barOf(0, 10_000, 10_000), { left: 0, width: 100 });
});

test("a call that took no time still shows, and never runs past the end", () => {
  assert.deepEqual(barOf(5000, 0, 10_000), { left: 50, width: MIN_BAR });
  const last = barOf(10_000, 0, 10_000);
  assert.equal(last.width, MIN_BAR);
  assert.equal(last.left + last.width, 100);
  const late = barOf(9_900, 500, 10_000);
  assert.ok(late.left + late.width <= 100);
});

test("calls of one wave that ran together overlap; ones that followed do not", () => {
  const axis = 10_000;
  const a = barOf(4000, 1200, axis);
  const b = barOf(4010, 300, axis);
  const c = barOf(5300, 200, axis);
  assert.ok(overlap(a, b));
  assert.ok(!overlap(a, c));
  assert.ok(!overlap(b, c));
});

test("the axis is the request's time, or the last thing to end if later", () => {
  const t = traceOf([{ n: 1, model: turnAt(0, 4000), calls: [callOf({ id: "a", tool: "search", at: 4100, ms: 7000 })] }], 9000);
  assert.equal(axisOf(t), 11_100);
  assert.equal(axisOf(traceOf([], 0)), 1);
});

test("the timeline has a model row then a row per call, in each wave", () => {
  const t = traceOf([
    { n: 1, model: turnAt(0, 3000), calls: [callOf({ id: "a", tool: "search", at: 3000, ms: 1000 }), callOf({ id: "b", tool: "place", at: 3001, ms: 0, status: "error" })] },
    { n: 2, model: turnAt(4100, 5900, { final: true, final_reason: "rounds", stop: "end_turn" }), calls: [] },
  ]);
  const tl = timeline(t);
  assert.equal(tl.axis, 10_000);
  assert.deepEqual(tl.waves.map((w) => w.rows.map((r) => r.label)), [["Model", "search", "place"], ["Model, final"]]);
  const [model, a, b] = tl.waves[0].rows;
  assert.equal(model.kind, "model");
  assert.equal(model.usd, 0.001);
  assert.deepEqual(a.bar, { left: 30, width: 10 });
  assert.equal(b.status, "error");
  assert.equal(b.bar.width, MIN_BAR);
  assert.equal(b.callId, "b");
  assert.equal(toolSpan(t.waves[0]), 1000);
  assert.equal(toolSpan(t.waves[1]), 0);
});

test("axis marks are round and start at zero", () => {
  assert.deepEqual(ticks(23_310), [0, 5000, 10_000, 15_000, 20_000]);
  assert.deepEqual(ticks(900), [0, 200, 400, 600, 800]);
  assert.equal(ticks(1)[0], 0);
});

// ---- SQL ----

test("a one-line query breaks before its main clauses", () => {
  assert.equal(
    formatSql("select a, count(*) as n from s1 join comments c on c.id = s1.comment_id where a > 1 group by a order by n desc limit 10"),
    "select a, count(*) as n\nfrom s1\njoin comments c on c.id = s1.comment_id\nwhere a > 1\ngroup by a\norder by n desc\nlimit 10",
  );
});

test("a subquery is indented by its depth, and two-word joins stay whole", () => {
  assert.equal(
    formatSql("SELECT x FROM (SELECT y AS x FROM t WHERE y > 0) q LEFT OUTER JOIN u ON true"),
    "SELECT x\nFROM (\n  SELECT y AS x\n  FROM t\n  WHERE y > 0) q\nLEFT OUTER JOIN u ON true",
  );
});

test("quoted text, names that contain a clause word and the model's own layout are left alone", () => {
  assert.equal(formatSql("select 'order by me' as t, from_date, s1.limit_n from s1"), "select 'order by me' as t, from_date, s1.limit_n\nfrom s1");
  assert.equal(formatSql("select 'it''s where' from t"), "select 'it''s where'\nfrom t");
  assert.equal(formatSql("select a\nfrom t where b"), "select a\nfrom t where b");
  assert.equal(formatSql("  select   a,\t b   from t  "), "select a, b\nfrom t");
});

// ---- Sets from call to call ----

test("a set a call uses links to the call that saved it, and back", () => {
  const search = callOf({ id: "toolu_1", tool: "search", saved: [{ name: "s1", rows: 412 }] });
  const sql = callOf({ id: "toolu_2", tool: "sql", uses: [{ name: "s1", by: "toolu_1" }] });
  const orphan = callOf({ id: "toolu_3", tool: "sql", uses: [{ name: "s9", by: "toolu_x" }] });
  const t = traceOf([{ n: 1, model: turnAt(0, 1), calls: [search] }, { n: 2, model: turnAt(2, 1), calls: [sql, orphan] }]);
  assert.deepEqual(setLinks(t, sql), [{ name: "s1", by: "toolu_1", tool: "search", wave: 1, rows: 412 }]);
  assert.deepEqual(setLinks(t, orphan), [{ name: "s9", by: "toolu_x", tool: null, wave: null, rows: null }]);
  assert.deepEqual(setLinks(t, search), []);
  assert.deepEqual(usersOf(t, "s1").map((x) => [x.call.id, x.wave]), [["toolu_2", 2]]);
  // Two calls of one tool in a wave are told apart by their place in it.
  assert.equal(callLabel(t, "toolu_1"), "search in wave 1");
  assert.equal(callLabel(t, "toolu_3"), "sql 2 in wave 2");
  assert.equal(callName(t, "toolu_3"), "sql 2");
  assert.equal(callName(t, "toolu_1"), "search");
  // A set whose maker the trace does not know is still named.
  const lost = callOf({ id: "toolu_4", tool: "sql", uses: [{ name: "s5", by: null }] });
  assert.deepEqual(setLinks(traceOf([{ n: 1, model: turnAt(0, 1), calls: [lost] }]), lost),
    [{ name: "s5", by: null, tool: null, wave: null, rows: null }]);
  assert.deepEqual(timeline(t).waves[1].rows.map((r) => r.label), ["Model", "sql 1", "sql 2"]);
  assert.equal(callAnchor("toolu_01:a/b"), "ask-flow-toolu_01_a_b");
});

// ---- Each tool in words ----

test("search's queries come from its reply, with the words from the arguments where the reply dropped them", () => {
  const c = callOf({
    id: "a", tool: "search", args: { queries: ["date night"], keywords: ["omakase"] },
    reply: { set: { name: "s1", rows: 10, truncated: false }, queries: [{ id: "m1", type: "meaning", status: "ok", comments: 7 }, { id: "k1", type: "keyword", q: "omakase", status: "capped", comments: 150, capped: true }] },
  });
  assert.deepEqual(searchQueries(c), [
    { id: "m1", kind: "meaning", text: "date night", hits: 7, inSet: 7, status: "ok", note: null },
    { id: "k1", kind: "keyword", text: "omakase", hits: 150, inSet: 150, status: "capped", note: "capped" },
  ]);
  // A call that failed has only its arguments.
  const failed = callOf({ id: "b", tool: "search", status: "error", args: { thread_queries: ["best bagel"] } });
  assert.deepEqual(searchQueries(failed), [{ id: "t1", kind: "thread", text: "best bagel", hits: null, inSet: null, status: "not run", note: null }]);
  // A cut set says only what each query has in it.
  const cut = callOf({ id: "c", tool: "search", reply: { set: { name: "s2", truncated: true }, queries: [{ id: "m1", type: "meaning", q: "x", status: "ok", comments: 9000, in_set: 5000 }] } });
  assert.equal(searchQueries(cut)[0].inSet, 5000);
});

test("search's filters and grouping in plain words", () => {
  assert.deepEqual(searchFilters({ months: 36, firsthand: true, min_upvotes: 1, cuisine: ["Thai", "Lao"], within_set: "s1", stances: ["praise"] }),
    ["the last 36 months", "at least 1 upvote", "cuisine: Thai, Lao", "stances: praise", "first-hand only", "within s1"]);
  assert.deepEqual(searchFilters({}), []);
  assert.equal(searchGrouping({ group_by: "restaurant", sort: "people", limit: 8 }), "Grouped by restaurant, sorted by people, 8 shown");
  assert.equal(searchGrouping({}), "Not grouped");
});

test("sql's reply as a table, with what was cut and saved", () => {
  const r = sqlResult({ columns: [["n", "int8"], ["name", "text"]], rows: [[1, "a"]], row_count: 1, more_rows: true, cells_trimmed: 2, notes: ["More rows exist"], saved_set: "s3", saved_rows: 40 });
  assert.deepEqual(r.table, { columns: ["n", "name"], rows: [[1, "a"]] });
  assert.equal(r.rowCount, 1);
  assert.equal(r.more, true);
  assert.equal(r.trimmed, 2);
  assert.deepEqual(r.saved, { name: "s3", rows: 40, columns: [], truncated: false });
  assert.equal(sqlResult(undefined).table, null);
});

test("place and read requests in words", () => {
  assert.deepEqual(placeRequest({ places: ["katzs", "russ"], include: ["rating"], comments: { stances: ["knock"] }, max_chars: 4000 }),
    ["Places: katzs, russ", "Sections: rating", "Comments: stances: knock", "max chars: 4000"]);
  assert.deepEqual(readRequest({ ids: ["t1_a", "t1_b", "t3_c"], parents: true }), ["Read 2 comments and 1 thread: t1_a, t1_b, t3_c", "parents: true"]);
});

test("tidy views: like objects as a table, a set named, cells as text", () => {
  assert.deepEqual(objectsTable([{ id: "a", n: 1 }, { id: "b", extra: true }]), { columns: ["id", "n", "extra"], rows: [["a", 1, undefined], ["b", undefined, true]] });
  assert.equal(objectsTable([{ a: 1 }, 2]), null);
  assert.equal(objectsTable([{ basics: { name: "x" } }]), null);              // nested: shown item by item
  assert.deepEqual(objectsTable([{ ids: ["t1_a", "t1_b"] }]), { columns: ["ids"], rows: [[["t1_a", "t1_b"]]] });
  assert.equal(objectsTable([]), null);
  assert.deepEqual(tableOf({ columns: ["a"], rows: [[1], [2]] }), { columns: ["a"], rows: [[1], [2]] });
  assert.deepEqual(replySet({ set: { name: "s4", rows: 9, places: ["x"], columns: ["comment_id text"], truncated_at: 5000 } }),
    { name: "s4", rows: 9, columns: ["comment_id text"], truncated: true });
  assert.equal(cellText(null), "null");
  assert.equal(cellText(["m1", "k1"]), "m1, k1");
  assert.equal(cellText({ pct_pos: 0.9 }), '{"pct_pos":0.9}');
});

test("only counts get thousands separators; years, epochs, ids and levels print as they are", () => {
  for (const col of ["people", "comments", "n_comments", "row_count", "upvotes", "hits", "in set", "tokens", "mentions", "count"]) {
    assert.equal(cellText(12345, col), "12,345", col);
  }
  for (const col of ["year", "created_utc", "epoch", "id", "comment_id", "level", "price_level", "offset", undefined]) {
    assert.equal(cellText(2024, col), "2024", String(col));
    assert.equal(cellText(1700000000, col), "1700000000", String(col));
  }
  assert.equal(cellText(0.71234, "similarity"), "0.71234");
  assert.ok(isCount("n") && isCount("people") && !isCount("year") && !isCount(undefined));
});

test("raw JSON keeps what fits on a line together and stays JSON", () => {
  const v = { columns: [["n", "int8"], ["name", "text"]], rows: [[1, "a"], [2, "b"]], notes: [], deep: { a: { b: "x".repeat(100) } } };
  const s = prettyJson(v, 40);
  assert.deepEqual(JSON.parse(s), v);
  assert.ok(s.includes('  "rows": [[1,"a"],[2,"b"]]'));
  assert.ok(s.includes('"notes": []'));
  assert.ok(s.includes('\n      "b": "xxx'));
  assert.equal(prettyJson([1, 2]), "[1,2]");
  assert.equal(prettyJson(undefined), "null");
});

test("long text is clipped at a word", () => {
  assert.deepEqual(clip("short", 10), { head: "short", more: false });
  const c = clip("the quick brown fox jumps over the lazy dog", 20);
  assert.equal(c.more, true);
  assert.equal(c.head, "the quick brown fox…");
});

// ---- A trace of any shape ----

test("a trace with missing or odd fields reads with every field of its type", () => {
  const t = asTrace({
    version: 1, totals: { ms: "slow", tokens: null }, citations: { removed: [{ kind: "comment", id: "t1_x", why: "not_shown" }, 7] },
    waves: [{ model: null, calls: [{ tool: "sql", args: null, status: "weird", saved: "s1", uses: [{ name: "s1" }], reply: [1, 2] }, "junk"] }],
  });
  assert.ok(t);
  assert.equal(t.totals.ms, 0);
  assert.deepEqual(t.totals.tokens, { input: 0, cache_read: 0, cache_write: 0, output: 0, thinking: null });
  assert.equal(t.waves[0].n, 1);
  assert.equal(t.waves[0].model.text, "");
  const [c] = t.waves[0].calls;
  assert.equal(c.id, "call-0");
  assert.equal(c.args, null);
  assert.equal(c.status, "error");
  assert.deepEqual(c.saved, []);
  assert.deepEqual(c.uses, [{ name: "s1", by: null }]);
  assert.deepEqual(c.reply, [1, 2]);
  assert.deepEqual(t.citations.removed, [{ kind: "comment", id: "t1_x", why: "not_shown" }]);
  assert.deepEqual(t.limits, { result_ceiling: null, reply_cap: null, total_cap: null });
  // What is not a trace at all, or a later version, is not read as one.
  for (const bad of [null, "x", [], {}, { waves: "no" }, { version: 2, waves: [] }]) assert.equal(asTrace(bad), null);
});

test("arguments that are not an object are said, never read as fields", () => {
  for (const args of [null, 3, "select 1", ["a"]]) {
    assert.deepEqual(placeRequest(args), [`Arguments: ${JSON.stringify(args)}, not an object`]);
    assert.deepEqual(readRequest(args), [`Arguments: ${JSON.stringify(args)}, not an object`]);
    assert.deepEqual(searchFilters(args), []);
    assert.equal(searchGrouping(args), "Not grouped");
    assert.deepEqual(searchQueries(callOf({ id: "a", tool: "search", args, status: "error" })), []);
  }
  assert.deepEqual(otherArgs(undefined, []), []);
  assert.deepEqual(otherArgs({ sql: "x", max_rows: 5 }, ["sql"]), ["max rows: 5"]);
});

test("a search that could not run is shown as where the question stopped, and what the model was never told", () => {
  const t = asTrace({
    version: 1,
    totals: { outcome: "search_unavailable", stopped: "search_unavailable" },
    waves: [{ n: 1, model: {}, calls: [
      { id: "a", tool: "search", status: "search_unavailable", message: "the embedding provider did not answer within 10.0 s" },
      { id: "b", tool: "place", status: "stopped", message: "Stopped: search could not run, so the question ended." },
    ] }],
  });
  assert.ok(t);
  assert.deepEqual(t.waves[0].calls.map((c) => c.status), ["search_unavailable", "stopped"]);
  assert.equal(t.waves[0].calls[0].message, "the embedding provider did not answer within 10.0 s");
  assert.equal(STATUS_WORDS.search_unavailable, "Search unavailable");
  assert.equal(outcomeWords("search_unavailable"), "Search unavailable");
  assert.equal(stoppedWords("search_unavailable"), "search could not run");
  assert.equal(toldModel("search_unavailable"), false);
  assert.equal(toldModel("stopped"), false);
  assert.equal(toldModel("error"), true);
  assert.equal(toldModel("ok"), true);
});
