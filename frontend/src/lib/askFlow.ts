// The rules behind ?dev=1's flow view of one Ask (components/ask/AskFlow.tsx):
// how numbers are written, where a bar sits on the timeline, how an SQL
// query is broken into lines, and a call's request in plain words. Pure, so
// they are tested on their own (frontend/tests/askFlow.test.ts).
import type { AskCallStatus, AskTokens, AskTrace, AskTraceCall, AskTraceTurn, AskTraceWave } from "../api/types";

// ---- Reading a trace safely ----
// The trace comes from the server as JSON, and the view must never throw on
// it: a field missing or of another type than expected becomes an empty
// value of the right type here, so every part below can rely on the types.

const STATUSES: AskCallStatus[] = ["ok", "error", "unavailable", "timed_out", "not_started", "search_unavailable", "stopped"];
const n0 = (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? v : 0);
const nOrNull = (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? v : null);
const sOrNull = (v: unknown) => (typeof v === "string" ? v : null);
const objOr = (v: unknown): Record<string, unknown> => (typeof v === "object" && v !== null && !Array.isArray(v) ? v as Record<string, unknown> : {});
const listOf = (v: unknown): Record<string, unknown>[] => (Array.isArray(v) ? v.filter((x) => typeof x === "object" && x !== null && !Array.isArray(x)) as Record<string, unknown>[] : []);

function asTokens(v: unknown): AskTokens {
  const k = objOr(v);
  return { input: n0(k.input), cache_read: n0(k.cache_read), cache_write: n0(k.cache_write), output: n0(k.output), thinking: nOrNull(k.thinking) };
}

function asTurn(v: unknown): AskTraceTurn {
  const m = objOr(v);
  const text = typeof m.text === "string" ? m.text : "";
  return {
    at: n0(m.at), ms: n0(m.ms), stop: sOrNull(m.stop), tokens: asTokens(m.tokens), usd: n0(m.usd), final: m.final === true,
    final_reason: sOrNull(m.final_reason), effort: sOrNull(m.effort), thinking_blocks: n0(m.thinking_blocks), tool_calls: n0(m.tool_calls),
    text, text_chars: n0(m.text_chars) || text.length, ...(typeof m.answered_by === "string" ? { answered_by: m.answered_by } : {}),
  };
}

function asCall(c: Record<string, unknown>, i: number): AskTraceCall {
  const status = STATUSES.includes(c.status as AskCallStatus) ? (c.status as AskCallStatus) : "error";
  const out: AskTraceCall = {
    id: typeof c.id === "string" && c.id ? c.id : `call-${i}`,
    tool: typeof c.tool === "string" && c.tool ? c.tool : "unknown",
    args: c.args, at: n0(c.at), ms: n0(c.ms), status, summary: sOrNull(c.summary), chars: nOrNull(c.chars),
  };
  if (typeof c.message === "string") out.message = c.message;
  if (c.cut_for_model === true) out.cut_for_model = true;
  if (typeof c.usd === "number") out.usd = c.usd;
  if ("reply" in c) out.reply = c.reply;
  if (typeof c.reply_size === "number") out.reply_size = c.reply_size;
  if (Array.isArray(c.reply_cut)) out.reply_cut = c.reply_cut.map(String);
  return out;
}

/** The trace with every field of the type the view expects, or null when
 *  it is not a trace this view can read at all (no list of waves, or a
 *  later version): the view then shows it as raw JSON. */
