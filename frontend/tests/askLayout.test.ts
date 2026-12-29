// How an Ask answer is laid out as cards and steps. Run with `npm test`.
import assert from "node:assert/strict";
import { test } from "node:test";
import { NO_PROGRESS } from "../src/lib/ask.ts";
import { afterStop, layAnswer, lookLabel, looks, looksNow, unplaced, type Part } from "../src/lib/askLayout.ts";
import { glue, inline, parseAnswer, type Inline } from "../src/lib/askMarkup.ts";

const words = (xs: Inline[]): string => xs.map((x) => (x.t === "text" ? x.s : x.t === "bold" ? words(x.kids) : x.t === "place" ? `<${x.key}>` : `[${x.id}]`)).join("");
const lay = (answer: string, known: (k: string) => boolean = () => true) => layAnswer(parseAnswer(answer), known);
const show = (p: Part) => `${p.t === "pick" ? `pick ${p.key}` : p.t}: ${words(p.kids)}`;

test("an item about one restaurant is its card, and says its name once", () => {
  assert.deepEqual(lay("Two stand out.\n\n- [p:a]: calm and small [c:t1_x].\n- **[p:b]** is the loud one.\n- Book early.").map(show), [
    "p: Two stand out.", "pick a: Calm and small [t1_x].", "pick b: <b> is the loud one.", "item: Book early.",
  ]);
});

test("a stretch about two, about one said already, or one that is not known stays words", () => {
  assert.deepEqual(lay("- [p:a] and [p:b] are both loud.\n- [p:a] - the room\n- [p:a] again\n- [p:zz] is new").map(show), [
    "item: <a> and <b> are both loud.", "pick a: The room", "item: <a> again", "pick zz: <zz> is new",
  ]);
  assert.deepEqual(lay("[p:a] beats [p:b].\n\n[p:b] is fine.", (k) => k !== "b").map(show), ["p: <a> beats <b>.", "p: <b> is fine."]);
});

test("a citation comes after the stop that closes its words", () => {
  const at = (s: string) => glue(inline(s)).map((x) => (x.t === "glue" ? `(${words(afterStop(x.kids))})` : words([x]))).join("");
  assert.equal(at("It is too loud [c:t1_a][c:t1_b]. Go early"), "It is too (loud.[t1_a][t1_b]) Go early");
  assert.equal(at("Loud [c:t1_a] but good"), "(Loud\u00a0[t1_a]) but good");
});

test("what is named without a card is known, once", () => {
  assert.deepEqual(unplaced(lay("Of those, **[p:a]** or [p:b], then [p:a].\n\n[p:c] is good.")), ["a", "b"]);
});

test("a lookup says in plain words what it is after", () => {
  const names: Record<string, string> = { "katzs delicatessen": "Katz's Delicatessen" };
  const say = (tool: string, args: Record<string, unknown>) => lookLabel({ tool, args }, (k) => names[k] ?? k);
  assert.equal(say("find", { query: "quiet  birthday dinner", limit: 8 }), "Looking for places: quiet birthday dinner");
  assert.equal(say("find", { cuisine: ["Thai"], area: ["Astoria"] }), "Looking for places: Thai, Astoria");
  assert.equal(say("find", { places: ["katzs delicatessen"], check: ["quiet"] }), "Checking Katz's Delicatessen");
  assert.equal(say("find", {}), "Looking for places");
  assert.equal(say("place", { places: ["katzs delicatessen", "Russ"] }), "Checking Katz's Delicatessen, Russ");
  assert.equal(say("comments", { about: ["tipping"], words: ["no tip"] }), "Reading comments on tipping, no tip");
  assert.equal(say("comments", { place: "katzs delicatessen" }), "Reading comments on Katz's Delicatessen");
  assert.equal(say("comments", { place: "katzs delicatessen", about: ["the line"] }), "Reading comments on Katz's Delicatessen: the line");
  assert.equal(say("comments", { ids: ["t1_a"] }), "Reading comments in full");
  assert.equal(say("sql", { sql: "select 1" }), "Counting");
  // Without the names of the city yet, a key is written as a name is.
  assert.equal(lookLabel({ tool: "place", args: { places: ["thai diner"] } }), "Checking Thai Diner");
  // A long one is the reader's own question said back, so it is left out; what is not of its type is left out.
  assert.equal(say("find", { query: "where should I take my parents for a birthday dinner that is not too loud" }), "Looking for places");
  assert.equal(say("place", { places: [3, null] }), "Checking places");
  // The question as it was asked is not said again.
  const again = (tool: string, args: Record<string, unknown>) => lookLabel({ tool, args }, (k) => names[k] ?? k, "Is Lucali worth it?");
  assert.equal(again("find", { query: "is lucali worth it" }), "Looking for places");
  assert.equal(again("comments", { about: ["is lucali worth it?"], place: "katzs delicatessen" }), "Reading comments on Katz's Delicatessen");
  // A tool of an older answer still kept in the tab.
  assert.equal(lookLabel({ tool: "scan", args: null as never }), "Looking further");
});

test("lookups that read the same are said once: done if any of them worked", () => {
  const step = (tool: string, error: boolean, args: Record<string, unknown> = {}) => ({ tool, args, error });
  const steps = [step("find", false, { query: "ramen" }), step("sql", true), step("sql", false), step("place", true, { places: ["a"] }), step("find", false, { query: "udon" })];
  assert.deepEqual(looks(steps).map((l) => `${l.label}, ${l.state}`), ["Looking for places: ramen, done", "Counting, done", "Checking A, failed", "Looking for places: udon, done"]);
});

test("while an answer is coming, what is happening now is last", () => {
  const now = (p: Partial<typeof NO_PROGRESS>) => looksNow({ ...NO_PROGRESS, ...p }).map((l) => `${l.label}, ${l.state}`);
  const ramen = { tool: "find", args: { query: "ramen" } };
  assert.deepEqual(looksNow(undefined).map((l) => l.label), ["Thinking"]);
  assert.deepEqual(now({ looking: [ramen, { tool: "sql", args: {} }] }), ["Looking for places: ramen, now", "Counting, now"]);
  assert.deepEqual(now({ steps: [{ ...ramen, ms: 1, summary: "", error: false }], text: "Go" }), ["Looking for places: ramen, done", "Writing, now"]);
});
