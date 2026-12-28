// Ask mode's pure parts: the answer's markup, the question in the URL, the
// offer to ask from a keyword search, what is sent and what a failure says.
// Run with `npm test`.
import assert from "node:assert/strict";
import { test } from "node:test";
import type { AskMessage, AskResponse, SearchResponse } from "../src/api/types.ts";
import {
  arrival, asEvent, askNudge, citationMention, draftText, failureOf, isReply, loadTurns, MAX_MESSAGES, messagesFor, NO_PROGRESS, pastQuestions, placeLabel, progressWith, saveTurns, SEARCH_DOWN, sseSplit, storeKey, trimHistory, trimmedNote, turnFor, type Turn,
} from "../src/lib/ask.ts";
import { citationOrder, glue, inline, parseAnswer, resolve } from "../src/lib/askMarkup.ts";
import { applyPatch, formatRoute, HOME_ROUTE, parseRoute, type Route } from "../src/state/route.ts";

// ---- The markup ----

test("paragraphs split on blank lines, and their lines join", () => {
  assert.deepEqual(parseAnswer("One line\nand the next.\n\n\nSecond."), [
    { t: "p", kids: [{ t: "text", s: "One line and the next." }] },
    { t: "p", kids: [{ t: "text", s: "Second." }] },
  ]);
  assert.deepEqual(parseAnswer("a\r\n\r\nb").length, 2);
});

test("lines starting with a dash are a list, and an indented line carries an item on", () => {
  assert.deepEqual(parseAnswer("Intro:\n- one\n- two\n  still two\nAfter."), [
    { t: "p", kids: [{ t: "text", s: "Intro:" }] },
    { t: "ul", items: [[{ t: "text", s: "one" }], [{ t: "text", s: "two still two" }]] },
    { t: "p", kids: [{ t: "text", s: "After." }] },
  ]);
  // A dash with no space is a word, not an item.
  assert.equal(parseAnswer("-5 degrees")[0].t, "p");
});

test("bold, citations and places are read, inside bold too", () => {
  assert.deepEqual(inline("**[p:dhamaka]** is loud [c:t1_abc][c:t1_def]."), [
    { t: "bold", kids: [{ t: "place", key: "dhamaka" }] },
    { t: "text", s: " is loud " },
    { t: "cite", id: "t1_abc" },
    { t: "cite", id: "t1_def" },
    { t: "text", s: "." },
  ]);
  // Place keys hold spaces; a marker does not run over a line or a bracket.
  assert.deepEqual(inline("[p:katzs delicatessen]"), [{ t: "place", key: "katzs delicatessen" }]);
  assert.deepEqual(inline("[c: t1_abc ]"), [{ t: "cite", id: "t1_abc" }]);
  assert.deepEqual(inline("[p:a[b]"), [{ t: "text", s: "[p:a[b]" }]);
  assert.deepEqual(inline("[c:t1_a\nb]"), [{ t: "text", s: "[c:t1_a\nb]" }]);
});

test("an unclosed ** and a bracket that is not a marker stay as written", () => {
  assert.deepEqual(inline("2 ** 3 is [sic] fine [note: x]"), [{ t: "text", s: "2 ** 3 is [sic] fine [note: x]" }]);
  assert.deepEqual(inline("****"), []);
});

test("unknown marker kinds are dropped, and the space before them when punctuation follows", () => {
  assert.deepEqual(inline("a [x:secret] b [Q:no]"), [{ t: "text", s: "a b [Q:no]" }]);
  assert.deepEqual(inline("an unknown marker [x:nothing], which"), [{ t: "text", s: "an unknown marker, which" }]);
  assert.deepEqual(inline("the end [x:y]"), [{ t: "text", s: "the end" }]);
  // Before a word, the space between the two words stays.
  assert.deepEqual(inline("one [x:y]two"), [{ t: "text", s: "one two" }]);
});

test("a citation marker naming several comments is one citation each", () => {
  const ids = (s: string) => inline(s).filter((x) => x.t === "cite").map((x) => (x as { id: string }).id);
  assert.deepEqual(ids("[c:t1_a, t1_b]"), ["t1_a", "t1_b"]);
  assert.deepEqual(ids("[c:t1_a,c:t1_b]"), ["t1_a", "t1_b"]);
  assert.deepEqual(ids("[c:t1_a; t1_b ,t1_c]"), ["t1_a", "t1_b", "t1_c"]);
  // A place key is taken whole, commas and all.
  assert.deepEqual(inline("[p:joe's, carmine st]"), [{ t: "place", key: "joe's, carmine st" }]);
  // Nothing in it is nothing.
  assert.deepEqual(inline("x [c: , ]."), [{ t: "text", s: "x." }]);
});

