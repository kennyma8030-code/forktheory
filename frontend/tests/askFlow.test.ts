// The flow view's pure parts (src/lib/askFlow.ts): number formats, the
// timeline's maths, SQL broken into lines, and a call's request in words. Run
// with `npm test`.
import assert from "node:assert/strict";
import { test } from "node:test";
import type { AskTrace, AskTraceCall, AskTraceTurn } from "../src/api/types.ts";
import {
  asTrace, axisOf, barOf, callAnchor, callName, cellText, facts, fmtInt, fmtMs, fmtTick, fmtUsd, formatSql, isCount, MIN_BAR, otherArgs, outcomeWords,
  overlap, prettyJson, sqlResult, STATUS_WORDS, stoppedWords, tableOf, ticks, timeline, toldModel, toolSpan, waveName,
} from "../src/lib/askFlow.ts";
import { clip } from "../src/lib/format.ts";

const turnAt = (at: number, ms: number, extra: Partial<AskTraceTurn> = {}): AskTraceTurn => ({
  at, ms, stop: "tool_use", tokens: { input: 100, cache_read: 900, cache_write: 0, output: 50, thinking: null }, usd: 0.001,
  final: false, final_reason: null, effort: "medium", thinking_blocks: 1, tool_calls: 1, text: "", text_chars: 0, ...extra,
});

const callOf = (c: Partial<AskTraceCall> & Pick<AskTraceCall, "id" | "tool">): AskTraceCall => ({
  args: {}, at: 0, ms: 0, status: "ok", summary: null, chars: 0, ...c,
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

test("the first look has a name of its own, and no model row", () => {
  const t = asTrace({
    version: 1, totals: { ms: 4000 },
    waves: [
      { n: 0, model: null, calls: [{ id: "first_0", tool: "find", status: "ok", at: 5, ms: 100, reply: "1. [p:a] A" }] },
      { n: 1, model: { at: 110, ms: 3890 }, calls: [] },
    ],
  });
  assert.ok(t);
  assert.deepEqual(t.waves.map((w) => [w.n, w.model === null]), [[0, true], [1, false]]);
  assert.equal(t.waves[0].calls[0].reply, "1. [p:a] A");
  const tl = timeline(t);
  assert.equal(tl.axis, 4000);
  assert.deepEqual(tl.waves.map((w) => [waveName(w.n), ...w.rows.map((r) => r.label)]), [["First look", "find"], ["Wave 1", "Model"]]);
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

test("two calls of one tool in a wave are told apart by their place in it", () => {
  const t = traceOf([{ n: 1, model: turnAt(0, 1), calls: [callOf({ id: "a", tool: "find" }), callOf({ id: "b", tool: "sql" }), callOf({ id: "c", tool: "sql" })] }]);
  assert.deepEqual(["a", "b", "c"].map((id) => callName(t, id)), ["find", "sql 1", "sql 2"]);
  assert.deepEqual(timeline(t).waves[0].rows.map((r) => r.label), ["Model", "find", "sql 1", "sql 2"]);
  assert.equal(callAnchor("toolu_01:a/b"), "ask-flow-toolu_01_a_b");
});

// ---- Each tool in words ----

test("sql's reply as a table, with what was cut", () => {
  const r = sqlResult({ columns: [["n", "int8"], ["name", "text"]], rows: [[1, "a"]], row_count: 1, more_rows: true, cells_trimmed: 2, notes: ["More rows exist"] });
  assert.deepEqual(r.table, { columns: ["n", "name"], rows: [[1, "a"]] });
  assert.equal(r.rowCount, 1);
  assert.equal(r.more, true);
  assert.equal(r.trimmed, 2);
  assert.equal(sqlResult(undefined).table, null);
});

test("a request in words", () => {
  assert.deepEqual(otherArgs({ places: ["katzs", "russ"], about: ["noise level"], quotes: 3, threads_only: true }, []),
    ["places: katzs, russ", "about: noise level", "quotes: 3", "threads only: true"]);
});

test("columns and rows as a table, and cells as text", () => {
  assert.deepEqual(tableOf({ columns: ["a"], rows: [[1], [2]] }), { columns: ["a"], rows: [[1], [2]] });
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
    waves: [{ model: null, calls: [{ tool: "sql", args: null, status: "weird", reply: [1, 2] }, "junk"] }],
  });
  assert.ok(t);
  assert.equal(t.totals.ms, 0);
  assert.deepEqual(t.totals.tokens, { input: 0, cache_read: 0, cache_write: 0, output: 0, thinking: null });
  assert.equal(t.waves[0].n, 1);
  assert.equal(t.waves[0].model?.text, "");
  const [c] = t.waves[0].calls;
  assert.equal(c.id, "call-0");
  assert.equal(c.args, null);
  assert.equal(c.status, "error");
  assert.deepEqual(c.reply, [1, 2]);
  assert.deepEqual(t.citations.removed, [{ kind: "comment", id: "t1_x", why: "not_shown" }]);
  assert.deepEqual(t.limits, { result_ceiling: null, reply_cap: null, total_cap: null });
  // What is not a trace at all, or a later version, is not read as one.
  for (const bad of [null, "x", [], {}, { waves: "no" }, { version: 2, waves: [] }]) assert.equal(asTrace(bad), null);
});

test("arguments that are not an object are said, never read as fields", () => {
  for (const args of [null, 3, "select 1", ["a"]]) {
    assert.deepEqual(otherArgs(args, []), [`Arguments: ${JSON.stringify(args)}, not an object`]);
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