export function asTrace(v: unknown): AskTrace | null {
  if (typeof v !== "object" || v === null || Array.isArray(v)) return null;
  const t = v as Record<string, unknown>;
  if (!Array.isArray(t.waves) || (t.version !== undefined && t.version !== 1)) return null;
  const s = objOr(t.totals);
  const c = objOr(t.citations);
  const l = objOr(t.limits);
  let i = 0;
  const refs = (x: unknown) => listOf(x).filter((r) => typeof r.id === "string")
    .map((r) => ({ kind: r.kind === "place" ? "place" as const : "comment" as const, id: r.id as string, why: String(r.why ?? "") }));
  return {
    version: 1,
    totals: {
      ms: n0(s.ms), model_ms: n0(s.model_ms), tool_ms: n0(s.tool_ms), rounds: n0(s.rounds), tool_calls: n0(s.tool_calls),
      failed_calls: n0(s.failed_calls), usd: n0(s.usd), model_usd: n0(s.model_usd), embedding_usd: n0(s.embedding_usd),
      tokens: asTokens(s.tokens), model: sOrNull(s.model),
      answered_by: Array.isArray(s.answered_by) ? s.answered_by.filter((x): x is string => typeof x === "string") : [],
      effort: sOrNull(s.effort), thinking: sOrNull(s.thinking), outcome: sOrNull(s.outcome), stopped: sOrNull(s.stopped),
      daily_cap: sOrNull(s.daily_cap),
    },
    waves: listOf(t.waves).map((w, k) => ({
      n: nOrNull(w.n) ?? k + 1, model: w.n === 0 ? null : asTurn(w.model), calls: listOf(w.calls).map((x) => asCall(x, i++)),
    })),
    citations: { kept: refs(c.kept).map(({ kind, id }) => ({ kind, id })), removed: refs(c.removed), lookup_failed: c.lookup_failed === true },
    notes: Array.isArray(t.notes) ? t.notes.map(String) : [],
    left_out: listOf(t.left_out).map((x) => ({ tool: String(x.tool ?? ""), why: String(x.why ?? "") })),
    limits: { result_ceiling: nOrNull(l.result_ceiling), reply_cap: nOrNull(l.reply_cap), total_cap: nOrNull(l.total_cap) },
    size: n0(t.size),
  };
}

// ---- Numbers ----

/** Milliseconds under a second, seconds with one decimal above. */
export function fmtMs(ms: number): string {
  const n = Math.max(0, Math.round(ms || 0));
  return n < 1000 ? `${n} ms` : `${(n / 1000).toFixed(1)} s`;
}

/** Dollars to four places, the precision a single request's cost needs. A
 *  spend too small to show at that precision says so rather than "$0.0000". */
export const fmtUsd = (usd: number) => (usd > 0 && usd < 0.00005 ? "under $0.0001" : `$${(usd || 0).toFixed(4)}`);

/** An axis mark: as short as it can be, "0", "500 ms", "5 s", "2.5 s". */
export function fmtTick(ms: number): string {
  if (ms === 0) return "0";
  if (ms < 1000) return `${ms} ms`;
  return ms % 1000 === 0 ? `${ms / 1000} s` : `${(ms / 1000).toFixed(1)} s`;
}

/** A count with thousands separators. */
export const fmtInt = (n: number) => Math.round(n || 0).toLocaleString("en-US");

/** A whole percentage of `part` in `whole`, or null when there is no whole. */
export const pct = (part: number, whole: number) => (whole > 0 ? Math.round((100 * part) / whole) : null);

// ---- Words ----

export const STATUS_WORDS: Record<AskCallStatus, string> = {
  ok: "OK", error: "Error", unavailable: "Unavailable", timed_out: "Timed out", not_started: "Not started",
  search_unavailable: "Search unavailable", stopped: "Stopped",
};

/** Whether a call's message went to the model. A search that could not run,
 *  and the calls stopped because of it, ended the question instead: their
 *  message is why, for this view and the log only. */
export const toldModel = (s: AskCallStatus) => s !== "search_unavailable" && s !== "stopped";

const STOPPED_WORDS: Record<string, string> = {
  finished: "the model finished",
  rounds: "the round cap forced an answer",
  spend: "the spend cap forced an answer",
  time: "the clock forced an answer",
  empty: "an empty reply was asked again",
  no_answer: "no answer was written",
  client_left: "the reader left",
  search_unavailable: "search could not run",
};
export const stoppedWords = (s: string | null) => (s ? STOPPED_WORDS[s] ?? s : "unknown");

const OUTCOME_WORDS: Record<string, string> = {
  answered: "Answered", incomplete: "Incomplete", abandoned: "Abandoned", refused: "Refused", cut_off: "Cut off",
  failed: "Failed", search_unavailable: "Search unavailable",
};
export const outcomeWords = (s: string | null) => (s ? OUTCOME_WORDS[s] ?? s : "Unknown");

const FINAL_WORDS: Record<string, string> = {
  rounds: "the last round allowed", spend: "the spend cap", time: "the clock", empty: "an empty reply",
};
/** Why a model call was the forced final one. */
export const finalWords = (r: string | null) => (r ? FINAL_WORDS[r] ?? r : "");

const WHY_WORDS: Record<string, string> = {
  not_shown: "the model was never shown this id",
  not_found: "no such comment or place in this city",
};
export const removedWhy = (why: string) => WHY_WORDS[why] ?? why;