test("citations the reply cannot show are dropped without leaving a gap", () => {
  const known = (id: string) => id !== "gone";
  assert.deepEqual(resolve(inline("a small fee [c:gone]."), known), [{ t: "text", s: "a small fee." }]);
  assert.deepEqual(resolve(inline("not in the reply [c:gone] and on"), known), [{ t: "text", s: "not in the reply and on" }]);
  assert.deepEqual(resolve(inline("a [c:gone][c:ok]."), known), [{ t: "text", s: "a " }, { t: "cite", id: "ok" }, { t: "text", s: "." }]);
  assert.deepEqual(resolve(inline("**b [c:gone]** end"), known), [{ t: "bold", kids: [{ t: "text", s: "b" }] }, { t: "text", s: " end" }]);
  // A place stays whatever the reply knows: it is drawn as text if it must be.
  assert.deepEqual(resolve(inline("[p:katzs delicatessen]"), known), [{ t: "place", key: "katzs delicatessen" }]);
});

test("hostile text stays text: nothing in it becomes markup or HTML", () => {
  const evil = `<img src=x onerror=alert(1)> **<script>alert(2)</script>** [c:"><svg/onload=1>] [p:a]b]`;
  const blocks = parseAnswer(evil);
  const flat = JSON.stringify(blocks);
  // Every piece is a text run, a bold run of text, or a marker whose id is a plain string.
  assert.ok(flat.includes("<img src=x onerror=alert(1)>"));
  const kids = (blocks[0] as { kids: { t: string }[] }).kids;
  assert.ok(kids.every((k) => ["text", "bold", "cite", "place"].includes(k.t)));
  // Not an object, a number or a huge string: nothing breaks.
  assert.deepEqual(parseAnswer(null), []);
  assert.deepEqual(parseAnswer({ answer: "x" }), []);
  assert.equal(parseAnswer("[c:" + "a".repeat(5000) + "]").length, 1);
  assert.deepEqual(parseAnswer("\n\n   \n"), []);
  // Empty items make no list.
  assert.deepEqual(parseAnswer("- \n-  "), []);
});

test("a citation is held to the word before it and the full stop after it", () => {
  assert.deepEqual(glue(inline("a candle with dessert [c:x][c:y]. Then more")), [
    { t: "text", s: "a candle with " },
    { t: "glue", kids: [{ t: "text", s: "dessert " }, { t: "cite", id: "x" }, { t: "cite", id: "y" }, { t: "text", s: "." }] },
    { t: "text", s: " Then more" },
  ]);
  // Nothing either side: the run alone, and nothing is lost.
  assert.deepEqual(glue(inline("[c:x]")), [{ t: "glue", kids: [{ t: "cite", id: "x" }] }]);
  assert.deepEqual(glue(inline("**bold** [c:x] [p:k]")), [
    { t: "bold", kids: [{ t: "text", s: "bold" }] },
    { t: "glue", kids: [{ t: "text", s: " " }, { t: "cite", id: "x" }] },
    { t: "text", s: " " },
    { t: "place", key: "k" },
  ]);
});

test("citations are numbered in reading order, once each, known ones only", () => {
  const blocks = parseAnswer("A [c:b] B [c:a]\n\n- **C [c:b]** [c:gone] [c:c]");
  assert.deepEqual(citationOrder(blocks, (id) => id !== "gone"), ["b", "a", "c"]);
});

// ---- The question in the URL ----

const nyc: Route = { ...HOME_ROUTE, screen: "city" };

test("a question survives the URL, beside the rest of the route", () => {
  const r: Route = { ...nyc, city: "FoodLosAngeles", page: "ask", ask: "has Katz's gone downhill?", place: "katzs", dev: true };
  assert.equal(formatRoute(r), "?subreddit=FoodLosAngeles&ask=has+Katz%27s+gone+downhill%3F&r=katzs&dev=1");
  assert.deepEqual(parseRoute(formatRoute(r)), r);
  // A link with only a question opens New York on it.
  assert.deepEqual(parseRoute("?ask=budget%20omakase"), { ...nyc, page: "ask", ask: "budget omakase" });
});

