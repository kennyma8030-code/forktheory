// Ask mode's pure parts: the answer's markup, the question in the URL, the
// offer to ask from a keyword search, what is sent and what a failure says.
// Run with `npm test`.
import assert from "node:assert/strict";
import { test } from "node:test";
import type { AskResponse, SearchResponse } from "../src/api/types.ts";
import { askNudge, citationMention, failureOf, loadTurns, messagesFor, saveTurns, storeKey, usageLine, type Turn } from "../src/lib/ask.ts";
import { citationOrder, glue, inline, parseAnswer } from "../src/lib/askMarkup.ts";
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

test("unknown marker kinds are dropped", () => {
  assert.deepEqual(inline("a [x:secret] b [Q:no]"), [{ t: "text", s: "a  b [Q:no]" }]);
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
  const r: Route = { ...nyc, city: "FoodLosAngeles", ask: "has Katz's gone downhill?", place: "katzs", dev: true };
  assert.equal(formatRoute(r), "?subreddit=FoodLosAngeles&ask=has+Katz%27s+gone+downhill%3F&r=katzs&dev=1");
  assert.deepEqual(parseRoute(formatRoute(r)), r);
  // A link with only a question opens New York on it.
  assert.deepEqual(parseRoute("?ask=budget%20omakase"), { ...nyc, ask: "budget omakase" });
});

test("a question and a search never stand together", () => {
  assert.deepEqual(parseRoute("?q=pizza&ask=best%20slice%3F"), { ...nyc, ask: "best slice?" });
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
  assert.match(failureOf(502, null).message, /Try again/);
  assert.match(failureOf(0, "Failed to fetch").message, /could not be reached/);
  assert.equal(failureOf(422, "bad body").retry, false);
  assert.equal(failureOf(500, "boom").retry, true);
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

test("usage reads as one line", () => {
  assert.equal(usageLine({ ...reply(""), usage: { rounds: 2, input_tokens: 14210, output_tokens: 1032, usd: 0.04123 } }), "2 rounds, 14,210 tokens in, 1,032 out, $0.0412");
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