const STOP_WORDS: Record<string, string> = {
  tool_use: "asked for tools", end_turn: "finished", max_tokens: "hit its length limit", refusal: "declined",
  pause_turn: "paused", stop_sequence: "finished",
};
export const stopWords = (s: string | null) => (s ? STOP_WORDS[s] ?? s : "");

/** "3 rounds", "1 round". */
export const plural = (n: number, one: string, many = `${one}s`) => `${fmtInt(n)} ${n === 1 ? one : many}`;

// ---- The summary strip ----

export interface Fact {
  label: string;
  value: string;
  /** A second, quieter line; empty when there is nothing to add. */
  sub: string;
}

/** The request in six facts, read first. */
export function facts(t: AskTrace): Fact[] {
  const s = t.totals;
  const k = s.tokens;
  const input = k.input + k.cache_read + k.cache_write;
  const cached = pct(k.cache_read, input);
  return [
    { label: "Time", value: fmtMs(s.ms), sub: `model ${fmtMs(s.model_ms)}, tools ${fmtMs(s.tool_ms)}` },
    { label: "Cost", value: fmtUsd(s.usd), sub: s.embedding_usd > 0 ? `${fmtUsd(s.embedding_usd)} of it by tools (embedding)` : "" },
    { label: "Rounds", value: fmtInt(s.rounds), sub: s.model ? `${s.model}${s.effort ? `, ${s.effort}` : ""}` : "" },
    { label: "Tool calls", value: fmtInt(s.tool_calls), sub: s.failed_calls ? `${fmtInt(s.failed_calls)} did not succeed` : "" },
    {
      label: "Tokens", value: `${fmtInt(input)} in, ${fmtInt(k.output)} out`,
      sub: cached === null ? "" : `${fmtInt(k.cache_read)} read from cache (${cached}%)`,
    },
    { label: "Outcome", value: outcomeWords(s.outcome), sub: `Stopped because ${stoppedWords(s.stopped)}` },
  ];
}

/** One model call's tokens, in words. */
export function tokenLine(k: { input: number; cache_read: number; cache_write: number; output: number; thinking: number | null }): string {
  const parts = [`${fmtInt(k.input)} new in`, `${fmtInt(k.cache_read)} from cache`];
  if (k.cache_write) parts.push(`${fmtInt(k.cache_write)} written to cache`);
  parts.push(`${fmtInt(k.output)} out` + (k.thinking !== null ? ` (${fmtInt(k.thinking)} thinking)` : ""));
  return parts.join(", ");
}

// ---- The timeline ----

/** A bar's place on the shared time axis, in percent of its width. */
export interface Bar {
  left: number;
  width: number;
}

/** The narrowest a bar is drawn, so a call that took no time still shows. */
export const MIN_BAR = 0.6;

/** The axis: the request's whole time, or the last thing to end if later. */
export function axisOf(t: AskTrace): number {
  let end = t.totals.ms || 0;
  for (const w of t.waves) {
    if (w.model) end = Math.max(end, w.model.at + w.model.ms);
    for (const c of w.calls) end = Math.max(end, c.at + c.ms);
  }
  return Math.max(1, end);
}

/** Where a span sits: its start and length as percentages of the axis, at
 *  least MIN_BAR wide and never past the end. */
export function barOf(at: number, ms: number, axis: number): Bar {
  const a = Math.max(1, axis);
  const width = Math.min(100, Math.max(MIN_BAR, (100 * Math.max(0, ms)) / a));
  const left = Math.min(Math.max(0, (100 * Math.max(0, at)) / a), 100 - width);
  return { left, width };
}

/** Whether two bars share any of the axis. */
export const overlap = (a: Bar, b: Bar) => a.left < b.left + b.width && b.left < a.left + a.width;

/** Round marks for the axis, at most about `most` of them, from 0. */
export function ticks(axis: number, most = 5): number[] {
  const steps = [50, 100, 200, 250, 500, 1000, 2000, 2500, 5000, 10_000, 15_000, 20_000, 30_000, 60_000, 120_000];
  const step = steps.find((s) => axis / s <= most) ?? Math.ceil(axis / most);
  const out: number[] = [];
  for (let v = 0; v <= axis + 1e-9; v += step) out.push(v);
  return out;
}

export interface TimelineRow {
  key: string;
  kind: "model" | "tool";
  label: string;
  at: number;
  ms: number;
  usd: number | null;
  status: AskCallStatus | null;
  /** The call this row stands for, to jump to its detail. */
  callId: string | null;
  bar: Bar;
}

