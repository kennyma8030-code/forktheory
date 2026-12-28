// The parts of Ask mode that are rules rather than drawing: what is sent,
// what a failure says, when the keyword results offer to ask instead, and
// how a cited comment becomes the site's own comment card. Pure, so they
// are tested on their own (frontend/tests/ask.test.ts).
import type { AskCitation, AskEvent, AskLookup, AskMessage, AskResponse, AskStep, Mention, SearchResponse } from "../api/types";
import { capwords } from "./format.ts";

/** One question and what became of it. idle is a question on screen that
 *  nobody has asked in this tab yet (a link, a reload, Back to one that was
 *  never answered): it waits for the reader's Ask, since every request costs. */
export type Turn =
  | { question: string; state: "idle" }
  | { question: string; state: "waiting"; started: number; progress?: AskProgress }
  | { question: string; state: "done"; reply: AskResponse }
  | { question: string; state: "failed"; failure: AskFailure }
  | { question: string; state: "stopped" };

/** A failure as the reader is told it. `detail` is the server's own
 *  sentence where it has one worth showing. */
export interface AskFailure {
  status: number;
  message: string;
  detail: string | null;
  /** Whether asking the same thing again could go differently. */
  retry: boolean;
  /** The request's flow, for ?dev=1, when a failure still came with one
   *  (search unavailable), or the server's note that it could not be built. */
  trace?: unknown;
  trace_error?: string;
}

/** What a question still being answered has shown so far. */
export interface AskProgress {
  /** The model call under way, from 1; 0 before the first is heard of. */
  round: number;
  /** That call's words so far. Provisional: they are the answer only if the
   *  call ends without asking for lookups, and their citations are unchecked. */
  text: string;
  /** Lookups that have come back, in order. */
  steps: AskStep[];
  /** The lookups running now. */
  looking: AskLookup[];
}

export const NO_PROGRESS: AskProgress = { round: 0, text: "", steps: [], looking: [] };

/** The progress after one more event. A new round, or a turn that went on
 *  to look things up, drops the text: it was a preamble, not the answer. */
export function progressWith(p: AskProgress, e: AskEvent): AskProgress {
  if (e.type === "round") return { ...p, round: e.n, text: "", looking: [] };
  if (e.type === "text") return { ...p, text: p.text + e.text };
  if (e.type === "tools") return { ...p, text: "", looking: e.calls };
  return { ...p, steps: [...p.steps, ...e.steps], looking: [] };
}

const isArgs = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);

const isStep = (s: unknown): s is AskStep => {
  const x = s as AskStep | null;
  return !!x && typeof x.tool === "string" && typeof x.summary === "string" && typeof x.error === "boolean";
};

/** A progress event off the wire, or null for anything else: a kind this
 *  build does not know (a newer server's) is skipped, not an error. */
export function asEvent(v: unknown): AskEvent | null {
  const e = v as { type?: unknown; n?: unknown; text?: unknown; calls?: unknown; steps?: unknown } | null;
  if (!e || typeof e !== "object") return null;
  if (e.type === "round" && typeof e.n === "number") return { type: "round", n: e.n };
  if (e.type === "text" && typeof e.text === "string") return { type: "text", text: e.text };
  if (e.type === "tools" && Array.isArray(e.calls)) {
    return { type: "tools", calls: e.calls.filter((c) => c && typeof c.tool === "string").map((c) => ({ tool: c.tool as string, args: isArgs(c.args) ? c.args : {} })) };
  }
  if (e.type === "steps" && Array.isArray(e.steps)) return { type: "steps", steps: e.steps.filter(isStep) };
  return null;
}

/** The whole events in `buffer` (server-sent events: blocks parted by a
 *  blank line, the payload on `data:` lines) and what is left of it, the
 *  start of an event still arriving. Comment lines, which the server sends
 *  to keep a quiet connection open, and anything that is not JSON are
 *  skipped. */