test("a question and a search never stand together", () => {
  assert.deepEqual(parseRoute("?q=pizza&ask=best%20slice%3F"), { ...nyc, page: "ask", ask: "best slice?" });
  const searched = { ...nyc, q: "pizza" };
  assert.deepEqual([applyPatch(searched, { ask: "best slice?" }).q, applyPatch(searched, { ask: "best slice?" }).ask], ["", "best slice?"]);
  const asked = { ...nyc, ask: "best slice?" };
  assert.deepEqual([applyPatch(asked, { q: "pizza" }).q, applyPatch(asked, { q: "pizza" }).ask], ["pizza", ""]);
});

test("a sort or a filter leaves the question, and a restaurant does not", () => {
  const asked: Route = { ...nyc, ask: "date night" };
  assert.equal(applyPatch(asked, { sort: "talked" }).ask, "");
  assert.equal(applyPatch(asked, { cuisine: "Thai" }).ask, "");
  assert.equal(applyPatch(asked, { place: "dhamaka" }).ask, "date night");
  assert.equal(applyPatch({ ...asked, place: "dhamaka" }, { place: null }).ask, "date night");
  // Another city starts clean; a question asked from the landing page opens with it.
  assert.equal(applyPatch(asked, { city: "FoodLosAngeles" }).ask, "");
  assert.equal(applyPatch(HOME_ROUTE, { city: "FoodLosAngeles", ask: "tacos?" }).ask, "tacos?");
  assert.equal(applyPatch(asked, { screen: "home" }).ask, "");
});

// ---- The offer to ask ----

const answer = (n: number, hard = false) => ({
  items: Array.from({ length: n }, () => ({})), parse: { hard },
}) as unknown as SearchResponse;

test("a question or a sentence is offered to Ask; a plain search is not", () => {
  assert.equal(askNudge("omakase", answer(30)), null);
  assert.equal(askNudge("Katz's Delicatessen", answer(1)), "few");
  assert.equal(askNudge("date night", answer(40)), null);
  assert.equal(askNudge("has Katz's gone downhill?", answer(30)), "question");
  assert.equal(askNudge("where to take my parents", null), "question");
  assert.equal(askNudge("which neighbourhood is best for dim sum", answer(12)), "question");
  assert.equal(askNudge("good restaurants for celebrations with a big group of friends", answer(30)), "question");
  assert.equal(askNudge("tasting menu", answer(30, true)), "question");
  // Two words with a question word are still a search ("which wich").
  assert.equal(askNudge("which wich", answer(5)), null);
  // Before the answer is in, only the words can decide.
  assert.equal(askNudge("pizza", null), null);
  assert.equal(askNudge("   ", answer(0)), null);
});

// ---- What is sent, and what a failure says ----

const reply = (text: string) => ({ answer: text, citations: {}, places: {}, steps: [], usage: { rounds: 1, input_tokens: 0, output_tokens: 0, usd: 0 }, notes: [] }) as AskResponse;

test("each request carries the answered conversation, then the new question", () => {
  const turns: Turn[] = [
    { question: "where for a birthday?", state: "done", reply: reply("Dhamaka [c:t1_a]") },
    { question: "and cheaper?", state: "failed", failure: failureOf(502, null) },
    { question: "and cheaper?", state: "waiting", started: 0 },
  ];
  assert.deepEqual(messagesFor(turns, 2), [
    { role: "user", content: "where for a birthday?" },
    { role: "assistant", content: "Dhamaka [c:t1_a]" },
    { role: "user", content: "and cheaper?" },
  ]);
  assert.deepEqual(messagesFor(turns.slice(0, 1), 0), [{ role: "user", content: "where for a birthday?" }]);
});

test("failures are sentences, the limit in the server's own words", () => {
  assert.equal(failureOf(429, "Ask has used today's budget.").message, "Ask has used today's budget.");
  assert.match(failureOf(429, "429 Too Many Requests").message, /limit/);
  assert.equal(failureOf(503, "Ask is not configured.").message, "Ask is not switched on yet.");
  assert.deepEqual([failureOf(502, null).message, failureOf(502, null).retry], ["The answer could not be written just now.", true]);
  assert.match(failureOf(0, "Failed to fetch").message, /could not be reached/);
  assert.equal(failureOf(422, "bad body").retry, false);
  assert.equal(failureOf(500, "boom").retry, true);
  // An answer that came but could not be read is not the network.
  const bad = failureOf(200, "The server's answer could not be read.", true);
  assert.match(bad.message, /could not be read/);
  assert.doesNotMatch(bad.message, /connection/);
  assert.equal(bad.retry, true);
});