export interface Timeline {
  axis: number;
  ticks: number[];
  waves: { n: number; rows: TimelineRow[] }[];
}

/** What a wave is called: the lookups made before the first model turn are
 *  the server's own, and no wave of the model's. */
export const waveName = (n: number) => (n === 0 ? "First look" : `Wave ${n}`);

/** One row per model turn and per tool call, grouped by wave, on one axis. */
export function timeline(t: AskTrace): Timeline {
  const axis = axisOf(t);
  return {
    axis,
    ticks: ticks(axis),
    waves: t.waves.map((w) => ({
      n: w.n,
      rows: [
        ...(w.model ? [{
          key: `m${w.n}`, kind: "model" as const, label: w.model.final ? "Model, final" : "Model", at: w.model.at,
          ms: w.model.ms, usd: w.model.usd, status: null, callId: null, bar: barOf(w.model.at, w.model.ms, axis),
        }] : []),
        ...w.calls.map((c) => ({
          key: c.id, kind: "tool" as const, label: callName(t, c.id), at: c.at, ms: c.ms, usd: null, status: c.status,
          callId: c.id, bar: barOf(c.at, c.ms, axis),
        })),
      ],
    })),
  };
}

/** A wave's tools in wall time: from the first call's start to the last's end. */
export function toolSpan(w: AskTraceWave): number {
  if (!w.calls.length) return 0;
  const start = Math.min(...w.calls.map((c) => c.at));
  const end = Math.max(...w.calls.map((c) => c.at + c.ms));
  return end - start;
}

// ---- SQL, broken into lines ----

// The clauses a line starts with, longest first so "left join" is one.
const CLAUSE = new RegExp(
  "(?:left\\s+outer\\s+join|right\\s+outer\\s+join|full\\s+outer\\s+join|left\\s+join|right\\s+join|full\\s+join|"
  + "inner\\s+join|cross\\s+join|join|union\\s+all|union|except|intersect|group\\s+by|order\\s+by|"
  + "select|from|where|having|limit|offset|window|with)(?![A-Za-z0-9_])",
  "iy",
);

/**
 * The query with a line break before each main clause, indented by how deep
 * in brackets it is, so a subquery reads as one. Quoted text and comments
 * are left as they are. A query that already has line breaks is the
 * model's own layout and is returned unchanged.
 */
export function formatSql(sql: string): string {
  if (/\n/.test(sql.trim())) return sql.trim();
  let out = "";
  let depth = 0;
  let i = 0;
  const s = sql.trim();
  while (i < s.length) {
    const ch = s[i];
    if (ch === "'" || ch === '"') {
      // A quoted string or name, with doubled quotes inside it.
      let j = i + 1;
      while (j < s.length && !(s[j] === ch && s[j + 1] !== ch)) j += s[j] === ch ? 2 : 1;
      out += s.slice(i, j + 1);
      i = j + 1;
      continue;
    }
    if (ch === "-" && s[i + 1] === "-") {
      out += s.slice(i);
      break;
    }
    if (ch === "(") depth++;
    if (ch === ")") depth = Math.max(0, depth - 1);
    const startOfWord = !/[A-Za-z0-9_.]/.test(s[i - 1] ?? " ");
    if (startOfWord && /[A-Za-z]/.test(ch)) {
      CLAUSE.lastIndex = i;
      const m = CLAUSE.exec(s);
      if (m) {
        const word = m[0].replace(/\s+/g, " ");
        if (out.trim()) out = out.replace(/[ \t]+$/, "") + "\n" + "  ".repeat(depth);
        out += word;
        i += m[0].length;
        continue;
      }
    }
    if (/\s/.test(ch)) {
      // Runs of space become one, and none at the start of a line.
      if (!out.endsWith(" ") && !out.endsWith("\n") && !/^\s*$/.test(out.split("\n").pop() ?? "")) out += " ";
      i++;
      continue;
    }
    out += ch;
    i++;
  }
  return out;
}

// ---- Naming a call ----

/** The element id a call's detail is drawn under, to scroll to it. */
export const callAnchor = (id: string) => `ask-flow-${id.replace(/[^A-Za-z0-9_-]/g, "_")}`;

/** A call's short name: its tool, and its place among the wave's calls of
 *  that tool when there are two or more ("sql 2"). */
export function callName(t: AskTrace, id: string): string {
  for (const w of t.waves) {
    const c = w.calls.find((x) => x.id === id);
    if (!c) continue;
    const same = w.calls.filter((x) => x.tool === c.tool);
    return same.length > 1 ? `${c.tool} ${same.indexOf(c) + 1}` : c.tool;
  }
  return id;
}