export function sseSplit(buffer: string): { events: unknown[]; rest: string } {
  const blocks = buffer.replace(/\r\n/g, "\n").split("\n\n");
  const rest = blocks.pop() ?? "";
  const events: unknown[] = [];
  for (const b of blocks) {
    const data = b.split("\n").filter((l) => l.startsWith("data:")).map((l) => l.slice(5).replace(/^ /, "")).join("\n");
    if (!data) continue;
    try {
      events.push(JSON.parse(data));
    } catch {
      /* not ours */
    }
  }
  return { events, rest };
}

/** A link the model wrote where it should have cited, said in words: what the
 *  server does to the finished answer (loop.unlink), so that nothing jumps
 *  when it arrives. */
function unlink(text: string): string {
  return text.replace(/\[(?![cp]:)([^[\]\n]+)\]\(([^()\n]*)\)/g, (_, words: string, link: string) => {
    const to = link.trim();
    if (/^(?:c:)?t1_[0-9a-z]+(?:\s*,\s*(?:c:)?t1_[0-9a-z]+)*$/.test(to)) return `${words} [c:${to.replace(/c:/g, "")}]`;
    if (to.startsWith("p:")) return `[${to}]`;
    return /^(?:(?:https?:\/\/)?(?:www\.|old\.)?reddit\.com|#|$)/i.test(to) ? words : `${words} (${to})`;
  });
}

/** The words of an answer still being written, fit to draw: a marker, a link
 *  or a bold that has begun and not yet closed is held back until it has, so
 *  the reader never watches "[c:t1_ab" being typed. */
export function draftText(text: string): string {
  let t = unlink(text).replace(/\[[^\]\n]*(?:\]\([^()\n]*)?$/, "");
  const stars = t.match(/\*\*/g)?.length ?? 0;
  if (stars % 2) t = t.slice(0, t.lastIndexOf("**"));
  return t.replace(/\*$/, "");
}

/**
 * The messages for the turn at `index`: every answered turn before it as a
 * question and its answer, then its own question. A turn that failed or was
 * stopped had no answer, so it is left out rather than sent half-asked; the
 * server sees the conversation the reader can see answered.
 */
export function messagesFor(turns: Turn[], index: number): AskMessage[] {
  const out: AskMessage[] = [];
  for (const t of turns.slice(0, index)) {
    if (t.state !== "done") continue;
    out.push({ role: "user", content: t.question }, { role: "assistant", content: t.reply.answer });
  }
  out.push({ role: "user", content: turns[index].question });
  return out;
}

// How much of a conversation is sent: the server's own limits
// (app/routers/ask.py MAX_MESSAGES, MAX_TOTAL), so both trim the same way and
// the server never has to refuse a long conversation.
export const MAX_MESSAGES = 21;
export const MAX_TOTAL = 48_000;

/**
 * The conversation as it is sent: past MAX_MESSAGES messages or MAX_TOTAL
 * characters, the first question and the most recent turns, with earlier
 * answer-and-question pairs left out from the middle, oldest first, so the
 * turns still alternate and end on the new question. `dropped` is how many
 * pairs went, for the reader to be told.
 */
export function trimHistory(messages: AskMessage[]): { messages: AskMessage[]; dropped: number } {
  const out = [...messages];
  let dropped = 0;
  const size = () => out.reduce((n, m) => n + m.content.length, 0);
  while (out.length >= 5 && (out.length > MAX_MESSAGES || size() > MAX_TOTAL)) {
    out.splice(1, 2);
    dropped++;
  }
  return { messages: out, dropped };
}

/** What the reader is told when earlier turns were not sent. */
export const trimmedNote = (dropped: number) =>
  `This conversation is long, so its ${dropped} earliest follow-up${dropped === 1 ? " was" : "s were"} not sent ` +
  "with this question: Ask saw the first question and the most recent turns.";

/** What the reader is told when asking fails. status 0 is no answer at all:
 *  the network, or a server that closed the connection. `unreadable` is an
 *  answer that came but could not be read (api/client.ts UNREADABLE). */
export function failureOf(status: number, detail: string | null, unreadable = false): AskFailure {
  if (unreadable) {
    return { status, message: "The server's answer could not be read.", detail: null, retry: true };
  }
  const said = detail && !/^\d{3}\b/.test(detail) ? detail : null;
  switch (status) {
    case 429:
      // The server's sentence says which limit and when it lifts.
      return { status, message: said ?? "Ask has reached its limit for now. Try again later.", detail: null, retry: true };
    case 503:
      return { status, message: "Ask is not switched on yet.", detail: null, retry: true };
    case 502:
      return { status, message: "The answer could not be written just now.", detail: null, retry: true };
    case 0:
      return { status, message: "The site could not be reached. Check the connection and try again.", detail: null, retry: true };
    case 422:
      return { status, message: "This question could not be sent.", detail: said, retry: false };
    default:
      return { status, message: "Something went wrong while answering.", detail: said, retry: true };
  }
}

const QUESTION_WORDS = new Set([
  "what", "whats", "what's", "where", "wheres", "where's", "which", "who", "whos", "how", "hows", "why", "when",
  "is", "are", "was", "were", "has", "have", "does", "do", "did", "should", "can", "could", "would", "will",
  "any", "anyone", "anybody", "recommend", "recommendations", "suggestions", "suggest", "help", "need", "looking",
]);

/**
 * Whether the keyword results offer "Ask this instead", and why: the query
 * reads as a question or a sentence, or the search found next to nothing.
 * The server's parse saying the query was "hard" (no single search could
 * answer it) counts as a question. Only an offer: the box never switches
 * by itself.
 */
export function askNudge(query: string, data: SearchResponse | null): "question" | "few" | null {
  const q = query.trim();
  if (!q) return null;
  if (data?.parse?.hard) return "question";
  const words = q.toLowerCase().split(/\s+/).filter(Boolean);
  if (q.endsWith("?") && words.length >= 2) return "question";
  if (words.length >= 3 && QUESTION_WORDS.has(words[0].replace(/[^a-z']/g, ""))) return "question";
  if (words.length >= 7) return "question";
  if (data && data.items.length <= 2) return "few";
  return null;
}

/** Whether a reply is the shape the page can draw at all: a 200 with some
 *  other JSON in it is as unreadable as one with none. */
export const isReply = (r: unknown): r is AskResponse =>
  typeof r === "object" && r !== null && typeof (r as AskResponse).answer === "string";

/** What the reader is told when search could not run (the server's
 *  app/ask/loop.py SEARCH_DOWN). The reason is in the flow, not here. */
export const SEARCH_DOWN = "Search is having trouble right now. Please try again in a minute.";

/**
 * The turn a 200 makes. An answer is done, with the reader told when earlier
 * turns were not sent (`dropped`, trimHistory). A reply that ended because
 * search could not run is a failure the reader may retry, never an answer:
 * it is not drawn as one, not sent back as the conversation, and not kept
 * for a reload. Its flow rides along for ?dev=1, to show where it stopped.
 */
export function turnFor(question: string, reply: unknown, dropped = 0): Turn {
  if (!isReply(reply)) return { question, state: "failed", failure: failureOf(200, null, true) };
  if (reply.outcome === "search_unavailable") {
    const failure: AskFailure = { status: 200, message: SEARCH_DOWN, detail: null, retry: true };
    if (reply.trace != null) failure.trace = reply.trace;
    if (reply.trace_error) failure.trace_error = reply.trace_error;
    return { question, state: "failed", failure };
  }
  return { question, state: "done", reply: dropped ? { ...reply, notes: [trimmedNote(dropped), ...(reply.notes ?? [])] } : reply };
}

/** A place the answer names but the reply has no entry for: its key, in
 *  capitals as the site shows a key with no stored name (lib/search.ts).
 *  Plain text, not a link, so the sentence keeps its subject. */
export const placeLabel = (key: string) => capwords(key);

/** A cited comment in the shape the site's comment card draws, so a comment
 *  looks the same wherever it appears. It links to Reddit only while
 *  permalink is set: the server nulls it for a comment deleted since. */
export function citationMention(c: AskCitation, n: number): Mention {
  return {
    mention_id: n,
    comment_id: c.id,
    author: c.author ?? null,
    score: typeof c.score === "number" ? c.score : null,
    created_utc: isoTime(c.created_utc),
    body: c.body ?? null,
    permalink: c.permalink ?? null,
    was_deleted_later: !c.permalink,
    thread_title: c.thread_title ?? null,
    is_negated: false,
    is_firsthand: null,
    aspects: null,
  };
}

// The contract does not say how created_utc is written; an ISO string is
// what the rest of the API sends, and epoch seconds are taken too.
function isoTime(v: unknown): string | null {
  if (typeof v === "number" && Number.isFinite(v)) return new Date(v * 1000).toISOString();
  return typeof v === "string" && v ? v : null;
}

// ---- Keeping a conversation across a reload ----
// Only the opening question is in the URL. The turns that answered it are
// kept for the tab's session under the city and that question, so a reload,
// or Back to a question asked earlier, shows the conversation as it was
// without asking (and paying for) it again. Only answered turns are kept.

const PREFIX = "nyceats.ask.v1|";
const KEEP = 8;

export const storeKey = (city: string, question: string) => `${PREFIX}${city}|${question}`;

export function saveTurns(store: Storage | null, key: string, turns: Turn[]): void {
  if (!store) return;
  // Without the dev view's trace: it can be hundreds of kilobytes, and the
  // store holds a few conversations for readers, not their flows.
  const done = turns.flatMap((t) => (t.state !== "done" ? [] : t.reply.trace ? [{ ...t, reply: { ...t.reply, trace: undefined } }] : [t]));
  if (!done.length) return;
  try {
    store.setItem(key, JSON.stringify(done));
    // The most recent few only: an answer with its comments is tens of kilobytes.
    const order = readOrder(store).filter((k) => k !== key);
    order.push(key);
    while (order.length > KEEP) store.removeItem(order.shift() as string);
    store.setItem(`${PREFIX}order`, JSON.stringify(order));
  } catch {
    /* full or blocked: the conversation just will not survive a reload */
  }
}

export function loadTurns(store: Storage | null, key: string): Turn[] | null {
  if (!store) return null;
  try {
    const raw = store.getItem(key);
    if (!raw) return null;
    const turns: unknown = JSON.parse(raw);
    if (!Array.isArray(turns) || !turns.length) return null;
    const ok = turns.every((t) => t && typeof t.question === "string" && t.state === "done" && t.reply && typeof t.reply.answer === "string");
    return ok ? (turns as Turn[]) : null;
  } catch {
    return null;
  }
}

/** What a question shows when the page arrives at it without the reader
 *  asking it here: the answered turns this tab kept, or the question alone,
 *  idle. Never a request: that waits for the reader (hooks/useAsk.ts). */
export function arrival(store: Storage | null, city: string, question: string): Turn[] {
  return loadTurns(store, storeKey(city, question)) ?? [{ question, state: "idle" }];
}

/** The questions answered in `city` in this tab, the last first: the ones
 *  that can be gone back to without being asked, and paid for, again. */
export function pastQuestions(store: Storage | null, city: string): string[] {
  if (!store) return [];
  const mine = storeKey(city, "");
  return readOrder(store).filter((k) => k.startsWith(mine) && loadTurns(store, k)).map((k) => k.slice(mine.length)).reverse();
}

function readOrder(store: Storage): string[] {
  try {
    const v: unknown = JSON.parse(store.getItem(`${PREFIX}order`) ?? "[]");
    return Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : [];
  } catch {
    return [];
  }
}