test("only a reply with an answer string is drawn", () => {
  assert.equal(isReply({ answer: "x" }), true);
  assert.equal(isReply({ answer: 3 }), false);
  assert.equal(isReply("<html>"), false);
  assert.equal(isReply(null), false);
});

test("a place the reply does not know keeps its words, capitalised", () => {
  assert.equal(placeLabel("katzs delicatessen"), "Katzs Delicatessen");
});

test("arriving at a question never asks it: it shows the kept answer or waits", () => {
  const s = new Memory();
  assert.deepEqual(arrival(s, "FoodNYC", "budget omakase"), [{ question: "budget omakase", state: "idle" }]);
  assert.deepEqual(arrival(null, "FoodNYC", "budget omakase"), [{ question: "budget omakase", state: "idle" }]);
  saveTurns(s, storeKey("FoodNYC", "budget omakase"), [{ question: "budget omakase", state: "done", reply: reply("A") }]);
  assert.equal(arrival(s, "FoodNYC", "budget omakase")[0].state, "done");
  // Another city's answer is not this one's.
  assert.equal(arrival(s, "FoodLosAngeles", "budget omakase")[0].state, "idle");
  // A stopped or failed question is not kept, so it comes back waiting for the reader.
  saveTurns(s, storeKey("FoodNYC", "q"), [{ question: "q", state: "stopped" }]);
  assert.equal(arrival(s, "FoodNYC", "q")[0].state, "idle");
});

test("a cited comment becomes the comment card's shape, unlinked once deleted", () => {
  const base = { id: "t1_x", author: "a", body: "b", score: 3, created_utc: "2026-01-01T00:00:00Z", thread_id: "t3_y", thread_title: "T", entity_key: null, name: null };
  const kept = citationMention({ ...base, permalink: "/r/FoodNYC/comments/y/x/" }, 1);
  assert.equal(kept.was_deleted_later, false);
  assert.equal(kept.comment_id, "t1_x");
  const gone = citationMention({ ...base, permalink: null }, 2);
  assert.equal(gone.was_deleted_later, true);
  assert.equal(gone.permalink, null);
  // Epoch seconds are read as a time too.
  assert.equal(citationMention({ ...base, permalink: null, created_utc: 1767225600 as unknown as string }, 3).created_utc, "2026-01-01T00:00:00.000Z");
});

test("a citation the server could not look up, every field but its id null, is still a card", () => {
  const blank = citationMention({ id: "t1_x", author: null, body: null, score: null, created_utc: null, permalink: null,
    thread_id: null, thread_title: null, entity_key: null, name: null }, 1);
  assert.equal(blank.comment_id, "t1_x");
  assert.equal(blank.body, null);
  assert.equal(blank.author, null);
  assert.equal(blank.created_utc, null);
  assert.equal(blank.permalink, null);
  assert.equal(blank.score, null);
});

test("a long conversation keeps its first question and its latest turns, as the server does", () => {
  const sent: AskMessage[] = [];
  for (let i = 0; i < 15; i++) {
    sent.push({ role: "user", content: `q${i}` }, { role: "assistant", content: `a${i} ` + "x".repeat(i === 3 || i === 4 ? 20_000 : 10) });
  }
  sent.push({ role: "user", content: "q15" });
  const { messages, dropped } = trimHistory(sent);
  assert.equal(dropped, 5);
  assert.equal(messages.length, MAX_MESSAGES);
  assert.equal(messages[0].content, "q0");
  assert.deepEqual(messages.slice(-3).map((m) => m.content.slice(0, 3)), ["q14", "a14", "q15"]);
  assert.deepEqual(messages.map((m) => m.role), messages.map((_, i) => (i % 2 ? "assistant" : "user")));
  assert.match(trimmedNote(dropped), /5 earliest follow-ups were not sent/);
  // A short one goes as it is.
  assert.deepEqual(trimHistory(sent.slice(0, 5)), { messages: sent.slice(0, 5), dropped: 0 });
});

// ---- Kept for a reload ----

class Memory implements Storage {
  m = new Map<string, string>();
  get length() { return this.m.size; }
  clear() { this.m.clear(); }
  getItem(k: string) { return this.m.get(k) ?? null; }
  key(i: number) { return [...this.m.keys()][i] ?? null; }
  removeItem(k: string) { this.m.delete(k); }
  setItem(k: string, v: string) { this.m.set(k, v); }
}