// ---- Each tool's request and reply ----

/** Whether a value is a plain object (not an array, not null). */
export const isObj = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);
const num = (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? v : null);
const strings = (v: unknown): string[] => (Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : []);

const humanize = (k: string) => k.replace(/_/g, " ");
const listWords = (v: unknown) => (Array.isArray(v) ? v.map((x) => (typeof x === "string" ? x : JSON.stringify(x))).join(", ") : String(v));

export interface Table {
  columns: string[];
  rows: unknown[][];
}

/** A reply's {columns, rows} as a table: sql's [[name, type]] columns, or
 *  plain names. Null when it is not that shape. */
export function tableOf(v: unknown): Table | null {
  if (!isObj(v) || !Array.isArray(v.columns) || !Array.isArray(v.rows)) return null;
  const columns = v.columns.map((c) => (Array.isArray(c) ? String(c[0]) : isObj(c) ? String(c.name ?? "") : String(c)));
  const rows = v.rows.map((r) => (Array.isArray(r) ? r : isObj(r) ? columns.map((c) => r[c]) : [r]));
  return { columns, rows };
}

// The names of fields that count things. Only these get thousands
// separators: a year, an epoch, an id or a level printed as "2,024" reads
// wrong, and is wrong when copied back into a query.
const COUNT = /(?:^|[_ ])(?:count|counts|n|num|people|persons|rows|upvotes|score|comments|mentions|tokens|hits|set|total|knocks|places|threads|votes|pos|neg|items|matches|chars|size|ms)$/i;

/** Whether a field's name says it holds a count. */
export const isCount = (name: string | undefined) => !!name && COUNT.test(name.trim());

/** A value as one line of text for a cell: scalars as they are (a whole
 *  number in a count `column`, by its name, with thousands separators), a
 *  list of scalars joined, anything else as compact JSON. */
export function cellText(v: unknown, column?: string): string {
  if (v === null || v === undefined) return "null";
  if (typeof v === "number") return Number.isInteger(v) && isCount(column) ? fmtInt(v) : String(v);
  if (typeof v === "string") return v;
  if (typeof v === "boolean") return v ? "true" : "false";
  if (Array.isArray(v) && v.every((x) => x === null || ["string", "number", "boolean"].includes(typeof x))) return v.map((x) => cellText(x)).join(", ");
  return JSON.stringify(v);
}

/** sql's reply as what the reader needs: the table, how many rows, and what
 *  was cut on the way to the model. */
export function sqlResult(reply: unknown): { table: Table | null; rowCount: number | null; more: boolean; trimmed: number; notes: string[] } {
  const r = isObj(reply) ? reply : {};
  return {
    table: tableOf(r),
    rowCount: num(r.row_count),
    more: r.more_rows === true,
    trimmed: num(r.cells_trimmed) ?? 0,
    notes: strings(r.notes),
  };
}

/** A call's arguments, as "name: value" in plain words, leaving out the ones
 *  the view already shows. */
export function otherArgs(given: unknown, shown: string[]): string[] {
  if (!isObj(given)) return given === undefined ? [] : [`Arguments: ${JSON.stringify(given)}, not an object`];
  return Object.entries(given)
    .filter(([k]) => !shown.includes(k))
    .map(([k, v]) => `${humanize(k)}: ${isObj(v) ? JSON.stringify(v) : listWords(v)}`);
}

/** JSON for reading: anything that fits in `width` characters on its line
 *  stays on one line (a row, a short list, a small object), and only what
 *  does not is opened up, two spaces a level. Still valid JSON. */
export function prettyJson(v: unknown, width = 88, indent = ""): string {
  const flat = JSON.stringify(v) ?? "null";
  if (indent.length + flat.length <= width || v === null || typeof v !== "object") return flat;
  const inner = indent + "  ";
  if (Array.isArray(v)) {
    if (!v.length) return "[]";
    return `[\n${v.map((x) => inner + prettyJson(x, width, inner)).join(",\n")}\n${indent}]`;
  }
  const entries = Object.entries(v as Record<string, unknown>);
  if (!entries.length) return "{}";
  return `{\n${entries.map(([k, x]) => `${inner}${JSON.stringify(k)}: ${prettyJson(x, width - k.length - 4, inner)}`).join(",\n")}\n${indent}}`;
}
