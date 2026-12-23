// How an Ask answer is laid out as cards and steps. Run with `npm test`.
import assert from "node:assert/strict";
import { test } from "node:test";
import { NO_PROGRESS } from "../src/lib/ask.ts";
import { afterStop, layAnswer, looks, looksNow, unplaced, type Part } from "../src/lib/askLayout.ts";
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

test("each kind of lookup is said once: done if any of them worked", () => {
  const steps = [{ tool: "search", error: false }, { tool: "sql", error: true }, { tool: "sql", error: false }, { tool: "read", error: true }, { tool: "scan", error: false }];
  assert.deepEqual(looks(steps).map((l) => `${l.label}, ${l.state}`), ["Searching comments, done", "Counting, done", "Reading in full, failed", "Checking places, done"]);
});

test("while an answer is coming, what is happening now is last", () => {
  const now = (p: Partial<typeof NO_PROGRESS>) => looksNow({ ...NO_PROGRESS, ...p }).map((l) => `${l.label}, ${l.state}`);
  assert.deepEqual(looksNow(undefined).map((l) => l.label), ["Thinking"]);
  assert.deepEqual(now({ looking: ["search", "sql"] }), ["Searching comments, now", "Counting, now"]);
  assert.deepEqual(now({ steps: [{ tool: "search", args: {}, ms: 1, summary: "", error: false }], text: "Go" }), ["Searching comments, done", "Writing, now"]);
});