test("answered turns come back after a reload, the rest do not, and only the last few are kept", () => {
  const s = new Memory();
  const key = storeKey("FoodNYC", "date night");
  saveTurns(s, key, [
    { question: "date night", state: "done", reply: reply("A") },
    { question: "cheaper?", state: "failed", failure: failureOf(502, null) },
  ]);
  assert.deepEqual(loadTurns(s, key)?.map((t) => t.question), ["date night"]);
  assert.equal(loadTurns(s, storeKey("FoodNYC", "other")), null);
  s.setItem(key, "{not json");
  assert.equal(loadTurns(s, key), null);
  assert.equal(loadTurns(null, key), null);
  for (let i = 0; i < 12; i++) saveTurns(s, storeKey("FoodNYC", `q${i}`), [{ question: `q${i}`, state: "done", reply: reply("x") }]);
  assert.equal(loadTurns(s, storeKey("FoodNYC", "q0")), null);
  assert.ok(loadTurns(s, storeKey("FoodNYC", "q11")));
});

test("a kept turn leaves the dev view's trace behind: it is large, and the store is for readers", () => {
  const s = new Memory();
  const key = storeKey("FoodNYC", "date night");
  const traced = { ...reply("A"), trace: { version: 1 } as unknown as AskResponse["trace"] };
  saveTurns(s, key, [{ question: "date night", state: "done", reply: traced }]);
  const [kept] = loadTurns(s, key) ?? [];
  assert.ok(kept && kept.state === "done");
  assert.equal(kept.reply.answer, "A");
  assert.equal("trace" in kept.reply, false);
});

test("past questions are this city's answered ones, the last first", () => {
  const s = new Memory();
  const ask = (city: string, q: string) => saveTurns(s, storeKey(city, q), [{ question: q, state: "done", reply: reply("x") }]);
  ask("FoodNYC", "date night");
  ask("FoodLosAngeles", "best tacos?");
  ask("FoodNYC", "late: not pizza?");
  assert.deepEqual(pastQuestions(s, "FoodNYC"), ["late: not pizza?", "date night"]);
  assert.deepEqual(pastQuestions(s, "chicagofood"), []);
  assert.deepEqual(pastQuestions(null, "FoodNYC"), []);
});

// ---- Search unavailable ----

const searchDown = (extra: Partial<AskResponse> = {}) =>
  ({ ...reply("Search is having trouble right now. Please try again in a minute."), outcome: "search_unavailable", ...extra }) as AskResponse;

test("a reply that ended because search could not run is a failure to retry, never an answer", () => {
  const t = turnFor("date night", searchDown());
  assert.equal(t.state, "failed");
  assert.ok(t.state === "failed");
  assert.equal(t.failure.message, SEARCH_DOWN);
  assert.equal(t.failure.retry, true);
  assert.equal(t.failure.detail, null);
  assert.equal(t.failure.trace, undefined);
  // On ?dev=1 its flow rides along, to show where it stopped.
  const traced = turnFor("date night", searchDown({ trace: { version: 1, waves: [] } }));
  assert.ok(traced.state === "failed");
  assert.deepEqual(traced.failure.trace, { version: 1, waves: [] });
  const untraced = turnFor("date night", searchDown({ trace_error: "The flow of this answer could not be built." }));
  assert.ok(untraced.state === "failed");
  assert.equal(untraced.failure.trace_error, "The flow of this answer could not be built.");
});

test("a search failure is neither kept for a reload nor sent back as the conversation", () => {
  const s = new Memory();
  const key = storeKey("FoodNYC", "date night");
  const turns: Turn[] = [
    { question: "date night", state: "done", reply: reply("A") },
    turnFor("cheaper?", searchDown()),
    { question: "cheaper?", state: "waiting", started: 0 },
  ];
  saveTurns(s, key, turns);
  assert.deepEqual(loadTurns(s, key)?.map((t) => t.question), ["date night"]);
  assert.deepEqual(messagesFor(turns, 2).map((m) => m.content), ["date night", "A", "cheaper?"]);
  saveTurns(s, storeKey("FoodNYC", "q"), [turnFor("q", searchDown())]);
  assert.equal(loadTurns(s, storeKey("FoodNYC", "q")), null);
});

test("other replies are answers as before, with the trimmed note, or unreadable", () => {
  const done = turnFor("q", { ...reply("A"), outcome: "answered" }, 2);
  assert.ok(done.state === "done");
  assert.equal(done.reply.answer, "A");
  assert.match(done.reply.notes[0], /2 earliest follow-ups/);
  // A server older than the outcome field answers as it always did.
  assert.equal(turnFor("q", reply("A")).state, "done");
  assert.equal(turnFor("q", { ...reply("A"), outcome: "refused" }).state, "done");
  const bad = turnFor("q", "<html>");
  assert.ok(bad.state === "failed");
  assert.match(bad.failure.message, /could not be read/);
});

// ---- A streamed answer ----

test("server-sent events are split whole, and the unfinished one kept", () => {
  const a = sseSplit('data: {"type":"round","n":1}\n\n: waiting\n\ndata: {"type":"te');
  assert.deepEqual(a.events, [{ type: "round", n: 1 }]);
  assert.equal(a.rest, 'data: {"type":"te');
  const b = sseSplit(a.rest + 'xt","text":"Katz\'s"}\r\n\r\ndata: not json\n\n');
  assert.deepEqual(b.events, [{ type: "text", text: "Katz's" }]);
  assert.equal(b.rest, "");
});

test("only events this build knows are taken", () => {
  assert.deepEqual(asEvent({ type: "round", n: 2 }), { type: "round", n: 2 });
  assert.deepEqual(asEvent({ type: "tools", calls: [{ tool: "place", args: { places: ["a"] } }, { tool: "sql", args: null }, { nope: 1 }] }),
    { type: "tools", calls: [{ tool: "place", args: { places: ["a"] } }, { tool: "sql", args: {} }] });
  const step = { tool: "find", args: {}, ms: 5, summary: "12 comments", error: false };
  assert.deepEqual(asEvent({ type: "steps", steps: [step, { tool: 1 }] }), { type: "steps", steps: [step] });
  for (const bad of [null, "text", { type: "text" }, { type: "round", n: "1" }, { type: "later" }, { type: "done", reply: {} }]) assert.equal(asEvent(bad), null);
});

test("progress follows the events, and a preamble is not the answer", () => {
  const step = { tool: "find", args: {}, ms: 5, summary: "12 comments", error: false };
  let p = NO_PROGRESS;
  for (const e of [
    { type: "round", n: 1 }, { type: "text", text: "Let me look." }, { type: "tools", calls: [{ tool: "find", args: { query: "pastrami" } }, { tool: "sql", args: {} }] },
  ] as const) p = progressWith(p, e);
  assert.deepEqual(p, { round: 1, text: "", steps: [], looking: [{ tool: "find", args: { query: "pastrami" } }, { tool: "sql", args: {} }] });
  p = progressWith(p, { type: "steps", steps: [step] });
  assert.deepEqual(p, { round: 1, text: "", steps: [step], looking: [] });
  p = progressWith(progressWith(p, { type: "round", n: 2 }), { type: "text", text: "Katz's " });
  p = progressWith(p, { type: "text", text: "is it." });
  assert.deepEqual(p, { round: 2, text: "Katz's is it.", steps: [step], looking: [] });
  // The first look comes before any round.
  const first = progressWith(NO_PROGRESS, { type: "tools", calls: [{ tool: "find", args: {} }] });
  assert.deepEqual(progressWith(first, { type: "steps", steps: [step] }), { round: 0, text: "", steps: [step], looking: [] });
  assert.deepEqual(NO_PROGRESS, { round: 0, text: "", steps: [], looking: [] });
});

test("a draft never shows a marker or a bold half written", () => {
  assert.equal(draftText("Go to [p:katzs delicatessen] for pastrami [c:t1_ab"), "Go to [p:katzs delicatessen] for pastrami ");
  assert.equal(draftText("Go to [p:katzs"), "Go to ");
  assert.equal(draftText("It is **very good** and **chea"), "It is **very good** and ");
  assert.equal(draftText("It is *"), "It is ");
  assert.equal(draftText("Done [c:t1_a]."), "Done [c:t1_a].");
  // A link in place of a citation reads as the server will leave it.
  assert.equal(draftText("They [sold in May](c:t1_a), so"), "They sold in May [c:t1_a], so");
  assert.equal(draftText("They [sold in May](c:t1"), "They ");
  assert.equal(draftText("See [the thread](https://www.reddit.com) or [the site](https://a.com)"), "See the thread or the site (https://a.com)");
  assert.equal(draftText("Go to [p:thai diner] (May 2026)"), "Go to [p:thai diner] (May 2026)");
  // What is drawn from it: the place by name, the unchecked citation gone.
  const kids = resolve(inline(draftText("Go to [p:thai diner] [c:t1_a], then")), () => false);
  assert.deepEqual(kids.map((k) => k.t), ["text", "place", "text"]);
});
